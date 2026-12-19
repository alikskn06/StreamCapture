"""Canlı Yayın İndirici - indirme motoru.

Sadece Python standart kütüphanesi kullanılır. yt-dlp ve ffmpeg harici
programlar olarak çağrılır; arayüze hiçbir zaman doğrudan erişilmez,
tüm bildirimler on_log / on_status callback'leri ile yapılır.

Tüm mux/remux işlemleri yeniden kodlama YAPMADAN ("-c copy") çalışır.
"""

import ctypes
import datetime
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_MMCDN_PATTERN = re.compile(r"mmcdn\.com/.*/origin\.([^./]+)\.")
_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DEST_PATTERN = re.compile(r"\[download\]\s+Destination:\s*(.+?)\s*$")
_SLEEP_PATTERN = re.compile(r"Sleeping\s+([0-9]+(?:[.,][0-9]+)?)\s*second", re.I)
_TRAILING_QUALITY = re.compile(r"_\d{3,4}p(?:\d{2})?$", re.I)
_INFO_TITLE = re.compile(r"^\[info\]\s+(.+?):\s+Downloading", re.I)

# --- ffmpeg canlı istatistik satırı (değişken boşluklara toleranslı) ---
_FF_SIZE = re.compile(r"size=\s*([^\s]+)")
_FF_TIME = re.compile(r"time=\s*([0-9]+:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?)")
_FF_BITRATE = re.compile(r"bitrate=\s*([^\s]+)")
_FF_SPEED = re.compile(r"speed=\s*([^\s]+)")
_FF_FPS = re.compile(r"fps=\s*([0-9.]+)")

# --- yt-dlp ilerleme satırı ---
_YT_PROGRESS = re.compile(
    r"\[download\]\s+([0-9]+(?:\.[0-9]+)?%)\s+of\s+~?\s*([^\s]+)"
    r"(?:.*?\bat\s+([^\s]+))?"
)
_YT_SPEED = re.compile(r"\bat\s+([0-9]+(?:\.[0-9]+)?\s*[A-Za-z]+/s)")
_NUM_UNIT = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*([A-Za-z/s]+)")

_SIZE_FACTORS = {
    "b": 1.0,
    "byte": 1.0,
    "bytes": 1.0,
    "k": 1000.0,
    "kb": 1000.0,
    "kib": 1024.0,
    "m": 1000.0 ** 2,
    "mb": 1000.0 ** 2,
    "mib": 1024.0 ** 2,
    "g": 1000.0 ** 3,
    "gb": 1000.0 ** 3,
    "gib": 1024.0 ** 3,
    "t": 1000.0 ** 4,
    "tb": 1000.0 ** 4,
    "tib": 1024.0 ** 4,
}

_AUDIO_NATIVE_EXTS = {
    ".m4a", ".opus", ".webm", ".ogg", ".oga",
    ".mp3", ".flac", ".aac", ".wav", ".mka",
}

_CONTAINER_NAMES = {
    ".ts": "MPEG-TS",
    ".mp4": "MP4",
    ".m4v": "MP4 (M4V)",
    ".m4a": "M4A",
    ".mkv": "Matroska (MKV)",
    ".webm": "WebM",
    ".opus": "Opus (Ogg)",
    ".ogg": "Ogg",
    ".mp3": "MP3",
    ".aac": "AAC (ADTS)",
    ".flac": "FLAC",
    ".wav": "WAV",
    ".mka": "Matroska (MKA)",
    ".flv": "FLV",
    ".mov": "QuickTime",
    ".3gp": "3GP",
}

_MP4_FAMILY_EXTS = {".mp4", ".m4a", ".mov", ".m4v", ".3gp"}

CONTAINER_MODES = ("auto", "mp4_first", "force_mp4", "mkv")
AUDIO_FORMATS = ("auto", "m4a", "mp3")


def container_label(ext):
    """Uzantıyı okunaklı konteyner adına çevirir."""
    text = str(ext or "").lower()
    return _CONTAINER_NAMES.get(text, text.lstrip(".").upper() or "?")


def _to_float(value):
    """Sayısal metni güvenle float'a çevirir; geçersizse None."""
    try:
        text = str(value).strip().replace(",", ".")
        if not text or text.upper() in ("NA", "N/A", "NONE", "UNKNOWN"):
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _clean_number(text):
    try:
        return float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return None


def format_bytes(byte_count):
    """Bayt sayısını okunaklı formata çevirir (ör. 5.25 MB, 1.12 GB)."""
    try:
        total = float(byte_count)
    except (TypeError, ValueError):
        return "-"
    if total <= 0:
        return "-"
    if total >= 1024.0 ** 4:
        return f"{total / 1024.0 ** 4:.2f} TB"
    if total >= 1024.0 ** 3:
        return f"{total / 1024.0 ** 3:.2f} GB"
    if total >= 1024.0 ** 2:
        return f"{total / 1024.0 ** 2:.2f} MB"
    if total >= 1024.0:
        return f"{total / 1024.0:.1f} KB"
    return f"{total:.0f} B"


def format_size(value):
    """ffmpeg/yt-dlp boyut metnini (5376KiB, 123.45MiB...) temizler."""
    text = str(value or "").strip()
    if not text or text.upper() in ("N/A", "NA", "UNKNOWN", "-"):
        return "-"
    match = _NUM_UNIT.search(text)
    if not match:
        return "-"
    number = _clean_number(match.group(1))
    unit = match.group(2).lower().rstrip("/s")
    factor = _SIZE_FACTORS.get(unit)
    if number is None or factor is None:
        return "-"
    return format_bytes(number * factor)


def format_speed(value):
    """ffmpeg speed=1.97x veya yt-dlp 12.34MiB/s değerini temizler."""
    text = str(value or "").strip()
    if not text or text.upper() in ("N/A", "NA", "UNKNOWN", "-"):
        return "-"
    low = text.lower()
    if low.endswith("x"):
        number = _clean_number(low[:-1])
        if number is None or number <= 0:
            return "-"
        return f"{number:.2f}x"
    match = re.match(r"([0-9]+(?:[.,][0-9]+)?)\s*([A-Za-z]+)/s", text)
    if match:
        number = _clean_number(match.group(1))
        if number is None or number <= 0:
            return "-"
        unit = match.group(2)
        if number >= 100:
            return f"{number:.0f} {unit}/s"
        return f"{number:.1f} {unit}/s"
    return text[:24]


def format_bitrate(value):
    """ffmpeg bitrate=4373.7kbits/s -> 4.37 Mbps / 874 kbps."""
    text = str(value or "").strip()
    if not text or text.upper() in ("N/A", "NA", "UNKNOWN", "-"):
        return "-"
    match = re.match(
        r"([0-9]+(?:[.,][0-9]+)?)\s*([kKmMgG]?)(?:bits|bps)?(?:/s)?", text
    )
    if not match:
        return "-"
    number = _clean_number(match.group(1))
    if number is None:
        return "-"
    prefix = (match.group(2) or "").lower()
    if prefix == "m":
        kbps = number * 1000.0
    elif prefix == "g":
        kbps = number * 1000000.0
    elif prefix == "k":
        kbps = number
    else:
        kbps = number / 1000.0
    if kbps <= 0:
        return "-"
    if kbps >= 1000.0:
        return f"{kbps / 1000.0:.2f} Mbps"
    return f"{int(round(kbps))} kbps"


def format_bitrate_bps(bps):
    """Bit/s değerini okunaklı bitrate metnine çevirir."""
    deger = _to_float(bps)
    if deger is None or deger <= 0:
        return "-"
    kbps = deger / 1000.0
    if kbps >= 1000.0:
        return f"{kbps / 1000.0:.2f} Mbps"
    return f"{int(round(kbps))} kbps"


def format_duration(value):
    """ffmpeg time=00:00:10.06 -> 00:00:10; geçersizse '-'."""
    text = str(value or "").strip()
    match = re.match(r"([0-9]+):([0-9]{2}):([0-9]{2})(?:\.[0-9]+)?", text)
    if not match:
        return "-"
    return f"{int(match.group(1)):02d}:{match.group(2)}:{match.group(3)}"


def format_duration_seconds(seconds):
    """Saniye (float) -> HH:MM:SS (medya süresi için); geçersizse '-'."""
    deger = _to_float(seconds)
    if deger is None or deger < 0:
        return "-"
    total = int(round(deger))
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def format_elapsed(started_at):
    """Başlangıç zamanından bu yana geçen süre (HH:MM:SS)."""
    if not started_at:
        return "-"
    try:
        saniye = max(0, int(time.time() - float(started_at)))
    except (TypeError, ValueError):
        return "-"
    return f"{saniye // 3600:02d}:{(saniye % 3600) // 60:02d}:{saniye % 60:02d}"


def format_fps(value):
    number = _clean_number(value)
    if number is None or number <= 0:
        return "-"
    return str(int(round(number)))


def _utf8_env():
    """yt-dlp alt süreci için UTF-8 ortamı (Türkçe karakterler bozulmasın)."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


FALLBACK_YTDLP = r"C:\yt-dlp\yt-dlp.exe"
FALLBACK_FFMPEG = r"C:\ffmpeg\bin\ffmpeg.exe"
FALLBACK_FFPROBE = r"C:\ffmpeg\bin\ffprobe.exe"

# Yeni ayarların eksik/bozuk olması durumunda güvenli varsayılan değerler
DEFAULT_REMUX_CONCURRENCY = 2

# HLS birleştirme (ayrı video + ses formatları) yolunda yt-dlp, şablonun
# sonundaki ".ts" uzantısını tanımayıp çıktı adını ".ts.mp4" yapıyor
# (correct_ext: birleşmiş ext "mp4"). Geçici kaydın her koşulda gerçekten
# ".tmp_..._raw.ts" (MPEG-TS) kalması için birleştirme çıktısı ts'ye zorlanır.
# --merge-output-format resmi olarak FFmpegMergerPP.SUPPORTED_EXTS ile
# sınırlıdır ve "ts" bu listede yoktur; doğrulama regex'i önek (re.match) ile
# eşleştiği için "mp4x/ts" kabul edilir. yt-dlp get_compatible_ext() içinde
# "mp4x" hiçbir kodek kümesine denk gelmez, "mkv" tercih edilmediğinden son
# tercih olan "ts" seçilir. Desteklenmezse (_supports_merge_output_format)
# seçenek sessizce atlanır; akış yine --hls-use-mpegts ile MPEG-TS yazılır.
_HLS_MERGE_OUTPUT_FORMAT = "mp4x/ts"


def find_ytdlp():
    """yt-dlp komutunu bulur.

    Önce PATH, sonra C:\\yt-dlp\\yt-dlp.exe, en son (frozen değilse)
    [python, "-m", "yt_dlp"]. Hiçbiri yoksa None döner.
    """
    path = shutil.which("yt-dlp")
    if path:
        return [path]
    if os.path.isfile(FALLBACK_YTDLP):
        return [FALLBACK_YTDLP]
    if not getattr(sys, "frozen", False):
        return [sys.executable, "-m", "yt_dlp"]
    return None


def find_ffmpeg():
    """ffmpeg yolunu döner (PATH veya C:\\ffmpeg\\bin), yoksa None."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    if os.path.isfile(FALLBACK_FFMPEG):
        return FALLBACK_FFMPEG
    return None


def find_ffprobe(ffmpeg_path=None):
    """ffprobe yolunu döner (PATH, ffmpeg yanı veya C:\\ffmpeg\\bin)."""
    path = shutil.which("ffprobe")
    if path:
        return path
    if ffmpeg_path:
        kardes = os.path.join(
            os.path.dirname(ffmpeg_path),
            "ffprobe.exe" if os.name == "nt" else "ffprobe",
        )
        if os.path.isfile(kardes):
            return kardes
    if os.path.isfile(FALLBACK_FFPROBE):
        return FALLBACK_FFPROBE
    return None


_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"COM{i}" for i in range(1, 10)
} | {f"LPT{i}" for i in range(1, 10)}


def sanitize_filename(name, fallback="dosya", max_length=90):
    """Windows için güvenli dosya adı üretir.

    Yasaklı karakterleri temizler, baş/son boşluk ve noktaları kırpar,
    aşırı uzun isimleri güvenli şekilde kısaltır.
    """
    text = str(name or "").strip()
    text = _INVALID_CHARS.sub("_", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"_+", "_", text)
    text = re.sub(r"(\s*_\s*)+", "_", text)
    text = re.sub(r"\s+", " ", text)
    text = text.strip(" .\t")
    if max_length and len(text) > max_length:
        text = text[:max_length].strip(" .\t-_")
    if text and text.split(".")[0].upper() in _WINDOWS_RESERVED_NAMES:
        text = "_" + text
    if not text.strip(" ._"):
        return fallback
    return text


_CHATURBATE_PATTERN = re.compile(r"chaturbate\.com/([A-Za-z0-9_.-]+)", re.I)
_CHATURBATE_RESERVED = {
    "tags",
    "tag",
    "male-cams",
    "female-cams",
    "trans-cams",
    "couple-cams",
    "b",
    "api",
    "in",
    "accounts",
    "auth",
    "spy-on-cams",
}


def normalize_url(url):
    """mmcdn.com ve chaturbate.com linklerinden kullanıcı adını çıkarır.

    Dönüş: (url, kullanici_adi | None, donusturuldu_mu)
    """
    raw = str(url or "").strip()
    if "mmcdn.com" in raw:
        match = _MMCDN_PATTERN.search(raw)
        if match:
            user = match.group(1)
            return f"https://chaturbate.com/{user}/", user, True
    if "chaturbate.com" in raw.lower():
        match = _CHATURBATE_PATTERN.search(raw)
        if match:
            user = match.group(1).rstrip(".")
            if user and user.lower() not in _CHATURBATE_RESERVED:
                return f"https://chaturbate.com/{user}/", user, False
    return raw, None, False


def unique_filepath(output_dir, base_name, ext=".mp4"):
    """Çakışmayan hedef dosya yolu üretir (geriye dönük uyumluluk).

    İlk aday olduğu gibi kullanılır; çakışma varsa _2, _3, _4... eklenir.
    """
    stem = sanitize_filename(base_name or "", "yayin")
    aday = os.path.join(output_dir, f"{stem}{ext}")
    if not os.path.exists(aday):
        return aday
    i = 2
    while True:
        aday = os.path.join(output_dir, f"{stem}_{i}{ext}")
        if not os.path.exists(aday):
            return aday
        i += 1


def _popen_kwargs():
    """Windows'ta konsol penceresi açmadan süreç başlatma argümanları.

    CREATE_NEW_PROCESS_GROUP: alt süreç (ve ffmpeg çocukları) kendi süreç
    grubunda başlar; temiz kapatma sinyali (CTRL_BREAK_EVENT) yalnızca bu
    gruba gider, ana GUI sürecinin konsolunu etkilemez.
    """
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = startupinfo
    return kwargs


def _run_kwargs():
    """subprocess.run için pencere göstermeyen argümanlar."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = startupinfo
    return kwargs


# ------------------------------------------------------------ Windows süreçler
class _PROCESSENTRY32W(ctypes.Structure):
    """Toolhelp32 PROCESSENTRY32W (x64 uyumlu alan hizalaması)."""

    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _all_processes():
    """(pid, ppid, exe_adi) üçlülerinin anlık listesi (Windows Toolhelp32)."""
    if os.name != "nt":
        return []
    res = []
    snap = None
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return res
        k32.Process32FirstW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESSENTRY32W),
        ]
        k32.Process32FirstW.restype = ctypes.c_int
        k32.Process32NextW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESSENTRY32W),
        ]
        k32.Process32NextW.restype = ctypes.c_int
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            res.append(
                (
                    int(entry.th32ProcessID),
                    int(entry.th32ParentProcessID),
                    (entry.szExeFile or "").lower(),
                )
            )
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    except Exception:
        return res
    finally:
        if snap:
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(snap))
            except Exception:
                pass
    return res


def _descendant_processes(root_pid):
    """root_pid'nin TÜM alt süreçleri (torunlar dahil): [(pid, exe_adi), ...].

    yt-dlp.exe (PyInstaller) → iç yt-dlp.exe → ffmpeg.exe zincirini yakalar.
    """
    if os.name != "nt" or not root_pid:
        return []
    try:
        root_pid = int(root_pid)
    except (TypeError, ValueError):
        return []
    procs = _all_processes()
    cocuklar = {}
    for pid, ppid, exe in procs:
        cocuklar.setdefault(ppid, []).append((pid, exe))
    sonuc = []
    gorulen = set()
    kuyruk = [root_pid]
    while kuyruk:
        ust = kuyruk.pop(0)
        for pid, exe in cocuklar.get(ust, []):
            if pid in gorulen or pid <= 0:
                continue
            gorulen.add(pid)
            sonuc.append((pid, exe))
            kuyruk.append(pid)
    return sonuc



def _pid_alive(pid):
    """PID hâlâ çalışıyor mu? (çapraz platform)"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _find_child_pids(parent_pid, name_filter="ffmpeg"):
    """parent_pid'nin alt süreçlerinden adı name_filter içerenlerin PID'leri."""
    if os.name != "nt":
        return []
    try:
        parent_pid = int(parent_pid)
    except (TypeError, ValueError):
        return []
    sonuc = []
    snap = None
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return []
        k32.Process32FirstW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESSENTRY32W),
        ]
        k32.Process32FirstW.restype = ctypes.c_int
        k32.Process32NextW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESSENTRY32W),
        ]
        k32.Process32NextW.restype = ctypes.c_int
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if int(entry.th32ParentProcessID) == parent_pid:
                exe = (entry.szExeFile or "").lower()
                if not name_filter or name_filter in exe:
                    sonuc.append(int(entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    except Exception:
        return sonuc
    finally:
        if snap:
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(snap))
            except Exception:
                pass
    return sonuc


def _send_q(process):
    """Doğrudan ffmpeg sürecinin stdin'ine 'q' gönderir (temiz kapatma)."""
    try:
        if process is None:
            return False
        stdin = getattr(process, "stdin", None)
        if stdin is None or getattr(stdin, "closed", True):
            return False
        try:
            stdin.write("q\n")
            stdin.flush()
            return True
        except Exception:
            try:
                stdin.write(b"q\n")
                stdin.flush()
                return True
            except Exception:
                return False
    except Exception:
        return False


# Windows'ta bir süreç aynı anda yalnızca tek konsola bağlanabildiği için
# AttachConsole/FreeConsole çifti "Tümünü Durdur"da paralel thread'ler arasında
# yarışa girebilir (is6 "gönderilemedi", is7 taskkill'e düşer). Bu kilit tüm
# AttachConsole → GenerateConsoleCtrlEvent → bekleme → FreeConsole dizisini
# serileştirir.
_CONSOLE_LOCK = threading.Lock()

_LAST_ERROR_KERNEL32 = None


def _kernel32_use_last_error():
    """Son hata kodunu ctypes.get_last_error() ile okumak için kernel32 DLL'i.

    ctypes.windll.kernel32 hata kodunu ctypes'e aktarmaz; use_last_error=True
    ile yüklenen WinDLL çağrılarından sonra ctypes.get_last_error() gerçek
    Win32 hata kodunu döner.
    """
    global _LAST_ERROR_KERNEL32
    if _LAST_ERROR_KERNEL32 is None:
        _LAST_ERROR_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    return _LAST_ERROR_KERNEL32


def _send_ctrl_break(process, log=None):
    """Süreç grubuna nazik CTRL_BREAK_EVENT gönderir (Windows).

    yt-dlp CREATE_NEW_PROCESS_GROUP ile başlatıldığı için grup kimliği kendi
    PID'sidir; alt ffmpeg süreci de aynı gruptadır ve CTRL_BREAK'i yakalayıp
    dosyayı düzgünce kapatır. Konsolsuz GUI süreçte doğrudan sinyal
    gönderilemezse çocuğun gizli konsoluna bağlanıp sinyal gönderilir.

    AttachConsole → GenerateConsoleCtrlEvent → kısa bekleme (~0.08 sn) →
    FreeConsole adımlarının tamamı modül düzeyindeki _CONSOLE_LOCK içinde
    yürütülür; paralel thread'ler birbirinin konsol bağlantısını bozamaz.

    log: isteğe bağlı mesaj callback'i; AttachConsole veya
    GenerateConsoleCtrlEvent başarısız olursa Win32 hata kodu (get_last_error)
    bu callback'e iletilir.
    """

    def _log(text):
        if callable(log):
            try:
                log(text)
            except Exception:
                pass

    if process is None:
        return False
    pid = getattr(process, "pid", None)
    if not pid:
        return False
    if os.name != "nt":
        try:
            process.send_signal(signal.SIGINT)
            return True
        except Exception:
            return False
    # 1) Aynı konsola bağlıysak (ör. terminalden çalıştırma) doğrudan gönder.
    try:
        process.send_signal(signal.CTRL_BREAK_EVENT)
        return True
    except Exception:
        pass
    # 2) Konsolsuz GUI süreci: çocuğun gizli konsoluna geçici bağlan.
    mesajlar = []
    basarili = False
    with _CONSOLE_LOCK:
        try:
            k32 = _kernel32_use_last_error()
            if not k32.AttachConsole(int(pid)):
                kod = ctypes.get_last_error()
                mesajlar.append(
                    f"AttachConsole başarısız (PID {int(pid)}, hata kodu {kod})."
                )
            else:
                try:
                    if not k32.GenerateConsoleCtrlEvent(
                        1, int(pid)
                    ):  # CTRL_BREAK_EVENT=1
                        kod = ctypes.get_last_error()
                        mesajlar.append(
                            "GenerateConsoleCtrlEvent başarısız "
                            f"(PID {int(pid)}, hata kodu {kod})."
                        )
                    else:
                        time.sleep(0.08)
                        basarili = True
                finally:
                    k32.FreeConsole()
        except Exception as exc:
            mesajlar.append(f"CTRL_BREAK gönderilemedi: {exc}")
    for mesaj in mesajlar:
        _log(mesaj)
    return basarili


def _kill_process_tree(pid):
    """Süreç ağacını (yt-dlp + çocuk ffmpeg/deno) zorla sonlandırır."""
    if not pid:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                **_run_kwargs(),
            )
        except Exception:
            pass
        return
    try:
        os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


class RemuxQueue:
    """Eşzamanlı remux sayısını sınırlayan küçük kuyruk.

    Ayarlardaki "Eşzamanlı maksimum remux" değeri her seferinde canlı okunur.
    DRAM-less SSD'lerde "Tümünü Durdur" sırasında I/O boğulmasını önler.
    """

    def __init__(self, limit_getter):
        self._limit_getter = limit_getter
        self._cond = threading.Condition()
        self._queue = []
        self._running = 0

    def _limit(self):
        try:
            deger = int(self._limit_getter() or DEFAULT_REMUX_CONCURRENCY)
        except (TypeError, ValueError):
            deger = DEFAULT_REMUX_CONCURRENCY
        return max(1, min(4, deger))

    def submit(self, fn):
        with self._cond:
            self._queue.append(fn)
        threading.Thread(target=self._runner, daemon=True).start()

    def _runner(self):
        fn = None
        with self._cond:
            while True:
                if self._queue and self._running < self._limit():
                    fn = self._queue.pop(0)
                    self._running += 1
                    break
                self._cond.wait(timeout=0.4)
        try:
            fn()
        except Exception:
            pass
        finally:
            with self._cond:
                self._running -= 1
                self._cond.notify_all()

    def waiting(self):
        with self._cond:
            return len(self._queue)


# Video yeniden kodlama (h264_nvenc / libx264) işleri için tek slotlu kuyruk.
# RemuxQueue (remux_concurrency) slotlarını işgal etmez; hızlı -c copy remux,
# ses-only (.mp3 / .m4a) ve dosya taşıma işleri beklemeden ilerler.
_VIDEO_ENCODE_LOCK = threading.Semaphore(1)


class _EncodeQueue:
    """Video yeniden kodlama işleri için tek slotlu FIFO kuyruk.

    Aynı anda yalnızca bir dönüştürme çalışır (`_VIDEO_ENCODE_LOCK`,
    Semaphore(1)); böylece 4K60 NVENC işleri tek NVENC çipini bölüşmez.
    """

    def __init__(self):
        self._tasks = queue.Queue()
        self._worker = None
        self._start_lock = threading.Lock()

    def _ensure_worker(self):
        with self._start_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

    def submit(self, fn):
        self._tasks.put(fn)
        self._ensure_worker()

    def _run(self):
        while True:
            fn = self._tasks.get()
            try:
                with _VIDEO_ENCODE_LOCK:
                    fn()
            except Exception:
                pass
            finally:
                self._tasks.task_done()


# ----------------------------------------------------------- kodek / konteyner
def _normalize_vcodec(vcodec):
    """yt-dlp/ffprobe video kodek adını (anahtar, görünen ad) çiftine çevirir."""
    c = str(vcodec or "").lower().strip()
    if not c or c == "none":
        return "", ""
    if c.startswith(("avc1", "avc3")) or "h264" in c or "h.264" in c:
        return "h264", "H.264"
    if c.startswith(("hev1", "hvc1")) or "hevc" in c or "h265" in c or "h.265" in c:
        return "hevc", "HEVC"
    if c.startswith(("av01", "av1")):
        return "av1", "AV1"
    if c.startswith(("vp09", "vp9")):
        return "vp9", "VP9"
    if c.startswith("vp8"):
        return "vp8", "VP8"
    return c.split(".")[0], c.upper()


def _normalize_acodec(acodec):
    """yt-dlp/ffprobe ses kodek adını (anahtar, görünen ad) çiftine çevirir."""
    c = str(acodec or "").lower().strip()
    if not c or c == "none":
        return "", ""
    if c.startswith("mp4a") or "aac" in c:
        return "aac", "AAC"
    if c.startswith("opus") or "opus" in c:
        return "opus", "Opus"
    if c.startswith("vorbis") or "vorbis" in c:
        return "vorbis", "Vorbis"
    if c.startswith("mp3") or c == "mp3":
        return "mp3", "MP3"
    if c.startswith("flac"):
        return "flac", "FLAC"
    return c.split(".")[0], c.upper()


def _choose_video_container(video_codec, audio_codec, mode="auto"):
    """Kodek çiftine göre en uyumlu video konteyner uzantısını döner."""
    v = str(video_codec or "").lower()
    a = str(audio_codec or "").lower()
    mode = str(mode or "auto").lower()
    if mode == "mkv":
        return ".mkv"
    if mode == "force_mp4":
        # Uyumsuz akışlar finalize sırasında H.264+AAC'ye dönüştürülür.
        return ".mp4"
    mp4_ok = v in ("h264", "hevc") and a in ("aac", "mp3", "mp4a", "")
    # AV1 + AAC (veya ses yok): MP4 konteyneri geçerli, yeniden kodlama gerekmez
    av1_aac = v == "av1" and a in ("aac", "mp4a", "")
    if mode == "mp4_first":
        return ".mp4" if (mp4_ok or av1_aac) else ".mkv"
    # Otomatik: kodek çiftine doğal konteyner
    if mp4_ok or av1_aac:
        return ".mp4"
    if v in ("vp9", "av1") and a in ("opus", "vorbis", ""):
        return ".webm"
    # Uyumsuz karışım (ör. H.264 + Opus) -> Matroska
    return ".mkv"


def _choose_audio_container(audio_codec, raw_ext=""):
    """Ses-only kayıtta doğal (yeniden kodlanmamış) konteyner uzantısı."""
    ext = str(raw_ext or "").lower()
    if ext in _AUDIO_NATIVE_EXTS:
        return ext
    a = str(audio_codec or "").lower()
    if a == "aac":
        return ".m4a"
    if a == "opus":
        return ".opus"
    if a == "vorbis":
        return ".ogg"
    if a == "mp3":
        return ".mp3"
    if a == "flac":
        return ".flac"
    return ".mka"


def _fallback_video_container(raw_ext, mode="auto"):
    """ffprobe yoksa uzantı + moda göre güvenli konteyner seçimi."""
    ext = str(raw_ext or "").lower()
    mode = str(mode or "auto").lower()
    if mode == "mkv":
        return ".mkv"
    if mode == "force_mp4":
        return ".mp4"
    if ext == ".webm":
        return ".mp4" if mode == "mp4_first" else ".webm"
    if ext in (".ts", ".mp4", ".m4v", ".mov", ".3gp"):
        return ".mp4"
    if ext == ".mkv":
        return ".mkv"
    return ".mp4" if mode == "mp4_first" else ".mkv"


def _parse_start_time(value):
    """ffprobe start_time alanı; geçersizse None."""
    return _to_float(value)


def _parse_fraction(value):
    """'60/1' veya '29.97' -> float; geçersizse 0.0."""
    text = str(value or "").strip()
    if not text or text.upper() in ("NA", "N/A"):
        return 0.0
    if "/" in text:
        pay, payda = text.split("/", 1)
        try:
            pay_f, payda_f = float(pay), float(payda)
        except ValueError:
            return 0.0
        if payda_f == 0:
            return 0.0
        return pay_f / payda_f
    try:
        return float(text)
    except ValueError:
        return 0.0


def _append_quality_suffix(base, suffix):
    """Kalite ekini dosya adına ekler; aynı ek zaten varsa çiftlemez."""
    temel = str(base or "").strip()
    ek = str(suffix or "").strip()
    if not temel or not ek:
        return temel
    if temel.lower().endswith(ek.lower()):
        return temel
    if _TRAILING_QUALITY.search(temel):
        # Kullanıcı zaten _1080p / _1080p60 gibi bir ek yazmış.
        return temel
    return temel + ek


def _short_command(args):
    """Log için komutu kısa ve okunaklı biçimde birleştirir.

    Boşluk (veya sekme) içeren argümanlar — ör.
    "Gelemiyorum Kendime_1080p.mp4" gibi dosya yolları — çift tırnak içinde
    gösterilir.
    """
    parcalar = []
    for arg in args:
        ad = str(arg)
        try:
            if os.path.isabs(ad) and os.path.exists(ad):
                ad = os.path.basename(ad)
        except Exception:
            pass
        if any(ch.isspace() for ch in ad) or '"' in ad:
            ad = '"' + ad.replace('"', "'") + '"'
        parcalar.append(ad)
    return " ".join(parcalar)


_NOISE_FRAGMENTS = (
    "opening '",
    "init_",
    ".m4s",
    "n_block",
    "stream #",
    "input #",
    "output #",
    "press [q]",
    "stream mapping",
    "side data",
    "last message repeated",
    # ffprobe/ffmpeg metadata dökümü (Chaturbate/LL-HLS gürültüsü)
    "program 0",
    "metadata:",
    "variant_bitrate",
    "handler_name",
    "major_brand",
    "minor_version",
    "compatible_brands",
    "duration: n/a",
)

# Tekil "encoder : OvenMediaEngine" / "encoder : Lavf58..." satırları
_NOISE_ENCODER_LINE = re.compile(
    r"^\s*encoder\s*:\s*(ovenmediaengine|lavf[0-9a-z.]*)\s*$", re.I
)


_FF_STATS_TOKENS = ("frame=", "size=", "bitrate=", "speed=")


def _is_ffmpeg_stats_line(line):
    """ffmpeg ilerleme/istatistik satırı mı? (satır başı şart değil)

    Örnek: "frame= 146 fps=143 q=28.0 size= 1024kB time=00:00:05.84
    bitrate=1435.4kbits/s speed=5.72x". Kanal birleştirmesi nedeniyle bu
    parça bazen başka bir çıktının ortasına/sonuna yapışık gelebilir; bu
    yüzden konumdan bağımsız olarak tanınır. Satır GUI loguna basılmaz,
    ancak metrikler (_handle_ffmpeg_line) yine güncellenir.
    """
    low = str(line or "").lower()
    if not low:
        return False
    return any(token in low for token in _FF_STATS_TOKENS)


def _is_ffmpeg_noise(line):
    """Debug kapalıyken gizlenecek ayrıntılı ffmpeg/LL-HLS satırları."""
    text = str(line or "")
    if not text:
        return True
    low = text.lower()
    if _is_ffmpeg_stats_line(low):
        return True
    if _NOISE_ENCODER_LINE.match(text):
        return True
    if low.startswith(
        (
            "video:",
            "audio:",
            "[hls",
            "[https",
            "[http",
            "[tls",
            "[tcp",
        )
    ):
        return True
    for frag in _NOISE_FRAGMENTS:
        if frag in low:
            return True
    return False


def _audio_format_rank(ext, acodec):
    """Ses-only adaylarında eşit bitrate'te tercih sırası (yüksek = daha iyi)."""
    ext = str(ext or "").lower()
    acodec = str(acodec or "").lower()
    if ext == "m4a" or acodec == "aac":
        return 3
    if ext in ("webm", "opus") or acodec == "opus":
        return 2
    return 1


def _format_video_detail(
    total_tbr, video_name, audio_name, video_tbr=0.0, audio_tbr=0.0
):
    """Kalite listesi için '~toplam • VideoKodek + SesKodek' metnini üretir."""
    parcalar = []
    try:
        toplam = float(total_tbr or 0)
    except (TypeError, ValueError):
        toplam = 0.0
    if toplam >= 1000.0:
        parcalar.append(f"~{toplam / 1000.0:.1f} Mbps")
    elif toplam > 0:
        parcalar.append(f"~{int(round(toplam))} kbps")
    codec_text = " + ".join(x for x in (video_name, audio_name) if x)
    if codec_text:
        parcalar.append(codec_text)
    detay = " • ".join(parcalar)
    if video_tbr and audio_tbr:
        v_txt = (
            f"{video_tbr / 1000.0:.1f}M"
            if video_tbr >= 1000
            else f"{int(round(video_tbr))}k"
        )
        a_txt = (
            f"{audio_tbr / 1000.0:.1f}M"
            if audio_tbr >= 1000
            else f"{int(round(audio_tbr))}k"
        )
        detay += f" (V {v_txt} + A {a_txt})"
    return detay


class StreamDownloader:
    """yt-dlp ile canlı yayın/VOD indirir, ffmpeg ile "-c copy" remux eder."""

    _ALIVE_STATUS_KEYS = (
        "durduruluyor",
        "başlatılıyor",
        "bağlanıyor",
        "kaydediliyor",
        "ndiriliyor",
        "birleştiriliyor",
        "kurtarılıyor",
        "kuyrukta",
        "remux",
        "bekleniyor",
        "sonlandır",
    )

    def __init__(self, on_log, on_status, on_finish=None, get_config=None):
        self.on_log = on_log
        self.on_status = on_status
        self.on_finish = on_finish
        self.get_config = get_config
        self.no_playlist = True
        self.jobs = {}
        self._counter = 0
        self._lock = threading.Lock()
        self._path_lock = threading.Lock()
        self._reserved_paths = set()
        self.ytdlp_cmd = find_ytdlp()
        self.ffmpeg_path = find_ffmpeg()
        self.ffprobe_path = find_ffprobe(self.ffmpeg_path)
        self._remux_queue = RemuxQueue(self._remux_limit)
        # Video yeniden kodlama (h264_nvenc / libx264): ayrı tek slotlu kuyruk
        self._encode_queue = _EncodeQueue()
        self._merge_fmt_cache = {}
        # ffmpeg -encoders sonucu bir kez tespit edilip önbelleklenir (None: bilinmiyor)
        self._nvenc_supported = None
        # ffmpeg -hwaccels (cuda donanımsal çözme) bir kez tespit + önbellek
        self._cuda_hwaccel_supported = None

    def _cfg(self):
        if callable(self.get_config):
            try:
                cfg = self.get_config()
                if isinstance(cfg, dict):
                    return cfg
            except Exception:
                pass
        return {}

    def _debug(self, cfg=None):
        """Detaylı / Debug Log açık mı?"""
        if cfg is None:
            cfg = self._cfg()
        return bool(cfg.get("debug_log", False))

    def _supports_merge_output_format(self, value):
        """yt-dlp bu --merge-output-format değerini kabul ediyor mu? (önbellekli)

        Geçersiz değerde yt-dlp ağa çıkmadan "invalid merge output format"
        hatasıyla hemen çıkar; geçerli değerdeyse başarısız URL çözümlemesine
        düşer. Sonuç yt-dlp süreci başına bir kez ölçülüp önbelleğe alınır.
        """
        anahtar = str(value)
        if anahtar in self._merge_fmt_cache:
            return self._merge_fmt_cache[anahtar]
        ok = False
        if self.ytdlp_cmd:
            try:
                completed = subprocess.run(
                    [
                        *self.ytdlp_cmd,
                        "--simulate",
                        "--skip-download",
                        "--merge-output-format",
                        anahtar,
                        "invalid://streamcapture-format-check",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    env=_utf8_env(),
                    **_run_kwargs()
                )
                cikti = (completed.stdout or "").lower()
                ok = "invalid merge output format" not in cikti
            except Exception:
                ok = False
        self._merge_fmt_cache[anahtar] = ok
        return ok

    def _remux_limit(self):
        cfg = self._cfg()
        try:
            return int(cfg.get("remux_concurrency", DEFAULT_REMUX_CONCURRENCY))
        except (TypeError, ValueError):
            return DEFAULT_REMUX_CONCURRENCY

    def set_no_playlist(self, value):
        """--no-playlist ayarını anında uygular."""
        self.no_playlist = bool(value)

    def _no_playlist(self):
        cfg = self._cfg()
        if "no_playlist" in cfg:
            return bool(cfg.get("no_playlist"))
        return bool(getattr(self, "no_playlist", True))

    @classmethod
    def _job_alive(cls, job):
        """İş gerçekten bitene kadar (süreç ya da remux kuyruğu) True döner."""
        if not job:
            return False
        process = job.get("process")
        if process is not None and process.poll() is None:
            return True
        if job.get("active") or job.get("remux") or job.get("is_alive"):
            return True
        status = str(job.get("status") or "").casefold()
        for anahtar in cls._ALIVE_STATUS_KEYS:
            if anahtar in status:
                return True
        return False

    def active_count(self):
        """Gerçekten bitmemiş indirme/remux sayısı (durum çubuğu için)."""
        with self._lock:
            return sum(1 for job in self.jobs.values() if self._job_alive(job))

    @staticmethod
    def _set_metric(job, key, value):
        """\"-\"/boş değerler son yakalanan metriği ezmesin."""
        if value in (None, "", "-"):
            return
        job[key] = value

    @staticmethod
    def _metrics_snapshot(job):
        duration = job.get("duration_str") or "-"
        if duration == "-" and job.get("active"):
            duration = format_elapsed(job.get("started_at"))
        veri = {
            "status": job.get("status") or "-",
            "size_str": job.get("size_str") or "-",
            "duration_str": duration,
            "bitrate_str": job.get("bitrate_str") or "-",
            "speed_str": job.get("speed_str") or "-",
            "fps_str": job.get("fps_str") or "-",
        }
        if job.get("display_name"):
            veri["name"] = job["display_name"]
        return veri

    @staticmethod
    def _status_key(status):
        text = str(status or "").strip()
        if text.startswith("İndiriliyor"):
            return "İndiriliyor"
        if text.startswith("Kaydediliyor"):
            return "Kaydediliyor"
        if text.startswith("Bekleniyor"):
            return "Bekleniyor"
        return text

    def _emit_status(self, job_id, job, status=None, force=False):
        """Durum + canlı metrikleri bildirir; throttle ~3 kez/saniye."""
        changed = False
        if status is not None and job.get("stop_requested"):
            if status.startswith(
                (
                    "İndiriliyor",
                    "Kaydediliyor",
                    "Başlatılıyor",
                    "Bağlanıyor",
                    "Bekleniyor",
                )
            ):
                status = None
        if status is not None:
            eski = job.get("status")
            job["status"] = status
            if eski is None or self._status_key(eski) != self._status_key(
                status
            ):
                changed = True
        now = time.monotonic()
        last = float(job.get("last_emit") or 0.0)
        if not force and not changed and (now - last) < 0.33:
            return
        job["last_emit"] = now
        payload = self._metrics_snapshot(job)
        try:
            self.on_status(job_id, payload["status"], payload)
        except TypeError:
            try:
                self.on_status(job_id, payload["status"])
            except Exception:
                pass
        except Exception:
            pass

    def _notify_finish(self, job_id, durum, dosya_yolu):
        if callable(self.on_finish):
            try:
                self.on_finish(job_id, durum, dosya_yolu)
            except Exception:
                pass

    def update_ytdlp(self):
        """yt-dlp'yi -U ile günceller. Dönüş: (basari, mesaj)."""
        self.ytdlp_cmd = find_ytdlp()
        if not self.ytdlp_cmd:
            return False, "yt-dlp bulunamadı."
        komut = [*self.ytdlp_cmd, "-U"]
        try:
            completed = subprocess.run(
                komut,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                env=_utf8_env(),
                stdin=subprocess.DEVNULL,
                **_run_kwargs()
            )
        except subprocess.TimeoutExpired:
            return False, "yt-dlp güncellemesi zaman aşımına uğradı."
        except Exception as exc:
            return False, f"yt-dlp güncellenemedi: {exc}"
        satirlar = [
            s.strip()
            for s in (completed.stdout or "").strip().splitlines()
            if s.strip()
        ]
        mesaj = " | ".join(satirlar[-2:]) if satirlar else ""
        if len(mesaj) > 240:
            mesaj = mesaj[-240:]
        basarili = completed.returncode == 0
        if not mesaj:
            mesaj = (
                "Güncelleme tamamlandı."
                if basarili
                else f"yt-dlp hata kodu {completed.returncode}"
            )
        return basarili, mesaj

    # --------------------------------------------------------------- ffprobe
    def _run_ffprobe(self, path, deep=False, timeout=45):
        """ffprobe ile medya bilgisi toplar; ffprobe yoksa/başarısızsa None.

        deep=False: hızlı kodek/çözünürlük/start_time taraması (remux öncesi).
        deep=True : süre + bitrate dahil tam tarama (finalize sonrası).
        """
        if not self.ffprobe_path or not path or not os.path.isfile(path):
            return None
        if deep:
            komut = [
                self.ffprobe_path,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                path,
            ]
        else:
            komut = [
                self.ffprobe_path,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_entries",
                "stream=codec_name,codec_type,height,width,avg_frame_rate,"
                "r_frame_rate,start_time,bit_rate,duration,color_transfer:"
                "format=duration,bit_rate",
                path,
            ]
        try:
            completed = subprocess.run(
                komut,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **_run_kwargs()
            )
        except Exception:
            return None
        if completed.returncode != 0:
            return None
        try:
            data = json.loads(completed.stdout or "{}")
        except Exception:
            return None
        if not isinstance(data, dict):
            return None

        info = {
            "video_codec": "",
            "video_name": "",
            "video_height": 0,
            "video_width": 0,
            "video_fps": 0.0,
            "video_start": None,
            "video_color_transfer": "",
            "audio_codec": "",
            "audio_name": "",
            "audio_start": None,
            "duration": 0.0,
            "bitrate": 0.0,
            "has_video": False,
            "has_audio": False,
        }
        for stream in data.get("streams") or []:
            if not isinstance(stream, dict):
                continue
            tur = str(stream.get("codec_type") or "").lower()
            sure_stream = _to_float(stream.get("duration"))
            if sure_stream and sure_stream > 0 and not info["duration"]:
                info["duration"] = sure_stream
            if tur == "video" and not info["has_video"]:
                info["has_video"] = True
                (
                    info["video_codec"],
                    info["video_name"],
                ) = _normalize_vcodec(stream.get("codec_name"))
                try:
                    info["video_height"] = int(stream.get("height") or 0)
                    info["video_width"] = int(stream.get("width") or 0)
                except (TypeError, ValueError):
                    pass
                fps = _parse_fraction(stream.get("avg_frame_rate"))
                if fps <= 0:
                    fps = _parse_fraction(stream.get("r_frame_rate"))
                info["video_fps"] = fps
                info["video_start"] = _parse_start_time(stream.get("start_time"))
                info["video_color_transfer"] = str(
                    stream.get("color_transfer") or ""
                ).strip().lower()
            elif tur == "audio" and not info["has_audio"]:
                info["has_audio"] = True
                (
                    info["audio_codec"],
                    info["audio_name"],
                ) = _normalize_acodec(stream.get("codec_name"))
                info["audio_start"] = _parse_start_time(stream.get("start_time"))
                if not info["bitrate"]:
                    info["bitrate"] = _to_float(stream.get("bit_rate")) or 0.0

        fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
        if fmt:
            sure = _to_float(fmt.get("duration"))
            if sure and sure > 0:
                info["duration"] = sure
            bitrate = _to_float(fmt.get("bit_rate"))
            if bitrate and bitrate > 0:
                info["bitrate"] = bitrate
        return info

    # -------------------------------------------------------------- formatlar
    def _format_command_prefix(self, converted, referer, origin):
        """yt-dlp metadata/indirme komutlarının ortak başlangıcı."""
        komut = [
            *self.ytdlp_cmd,
            "--no-warnings",
            "--no-check-certificates",
            "--user-agent",
            USER_AGENT,
        ]
        if self._no_playlist():
            komut.append("--no-playlist")
        if not converted and referer:
            komut.extend(["--referer", referer])
            origin_header = origin
            if not origin_header:
                parsed = urlparse(referer)
                if parsed.scheme and parsed.netloc:
                    origin_header = f"{parsed.scheme}://{parsed.netloc}"
            if origin_header:
                komut.extend(["--add-header", f"Origin: {origin_header}"])
        if self.ffmpeg_path:
            komut.extend(["--ffmpeg-location", os.path.dirname(self.ffmpeg_path)])
        return komut

    def get_formats(self, raw_url, referer="", origin=""):
        """yt-dlp -J ile kalite listesini döndürür (indirmeden).

        Liste: video+ses kodeğini ve yaklaşık TOPLAM bitrate'i doğru gösterir;
        sona en iyi orijinal ses akışı ("Sadece Ses") eklenir.
        """
        if not self.ytdlp_cmd:
            return {"error": "yt-dlp bulunamadı", "formats": []}
        url_raw = str(raw_url or "").strip()
        if not url_raw:
            return {"error": "Boş link", "formats": []}

        url, auto_name, converted = normalize_url(url_raw)
        komut = [
            *self._format_command_prefix(converted, referer, origin),
            "--skip-download",
            "-J",
            url,
        ]
        try:
            completed = subprocess.run(
                komut,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=18,
                env=_utf8_env(),
                stdin=subprocess.DEVNULL,
                **_run_kwargs()
            )
        except subprocess.TimeoutExpired:
            return {"error": "Zaman aşımı (yt-dlp yanıt vermedi)", "formats": []}
        except Exception as exc:
            return {"error": f"yt-dlp çalıştırılamadı: {exc}", "formats": []}

        if completed.returncode != 0:
            satirlar = (completed.stderr or "").strip().splitlines()
            kisa = (
                satirlar[-1]
                if satirlar
                else f"yt-dlp hata kodu {completed.returncode}"
            )
            return {"error": kisa[:200], "formats": []}

        try:
            data = json.loads(completed.stdout or "{}")
        except Exception:
            return {"error": "yt-dlp çıktısı okunamadı", "formats": []}
        if not isinstance(data, dict):
            return {"error": "yt-dlp çıktısı okunamadı", "formats": []}

        ham_formatlar = data.get("formats") or []

        # 1) En iyi orijinal ses-only akışı (yeniden kodlama olmadan)
        audio_candidates = []
        for f in ham_formatlar:
            if not isinstance(f, dict):
                continue
            fid = f.get("format_id")
            if fid in (None, ""):
                continue
            vcodec = str(f.get("vcodec") or "none").lower()
            acodec = str(f.get("acodec") or "none").lower()
            if vcodec != "none" or acodec == "none":
                continue
            abr = _to_float(f.get("abr")) or _to_float(f.get("tbr")) or 0.0
            ext = str(f.get("ext") or "").lower()
            ak, aname = _normalize_acodec(f.get("acodec"))
            audio_candidates.append(
                {
                    "id": str(fid),
                    "abr": abr,
                    "ext": ext,
                    "acodec": ak,
                    "aname": aname,
                    "rank": _audio_format_rank(ext, ak),
                }
            )
        container_mode = str(self._cfg().get("container_mode") or "auto").lower()
        mp4_oncelik = container_mode in ("mp4_first", "force_mp4")
        best_audio = None
        if audio_candidates:
            best_audio = sorted(
                audio_candidates,
                key=lambda x: (x["abr"], x["rank"]),
                reverse=True,
            )[0]
        # MP4 öncelikli modda ses için AAC/m4a akışı tercih edilir
        best_audio_mp4a = None
        mp4a_adaylar = [
            c
            for c in audio_candidates
            if c["acodec"] == "aac" or c["ext"] == "m4a"
        ]
        if mp4a_adaylar:
            best_audio_mp4a = sorted(
                mp4a_adaylar,
                key=lambda x: (x["abr"], x["rank"]),
                reverse=True,
            )[0]

        # 2) Video seçenekleri: gerçek eşleşme (video + ses kodeği, toplam tbr)
        en_iyiler = {}
        for f in ham_formatlar:
            if not isinstance(f, dict):
                continue
            vcodec_raw = f.get("vcodec")
            vcodec = str(vcodec_raw or "none").lower()
            height = f.get("height") or 0
            if vcodec == "none" or height <= 0:
                continue
            fid = f.get("format_id")
            if fid in (None, ""):
                continue
            fid = str(fid)
            acodec_raw = f.get("acodec")
            acodec = str(acodec_raw or "none").lower()
            ses_var = acodec != "none"
            vcodec_key, vcodec_name = _normalize_vcodec(vcodec_raw)
            tbr = _to_float(f.get("tbr")) or 0.0
            video_tbr = 0.0
            ses_tbr = 0.0
            if ses_var:
                secici = fid
                ak, aname = _normalize_acodec(acodec_raw)
                toplam = tbr
            else:
                ses_kaynak = best_audio
                if mp4_oncelik and best_audio_mp4a:
                    # avc1 + mp4a (H.264+AAC) çifti: gereksiz re-encode olmasın
                    ses_kaynak = best_audio_mp4a
                if ses_kaynak:
                    ak, aname = ses_kaynak["acodec"], ses_kaynak["aname"]
                    secici = f"{fid}+{ses_kaynak['id']}"
                    ses_tbr = ses_kaynak["abr"]
                else:
                    ak, aname = "", ""
                    secici = f"{fid}+bestaudio/{fid}"
                video_tbr = tbr
                toplam = tbr + ses_tbr
            fps_raw = _to_float(f.get("fps")) or 0.0
            fps = 60 if 55 <= fps_raw <= 62 else int(round(fps_raw))
            height_int = int(height)
            anahtar = (height_int, fps)
            aday = {
                "id": secici,
                "label": (
                    f"{height_int}p{fps}" if fps >= 45 else f"{height_int}p"
                ),
                "height": height_int,
                "fps": fps,
                "tbr": toplam,
                "video_codec": vcodec_key,
                "video_name": vcodec_name,
                "audio_codec": ak,
                "audio_name": aname,
                "ses_var": ses_var,
                "video_tbr": video_tbr,
                "audio_tbr": ses_tbr,
            }
            mevcut = en_iyiler.get(anahtar)
            if self._better_video_candidate(aday, mevcut, mp4_oncelik):
                en_iyiler[anahtar] = aday

        secenekler = sorted(
            en_iyiler.values(),
            key=lambda x: (x["height"], x["fps"], x["tbr"]),
            reverse=True,
        )

        format_listesi = [
            {
                "id": "",
                "label": "En İyi (Otomatik)",
                "height": 99999,
                "fps": 0,
                "tbr": 0,
                "detail": "Otomatik en yüksek",
            }
        ]
        for item in secenekler:
            format_listesi.append(
                {
                    "id": item["id"],
                    "label": item["label"],
                    "height": item["height"],
                    "fps": item["fps"],
                    "tbr": item["tbr"],
                    "detail": _format_video_detail(
                        item["tbr"],
                        item["video_name"],
                        item["audio_name"],
                        item["video_tbr"],
                        item["audio_tbr"],
                    ),
                }
            )

        # 3) "Sadece Ses": en iyi orijinal ses akışı, doğal konteynerle
        if best_audio:
            ext_label = (best_audio["ext"] or "ses").upper()
            abr = best_audio["abr"]
            detay_parcalar = []
            if abr > 0:
                if abr >= 1000:
                    detay_parcalar.append(f"~{abr / 1000.0:.1f} Mbps")
                else:
                    detay_parcalar.append(f"~{int(round(abr))} kbps")
            if best_audio["aname"]:
                detay_parcalar.append(best_audio["aname"])
            detay_parcalar.append("orijinal ses")
            format_listesi.append(
                {
                    "id": best_audio["id"],
                    "label": f"Sadece Ses ({ext_label})",
                    "height": 0,
                    "fps": 0,
                    "tbr": abr,
                    "detail": " • ".join(detay_parcalar),
                    "audio": True,
                }
            )
            # MP3 seçeneği: her zaman 320k yeniden kodlanarak .mp3 üretilir
            mp3_detay = ["MP3 320k (yeniden kodlar)"]
            if abr > 0:
                if abr >= 1000:
                    mp3_detay.insert(0, f"~{abr / 1000.0:.1f} Mbps kaynak")
                else:
                    mp3_detay.insert(0, f"~{int(round(abr))} kbps kaynak")
            format_listesi.append(
                {
                    "id": best_audio["id"],
                    "label": "Sadece Ses (MP3 320k)",
                    "height": 0,
                    "fps": 0,
                    "tbr": abr,
                    "detail": " • ".join(mp3_detay),
                    "audio": True,
                    "audioFormat": "mp3",
                }
            )

        is_live = bool(data.get("is_live"))
        kanal = str(data.get("uploader") or data.get("channel") or "").strip()
        baslik_ham = str(data.get("title") or "").strip()
        if auto_name:
            ad_kaynak = auto_name
        elif is_live and kanal:
            # Canlı yayında yayıncı/kanal adı
            ad_kaynak = kanal
        else:
            # VOD / YouTube / YouTube Music: yt-dlp metadatasındaki gerçek başlık
            ad_kaynak = baslik_ham

        return {
            "title": sanitize_filename(ad_kaynak or "", "yayin"),
            "url": url,
            "is_live": is_live,
            "formats": format_listesi,
        }

    @staticmethod
    def _better_video_candidate(aday, mevcut, prefer_h264=False):
        """Aynı (yükseklik, fps) için daha iyi video adayını seçer."""
        if mevcut is None:
            return True
        if prefer_h264:
            aday_h264 = aday.get("video_codec") == "h264"
            mevcut_h264 = mevcut.get("video_codec") == "h264"
            if aday_h264 != mevcut_h264:
                return aday_h264
        if aday["tbr"] != mevcut["tbr"]:
            return aday["tbr"] > mevcut["tbr"]
        if aday["ses_var"] != mevcut["ses_var"]:
            return bool(aday["ses_var"])
        sirala = {"h264": 4, "hevc": 3, "vp9": 2, "av1": 1}
        return sirala.get(aday["video_codec"], 0) > sirala.get(
            mevcut["video_codec"], 0
        )

    # ---------------------------------------------------------------- start
    @staticmethod
    def _ffmpeg_input_args(cfg):
        """FFmpeg indirici için -i ÖNCESİNE eklenecek HTTP bayrakları."""
        args = []
        if cfg.get("http_keepalive_off"):
            args += ["-http_persistent", "0"]
        if cfg.get("auto_reconnect"):
            args += [
                "-reconnect",
                "1",
                "-reconnect_streamed",
                "1",
                "-reconnect_delay_max",
                "2",
            ]
        return args

    @staticmethod
    def _label_height(format_label):
        """Format etiketinden yüksekliği çıkarır ('1080p60' -> 1080); yoksa 0."""
        m = re.search(r"(\d{3,4})p", str(format_label or ""))
        if not m:
            return 0
        try:
            return int(m.group(1))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _mp4_first_selector(height=None):
        """MP4 Öncelikli mod: avc1 + mp4a akışlarını tercih eden format.

        height verilirse önce TAM eşleşme ([height=H]) aranır: 1080p varsa
        doğrudan kayıpsız H.264+AAC iner; 1440p/2160p gibi H.264 olmayan
        kalitelerde çözünürlük düşürülmez (tam yükseklik bulunamazsa
        [height<=H] adımına inilir).
        """
        if height:
            h = int(height)
            return (
                f"bestvideo[vcodec^=avc1][height={h}]"
                "+bestaudio[acodec^=mp4a]/"
                f"bestvideo[vcodec^=avc1][height={h}]+bestaudio/"
                f"bestvideo[height={h}]+bestaudio[acodec^=mp4a]/"
                f"bestvideo[height={h}]+bestaudio/"
                f"bestvideo[vcodec^=avc1][height<={h}]"
                "+bestaudio[acodec^=mp4a]/"
                f"bestvideo[height<={h}]+bestaudio/"
                f"best[height<={h}]"
            )
        return (
            "bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
            "bestvideo[vcodec^=avc1]+bestaudio/"
            "best[vcodec^=avc1][acodec^=mp4a]/best"
        )

    def start(
        self,
        raw_url,
        output_dir,
        custom_name="",
        referer="",
        origin="",
        format_id="",
        format_label="",
        audio_only=False,
        container_mode=None,
        audio_format=None,
    ):
        if not self.ytdlp_cmd:
            self.on_log(
                "SİSTEM",
                "yt-dlp bulunamadı. C:\\yt-dlp\\yt-dlp.EXE PATH'te olmalı.",
                "error",
            )
            return None

        url_raw = str(raw_url or "").strip()
        if not url_raw:
            self.on_log("SİSTEM", "Boş link gönderildi.", "error")
            return None

        if not output_dir:
            self.on_log("SİSTEM", "Kayıt klasörü geçersiz.", "error")
            return None

        url, auto_name, converted_from_mmcdn = normalize_url(url_raw)
        if converted_from_mmcdn:
            self.on_log(
                "SİSTEM", f"mmcdn akış linki sayfaya çevrildi: {url}", "info"
            )

        with self._lock:
            self._counter += 1
            job_id = f"is{self._counter}"

        base_hint = sanitize_filename(custom_name or auto_name or "", "")
        display_name = base_hint or f"yayin_{job_id}"
        ses_only = bool(audio_only) or str(format_label or "").lower().startswith(
            "sadece ses"
        )

        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as exc:
            self.on_log(
                "SİSTEM", f"Kayıt klasörü oluşturulamadı: {exc}", "error"
            )
            return None

        # Canlı yayınlarda (HLS/LL-HLS) geçici kayıt HER ZAMAN .ts (MPEG-TS)
        # olsun: elektrik kesintisi/ani çökmede inen kısım bozulmaz.
        url_low = url.lower()
        hls_kaynak = (
            "m3u8" in url_low
            or "chaturbate.com" in url_low
            or "mmcdn.com" in url_raw.lower()
        )
        sablon_ek = "ts" if hls_kaynak else "%(ext)s"
        cikti_sablonu = os.path.join(
            output_dir, f".tmp_{job_id}_%(epoch)s_raw.{sablon_ek}"
        )

        cfg = self._cfg()
        debug = self._debug(cfg)
        komut = [
            *self.ytdlp_cmd,
            "--hls-use-mpegts",
            "--no-part",
            "--newline",
            "--no-check-certificates",
            "--retries",
            "10",
            "--fragment-retries",
            "10",
            "--user-agent",
            USER_AGENT,
        ]

        if self._no_playlist():
            komut.append("--no-playlist")

        # Format seçimi: kullanıcı seçtiyse o, yoksa konteyner/ses moduna göre
        cfg_mode = str(cfg.get("container_mode") or "auto").lower()
        if cfg_mode not in CONTAINER_MODES:
            cfg_mode = "auto"
        container_mode = str(container_mode or cfg_mode).lower()
        if container_mode not in CONTAINER_MODES:
            container_mode = cfg_mode
        cfg_audio = str(cfg.get("audio_format") or "auto").lower()
        if cfg_audio not in AUDIO_FORMATS:
            cfg_audio = "auto"
        audio_format = str(audio_format or cfg_audio).lower()
        if audio_format not in AUDIO_FORMATS:
            audio_format = cfg_audio

        secili_format = str(format_id or "").strip()
        mp4_modu = container_mode in ("mp4_first", "force_mp4")
        mp4_sort = ""
        if ses_only:
            if not secili_format and (
                audio_format == "m4a"
                or (audio_format == "auto" and mp4_modu)
            ):
                # AAC/m4a ses akışı tercih edilir (mp4a)
                secili_format = (
                    "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best"
                )
        elif mp4_modu:
            hedef_h = self._label_height(format_label)
            if hls_kaynak and secili_format:
                # Canlı HLS: kullanıcı formatı korunur
                pass
            elif hedef_h:
                # VOD: eklentiden 616+251 (VP9+Opus) gelse bile tam aynı
                # yükseklikte H.264+AAC seçilir; çözünürlük düşürülmez.
                secili_format = self._mp4_first_selector(hedef_h)
            else:
                # "En İyi (Otomatik)": en yüksek çözünürlük korunur, aynı
                # çözünürlükte H.264+AAC tercih edilir (düşük çözünürlüklü
                # H.264'e düşmemek için sıralama yönergesi kullanılır).
                secili_format = ""
                mp4_sort = "res,vcodec:h264,acodec:m4a"
        if secili_format:
            komut.extend(["-f", secili_format])
        if mp4_sort:
            komut.extend(["-S", mp4_sort])

        komut.extend(["-o", cikti_sablonu])

        # HLS/LL-HLS: geçici dosya gerçekten .ts (MPEG-TS) kalsın.
        # - --hls-use-mpegts: HLS indiricileri mpegts içerik yazar.
        # - --merge-output-format: ayrı video+ses birleştirilirken çıktı adı
        #   ".ts.mp4" olmasın (bkz. _HLS_MERGE_OUTPUT_FORMAT açıklaması).
        # - ffmpeg_o:-f mpegts: harici ffmpeg indirici (FFmpegFD) çıktısı
        #   uzantıdan bağımsız olarak kesin MPEG-TS olsun.
        if hls_kaynak:
            if self._supports_merge_output_format(_HLS_MERGE_OUTPUT_FORMAT):
                komut.extend(
                    ["--merge-output-format", _HLS_MERGE_OUTPUT_FORMAT]
                )
            komut.extend(["--downloader-args", "ffmpeg_o:-f mpegts"])

        if self.ffmpeg_path:
            komut.extend(
                ["--ffmpeg-location", os.path.dirname(self.ffmpeg_path)]
            )

        # yt-dlp, -q KULLANILMAZ (ilerleme/hata satırları görünsün).
        # FFmpeg gürültüsü: varsayılan modda -loglevel warning -stats,
        # debug modda hiç dokunma (tam verbose).
        if not debug:
            komut.extend(
                ["--downloader-args", "ffmpeg:-loglevel warning -stats"]
            )
        ffmpeg_input_args = self._ffmpeg_input_args(cfg)
        if ffmpeg_input_args:
            komut.extend(
                [
                    "--downloader-args",
                    "ffmpeg_i:" + " ".join(ffmpeg_input_args),
                ]
            )

        if not converted_from_mmcdn and referer:
            komut.extend(["--referer", referer])
            origin_header = origin
            if not origin_header:
                parsed = urlparse(referer)
                if parsed.scheme and parsed.netloc:
                    origin_header = f"{parsed.scheme}://{parsed.netloc}"
            if origin_header:
                komut.extend(["--add-header", f"Origin: {origin_header}"])

        komut.append(url)

        try:
            process = subprocess.Popen(
                komut,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=_utf8_env(),
                **_popen_kwargs()
            )
        except Exception as exc:
            self.on_log(job_id, f"yt-dlp başlatılamadı: {exc}", "error")
            self.on_status(job_id, "Başlatılamadı")
            return None

        job = {
            "process": process,
            "stop_requested": False,
            "stopped": False,
            "stop_worker_started": False,
            "stop_done": threading.Event(),
            "active": True,
            "is_alive": True,
            "is_ffmpeg": False,
            "remux": False,
            "raw_path": None,
            "output_path": None,
            "name": display_name,
            "display_name": None,
            "base_name": base_hint,
            "auto_name": auto_name or "",
            "audio_only": ses_only,
            "meta_title": "",
            "url": url,
            "referer": referer or "",
            "origin": origin or "",
            "format_id": format_id or "",
            "format_label": format_label or "",
            "container_mode": container_mode,
            "audio_format": audio_format,
            "output_dir": output_dir,
            "exit_code": None,
            "status": "Başlatılıyor...",
            "size_str": "-",
            "duration_str": "-",
            "bitrate_str": "-",
            "speed_str": "-",
            "fps_str": "-",
            "started_at": time.time(),
            "last_emit": 0.0,
        }
        with self._lock:
            self.jobs[job_id] = job

        kalite_notu = f" [Kalite: {format_label}]" if format_label else ""
        self.on_log(job_id, f"İndirme başlatıldı{kalite_notu}: {url}", "info")
        self.on_log(
            job_id,
            "Konteyner modu: "
            + container_mode
            + (f" · ses formatı: {audio_format}" if ses_only else "")
            + (f" · format: {secili_format}" if secili_format else ""),
            "info",
        )
        self._emit_status(job_id, job, "Başlatılıyor...", force=True)
        threading.Thread(
            target=self._watch, args=(job_id, job), daemon=True
        ).start()

        return {
            "id": job_id,
            "name": display_name,
            "status": "Başlatılıyor...",
            "url": url,
        }

    # ---------------------------------------------------------------- izleme
    @staticmethod
    def _tree_pids(job):
        """İşin bilinen alt süreç PID'leri (durdurma anında yakalananlar)."""
        pids = job.get("tree_pids") or []
        return [int(p) for p in pids if p]

    def _watch(self, job_id, job):
        """yt-dlp/ffmpeg çıktısını okur; boru kapansa bile sonlandırmayı garanti eder."""
        process = job["process"]
        line_q = queue.Queue()

        def _reader():
            try:
                for raw_line in process.stdout:
                    line_q.put(raw_line)
            except Exception:
                pass
            finally:
                try:
                    process.stdout.close()
                except Exception:
                    pass
                line_q.put(None)

        threading.Thread(target=_reader, daemon=True).start()
        try:
            idle_after_dead = 0.0
            while True:
                try:
                    raw_line = line_q.get(timeout=0.4)
                except queue.Empty:
                    if process.poll() is None:
                        continue
                    # Ana süreç bitti; stdout borusunu açık tutan torun
                    # (ör. ffmpeg) kaldı mı? Kaldıysa okumaya devam et.
                    pids = self._tree_pids(job)
                    if not pids:
                        pids = [
                            pid for pid, _ in _descendant_processes(process.pid)
                        ]
                        job["tree_pids"] = pids
                    if any(_pid_alive(pid) for pid in pids):
                        idle_after_dead = 0.0
                        continue
                    idle_after_dead += 0.4
                    if idle_after_dead >= 1.2:
                        # Boru hâlâ kapanmadı (miras kalmış handle); bitir.
                        break
                    continue
                if raw_line is None:
                    break
                idle_after_dead = 0.0
                line = (raw_line or "").strip()
                if not line:
                    continue
                self._handle_line(job_id, job, line)
        except Exception as exc:
            self.on_log(job_id, f"Çıktı okunurken hata: {exc}", "error")
        finally:
            try:
                code = process.wait(timeout=5)
            except Exception:
                code = process.poll()
                if code is None:
                    code = -1
            job["exit_code"] = code
            try:
                self._after_process(job_id, job, code)
            except Exception as exc:
                self.on_log(
                    job_id, f"Sonlandırma sırasında hata: {exc}", "error"
                )
                self._finish_job(job_id, job, "Hata (Loga bak)", None)

    def _handle_line(self, job_id, job, line):
        """yt-dlp/ffmpeg çıktı satırını işler (olay + durum + metrik)."""
        debug = self._debug()
        # Hatalar her modda görünür.
        if "ERROR:" in line or "403" in line or "Traceback" in line:
            self.on_log(job_id, line[:500], "error")
            return
        if "Found duplicated MOOV Atom" in line:
            return
        if job.get("stop_requested") and (
            "Retrying" in line or "Will retry" in line
        ):
            self.on_log(job_id, line[:200], "info")
            return

        dest_match = _DEST_PATTERN.search(line)
        if dest_match:
            job["raw_path"] = dest_match.group(1).strip().strip('"')
            if debug:
                self.on_log(job_id, line[:300], "normal")
            self._emit_status(job_id, job, "Kaydediliyor", force=True)
            return

        if _is_ffmpeg_stats_line(line):
            self._handle_ffmpeg_line(job_id, job, line)
            return

        if _SLEEP_PATTERN.search(line):
            m = _SLEEP_PATTERN.search(line)
            try:
                sn = int(round(float(m.group(1).replace(",", "."))))
            except (TypeError, ValueError, AttributeError):
                sn = 0
            if sn > 0:
                self.on_log(
                    job_id, f"Bekleniyor ({sn} sn) — sunucu isteği", "info"
                )
                self._emit_status(job_id, job, f"Bekleniyor ({sn} sn)")
                return

        if "[Merger]" in line or "Merging formats" in line:
            self.on_log(job_id, line[:300], "normal")
            self._emit_status(job_id, job, "Birleştiriliyor", force=True)
            return

        if line.startswith("[info]"):
            m = _INFO_TITLE.match(line)
            if m and not job.get("meta_title"):
                job["meta_title"] = m.group(1).strip()[:150]
            if debug:
                self.on_log(job_id, line[:300], "normal")
            return

        if line.startswith("[download]"):
            if self._handle_ytdlp_progress(job_id, job, line):
                return
            if debug:
                self.on_log(job_id, line[:300], "normal")
            return

        if line.startswith(("[youtube", "[playlist]")):
            if debug:
                self.on_log(job_id, line[:300], "normal")
            return

        # Gürültü filtresi (debug kapalıyken LL-HLS/ffmpeg selini gizle)
        if not debug and _is_ffmpeg_noise(line):
            return
        self.on_log(job_id, line[:400], "normal")

    def _handle_ffmpeg_line(self, job_id, job, line):
        """ffmpeg canlı istatistik satırından süre/bitrate/fps çıkarır."""
        size_m = _FF_SIZE.search(line)
        time_m = _FF_TIME.search(line)
        bitrate_m = _FF_BITRATE.search(line)
        speed_m = _FF_SPEED.search(line)
        fps_m = _FF_FPS.search(line)
        if size_m:
            self._set_metric(job, "size_str", format_size(size_m.group(1)))
        if time_m:
            self._set_metric(
                job, "duration_str", format_duration(time_m.group(1))
            )
        if bitrate_m:
            self._set_metric(
                job, "bitrate_str", format_bitrate(bitrate_m.group(1))
            )
        if speed_m:
            self._set_metric(job, "speed_str", format_speed(speed_m.group(1)))
        if fps_m:
            self._set_metric(job, "fps_str", format_fps(fps_m.group(1)))
        # Varsayılan modda ham istatistik satırları loga basılmaz (sadece
        # metrikler güncellenir); debug modda tamamı loga düşer.
        if self._debug():
            self.on_log(job_id, line[-240:], "normal")
        self._emit_status(job_id, job, "Kaydediliyor")

    def _handle_ytdlp_progress(self, job_id, job, line):
        """yt-dlp [download] ilerleme satırı; işlendiyse True döner."""
        progress = _YT_PROGRESS.search(line)
        if not progress:
            return False
        yuzde = progress.group(1) or ""
        boyut = progress.group(2) or ""
        hiz = progress.group(3) or ""
        if not hiz:
            speed_match = _YT_SPEED.search(line)
            if speed_match:
                hiz = speed_match.group(1)
        if not (yuzde or boyut or hiz):
            return False
        if boyut:
            self._set_metric(job, "size_str", format_size(boyut))
        if hiz:
            self._set_metric(job, "speed_str", format_speed(hiz))
        if yuzde:
            if not yuzde.endswith("%"):
                yuzde += "%"
            durum = f"İndiriliyor {yuzde}"
            hiz_str = format_speed(hiz) if hiz else "-"
            if hiz_str and hiz_str != "-":
                durum += f" • {hiz_str}"
            self._emit_status(job_id, job, durum)
        else:
            self._emit_status(job_id, job, "İndiriliyor")
        return True

    @staticmethod
    def _guess_raw_path(output_dir, job_id):
        """Destination satırı yakalanamadıysa geçici ham dosyayı arar."""
        if not output_dir or not os.path.isdir(output_dir):
            return None
        prefix = f".tmp_{job_id}_"
        candidates = []
        try:
            entries = os.listdir(output_dir)
        except OSError:
            return None
        for entry in entries:
            if not entry.startswith(prefix):
                continue
            if "_raw." not in entry:
                continue
            full = os.path.join(output_dir, entry)
            try:
                candidates.append((os.path.getmtime(full), full))
            except OSError:
                continue
        if not candidates:
            return None
        candidates.sort()
        return candidates[-1][1]

    def _job_parts(self, output_dir, job_id):
        """Klasörde kalmış ayrı format parçalarını (video, ses) bulur.

        yt-dlp ayrı video+ses indirirken birleştirme kesilirse
        `.tmp_<id>_..._raw.f<num>.<ext>` dosyaları kalır. Dönüş:
        (video_path | None, audio_path | None)
        """
        if not output_dir or not os.path.isdir(output_dir):
            return None, None
        prefix = f".tmp_{job_id}_"
        desen = re.compile(r"\.f[0-9A-Za-z_-]+\.([A-Za-z0-9]{2,5})$")
        ses_uzantilari = (
            ".m4a", ".opus", ".mp3", ".ogg", ".oga", ".aac", ".wav", ".mka",
        )
        videolar = []
        sesler = []
        try:
            entries = os.listdir(output_dir)
        except OSError:
            return None, None
        for entry in entries:
            if not entry.startswith(prefix):
                continue
            if not desen.search(entry):
                continue
            full = os.path.join(output_dir, entry)
            try:
                size = os.path.getsize(full)
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            if size <= 0:
                continue
            ext = os.path.splitext(entry)[1].lower()
            if ext in ses_uzantilari:
                sesler.append((mtime, full))
                continue
            if ext == ".webm":
                # .webm hem video hem ses olabilir: ffprobe ile ayır
                info = self._run_ffprobe(full, deep=False, timeout=15)
                if info and not info.get("has_video") and info.get("has_audio"):
                    sesler.append((mtime, full))
                else:
                    videolar.append((mtime, full))
                continue
            videolar.append((mtime, full))
        videolar.sort()
        sesler.sort()
        video = videolar[-1][1] if videolar else None
        ses = sesler[-1][1] if sesler else None
        return video, ses

    def _wait_stop_done(self, job, timeout=15.0):
        """Durdurma aktifken temiz kapatma + taskkill fallback'inin bitmesini
        bekler; finalize/remux alt süreçlerle yarışmasın."""
        if not job:
            return
        if not (job.get("stop_requested") or job.get("stopped")):
            return
        event = job.get("stop_done")
        if not isinstance(event, threading.Event):
            return
        if not job.get("stop_worker_started"):
            return
        try:
            event.wait(timeout=timeout)
        except Exception:
            pass

    # ------------------------------------------------------------- sonlandırma
    def _after_process(self, job_id, job, code):
        """İndirme süreci bittikten sonra tek ortak finalize akışına girer."""
        # Durdurma sırasında finalize, _graceful_stop_worker (taskkill dahil)
        # tamamlanmadan başlamasın (remux ↔ taskkill yarışı önlenir).
        self._wait_stop_done(job)
        output_dir = job.get("output_dir") or ""
        audio_only = bool(job.get("audio_only"))
        raw_path = job.get("raw_path")
        if not raw_path or not os.path.isfile(raw_path):
            raw_path = self._guess_raw_path(output_dir, job_id)
            if raw_path:
                job["raw_path"] = raw_path
        # Birleştirme yarıda kalmış olabilir: kalan .f<id> video/ses parçaları
        if not audio_only:
            parca_video, parca_ses = self._job_parts(output_dir, job_id)
            if parca_video and parca_ses:
                job["raw_path"] = parca_video
                job["merge_audio"] = parca_ses
                raw_path = parca_video
                self.on_log(
                    job_id,
                    "Yarım kalmış birleştirme algılandı: video ve ses "
                    "parçaları birlikte birleştirilecek.",
                    "warning",
                )
            elif parca_video and (
                not raw_path or not os.path.isfile(raw_path)
            ):
                raw_path = parca_video
                job["raw_path"] = parca_video
            elif parca_ses and (
                not raw_path or not os.path.isfile(raw_path)
            ):
                raw_path = parca_ses
                job["raw_path"] = parca_ses
        raw_size = 0
        if raw_path and os.path.isfile(raw_path):
            try:
                raw_size = os.path.getsize(raw_path)
            except OSError:
                raw_size = 0
        stopped = bool(job.get("stop_requested") or job.get("stopped"))
        if raw_path and raw_size > 0:
            # .tmp_..._raw.* mevcut ve >0 bayt: her durumda kurtarma akışı
            job["remux"] = True
            plan = self._plan_finalize(job_id, job)
            if not plan:
                return
            if plan.get("need_ffmpeg") and plan.get("zorla_kodla"):
                # Video yeniden kodlama (h264_nvenc / libx264): ayrı tek slotlu
                # dönüştürme kuyruğu; RemuxQueue slotunu işgal etmez.
                self._emit_status(
                    job_id, job, "Kuyrukta (Dönüştürme)", force=True
                )
                self._encode_queue.submit(
                    lambda: self._finalize_job(job_id, job, plan)
                )
            elif plan.get("need_ffmpeg"):
                # -c copy remux (canlı .ts -> .mp4, .mkv...) ve ses-only
                # (.mp3 / .m4a) işleri RemuxQueue (remux_concurrency) içinde.
                self._emit_status(job_id, job, "Kuyrukta (Remux)", force=True)
                self._remux_queue.submit(
                    lambda: self._finalize_job(job_id, job, plan)
                )
            else:
                # Sadece dosya taşıma: hiçbir kuyruğa girmeden anında çalışır.
                self._finalize_job(job_id, job, plan)
            return
        # Diske yazılan veri yok; aynı ortak finalize akışı durumu belirler
        self._finalize_job(job_id, job)

    def _plan_finalize(self, job_id, job):
        """Finalize planını hazırlar: konteyner/uzantı/dosya adı ve kuyruk kararı.

        .tmp_..._raw.* dosyası >0 bayt ise karar üretilir; disk verisi yoksa iş
        bitirilir ve None döner. Dönen sözlük `_finalize_job` için gereken tüm
        kararları taşır:
        - need_ffmpeg: False ise yalnızca dosya taşınır (kuyruğa girmez)
        - zorla_kodla: force_mp4 + uyumsuz video (h264_nvenc / libx264)
        """
        cfg = self._cfg()
        debug = self._debug(cfg)
        raw_path = job.get("raw_path")
        output_dir = job.get("output_dir") or ""
        code = job.get("exit_code")
        if code is None:
            code = 0
        stopped = bool(job.get("stop_requested") or job.get("stopped"))
        audio_only = bool(job.get("audio_only"))

        raw_size = 0
        if raw_path and os.path.isfile(raw_path):
            try:
                raw_size = os.path.getsize(raw_path)
            except OSError:
                raw_size = 0

        if not raw_path or raw_size <= 0:
            if stopped:
                self.on_log(
                    job_id,
                    "Kayıt kullanıcı tarafından durduruldu; "
                    "diske yazılan veri bulunamadı.",
                    "info",
                )
                self._finish_job(job_id, job, "Durduruldu", None)
            else:
                self.on_log(
                    job_id,
                    f"İndirme tamamlanamadı (çıkış kodu {code}); "
                    "diske yazılan veri bulunamadı.",
                    "error",
                )
                self._finish_job(
                    job_id, job, "Hata (Veri alınamadı)", None
                )
            return None
        if code != 0 and not stopped:
            mb = raw_size / (1024 * 1024)
            self.on_log(
                job_id,
                f"Yayın kesildi/bitti (çıkış kodu {code}); kaydedilen "
                f"kısım ({mb:.1f} MiB) kurtarılıyor...",
                "warning",
            )

        if not output_dir:
            output_dir = os.path.dirname(raw_path) or "."

        raw_ext = os.path.splitext(raw_path)[1].lower() or ".bin"
        merge_audio = job.get("merge_audio")
        if merge_audio and not os.path.isfile(merge_audio):
            merge_audio = None
        info_in = self._run_ffprobe(raw_path, deep=False)
        if merge_audio:
            # Ayrı ses parçasının kodek bilgisi ana akış bilgisine eklenir
            ses_info = self._run_ffprobe(merge_audio, deep=False)
            if (
                info_in is not None
                and ses_info
                and ses_info.get("has_audio")
            ):
                info_in = dict(info_in)
                info_in["has_audio"] = True
                info_in["audio_codec"] = ses_info.get("audio_codec", "")
                info_in["audio_name"] = ses_info.get("audio_name", "")
                info_in["audio_start"] = ses_info.get("audio_start")
                if not info_in.get("duration"):
                    info_in["duration"] = ses_info.get("duration") or 0.0
        container_mode = str(
            job.get("container_mode") or cfg.get("container_mode") or "auto"
        ).lower()
        if container_mode not in CONTAINER_MODES:
            container_mode = "auto"
        audio_format = str(
            job.get("audio_format") or cfg.get("audio_format") or "auto"
        ).lower()
        if audio_format not in AUDIO_FORMATS:
            audio_format = "auto"

        # Birleştirilmemiş tekil format dosyası (ör. ad.f137.mp4) + ses yok
        if (
            info_in
            and not info_in.get("has_audio")
            and re.search(
                r"\.f[0-9A-Za-z]+\.(mp4|webm|mkv|m4a|m4s|ts)$",
                os.path.basename(raw_path),
                re.I,
            )
        ):
            self.on_log(
                job_id,
                "Uyarı: ses akışı bulunamadı "
                "(indirme birleştirilemeden kesilmiş olabilir).",
                "warning",
            )

        # Yalnızca ses parçası kalmış (video akışı yok)
        if (
            not audio_only
            and info_in
            and not info_in.get("has_video")
            and re.search(
                r"\.f[0-9A-Za-z]+\.(m4a|opus|mp3|ogg|oga|aac|webm|mka)$",
                os.path.basename(raw_path),
                re.I,
            )
        ):
            self.on_log(
                job_id,
                "Uyarı: video akışı bulunamadı; yalnızca ses kaydedildi "
                "(birleştirme kesilmiş olabilir).",
                "warning",
            )

        vcodec_in = str((info_in or {}).get("video_codec") or "").lower()
        acodec_in = str((info_in or {}).get("audio_codec") or "").lower()
        has_video_in = bool((info_in or {}).get("has_video"))
        has_audio_in = bool((info_in or {}).get("has_audio"))

        # Yeniden kodlama planı: None -> -c copy
        video_encode_args = None
        audio_encode_args = None
        drop_video = False
        zorla_kodla = False
        durum_metni = "Remux ediliyor..."

        # --- Konteyner kararı (kodek çiftine göre) ---
        if not self.ffmpeg_path:
            self.on_log(
                job_id,
                "ffmpeg bulunamadı; ham dosya olduğu gibi bırakılıyor.",
                "error",
            )
            ext = raw_ext
            need_ffmpeg = False
        elif audio_only:
            if audio_format == "mp3":
                ext = ".mp3"
                need_ffmpeg = True
                drop_video = True
                audio_encode_args = ["-c:a", "libmp3lame", "-b:a", "320k"]
                durum_metni = "MP3'e dönüştürülüyor..."
            elif audio_format == "m4a" or (
                audio_format == "auto" and container_mode == "force_mp4"
            ):
                ext = ".m4a"
                if not info_in:
                    if raw_ext in (".m4a", ".mp4"):
                        need_ffmpeg = raw_ext != ext
                    else:
                        need_ffmpeg = True
                        drop_video = True
                        audio_encode_args = ["-c:a", "aac", "-b:a", "192k"]
                        durum_metni = "M4A'ya dönüştürülüyor..."
                elif acodec_in == "aac" or not has_audio_in:
                    need_ffmpeg = raw_ext != ext
                else:
                    need_ffmpeg = True
                    drop_video = True
                    audio_encode_args = ["-c:a", "aac", "-b:a", "192k"]
                    durum_metni = "M4A'ya dönüştürülüyor..."
            elif raw_ext in _AUDIO_NATIVE_EXTS:
                ext = raw_ext
                need_ffmpeg = False
            else:
                ext = _choose_audio_container(
                    (info_in or {}).get("audio_codec", ""), ""
                )
                need_ffmpeg = raw_ext != ext
        else:
            if container_mode == "force_mp4":
                ext = ".mp4"
                need_ffmpeg = True
                if info_in and (has_video_in or has_audio_in):
                    v_uyumlu = (not has_video_in) or vcodec_in in (
                        "h264",
                        "",
                    )
                    a_uyumlu = (not has_audio_in) or acodec_in in (
                        "aac",
                        "",
                    )
                    if v_uyumlu and a_uyumlu:
                        # Zaten H.264+AAC: sıfır kayıp, anlık -c copy
                        pass
                    elif v_uyumlu:
                        # Sadece ses uyumsuz: video kopyala, sesi AAC yap
                        audio_encode_args = [
                            "-c:a",
                            "aac",
                            "-b:a",
                            "192k",
                        ]
                    else:
                        # Video uyumsuz (VP9/AV1/HEVC...): NVENC/libx264
                        zorla_kodla = True
                        durum_metni = "MP4'e dönüştürülüyor..."
            elif info_in and (has_video_in or has_audio_in):
                ext = _choose_video_container(
                    info_in.get("video_codec"),
                    info_in.get("audio_codec"),
                    container_mode,
                )
                # .mp4 hedefinde moov'u başa almak için daima remux edilir;
                # aynı konteynerli mkv/webm ise taşıma yeterlidir.
                need_ffmpeg = (ext == ".mp4") or (raw_ext != ext)
            else:
                ext = _fallback_video_container(raw_ext, container_mode)
                need_ffmpeg = (ext == ".mp4") or (raw_ext != ext)

        if audio_only and need_ffmpeg:
            # Ses-only dönüşümlerde video akışı çıktıya girmez
            drop_video = True
        if merge_audio and self.ffmpeg_path:
            # İki ayrı parça (video + ses): her durumda ffmpeg birleştirmesi
            need_ffmpeg = True

        # --- Dosya adı + kalite eki + thread-safe çakışma rezervasyonu ---
        base = self._resolve_base_name(job_id, job)
        job["base_name"] = base
        baslik = base
        if bool(cfg.get("filename_quality_suffix", True)):
            ek = self._quality_suffix(
                info_in, audio_only, job.get("format_label") or ""
            )
            if audio_only:
                # Dönüştürülen ses dosyası gerçek çıktı uzantısına göre adlanır
                if ext == ".mp3":
                    ek = "_mp3"
                elif ext == ".m4a":
                    ek = "_m4a"
            baslik = _append_quality_suffix(base, ek)
        conflict = str(
            cfg.get("filename_conflict_mode") or "number"
        ).lower()
        target_path = self._reserve_output_path(
            output_dir, baslik, ext, conflict
        )

        video_txt = (
            (info_in or {}).get("video_name")
            or (info_in or {}).get("video_codec")
            or "-"
        )
        ses_txt = (
            (info_in or {}).get("audio_name")
            or (info_in or {}).get("audio_codec")
            or "-"
        )
        kip = f"ses-only/{audio_format}" if audio_only else container_mode
        self.on_log(
            job_id,
            f"Konteyner kararı ({kip}): {container_label(raw_ext)} → "
            f"{container_label(ext)} | video={video_txt} ses={ses_txt}"
            + ("" if need_ffmpeg else " | remux gerekmedi, taşınacak"),
            "info",
        )

        return {
            "cfg": cfg,
            "debug": debug,
            "raw_path": raw_path,
            "output_dir": output_dir,
            "code": code,
            "stopped": stopped,
            "raw_ext": raw_ext,
            "merge_audio": merge_audio,
            "info_in": info_in,
            "ext": ext,
            "need_ffmpeg": need_ffmpeg,
            "drop_video": drop_video,
            "audio_encode_args": audio_encode_args,
            "video_encode_args": video_encode_args,
            "zorla_kodla": zorla_kodla,
            "durum_metni": durum_metni,
            "target_path": target_path,
        }

    def _finalize_job(self, job_id, job, plan=None):
        """TÜM bitiş yolları buradan geçer: durdurma, normal bitiş, kopma, hata.

        - Plan `_plan_finalize` ile bir kez hazırlanır (kuyruk yönlendirmesi).
        - .tmp_..._raw.* dosyası >0 bayt ise kurtarma/remux adımı çalışır.
        - Tüm mux işlemleri "-c copy" (yeniden kodlama yok).
        - Remux başarısızsa geçici .tmp_ dosyası ASLA silinmez.
        """
        if plan is None:
            plan = self._plan_finalize(job_id, job)
        if not plan:
            return
        target_path = plan.get("target_path")
        try:
            cfg = plan.get("cfg") or {}
            debug = bool(plan.get("debug"))
            raw_path = plan.get("raw_path")
            code = plan.get("code", 0)
            stopped = bool(plan.get("stopped"))
            merge_audio = plan.get("merge_audio")
            info_in = plan.get("info_in")
            ext = plan.get("ext") or ""
            need_ffmpeg = bool(plan.get("need_ffmpeg"))
            drop_video = bool(plan.get("drop_video"))
            audio_encode_args = plan.get("audio_encode_args")
            video_encode_args = plan.get("video_encode_args")
            zorla_kodla = bool(plan.get("zorla_kodla"))
            durum_metni = plan.get("durum_metni") or "Remux ediliyor..."
            # --- Remux (-c copy) / seçili dönüştürme / sadece taşıma ---
            ok = False
            if need_ffmpeg:
                self._emit_status(job_id, job, durum_metni, force=True)
                if zorla_kodla:
                    ok = self._encode_force_mp4(
                        job_id,
                        job,
                        raw_path,
                        target_path,
                        info_in,
                        debug,
                        audio_input=merge_audio,
                    )
                else:
                    if audio_encode_args:
                        ses_enc = (
                            "libmp3lame (320k)"
                            if "libmp3lame" in audio_encode_args
                            else "aac (192k)"
                        )
                        self.on_log(
                            job_id,
                            "Yeniden kodlama: ses="
                            + ses_enc
                            + ("" if drop_video else " | video=-c:v copy"),
                            "info",
                        )
                    ok = self._remux_file(
                        job_id,
                        raw_path,
                        target_path,
                        ext,
                        info_in,
                        debug,
                        video_args=video_encode_args,
                        audio_args=audio_encode_args,
                        drop_video=drop_video,
                        audio_input=merge_audio,
                    )
            else:
                self._emit_status(
                    job_id, job, "Sonlandırılıyor...", force=True
                )
                ok = self._move_file(job_id, raw_path, target_path)

            if not ok:
                # Yarım/bozuk hedefi temizle; geçici .tmp_ ham dosya ASLA silinmez
                if target_path:
                    try:
                        if os.path.exists(target_path):
                            os.remove(target_path)
                    except OSError:
                        pass
                    self._release_path(target_path)
                    target_path = None
                keep_raw = bool(cfg.get("keep_raw_on_fail", True))
                durum = (
                    "Kaydedildi (Ham)" if keep_raw else "Hata (Loga bak)"
                )
                self.on_log(
                    job_id,
                    "Remux/taşıma başarısız; geçici ham dosya korundu "
                    f"(silinmedi): {raw_path}",
                    "warning",
                )
                self._finish_job(job_id, job, durum, raw_path)
                return

            # Ham .tmp_ dosyalar hedefe dönüştü; artık silinebilir.
            for kalan in (raw_path, merge_audio):
                try:
                    if (
                        kalan
                        and os.path.exists(kalan)
                        and os.path.abspath(kalan)
                        != os.path.abspath(target_path)
                    ):
                        os.remove(kalan)
                except OSError:
                    pass

            info_out = self._run_ffprobe(target_path, deep=True)
            self._validate_output(job_id, job, info_in, info_out)
            self._apply_probe_metrics(job_id, job, target_path, info_out)

            dosya_adi = os.path.basename(target_path)
            job["name"] = os.path.splitext(dosya_adi)[0]
            job["display_name"] = dosya_adi
            tag = ext.lstrip(".").upper() or "DOSYA"
            if stopped:
                durum = f"Durduruldu ({tag})"
                self.on_log(
                    job_id, f"Durduruldu ve kaydedildi: {dosya_adi}", "success"
                )
            elif code == 0:
                durum = f"Tamamlandı ({tag})"
                self.on_log(job_id, f"Kaydedildi: {dosya_adi}", "success")
            else:
                durum = f"Koptu / Kaydedildi ({tag})"
                self.on_log(
                    job_id, f"Koptu / kurtarıldı: {dosya_adi}", "warning"
                )
            self._release_path(target_path)
            self._finish_job(job_id, job, durum, target_path)
        except Exception as exc:
            self.on_log(
                job_id,
                f"Sonlandırma sırasında beklenmeyen hata: {exc}",
                "error",
            )
            raw_path = job.get("raw_path")
            hedef = (
                raw_path if raw_path and os.path.exists(raw_path) else None
            )
            if target_path:
                self._release_path(target_path)
            self._finish_job(job_id, job, "Hata (Loga bak)", hedef)

    # ---------------------------------------------------------- isim / hedef
    def _resolve_base_name(self, job_id, job):
        """Dosya adını belirler.

        Öncelik: kullanıcı adı > yayıncı/kanal (canlı) > yt-dlp başlığı >
        metadata sorgusu (geç sayfa başlığı yerine gerçek title) > yedek ad.
        """
        base = str(job.get("base_name") or "").strip()
        if base:
            return sanitize_filename(base, f"yayin_{job_id}")
        meta = str(job.get("meta_title") or "").strip()
        if meta:
            return sanitize_filename(meta, f"yayin_{job_id}")
        auto = str(job.get("auto_name") or "").strip()
        if auto:
            return sanitize_filename(auto, f"yayin_{job_id}")
        fetched = self._fetch_metadata_title(
            job.get("url") or "",
            job.get("referer") or "",
            job.get("origin") or "",
        )
        if fetched:
            return sanitize_filename(fetched, f"yayin_{job_id}")
        return f"yayin_{job_id}"

    def _fetch_metadata_title(self, url, referer="", origin=""):
        """yt-dlp metadatasından gerçek başlığı alır (--print title)."""
        if not url or not self.ytdlp_cmd:
            return ""
        url_norm, _, converted = normalize_url(url)
        komut = [
            *self._format_command_prefix(converted, referer, origin),
            "--skip-download",
            "--print",
            "%(title)s",
            url_norm,
        ]
        try:
            completed = subprocess.run(
                komut,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=_utf8_env(),
                **_run_kwargs()
            )
        except Exception:
            return ""
        if completed.returncode != 0:
            return ""
        for satir in reversed((completed.stdout or "").splitlines()):
            aday = satir.strip()
            if aday and aday.upper() not in ("NA", "N/A", "NONE"):
                return aday[:180]
        return ""

    @staticmethod
    def _quality_suffix(info, audio_only, format_label=""):
        """Dosya adına eklenecek kalite eki (_1080p, _1080p60, _m4a...)."""
        if audio_only:
            codec = str((info or {}).get("audio_codec") or "").lower()
            if codec == "aac":
                return "_m4a"
            if codec == "opus":
                return "_opus"
            if codec == "mp3":
                return "_mp3"
            if codec == "vorbis":
                return "_ogg"
            return "_ses"
        height = int((info or {}).get("video_height") or 0)
        fps = float((info or {}).get("video_fps") or 0.0)
        if not height:
            m = re.search(r"(\d{3,4})p(\d{2})?", str(format_label or ""))
            if m:
                height = int(m.group(1))
                if m.group(2) and fps <= 0:
                    try:
                        fps = float(m.group(2))
                    except ValueError:
                        fps = 0.0
        if not height:
            return ""
        # Gerçek yuvarlanmış fps değeri kullanılır: 50 -> _1080p50,
        # 60 -> _1080p60; <=30 fps ise fps eki eklenmez.
        try:
            fps_int = int(round(float(fps))) if fps and fps > 0 else 0
        except (TypeError, ValueError):
            fps_int = 0
        ek = str(fps_int) if fps_int > 30 else ""
        return f"_{height}p{ek}"

    _pathkey = staticmethod(
        lambda p: os.path.normcase(os.path.abspath(p))
    )

    def _reserve_output_path(
        self, output_dir, base_stem, ext, conflict_mode="number"
    ):
        """Thread-safe çakışma yönetimi: diskteki dosyalar + aktif rezervasyonlar.

        - "number": çakışmada _2, _3, _4... eklenir.
        - "datetime": _YYYY-MM-DD_HH-mm-ss eklenir (o da varsa _2, _3...).
        """
        stem = sanitize_filename(base_stem or "", "kayit")
        if not output_dir:
            output_dir = "."
        mode = str(conflict_mode or "number").lower()
        with self._path_lock:
            def dolu(yol):
                try:
                    if os.path.exists(yol):
                        return True
                except OSError:
                    pass
                return self._pathkey(yol) in self._reserved_paths

            if mode == "datetime":
                stamp = datetime.datetime.now().strftime(
                    "%Y-%m-%d_%H-%M-%S"
                )
                aday = os.path.join(output_dir, f"{stem}_{stamp}{ext}")
            else:
                aday = os.path.join(output_dir, f"{stem}{ext}")
            if dolu(aday):
                i = 2
                while True:
                    aday = os.path.join(output_dir, f"{stem}_{i}{ext}")
                    if not dolu(aday):
                        break
                    i += 1
                    if i > 9999:
                        aday = os.path.join(
                            output_dir, f"{stem}_{int(time.time())}{ext}"
                        )
                        break
            self._reserved_paths.add(self._pathkey(aday))
            return aday

    def _release_path(self, path):
        if not path:
            return
        try:
            with self._path_lock:
                self._reserved_paths.discard(self._pathkey(path))
        except Exception:
            pass

    def _remux_file(
        self,
        job_id,
        raw_path,
        target_path,
        ext,
        info_in,
        debug=False,
        video_args=None,
        audio_args=None,
        drop_video=False,
        audio_input=None,
        video_input_args=None,
    ):
        """ffmpeg ile remux eder; varsayılan YENİDEN KODLAMA YOKTUR (-c copy).

        - MP4 çıkışlarında moov atomu başa alınır (-movflags +faststart).
        - video_args / audio_args verilirse ilgili akış yeniden kodlanır.
        - drop_video=True ise -vn ile video akışı çıktıya eklenmez.
        - audio_input verilirse ikinci giriş olarak eklenir ve
          `-map 0:v:0 -map 1:a:0` ile video+ses birleştirilir.
        - Şeffaf log: komut, giriş/çıkış konteyneri, boyut ve süre.
        - Başarısızlıkta stderr loga basılır; .tmp_ dosya asla silinmez.
        """
        if not self.ffmpeg_path:
            self.on_log(job_id, "ffmpeg bulunamadı.", "error")
            return False
        level = "verbose" if debug else "warning"
        komut = [
            self.ffmpeg_path,
            "-y",
            "-hide_banner",
            "-loglevel",
            level,
        ]
        if video_input_args:
            # Yalnızca video (ilk) girişten önce: ör. -hwaccel cuda.
            # audio_input varsa ses girişine uygulanmaz.
            komut += list(video_input_args)
        komut += ["-i", raw_path]
        if audio_input:
            komut += ["-i", audio_input]
        if drop_video:
            komut += ["-vn", "-map", "0:a?"]
        elif audio_input:
            # Ayrı video + ses parçaları: video 0'dan, ses 1'den alınır
            komut += ["-map", "0:v:0", "-map", "1:a:0"]
        else:
            komut += ["-map", "0:v?", "-map", "0:a?"]
        if not drop_video:
            komut += list(video_args) if video_args else ["-c:v", "copy"]
        komut += list(audio_args) if audio_args else ["-c:a", "copy"]
        if ext in _MP4_FAMILY_EXTS:
            # moov atomunu başa al (açılış + seek anında tepki)
            komut += ["-movflags", "+faststart"]
        komut.append(target_path)

        donustur = bool(video_args or audio_args)
        islem = "Dönüştürme" if donustur else "Remux"
        mod_parcalar = []
        if not drop_video:
            mod_parcalar.extend(video_args if video_args else ["-c:v", "copy"])
        mod_parcalar.extend(audio_args if audio_args else ["-c:a", "copy"])
        mod_txt = " ".join(str(p) for p in mod_parcalar)

        try:
            raw_size = os.path.getsize(raw_path)
        except OSError:
            raw_size = 0
        raw_ext = os.path.splitext(raw_path)[1].lower()
        video_txt = (
            (info_in or {}).get("video_name")
            or (info_in or {}).get("video_codec")
            or "-"
        )
        ses_txt = (
            (info_in or {}).get("audio_name")
            or (info_in or {}).get("audio_codec")
            or "-"
        )
        self.on_log(
            job_id,
            f"{islem} başlatıldı: {container_label(raw_ext)} → "
            f"{container_label(ext)} ({mod_txt}"
            + (", +faststart)" if ext in _MP4_FAMILY_EXTS else ")"),
            "info",
        )
        self.on_log(job_id, f"{islem} komutu: " + _short_command(komut), "normal")
        giris_sure = _to_float((info_in or {}).get("duration"))
        sure_txt = (
            format_duration_seconds(giris_sure)
            if giris_sure and giris_sure > 0
            else "belirsiz"
        )
        self.on_log(
            job_id,
            f"{islem} giriş: {os.path.basename(raw_path)} | "
            f"{container_label(raw_ext)} | {format_bytes(raw_size)} | "
            f"süre {sure_txt} | "
            f"video={video_txt} ses={ses_txt}",
            "normal",
        )
        self.on_log(
            job_id,
            f"{islem} çıkış: {os.path.basename(target_path)} | "
            f"{container_label(ext)}",
            "normal",
        )

        t0 = time.monotonic()
        try:
            completed = subprocess.run(
                komut,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                **_run_kwargs()
            )
        except Exception as exc:
            self.on_log(job_id, f"ffmpeg çalıştırılamadı: {exc}", "error")
            return False
        sure = time.monotonic() - t0
        stderr_text = (completed.stderr or "").strip()

        out_ok = False
        try:
            out_ok = (
                completed.returncode == 0
                and os.path.isfile(target_path)
                and os.path.getsize(target_path) > 0
            )
        except OSError:
            out_ok = False

        if out_ok:
            try:
                out_size = os.path.getsize(target_path)
            except OSError:
                out_size = 0
            self.on_log(
                job_id,
                f"{islem} tamamlandı ({sure:.1f} sn): "
                f"{os.path.basename(target_path)} | "
                f"{container_label(ext)} | {format_bytes(out_size)}",
                "success",
            )
            if debug and stderr_text:
                self.on_log(job_id, "ffmpeg stderr: " + stderr_text[:1500], "normal")
            return True

        if stderr_text:
            self.on_log(
                job_id,
                f"{islem} başarısız — stderr: " + stderr_text[:1500],
                "error",
            )
        else:
            self.on_log(
                job_id,
                f"{islem} başarısız (ffmpeg kod {completed.returncode}).",
                "error",
            )
        return False

    def _has_nvenc(self):
        """ffmpeg'de h264_nvenc encoder'ı var mı? (bir kez tespit + önbellek)"""
        if self._nvenc_supported is not None:
            return bool(self._nvenc_supported)
        ok = False
        if self.ffmpeg_path:
            try:
                completed = subprocess.run(
                    [self.ffmpeg_path, "-hide_banner", "-encoders"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    **_run_kwargs()
                )
                ok = "h264_nvenc" in (completed.stdout or "")
            except Exception:
                ok = False
        self._nvenc_supported = ok
        return ok

    def _has_cuda_hwaccel(self):
        """ffmpeg'de `-hwaccel cuda` (donanımsal çözme) desteği var mı?

        `ffmpeg -hide_banner -hwaccels` çıktısı bir kez tespit edilip
        önbelleklenir (None: henüz bilinmiyor).
        """
        if self._cuda_hwaccel_supported is not None:
            return bool(self._cuda_hwaccel_supported)
        ok = False
        if self.ffmpeg_path:
            try:
                completed = subprocess.run(
                    [self.ffmpeg_path, "-hide_banner", "-hwaccels"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    **_run_kwargs()
                )
                yontemler = {
                    satir.strip().lower()
                    for satir in (completed.stdout or "").splitlines()
                    if satir.strip()
                }
                ok = "cuda" in yontemler
            except Exception:
                ok = False
        self._cuda_hwaccel_supported = ok
        return ok

    def _encode_force_mp4(
        self,
        job_id,
        job,
        raw_path,
        target_path,
        info_in,
        debug=False,
        audio_input=None,
    ):
        """Zorla MP4: uyumsuz video akışını NVENC (varsa) veya libx264 ile
        yeniden kodlar; NVENC çalışmazsa otomatik olarak libx264'e düşer.

        - h264_nvenc + cuda varsa video girişinden önce `-hwaccel cuda`
          eklenir (`-hwaccel_output_format cuda` EKLENMEZ; 10-bit/HDR ->
          yuv420p dönüşümünde filtre hatası çıkmasın).
        - (-hwaccel cuda + h264_nvenc) başarısızsa cuda olmadan h264_nvenc,
          o da başarısızsa libx264 denenir.
        Ses `aac` ise `-c:a copy`, değilse `-c:a aac -b:a 192k` uygulanır.
        Hata durumunda ham .tmp_ dosya asla silinmez, stderr loglanır.
        """
        acodec_in = str((info_in or {}).get("audio_codec") or "").lower()
        has_audio_in = bool((info_in or {}).get("has_audio"))
        ses_uyumlu = (not has_audio_in) or acodec_in in ("aac", "")
        audio_args = None if ses_uyumlu else ["-c:a", "aac", "-b:a", "192k"]
        ses_log = "copy (-c:a copy)" if ses_uyumlu else "aac (192k)"
        # HDR kaynak bilgi notu (yalnızca log; zscale/tonemap EKLENMEZ)
        renk_transfer = str(
            (info_in or {}).get("video_color_transfer") or ""
        ).lower()
        if renk_transfer in ("smpte2084", "arib-std-b67"):
            self.on_log(
                job_id,
                "Not: HDR kaynak 8-bit SDR MP4'e dönüştürülüyor; orijinal "
                "HDR ve küçük boyut için 'MP4 Öncelikli' modunu kullanın.",
                "info",
            )
        nvenc_args = [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-cq",
            "20",
            "-pix_fmt",
            "yuv420p",
        ]
        x264_args = [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
        ]
        self._emit_status(job_id, job, "MP4'e dönüştürülüyor...", force=True)
        if self._has_nvenc():
            denemeler = []
            if self._has_cuda_hwaccel():
                denemeler.append((["-hwaccel", "cuda"], "cuda"))
            # cuda yoksa/başarısızsa: yazılım çözme + h264_nvenc
            denemeler.append((None, "cpu"))
            for giris_args, decode_modu in denemeler:
                self.on_log(
                    job_id,
                    f"Yeniden kodlama: video=h264_nvenc | decode={decode_modu} "
                    f"| ses={ses_log}",
                    "info",
                )
                if self._remux_file(
                    job_id,
                    raw_path,
                    target_path,
                    ".mp4",
                    info_in,
                    debug,
                    video_args=nvenc_args,
                    audio_args=audio_args,
                    audio_input=audio_input,
                    video_input_args=giris_args,
                ):
                    return True
                # Yarım kalan çıktıyı temizle; sonraki deneme sıfırdan yazsın
                try:
                    if os.path.exists(target_path):
                        os.remove(target_path)
                except OSError:
                    pass
                if decode_modu == "cuda":
                    self.on_log(
                        job_id,
                        "h264_nvenc + cuda çözme başarısız; otomatik "
                        "fallback: yazılım çözme (cpu) + h264_nvenc",
                        "warning",
                    )
            self.on_log(
                job_id,
                "h264_nvenc başarısız; otomatik fallback: libx264",
                "warning",
            )
        self.on_log(
            job_id,
            f"Yeniden kodlama: video=libx264 | decode=cpu | ses={ses_log}",
            "info",
        )
        return self._remux_file(
            job_id,
            raw_path,
            target_path,
            ".mp4",
            info_in,
            debug,
            video_args=x264_args,
            audio_args=audio_args,
            audio_input=audio_input,
        )

    def _move_file(self, job_id, raw_path, target_path):
        """Remux gerekmiyorsa ham dosyayı hedef adına taşır (append/rename)."""
        try:
            if os.path.exists(target_path):
                try:
                    os.remove(target_path)
                except OSError:
                    pass
            shutil.move(raw_path, target_path)
            ok = os.path.isfile(target_path) and os.path.getsize(target_path) > 0
            if ok:
                self.on_log(
                    job_id,
                    "Ham dosya taşındı (yeniden remux gerekmedi): "
                    + os.path.basename(target_path),
                    "normal",
                )
            return ok
        except Exception as exc:
            self.on_log(job_id, f"Dosya taşınamadı: {exc}", "error")
            return False

    def _validate_output(self, job_id, job, info_in, info_out):
        """Remux sonrası ffprobe doğrulaması: akışlar + ses/görüntü start_time.

        Bozulmaya yol açacak riskli bayrak eklenmez; yalnızca raporlanır.
        """
        if not info_out:
            return
        uyarilar = []
        if info_in:
            if info_in.get("has_video") and not info_out.get("has_video"):
                uyarilar.append("çıkışta görüntü akışı yok")
            if info_in.get("has_audio") and not info_out.get("has_audio"):
                uyarilar.append("çıkışta ses akışı yok")
        v_start = info_out.get("video_start")
        a_start = info_out.get("audio_start")
        if v_start is not None and a_start is not None:
            try:
                fark = abs(float(v_start) - float(a_start))
            except (TypeError, ValueError):
                fark = 0.0
            if fark > 0.5:
                uyarilar.append(
                    f"ses/görüntü başlangıç farkı {fark:.2f} sn"
                )
            else:
                self.on_log(
                    job_id,
                    "Doğrulama (ffprobe): ses/görüntü başlangıç farkı "
                    f"{fark:.2f} sn — uyumlu.",
                    "normal",
                )
        if uyarilar:
            self.on_log(
                job_id,
                "Doğrulama uyarısı: "
                + "; ".join(uyarilar)
                + " (dosya yine de kaydedildi).",
                "warning",
            )
        else:
            self.on_log(
                job_id,
                "Doğrulama (ffprobe): video="
                + (info_out.get("video_codec") or "-")
                + " ses="
                + (info_out.get("audio_codec") or "-")
                + " süre="
                + format_duration_seconds(info_out.get("duration")),
                "normal",
            )

    def _apply_probe_metrics(self, job_id, job, path, info):
        """ffprobe sonuçlarından gerçek medya süresi + bitrate + boyut."""
        if not info:
            return
        try:
            boyut = os.path.getsize(path)
        except OSError:
            boyut = 0
        if boyut > 0:
            self._set_metric(job, "size_str", format_bytes(boyut))
        sure = float(info.get("duration") or 0.0)
        if sure > 0:
            job["duration_str"] = format_duration_seconds(sure)
        bitrate = float(info.get("bitrate") or 0.0)
        if bitrate <= 0 and sure > 0 and boyut > 0:
            bitrate = boyut * 8.0 / sure
        if bitrate > 0:
            job["bitrate_str"] = format_bitrate_bps(bitrate)
        if info.get("video_fps"):
            self._set_metric(
                job, "fps_str", format_fps(info.get("video_fps"))
            )

    def _finish_job(self, job_id, job, durum, hedef):
        """İşi kapatır: hedef yol, boyut, son durum, bitiş bildirimi."""
        if hedef:
            job["output_path"] = hedef
            try:
                job["size_str"] = format_bytes(os.path.getsize(hedef))
            except OSError:
                pass
            job["display_name"] = os.path.basename(hedef)
        if (job.get("duration_str") or "-") == "-":
            # ffprobe yoksa duvar saati süresine düş (canlı kayıt ~ medya süresi)
            job["duration_str"] = format_elapsed(job.get("started_at"))
        job["status"] = durum
        job["active"] = False
        job["is_alive"] = False
        job["remux"] = False
        self._emit_status(job_id, job, durum, force=True)
        self._notify_finish(job_id, durum, hedef)

    # ---------------------------------------------------------------- kontrol
    def stop(self, job_id):
        """Geriye dönük uyumluluk için stop_job sarmalayıcısı."""
        return self.stop_job(job_id)

    def stop_job(self, job_id):
        """İşi durdurur: önce temiz kapatma (q / CTRL_BREAK), 4 sn sonra fallback.

        Arayüz donmaz: tüm bekleme/kapatma işi arka plan thread'inde yapılır.
        """
        with self._lock:
            job = self.jobs.get(job_id)
        if not job:
            return
        if not self._job_alive(job):
            return
        job["stop_requested"] = True
        job["stopped"] = True
        process = job.get("process")
        if process is None or process.poll() is not None:
            # Süreç zaten bitmiş: stop işçisi başlamayacak, bekleme kilidi açılır
            event = job.get("stop_done")
            if isinstance(event, threading.Event):
                event.set()
            return
        if job.get("stop_worker_started"):
            self._emit_status(job_id, job, "Durduruluyor...", force=True)
            return
        job["stop_worker_started"] = True
        self._emit_status(job_id, job, "Durduruluyor...", force=True)
        threading.Thread(
            target=self._graceful_stop_worker, args=(job_id, job), daemon=True
        ).start()

    def _graceful_stop_worker(self, job_id, job):
        """Temiz kapatma + taskkill fallback'i bitince `stop_done`'u set eder.

        `_after_process`/`_finalize_job` bu event'i bekler; böylece remux
        hâlâ yaşayan alt süreçlerle (ve taskkill ile) yarışmaz.
        """
        try:
            self._graceful_stop_impl(job_id, job)
        finally:
            event = job.get("stop_done")
            if isinstance(event, threading.Event):
                event.set()

    def _graceful_stop_impl(self, job_id, job):
        """Temiz kapatma dener; 4 sn içinde kapanmazsa süreç ağacını zorla keser."""
        process = job.get("process")
        if process is None or process.poll() is not None:
            return
        is_ffmpeg = bool(job.get("is_ffmpeg"))
        # Torunlar dahil tüm alt ağaç yakalanır:
        # yt-dlp.exe (PyInstaller) -> iç yt-dlp.exe -> ffmpeg.exe
        torunlar = []
        if os.name == "nt":
            try:
                torunlar = _descendant_processes(process.pid)
            except Exception:
                torunlar = []
        ffmpeg_pids = [pid for pid, exe in torunlar if "ffmpeg" in exe]
        izlenen = [pid for pid, _exe in torunlar]
        job["tree_pids"] = izlenen
        job["tree_ffmpeg_pids"] = ffmpeg_pids

        if is_ffmpeg:
            ok = _send_q(process)
            if ok:
                self.on_log(
                    job_id,
                    "ffmpeg sürecine stdin üzerinden 'q' gönderildi; "
                    "temiz kapatma bekleniyor (4 sn).",
                    "info",
                )
            else:
                self.on_log(
                    job_id,
                    "ffmpeg stdin'ine 'q' yazılamadı; 4 sn beklenecek.",
                    "warning",
                )
        else:
            sent = _send_ctrl_break(
                process,
                log=lambda mesaj: self.on_log(job_id, mesaj, "warning"),
            )
            if ffmpeg_pids:
                pid_txt = ", ".join(str(p) for p in ffmpeg_pids)
                if sent:
                    self.on_log(
                        job_id,
                        f"Alt ffmpeg süreci bulundu (PID {pid_txt}); "
                        "CTRL_BREAK_EVENT ile temiz kapatma sinyali "
                        "gönderildi, 4 sn bekleniyor.",
                        "info",
                    )
                else:
                    self.on_log(
                        job_id,
                        f"Alt ffmpeg süreci bulundu (PID {pid_txt}) ancak "
                        "CTRL_BREAK_EVENT gönderilemedi; 4 sn beklenecek.",
                        "warning",
                    )
            elif sent:
                self.on_log(
                    job_id,
                    "Temiz kapatma sinyali (CTRL_BREAK_EVENT) gönderildi, "
                    "4 sn bekleniyor.",
                    "info",
                )
            else:
                self.on_log(
                    job_id,
                    "Temiz kapatma sinyali gönderilemedi; 4 sn beklenecek.",
                    "warning",
                )

        def _canli_mi():
            if process.poll() is None:
                return True
            for pid in izlenen:
                if _pid_alive(pid):
                    return True
            return False

        # 4 saniye boyunca temiz kapanmayı bekle (arayüz donmaz)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if not _canli_mi():
                return
            time.sleep(0.15)

        # Fallback: süreç ağacını zorla sonlandır (taskkill /F /T)
        zorlandi = False
        if process.poll() is None:
            _kill_process_tree(process.pid)
            zorlandi = True
        if os.name == "nt":
            try:
                for pid, _exe in _descendant_processes(process.pid):
                    if pid not in izlenen:
                        izlenen.append(pid)
            except Exception:
                pass
        for pid in list(dict.fromkeys(izlenen)):
            try:
                if _pid_alive(pid):
                    _kill_process_tree(pid)
                    zorlandi = True
            except Exception:
                pass
        if zorlandi:
            self.on_log(
                job_id,
                "4 sn içinde temiz kapanmadı; süreç ağacı zorla "
                "sonlandırıldı (taskkill /F /T).",
                "warning",
            )

        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline:
            if not _canli_mi():
                return
            time.sleep(0.1)
        if process.poll() is None:
            try:
                process.kill()
            except Exception:
                pass
        if os.name != "nt":
            for pid in izlenen:
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass

    def stop_all(self, wait_seconds=0):
        with self._lock:
            job_ids = [
                job_id
                for job_id, job in self.jobs.items()
                if self._job_alive(job)
            ]
        for job_id in job_ids:
            self.stop_job(job_id)
        if not wait_seconds or wait_seconds <= 0:
            return
        deadline = time.monotonic() + float(wait_seconds)
        while time.monotonic() < deadline:
            bekleyen = False
            for job_id in job_ids:
                job = self.jobs.get(job_id)
                if job and self._job_alive(job):
                    bekleyen = True
                    break
            if not bekleyen:
                break
            time.sleep(0.15)
        for job_id in job_ids:
            job = self.jobs.get(job_id)
            if not job:
                continue
            process = job.get("process")
            if process is not None and process.poll() is None:
                _kill_process_tree(process.pid)
                try:
                    process.kill()
                except Exception:
                    pass

    def has_active(self):
        with self._lock:
            for job in self.jobs.values():
                if self._job_alive(job):
                    return True
        return False

    def cleanup_finished(self):
        removed = []
        with self._lock:
            for job_id in list(self.jobs.keys()):
                job = self.jobs[job_id]
                if self._job_alive(job):
                    continue
                removed.append(job_id)
                del self.jobs[job_id]
        return removed



















