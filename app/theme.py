"""StreamCapture - ortak koyu tema modülü.

Tüm pencereler (main, ayarlar, ilk kurulum) renkleri ve ttk stillerini
buradan alır. Sadece Python standart kütüphanesi kullanılır.
"""

import tkinter as tk
from tkinter import ttk

# Modern koyu palet (VS Code / GitHub Dark esintili)
BG_ROOT = "#0d1117"
BG_CARD = "#161b22"
BG_ELEVATED = "#1f252e"
BG_INPUT = "#0f141b"
BG_LOG = "#0b0e14"
BORDER = "#2d333b"
BORDER_FOCUS = "#2f81f7"

FG_PRIMARY = "#e6edf3"
FG_SECONDARY = "#9da7b3"
FG_MUTED = "#6e7681"

ACCENT = "#1f6feb"
ACCENT_HOVER = "#388bfd"
ACCENT_ACTIVE = "#1158c7"

DANGER = "#da3633"
DANGER_BG = "#3c1e20"
DANGER_FG = "#f85149"

SUCCESS = "#3fb950"
SUCCESS_BG = "#192f22"

WARNING = "#d29922"
WARNING_BG = "#2f2616"

INFO = "#58a6ff"

BTN_BG = "#21262d"
BTN_HOVER = "#30363d"
BTN_ACTIVE = "#3a424d"
BTN_DISABLED_FG = "#545d68"

ROW_ALT = "#12171f"
ROW_SELECT = "#1c3654"

FONT_BASE = ("Segoe UI", 9)
FONT_BOLD = ("Segoe UI", 9, "bold")
FONT_TITLE = ("Segoe UI", 10, "bold")
FONT_APP = ("Segoe UI", 12, "bold")
FONT_LOG = ("Consolas", 9)


def apply_theme(root):
    """Koyu temayı uygular ve ttk.Style döndürür."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=BG_ROOT)

    # Combobox açılır listesi koyu olsun
    root.option_add("*TCombobox*Listbox.background", BG_INPUT)
    root.option_add("*TCombobox*Listbox.foreground", FG_PRIMARY)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", FONT_BASE)
    root.option_add("*TCombobox*Listbox.relief", "flat")
    root.option_add("*TCombobox*Listbox.borderwidth", 0)

    # Çerçeveler ve etiketler
    style.configure("TFrame", background=BG_ROOT)
    style.configure("Card.TFrame", background=BG_CARD)
    style.configure("Header.TFrame", background=BG_ROOT)
    style.configure(
        "TLabel", background=BG_ROOT, foreground=FG_PRIMARY, font=FONT_BASE
    )
    style.configure(
        "CardTitle.TLabel",
        background=BG_CARD,
        foreground=FG_PRIMARY,
        font=FONT_TITLE,
    )
    style.configure(
        "Muted.TLabel",
        background=BG_ROOT,
        foreground=FG_SECONDARY,
        font=FONT_BASE,
    )
    style.configure(
        "CardMuted.TLabel",
        background=BG_CARD,
        foreground=FG_SECONDARY,
        font=FONT_BASE,
    )

    # Butonlar (borderless, ferah padding)
    style.configure(
        "Primary.TButton",
        background=ACCENT,
        foreground="#ffffff",
        bordercolor=ACCENT,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        relief="flat",
        borderwidth=0,
        focusthickness=0,
        padding=(16, 8),
        font=FONT_BOLD,
    )
    style.map(
        "Primary.TButton",
        background=[
            ("disabled", "#1b3a5f"),
            ("pressed", ACCENT_ACTIVE),
            ("active", ACCENT_HOVER),
        ],
        foreground=[("disabled", "#9fb4cc")],
        bordercolor=[("pressed", ACCENT_ACTIVE), ("active", ACCENT_HOVER)],
    )
    style.configure(
        "Secondary.TButton",
        background=BTN_BG,
        foreground=FG_PRIMARY,
        bordercolor=BORDER,
        lightcolor=BTN_BG,
        darkcolor=BTN_BG,
        relief="flat",
        borderwidth=1,
        padding=(14, 7),
        font=FONT_BASE,
    )
    style.map(
        "Secondary.TButton",
        background=[
            ("disabled", BG_CARD),
            ("pressed", BTN_ACTIVE),
            ("active", BTN_HOVER),
        ],
        foreground=[("disabled", BTN_DISABLED_FG)],
        bordercolor=[("active", "#3d444d"), ("pressed", "#4a5563")],
    )
    style.configure(
        "Danger.TButton",
        background=BTN_BG,
        foreground=DANGER_FG,
        bordercolor=BORDER,
        lightcolor=BTN_BG,
        darkcolor=BTN_BG,
        relief="flat",
        borderwidth=1,
        padding=(14, 7),
        font=FONT_BASE,
    )
    style.map(
        "Danger.TButton",
        background=[
            ("disabled", BG_CARD),
            ("pressed", DANGER_BG),
            ("active", DANGER_BG),
        ],
        foreground=[("disabled", BTN_DISABLED_FG)],
        bordercolor=[("active", DANGER), ("pressed", DANGER)],
    )
    style.configure(
        "Ghost.TButton",
        background=BG_CARD,
        foreground=FG_SECONDARY,
        bordercolor=BG_CARD,
        lightcolor=BG_CARD,
        darkcolor=BG_CARD,
        relief="flat",
        borderwidth=0,
        padding=(8, 4),
        font=("Segoe UI", 8),
    )
    style.map(
        "Ghost.TButton",
        background=[("active", BG_ELEVATED), ("pressed", BG_ELEVATED)],
        foreground=[("active", FG_PRIMARY), ("disabled", BTN_DISABLED_FG)],
    )

    # Giriş alanları
    style.configure(
        "TEntry",
        fieldbackground=BG_INPUT,
        foreground=FG_PRIMARY,
        insertcolor=FG_PRIMARY,
        bordercolor=BORDER,
        lightcolor=BG_INPUT,
        darkcolor=BG_INPUT,
        padding=(8, 5),
        relief="flat",
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", BORDER_FOCUS)],
        lightcolor=[("focus", BG_INPUT)],
        darkcolor=[("focus", BG_INPUT)],
    )
    style.configure(
        "TCombobox",
        fieldbackground=BG_INPUT,
        background=BG_INPUT,
        foreground=FG_PRIMARY,
        arrowcolor=FG_SECONDARY,
        bordercolor=BORDER,
        lightcolor=BG_INPUT,
        darkcolor=BG_INPUT,
        padding=(8, 5),
        relief="flat",
        font=FONT_BASE,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", BG_INPUT), ("disabled", BG_CARD)],
        foreground=[("readonly", FG_PRIMARY), ("disabled", BTN_DISABLED_FG)],
        selectbackground=[("readonly", BG_INPUT)],
        selectforeground=[("readonly", FG_PRIMARY)],
        bordercolor=[("focus", BORDER_FOCUS)],
        arrowcolor=[("active", FG_PRIMARY)],
        background=[("active", BG_ELEVATED)],
    )

    # Onay kutuları (hover'da gri kutu olmasın)
    style.configure(
        "TCheckbutton",
        background=BG_CARD,
        foreground=FG_PRIMARY,
        indicatorbackground=BG_INPUT,
        indicatorforeground=ACCENT,
        focuscolor=BG_CARD,
        font=FONT_BASE,
        padding=(2, 3),
    )
    style.map(
        "TCheckbutton",
        background=[("active", BG_CARD)],
        foreground=[("active", FG_PRIMARY)],
        indicatorbackground=[
            ("pressed", BG_ELEVATED),
            ("active", BG_INPUT),
        ],
        indicatorforeground=[("selected", ACCENT)],
    )

    # Treeview: beyaz dış çerçeveyi tamamen kaldır
    try:
        style.layout(
            "Treeview", [("Treeview.treearea", {"sticky": "nswe"})]
        )
    except tk.TclError:
        pass
    style.configure(
        "Treeview",
        background=BG_CARD,
        fieldbackground=BG_CARD,
        foreground=FG_PRIMARY,
        rowheight=28,
        borderwidth=0,
        relief="flat",
        font=FONT_BASE,
    )
    style.map(
        "Treeview",
        background=[("selected", ROW_SELECT)],
        foreground=[("selected", FG_PRIMARY)],
    )
    style.configure(
        "Treeview.Heading",
        background=BG_ELEVATED,
        foreground=FG_SECONDARY,
        relief="flat",
        borderwidth=0,
        padding=(8, 6),
        font=FONT_BOLD,
    )
    style.map(
        "Treeview.Heading",
        background=[("active", "#272e3a")],
        foreground=[("active", FG_PRIMARY)],
    )

    # İnce koyu scrollbar'lar
    for yon in ("Vertical", "Horizontal"):
        isim = f"{yon}.TScrollbar"
        style.configure(
            isim,
            gripcount=0,
            background="#363e49",
            troughcolor=BG_LOG,
            bordercolor=BG_LOG,
            darkcolor=BG_LOG,
            lightcolor=BG_LOG,
            arrowcolor=FG_MUTED,
            arrowsize=12,
            width=11,
            relief="flat",
        )
        style.map(
            isim,
            background=[("pressed", "#64748b"), ("active", "#4b5563")],
        )

    return style


def make_card(parent, padx=14, pady=12, bg=None):
    """1px BORDER dış çerçeveli, içi BG_CARD olan düz modern kart.

    Dönüş: (outer_frame, inner_frame)
    """
    renk = bg or BG_CARD
    outer = tk.Frame(
        parent, bg=renk, highlightthickness=1, highlightbackground=BORDER
    )
    inner = tk.Frame(outer, bg=renk)
    inner.pack(fill="both", expand=True, padx=padx, pady=pady)
    return outer, inner
