import os
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .theme import col
from .core import HKLM, _NOWIN, fmt, run_elevated
from .registry import RISK, collect_startup, set_entry
from .tweaks import build_tweaks
from .maintenance import (
    clean_temp,
    create_restore_point,
    defender_add,
    defender_list,
    defender_remove,
)
from .ui_common import pick_from_list

class StartupTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.entries = []
        self.loaded = False
        self.pending_select = False
        self.base_summary = ""

        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="Désactiver", command=lambda: self.change(False)).pack(side="left")
        ttk.Button(bar, text="Réactiver", command=lambda: self.change(True)).pack(side="left", padx=6)
        ttk.Button(bar, text="Sélectionner les optionnels", command=self.select_optional).pack(side="left")
        ttk.Button(bar, text="Rafraîchir", command=self.refresh).pack(side="left", padx=6)

        cols = ("name", "type", "state", "ram", "hint", "cmd")
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="extended")
        for c, t, w, a in (("name", "Nom", 220, "w"), ("type", "Type", 80, "w"), ("state", "État", 80, "w"),
                           ("ram", "RAM actuelle", 90, "e"), ("hint", "Conseil", 130, "w"),
                           ("cmd", "Commande", 320, "w")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("off", foreground=col("#7d879c"))
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        self.summary = ttk.Label(self, padding=(10, 6))
        self.summary.pack(fill="x")
        ttk.Label(self, padding=(10, 0, 10, 8), foreground=col("#9aa4b8"), wraplength=840, justify="left",
                  text="Désactiver est réversible (même mécanisme que le Gestionnaire des tâches). Les services "
                       "passent en démarrage manuel et sont arrêtés immédiatement ; Windows ou vos outils "
                       "peuvent encore les lancer à la demande.").pack(fill="x")

    def on_show(self):
        if not self.loaded:
            self.refresh()

    def select_suggested(self):
        self.select_optional()

    def refresh(self):
        self.loaded = True
        self.app.status.config(text="Analyse du démarrage…")
        self.app.bg(lambda: collect_startup(self.app.svc_orig, self.app.profile), self.fill)

    def fill(self, entries):
        self.entries = entries
        self.tree.delete(*self.tree.get_children())
        for i, e in enumerate(entries):
            self.tree.insert("", "end", iid=str(i), tags=() if e["enabled"] else ("off",),
                             values=(e["name"], e["type"], "Activé" if e["enabled"] else "Désactivé",
                                     fmt(e["ram"]) if e["ram"] else "—", e["hint"], e["cmd"]))
        active = [e for e in entries if e["enabled"]]
        opt = sum(e["ram"] for e in active if e["hint"] == "Optionnel")
        self.base_summary = (f"{len(active)} éléments actifs, RAM actuelle {fmt(sum(e['ram'] for e in active))}, "
                             f"dont ≈ {fmt(opt)} marqués « Optionnel ».")
        self.summary.config(text=self.base_summary)
        self.app.status.config(text="Démarrage analysé.")
        if self.pending_select:
            self.pending_select = False
            self.select_optional()

    def on_select(self, _=None):
        sel = [self.entries[int(i)] for i in self.tree.selection()]
        if sel:
            self.summary.config(text=f"Sélection : {len(sel)} élément(s), ≈ {fmt(sum(e['ram'] for e in sel))} "
                                     "de RAM actuellement utilisée.")
        else:
            self.summary.config(text=self.base_summary)

    def select_optional(self):
        ids = [str(i) for i, e in enumerate(self.entries) if e["hint"] == "Optionnel" and e["enabled"]]
        self.tree.selection_set(ids)

    def change(self, enable):
        sel = [self.entries[int(i)] for i in self.tree.selection()]
        if not sel:
            return
        if any(e["kind"] == "service" or e.get("aroot") == HKLM for e in sel) \
                and not self.app.ensure_admin("Modifier des services ou des démarrages « machine »"):
            return
        if not enable:
            msg = (f"Désactiver {len(sel)} élément(s) ?\nC'est réversible. Les services concernés sont "
                   "arrêtés tout de suite.")
            keep = [e["name"] for e in sel if e["hint"] == "À garder"]
            if keep:
                msg += "\n\nAttention, déconseillé : " + ", ".join(keep)
            if not messagebox.askyesno("Confirmer", msg):
                return

        def job():
            errs = []
            for e in sel:
                try:
                    set_entry(e, enable, self.app.svc_orig)
                except Exception as ex:
                    errs.append(f"• {e['name']} : {ex}")
            return errs

        def done(errs):
            self.app.save()
            self.refresh()
            if errs:
                messagebox.showwarning("Résultat", "Échecs :\n" + "\n".join(errs))

        self.app.bg(job, done)


class TweaksTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.tweaks = build_tweaks()
        self.by_id = {t.id: t for t in self.tweaks}
        self.restore_done = False

        bar = ttk.Frame(self, padding=(10, 10, 10, 2))
        bar.pack(fill="x")
        ttk.Button(bar, text="⚡ Optimisation en 1 clic (recommandés)", command=self.one_click).pack(side="left")
        ttk.Button(bar, text="Appliquer la sélection", command=lambda: self.run("apply")).pack(side="left", padx=6)
        ttk.Button(bar, text="Restaurer la sélection", command=lambda: self.run("revert")).pack(side="left")
        bar2 = ttk.Frame(self, padding=(10, 0, 10, 4))
        bar2.pack(fill="x")
        ttk.Button(bar2, text="Sélectionner les recommandés ★", command=self.select_rec).pack(side="left")
        ttk.Button(bar2, text="Sélectionner tout ce qui est sûr", command=self.select_safe).pack(side="left", padx=6)
        ttk.Button(bar2, text="Rafraîchir", command=self.refresh).pack(side="left")

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(wrap, columns=("risk", "gain", "state"), selectmode="extended", height=11)
        self.tree.heading("#0", text="Tweak  (★ = recommandé pour votre profil)")
        self.tree.heading("risk", text="Risque")
        self.tree.heading("gain", text="Gain")
        self.tree.heading("state", text="État")
        self.tree.column("#0", width=500)
        self.tree.column("risk", width=70, anchor="center")
        self.tree.column("gain", width=90, anchor="center")
        self.tree.column("state", width=110, anchor="center")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("on", foreground=col("#4ade80"))
        self.tree.tag_configure("na", foreground=col("#7d879c"))
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        self.desc = tk.Text(self, height=8, wrap="word", relief="solid", borderwidth=1, padx=10, pady=6,
                            font=("Segoe UI", 9), state="disabled")
        self.desc.tag_configure("h", font=("Segoe UI", 9, "bold"))
        self.desc.pack(fill="x", padx=10, pady=6)
        self.hello()

        tools = ttk.LabelFrame(self, text="Outils", padding=8)
        tools.pack(fill="x", padx=10, pady=(0, 8))
        items = (("Point de restauration", self.t_restore), ("Vider les fichiers temporaires", self.t_temp),
                 ("Réparer Windows (DISM + SFC)", self.t_repair), ("Exclure un dossier de Defender…", self.t_def_add),
                 ("Retirer une exclusion…", self.t_def_del), ("Redémarrer l'Explorateur", self.t_explorer))
        for i, (txt, cmd) in enumerate(items):
            ttk.Button(tools, text=txt, command=cmd).grid(row=i // 3, column=i % 3, sticky="ew", padx=4, pady=3)
        for c in range(3):
            tools.columnconfigure(c, weight=1)
        self.rebuild()

    def on_show(self):
        self.refresh()

    def rebuild(self):
        prof = self.app.profile
        self.tree.delete(*self.tree.get_children())
        cats = []
        for t in self.tweaks:
            if not t.visible(prof):
                continue
            if t.cat not in cats:
                cats.append(t.cat)
                self.tree.insert("", "end", iid="cat:" + t.cat, text=t.cat, open=True)
            self.tree.insert("cat:" + t.cat, "end", iid=t.id, text=t.name + ("   ★" if t.is_rec(prof) else ""),
                             values=(RISK[t.risk], t.tag, "…"))
        self.refresh()

    def refresh(self):
        for t in self.tweaks:
            if not self.tree.exists(t.id):
                continue
            st = t.state()
            txt, tag = (("✔ Appliqué", "on") if st else ("—", "")) if st is not None else ("N/A", "na")
            self.tree.item(t.id, values=(RISK[t.risk], t.tag, txt), tags=(tag,) if tag else ())

    def visible_tweaks(self):
        return [t for t in self.tweaks if t.visible(self.app.profile)]

    def hello(self):
        self.write([("Cliquez sur un tweak pour comprendre ce qu'il fait.\n", "h"),
                    ("Chaque fiche explique : c'est quoi, ce que vous y gagnez, ce que vous perdez. "
                     "Tout est réversible avec « Restaurer ».", "")])

    def write(self, parts):
        d = self.desc
        d.config(state="normal")
        d.delete("1.0", "end")
        for text, tag in parts:
            d.insert("end", text, tag) if tag else d.insert("end", text)
        d.config(state="disabled")

    def on_select(self, _=None):
        ids = [i for i in self.tree.selection() if i in self.by_id]
        if len(ids) == 1:
            t = self.by_id[ids[0]]
            self.write([(t.name + "   (risque : " + RISK[t.risk] + ")\n", "h"),
                        ("C'est quoi : ", "h"), (t.what + "\n", ""),
                        ("Ce que vous y gagnez : ", "h"), (t.win + "\n", ""),
                        ("Ce que vous perdez : ", "h"), (t.lose, "")])
        elif len(ids) > 1:
            self.write([(f"{len(ids)} tweaks sélectionnés.", "h")])

    def select_rec(self):
        prof = self.app.profile
        self.tree.selection_set([t.id for t in self.visible_tweaks() if t.is_rec(prof) and t.state() is False])

    def select_safe(self):
        self.tree.selection_set([t.id for t in self.visible_tweaks() if t.risk == "safe" and t.state() is False])

    def one_click(self):
        prof = self.app.profile
        ids = [t.id for t in self.visible_tweaks() if t.is_rec(prof) and t.state() is False]
        if not ids:
            messagebox.showinfo("Optimisation", "Tout ce qui est recommandé est déjà appliqué.")
            return
        self.tree.selection_set(ids)
        self.run("apply")

    def run(self, action):
        sel = [self.by_id[i] for i in self.tree.selection() if i in self.by_id]
        if not sel:
            return
        if any(t.needs_admin() for t in sel) and not self.app.ensure_admin("Ces tweaks (registre machine, services)"):
            return
        apply_ = action == "apply"
        msg = f"{'Appliquer' if apply_ else 'Restaurer'} {len(sel)} tweak(s) ?"
        warns = [f"• {t.name} : {t.lose}" for t in sel if t.risk != "safe" and apply_]
        if warns:
            msg += "\n\nÀ savoir avant de continuer :\n" + "\n".join(warns)
        if not messagebox.askyesno("Confirmer", msg):
            return
        first = apply_ and not self.restore_done
        self.app.status.config(text="Application en cours…")

        def job():
            rp = create_restore_point() if first else None
            res = []
            for t in sel:
                try:
                    (t.apply if apply_ else t.revert)()
                    res.append((t, None))
                except Exception as ex:
                    res.append((t, str(ex)))
            return rp, res

        self.app.bg(job, lambda r: self.done(apply_, first, r))

    def done(self, apply_, first, result):
        rp, res = result
        if first:
            self.restore_done = True
        self.refresh()
        ok = [t for t, err in res if err is None]
        bad = [(t, err) for t, err in res if err]
        verb = "appliqué(s)" if apply_ else "restauré(s)"
        lines = [f"{len(ok)} tweak(s) {verb}."]
        if first:
            lines.append("Point de restauration créé." if rp else
                         "Point de restauration non créé (protection du système désactivée ou point récent).")
        if any(t.reboot for t in ok):
            lines.append("Un redémarrage est nécessaire pour certains changements.")
        if any(t.explorer for t in ok):
            lines.append("Utilisez « Redémarrer l'Explorateur » pour voir les changements d'interface.")
        if bad:
            lines.append("Échecs :")
            lines += [f"• {t.name} : {err}" for t, err in bad]
        (messagebox.showwarning if bad else messagebox.showinfo)("Résultat", "\n".join(lines))
        self.app.status.config(text=lines[0])

    def t_restore(self):
        self.app.status.config(text="Création du point de restauration…")
        self.app.bg(create_restore_point, lambda ok: messagebox.showinfo(
            "Point de restauration",
            "Point de restauration créé." if ok else
            "Échec : protection du système désactivée, ou un point a déjà été créé dans les dernières 24 h."))

    def t_temp(self):
        if not messagebox.askyesno("Confirmer", "Supprimer les fichiers temporaires de plus d'une heure "
                                                "(%TEMP% et C:\\Windows\\Temp) ?"):
            return
        self.app.status.config(text="Nettoyage en cours…")
        self.app.bg(clean_temp, lambda n: (self.app.status.config(text=f"{fmt(n)} libérés."),
                                           messagebox.showinfo("Nettoyage", f"{fmt(n)} libérés.")))

    def t_repair(self):
        if messagebox.askyesno("Réparer Windows", "Lance DISM puis SFC dans une console administrateur. Cela peut "
                                                  "prendre plusieurs minutes. Continuer ?"):
            if not run_elevated("cmd.exe", "/k DISM /Online /Cleanup-Image /RestoreHealth && sfc /scannow"):
                messagebox.showwarning("Droits administrateur", "L'élévation a été refusée : outil non lancé.")

    def t_def_add(self):
        if not self.app.ensure_admin("Modifier les exclusions de Microsoft Defender"):
            return
        d = filedialog.askdirectory(title="Dossier à exclure de Defender (dossier de confiance)")
        if not d:
            return
        d = os.path.normpath(d)
        if not messagebox.askyesno("Sécurité", f"Defender n'analysera plus :\n{d}\n\nÀ réserver à des dossiers "
                                               "de confiance (vos projets). Continuer ?"):
            return

        def done(r):
            ok, err = r
            messagebox.showinfo("Defender", "Exclusion ajoutée." if ok else "Échec : " + (err or "droits admin ?"))

        self.app.bg(lambda: defender_add(d), done)

    def t_def_del(self):
        if not self.app.ensure_admin("Modifier les exclusions de Microsoft Defender"):
            return

        def listed(items):
            if not items:
                messagebox.showinfo("Defender", "Aucune exclusion de dossier.")
                return
            choice = pick_from_list(self.app, "Retirer une exclusion", items)
            if choice:
                self.app.bg(lambda: defender_remove(choice), lambda r: messagebox.showinfo(
                    "Defender", "Exclusion retirée." if r[0] else "Échec : " + (r[1] or "droits admin ?")))

        self.app.bg(defender_list, listed)

    def t_explorer(self):
        subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], capture_output=True, creationflags=_NOWIN)
