const BRIDGE_URL = "http://127.0.0.1:8765";
const FORMATS_TIMEOUT_MS = 20000;
// NOT: inFlight kilidi ve 20 sn TTL kalite önbelleği artık background.js
// (service worker) katmanındadır; popup kapanıp açılsa da kaybolmaz.

let activeTab = null;
let streamGroups = [];
let cards = [];
let pageCard = null;
let bridgeOnline = false;
let autoFormatsDone = false;
let toastTimer = null;

// Kart başlığının altındaki "Çıktı:" seçimi (popup.css'e dokunmadan inline stil)
const OUTPUT_MODE_OPTIONS = [
  ["", "Ayarı Kullan"],
  ["auto", "Otomatik (Kayıpsız)"],
  ["mp4_first", "MP4 Öncelikli (Kayıpsız)"],
  ["force_mp4", "Zorla MP4 (H.264+AAC)"],
  ["mkv", "Her Zaman MKV"]
];

// NOT: Mod localStorage'da tutulmaz; popup her açılışta "Ayarı Kullan" ("")
// ile başlar ki masaüstü ayarları farkında olmadan kalıcı ezilmesin.
let outputMode = "";

const OUTPUT_BORDER_NORMAL = "1px solid #3a3d52";
const OUTPUT_BORDER_ACTIVE = "1px solid #f5a623";
const OUTPUT_SHADOW_ACTIVE = "0 0 0 1px rgba(245, 166, 35, 0.55)";

function applyOutputModeStyle(select) {
  if (!select) return;
  const active = !!outputMode;
  select.style.border = active ? OUTPUT_BORDER_ACTIVE : OUTPUT_BORDER_NORMAL;
  select.style.boxShadow = active ? OUTPUT_SHADOW_ACTIVE : "none";
}

function setOutputMode(value) {
  const next = OUTPUT_MODE_OPTIONS.some((option) => option[0] === value)
    ? value
    : "";
  outputMode = next;
  const selects = document.querySelectorAll(".output-select");
  for (const select of selects) {
    if (select.value !== next) select.value = next;
    applyOutputModeStyle(select);
  }
}

function buildOutputRow() {
  const row = document.createElement("div");
  row.className = "output-row";
  row.style.display = "flex";
  row.style.alignItems = "center";
  row.style.gap = "6px";
  row.style.margin = "6px 0 8px";
  row.style.fontSize = "12px";
  row.style.color = "#c9c9d4";

  const label = document.createElement("span");
  label.textContent = "Çıktı:";
  label.style.opacity = "0.85";
  row.appendChild(label);

  const select = document.createElement("select");
  select.className = "output-select";
  select.style.flex = "1";
  select.style.minWidth = "0";
  select.style.background = "#202230";
  select.style.color = "#e8e8f0";
  select.style.borderRadius = "6px";
  select.style.padding = "4px 6px";
  select.style.fontSize = "12px";
  select.style.outline = "none";
  select.style.cursor = "pointer";
  for (const [value, text] of OUTPUT_MODE_OPTIONS) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    option.style.background = "#202230";
    option.style.color = "#e8e8f0";
    select.appendChild(option);
  }
  select.value = outputMode;
  applyOutputModeStyle(select);
  select.addEventListener("change", () => setOutputMode(select.value));
  row.appendChild(select);
  return row;
}

function setStatus(text, statusClass) {
  const badge = document.getElementById("statusBadge");
  if (!badge) return;
  badge.textContent = text;
  badge.className = "badge " + statusClass;
}

function showToast(text, isError) {
  const toast = document.getElementById("toast");
  if (!toast) return;
  toast.textContent = text;
  toast.className = "toast " + (isError ? "toast-error" : "toast-ok") + " visible";
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.classList.remove("visible");
  }, 2500);
}

async function checkHealth() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2000);
  let ok = false;
  try {
    const response = await fetch(BRIDGE_URL + "/health", {
      cache: "no-store",
      signal: controller.signal
    });
    ok = response.ok;
  } catch (error) {
    ok = false;
  }
  clearTimeout(timer);
  if (ok) {
    setStatus("Bağlı", "status-ok");
  } else {
    setStatus("Uygulama Kapalı", "status-off");
  }
  return ok;
}

async function postAdd(payload) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2500);
  try {
    const response = await fetch(BRIDGE_URL + "/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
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
      throw new Error(message);
    }
    return true;
  } finally {
    clearTimeout(timer);
  }
}

function sendRuntimeMessage(message) {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage(message, (response) => {
        if (chrome.runtime.lastError) {
          resolve(null);
          return;
        }
        resolve(response || null);
      });
    } catch (error) {
      resolve(null);
    }
  });
}

function clearChildren(element) {
  while (element.firstChild) {
    element.removeChild(element.firstChild);
  }
}

function normalizeFormat(item) {
  if (!item || typeof item !== "object") return null;
  const label = typeof item.label === "string" ? item.label.trim() : "";
  if (!label) return null;
  const audioOnly =
    item.audio === true || label.toLowerCase().startsWith("sadece ses");
  let audioFormat =
    typeof item.audioFormat === "string"
      ? item.audioFormat.trim().toLowerCase()
      : "";
  if (audioFormat !== "m4a" && audioFormat !== "mp3") {
    // Geriye dönük: "Sadece Ses (MP3 320k)" etiketi MP3 dönüştürmesi ister
    audioFormat = /mp3/i.test(label) ? "mp3" : "";
  }
  return {
    id: typeof item.id === "string" ? item.id : "",
    label: label,
    detail: typeof item.detail === "string" ? item.detail : "",
    audioOnly: audioOnly,
    audioFormat: audioFormat
  };
}

function makeEmptyMessage(text) {
  const empty = document.createElement("div");
  empty.className = "empty";
  empty.textContent = text;
  return empty;
}

async function loadActiveTab() {
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    activeTab = tabs && tabs.length ? tabs[0] : null;
  } catch (error) {
    activeTab = null;
  }
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (error) {
    // Pano API'si engellendiyse eski yönteme düş.
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(area);
      return ok;
    } catch (innerError) {
      return false;
    }
  }
}

async function sendFormat(card, format, button) {
  if (!card || !card.url) {
    showToast("Geçersiz yayın adresi.", true);
    return;
  }
  if (button) button.disabled = true;
  const payload = {
    url: card.url,
    pageUrl: card.pageUrl,
    title: card.title,
    referer: card.referer,
    origin: card.origin,
    format: format.id || "",
    formatLabel: format.label || "",
    audioOnly: !!format.audioOnly
  };
  if (outputMode) payload.containerMode = outputMode;
  if (format.audioFormat) payload.audioFormat = format.audioFormat;
  try {
    await postAdd(payload);
    showToast("Gönderildi: " + (format.label || "En İyi (Otomatik)"), false);
  } catch (error) {
    showToast(
      "Gönderilemedi: " + (error && error.message ? error.message : "bağlantı hatası"),
      true
    );
  } finally {
    if (button) button.disabled = false;
  }
}

async function handleCopy(url) {
  const ok = await copyText(String(url || ""));
  if (ok) {
    showToast("URL kopyalandı.", false);
  } else {
    showToast("Kopyalanamadı.", true);
  }
}

function buildQualityRow(card, format) {
  const row = document.createElement("div");
  row.className = "quality-row";

  const label = document.createElement("span");
  label.className = "quality-label";
  label.textContent = format.label || "Kalite";
  row.appendChild(label);

  const detail = document.createElement("span");
  detail.className = "quality-detail";
  detail.textContent = format.detail || "";
  row.appendChild(detail);

  const btn = document.createElement("button");
  btn.className = "btn btn-small quality-download";
  btn.textContent = "İndir";
  btn.addEventListener("click", () => sendFormat(card, format, btn));
  row.appendChild(btn);

  return row;
}

function buildCard(card) {
  const wrap = document.createElement("div");
  wrap.className = "stream-card";

  const head = document.createElement("div");
  head.className = "card-head";

  const titleWrap = document.createElement("div");
  titleWrap.className = "card-title";

  const name = document.createElement("span");
  name.className = "stream-name";
  name.textContent = card.title || "Yayın";
  titleWrap.appendChild(name);

  if (card.badge) {
    const badge = document.createElement("span");
    badge.className = "stream-badge";
    badge.textContent = card.badge;
    titleWrap.appendChild(badge);
  }

  const actions = document.createElement("div");
  actions.className = "card-actions";

  const btnQualities = document.createElement("button");
  btnQualities.className = "btn btn-small";
  btnQualities.textContent = card.loading ? "Alınıyor..." : "Kaliteleri Al";
  btnQualities.disabled = !!card.loading;
  btnQualities.addEventListener("click", () => fetchFormats(card, true));
  actions.appendChild(btnQualities);

  const btnCopy = document.createElement("button");
  btnCopy.className = "btn btn-small";
  btnCopy.textContent = "Kopyala";
  btnCopy.addEventListener("click", () => handleCopy(card.url));
  actions.appendChild(btnCopy);

  head.appendChild(titleWrap);
  head.appendChild(actions);
  wrap.appendChild(head);
  // Kart başlığının hemen altı: kompakt Çıktı modu seçimi
  wrap.appendChild(buildOutputRow());

  const urlLine = document.createElement("div");
  urlLine.className = "card-url";
  urlLine.textContent = card.url;
  wrap.appendChild(urlLine);

  const qList = document.createElement("div");
  qList.className = "quality-list";

  if (card.loading) {
    const note = document.createElement("div");
    note.className = "quality-note";
    note.textContent = "Kaliteler alınıyor...";
    qList.appendChild(note);
  } else if (card.formats && card.formats.length) {
    if (card.error) {
      const note = document.createElement("div");
      note.className = "quality-note";
      note.textContent = card.error;
      qList.appendChild(note);
    }
    for (const format of card.formats) {
      qList.appendChild(buildQualityRow(card, format));
    }
  } else {
    const note = document.createElement("div");
    note.className = "quality-note";
    note.textContent = "Kaliteleri görmek için 'Kaliteleri Al' butonuna basın.";
    qList.appendChild(note);
  }

  wrap.appendChild(qList);
  return wrap;
}

async function loadStreams() {
  streamGroups = [];
  pageCard = null;
  if (!activeTab || typeof activeTab.id !== "number") return;
  const response = await sendRuntimeMessage({
    type: "GET_STREAMS",
    tabId: activeTab.id
  });
  streamGroups =
    response && Array.isArray(response.streams) ? response.streams : [];
}

function buildGroupCard(group) {
  const tabUrl = activeTab && activeTab.url ? activeTab.url : "";
  return {
    key: "group:" + (group.groupKey || group.url),
    title: group.label || "Yayın",
    badge: group.badge || "",
    url: group.url,
    pageUrl: tabUrl,
    referer: group.referer || tabUrl,
    origin: group.origin || "",
    formats: null,
    loading: false,
    error: ""
  };
}

function rebuildCards() {
  const next = [];
  if (pageCard) next.push(pageCard);
  for (const group of streamGroups) {
    if (!group || !group.url) continue;
    next.push(buildGroupCard(group));
  }
  cards = next;
  autoFormatsDone = false;
  render();
  autoFetchSingleCard();
}

function render() {
  const list = document.getElementById("streamList");
  if (!list) return;
  clearChildren(list);

  if (!activeTab || typeof activeTab.id !== "number") {
    list.appendChild(makeEmptyMessage("Aktif sekme bulunamadı."));
    return;
  }

  if (!cards.length) {
    list.appendChild(
      makeEmptyMessage(
        "Bu sayfada yakalanan yayın yok. Manifest yakalanmayan siteler için 'Bu Sayfanın Kalitelerini Getir' butonunu kullanın."
      )
    );
    return;
  }

  for (const card of cards) {
    list.appendChild(buildCard(card));
  }
}

function autoFetchSingleCard() {
  if (!bridgeOnline || autoFormatsDone) return;
  if (cards.length !== 1) return;
  const card = cards[0];
  if (!card || card.formats || card.loading) return;
  autoFormatsDone = true;
  fetchFormats(card, false);
}

function applyFormatsResult(card, result, failure) {
  if (!result || typeof result !== "object") result = {};
  // Başlık: "YouTube Music" gibi genel sekme başlığı yerine köprü/yt-dlp
  // metadatasından gelen gerçek title kullanılır (indirme isteğine de gider).
  const metaTitle = typeof result.title === "string" ? result.title.trim() : "";
  if (metaTitle) {
    card.title = metaTitle;
  }
  if (result.error) {
    card.error = "Kalite listesi alınamadı: " + result.error;
  } else if (failure) {
    const message =
      failure.name === "AbortError"
        ? "Zaman aşımı (" + Math.round(FORMATS_TIMEOUT_MS / 1000) + " sn)"
        : failure.message
          ? failure.message
          : "bağlantı hatası";
    card.error = "Kalite listesi alınamadı: " + message;
  }
  const fallback = [
    { id: "", label: "En İyi (Otomatik)", detail: "Otomatik en yüksek" }
  ];
  let formats = [];
  if (Array.isArray(result.formats)) {
    formats = result.formats.map(normalizeFormat).filter(Boolean);
  }
  card.formats = formats.length ? formats : fallback;
  if (card.error) showToast(card.error, true);
  render();
}

async function fetchFormats(card, forceRefresh) {
  if (!card || card.loading) return;
  if (!card.url) {
    showToast("Geçersiz yayın adresi.", true);
    return;
  }
  // Aktif sorgu kilidi (inFlight) ve 20 sn TTL önbellek background.js
  // katmanında yönetilir. Manuel "Kaliteleri Al" tıklaması forceRefresh: true
  // gönderir ve önbelleği atlar; diğer çağrılar aktif sorguya katılır veya
  // 20 sn önbellekten yanıt alır.
  card.loading = true;
  card.error = "";
  render();

  let result = null;
  let failure = null;
  try {
    const response = await sendRuntimeMessage({
      type: "GET_FORMATS",
      url: card.url,
      pageUrl: card.pageUrl,
      referer: card.referer,
      origin: card.origin,
      forceRefresh: !!forceRefresh
    });
    if (!response) {
      throw new Error("Arka plan servisine ulaşılamadı");
    }
    if (response.ok && response.data && typeof response.data === "object") {
      result = response.data;
    } else {
      const err = (response && response.error) || {};
      failure = {
        name: err.name || "Error",
        message: err.message || "bağlantı hatası"
      };
    }
  } catch (error) {
    failure = error;
  } finally {
    card.loading = false;
  }
  applyFormatsResult(card, result, failure);
}

async function handleFetchPage() {
  if (!activeTab || !activeTab.url) {
    showToast("Aktif sekme bulunamadı.", true);
    return;
  }
  pageCard = {
    key: "page",
    title: activeTab.title || activeTab.url,
    badge: "sayfa",
    url: activeTab.url,
    pageUrl: activeTab.url,
    referer: "",
    origin: "",
    formats: null,
    loading: false,
    error: ""
  };
  cards = [pageCard];
  render();
  await fetchFormats(pageCard);
}

async function handleClear() {
  pageCard = null;
  streamGroups = [];
  cards = [];
  autoFormatsDone = false;
  if (activeTab && typeof activeTab.id === "number") {
    await sendRuntimeMessage({ type: "CLEAR_STREAMS", tabId: activeTab.id });
  }
  render();
  showToast("Liste temizlendi.", false);
}

async function init() {
  const btnFetch = document.getElementById("btnFetchPage");
  const btnClear = document.getElementById("btnClear");
  if (btnFetch) btnFetch.addEventListener("click", handleFetchPage);
  if (btnClear) btnClear.addEventListener("click", handleClear);

  bridgeOnline = await checkHealth();
  await loadActiveTab();
  await loadStreams();
  rebuildCards();
}

document.addEventListener("DOMContentLoaded", init);
