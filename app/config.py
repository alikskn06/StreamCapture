"""Canlı Yayın İndirici - kalıcı yapılandırma ve Windows başlangıç yönetimi.

Yapılandırma: %APPDATA%\\StreamCapture\\config.json
Sadece Python standart kütüphanesi kullanılır.
"""

import json
import os
import sys

try:
    import winreg
except ImportError:
    winreg = None

APP_NAME = "StreamCapture"
APP_VERSION = "2.0.0"
OLD_APP_NAME = "CanliYayinIndirici"

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "StreamCapture"
OLD_RUN_VALUE = OLD_APP_NAME

CONFIG_DIR = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
OLD_CONFIG_PATH = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    OLD_APP_NAME,
    "config.json",
)

DEFAULT_CONFIG = {
    "output_dir": os.path.join(os.path.expanduser("~"), "Downloads"),
    "filename_mode": "clean",
    "filename_conflict_mode": "number",  # "number" (_2, _3...) | "datetime"
    "filename_quality_suffix": True,  # _1080p / _1080p60 / _m4a ...
    "container_mode": "auto",  # "auto" | "mp4_first" | "force_mp4" | "mkv"
    "audio_format": "auto",  # "auto" (orijinal/kayıpsız) | "m4a" | "mp3"
    "remux_concurrency": 2,  # eşzamanlı remux kuyruğu (1-4)
    "http_keepalive_off": False,  # ffmpeg: -http_persistent 0
    "auto_reconnect": False,  # ffmpeg: -reconnect 1 -reconnect_streamed 1 ...
    "debug_log": False,
    "auto_remux_on_error": True,
    "keep_raw_on_fail": True,
    "sound_on_finish": False,
    "max_concurrent": 0,
    "bridge_port": 8765,
    "start_with_windows": False,
    "start_minimized": False,
    "close_to_tray": True,
    "show_log": True,
    "first_run_done": False,
    "show_window_on_add": True,
    "notify_on_start": True,
    "notify_on_finish": True,
    "confirm_exit_active": True,
    "no_playlist": True,
}


def resource_path(rel_path):
    """PyInstaller (_MEIPASS) veya geliştirme ortamı için kaynak yolu."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, rel_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def load_config():
    """config.json okur; eksik anahtarları varsayılanlarla tamamlar.

    Yeni dosya yoksa eski CanliYayinIndirici yapılandırmasını içe aktarır
    ve yeni yola kaydeder.
    """
    cfg = dict(DEFAULT_CONFIG)
    kaynak = CONFIG_PATH
    if not os.path.isfile(kaynak) and os.path.isfile(OLD_CONFIG_PATH):
        try:
            with open(OLD_CONFIG_PATH, "r", encoding="utf-8") as fh:
                eski = json.load(fh)
            if isinstance(eski, dict):
                for key, value in eski.items():
                    if key in DEFAULT_CONFIG:
                        cfg[key] = value
            save_config(cfg)
            return cfg
        except Exception:
            return dict(DEFAULT_CONFIG)
    try:
        with open(kaynak, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for key, value in data.items():
                if key in DEFAULT_CONFIG:
                    cfg[key] = value
            # Geriye dönük uyum: eski "filename_mode" değeri varsa ve yeni
            # "filename_conflict_mode" henüz yazılmamışsa ondan türet.
            if "filename_conflict_mode" not in data:
                eski_mod = str(data.get("filename_mode") or "clean").lower()
                cfg["filename_conflict_mode"] = (
                    "datetime" if eski_mod == "datetime" else "number"
                )
    except Exception:
        return dict(DEFAULT_CONFIG)
    return cfg


def save_config(cfg):
    """Yapılandırmayı UTF-8 JSON olarak yazar; klasörü oluşturur."""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
    except OSError:
        pass
    temiz = dict(DEFAULT_CONFIG)
    if isinstance(cfg, dict):
        for key, value in cfg.items():
            if key in DEFAULT_CONFIG:
                temiz[key] = value
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(temiz, fh, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_startup_enabled():
    """HKCU Run anahtarında otomatik başlatma değeri var mı?"""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ
        ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return bool(str(value or "").strip())
    except OSError:
        return False
    except Exception:
        return False


def _startup_command(start_minimized):
    exe = sys.executable
    if getattr(sys, "frozen", False):
        command = f'"{exe}"'
    else:
        here = os.path.dirname(os.path.abspath(__file__))
        main_py = os.path.join(here, "main.py")
        command = f'"{exe}" "{main_py}"'
    if start_minimized:
        command += " --minimized"
    return command


def set_startup_enabled(enabled, start_minimized=False):
    """Windows ile otomatik başlatmayı açar/kapatır.

    Dönüş: (basari_bool, hata_mesaji)
    """
    if winreg is None:
        return False, "winreg kullanılamıyor (Windows değil)"
    try:
        if enabled:
            command = _startup_command(start_minimized)
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                RUN_KEY,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, command)
                # Eski uygulamanın açılış kaydı varsa çift açılışı önle.
                try:
                    winreg.DeleteValue(key, OLD_RUN_VALUE)
                except OSError:
                    pass
            return True, ""
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                RUN_KEY,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                for deger in (RUN_VALUE, OLD_RUN_VALUE):
                    try:
                        winreg.DeleteValue(key, deger)
                    except OSError:
                        pass
        except OSError:
            pass
        return True, ""
    except Exception as exc:
        return False, str(exc)


def find_extension_dir():
    """Paketlenmiş exe yanındaki veya proje kökündeki extension klasörü."""
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(
            os.path.join(os.path.dirname(sys.executable), "extension")
        )
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(here, "extension"))
    candidates.append(os.path.join(os.path.dirname(here), "extension"))
    candidates.append(os.path.join(os.getcwd(), "extension"))
    for path in candidates:
        try:
            if os.path.isdir(path):
                return path
        except Exception:
            continue
    return None
