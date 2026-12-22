"""Onglet Disque : gros fichiers/dossiers et optimisation (TRIM ou défragmentation)."""
import os
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk

from .core import fmt
from .diskcheck import stream_command
from .disk_tools import deletable, fixed_drives, scan_space, to_recycle_bin


class DiskTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app, self.busy = app, False
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        drives = fixed_drives() or ["C:\\"]
        self.drive = ttk.Combobox(bar, values=drives, width=6, state="readonly")
        self.drive.set(drives[0])
        self.drive.pack(side="left")
        for text, cmd in (("Analyser l'espace", self.scan), ("Optimiser le lecteur", self.optimize),
                          ("Ouvrir l'emplacement", self.open_location),
                          ("Envoyer à la corbeille", self.recycle)):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=4)
        self.info = ttk.Label(self, text="Choisissez un lecteur.")
        self.info.pack(anchor="w", pady=4)
        nb = self.nb = ttk.Notebook(self, style="Inner.TNotebook")
        nb.pack(fill="both", expand=True)
        self.trees = []
        for title in ("Plus gros fichiers", "Plus gros dossiers"):
            tree = ttk.Treeview(nb, columns=("size", "path"), show="headings")
            tree.heading("size", text="Taille")
            tree.heading("path", text="Chemin")
            tree.column("size", width=90, stretch=False, anchor="e")
            tree.column("path", width=600)
            sb = ttk.Scrollbar(tree, orient="vertical", command=tree.yview)
            sb.pack(side="right", fill="y")
            tree.configure(yscrollcommand=sb.set)
            nb.add(tree, text=title)
            self.trees.append(tree)
        self.log = tk.Text(self, height=7, state="disabled", wrap="word")
        self.log.pack(fill="x", pady=(6, 0))

    def _start(self, message):
        if self.busy:
            messagebox.showinfo("Patientez", "Une opération est déjà en cours.")
            return False
        self.busy = True
        self.info.config(text=message)
        return True

    def _stop(self):
        self.busy = False

    def scan(self):
        root = self.drive.get()
        if not self._start("Analyse en cours… (plusieurs minutes possibles)"):
            return

        def progress(n):
            self.app.q.put(lambda: self.info.config(text=f"Analyse en cours… {n} fichiers lus"))

        def done(result):
            self._stop()
            files, dirs, skipped = result
            for tree, rows in zip(self.trees, (files, dirs)):
                tree.delete(*tree.get_children())
                for size, path in rows:
                    tree.insert("", "end", values=(fmt(size), path))
            self.info.config(text=f"Analyse terminée ({skipped} élément(s) illisible(s)).")

        self.app.bg(lambda: scan_space(root, progress=progress), done, self._stop)

    def _selected(self):
        tree = self.trees[self.nb.index("current")]
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Sélection", "Sélectionnez d'abord un élément.")
            return tree, []
        return tree, [(i, str(tree.item(i, "values")[1])) for i in sel]

    def open_location(self):
        _, items = self._selected()
        if items:
            subprocess.Popen(f'explorer /select,"{items[0][1]}"')

    def recycle(self):
        tree, items = self._selected()
        if not items or self.busy:
            return
        if not all(deletable(p) for _, p in items):
            messagebox.showwarning("Refusé", "La sélection contient un élément système ou protégé.")
            return
        names = "\n".join(p for _, p in items[:10])
        if not messagebox.askyesno("Confirmer", f"Envoyer {len(items)} élément(s) à la corbeille ?\n\n{names}"):
            return
        for iid, path in items:
            if os.path.exists(path) and to_recycle_bin(path):
                tree.delete(iid)
        self.info.config(text="Terminé. Relancez l'analyse pour actualiser les tailles. "
                              "L'espace est libéré quand la corbeille est vidée.")

    def _write(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text.replace("\r", ""))
        self.log.see("end")
        self.log.config(state="disabled")

    def optimize(self):
        drive = self.drive.get().rstrip("\\")
        if not self.app.ensure_admin("L'optimisation d'un lecteur"):
            return
        if not self._start(f"Optimisation de {drive} en cours… Ne fermez pas l'application."):
            return

        def on_text(t):
            self.app.q.put(lambda: self._write(t))

        def done(code):
            self._stop()
            self.info.config(text="Optimisation terminée." if code == 0 else f"Échec de defrag (code {code}).")

        # /O : Windows choisit TRIM (SSD) ou défragmentation (HDD)
        cmd = ["defrag", drive, "/O", "/U", "/V"]
        self.app.bg(lambda: stream_command(cmd, on_text), done, self._stop)
