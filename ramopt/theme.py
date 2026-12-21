"""Thèmes clair et sombre de l'application (toutes les couleurs sont ici)."""
import ctypes
from tkinter import font as tkfont, ttk

from .core import load_settings

THEME = load_settings().get("theme", "dark")  # "dark" ou "light", lu au démarrage
DARK = THEME != "light"
_P = (("#11151e", "#1a1f2b", "#e5e9f2", "#9aa4b8", "#2563eb", "#3b76f0", "#26344f", "#2e3647",
       "#222938", "#7cacff", "#3a445a") if DARK else
      ("#f4f6fb", "#ffffff", "#1f2937", "#6b7280", "#2563eb", "#1d4ed8", "#dbeafe", "#dde3ee",
       "#eaeef6", "#2563eb", "#c7d0e0"))
BG, CARD, TEXT, MUTED, ACCENT, HOVER, SOFT, LINE, HEAD, TAB_ON, SCROLL = _P

# couleurs écrites pour le thème sombre -> équivalent clair
_LIGHT = {"3a2f12": "fff3cd", "ffd666": "664d03", "9aa4b8": "666666", "a7b0c3": "555555",
          "8b94a8": "777777", "7d879c": "888888", "4ade80": "1e8c50", "fbbf24": "c27a00",
          "f87171": "c0392b", "e5e9f2": "222222", "1a1f2b": "ffffff", "2e3647": "dddddd",
          "252c3b": "f0f0f0", "14382a": "d5f0e0"}


def col(dark):
    return dark if DARK else "#" + _LIGHT.get(dark[1:], dark[1:])


def dark_title_bar(window):
    """Barre de titre sombre (Windows 10 récent et 11) ; sans effet ailleurs."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
    except Exception:
        pass


def apply_theme(root):
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name).configure(family="Segoe UI", size=10)
    row = tkfont.nametofont("TkDefaultFont").metrics("linespace") + 10
    root.configure(background=BG)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, bordercolor=LINE, lightcolor=LINE,
                 darkcolor=LINE, troughcolor=LINE, focuscolor=ACCENT, fieldbackground=CARD)

    st.configure("TButton", background=ACCENT, foreground="white", bordercolor=ACCENT,
                 lightcolor=ACCENT, darkcolor=ACCENT, focuscolor="white", padding=(14, 6))
    colors = [("disabled", LINE), ("pressed", HOVER), ("active", HOVER)]
    st.map("TButton", background=colors, bordercolor=colors, lightcolor=colors, darkcolor=colors,
           foreground=[("disabled", MUTED)])

    st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(8, 6, 8, 0))
    st.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(12, 7), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", CARD), ("active", SOFT)],
           foreground=[("selected", TAB_ON), ("active", TEXT)])

    st.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=row, borderwidth=1)
    st.map("Treeview", background=[("selected", SOFT)], foreground=[("selected", TEXT)])
    st.configure("Treeview.Heading", background=HEAD, foreground=MUTED, relief="flat", padding=(8, 6))
    st.map("Treeview.Heading", background=[("active", SOFT)])

    st.configure("TCombobox", padding=4, arrowcolor=TAB_ON, background=CARD, foreground=TEXT)
    st.map("TCombobox", fieldbackground=[("readonly", CARD)],
           selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)], foreground=[("readonly", TEXT)])
    for widget in ("TCheckbutton", "TRadiobutton"):
        st.configure(widget, indicatorbackground=CARD, indicatorforeground=ACCENT, padding=3)
        st.map(widget, background=[("active", BG)])
    st.configure("TProgressbar", background=ACCENT, bordercolor=LINE, thickness=10)
    st.configure("TScrollbar", background=SCROLL, troughcolor=BG, borderwidth=0, arrowcolor=MUTED)

    for key, value in (("*Text.background", CARD), ("*Text.foreground", TEXT),
                       ("*Listbox.background", CARD), ("*Listbox.foreground", TEXT),
                       ("*Listbox.selectBackground", SOFT), ("*Listbox.selectForeground", TEXT),
                       ("*Toplevel.background", BG), ("*TCombobox*Listbox.background", CARD),
                       ("*TCombobox*Listbox.foreground", TEXT), ("*TCombobox*Listbox.selectBackground", SOFT),
                       ("*Text.insertBackground", TEXT), ("*Text.selectBackground", SOFT),
                       ("*Text.highlightBackground", LINE)):
        root.option_add(key, value)
    if DARK:
        dark_title_bar(root)
