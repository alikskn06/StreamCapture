"""StreamCapture - İlk Kurulum Sihirbazı.

İlk açılışta temel tercihleri soran kompakt modal pencere.
app/theme.py içindeki ortak koyu temayı kullanır.
"""

import os
import tkinter as tk
from tkinter import filedialog, ttk

from config import get_startup_enabled, save_config, set_startup_enabled
from theme import (
    BG_CARD,
    BG_INPUT,
    BG_ROOT,
    BORDER,
    BORDER_FOCUS,
    FG_PRIMARY,
    FG_SECONDARY,
    FONT_BASE,
    make_card,
)

# Kart içeriği BG_CARD üzerine oturur
BG = BG_CARD
FIELD = BG_INPUT
TEXT = FG_PRIMARY
TEXT_DIM = FG_SECONDARY
ACCENT = BORDER_FOCUS

MODE_CLEAN = "Temiz (ad.mp4)"
MODE_DATETIME = "Tarihli (ad_YYYY-AA-GG_SS-DD.mp4)"


class FirstRunDialog:
    def __init__(self, parent, config, on_complete=None):
        self.parent = parent
        self.on_complete = on_complete
        self.config = dict(config or {})
        self.vars = {}
        self.window = tk.Toplevel(parent)
        self.window.title("StreamCapture — İlk Kurulum")
        self.window.configure(bg=BG_ROOT)
        self.window.resizable(False, False)
        self.window.transient(parent)
        self._build()
        self._center()
        try:
            self.window.grab_set()
        except tk.TclError:
            pass
        self.window.protocol("WM_DELETE_WINDOW", self._skip_defaults)
        self.window.bind("<Escape>", lambda event: self._skip_defaults())

    def _center(self):
        try:
            self.window.update_idletasks()
            genislik = self.window.winfo_width()
            yukseklik = self.window.winfo_height()
            x = self.parent.winfo_rootx() + max(
                0, (self.parent.winfo_width() - genislik) // 2
            )
            y = self.parent.winfo_rooty() + max(
                0, (self.parent.winfo_height() - yukseklik) // 2
            )
            self.window.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _make_entry(self, parent, variable, width=38):
        return tk.Entry(
            parent,
            textvariable=variable,
            width=width,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=BORDER_FOCUS,
            font=FONT_BASE,
        )

    def _label(self, parent, text, bold=False):
        return tk.Label(
            parent,
            text=text,
            bg=BG,
            fg=TEXT_DIM if bold else TEXT,
            font=("Segoe UI", 9, "bold") if bold else FONT_BASE,
            anchor="w",
        )

    def _build(self):
        kart, body = make_card(self.window, padx=14, pady=10)
        kart.pack(fill="both", expand=True, padx=12, pady=12)
        body.columnconfigure(1, weight=1)

        # 1) Kayıt klasörü
        self._label(body, "Kayıt Klasörü:").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        self.folder_var = tk.StringVar(
            value=str(self.config.get("output_dir") or "")
        )
        self.folder_entry = self._make_entry(body, self.folder_var, width=40)
        self.folder_entry.grid(
            row=0, column=1, sticky="ew", padx=(8, 8), pady=(0, 6)
        )
        ttk.Button(
            body,
            text="Gözat",
            style="Secondary.TButton",
            command=self._browse,
        ).grid(row=0, column=2, sticky="e", pady=(0, 6))

        # 2) Dosya adı çakışma yönetimi
        self._label(body, "Dosya adı çakışmasında:").grid(
            row=1, column=0, sticky="w", pady=(0, 8)
        )
        mode = str(self.config.get("filename_mode") or "clean").lower()
        self.mode_var = tk.StringVar(
            value=MODE_DATETIME if mode == "datetime" else MODE_CLEAN
        )
        self.mode_combo = ttk.Combobox(
            body,
            textvariable=self.mode_var,
            values=[MODE_CLEAN, MODE_DATETIME],
            state="readonly",
            font=FONT_BASE,
        )
        self.mode_combo.grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=(0, 8)
        )

        # 3) Başlangıç ve pencere davranışı (2 sütun)
        row = self._section(
            body,
            "Başlangıç ve Pencere Davranışı",
            2,
            [
                (
                    "Windows başladığında otomatik başlat",
                    "start_with_windows",
                    bool(get_startup_enabled()),
                ),
                ("Başlangıçta tepside (gizli) aç", "start_minimized", None),
                ("Kapatınca (X) tepsiye küçült", "close_to_tray", None),
                (
                    "Eklentiden indirme gelince pencereyi göster",
                    "show_window_on_add",
                    None,
                ),
                ("Çıkarken aktif kayıt varsa sor", "confirm_exit_active", None),
                ("Alt log panelini göster", "show_log", None),
            ],
        )
        self._build_rest(body, row)

    def _build_rest(self, body, row):
        # 4) İndirme ve bildirimler (2 sütun)
        row = self._section(
            body,
            "İndirme ve Bildirimler",
            row,
            [
                ("İndirme başlayınca bildirim göster", "notify_on_start", None),
                (
                    "Bittiğinde/kesildiğinde bildirim göster",
                    "notify_on_finish",
                    None,
                ),
                ("Kayıt bitince ses çal", "sound_on_finish", None),
                (
                    "Kesilirse otomatik MP4 olarak kurtar",
                    "auto_remux_on_error",
                    None,
                ),
                (
                    "Oynatma listesi yerine tek video indir (--no-playlist)",
                    "no_playlist",
                    None,
                ),
            ],
        )

        # Bilgi satırı
        tk.Label(
            body,
            text="Bu ayarların tamamını daha sonra Ayarlar menüsünden değiştirebilirsiniz.",
            bg=BG,
            fg=TEXT_DIM,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 8))
        row += 1

        # Alt butonlar
        buttons = tk.Frame(body, bg=BG)
        buttons.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Button(
            buttons,
            text="Varsayılanlarla Geç",
            style="Secondary.TButton",
            command=self._skip_defaults,
        ).pack(side="left")
        ttk.Button(
            buttons,
            text="Kaydet ve Başla",
            style="Primary.TButton",
            command=self._save,
        ).pack(side="right")

    def _section(self, body, title, row, items):
        """Başlık + 2 sütunlu onay kutusu grid'i kurar; sonraki satırı döner."""
        self._label(body, title, bold=True).grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=(4, 4)
        )
        row += 1
        grid = tk.Frame(body, bg=BG)
        grid.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        for index, (text, key, override) in enumerate(items):
            if override is None:
                varsayilan = key == "no_playlist"
                deger = bool(self.config.get(key, varsayilan))
            else:
                deger = bool(override)
            var = tk.BooleanVar(value=deger)
            self.vars[key] = var
            ttk.Checkbutton(
                grid,
                text=text,
                variable=var,
                style="TCheckbutton",
            ).grid(
                row=index // 2,
                column=index % 2,
                sticky="w",
                padx=(0, 10),
                pady=2,
            )
        return row + 1

    def _browse(self):
        mevcut = self.folder_var.get().strip() or os.path.expanduser("~")
        if not os.path.isdir(mevcut):
            mevcut = os.path.expanduser("~")
        secilen = filedialog.askdirectory(
            initialdir=mevcut,
            title="Kayıt Klasörü Seç",
            parent=self.window,
        )
        if secilen:
            self.folder_var.set(secilen)

    def _skip_defaults(self):
        """X / Esc / Varsayılanlarla Geç: kayıtlı değerler korunur."""
        yeni = dict(self.config)
        yeni["first_run_done"] = True
        save_config(yeni)
        self._finish(yeni)

    def _save(self):
        klasor = self.folder_var.get().strip()
        if not klasor:
            klasor = str(
                self.config.get("output_dir") or os.path.expanduser("~")
            )
        try:
            os.makedirs(klasor, exist_ok=True)
        except OSError:
            pass
        yeni = dict(self.config)
        yeni["output_dir"] = klasor
        yeni["filename_mode"] = (
            "datetime" if self.mode_var.get() == MODE_DATETIME else "clean"
        )
        yeni["filename_conflict_mode"] = (
            "datetime" if self.mode_var.get() == MODE_DATETIME else "number"
        )
        for key, var in self.vars.items():
            try:
                yeni[key] = bool(var.get())
            except tk.TclError:
                pass
        yeni["first_run_done"] = True
        try:
            set_startup_enabled(
                bool(yeni.get("start_with_windows", False)),
                bool(yeni.get("start_minimized", False)),
            )
        except Exception:
            pass
        save_config(yeni)
        self._finish(yeni)

    def _finish(self, yeni_config):
        if callable(self.on_complete):
            try:
                self.on_complete(yeni_config)
            except Exception:
                pass
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        try:
            self.window.destroy()
        except tk.TclError:
            pass
