"""Thèmes clair et sombre au style iOS (couleurs système, boutons arrondis, interrupteurs)."""
import ctypes
from tkinter import font as tkfont, ttk

from .core import load_settings

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # sans Pillow : mêmes couleurs, mais boutons et cases classiques
    Image = None

THEME = load_settings().get("theme", "dark")  # "dark" ou "light", lu au démarrage
DARK = THEME != "light"
_P = (("#000000", "#1c1c1e", "#ffffff", "#8e8e93", "#0a84ff", "#409cff", "#0a2a4a", "#38383a",
       "#1c1c1e", "#0a84ff", "#48484a", "#30d158") if DARK else
      ("#f2f2f7", "#ffffff", "#000000", "#8e8e93", "#007aff", "#0062cc", "#e5f0ff", "#c6c6c8",
       "#f2f2f7", "#007aff", "#c7c7cc", "#34c759"))
BG, CARD, TEXT, MUTED, ACCENT, HOVER, SOFT, LINE, HEAD, TAB_ON, SCROLL, GREEN = _P

# couleurs écrites dans les onglets (valeurs sombres d'origine) -> couleur du thème actif
_MAP = {"#1a1f2b": CARD, "#2e3647": LINE, "#252c3b": HEAD, "#e5e9f2": TEXT,
        "#4ade80": GREEN, "#f87171": "#ff453a" if DARK else "#ff3b30",
        "#fbbf24": "#ff9f0a" if DARK else "#ff9500"}
_LIGHT = {"#3a2f12": "#fff3cd", "#ffd666": "#664d03", "#9aa4b8": "#666666", "#a7b0c3": "#555555",
          "#8b94a8": "#777777", "#7d879c": "#888888", "#14382a": "#d5f0e0"}


def col(dark):
    return _MAP.get(dark) or (dark if DARK else _LIGHT.get(dark, dark))


def dark_title_bar(window):
    """Barre de titre sombre (Windows 10 récent et 11) ; sans effet ailleurs."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
    except Exception:
        pass


def _img(draw_fn, w, h, k=4):
    im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(im), k)
    return ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))


def _button_img(color):
    return _img(lambda d, k: d.rounded_rectangle([0, 0, 32 * k - 1, 32 * k - 1], 10 * k, fill=color), 32, 32)


def _switch_img(on):
    track = GREEN if on else ("#39393d" if DARK else "#e9e9ea")

    def draw(d, k):
        d.rounded_rectangle([0, 0, 51 * k - 1, 31 * k - 1], 15.5 * k, fill=track)
        x = 22 if on else 2
        d.ellipse([x * k, 2 * k, (x + 27) * k - 1, 29 * k - 1], fill="#ffffff")
    return _img(draw, 60, 31)  # 51 px d'interrupteur + 9 px d'espace transparent


def _ios_elements(st, root):
    """Boutons arrondis et interrupteurs ; les images doivent rester référencées."""
    root._ios_imgs = imgs = {n: _button_img(c) for n, c in
                             (("n", ACCENT), ("h", HOVER), ("p", HOVER), ("d", LINE))}
    st.element_create("ios.button", "image", imgs["n"], ("disabled", imgs["d"]),
                      ("pressed", imgs["p"]), ("active", imgs["h"]), border=12, sticky="nswe")
    st.layout("TButton", [("ios.button", {"sticky": "nswe", "children": [
        ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
    imgs["off"], imgs["on"] = _switch_img(False), _switch_img(True)
    st.element_create("ios.switch", "image", imgs["off"], ("selected", imgs["on"]), sticky="")
    st.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("ios.switch", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "nswe"})]})]})])


def apply_theme(root):
    families = set(tkfont.families())
    face = next((f for f in ("Segoe UI Variable Text", "Segoe UI") if f in families), "TkDefaultFont")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name).configure(family=face, size=10)
    row = tkfont.nametofont("TkDefaultFont").metrics("linespace") + 12
    root.configure(background=BG)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, bordercolor=LINE, lightcolor=LINE,
                 darkcolor=LINE, troughcolor=LINE, focuscolor=BG, fieldbackground=CARD)

    # le fond du style remplit les coins : il doit être celui de la page pour que le bouton paraisse arrondi
    st.configure("TButton", background=BG, foreground="white", bordercolor=BG, lightcolor=BG,
                 darkcolor=BG, focuscolor=BG, padding=(16, 7), relief="flat")
    st.map("TButton", foreground=[("disabled", MUTED)], background=[("pressed", BG), ("active", BG)],
           bordercolor=[("pressed", BG), ("active", BG)], lightcolor=[("active", BG)], darkcolor=[("active", BG)])

    # barre d'onglets en bas, comme sur iPhone ; Inner.TNotebook = onglets classiques en haut
    st.configure("TNotebook", background=BG, borderwidth=0, tabposition="s", tabmargins=(0, 0, 0, 0))
    st.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(12, 9), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", BG), ("active", BG)],
           foreground=[("selected", TAB_ON), ("active", TEXT)])
    flat = dict(bordercolor=BG, lightcolor=BG, darkcolor=BG)
    for name in ("TNotebook", "TNotebook.Tab", "Inner.TNotebook", "Inner.TNotebook.Tab"):
        st.configure(name, **flat)
        if name.endswith("Tab"):
            st.map(name, bordercolor=[("selected", BG)], lightcolor=[("selected", BG)], darkcolor=[("selected", BG)])
    st.configure("Inner.TNotebook", background=BG, borderwidth=0, tabposition="nw", tabmargins=(0, 0, 0, 4))
    st.configure("Inner.TNotebook.Tab", background=BG, foreground=MUTED, padding=(12, 6), borderwidth=0)
    st.map("Inner.TNotebook.Tab", background=[("selected", SOFT), ("active", BG)],
           foreground=[("selected", TAB_ON), ("active", TEXT)])

    st.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=row, borderwidth=0,
                 bordercolor=CARD, lightcolor=CARD, darkcolor=CARD)
    st.map("Treeview", background=[("selected", SOFT)], foreground=[("selected", TEXT)])
    st.configure("Treeview.Heading", background=HEAD, foreground=MUTED, relief="flat", padding=(8, 7))
    st.map("Treeview.Heading", background=[("active", HEAD)])

    st.configure("TCombobox", padding=5, arrowcolor=TAB_ON, background=CARD, foreground=TEXT)
    st.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", TEXT)],
           selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)])
    st.configure("TEntry", padding=5, fieldbackground=CARD)
    st.configure("TCheckbutton", padding=6)
    st.configure("TRadiobutton", indicatorbackground=CARD, indicatorforeground=ACCENT, padding=4)
    st.map("TRadiobutton", background=[("active", BG)])
    st.configure("TLabelframe", background=BG, bordercolor=LINE)
    st.configure("TLabelframe.Label", background=BG, foreground=MUTED)
    st.configure("TProgressbar", background=ACCENT, bordercolor=LINE, thickness=8)
    st.configure("TScrollbar", background=SCROLL, troughcolor=BG, borderwidth=0, arrowcolor=MUTED)
    if Image is not None:
        try:
            _ios_elements(st, root)
        except Exception:  # Tk ou Pillow trop ancien : on garde les widgets classiques
            pass

    for key, value in (("*Text.background", CARD), ("*Text.foreground", TEXT),
                       ("*Listbox.background", CARD), ("*Listbox.foreground", TEXT),
                       ("*Listbox.selectBackground", SOFT), ("*Listbox.selectForeground", TEXT),
                       ("*Toplevel.background", BG), ("*TCombobox*Listbox.background", CARD),
                       ("*TCombobox*Listbox.foreground", TEXT), ("*TCombobox*Listbox.selectBackground", SOFT),
                       ("*Text.insertBackground", TEXT), ("*Text.selectBackground", SOFT),
                       ("*Text.highlightBackground", BG), ("*Text.borderWidth", 0)):
        root.option_add(key, value)
    if DARK:
        dark_title_bar(root)
