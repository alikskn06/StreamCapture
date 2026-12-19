"""StreamCapture - masaüstü arayüzü.

Sadece Python standart kütüphanesi (tkinter/ttk) kullanılır.
Arka plan işleri (indirme, köprü sunucusu) Tkinter widget'larına asla
doğrudan erişmez; tüm bildirimler self._ui() ile ana thread'e aktarılır.
"""

import ctypes
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

try:
    import winsound
except ImportError:
    winsound = None

try:
    import pystray
    from PIL import Image as PilImage
except Exception:
    pystray = None
    PilImage = None

from bridge_server import BridgeServer
from config import (
    APP_VERSION,
    find_extension_dir,
    load_config,
    resource_path,
    save_config,
)
from downloader import StreamDownloader
from first_run_dialog import FirstRunDialog
from settings_dialog import SettingsDialog
from theme import (
    ACCENT,
    ACCENT_ACTIVE,
    ACCENT_HOVER,
    BG_CARD,
    BG_ELEVATED,
    BG_INPUT,
    BG_LOG,
    BG_ROOT,
    BORDER,
    BORDER_FOCUS,
    BTN_ACTIVE,
    BTN_BG,
    BTN_HOVER,
    DANGER,
    DANGER_BG,
    DANGER_FG,
    FG_MUTED,
    FG_PRIMARY,
    FG_SECONDARY,
    FONT_APP,
    FONT_BASE,
    FONT_BOLD,
    FONT_LOG,
    FONT_TITLE,
    INFO,
    ROW_ALT,
    ROW_SELECT,
    SUCCESS,
    SUCCESS_BG,
    WARNING,
    WARNING_BG,
    apply_theme,
    make_card,
)

# Eski isimlerle uyumluluk (mevcut metodlar kullanıyor)
BG = BG_ROOT
PANEL = BG_CARD
FIELD = BG_INPUT
TEXT = FG_PRIMARY
TEXT_DIM = FG_SECONDARY
LOG_BG = BG_LOG


class DownloaderApp:
    # Genel sekme başlıkları: dosya adı olarak kullanılmaz (yt-dlp title alınır)
    _GENERIC_TITLES = {
        "youtube",
        "youtube music",
        "music.youtube.com",
        "youtube studio",
        "youtube studio music",
        "google drive",
    }

    def __init__(self, root):
        self.root = root
        self.config = load_config()
        self._tray = None
        self._icon_photo = None
        varsayilan_klasor = os.path.join(os.path.expanduser("~"), "Downloads")
        self.output_dir = str(
            self.config.get("output_dir") or varsayilan_klasor
        )
        self._row_counter = 0
        self.log_visible = bool(self.config.get("show_log", True))
        self._quality_items = [
            {
                "id": "",
                "label": "En İyi (Otomatik)",
                "detail": "Otomatik en yüksek",
            }
        ]
        self.downloader = StreamDownloader(
            self._downloader_log,
            self._downloader_status,
            on_finish=self._downloader_finish,
            get_config=lambda: self.config,
        )
        self._sync_downloader_settings()
        try:
            port = int(self.config.get("bridge_port", 8765))
        except (TypeError, ValueError):
            port = 8765
        self.bridge = BridgeServer(
            port=port,
            on_add=self._bridge_add,
            on_log=self._bridge_log,
            on_formats=self._on_bridge_formats,
            on_focus=lambda: self.root.after(0, self._restore_window),
        )
        self._configure_root()
        self._configure_styles()
        self._apply_window_icon()
        self._build_ui()
        self._log_system_status()
        self._start_bridge()
        self._tick_status()
        self._first_run_shown = False
        self._setup_tray()
        if "--minimized" in sys.argv:
            if self._tray is not None:
                try:
                    self.root.withdraw()
                except tk.TclError:
                    pass
            else:
                try:
                    self.root.iconify()
                except tk.TclError:
                    pass
        else:
            try:
                self.root.after(250, self._maybe_show_first_run)
            except tk.TclError:
                pass

    # ------------------------------------------------------------- pencere
    def _configure_root(self):
        self.root.title("StreamCapture")
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        except tk.TclError:
            sw, sh = 1920, 1080
        w = min(1180, sw - 60)
        h = min(780, sh - 80)
        self.root.geometry(f"{w}x{h}")
        self.root.minsize(920, 620)
        self.root.configure(bg=BG_ROOT)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_request)

    def _configure_styles(self):
        apply_theme(self.root)

    # ------------------------------------------------------------- arayüz
    def _build_ui(self):
        # KESİN sıra: durum çubuğu en önce (bottom) pack edilir ki asla
        # ekrandan taşmasın; ardından üst bölümler ve paned gelir.
        self._build_status_bar(self.root)
        self._build_header(self.root)
        self._build_top_panel(self.root)
        self._build_controls(self.root)
        self._build_paned(self.root)

    def _build_header(self, parent):
        header = tk.Frame(parent, bg=BG_ROOT)
        header.pack(side="top", fill="x", padx=14, pady=(12, 8))
        self.header_frame = header

        sol = tk.Frame(header, bg=BG_ROOT)
        sol.pack(side="left")
        try:
            png = resource_path("assets/icon.png")
            if os.path.isfile(png):
                ham = tk.PhotoImage(file=png)
                kat = max(1, int(round(ham.width() / 22.0)))
                self._header_icon = ham.subsample(kat, kat)
                tk.Label(
                    sol, image=self._header_icon, bg=BG_ROOT
                ).pack(side="left", padx=(0, 8))
        except Exception:
            pass
        tk.Label(
            sol,
            text="StreamCapture",
            bg=BG_ROOT,
            fg=FG_PRIMARY,
            font=FONT_APP,
        ).pack(side="left")
        tk.Label(
            sol,
            text=f"  v{APP_VERSION}",
            bg=BG_ROOT,
            fg=FG_MUTED,
            font=FONT_BASE,
        ).pack(side="left", padx=(2, 0))

        self.header_badge = tk.Label(
            header,
            text="● Köprü Kapalı",
            bg=DANGER_BG,
            fg=DANGER_FG,
            font=FONT_BOLD,
            padx=10,
            pady=3,
        )
        self.header_badge.pack(side="right")

    def _build_paned(self, parent):
        self.paned = tk.PanedWindow(
            parent,
            orient=tk.VERTICAL,
            bg=BG_ROOT,
            sashwidth=7,
            sashpad=2,
            sashrelief="flat",
            bd=0,
            opaqueresize=True,
        )
        self.paned.pack(
            side="top", fill="both", expand=True, padx=14, pady=(0, 10)
        )
        self._saved_log_height = 210
        self._sash_attempts = 0
        self._build_mid_panel(self.paned)
        self._build_log_panel(self.paned)
        # KESİN sıra: önce Kayıtlar (esnek), sonra Log (sabit yükseklik).
        for card in (self.records_card, self.log_card):
            try:
                self.paned.forget(card)
            except tk.TclError:
                pass
        self.paned.add(self.records_card, minsize=210, stretch="always")
        self.paned.add(self.log_card, minsize=140, stretch="never")
        if not self.log_visible:
            try:
                self.paned.forget(self.log_card)
            except tk.TclError:
                pass
        else:
            self.root.after(120, self._init_sash)
        self._update_log_button_text()

    def _init_sash(self):
        """İlk çizimden sonra kayıt/log yüksekliklerini güvenle ayarlar."""
        if not self.log_visible:
            return
        try:
            if not self.paned.winfo_exists():
                return
            self.paned.update_idletasks()
            total_h = self.paned.winfo_height()
        except tk.TclError:
            return
        if total_h < 420:
            self._sash_attempts += 1
            if self._sash_attempts < 5:
                try:
                    self.root.after(200, self._init_sash)
                except tk.TclError:
                    pass
            return
        log_h = max(160, min(220, int(total_h * 0.38)))
        top_h = max(230, total_h - log_h - 8)
        try:
            self.paned.sash_place(0, 0, top_h)
        except tk.TclError:
            pass
        self._saved_log_height = max(160, min(total_h - 230, log_h))

    def _build_top_panel(self, parent):
        kart, panel = make_card(parent, padx=14, pady=12)
        kart.pack(side="top", fill="x", padx=14, pady=(0, 8))
        self.new_card = kart
        panel.columnconfigure(1, weight=1)

        # Satır 0: link + başlat
        ttk.Label(
            panel, text="Yayın / Sayfa Linki", style="CardMuted.TLabel"
        ).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 8))
        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(
            panel, textvariable=self.url_var, style="TEntry"
        )
        self.url_entry.grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=(0, 8)
        )
        self.url_entry.bind("<Return>", self._start_download)
        self.start_button = ttk.Button(
            panel,
            text="Kaydı Başlat",
            style="Primary.TButton",
            width=16,
            command=self._start_download,
        )
        self.start_button.grid(
            row=0, column=4, sticky="e", padx=(10, 0), pady=(0, 8)
        )

        # Satır 1: dosya adı + kalite + kaliteleri al
        ttk.Label(
            panel, text="Dosya Adı", style="CardMuted.TLabel"
        ).grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(0, 8))
        row1 = tk.Frame(panel, bg=BG_CARD)
        row1.grid(row=1, column=1, columnspan=3, sticky="ew", pady=(0, 8))
        row1.columnconfigure(0, weight=1)
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(
            row1, textvariable=self.name_var, style="TEntry"
        )
        self.name_entry.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            row1, text="Kalite", style="CardMuted.TLabel"
        ).grid(row=0, column=1, sticky="w", padx=(12, 6))
        self.quality_var = tk.StringVar(value="En İyi (Otomatik)")
        self.quality_combo = ttk.Combobox(
            row1,
            textvariable=self.quality_var,
            values=["En İyi (Otomatik)"],
            state="readonly",
            width=22,
            font=FONT_BASE,
        )
        self.quality_combo.grid(row=0, column=2, sticky="w")
        self.quality_combo.bind(
            "<<ComboboxSelected>>", self._on_quality_selected
        )
        ttk.Button(
            panel,
            text="Kaliteleri Al",
            style="Secondary.TButton",
            width=16,
            command=self._fetch_formats,
        ).grid(row=1, column=4, sticky="e", padx=(10, 0), pady=(0, 8))

        # Satır 2: kayıt klasörü + değiştir / klasörü aç
        ttk.Label(
            panel, text="Kayıt Klasörü", style="CardMuted.TLabel"
        ).grid(row=2, column=0, sticky="w", padx=(0, 10))
        self.folder_var = tk.StringVar()
        self.folder_label = tk.Label(
            panel,
            textvariable=self.folder_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            font=FONT_BASE,
            anchor="w",
            padx=8,
            pady=5,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.folder_label.grid(
            row=2, column=1, columnspan=3, sticky="ew", pady=(0, 2)
        )
        klasor_btns = tk.Frame(panel, bg=BG_CARD)
        klasor_btns.grid(
            row=2, column=4, sticky="e", padx=(10, 0), pady=(0, 2)
        )
        ttk.Button(
            klasor_btns,
            text="Değiştir",
            style="Secondary.TButton",
            command=self._choose_folder,
        ).pack(side="left")
        ttk.Button(
            klasor_btns,
            text="Klasörü Aç",
            style="Secondary.TButton",
            command=self._open_folder,
        ).pack(side="left", padx=(8, 0))

        self._update_folder_label()

    def _update_folder_label(self):
        try:
            self.folder_var.set(self.output_dir)
        except tk.TclError:
            pass

    @staticmethod
    def _short_text(text, limit):
        if len(text) <= limit:
            return text
        return "..." + text[-(limit - 3):]

    def _build_mid_panel(self, parent):
        kart, panel = make_card(parent, padx=10, pady=8)
        self.records_card = kart

        head = tk.Frame(panel, bg=BG_CARD)
        head.pack(fill="x", pady=(0, 6))
        ttk.Label(head, text="Kayıtlar", style="CardTitle.TLabel").pack(
            side="left"
        )
        self.count_var = tk.StringVar(value="0 kayıt")
        tk.Label(
            head,
            textvariable=self.count_var,
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=FONT_BASE,
        ).pack(side="left", padx=(10, 0))
        tk.Label(
            head,
            text="Çift tık: aç · Sağ tık: menü",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
        ).pack(side="right")

        tree_wrap = tk.Frame(panel, bg=BG_CARD)
        tree_wrap.pack(fill="both", expand=True)
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(
            tree_wrap,
            columns=(
                "#",
                "ad",
                "durum",
                "boyut",
                "sure",
                "bitrate",
                "url",
            ),
            show="headings",
            height=8,
            selectmode="browse",
        )
        self.tree.heading("#", text="#")
        self.tree.heading("ad", text="Dosya Adı")
        self.tree.heading("durum", text="Durum")
        self.tree.heading("boyut", text="Boyut")
        self.tree.heading("sure", text="Kayıt Süresi")
        self.tree.heading("bitrate", text="Bitrate")
        self.tree.heading("url", text="Link")
        self.tree.column(
            "#", width=42, minwidth=36, stretch=False, anchor="center"
        )
        self.tree.column(
            "ad", width=280, minwidth=260, stretch=False, anchor="w"
        )
        self.tree.column(
            "durum", width=205, minwidth=110, stretch=False, anchor="w"
        )
        self.tree.column(
            "boyut", width=85, minwidth=70, stretch=False, anchor="e"
        )
        self.tree.column(
            "sure", width=90, minwidth=75, stretch=False, anchor="center"
        )
        self.tree.column(
            "bitrate", width=95, minwidth=75, stretch=False, anchor="e"
        )
        self.tree.column(
            "url", width=140, minwidth=120, stretch=True, anchor="w"
        )

        self.tree.tag_configure(
            "even", background=BG_CARD, foreground=FG_PRIMARY
        )
        self.tree.tag_configure(
            "odd", background=ROW_ALT, foreground=FG_PRIMARY
        )
        self.tree.tag_configure(
            "secili", background=ROW_SELECT, foreground=FG_PRIMARY
        )
        self.tree.tag_configure("aktif", foreground=INFO)
        self.tree.tag_configure("tamam", foreground=SUCCESS)
        self.tree.tag_configure("kurtarildi", foreground=WARNING)
        self.tree.tag_configure("hata", foreground=DANGER_FG)
        self.tree.tag_configure("durduruldu", foreground=FG_SECONDARY)

        self.tree_vscroll = ttk.Scrollbar(
            tree_wrap,
            orient="vertical",
            command=self.tree.yview,
            style="Vertical.TScrollbar",
        )
        self.tree_hscroll = ttk.Scrollbar(
            tree_wrap,
            orient="horizontal",
            command=self.tree.xview,
            style="Horizontal.TScrollbar",
        )
        self.tree.configure(
            yscrollcommand=self.tree_vscroll.set,
            xscrollcommand=self.tree_hscroll.set,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree_vscroll.grid(row=0, column=1, sticky="ns")
        self.tree_hscroll.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

    def _build_controls(self, parent):
        bar = tk.Frame(parent, bg=BG_ROOT)
        bar.pack(side="top", fill="x", padx=14, pady=(0, 8))
        self.action_bar = bar

        # Sol grup: kayıt kontrolleri
        ttk.Button(
            bar,
            text="Seçiliyi Durdur",
            style="Danger.TButton",
            command=self._stop_selected,
        ).pack(side="left")
        ttk.Button(
            bar,
            text="Tümünü Durdur",
            style="Danger.TButton",
            command=self._stop_all,
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            bar,
            text="Bitenleri Temizle",
            style="Secondary.TButton",
            command=self._clear_finished,
        ).pack(side="left", padx=(8, 0))

        # Sağ grup: uygulama kontrolleri
        ttk.Button(
            bar,
            text="Ayarlar",
            style="Secondary.TButton",
            command=self._open_settings,
        ).pack(side="right")
        self.log_button = ttk.Button(
            bar,
            text="Logu Gizle",
            style="Secondary.TButton",
            command=self._toggle_log,
        )
        self.log_button.pack(side="right", padx=(0, 8))

    def _build_log_panel(self, parent):
        kart, panel = make_card(parent, padx=10, pady=8)
        self.log_card = kart

        head = tk.Frame(panel, bg=BG_CARD)
        head.pack(fill="x", pady=(0, 6))
        ttk.Label(head, text="Günlük / Log", style="CardTitle.TLabel").pack(
            side="left"
        )
        ttk.Button(
            head,
            text="Gizle",
            style="Ghost.TButton",
            command=self._toggle_log,
        ).pack(side="right")
        ttk.Button(
            head,
            text="Temizle",
            style="Ghost.TButton",
            command=self._clear_log,
        ).pack(side="right", padx=(0, 4))
        ttk.Button(
            head,
            text="Kopyala",
            style="Ghost.TButton",
            command=self._copy_log,
        ).pack(side="right", padx=(0, 4))

        log_wrap = tk.Frame(panel, bg=BG_LOG)
        log_wrap.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_wrap,
            bg=BG_LOG,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            bd=0,
            relief="flat",
            highlightthickness=0,
            padx=10,
            pady=8,
            wrap="word",
            height=8,
            font=FONT_LOG,
            state="disabled",
            selectbackground=ROW_SELECT,
            selectforeground=FG_PRIMARY,
        )
        self.log_scroll = ttk.Scrollbar(
            log_wrap, orient="vertical", command=self.log_text.yview
        )
        self.log_text.configure(yscrollcommand=self.log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_scroll.pack(side="right", fill="y")

        self.log_text.tag_configure("ts", foreground=FG_MUTED)
        self.log_text.tag_configure("prefix_info", foreground=INFO)
        self.log_text.tag_configure("normal", foreground=FG_PRIMARY)
        self.log_text.tag_configure("info", foreground=INFO)
        self.log_text.tag_configure("error", foreground=DANGER_FG)
        self.log_text.tag_configure("success", foreground=SUCCESS)
        self.log_text.tag_configure("warning", foreground=WARNING)

    # ------------------------------------------------------ thread güvenliği
    def _ui(self, func):
        """Callback'i ana Tkinter thread'inde çalıştırır."""
        try:
            self.root.after(0, func)
        except (tk.TclError, RuntimeError):
            pass

    # ffmpeg ilerleme/istatistik satırı belirteçleri (Debug Log kapalıyken
    # GUI log kutusuna sızmasın; tablodaki süre/bitrate güncellemesi devam eder)
    _FF_STATS_TOKENS = ("frame=", "size=", "bitrate=", "speed=")

    def _debug_log_enabled(self):
        try:
            return bool(self.config.get("debug_log", False))
        except Exception:
            return False

    @classmethod
    def _is_ffmpeg_stats_text(cls, text):
        low = str(text or "").lower()
        if not low:
            return False
        return any(token in low for token in cls._FF_STATS_TOKENS)

    def _downloader_log(self, job_id, text, level):
        if not self._debug_log_enabled() and self._is_ffmpeg_stats_text(text):
            return
        self._ui(lambda: self._append_log(job_id, text, level))

    def _downloader_status(self, job_id, status, metrics=None):
        self._ui(lambda: self._update_row(job_id, status, metrics))

    def _sync_downloader_settings(self):
        """no_playlist gibi anında etkili ayarları motora aktarır."""
        try:
            self.downloader.set_no_playlist(
                bool(self.config.get("no_playlist", True))
            )
        except Exception:
            pass

    def _bridge_log(self, text, level="info"):
        self._ui(lambda: self._append_log("KÖPRÜ", text, level))

    def _bridge_add(self, payload):
        # HTTP sunucusu thread'inden çağrılır; Tkinter'a dokunmadan
        # doğrudan indirme motoruna iletilir.
        self._handle_bridge_add(payload)

    def _on_bridge_formats(self, payload):
        # HTTP thread'inden çağrılır; Tkinter widget'ına dokunmaz.
        if not isinstance(payload, dict):
            return {"error": "Gecersiz istek", "formats": []}
        url = str(payload.get("url") or "").strip()
        if not url:
            return {"error": "Gecersiz URL", "formats": []}
        referer = str(
            payload.get("referer") or payload.get("pageUrl") or ""
        ).strip()
        origin = str(payload.get("origin") or "").strip()
        return self.downloader.get_formats(url, referer=referer, origin=origin)

    # ------------------------------------------------------------- loglama
    _MAX_LOG_LINES = 1000

    def _append_log(self, job_id, text, level="normal"):
        if level not in ("error", "success", "info", "normal", "warning"):
            level = "normal"
        metin = str(text or "")
        etiket = level
        ust = metin.upper()
        if (
            "TRACEBACK" in ust
            or "ERROR" in ust
            or "[HATA]" in metin
            or "HATA:" in metin
        ):
            etiket = "error"
        elif "[UYARI]" in metin or "[KURTARMA]" in metin or "WARN" in ust:
            etiket = "warning"
        elif (
            "[TAMAM]" in metin
            or "[OK]" in metin
            or "Tamamlandı" in metin
            or "durduruldu ve kaydedildi" in metin
        ):
            etiket = "success"

        stamp = time.strftime("%H:%M:%S")
        widget = self.log_text
        widget.configure(state="normal")
        widget.insert("end", stamp + " ", ("ts",))
        if job_id:
            onek = f"[{job_id}] "
            onek_etiket = (
                "prefix_info" if job_id in ("SİSTEM", "KÖPRÜ") else etiket
            )
            widget.insert("end", onek, (onek_etiket,))
        widget.insert("end", metin + "\n", (etiket,))
        total_lines = int(widget.index("end-1c").split(".")[0])
        # Uzun kayıtlarda donma/RAM şişmesi olmaması için son 1000 satır tutulur
        if total_lines > self._MAX_LOG_LINES + 200:
            widget.delete("1.0", f"{total_lines - self._MAX_LOG_LINES}.0")
        widget.see("end")
        widget.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _copy_log(self):
        icerik = self.log_text.get("1.0", "end-1c")
        if not icerik.strip():
            self._show_info("Log boş.")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(icerik)
            self._show_info("Log panoya kopyalandı.")
        except tk.TclError:
            pass

    def _show_info(self, mesaj):
        try:
            self.info_var.set(mesaj)
        except (tk.TclError, AttributeError):
            return
        try:
            if getattr(self, "_info_after", None):
                self.root.after_cancel(self._info_after)
        except Exception:
            pass
        try:
            self._info_after = self.root.after(
                3000, lambda: self.info_var.set("")
            )
        except tk.TclError:
            pass

    def _apply_log_visibility(self, show):
        show = bool(show)
        if show == self.log_visible:
            return
        self.log_visible = show
        try:
            if self.log_visible:
                # Daima records_card'ın ALTINA eklenir; aksi halde kayıtlar
                # paneli ezilebilir.
                try:
                    self.paned.forget(self.log_card)
                except tk.TclError:
                    pass
                self.paned.add(
                    self.log_card,
                    after=self.records_card,
                    minsize=140,
                    stretch="never",
                )
                self.paned.update_idletasks()
                total_h = self.paned.winfo_height()
                if total_h >= 420:
                    saved = max(
                        160, min(int(self._saved_log_height or 200), total_h - 230)
                    )
                    top_h = max(230, total_h - saved - 8)
                    self.paned.sash_place(0, 0, top_h)
                    self._saved_log_height = saved
                else:
                    self.root.after(150, self._init_sash)
            else:
                total_h = self.paned.winfo_height()
                try:
                    koord = self.paned.sash_coord(0)
                    if koord and total_h > 0:
                        log_h = int(total_h - int(koord[1]))
                        ust_sinir = max(160, total_h - 230)
                        self._saved_log_height = max(
                            160, min(ust_sinir, log_h)
                        )
                except tk.TclError:
                    pass
                self.paned.forget(self.log_card)
        except tk.TclError:
            pass
        self._update_log_button_text()

    def _update_log_button_text(self):
        try:
            if hasattr(self, "log_button"):
                self.log_button.configure(
                    text="Logu Gizle" if self.log_visible else "Logu Göster"
                )
        except tk.TclError:
            pass

    def _toggle_log(self):
        self._apply_log_visibility(not self.log_visible)
        self.config["show_log"] = self.log_visible
        save_config(self.config)

    # ------------------------------------------------------ indirme akışı
    def _handle_bridge_add(self, payload):
        """Eklentiden gelen /add isteğini işler (HTTP thread'inde çalışır)."""
        if not isinstance(payload, dict):
            return
        url = str(payload.get("url") or "").strip()
        if not url:
            return
        title = str(payload.get("title") or "").strip()
        referer = str(
            payload.get("referer") or payload.get("pageUrl") or ""
        ).strip()
        origin = str(payload.get("origin") or "").strip()
        lower = url.lower()
        if "chaturbate.com" in lower or "mmcdn.com" in lower:
            # normalize_url kullanıcı adını çıkarabilsin diye ad boş kalır.
            custom_name = ""
        elif title.casefold() in self._GENERIC_TITLES:
            # "YouTube Music" gibi genel sekme başlığı yerine yt-dlp metadata
            # başlığı kullanılsın (finalize sırasında çözülür).
            custom_name = ""
        else:
            custom_name = title
        limit_msg = self._limit_message()
        if limit_msg:
            self._ui(lambda: self._append_log("SİSTEM", limit_msg, "error"))
            return
        output_dir = self.output_dir
        self._sync_downloader_settings()
        format_id = str(payload.get("format") or "").strip()
        format_label = str(payload.get("formatLabel") or "").strip()
        # Eklentiden gelen opsiyonel çıktı tercihleri (boşsa config varsayılanı)
        container_mode = str(payload.get("containerMode") or "").strip().lower()
        if container_mode not in ("auto", "mp4_first", "force_mp4", "mkv"):
            container_mode = ""
        audio_format = str(payload.get("audioFormat") or "").strip().lower()
        if audio_format not in ("auto", "m4a", "mp3"):
            audio_format = ""
        audio_only = (
            bool(payload.get("audioOnly"))
            or bool(audio_format)
            or format_label.casefold().startswith("sadece ses")
        )
        row = self.downloader.start(
            url,
            output_dir,
            custom_name=custom_name,
            referer=referer,
            origin=origin,
            format_id=format_id,
            format_label=format_label,
            audio_only=audio_only,
            container_mode=container_mode or None,
            audio_format=audio_format or None,
        )
        if row:
            def uygula(r=row):
                self._add_row(r)
                if self.config.get("show_window_on_add", True):
                    self._restore_window()
                elif self.config.get("notify_on_start", True):
                    self._notify(
                        "StreamCapture",
                        f"Kayıt başladı: {r.get('name') or ''}",
                    )

            self._ui(uygula)

    def _status_tag(self, status):
        s = str(status or "").lower()
        if (
            "durduruluyor" in s
            or "kuyrukta" in s
            or "remux" in s
            or "sonlandır" in s
        ):
            return "aktif"
        if "hata" in s or "başlatılamadı" in s:
            return "hata"
        if "koptu" in s or "kesildi" in s or "kurtar" in s or "ham" in s:
            return "kurtarildi"
        if (
            "tamamlandı" in s
            or s.startswith("kaydedildi")
            or s.startswith("durduruld")
        ):
            return "tamam"
        if "durdurul" in s:
            return "durduruldu"
        return "aktif"

    def _row_tags_for(self, job_id, status=None):
        """Zebra + seçim/durum etiketleri; seçili satır ROW_SELECT + FG_PRIMARY."""
        zebra = "even"
        try:
            mevcut = [
                t
                for t in self.tree.item(job_id, "tags")
                if t in ("even", "odd")
            ]
            if mevcut:
                zebra = mevcut[0]
        except tk.TclError:
            pass
        try:
            secili = job_id in self.tree.selection()
        except tk.TclError:
            secili = False
        if secili:
            return (zebra, "secili")
        if status is None:
            try:
                status = self.tree.set(job_id, "durum")
            except tk.TclError:
                status = ""
        return (zebra, self._status_tag(status))

    def _apply_row_tags(self, job_id, status):
        if not self.tree.exists(job_id):
            return
        try:
            self.tree.item(job_id, tags=self._row_tags_for(job_id, status))
        except tk.TclError:
            pass

    def _on_tree_select(self, event=None):
        try:
            for iid in self.tree.get_children():
                self.tree.item(iid, tags=self._row_tags_for(iid))
        except tk.TclError:
            pass

    def _add_row(self, row):
        job_id = str(row.get("id") or "")
        if not job_id:
            return
        self._row_counter += 1
        if self.tree.exists(job_id):
            self.tree.delete(job_id)
        number = self._row_counter
        status = row.get("status") or ""
        zebra = "even" if number % 2 == 0 else "odd"
        self.tree.insert(
            "",
            "end",
            iid=job_id,
            values=(
                number,
                row.get("name") or "",
                status,
                row.get("size_str") or "-",
                row.get("duration_str") or "-",
                row.get("bitrate_str") or "-",
                row.get("url") or "",
            ),
            tags=(zebra, self._status_tag(status)),
        )
        self.tree.selection_set(job_id)
        self.tree.see(job_id)
        self._update_status_bar()

    def _set_row_status(self, job_id, status):
        self._update_row(job_id, status)

    def _update_row(self, job_id, status=None, metrics=None):
        """Durum ve canlı metrik sütunlarını günceller."""
        if not self.tree.exists(job_id):
            return
        try:
            if status is not None:
                self.tree.set(job_id, "durum", status)
            if isinstance(metrics, dict):
                yeni_ad = metrics.get("name")
                if yeni_ad:
                    self.tree.set(job_id, "ad", yeni_ad)
                for kolon, anahtar in (
                    ("boyut", "size_str"),
                    ("sure", "duration_str"),
                    ("bitrate", "bitrate_str"),
                ):
                    deger = metrics.get(anahtar)
                    if deger:
                        self.tree.set(job_id, kolon, deger)
            if status is not None:
                self._apply_row_tags(job_id, status)
        except tk.TclError:
            pass
        self._update_status_bar()

    def _start_download(self, event=None):
        url = self.url_var.get().strip()
        if not url:
            self._append_log(
                "SİSTEM", "Lütfen bir yayın veya sayfa linki girin.", "error"
            )
            messagebox.showwarning(
                "Eksik Link",
                "Lütfen bir yayın veya sayfa linki girin.",
                parent=self.root,
            )
            return
        custom_name = self.name_var.get().strip()
        limit_msg = self._limit_message()
        if limit_msg:
            self._append_log("SİSTEM", limit_msg, "error")
            return
        format_id, format_label = self._selected_format()
        format_audio = ""
        for item in self._quality_items:
            if str(item.get("label") or "") == self.quality_var.get().strip():
                format_audio = str(item.get("audioFormat") or "")
                break
        self._sync_downloader_settings()
        row = self.downloader.start(
            url,
            self.output_dir,
            custom_name=custom_name,
            referer="",
            origin="",
            format_id=format_id,
            format_label=format_label,
            audio_only=format_label.casefold().startswith("sadece ses"),
            audio_format=format_audio or None,
        )
        if row:
            self._add_row(row)
            self.url_var.set("")
            self.name_var.set("")
            self._set_quality_options(
                [
                    {
                        "id": "",
                        "label": "En İyi (Otomatik)",
                        "detail": "Otomatik en yüksek",
                    }
                ]
            )

    # ------------------------------------------------------------- kaliteler
    def _set_quality_options(self, items):
        self._quality_items = items
        labels = [str(item.get("label") or "Kalite") for item in items]
        self.quality_combo.configure(values=labels)
        self.quality_var.set(labels[0] if labels else "En İyi (Otomatik)")

    def _selected_format(self):
        label = self.quality_var.get().strip()
        for item in self._quality_items:
            if str(item.get("label") or "") == label:
                return str(item.get("id") or ""), label
        return "", ""

    def _on_quality_selected(self, event=None):
        format_id, format_label = self._selected_format()
        if not format_label:
            return
        ek = f" ({format_id})" if format_id else ""
        self._append_log(
            "SİSTEM", f"Kalite seçildi: {format_label}{ek}", "info"
        )

    def _fetch_formats(self):
        url = self.url_var.get().strip()
        if not url:
            self._append_log(
                "SİSTEM", "Kalite listesi için önce bir link girin.", "error"
            )
            messagebox.showwarning(
                "Eksik Link",
                "Kalite listesi için önce bir link girin.",
                parent=self.root,
            )
            return
        self._append_log("SİSTEM", f"Kaliteler alınıyor: {url}", "info")

        def worker():
            result = self.downloader.get_formats(url)
            self._ui(lambda r=result: self._apply_formats(r))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_formats(self, result):
        if not isinstance(result, dict):
            result = {"error": "Bilinmeyen yanıt", "formats": []}
        hata = result.get("error")
        varsayilan = {
            "id": "",
            "label": "En İyi (Otomatik)",
            "detail": "Otomatik en yüksek",
        }
        if hata:
            self._append_log(
                "SİSTEM", f"Kalite listesi alınamadı: {hata}", "error"
            )
            self._set_quality_options([varsayilan])
            return
        temiz = []
        for item in result.get("formats") or []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip()
            if not label:
                continue
            temiz.append(
                {
                    "id": str(item.get("id") or ""),
                    "label": label,
                    "detail": str(item.get("detail") or ""),
                    "audio": bool(item.get("audio")),
                    "audioFormat": str(item.get("audioFormat") or ""),
                }
            )
        if not temiz:
            temiz = [varsayilan]
        self._set_quality_options(temiz)
        baslik = str(result.get("title") or "").strip()
        ek = f" Başlık: {baslik}" if baslik else ""
        self._append_log(
            "SİSTEM", f"{len(temiz)} kalite bulundu.{ek}", "success"
        )

    def _stop_selected(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(
                "Seçim Yok",
                "Durdurmak için listeden bir kayıt seçin.",
                parent=self.root,
            )
            return
        for job_id in selection:
            self.downloader.stop(job_id)

    def _stop_all(self):
        self.downloader.stop_all()

    def _clear_finished(self):
        removed = self.downloader.cleanup_finished()
        if not removed:
            self._append_log(
                "SİSTEM", "Temizlenecek bitmiş kayıt yok.", "info"
            )
            return
        for job_id in removed:
            if self.tree.exists(job_id):
                self.tree.delete(job_id)
        self._update_status_bar()

    # --------------------------------------------------- sağ tık / kısayollar
    def _job_is_active(self, job):
        if not job:
            return False
        process = job.get("process")
        return bool(
            job.get("active")
            or job.get("remux")
            or (process is not None and process.poll() is None)
        )

    def _on_tree_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        job = self.downloader.jobs.get(row) or {}
        output_path = job.get("output_path")
        dosya_var = bool(output_path) and os.path.exists(output_path)
        aktif = self._job_is_active(job)
        url = job.get("url") or ""

        menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=PANEL,
            fg=TEXT,
            activebackground=ACCENT,
            activeforeground="#ffffff",
            borderwidth=0,
        )
        menu.add_command(
            label="Dosyayı Aç",
            command=lambda: self._open_path(output_path),
            state="normal" if dosya_var else "disabled",
        )
        menu.add_command(
            label="Klasörde Göster",
            command=lambda: self._reveal_path(output_path),
        )
        menu.add_separator()
        menu.add_command(
            label="Durdur",
            command=lambda: self.downloader.stop(row),
            state="normal" if aktif else "disabled",
        )
        menu.add_command(
            label="Yeniden Başlat",
            command=lambda: self._restart_job(row),
            state="normal" if url else "disabled",
        )
        menu.add_command(
            label="Linki Kopyala",
            command=lambda: self._copy_link(url),
            state="normal" if url else "disabled",
        )
        menu.add_separator()
        menu.add_command(
            label="Listeden Kaldır",
            command=lambda: self._remove_row(row),
            state="disabled" if aktif else "normal",
        )
        menu.add_command(
            label="Diskten Sil (Geri Dönüşüm Kutusu)",
            command=lambda: self._delete_from_disk(row),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _on_tree_double_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        job = self.downloader.jobs.get(row) or {}
        path = job.get("output_path")
        if path and os.path.exists(path):
            self._open_path(path)

    def _open_path(self, path):
        if not path:
            return
        try:
            os.startfile(path)
        except Exception as exc:
            self._append_log("SİSTEM", f"Dosya açılamadı: {exc}", "error")

    def _reveal_path(self, path):
        try:
            if path and os.path.exists(path):
                subprocess.Popen(["explorer", f"/select,{path}"])
            else:
                os.makedirs(self.output_dir, exist_ok=True)
                os.startfile(self.output_dir)
        except Exception as exc:
            self._append_log(
                "SİSTEM", f"Klasörde gösterilemedi: {exc}", "error"
            )

    def _copy_link(self, url):
        if not url:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self._append_log("SİSTEM", "Link panoya kopyalandı.", "info")
        except tk.TclError:
            pass

    def _restart_job(self, job_id):
        job = self.downloader.jobs.get(job_id)
        if not job or not job.get("url"):
            self._append_log(
                "SİSTEM",
                "Yeniden başlatmak için kayıt bilgisi bulunamadı.",
                "error",
            )
            return
        limit_msg = self._limit_message()
        if limit_msg:
            self._append_log("SİSTEM", limit_msg, "error")
            return
        self._sync_downloader_settings()
        row = self.downloader.start(
            job.get("url") or "",
            job.get("output_dir") or self.output_dir,
            custom_name=job.get("base_name") or job.get("name") or "",
            referer=job.get("referer") or "",
            origin=job.get("origin") or "",
            format_id=job.get("format_id") or "",
            format_label=job.get("format_label") or "",
            audio_only=bool(job.get("audio_only")),
            container_mode=job.get("container_mode") or None,
            audio_format=job.get("audio_format") or None,
        )
        if row:
            self._add_row(row)
            self._append_log(
                "SİSTEM",
                f"Yeniden başlatıldı: {job.get('name') or ''}",
                "info",
            )

    def _remove_row(self, job_id):
        job = self.downloader.jobs.get(job_id)
        if job and self._job_is_active(job):
            return
        if job is not None:
            try:
                with self.downloader._lock:
                    self.downloader.jobs.pop(job_id, None)
            except Exception:
                pass
        if self.tree.exists(job_id):
            self.tree.delete(job_id)
        self._update_status_bar()

    @staticmethod
    def _send_to_recycle_bin(path):
        """Dosyayı Geri Dönüşüm Kutusu'na gönderir (harici paket gerektirmez).

        Önce send2trash (kuruluysa), değilse Windows native
        SHFileOperationW(FO_DELETE + FOF_ALLOWUNDO). Dönüş: True/False.
        """
        try:
            from send2trash import send2trash  # type: ignore
        except Exception:
            send2trash = None
        if callable(send2trash):
            try:
                send2trash(path)
                if not os.path.exists(path):
                    return True
            except Exception:
                pass
            # send2trash başarısız olduysa native yola düşülür
        if os.name != "nt":
            return False
        try:
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                # 64-bit hizalama korunur: _pack_ KESİNLİKLE kullanılmaz.
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]

            FO_DELETE = 3
            FOF_ALLOWUNDO = 0x0040
            FOF_NOCONFIRMATION = 0x0010
            FOF_NOERRORUI = 0x0400
            FOF_SILENT = 0x0004
            norm_path = os.path.normpath(os.path.abspath(path))
            # Çift null-sonlandırmalı liste: "<yol>\0\0"
            buf = ctypes.create_unicode_buffer(norm_path + "\0")
            op = SHFILEOPSTRUCTW()
            op.hwnd = None
            op.wFunc = FO_DELETE
            op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
            op.pTo = None
            op.fFlags = (
                FOF_ALLOWUNDO
                | FOF_NOCONFIRMATION
                | FOF_NOERRORUI
                | FOF_SILENT
            )
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            shell32.SHFileOperationW.argtypes = [
                ctypes.POINTER(SHFILEOPSTRUCTW)
            ]
            shell32.SHFileOperationW.restype = ctypes.c_int
            ret = shell32.SHFileOperationW(ctypes.byref(op))
            return ret == 0 and not op.fAnyOperationsAborted
        except Exception:
            return False

    def _delete_from_disk(self, job_id):
        """Dosyayı Geri Dönüşüm Kutusu'na gönderir ve satırı kaldırır."""
        job = self.downloader.jobs.get(job_id)
        if job and self._job_is_active(job):
            messagebox.showwarning(
                "Kayıt Aktif",
                "Bu kayıt hâlâ devam ediyor. Önce durdurup bitmesini bekleyin.",
                parent=self.root,
            )
            return
        path = (job or {}).get("output_path") or ""
        if not path or not os.path.isfile(path):
            messagebox.showinfo(
                "Dosya Yok",
                "Dosya diskte bulunamadı; kayıt listeden kaldırılıyor.",
                parent=self.root,
            )
            self._append_log(
                "SİSTEM",
                f"Dosya diskte yok, listeden kaldırıldı: {job_id}",
                "info",
            )
            self._remove_row(job_id)
            return
        ad = os.path.basename(path)
        if not messagebox.askyesno(
            "Geri Dönüşüm Kutusu",
            f"Bu dosya Geri Dönüşüm Kutusu'na gönderilecek:\n\n{ad}\n\n"
            "Devam etmek istiyor musunuz?",
            parent=self.root,
        ):
            return
        if self._send_to_recycle_bin(path):
            self._append_log(
                "SİSTEM",
                f"Geri Dönüşüm Kutusu'na gönderildi: {ad}",
                "success",
            )
            self._remove_row(job_id)
            return
        # Geri Dönüşüm Kutusu başarısız (ör. ağ diski): sessizce silme!
        if not messagebox.askyesno(
            "Kalıcı Silme",
            "Geri Dönüşüm Kutusu'na gönderilemedi. Kalıcı olarak silinsin mi?",
            parent=self.root,
        ):
            return
        try:
            os.remove(path)
        except Exception as exc:
            messagebox.showerror(
                "Silinemedi",
                f"Dosya silinemedi:\n{exc}",
                parent=self.root,
            )
            self._append_log("SİSTEM", f"Dosya silinemedi: {exc}", "error")
            return
        self._append_log("SİSTEM", f"Kalıcı olarak silindi: {ad}", "success")
        self._remove_row(job_id)

    # --------------------------------------------------------- ayarlar / bitiş
    def _notify(self, title, message):
        tray = self._tray
        if tray is None:
            return
        try:
            tray.notify(message, title)
        except Exception:
            pass

    def _maybe_show_first_run(self):
        if self._first_run_shown or self.config.get("first_run_done", False):
            return
        self._first_run_shown = True
        try:
            FirstRunDialog(
                self.root, self.config, on_complete=self._on_first_run_done
            )
        except Exception as exc:
            self._append_log(
                "SİSTEM",
                f"İlk kurulum penceresi açılamadı: {exc}",
                "error",
            )

    def _on_first_run_done(self, new_config):
        self.config = dict(new_config or {})
        yeni_klasor = str(self.config.get("output_dir") or "").strip()
        if yeni_klasor:
            self.output_dir = yeni_klasor
            self._update_folder_label()
        self._apply_log_visibility(bool(self.config.get("show_log", True)))
        self._sync_downloader_settings()
        self._append_log(
            "SİSTEM",
            "İlk kurulum tamamlandı. Ayarlar kaydedildi.",
            "success",
        )
        self._update_status_bar()

    def _restore_window(self):
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(
                150, lambda: self.root.attributes("-topmost", False)
            )
            self.root.focus_force()
        except tk.TclError:
            pass
        self._maybe_show_first_run()

    def _open_extension_dir(self):
        path = find_extension_dir()
        if not path:
            self._append_log(
                "SİSTEM", "extension klasörü bulunamadı.", "error"
            )
            return
        try:
            os.startfile(path)
        except Exception as exc:
            self._append_log(
                "SİSTEM", f"Eklenti klasörü açılamadı: {exc}", "error"
            )

    def _on_close_request(self):
        if self.config.get("close_to_tray", True) and self._tray is not None:
            try:
                self.root.withdraw()
            except tk.TclError:
                pass
            self._append_log(
                "SİSTEM",
                "StreamCapture arka planda tepside çalışıyor.",
                "info",
            )
            try:
                self._tray.notify(
                    "StreamCapture arka planda çalışıyor.", "StreamCapture"
                )
            except Exception:
                pass
            return
        self._quit_app()

    def _quit_app(self):
        if self.downloader.has_active() and self.config.get(
            "confirm_exit_active", True
        ):
            answer = messagebox.askyesno(
                "Çıkış",
                "Aktif kayıtlar var. Yine de çıkmak istiyor musunuz?",
                parent=self.root,
            )
            if not answer:
                return
        tray = self._tray
        self._tray = None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        try:
            self.bridge.stop()
        except Exception:
            pass
        try:
            self.downloader.stop_all(wait_seconds=3)
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _open_settings(self):
        SettingsDialog(
            self.root,
            self.config,
            on_save=self._on_settings_saved,
            on_update_ytdlp=self._update_ytdlp,
        )

    def _update_ytdlp(self):
        ok, mesaj = self.downloader.update_ytdlp()
        seviye = "success" if ok else "error"
        self._ui(
            lambda: self._append_log(
                "SİSTEM", f"yt-dlp güncelleme: {mesaj}", seviye
            )
        )
        return ok, mesaj

    def _on_settings_saved(self, new_config):
        eski_port = self.config.get("bridge_port")
        self.config = dict(new_config or {})
        yeni_klasor = str(self.config.get("output_dir") or "").strip()
        if yeni_klasor:
            self.output_dir = yeni_klasor
            self._update_folder_label()
        self._apply_log_visibility(bool(self.config.get("show_log", True)))
        self._sync_downloader_settings()
        self._append_log("SİSTEM", "Ayarlar kaydedildi.", "success")
        if self.config.get("bridge_port") != eski_port:
            self._append_log(
                "SİSTEM",
                "Köprü portu değişikliği uygulamayı yeniden başlatınca geçerli olur.",
                "info",
            )
        self._update_status_bar()

    def _downloader_finish(self, job_id, durum, dosya_yolu):
        def uygula():
            if self.config.get("notify_on_finish", True):
                ad = (
                    os.path.basename(dosya_yolu)
                    if dosya_yolu
                    else str(job_id)
                )
                self._notify("StreamCapture", f"{durum}: {ad}")
            if self.config.get("sound_on_finish") and winsound is not None:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            self._update_status_bar()

        self._ui(uygula)

    def _limit_message(self):
        try:
            limit = int(self.config.get("max_concurrent") or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit > 0 and self.downloader.active_count() >= limit:
            return (
                f"Aynı anda maksimum kayıt sınırına ulaşıldı ({limit}). "
                "Önce bir kaydı durdurun veya Ayarlar'dan sınırı artırın."
            )
        return ""

    # ----------------------------------------------------------- durum çubuğu
    def _build_status_bar(self, parent):
        # EN ÖNCE bottom pack edilir; pencere küçülse bile kaybolmaz.
        bar = tk.Frame(
            parent,
            bg=BG_ELEVATED,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        bar.pack(side="bottom", fill="x")
        self.status_bar_frame = bar

        sol = tk.Frame(bar, bg=BG_ELEVATED)
        sol.pack(side="left", padx=12, pady=5)
        self.bridge_dot = tk.Label(
            sol, text="●", bg=BG_ELEVATED, fg=DANGER_FG, font=FONT_BASE
        )
        self.bridge_dot.pack(side="left")
        self.bridge_status_var = tk.StringVar(value="")
        tk.Label(
            sol,
            textvariable=self.bridge_status_var,
            bg=BG_ELEVATED,
            fg=FG_SECONDARY,
            font=FONT_BASE,
        ).pack(side="left", padx=(4, 0))

        self.info_var = tk.StringVar(value="")
        tk.Label(
            bar,
            textvariable=self.info_var,
            bg=BG_ELEVATED,
            fg=INFO,
            font=FONT_BASE,
        ).pack(side="left", padx=(16, 0), pady=5)

        sag = tk.Frame(bar, bg=BG_ELEVATED)
        sag.pack(side="right", padx=12, pady=5)
        tk.Label(
            sag,
            text=f"v{APP_VERSION}",
            bg=BG_ELEVATED,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
        ).pack(side="right", padx=(12, 0))
        self.active_var = tk.StringVar(value="Aktif: 0 / Toplam: 0")
        tk.Label(
            sag,
            textvariable=self.active_var,
            bg=BG_ELEVATED,
            fg=FG_SECONDARY,
            font=FONT_BASE,
        ).pack(side="right", padx=(12, 0))
        self.tools_var = tk.StringVar(value="")
        self.tools_label = tk.Label(
            sag,
            textvariable=self.tools_var,
            bg=BG_ELEVATED,
            fg=FG_SECONDARY,
            font=FONT_BASE,
        )
        self.tools_label.pack(side="right", padx=(12, 0))
        self._update_tools_status()
        self._update_status_bar()

    def _update_tools_status(self):
        yt = bool(getattr(self.downloader, "ytdlp_cmd", None))
        ff = bool(getattr(self.downloader, "ffmpeg_path", None))
        self.tools_var.set(
            "yt-dlp: "
            + ("Hazır" if yt else "Eksik")
            + " · ffmpeg: "
            + ("Hazır" if ff else "Eksik")
        )
        try:
            self.tools_label.configure(
                fg=SUCCESS if (yt and ff) else DANGER_FG
            )
        except (tk.TclError, AttributeError):
            pass

    def _update_status_bar(self):
        if not hasattr(self, "active_var"):
            return
        aktif = self.downloader.active_count()
        toplam = len(self.tree.get_children()) if hasattr(self, "tree") else 0
        kopru_acik = getattr(self.bridge, "_server", None) is not None
        try:
            self.active_var.set(f"Aktif: {aktif} / Toplam: {toplam}")
        except (tk.TclError, AttributeError):
            pass
        try:
            if kopru_acik:
                self.bridge_status_var.set(
                    f"Köprü: 127.0.0.1:{self.bridge.port}"
                )
                self.bridge_dot.configure(fg=SUCCESS)
                self.header_badge.configure(
                    text="● Köprü Aktif", bg=SUCCESS_BG, fg=SUCCESS
                )
            else:
                self.bridge_status_var.set(
                    f"Köprü kapalı (port {self.bridge.port})"
                )
                self.bridge_dot.configure(fg=DANGER_FG)
                self.header_badge.configure(
                    text="● Köprü Kapalı", bg=DANGER_BG, fg=DANGER_FG
                )
        except (tk.TclError, AttributeError):
            pass
        try:
            if aktif > 0:
                self.count_var.set(f"{aktif} aktif · {toplam} kayıt")
            else:
                self.count_var.set(f"{toplam} kayıt")
        except (tk.TclError, AttributeError):
            pass

    def _tick_status(self):
        self._update_status_bar()
        try:
            self.root.after(1500, self._tick_status)
        except tk.TclError:
            pass

    # --------------------------------------------------------- klasör / çıkış
    def _choose_folder(self):
        selected = filedialog.askdirectory(
            initialdir=self.output_dir,
            title="Kayıt Klasörü Seç",
            parent=self.root,
        )
        if selected:
            self.output_dir = selected
            self._update_folder_label()
            self.config["output_dir"] = selected
            save_config(self.config)
            self._append_log(
                "SİSTEM", f"Kayıt klasörü değiştirildi: {selected}", "info"
            )

    def _open_folder(self):
        try:
            os.makedirs(self.output_dir, exist_ok=True)
            os.startfile(self.output_dir)
        except Exception as exc:
            self._append_log(
                "SİSTEM", f"Klasör açılamadı: {exc}", "error"
            )

    def _log_system_status(self):
        ytdlp = self.downloader.ytdlp_cmd
        if ytdlp:
            self._append_log("SİSTEM", "yt-dlp: " + " ".join(ytdlp), "info")
        else:
            self._append_log(
                "SİSTEM",
                "yt-dlp BULUNAMADI (C:\\yt-dlp\\yt-dlp.EXE PATH'te olmalı).",
                "error",
            )
        ffmpeg = self.downloader.ffmpeg_path
        if ffmpeg:
            self._append_log("SİSTEM", "ffmpeg: " + ffmpeg, "info")
        else:
            self._append_log(
                "SİSTEM",
                "ffmpeg BULUNAMADI (C:\\ffmpeg\\bin\\ffmpeg.EXE PATH'te olmalı).",
                "error",
            )
        ffprobe = getattr(self.downloader, "ffprobe_path", None)
        if ffprobe:
            self._append_log("SİSTEM", "ffprobe: " + ffprobe, "info")
        else:
            self._append_log(
                "SİSTEM",
                "ffprobe BULUNAMADI: konteyner kararı kodek bilgisi olmadan "
                "verilecek, süre/bitrate ffprobe ile ölçülemeyecek.",
                "warning",
            )

    def _start_bridge(self):
        ok = self.bridge.start()
        port = self.bridge.port
        if ok:
            self._append_log(
                "SİSTEM",
                f"Köprü sunucusu 127.0.0.1:{port} portunda dinleniyor.",
                "info",
            )
        else:
            self._append_log(
                "SİSTEM",
                f"Köprü sunucusu 127.0.0.1:{port} başlatılamadı. "
                "Port dolu olabilir; uygulama zaten açık mı?",
                "error",
            )
        self._update_status_bar()

    # --------------------------------------------------- ikon / tepsi / çıkış
    def _apply_window_icon(self):
        try:
            ico = resource_path("assets/icon.ico")
            if os.path.isfile(ico):
                self.root.iconbitmap(ico)
        except Exception:
            pass
        try:
            png = resource_path("assets/icon.png")
            if os.path.isfile(png):
                self._icon_photo = tk.PhotoImage(file=png)
                self.root.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _tray_image(self):
        try:
            png = resource_path("assets/icon.png")
            if PilImage is not None and os.path.isfile(png):
                return PilImage.open(png)
        except Exception:
            pass
        if PilImage is not None:
            try:
                return PilImage.new("RGBA", (64, 64), (14, 99, 156, 255))
            except Exception:
                pass
        return None

    def _tray_action(self, func):
        try:
            self.root.after(0, func)
        except tk.TclError:
            pass

    def _setup_tray(self):
        if pystray is None:
            self._tray = None
            return
        image = self._tray_image()
        if image is None:
            self._tray = None
            return
        try:
            menu = pystray.Menu(
                pystray.MenuItem(
                    "Göster",
                    lambda icon, item: self._tray_action(
                        self._restore_window
                    ),
                    default=True,
                ),
                pystray.MenuItem(
                    "Tümünü Durdur",
                    lambda icon, item: self._tray_action(
                        self.downloader.stop_all
                    ),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Ayarlar",
                    lambda icon, item: self._tray_action(
                        self._open_settings
                    ),
                ),
                pystray.MenuItem(
                    "Eklenti Klasörünü Aç",
                    lambda icon, item: self._tray_action(
                        self._open_extension_dir
                    ),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Çıkış",
                    lambda icon, item: self._tray_action(self._quit_app),
                ),
            )
            icon = pystray.Icon(
                "StreamCapture", image, "StreamCapture", menu
            )
            self._tray = icon
            threading.Thread(target=icon.run, daemon=True).start()
        except Exception as exc:
            self._tray = None
            self._append_log(
                "SİSTEM", f"Sistem tepsisi başlatılamadı: {exc}", "error"
            )


_SINGLE_INSTANCE_MUTEX = None


def _focus_existing_instance():
    cfg = load_config()
    try:
        port = int(cfg.get("bridge_port", 8765))
    except (TypeError, ValueError):
        port = 8765
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/focus",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5):
            pass
    except Exception:
        pass


def _single_instance_ok():
    global _SINGLE_INSTANCE_MUTEX
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        _SINGLE_INSTANCE_MUTEX = kernel32.CreateMutexW(
            None, False, "Local\\StreamCapture_SingleInstance_Mutex"
        )
        if not _SINGLE_INSTANCE_MUTEX:
            return True
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        return True
    except Exception:
        return True


def main():
    if not _single_instance_ok():
        _focus_existing_instance()
        return
    root = tk.Tk()
    DownloaderApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
