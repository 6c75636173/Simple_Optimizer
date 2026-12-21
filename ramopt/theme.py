"""Thème clair et moderne de l'application (toutes les couleurs sont ici)."""
from tkinter import font as tkfont, ttk

BG, CARD, TEXT, MUTED = "#f4f6fb", "#ffffff", "#1f2937", "#6b7280"
ACCENT, HOVER, SOFT, LINE = "#2563eb", "#1d4ed8", "#dbeafe", "#dde3ee"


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
    colors = [("disabled", "#b8c2d6"), ("pressed", HOVER), ("active", HOVER)]
    st.map("TButton", background=colors, bordercolor=colors, lightcolor=colors, darkcolor=colors,
           foreground=[("disabled", "white")])

    st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(8, 6, 8, 0))
    st.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(12, 7), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", CARD), ("active", SOFT)],
           foreground=[("selected", ACCENT), ("active", TEXT)])

    st.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=row, borderwidth=1)
    st.map("Treeview", background=[("selected", SOFT)], foreground=[("selected", TEXT)])
    st.configure("Treeview.Heading", background="#eaeef6", foreground=MUTED, relief="flat", padding=(8, 6))
    st.map("Treeview.Heading", background=[("active", SOFT)])

    st.configure("TCombobox", padding=4, arrowcolor=ACCENT)
    st.map("TCombobox", fieldbackground=[("readonly", CARD)],
           selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)])
    for widget in ("TCheckbutton", "TRadiobutton"):
        st.configure(widget, indicatorbackground=CARD, indicatorforeground=ACCENT, padding=3)
        st.map(widget, background=[("active", BG)])
    st.configure("TProgressbar", background=ACCENT, bordercolor=LINE, thickness=10)
    st.configure("TScrollbar", background="#c7d0e0", troughcolor=BG, borderwidth=0, arrowcolor=MUTED)

    for key, value in (("*Text.background", CARD), ("*Text.foreground", TEXT),
                       ("*Listbox.background", CARD), ("*Listbox.foreground", TEXT),
                       ("*Listbox.selectBackground", SOFT), ("*Listbox.selectForeground", TEXT),
                       ("*Toplevel.background", BG), ("*TCombobox*Listbox.background", CARD)):
        root.option_add(key, value)
