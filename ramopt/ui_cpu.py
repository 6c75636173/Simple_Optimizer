import os
import psutil
from tkinter import messagebox, simpledialog, ttk

from .theme import col
from .core import CRITICAL_EXES, fmt
from .registry import (
    CpuProcessTracker,
    IFEO_PRIO_LABELS,
    RISK,
    _norm_exe,
    collect_bg_tasks,
    ifeo_get_rules,
    ifeo_set_low_priority,
    set_bg_task,
)
from .tweaks import build_cpu_tweaks
from .maintenance import create_restore_point
from .min_items import collect_min_items, set_min_item
from .ui_common import make_text, write_text

class MinProcTab(ttk.Frame):
    """Désactivation durable de tout ce qui crée des processus en arrière-plan."""
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.items = []
        self.loaded = False
        self.restore_done = False
        bar = ttk.Frame(self, padding=(6, 8, 6, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="Désactiver la sélection", command=lambda: self.change(True)).pack(side="left")
        ttk.Button(bar, text="Réactiver la sélection", command=lambda: self.change(False)).pack(side="left", padx=6)
        ttk.Button(bar, text="Sélectionner les conseillés ★", command=self.select_advised).pack(side="left")
        ttk.Button(bar, text="Rafraîchir", command=self.refresh).pack(side="left", padx=6)
        self.summary = ttk.Label(self, padding=(6, 0, 6, 6), text="Analyse…")
        self.summary.pack(fill="x")
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=6)
        self.tree = ttk.Treeview(wrap, columns=("name", "type", "state", "info"), show="headings",
                                 selectmode="extended")
        for c, t, w in (("name", "Élément (★ = conseillé)", 380), ("type", "Type", 110),
                        ("state", "État", 90), ("info", "Ce que ça change / commande", 320)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("off", foreground=col("#4ade80"))
        self.info = ttk.Label(self, padding=(6, 6), foreground=col("#9aa4b8"), wraplength=860, justify="left",
                              text="Les changements sont écrits dans Windows : ils restent après un redémarrage, "
                                   "même app fermée. Une grosse mise à jour Windows peut en réactiver certains.")
        self.info.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

    def refresh(self):
        self.loaded = True
        self.summary.config(text="Analyse en cours… (quelques secondes)")
        svc, prof = dict(self.app.svc_orig), self.app.profile
        self.app.bg(lambda: collect_min_items(svc, prof), self.fill,
                    lambda: self.summary.config(text="Analyse impossible."))

    def fill(self, items):
        self.items = items
        self.tree.delete(*self.tree.get_children())
        for i, x in enumerate(items):
            self.tree.insert("", "end", iid=str(i), tags=("off",) if x["off"] else (),
                             values=(x["name"] + ("  ★" if x["advised"] else ""), x["type"],
                                     "Désactivé" if x["off"] else "Actif", x["info"]))
        n_off = sum(x["off"] for x in items)
        self.summary.config(text=f"Processus actifs : {len(psutil.pids())}   |   {n_off} élément(s) désactivé(s) "
                                 f"sur {len(items)}")

    def on_select(self, _=None):
        sel = self.tree.selection()
        if len(sel) == 1:
            x = self.items[int(sel[0])]
            self.info.config(text=x["name"] + " : " + x["info"])

    def select_advised(self):
        self.tree.selection_set([str(i) for i, x in enumerate(self.items) if x["advised"] and not x["off"]])

    def change(self, disable):
        sel = [self.items[int(i)] for i in self.tree.selection()]
        sel = [x for x in sel if x["off"] != disable]
        if not sel or not self.app.ensure_admin("Désactiver ou réactiver des services, tâches et programmes"):
            return
        msg = f"{'Désactiver' if disable else 'Réactiver'} {len(sel)} élément(s) ?"
        if disable:
            msg += ("\n\nLes programmes concernés seront fermés : enregistrez votre travail.\n"
                    + "\n".join(f"• {x['name']}" for x in sel[:15]) + ("\n…" if len(sel) > 15 else ""))
        if not messagebox.askyesno("Confirmer", msg):
            return
        first = disable and not self.restore_done
        self.summary.config(text="Application en cours…")

        def job():
            if first:
                create_restore_point()
            errs = []
            for x in sel:
                try:
                    set_min_item(x, disable, self.app.svc_orig)
                except Exception as ex:
                    errs.append(f"• {x['name']} : {ex}")
            return errs

        def done(errs):
            if first:
                self.restore_done = True
            self.app.save()
            self.refresh()
            text = f"{len(sel) - len(errs)} élément(s) modifié(s). Redémarrez le PC pour l'effet complet."
            if errs:
                text += "\n\nÉchecs :\n" + "\n".join(errs)
            (messagebox.showwarning if errs else messagebox.showinfo)("Résultat", text)

        self.app.bg(job, done)


class CpuTab(ttk.Frame):
    """Onglet Processus & Processeur : règles IFEO persistantes, réduction de processus et tâches planifiées."""
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.tracker = CpuProcessTracker()
        self.proc_groups = {}
        self.ifeo_rules = ifeo_get_rules()
        self.cpu_tweaks = build_cpu_tweaks()
        self.cpu_by_id = {t.id: t for t in self.cpu_tweaks}
        self.tasks = []
        self.tasks_loaded = False

        # --- En-tête CPU + compteur de processus
        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        self.cpu_label = ttk.Label(top, font=("Segoe UI", 11, "bold"), text="CPU : …")
        self.cpu_label.pack(anchor="w")
        self.cpu_bar = ttk.Progressbar(top, maximum=100)
        self.cpu_bar.pack(fill="x", pady=4)
        self.cpu_detail = ttk.Label(top, foreground=col("#a7b0c3"),
                                    text="Les règles de priorité (IFEO), réglages système et tâches planifiées "
                                         "désactivées persistent après redémarrage même lorsque l'app est fermée.")
        self.cpu_detail.pack(anchor="w")

        # --- Sous-onglets
        sub = ttk.Notebook(self, style="Inner.TNotebook")
        sub.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        self.sub_nb = sub

        # 1) Processus & Priorités persistantes
        p_tab = ttk.Frame(sub)
        sub.add(p_tab, text="  Processus & Priorités persistantes  ")
        p_bar = ttk.Frame(p_tab, padding=(6, 8, 6, 4))
        p_bar.pack(fill="x")
        ttk.Button(p_bar, text="Terminer maintenant", command=self.kill_proc).pack(side="left")
        ttk.Button(p_bar, text="Priorité Basse (persistant)", command=lambda: self.set_ifeo(True)).pack(side="left", padx=6)
        ttk.Button(p_bar, text="Priorité Normale (restaurer)", command=lambda: self.set_ifeo(False)).pack(side="left")
        ttk.Button(p_bar, text="Ajouter un .exe…", command=self.add_exe_rule).pack(side="left", padx=6)

        p_wrap = ttk.Frame(p_tab)
        p_wrap.pack(fill="both", expand=True, padx=6)
        cols = ("name", "count", "threads", "cpu", "ram", "prio")
        self.proc_tree = ttk.Treeview(p_wrap, columns=cols, show="headings", selectmode="browse")
        for c, t, w, a in (("name", "Processus", 260, "w"), ("count", "Instances", 75, "e"),
                           ("threads", "Threads", 75, "e"), ("cpu", "CPU %", 80, "e"),
                           ("ram", "RAM", 95, "e"), ("prio", "Règle Windows (persistante)", 230, "w")):
            self.proc_tree.heading(c, text=t)
            self.proc_tree.column(c, width=w, anchor=a)
        sb1 = ttk.Scrollbar(p_wrap, orient="vertical", command=self.proc_tree.yview)
        self.proc_tree.configure(yscrollcommand=sb1.set)
        self.proc_tree.pack(side="left", fill="both", expand=True)
        sb1.pack(side="right", fill="y")
        self.proc_tree.tag_configure("low", foreground=col("#4ade80"))
        self.proc_tree.tag_configure("offline", foreground=col("#8b94a8"))
        ttk.Label(p_tab, padding=(6, 6), foreground=col("#9aa4b8"), wraplength=860, justify="left",
                  text="« Priorité Basse (persistant) » inscrit une règle dans le registre Windows (IFEO PerfOptions) : "
                       "le processus est bridé immédiatement et redémarrera toujours en priorité CPU basse et E/S "
                       "très basse, même après redémarrage du PC et sans RAM Optimizer lancé.").pack(fill="x")

        # 2) Réglages Processeur & Réduction de processus
        r_tab = ttk.Frame(sub)
        sub.add(r_tab, text="  Réduction de processus & CPU  ")
        r_bar = ttk.Frame(r_tab, padding=(6, 8, 6, 4))
        r_bar.pack(fill="x")
        ttk.Button(r_bar, text="Appliquer la sélection", command=lambda: self.run_cpu_tweaks("apply")).pack(side="left")
        ttk.Button(r_bar, text="Restaurer la sélection", command=lambda: self.run_cpu_tweaks("revert")).pack(side="left", padx=6)
        ttk.Button(r_bar, text="Sélectionner les recommandés ★", command=self.select_rec_cpu).pack(side="left")
        ttk.Button(r_bar, text="Rafraîchir", command=self.rebuild_cpu_tweaks).pack(side="left", padx=6)

        r_wrap = ttk.Frame(r_tab)
        r_wrap.pack(fill="both", expand=True, padx=6)
        self.cpu_tree = ttk.Treeview(r_wrap, columns=("risk", "gain", "state"), selectmode="extended", height=8)
        self.cpu_tree.heading("#0", text="Réglage système persistant  (★ = recommandé)")
        self.cpu_tree.heading("risk", text="Risque")
        self.cpu_tree.heading("gain", text="Gain")
        self.cpu_tree.heading("state", text="État")
        self.cpu_tree.column("#0", width=500)
        self.cpu_tree.column("risk", width=70, anchor="center")
        self.cpu_tree.column("gain", width=110, anchor="center")
        self.cpu_tree.column("state", width=110, anchor="center")
        sb2 = ttk.Scrollbar(r_wrap, orient="vertical", command=self.cpu_tree.yview)
        self.cpu_tree.configure(yscrollcommand=sb2.set)
        self.cpu_tree.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        self.cpu_tree.tag_configure("on", foreground=col("#4ade80"))
        self.cpu_tree.bind("<<TreeviewSelect>>", self.on_cpu_tweak_select)

        self.cpu_desc = make_text(r_tab, 6)
        self.cpu_desc.pack(fill="x", padx=6, pady=6)
        write_text(self.cpu_desc, [("Sélectionnez un réglage pour voir son effet. ", "h"),
                                   ("Tous ces réglages sont écrits dans Windows et restent actifs après redémarrage "
                                    "même si l'application est fermée.", "")])

        # 3) Tâches planifiées en arrière-plan
        t_tab = ttk.Frame(sub)
        sub.add(t_tab, text="  Tâches planifiées (arrière-plan)  ")
        t_bar = ttk.Frame(t_tab, padding=(6, 8, 6, 4))
        t_bar.pack(fill="x")
        ttk.Button(t_bar, text="Désactiver la sélection", command=lambda: self.toggle_tasks(False)).pack(side="left")
        ttk.Button(t_bar, text="Réactiver la sélection", command=lambda: self.toggle_tasks(True)).pack(side="left", padx=6)
        ttk.Button(t_bar, text="Sélectionner les optionnelles", command=self.select_opt_tasks).pack(side="left")
        ttk.Button(t_bar, text="Rafraîchir", command=self.refresh_tasks).pack(side="left", padx=6)

        t_wrap = ttk.Frame(t_tab)
        t_wrap.pack(fill="both", expand=True, padx=6)
        self.task_tree = ttk.Treeview(t_wrap, columns=("name", "cat", "state", "hint", "path"),
                                      show="headings", selectmode="extended")
        for c, t, w, a in (("name", "Tâche planifiée", 250, "w"), ("cat", "Catégorie", 150, "w"),
                           ("state", "État", 80, "center"), ("hint", "Conseil", 95, "center"),
                           ("path", "Chemin Windows", 280, "w")):
            self.task_tree.heading(c, text=t)
            self.task_tree.column(c, width=w, anchor=a)
        sb3 = ttk.Scrollbar(t_wrap, orient="vertical", command=self.task_tree.yview)
        self.task_tree.configure(yscrollcommand=sb3.set)
        self.task_tree.pack(side="left", fill="both", expand=True)
        sb3.pack(side="right", fill="y")
        self.task_tree.tag_configure("off", foreground=col("#7d879c"))
        self.task_desc = make_text(t_tab, 4)
        self.task_desc.pack(fill="x", padx=6, pady=6)
        write_text(self.task_desc, [("Ces tâches réveillent régulièrement des processus invisibles (télémétrie, "
                                     "mises à jour silencieuses). ", "h"),
                                    ("Les désactiver reste effectif après redémarrage même app fermée, et peut être "
                                     "annulé à tout moment.", "")])
        self.task_tree.bind("<<TreeviewSelect>>", self.on_task_select)

        # 4) Minimum de processus
        self.min_tab = MinProcTab(sub, app)
        sub.add(self.min_tab, text="  Minimum de processus  ")

        sub.bind("<<NotebookTabChanged>>", self.on_sub_tab)
        self.rebuild_cpu_tweaks()
        psutil.cpu_percent(None)  # amorce mesure CPU globale

    def on_show(self):
        self.ifeo_rules = ifeo_get_rules()
        self.rebuild_cpu_tweaks()
        self.update_live()

    def on_sub_tab(self, _=None):
        if self.sub_nb.index("current") == 2 and not self.tasks_loaded:
            self.refresh_tasks()
        elif self.sub_nb.index("current") == 3 and not self.min_tab.loaded:
            self.min_tab.refresh()

    def update_live(self):
        """Appelé périodiquement par App.refresh() quand la fenêtre est visible."""
        cpu_pct = psutil.cpu_percent(None)
        self.cpu_bar["value"] = cpu_pct
        freq = psutil.cpu_freq()
        freq_txt = f" · {freq.current / 1000:.2f} GHz" if freq and freq.current else ""
        phys = psutil.cpu_count(logical=False) or "?"
        logi = psutil.cpu_count(logical=True) or "?"
        groups, n_procs, n_threads = self.tracker.sample()
        self.proc_groups = groups
        self.cpu_label.config(
            text=f"CPU : {cpu_pct:.0f} % ({phys} cœurs / {logi} threads{freq_txt})   |   "
                 f"Processus actifs : {n_procs}   |   Threads : {n_threads}"
        )

        # Mise à jour de la table des processus uniquement si le sous-onglet 0 est affiché
        if self.sub_nb.index("current") == 0:
            sel = self.proc_tree.selection()
            sel_name = self.proc_tree.item(sel[0])["values"][0] if sel else None
            self.proc_tree.delete(*self.proc_tree.get_children())

            rows = []
            seen_lower = set()
            for name, g in groups.items():
                low = name.lower()
                seen_lower.add(low)
                prio_code = self.ifeo_rules.get(low)
                prio_txt = IFEO_PRIO_LABELS.get(prio_code, "Normale (défaut)") if prio_code else "Normale (défaut)"
                tag = ("low",) if prio_code == 1 else ()
                rows.append((g["cpu"], g["rss"], name, len(g["pids"]), g["threads"], prio_txt, tag))

            # Afficher aussi les règles IFEO actives dont l'application est actuellement fermée
            for exe_low, prio_code in sorted(self.ifeo_rules.items()):
                if exe_low not in seen_lower:
                    prio_txt = IFEO_PRIO_LABELS.get(prio_code, f"Code {prio_code}")
                    rows.append((-1.0, 0, exe_low, 0, 0, prio_txt + " (arrêté)", ("offline",)))

            rows.sort(key=lambda r: (-r[0], -r[1], r[2].lower()))
            for cpu_v, rss_v, name, cnt, thr, prio_txt, tag in rows[:60]:
                cpu_str = f"{cpu_v:.1f} %" if cpu_v >= 0 else "—"
                ram_str = fmt(rss_v) if cnt > 0 else "—"
                iid = self.proc_tree.insert("", "end", tags=tag,
                                            values=(name, cnt, thr if cnt > 0 else "—", cpu_str, ram_str, prio_txt))
                if name == sel_name:
                    self.proc_tree.selection_set(iid)

    # -- Actions processus & IFEO
    def _selected_proc_name(self):
        sel = self.proc_tree.selection()
        if not sel:
            return None
        return str(self.proc_tree.item(sel[0])["values"][0])

    def kill_proc(self):
        name = self._selected_proc_name()
        if not name:
            return
        if name.lower() in CRITICAL_EXES:
            messagebox.showwarning("Refusé", f"« {name} » est un processus système protégé.")
            return
        g = self.proc_groups.get(name)
        if not g or not g["pids"]:
            messagebox.showinfo("Info", f"Aucune instance active de « {name} ».")
            return
        if os.getpid() in g["pids"]:
            messagebox.showwarning("Refusé", "Impossible de terminer RAM Optimizer lui-même.")
            return
        if not messagebox.askyesno("Confirmer",
                                   f"Terminer immédiatement {len(g['pids'])} processus « {name} » ?\n"
                                   "Les données non enregistrées seront perdues."):
            return
        killed = 0
        for pid in g["pids"]:
            try:
                psutil.Process(pid).terminate()
                killed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        self.app.status.config(text=f"{killed} processus « {name} » terminé(s).")

    def set_ifeo(self, low_prio: bool):
        name = self._selected_proc_name()
        if not name:
            return
        self._apply_ifeo_exe(name, low_prio)

    def add_exe_rule(self):
        txt = simpledialog.askstring(
            "Règle persistante par exécutable",
            "Nom du fichier exécutable à brider en priorité Basse au démarrage\n(exemple : chrome.exe, discord.exe) :",
            parent=self)
        if txt and txt.strip():
            self._apply_ifeo_exe(txt.strip(), True)

    def _apply_ifeo_exe(self, name: str, low_prio: bool):
        exe = _norm_exe(name)
        if exe in CRITICAL_EXES:
            messagebox.showwarning("Refusé", f"« {exe} » est un composant Windows protégé : règle refusée.")
            return
        if not self.app.ensure_admin("Modifier les priorités persistantes Windows (IFEO)"):
            return
        try:
            changed = ifeo_set_low_priority(exe, low_prio)
        except Exception as ex:
            messagebox.showerror("Erreur", str(ex))
            return
        self.ifeo_rules = ifeo_get_rules()
        self.app.save()
        self.update_live()
        if low_prio:
            msg = (f"Règle persistante activée pour « {exe} » ({changed} instance(s) bridée(s) immédiatement). "
                   "Elle restera active après redémarrage même si l'application est fermée.")
        else:
            msg = f"Règle persistante supprimée pour « {exe} » ({changed} instance(s) restaurée(s) en priorité normale)."
        self.app.status.config(text=msg)
        messagebox.showinfo("Priorité persistante", msg)

    # -- Réglages CPU & Réduction de processus
    def rebuild_cpu_tweaks(self):
        prof = self.app.profile
        self.cpu_tree.delete(*self.cpu_tree.get_children())
        for t in self.cpu_tweaks:
            if not t.visible(prof):
                continue
            st = t.state()
            txt, tag = (("✔ Appliqué", "on") if st else ("—", "")) if st is not None else ("N/A", "")
            self.cpu_tree.insert("", "end", iid=t.id, text=t.name + ("   ★" if t.is_rec(prof) else ""),
                                 values=(RISK[t.risk], t.tag, txt), tags=(tag,) if tag else ())

    def on_cpu_tweak_select(self, _=None):
        ids = [i for i in self.cpu_tree.selection() if i in self.cpu_by_id]
        if len(ids) == 1:
            t = self.cpu_by_id[ids[0]]
            write_text(self.cpu_desc, [
                (t.name + "   (risque : " + RISK[t.risk] + ")\n", "h"),
                ("C'est quoi : ", "h"), (t.what + "\n", ""),
                ("Ce que vous y gagnez : ", "h"), (t.win + "\n", ""),
                ("Ce que vous perdez : ", "h"), (t.lose, ""),
            ])

    def select_rec_cpu(self):
        prof = self.app.profile
        self.cpu_tree.selection_set([t.id for t in self.cpu_tweaks
                                     if t.visible(prof) and t.is_rec(prof) and t.state() is False])

    def run_cpu_tweaks(self, action: str):
        sel = [self.cpu_by_id[i] for i in self.cpu_tree.selection() if i in self.cpu_by_id]
        if not sel:
            return
        if not self.app.ensure_admin("Modifier les réglages processeur et services système"):
            return
        apply_ = action == "apply"
        msg = f"{'Appliquer' if apply_ else 'Restaurer'} {len(sel)} réglage(s) CPU / processus ?"
        if not messagebox.askyesno("Confirmer", msg):
            return

        def job():
            res = []
            for t in sel:
                try:
                    (t.apply if apply_ else t.revert)()
                    res.append((t, None))
                except Exception as ex:
                    res.append((t, str(ex)))
            return res

        def done(res):
            self.rebuild_cpu_tweaks()
            ok = [t for t, err in res if err is None]
            bad = [(t, err) for t, err in res if err]
            lines = [f"{len(ok)} réglage(s) {'appliqué(s)' if apply_ else 'restauré(s)'} (persistant après redémarrage)."]
            if any(t.reboot for t in ok):
                lines.append("Un redémarrage de Windows est nécessaire pour appliquer le regroupement des processus.")
            if bad:
                lines += ["Échecs :"] + [f"• {t.name} : {err}" for t, err in bad]
            (messagebox.showwarning if bad else messagebox.showinfo)("Résultat", "\n".join(lines))
            self.app.status.config(text=lines[0])

        self.app.bg(job, done)

    # -- Tâches planifiées en arrière-plan
    def refresh_tasks(self):
        self.tasks_loaded = True
        self.app.status.config(text="Analyse des tâches planifiées en arrière-plan…")
        self.app.bg(collect_bg_tasks, self.fill_tasks)

    def fill_tasks(self, tasks):
        self.tasks = tasks
        self.task_tree.delete(*self.task_tree.get_children())
        for i, t in enumerate(tasks):
            self.task_tree.insert("", "end", iid=str(i), tags=() if t["enabled"] else ("off",),
                                  values=(t["name"], t["cat"], "Activée" if t["enabled"] else "Désactivée",
                                          t["hint"], t["full"]))
        active_opt = sum(1 for t in tasks if t["enabled"] and t["hint"] == "Optionnel")
        self.app.status.config(text=f"{len(tasks)} tâche(s) analysée(s), dont {active_opt} optionnelle(s) active(s).")

    def on_task_select(self, _=None):
        sel = self.task_tree.selection()
        if len(sel) == 1:
            t = self.tasks[int(sel[0])]
            write_text(self.task_desc, [
                (t["name"] + "\n", "h"),
                ("Chemin : ", "h"), (t["full"] + "\n", ""),
                ("Rôle : ", "h"), (t["desc"], ""),
            ])

    def select_opt_tasks(self):
        self.task_tree.selection_set([str(i) for i, t in enumerate(self.tasks)
                                      if t["enabled"] and t["hint"] == "Optionnel"])

    def toggle_tasks(self, enable: bool):
        sel = [self.tasks[int(i)] for i in self.task_tree.selection()]
        if not sel:
            return
        if not self.app.ensure_admin("Activer ou désactiver des tâches planifiées Windows"):
            return
        if not enable and not messagebox.askyesno(
                "Confirmer",
                f"Désactiver {len(sel)} tâche(s) planifiée(s) ?\n"
                "Elles ne se déclencheront plus en arrière-plan, même après redémarrage et app fermée."):
            return

        def job():
            errs = []
            for t in sel:
                try:
                    set_bg_task(t["full"], enable)
                except Exception as ex:
                    errs.append(f"• {t['name']} : {ex}")
            return errs

        def done(errs):
            self.refresh_tasks()
            if errs:
                messagebox.showwarning("Résultat", "Certaines tâches nécessitent des droits SYSTEM :\n" + "\n".join(errs))
            else:
                self.app.status.config(text=f"{len(sel)} tâche(s) mise(s) à jour.")

        self.app.bg(job, done)
