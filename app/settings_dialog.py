"""StreamCapture - kalıcı Ayarlar penceresi.

Sadece Python standart kütüphanesi kullanılır; app/theme.py içindeki
ortak koyu temayı kullanan modal bir tk.Toplevel penceresidir.
"""

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from config import (
    find_extension_dir,
    get_startup_enabled,
    save_config,
    set_startup_enabled,
)
from theme import (
    BG_CARD,
    BG_ELEVATED,
    BG_INPUT,
    BG_ROOT,
    BORDER,
    BORDER_FOCUS,
    DANGER_FG,
    FG_PRIMARY,
    FG_SECONDARY,
    FONT_BASE,
    FONT_TITLE,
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

CONFLICT_NUMBER = "Sıra numarası (_2, _3, _4...)"
CONFLICT_DATETIME = "Tarih-Saat (_YYYY-MM-DD_HH-mm-ss)"

CONTAINER_AUTO = "Otomatik (Önerilen, kayıpsız)"
CONTAINER_MP4 = "MP4 Öncelikli (Kayıpsız H.264+AAC)"
CONTAINER_FORCE = "Zorla MP4 (H.264+AAC, gerekirse yeniden kodla)"
CONTAINER_MKV = "Her Zaman MKV"

AUDIO_AUTO = "Orijinal (Kayıpsız)"
AUDIO_M4A = "M4A (AAC, uyumlu)"
AUDIO_MP3 = "MP3 (320k, yeniden kodlar)"

CONFLICT_MAP = {
    CONFLICT_NUMBER: "number",
    CONFLICT_DATETIME: "datetime",
}
CONTAINER_MAP = {
    CONTAINER_AUTO: "auto",
    CONTAINER_MP4: "mp4_first",
    CONTAINER_FORCE: "force_mp4",
    CONTAINER_MKV: "mkv",
}
AUDIO_MAP = {
    AUDIO_AUTO: "auto",
    AUDIO_M4A: "m4a",
    AUDIO_MP3: "mp3",
}


class SettingsDialog:
    def __init__(self, parent, config, on_save=None, on_update_ytdlp=None):
        self.parent = parent
        self.on_save = on_save
        self.on_update_ytdlp = on_update_ytdlp
        self._updating = False
        self.config = dict(config or {})
        self.window = tk.Toplevel(parent)
        self.window.title("StreamCapture — Ayarlar")
        self.window.configure(bg=BG_ROOT)
        self.window.resizable(False, False)
        self.window.transient(parent)
        self._style()
        self._build()
        self._center()
        try:
            self.window.grab_set()
        except tk.TclError:
            pass
        self.window.protocol("WM_DELETE_WINDOW", self._close)
        self.window.bind("<Escape>", lambda event: self._close())

    def _style(self):
        style = ttk.Style(self.window)
        style.configure(
            "TSpinbox",
            fieldbackground=BG_INPUT,
            background=BG_ELEVATED,
            foreground=FG_PRIMARY,
            arrowcolor=FG_SECONDARY,
            bordercolor=BORDER,
            lightcolor=BG_INPUT,
            darkcolor=BG_INPUT,
            padding=(8, 4),
        )
        style.map(
            "TSpinbox",
            bordercolor=[("focus", BORDER_FOCUS)],
            arrowcolor=[("active", FG_PRIMARY)],
        )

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

    def _make_entry(self, parent, variable, width=30):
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

    def _label(self, parent, text):
        return tk.Label(
            parent,
            text=text,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 9),
            anchor="w",
        )

    def _int_ayar(self, key, default):
        try:
            return int(self.config.get(key, default))
        except (TypeError, ValueError):
            return default

    def _build(self):
        kart, body = make_card(self.window, padx=16, pady=14)
        kart.pack(fill="both", expand=True, padx=12, pady=12)
        body.columnconfigure(1, weight=1)

        row = 0
        self._label(body, "Varsayılan Kayıt Klasörü:").grid(
            row=row, column=0, sticky="w", pady=(0, 8)
        )
        self.folder_var = tk.StringVar(
            value=str(self.config.get("output_dir") or "")
        )
        self.folder_entry = self._make_entry(body, self.folder_var, width=36)
        self.folder_entry.grid(
            row=row, column=1, sticky="ew", padx=(8, 8), pady=(0, 8)
        )
        ttk.Button(
            body,
            text="Gözat",
            style="Secondary.TButton",
            command=self._browse,
        ).grid(row=row, column=2, sticky="e", pady=(0, 8))

        row += 1
        self._label(body, "Dosya adı çakışmasında:").grid(
            row=row, column=0, sticky="w", pady=(0, 2)
        )
        eski_mod = str(self.config.get("filename_mode") or "clean").lower()
        conflict = str(
            self.config.get("filename_conflict_mode")
            or ("datetime" if eski_mod == "datetime" else "number")
        ).lower()
        self.conflict_var = tk.StringVar(
            value=(
                CONFLICT_DATETIME
                if conflict == "datetime"
                else CONFLICT_NUMBER
            )
        )
        self.conflict_combo = ttk.Combobox(
            body,
            textvariable=self.conflict_var,
            values=[CONFLICT_NUMBER, CONFLICT_DATETIME],
            state="readonly",
            font=FONT_BASE,
        )
        self.conflict_combo.grid(
            row=row,
            column=1,
            columnspan=2,
            sticky="ew",
            padx=(8, 0),
            pady=(0, 2),
        )

        row += 1
        tk.Label(
            body,
            text=(
                "Aynı isimde dosya varsa diskteki dosyalar ve aktif/kuyruktaki "
                "işler kontrol edilerek benzersiz ad üretilir."
            ),
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(
            row=row,
            column=1,
            columnspan=2,
            sticky="w",
            padx=(8, 0),
            pady=(0, 8),
        )

        row += 1
        self._label(body, "Konteyner Modu:").grid(
            row=row, column=0, sticky="w", pady=(0, 8)
        )
        container = str(self.config.get("container_mode") or "auto").lower()
        container_rev = {v: k for k, v in CONTAINER_MAP.items()}
        self.container_var = tk.StringVar(
            value=container_rev.get(container, CONTAINER_AUTO)
        )
        self.container_combo = ttk.Combobox(
            body,
            textvariable=self.container_var,
            values=[CONTAINER_AUTO, CONTAINER_MP4, CONTAINER_FORCE, CONTAINER_MKV],
            state="readonly",
            font=FONT_BASE,
        )
        self.container_combo.grid(
            row=row,
            column=1,
            columnspan=2,
            sticky="ew",
            padx=(8, 0),
            pady=(0, 8),
        )

        row += 1
        self._label(body, "Sadece Ses Formatı:").grid(
            row=row, column=0, sticky="w", pady=(0, 2)
        )
        audio = str(self.config.get("audio_format") or "auto").lower()
        audio_rev = {v: k for k, v in AUDIO_MAP.items()}
        self.audio_var = tk.StringVar(
            value=audio_rev.get(audio, AUDIO_AUTO)
        )
        self.audio_combo = ttk.Combobox(
            body,
            textvariable=self.audio_var,
            values=[AUDIO_AUTO, AUDIO_M4A, AUDIO_MP3],
            state="readonly",
            font=FONT_BASE,
        )
        self.audio_combo.grid(
            row=row,
            column=1,
            columnspan=2,
            sticky="ew",
            padx=(8, 0),
            pady=(0, 2),
        )

        row += 1
        tk.Label(
            body,
            text=(
                "Zorla MP4 yalnızca uyumsuz akışlarda (VP9/AV1/Opus vb.) "
                "NVENC/libx264 ile yeniden kodlama yapar; zaten H.264+AAC ise "
                "kayıpsız -c copy kullanır."
            ),
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
        ).grid(
            row=row,
            column=1,
            columnspan=2,
            sticky="w",
            padx=(8, 0),
            pady=(0, 8),
        )

        row += 1
        self._label(body, "Aynı Anda Maksimum Kayıt (0 = sınırsız):").grid(
            row=row, column=0, sticky="w", pady=(0, 8)
        )
        self.max_var = tk.StringVar(
            value=str(self._int_ayar("max_concurrent", 0))
        )
        ttk.Spinbox(
            body,
            from_=0,
            to=20,
            textvariable=self.max_var,
            width=6,
            style="TSpinbox",
            font=FONT_BASE,
        ).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(0, 8))

        row += 1
        self._label(body, "Eşzamanlı Maksimum Remux (1-4):").grid(
            row=row, column=0, sticky="w", pady=(0, 8)
        )
        self.remux_count_var = tk.StringVar(
            value=str(max(1, min(4, self._int_ayar("remux_concurrency", 2))))
        )
        ttk.Spinbox(
            body,
            from_=1,
            to=4,
            textvariable=self.remux_count_var,
            width=6,
            style="TSpinbox",
            font=FONT_BASE,
        ).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(0, 8))

        row += 1
        self._label(
            body, "Köprü Portu (değişiklik yeniden başlatmada geçerli):"
        ).grid(row=row, column=0, sticky="w", pady=(0, 12))
        self.port_var = tk.StringVar(
            value=str(self._int_ayar("bridge_port", 8765))
        )
        self.port_entry = self._make_entry(body, self.port_var, width=8)
        self.port_entry.grid(
            row=row, column=1, sticky="w", padx=(8, 0), pady=(0, 12)
        )

        self.remux_var = tk.BooleanVar(
            value=bool(self.config.get("auto_remux_on_error", True))
        )
        self.keep_raw_var = tk.BooleanVar(
            value=bool(self.config.get("keep_raw_on_fail", True))
        )
        self.sound_var = tk.BooleanVar(
            value=bool(self.config.get("sound_on_finish", False))
        )
        self.startup_var = tk.BooleanVar(value=bool(get_startup_enabled()))
        self.minimized_var = tk.BooleanVar(
            value=bool(self.config.get("start_minimized", False))
        )
        self.close_to_tray_var = tk.BooleanVar(
            value=bool(self.config.get("close_to_tray", True))
        )
        self.show_window_var = tk.BooleanVar(
            value=bool(self.config.get("show_window_on_add", True))
        )
        self.notify_start_var = tk.BooleanVar(
            value=bool(self.config.get("notify_on_start", True))
        )
        self.notify_finish_var = tk.BooleanVar(
            value=bool(self.config.get("notify_on_finish", True))
        )
        self.confirm_exit_var = tk.BooleanVar(
            value=bool(self.config.get("confirm_exit_active", True))
        )
        self.no_playlist_var = tk.BooleanVar(
            value=bool(self.config.get("no_playlist", True))
        )
        self.http_keepalive_var = tk.BooleanVar(
            value=bool(self.config.get("http_keepalive_off", False))
        )
        self.auto_reconnect_var = tk.BooleanVar(
            value=bool(self.config.get("auto_reconnect", False))
        )
        self.debug_log_var = tk.BooleanVar(
            value=bool(self.config.get("debug_log", False))
        )
        self.quality_suffix_var = tk.BooleanVar(
            value=bool(self.config.get("filename_quality_suffix", True))
        )

        row += 1
        onay_grid = tk.Frame(body, bg=BG_CARD)
        onay_grid.grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=(0, 12)
        )
        onay_grid.columnconfigure(0, weight=1)
        onay_grid.columnconfigure(1, weight=1)
        onaylar = [
            (
                "Yayın kesilirse / hata verirse kaydedilen kısmı otomatik MP4'e çevir",
                self.remux_var,
            ),
            (
                "MP4 dönüştürme başarısız olursa ham dosyayı sakla",
                self.keep_raw_var,
            ),
            (
                "Kayıt tamamlandığında bildirim sesi çal",
                self.sound_var,
            ),
            (
                "Windows başladığında otomatik başlat",
                self.startup_var,
            ),
            (
                "Windows başlangıcında küçültülmüş (simge durumunda) aç",
                self.minimized_var,
            ),
            (
                "Pencere kapatıldığında sistem tepsisine küçült",
                self.close_to_tray_var,
            ),
            (
                "Eklentiden indirme gelince pencereyi göster",
                self.show_window_var,
            ),
            (
                "İndirme başlayınca bildirim göster",
                self.notify_start_var,
            ),
            (
                "Bittiğinde/kesildiğinde bildirim göster",
                self.notify_finish_var,
            ),
            (
                "Çıkarken aktif kayıt varsa sor",
                self.confirm_exit_var,
            ),
            (
                "Oynatma listesi yerine tek video indir (--no-playlist)",
                self.no_playlist_var,
            ),
            (
                "HTTP Keep-Alive kapat (-http_persistent 0)",
                self.http_keepalive_var,
            ),
            (
                "Otomatik yeniden bağlan (-reconnect 1 …)",
                self.auto_reconnect_var,
            ),
            (
                "Detaylı / Debug Log (FFmpeg HTTP ve init_*.m4s satırları)",
                self.debug_log_var,
            ),
            (
                "Dosya adına kalite ekle (_1080p, _1080p60, _m4a …)",
                self.quality_suffix_var,
            ),
        ]
        for index, (text, var) in enumerate(onaylar):
            ttk.Checkbutton(
                onay_grid,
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

        row += 1
        tk.Label(
            body,
            text=(
                "• HTTP Keep-Alive kapat: EOF tekrarlarını azaltabilir ancak "
                "TLS gecikmesi artırabilir.\n"
                "• Otomatik yeniden bağlan: bazı canlı yayınlarda sorun "
                "çıkarırsa kapatın. Bu bayraklar ffmpeg girişine (-i öncesi) "
                "eklenir."
            ),
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
        ).grid(
            row=row,
            column=0,
            columnspan=3,
            sticky="w",
            pady=(0, 8),
        )

        row += 1
        buttons = tk.Frame(body, bg=BG_CARD)
        buttons.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Button(
            buttons,
            text="Eklenti Klasörünü Aç",
            style="Secondary.TButton",
            command=self._open_extension,
        ).pack(side="left")
        self.update_button = ttk.Button(
            buttons,
            text="yt-dlp Güncelle",
            style="Secondary.TButton",
            command=self._update_ytdlp,
        )
        self.update_button.pack(side="left", padx=(8, 0))
        ttk.Button(
            buttons,
            text="Kaydet",
            style="Primary.TButton",
            command=self._save,
        ).pack(side="right")
        ttk.Button(
            buttons,
            text="İptal",
            style="Secondary.TButton",
            command=self._close,
        ).pack(side="right", padx=(0, 8))

        row += 1
        self.update_status_var = tk.StringVar(value="")
        self.update_status_label = tk.Label(
            body,
            textvariable=self.update_status_var,
            bg=BG_CARD,
            fg=FG_SECONDARY,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.update_status_label.grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )

    def _browse(self):
        mevcut = self.folder_var.get().strip() or os.path.expanduser("~")
        if not os.path.isdir(mevcut):
            mevcut = os.path.expanduser("~")
        secilen = filedialog.askdirectory(
            initialdir=mevcut,
            title="Varsayılan Kayıt Klasörü Seç",
            parent=self.window,
        )
        if secilen:
            self.folder_var.set(secilen)

    def _open_extension(self):
        path = find_extension_dir()
        if not path:
            messagebox.showwarning(
                "Eklenti Klasörü",
                "extension klasörü bulunamadı.\n"
                "Uygulamanın yanında 'extension' klasörü olmalı.",
                parent=self.window,
            )
            return
        try:
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror(
                "Eklenti Klasörü",
                f"Klasör açılamadı:\n{exc}",
                parent=self.window,
            )

    def _set_update_status(self, text, is_error=False):
        try:
            self.update_status_var.set(text)
            self.update_status_label.configure(
                fg="#f44747" if is_error else TEXT_DIM
            )
        except tk.TclError:
            pass

    def _update_ytdlp(self):
        if self._updating:
            return
        if not callable(self.on_update_ytdlp):
            self._set_update_status("yt-dlp güncelleme servisi yok.", True)
            return
        self._updating = True
        try:
            self.update_button.configure(state="disabled")
        except tk.TclError:
            pass
        self._set_update_status("yt-dlp güncelleniyor...", False)

        def worker():
            try:
                sonuc = self.on_update_ytdlp()
            except Exception as exc:
                sonuc = (False, str(exc))
            ok, mesaj = False, "Bilinmeyen yanıt"
            if isinstance(sonuc, (tuple, list)) and len(sonuc) >= 2:
                ok = bool(sonuc[0])
                mesaj = str(sonuc[1])
            try:
                self.window.after(
                    0, lambda: self._update_finished(ok, mesaj)
                )
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _update_finished(self, ok, mesaj):
        self._updating = False
        try:
            self.update_button.configure(state="normal")
        except tk.TclError:
            pass
        etiket = ("Başarılı: " if ok else "Hata: ") + (mesaj or "")
        self._set_update_status(etiket[:160], not ok)

    def _save(self):
        klasor = self.folder_var.get().strip()
        if not klasor:
            messagebox.showwarning(
                "Eksik Bilgi",
                "Varsayılan kayıt klasörü boş olamaz.",
                parent=self.window,
            )
            return
        try:
            os.makedirs(klasor, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                "Klasör Hatası",
                f"Kayıt klasörü oluşturulamadı:\n{exc}",
                parent=self.window,
            )
            return

        try:
            port = int(str(self.port_var.get()).strip())
        except (TypeError, ValueError):
            port = 0
        if port < 1024 or port > 65535:
            messagebox.showerror(
                "Geçersiz Port",
                "Köprü portu 1024 ile 65535 arasında bir sayı olmalı.",
                parent=self.window,
            )
            return

        try:
            max_es = int(str(self.max_var.get()).strip())
        except (TypeError, ValueError):
            max_es = 0
        if max_es < 0 or max_es > 20:
            messagebox.showerror(
                "Geçersiz Değer",
                "Maksimum eşzamanlı kayıt 0 ile 20 arasında olmalı.",
                parent=self.window,
            )
            return

        try:
            remux_max = int(str(self.remux_count_var.get()).strip())
        except (TypeError, ValueError):
            remux_max = 2
        if remux_max < 1 or remux_max > 4:
            messagebox.showerror(
                "Geçersiz Değer",
                "Eşzamanlı maksimum remux 1 ile 4 arasında olmalı.",
                parent=self.window,
            )
            return

        conflict = CONFLICT_MAP.get(
            self.conflict_var.get(), "number"
        )
        container = CONTAINER_MAP.get(self.container_var.get(), "auto")
        audio_format = AUDIO_MAP.get(self.audio_var.get(), "auto")

        yeni = dict(self.config)
        yeni["output_dir"] = klasor
        # Geriye dönük uyumluluk: eski anahtar da (clean/datetime) güncel tutulur
        yeni["filename_mode"] = (
            "datetime" if conflict == "datetime" else "clean"
        )
        yeni["filename_conflict_mode"] = conflict
        yeni["container_mode"] = container
        yeni["audio_format"] = audio_format
        yeni["remux_concurrency"] = remux_max
        yeni["http_keepalive_off"] = bool(self.http_keepalive_var.get())
        yeni["auto_reconnect"] = bool(self.auto_reconnect_var.get())
        yeni["debug_log"] = bool(self.debug_log_var.get())
        yeni["filename_quality_suffix"] = bool(
            self.quality_suffix_var.get()
        )
        yeni["max_concurrent"] = max_es
        yeni["bridge_port"] = port
        yeni["auto_remux_on_error"] = bool(self.remux_var.get())
        yeni["keep_raw_on_fail"] = bool(self.keep_raw_var.get())
        yeni["sound_on_finish"] = bool(self.sound_var.get())
        yeni["close_to_tray"] = bool(self.close_to_tray_var.get())
        yeni["show_window_on_add"] = bool(self.show_window_var.get())
        yeni["notify_on_start"] = bool(self.notify_start_var.get())
        yeni["notify_on_finish"] = bool(self.notify_finish_var.get())
        yeni["confirm_exit_active"] = bool(self.confirm_exit_var.get())
        yeni["no_playlist"] = bool(self.no_playlist_var.get())
        yeni["first_run_done"] = True
        baslangic = bool(self.startup_var.get())
        yeni["start_minimized"] = bool(self.minimized_var.get())
        yeni["start_with_windows"] = baslangic

        basari, hata = set_startup_enabled(
            baslangic, bool(yeni["start_minimized"])
        )
        if not basari:
            messagebox.showwarning(
                "Başlangıç Ayarı",
                "Windows otomatik başlatma ayarı uygulanamadı:\n" + hata,
                parent=self.window,
            )
            yeni["start_with_windows"] = False

        save_config(yeni)
        if callable(self.on_save):
            try:
                self.on_save(yeni)
            except Exception:
                pass
        self._close()

    def _close(self):
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        try:
            self.window.destroy()
        except tk.TclError:
            pass
