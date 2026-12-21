import time
import tkinter as tk
from tkinter import messagebox, ttk

from .theme import col
from .core import fmt
from .registry import RISK
from .apps import catalog_lookup, list_apps, remove_app, restore_app
from .history import top_peaks
from .analysis import build_recommendations, gather_context
from .ui_common import make_text, write_text

class AnalyzeTab(ttk.Frame):
    SEV = {"crit": "Urgent", "warn": "À voir", "info": "Info"}

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.recs = []
        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        self.btn = ttk.Button(bar, text="🔍 Analyser mon PC", command=self.run)
        self.btn.pack(side="left")
        self.pb = ttk.Progressbar(bar, mode="indeterminate", length=150)
        ttk.Label(bar, foreground=col("#9aa4b8"), text="  L'analyse ne modifie rien : elle propose des actions chiffrées."
                  ).pack(side="left")

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(wrap, columns=("sev", "impact", "title"), show="headings", selectmode="browse")
        for c, t, w, a in (("sev", "Priorité", 70, "center"), ("impact", "Impact", 150, "w"),
                           ("title", "Recommandation", 640, "w")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("crit", foreground=col("#f87171"))
        self.tree.tag_configure("warn", foreground=col("#fbbf24"))
        self.tree.tag_configure("info", foreground=col("#e5e9f2"))
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        self.detail = make_text(self, 5)
        self.detail.pack(fill="x", padx=10, pady=6)
        write_text(self.detail, [("Cliquez sur « Analyser mon PC » : l'analyse prend de quelques secondes à une "
                                  "minute (lecture des journaux Windows, des disques et des caches).", "")])
        self.act_btn = ttk.Button(self, text="Ouvrir", command=self.act, state="disabled")
        self.act_btn.pack(anchor="e", padx=10, pady=(0, 8))

    def run(self):
        self.btn.state(["disabled"])
        self.pb.pack(side="left", padx=10)
        self.pb.start(12)
        self.app.status.config(text="Analyse en cours…")
        p = self.app
        self.app.bg(lambda: build_recommendations(gather_context(p.profile, p.svc_orig, p.removed_apps), p.profile),
                    self.done, self.finish)

    def finish(self):
        self.pb.stop()
        self.pb.pack_forget()
        self.btn.state(["!disabled"])

    def done(self, recs):
        self.finish()
        self.recs = recs
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(recs):
            self.tree.insert("", "end", iid=str(i), tags=(r["sev"],),
                             values=(self.SEV[r["sev"]], r["impact"], r["title"]))
        n = sum(1 for r in recs if r["sev"] != "info")
        self.app.status.config(text=f"Analyse terminée : {len(recs)} recommandation(s), dont {n} à traiter en priorité.")
        if recs:
            self.tree.selection_set("0")

    def on_select(self, _=None):
        sel = self.tree.selection()
        if not sel:
            return
        r = self.recs[int(sel[0])]
        write_text(self.detail, [(r["title"] + "\n", "h"), (r["detail"], "")])
        labels = {"tab:startup": "Ouvrir l'onglet Démarrage", "tab:tweaks": "Ouvrir l'onglet Tweaks",
                  "tab:apps": "Ouvrir l'onglet Applications", "tab:cleanup": "Ouvrir le Nettoyage",
                  "tab:diag": "Ouvrir le Diagnostic", "tab:mem": "Ouvrir l'onglet Mémoire",
                  "tab:cpu": "Ouvrir Processus & CPU", "free": "Libérer la RAM maintenant"}
        a = r["action"]
        self.act_btn.config(text=labels.get(a, "Ouvrir"), state="normal" if a else "disabled")

    def act(self):
        sel = self.tree.selection()
        if not sel:
            return
        a, app = self.recs[int(sel[0])]["action"], self.app
        if a == "free":
            app.do_free()
        elif a == "tab:mem":
            app.goto(app.mem_tab)
        elif a == "tab:cpu":
            app.goto(app.cpu_tab)
        elif a == "tab:diag":
            app.goto(app.diag_tab)
        elif a == "tab:cleanup":
            app.goto(app.cleanup_tab)
        elif a == "tab:tweaks":
            app.goto(app.tweaks_tab)
            app.tweaks_tab.select_rec()
        elif a in ("tab:startup", "tab:apps"):
            tab = app.startup_tab if a == "tab:startup" else app.apps_tab
            app.goto(tab)
            if tab.loaded:
                tab.select_suggested()
            else:
                tab.pending_select = True


class HistoryTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.pts, self.xs, self.geom = [], [], None
        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="Période :").pack(side="left")
        self.range = ttk.Combobox(bar, values=("1 h", "3 h", "6 h", "12 h"), state="readonly", width=6)
        self.range.set("3 h")
        self.range.pack(side="left", padx=6)
        self.range.bind("<<ComboboxSelected>>", lambda e: self.redraw())
        ttk.Label(bar, foreground=col("#9aa4b8"), text="Une mesure par minute, conservée 12 h même après redémarrage "
                  "de l'application. Survolez la courbe pour voir qui consommait.").pack(side="left", padx=10)
        self.canvas = tk.Canvas(self, background=col("#1a1f2b"), highlightthickness=1, highlightbackground=col("#2e3647"),
                                height=260)
        self.canvas.pack(fill="both", expand=True, padx=10)
        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<Motion>", self.on_move)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("hover"))

        ttk.Label(self, text="Les plus gros pics sur la période", padding=(10, 8, 10, 2),
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.peaks = ttk.Treeview(self, columns=("time", "pct", "used", "top"), show="headings", height=5)
        for c, t, w, a in (("time", "Heure", 90, "w"), ("pct", "RAM utilisée", 110, "e"),
                           ("used", "Quantité", 100, "e"), ("top", "Plus gros processus à ce moment", 520, "w")):
            self.peaks.heading(c, text=t)
            self.peaks.column(c, width=w, anchor=a)
        self.peaks.pack(fill="x", padx=10, pady=(0, 10))

    def hours(self):
        return int(self.range.get().split()[0])

    def on_show(self):
        self.after(50, self.redraw)

    def redraw(self):
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 180)
        L, R, T, B = 46, 14, 14, 28
        now = time.time()
        span = self.hours() * 3600
        t0 = now - span
        self.pts = [p for p in self.app.hist if p[0] >= t0]
        pw, ph = w - L - R, h - T - B
        self.geom = (L, T, pw, ph, t0, span)

        def y_of(pct):
            return T + (1 - pct / 100) * ph

        for pct in (0, 25, 50, 75, 100):
            c.create_line(L, y_of(pct), w - R, y_of(pct), fill=col("#2e3647"))
            c.create_text(L - 6, y_of(pct), text=f"{pct} %", anchor="e", fill=col("#8b94a8"), font=("Segoe UI", 8))
        for i in range(7):
            ts = t0 + i * span / 6
            x = L + i * pw / 6
            c.create_line(x, T, x, T + ph, fill=col("#252c3b"))
            c.create_text(x, T + ph + 12, text=time.strftime("%H:%M", time.localtime(ts)), fill=col("#8b94a8"),
                          font=("Segoe UI", 8))
        thr = self.app.thr()
        c.create_line(L, y_of(thr), w - R, y_of(thr), fill=col("#f87171"), dash=(4, 3))
        c.create_text(w - R - 4, y_of(thr) - 8, text=f"seuil auto {thr} %", anchor="e", fill=col("#f87171"),
                      font=("Segoe UI", 8))
        if len(self.pts) < 2:
            c.create_text(w / 2, h / 2, text="Pas encore assez de données : une mesure est prise chaque minute.",
                          fill=col("#8b94a8"))
            self.xs = []
            self.fill_peaks(t0)
            return
        self.xs = [L + (p[0] - t0) / span * pw for p in self.pts]
        ys = [y_of(p[1]) for p in self.pts]
        flat = [v for xy in zip(self.xs, ys) for v in xy]
        c.create_polygon([self.xs[0], T + ph] + flat + [self.xs[-1], T + ph], fill=col("#14382a"), outline="")
        c.create_line(*flat, fill=col("#4ade80"), width=2)
        self.fill_peaks(t0)

    def fill_peaks(self, t0):
        self.peaks.delete(*self.peaks.get_children())
        for p in top_peaks(self.app.hist, t0):
            self.peaks.insert("", "end", values=(time.strftime("%d/%m %H:%M", time.localtime(p[0])),
                                                 f"{p[1]:.0f} %", fmt(p[2] * 1048576),
                                                 f"{p[3]} ({fmt(p[4] * 1048576)})" if p[3] else "—"))

    def on_move(self, ev):
        c = self.canvas
        c.delete("hover")
        if not self.xs or not self.geom:
            return
        i = min(range(len(self.xs)), key=lambda k: abs(self.xs[k] - ev.x))
        p, x = self.pts[i], self.xs[i]
        L, T, pw, ph, _t0, _span = self.geom
        c.create_line(x, T, x, T + ph, fill=col("#7d879c"), tags="hover")
        txt = (f"{time.strftime('%H:%M', time.localtime(p[0]))} · {p[1]:.0f} % ({fmt(p[2] * 1048576)})" +
               (f" · plus gros : {p[3]} ({fmt(p[4] * 1048576)})" if p[3] else ""))
        anchor = "e" if x > L + pw / 2 else "w"
        c.create_text(x + (-6 if anchor == "e" else 6), T + 8, text=txt, anchor=anchor, tags="hover",
                      font=("Segoe UI", 9, "bold"), fill=col("#e5e9f2"))


class AppsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.items = []
        self.loaded = False
        self.pending_select = False
        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="Désinstaller la sélection", command=self.uninstall).pack(side="left")
        ttk.Button(bar, text="Réinstaller la sélection", command=self.reinstall).pack(side="left", padx=6)
        ttk.Button(bar, text="Sélectionner tout ce qui est sûr", command=self.select_suggested).pack(side="left")
        ttk.Button(bar, text="Rafraîchir", command=self.refresh).pack(side="left", padx=6)

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10)
        cols = ("name", "risk", "state", "desc")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="extended")
        for c, t, w, a in (("name", "Application", 230, "w"), ("risk", "Risque", 70, "center"),
                           ("state", "État", 90, "center"), ("desc", "À quoi ça sert", 480, "w")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("gone", foreground=col("#7d879c"))
        ttk.Label(self, padding=(10, 8), foreground=col("#a7b0c3"), wraplength=860, justify="left",
                  text="Désinstaller une application du Store est réversible : « Réinstaller » la remet en place "
                       "ou ouvre sa page dans le Microsoft Store. Seules les applications de cette liste peuvent "
                       "être touchées, jamais les composants essentiels de Windows. Une grosse mise à jour de "
                       "Windows peut en réinstaller certaines.").pack(fill="x")

    def on_show(self):
        if not self.loaded:
            self.refresh()

    def refresh(self):
        self.loaded = True
        self.app.status.config(text="Lecture des applications installées…")
        self.app.bg(list_apps, self.fill)

    def fill(self, installed):
        removed = self.app.removed_apps
        names = {a["name"] for a in installed}
        for n in [n for n in removed if n in names]:
            removed.pop(n)
        items = list(installed)
        for n, info in removed.items():
            cat = catalog_lookup(n)
            items.append(dict(name=n, pfn=info.get("pfn", ""), friendly=info.get("friendly", n),
                              risk=cat[1] if cat else "mod", desc=cat[2] if cat else "", state="Supprimée"))
        self.items = items
        self.tree.delete(*self.tree.get_children())
        for i, a in enumerate(items):
            self.tree.insert("", "end", iid=str(i), tags=() if a["state"] == "Installée" else ("gone",),
                             values=(a["friendly"], RISK[a["risk"]], a["state"], a["desc"]))
        self.app.status.config(text=f"{len(installed)} application(s) retirable(s) détectée(s).")
        if self.pending_select:
            self.pending_select = False
            self.select_suggested()

    def select_suggested(self):
        self.tree.selection_set([str(i) for i, a in enumerate(self.items)
                                 if a["state"] == "Installée" and a["risk"] == "safe"])

    def selected(self, state):
        return [self.items[int(i)] for i in self.tree.selection() if self.items[int(i)]["state"] == state]

    def uninstall(self):
        sel = self.selected("Installée")
        if not sel:
            return
        msg = f"Désinstaller {len(sel)} application(s) ?\n\n" + "\n".join("• " + a["friendly"] for a in sel[:12])
        risky = [a for a in sel if a["risk"] != "safe"]
        if risky:
            msg += "\n\nÀ savoir :\n" + "\n".join(f"• {a['friendly']} : {a['desc']}" for a in risky)
        if not messagebox.askyesno("Confirmer", msg):
            return
        self.app.status.config(text="Désinstallation en cours…")

        def job():
            return [(a,) + remove_app(a["name"]) for a in sel]

        self.app.bg(job, self.removed_done)

    def removed_done(self, res):
        for a, ok, _err in res:
            if ok:
                self.app.removed_apps[a["name"]] = dict(pfn=a["pfn"], friendly=a["friendly"])
        self.app.save()
        bad = [f"• {a['friendly']} : {err or 'refusée'}" for a, ok, err in res if not ok]
        n = sum(1 for _a, ok, _e in res if ok)
        self.refresh()
        text = f"{n} application(s) désinstallée(s)." + (("\n\nÉchecs :\n" + "\n".join(bad)) if bad else "")
        (messagebox.showwarning if bad else messagebox.showinfo)("Résultat", text)

    def reinstall(self):
        sel = self.selected("Supprimée")
        if not sel:
            return
        self.app.status.config(text="Réinstallation en cours…")

        def job():
            return [(a, restore_app(a["name"], a["pfn"])) for a in sel]

        def done(res):
            for a, st in res:
                if st == "restored":
                    self.app.removed_apps.pop(a["name"], None)
            self.app.save()
            self.refresh()
            lines = [f"• {a['friendly']} : " + {"restored": "réinstallée", "store": "page du Microsoft Store ouverte "
                     "(cliquez sur Installer)", "fail": "échec"}[st] for a, st in res]
            messagebox.showinfo("Résultat", "\n".join(lines))

        self.app.bg(job, done)
