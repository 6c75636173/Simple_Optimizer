"""Thème sombre et moderne de l'application (toutes les couleurs sont ici)."""
import ctypes
from tkinter import font as tkfont, ttk

BG, CARD, TEXT, MUTED = "#11151e", "#1a1f2b", "#e5e9f2", "#9aa4b8"
ACCENT, HOVER, SOFT, LINE = "#2563eb", "#3b76f0", "#26344f", "#2e3647"
HEAD, TAB_ON = "#222938", "#7cacff"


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
    st.configure("TScrollbar", background="#3a445a", troughcolor=BG, borderwidth=0, arrowcolor=MUTED)

    for key, value in (("*Text.background", CARD), ("*Text.foreground", TEXT),
                       ("*Listbox.background", CARD), ("*Listbox.foreground", TEXT),
                       ("*Listbox.selectBackground", SOFT), ("*Listbox.selectForeground", TEXT),
                       ("*Toplevel.background", BG), ("*TCombobox*Listbox.background", CARD),
                       ("*TCombobox*Listbox.foreground", TEXT), ("*TCombobox*Listbox.selectBackground", SOFT),
                       ("*Text.insertBackground", TEXT), ("*Text.selectBackground", SOFT),
                       ("*Text.highlightBackground", LINE)):
        root.option_add(key, value)
    dark_title_bar(root)
