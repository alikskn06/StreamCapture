// Canlı Yayın Yakalayıcı - arka plan service worker
// Sekme bazlı yakalanan .m3u8 / .mpd akışlarını chrome.storage.session
// içinde saklar (service worker uyusa bile veri kaybolmaz).

const STORAGE_KEY = "tabStreams";
const MAX_PER_TAB = 10;
const REJECT_EXTENSIONS = [
  ".m4s", ".ts", ".mp4", ".aac", ".key", ".jpg", ".png", ".js", ".css"
];
const REJECT_PARTS = ["seg_", "init_", "chunklist", "subplaylist"];
const AUDIO_VIDEO_RE = new RegExp("/[_/-](audio|video)[_-]?\\d", "i");
const MMCDN_RE = new RegExp("mmcdn\\.com/.*/origin\\.([^./]+)\\.", "i");

// storage.session yazımlarını sıraya sokan basit promise kuyruğu.
let writeChain = Promise.resolve();

function enqueueWrite(task) {
  const result = writeChain.then(task, task);
  writeChain = result.catch(() => {});
  return result;
}

async function loadAll() {
  try {
    const data = await chrome.storage.session.get(STORAGE_KEY);
    const map = data && data[STORAGE_KEY];
    return map && typeof map === "object" ? map : {};
  } catch (error) {
    return {};
  }
}

async function saveAll(map) {
  try {
    await chrome.storage.session.set({ [STORAGE_KEY]: map });
  } catch (error) {
    // sessizce yut
  }
}

function priorityOf(url) {
  const lower = String(url || "").toLowerCase();
  if (lower.includes("master")) return 4;
  if (lower.includes("playlist")) return 3;
  if (lower.includes("llhls")) return 2;
  if (lower.includes("index")) return 1;
  return 0;
}

function sortStreams(list) {
  return list.slice().sort((a, b) => {
    const diff = (b.priority || 0) - (a.priority || 0);
    if (diff !== 0) return diff;
    return (b.capturedAt || 0) - (a.capturedAt || 0);
  });
}

function extractHeader(headers, wanted) {
  if (!Array.isArray(headers)) return "";
  const target = wanted.toLowerCase();
  for (const header of headers) {
    if (!header || typeof header.name !== "string") continue;
    if (
      header.name.toLowerCase() === target &&
      typeof header.value === "string"
    ) {
      return header.value;
    }
  }
  return "";
}

function lastSegment(pathname) {
  const parts = pathname.split("/").filter(Boolean);
  return parts.length ? parts[parts.length - 1] : pathname || "stream";
}

function parseStreamRequest(details) {
  const tabId = details.tabId;
  if (typeof tabId !== "number" || tabId < 0) return null;
  const rawUrl = details.url || "";
  if (!rawUrl) return null;
  const lowerUrl = rawUrl.toLowerCase();
  if (
    lowerUrl.startsWith("http://127.0.0.1") ||
    lowerUrl.startsWith("http://localhost")
  ) {
    return null;
  }

  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch (error) {
    return null;
  }
  const pathname = (parsed.pathname || "").toLowerCase();
  if (!pathname) return null;

  // Alt/çocuk playlist ve parça isteklerini kesin olarak reddet.
  for (const ext of REJECT_EXTENSIONS) {
    if (pathname.endsWith(ext)) return null;
  }
  for (const part of REJECT_PARTS) {
    if (pathname.includes(part)) return null;
  }
  if (AUDIO_VIDEO_RE.test(pathname)) return null;
  if (!pathname.endsWith(".m3u8") && !pathname.endsWith(".mpd")) return null;

  const headers = details.requestHeaders || [];
  const referer = extractHeader(headers, "Referer");
  const originHeader = extractHeader(headers, "Origin");

  // mmcdn.com akışları: kullanıcı adına göre tek Chaturbate sayfa grubu.
  if (lowerUrl.includes("mmcdn.com")) {
    const match = MMCDN_RE.exec(rawUrl);
    if (match && match[1]) {
      const user = match[1];
      return {
        tabId: tabId,
        groupKey: "chaturbate:" + user,
        url: "https://chaturbate.com/" + user + "/",
        label: user,
        badge: "canlı",
        isPage: true,
        pathname: pathname,
        referer: referer,
        origin: originHeader,
        priority: 5,
        capturedAt: Date.now()
      };
    }
  }

  // Diğer siteler: aynı dizindeki manifestleri tek grupta birleştir.
  const dirPath = pathname.substring(0, pathname.lastIndexOf("/") + 1);
  let badge = "hls";
  if (pathname.endsWith(".mpd")) {
    badge = "dash";
  } else if (pathname.includes("llhls")) {
    badge = "llhls";
  }
  return {
    tabId: tabId,
    groupKey: parsed.origin + dirPath,
    url: rawUrl,
    label: lastSegment(pathname),
    badge: badge,
    isPage: false,
    pathname: pathname,
    referer: referer,
    origin: originHeader,
    priority: priorityOf(rawUrl),
    capturedAt: Date.now()
  };
}

function storeStream(entry) {
  enqueueWrite(async () => {
    const map = await loadAll();
    const tabKey = String(entry.tabId);
    const list = Array.isArray(map[tabKey]) ? map[tabKey].slice() : [];
    const index = list.findIndex(
      (item) => item && item.groupKey === entry.groupKey
    );

    if (index >= 0) {
      const existing = list[index];
      // Düşük öncelikli manifest, gruptaki yüksek önceliklinin üzerine yazamaz.
      if (entry.priority < (existing.priority || 0)) return;
      // Aynı öncelik ve aynı URL ise listeyi şişirmeden atla.
      if (
        entry.priority === existing.priority &&
        existing.url === entry.url &&
        existing.referer === entry.referer &&
        existing.origin === entry.origin
      ) {
        return;
      }
      list[index] = {
        ...existing,
        ...entry,
        capturedAt: Date.now()
      };
    } else {
      list.push(entry);
    }

    map[tabKey] = sortStreams(list).slice(0, MAX_PER_TAB);
    await saveAll(map);
  }).catch(() => {});
}

// Salt okunur dinleyici (blocking değil).
chrome.webRequest.onBeforeSendHeaders.addListener(
  (details) => {
    try {
      const entry = parseStreamRequest(details);
      if (entry) storeStream(entry);
    } catch (error) {
      // yoksay
    }
  },
  { urls: ["<all_urls>"] },
  ["requestHeaders", "extraHeaders"]
);

function clearTab(tabId) {
  const tabKey = String(tabId);
  return enqueueWrite(async () => {
    const map = await loadAll();
    if (Object.prototype.hasOwnProperty.call(map, tabKey)) {
      delete map[tabKey];
      await saveAll(map);
    }
  }).catch(() => {});
}

chrome.tabs.onRemoved.addListener((tabId) => {
  clearTab(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo && changeInfo.status === "loading" && changeInfo.url) {
    clearTab(tabId);
  }
});

// ---------------------------------------------------------------- kaliteler
// Kalite (format) sorguları: aynı URL için uçuşta olan istek kilidi (inFlight)
// ve 20 sn TTL önbellek popup belleği yerine service worker katmanında tutulur;
// popup kapanıp açıldığında kilit/önbellek sıfırlanmaz.
const BRIDGE_URL = "http://127.0.0.1:8765";
const FORMATS_TIMEOUT_MS = 20000;
const FORMATS_CACHE_TTL_MS = 20000;

// url -> Promise<{ ok, data } | { ok: false, error }>
const formatsInFlight = new Map();
// url -> { data, ts }
const formatsCache = new Map();

function cachedFormats(url) {
  const entry = formatsCache.get(url);
  if (!entry) return null;
  if (Date.now() - entry.ts > FORMATS_CACHE_TTL_MS) {
    formatsCache.delete(url);
    return null;
  }
  return entry.data;
}

async function requestFormatsFromBridge(payload) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FORMATS_TIMEOUT_MS);
  try {
    const response = await fetch(BRIDGE_URL + "/formats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: payload.url,
        pageUrl: payload.pageUrl || "",
        referer: payload.referer || "",
        origin: payload.origin || ""
      }),
      signal: controller.signal
    });
    if (!response.ok) {
      let message = "Uygulama isteği reddetti (HTTP " + response.status + ")";
      try {
        const data = await response.json();
        if (data && data.error) message = data.error;
      } catch (error) {
        // yoksay
      }
      return { ok: false, error: { name: "Error", message: message } };
    }
    const data = await response.json();
    return { ok: true, data: data };
  } catch (error) {
    if (error && error.name === "AbortError") {
      return {
        ok: false,
        error: {
          name: "AbortError",
          message:
            "Zaman aşımı (" + Math.round(FORMATS_TIMEOUT_MS / 1000) + " sn)"
        }
      };
    }
    return {
      ok: false,
      error: {
        name: "Error",
        message: error && error.message ? error.message : "bağlantı hatası"
      }
    };
  } finally {
    clearTimeout(timer);
  }
}

function getFormats(payload) {
  const key = String((payload && payload.url) || "");
  if (!key) {
    return Promise.resolve({
      ok: false,
      error: { name: "Error", message: "Geçersiz yayın adresi." }
    });
  }
  const forceRefresh = !!(payload && payload.forceRefresh);
  // forceRefresh yalnızca önbelleği atlar; aynı URL için hâlihazırda aktif
  // bir sorgu varsa ona katılır (dedup), ikinci istek atılmaz.
  if (!forceRefresh) {
    const cached = cachedFormats(key);
    if (cached) {
      return Promise.resolve({ ok: true, fromCache: true, data: cached });
    }
  }
  const pending = formatsInFlight.get(key);
  if (pending) return pending;

  const promise = requestFormatsFromBridge(payload || {})
    .then((result) => {
      if (result && result.ok && result.data && !result.data.error) {
        formatsCache.set(key, { data: result.data, ts: Date.now() });
      }
      return result;
    })
    .catch((error) => ({
      ok: false,
      error: {
        name: "Error",
        message: error && error.message ? error.message : "bağlantı hatası"
      }
    }))
    .finally(() => {
      if (formatsInFlight.get(key) === promise) formatsInFlight.delete(key);
    });
  formatsInFlight.set(key, promise);
  return promise;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message.type !== "string") return false;

  if (message.type === "GET_STREAMS") {
    const tabKey = String(message.tabId);
    enqueueWrite(async () => {
      const map = await loadAll();
      const list = Array.isArray(map[tabKey]) ? map[tabKey] : [];
      sendResponse({ streams: sortStreams(list) });
    }).catch(() => sendResponse({ streams: [] }));
    return true;
  }

  if (message.type === "CLEAR_STREAMS") {
    clearTab(message.tabId).then(() => sendResponse({ ok: true }));
    return true;
  }

  if (message.type === "GET_FORMATS") {
    getFormats(message)
      .then((result) => sendResponse(result))
      .catch(() =>
        sendResponse({
          ok: false,
          error: { name: "Error", message: "bağlantı hatası" }
        })
      );
    return true;
  }

  return false;
});
