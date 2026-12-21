import tkinter as tk
from tkinter import ttk

# END LOGIC


from .theme import col


def pick_from_list(parent, title, items):
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent)
    win.grab_set()
    lb = tk.Listbox(win, width=70, height=10, selectmode="browse")
    for i in items:
        lb.insert("end", i)
    lb.pack(padx=10, pady=10)
    result = []

    def ok():
        if lb.curselection():
            result.append(items[lb.curselection()[0]])
        win.destroy()

    ttk.Button(win, text="Valider", command=ok).pack(pady=(0, 10))
    parent.wait_window(win)
    return result[0] if result else None


def write_text(widget, parts):
    widget.config(state="normal")
    widget.delete("1.0", "end")
    for text, tag in parts:
        if tag:
            widget.insert("end", text, tag)
        else:
            widget.insert("end", text)
    widget.config(state="disabled")


def make_text(parent, height):
    t = tk.Text(parent, height=height, wrap="word", relief="solid", borderwidth=1, padx=10, pady=6,
                font=("Segoe UI", 9), state="disabled")
    t.tag_configure("h", font=("Segoe UI", 9, "bold"))
    t.tag_configure("ok", foreground=col("#4ade80"))
    t.tag_configure("warn", foreground=col("#fbbf24"))
    t.tag_configure("bad", foreground=col("#f87171"))
    return t
