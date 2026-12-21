import os
import psutil
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .theme import col
from .core import SYS_DRIVE, fmt, is_admin, run_elevated
from .registry import RISK
from .apps import KIND_LABEL
from .diagnostic import disk_report, scan_events, smart_report, summarize_events
from .cleanup import ADMIN_CLEAN_IDS, CLEAN_ITEMS, clean_item, scan_all_cleanup
from .analysis import DENIED_HELP
from .diskcheck import run_disk_check
from .ui_common import make_text, write_text

class CleanupTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.sizes = {}
        self.scanned = False
        self.by_id = {i["id"]: i for i in CLEAN_ITEMS}
        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="Analyser", command=self.scan).pack(side="left")
        ttk.Button(bar, text="Nettoyer la sélection", command=self.clean).pack(side="left", padx=6)
        ttk.Button(bar, text="Sélection par défaut", command=self.select_default).pack(side="left")
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(wrap, columns=("name", "size", "risk", "desc"), show="headings",
                                 selectmode="extended")
        for c, t, w, a in (("name", "Élément", 250, "w"), ("size", "Récupérable", 100, "e"),
                           ("risk", "Risque", 70, "center"), ("desc", "Détail", 440, "w")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.total = ttk.Label(self, padding=(10, 8), font=("Segoe UI", 10, "bold"))
        self.total.pack(fill="x")
        ttk.Label(self, padding=(10, 0, 10, 8), foreground=col("#a7b0c3"), wraplength=860, justify="left",
                  text="Rien n'est supprimé avant votre confirmation. Les éléments à risque modéré ne sont jamais "
                       "cochés d'office. Les fichiers en cours d'utilisation sont ignorés.").pack(fill="x")

    def on_show(self):
        if not self.scanned:
            self.scan()

    def scan(self):
        self.scanned = True
        self.app.status.config(text="Analyse des fichiers inutiles…")
        self.app.bg(scan_all_cleanup, self.fill)

    def fill(self, sizes):
        self.sizes = sizes
        self.tree.delete(*self.tree.get_children())
        for item in CLEAN_ITEMS:
            self.tree.insert("", "end", iid=item["id"],
                             values=(item["name"], fmt(sizes.get(item["id"], 0)), RISK[item["risk"]], item["desc"]))
        self.select_default()
        self.app.status.config(text="Analyse terminée.")

    def select_default(self):
        self.tree.selection_set([i["id"] for i in CLEAN_ITEMS if i["default"] and self.sizes.get(i["id"], 0) > 0])
        self.on_select()

    def on_select(self, _=None):
        sel = self.tree.selection()
        total = sum(self.sizes.get(i, 0) for i in sel)
        self.total.config(text=f"Sélection : {fmt(total)} récupérables" if sel else "Aucune sélection")

    def clean(self):
        sel = [self.by_id[i] for i in self.tree.selection()]
        if not sel:
            return
        adm = [i for i in sel if i["id"] in ADMIN_CLEAN_IDS]
        if adm and not is_admin():
            if messagebox.askyesno("Droits administrateur requis",
                                   "Ces éléments nécessitent les droits administrateur :\n" +
                                   "\n".join("• " + i["name"] for i in adm) +
                                   "\n\nRelancer en administrateur ?\n« Non » : ils seront ignorés."):
                self.app.relaunch_admin()
                return
            sel = [i for i in sel if i not in adm]
            if not sel:
                return
        total = sum(self.sizes.get(i["id"], 0) for i in sel)
        msg = f"Nettoyer {len(sel)} élément(s) ({fmt(total)}) ?\n\n" + "\n".join("• " + i["name"] for i in sel)
        risky = [i for i in sel if i["risk"] != "safe"]
        if risky:
            msg += "\n\nÀ savoir :\n" + "\n".join(f"• {i['name']} : {i['desc']}" for i in risky)
        if not messagebox.askyesno("Confirmer", msg):
            return
        self.app.status.config(text="Nettoyage en cours…")

        def job():
            return sum(clean_item(i) for i in sel)

        def done(freed):
            self.app.status.config(text=f"{fmt(freed)} libérés.")
            messagebox.showinfo("Nettoyage", f"{fmt(freed)} libérés.")
            self.scan()

        self.app.bg(job, done)


class DiskCheckWindow(tk.Toplevel):
    def __init__(self, app, title, drive, fix=False):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry("780x500")
        self.transient(app)
        self.status = ttk.Label(self, text="Vérification en cours… (cela peut durer plusieurs minutes)",
                                font=("Segoe UI", 10, "bold"), padding=(10, 8))
        self.status.pack(fill="x")
        self.pb = ttk.Progressbar(self, mode="indeterminate")
        self.pb.pack(fill="x", padx=10)
        self.pb.start(12)
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10, pady=8)
        self.text = tk.Text(wrap, wrap="word", font=("Consolas", 9), state="disabled", relief="solid", borderwidth=1)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        bar = ttk.Frame(self, padding=(10, 0, 10, 10))
        bar.pack(fill="x")
        ttk.Button(bar, text="Copier le texte", command=self.copy).pack(side="left")
        ttk.Button(bar, text="Fermer", command=self.destroy).pack(side="right")
        threading.Thread(target=self.work, args=(drive, fix), daemon=True).start()

    def post(self, fn):
        self.app.q.put(lambda: fn() if self.winfo_exists() else None)

    def work(self, drive, fix):
        try:
            level, msg = run_disk_check(drive, lambda t: self.post(lambda: self.append(t)), fix)
        except Exception as ex:
            level, msg = "bad", f"Erreur : {ex}"
        self.post(lambda: self.finish(level, msg))

    def append(self, txt):
        t = self.text
        t.config(state="normal")
        for i, part in enumerate(txt.replace("\r\n", "\n").split("\r")):
            if i > 0:
                t.delete("end-1c linestart", "end-1c")
            t.insert("end", part)
        t.see("end")
        t.config(state="disabled")

    def finish(self, level, msg):
        self.pb.stop()
        self.pb.pack_forget()
        colors = {"ok": col("#4ade80"), "warn": col("#fbbf24"), "bad": col("#f87171")}
        self.status.config(text=msg, foreground=colors[level])
        if level == "bad" and "refus" in msg.lower():
            self.append("\n\n" + DENIED_HELP + "\n")
        self.app.status.config(text="Vérification du disque : " + msg)

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end"))


class DiagTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.loaded = False
        bar = ttk.Frame(self, padding=(10, 10, 10, 2))
        bar.pack(fill="x")
        ttk.Button(bar, text="Analyser (30 jours)", command=self.refresh).pack(side="left")
        ttk.Button(bar, text="Test de la RAM", command=self.t_mem).pack(side="left", padx=6)
        ttk.Button(bar, text=f"Vérifier {SYS_DRIVE}", command=self.t_chkdsk).pack(side="left")
        ttk.Button(bar, text=f"Réparer {SYS_DRIVE}…", command=self.t_chkdsk_fix).pack(side="left", padx=6)
        ttk.Button(bar, text="Journal des événements", command=lambda: os.startfile("eventvwr.msc")
                   ).pack(side="left")
        self.verdict = ttk.Label(self, font=("Segoe UI", 11, "bold"), padding=(10, 6))
        self.verdict.pack(fill="x")
        self.info = make_text(self, 11)
        self.info.pack(fill="x", padx=10)
        write_text(self.info, [("Analyse en attente…", "")])

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10, pady=8)
        self.tree = ttk.Treeview(wrap, columns=("time", "type", "detail", "tip"), show="headings", height=7)
        for c, t, w in (("time", "Date", 90), ("type", "Type", 170), ("detail", "Détail", 260),
                        ("tip", "Piste", 380)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def on_show(self):
        if not self.loaded:
            self.refresh()

    def refresh(self):
        self.loaded = True
        self.verdict.config(text="Analyse en cours… (lecture des journaux Windows, jusqu'à une minute)",
                            foreground=col("#9aa4b8"))
        self.app.status.config(text="Analyse de la stabilité…")

        def job():
            res = {}
            for key, fn in (("events", lambda: summarize_events(scan_events(30))), ("smart", smart_report),
                            ("disks", disk_report)):
                try:
                    res[key] = fn()
                except Exception:
                    res[key] = None
            res["uptime"] = time.time() - psutil.boot_time()
            return res

        self.app.bg(job, self.render)

    def render(self, res):
        colors = {"ok": col("#4ade80"), "warn": col("#fbbf24"), "bad": col("#f87171")}
        parts = []
        ev = res.get("events")
        self.tree.delete(*self.tree.get_children())
        if ev is None:
            self.verdict.config(text="Journaux Windows illisibles (droits administrateur nécessaires ?)",
                                foreground=colors["warn"])
        else:
            label, level = ev["verdict"]
            self.verdict.config(text=f"Stabilité sur 30 jours : {label}", foreground=colors[level])
            for r in ev["rows"]:
                self.tree.insert("", "end", values=(r["time"], r["label"], r["detail"], r["tip"]))
            c = ev["counts"]
            parts += [("Résumé\n", "h"),
                      (", ".join(f"{c[k]} × {KIND_LABEL[k].lower()}" for k in KIND_LABEL if c.get(k)) or
                       "Aucun incident enregistré.", ""), ("\n", "")]
            if ev["apps"]:
                parts.append(("Applications qui plantent le plus : " +
                              ", ".join(f"{n} ({k})" for n, k in ev["apps"]) + "\n", ""))
            if ev["services"]:
                parts.append(("Services instables : " + ", ".join(f"{n} ({k})" for n, k in ev["services"]) + "\n", ""))
        parts.append(("\nDisques physiques (SMART)\n", "h"))
        smart = res.get("smart")
        if smart:
            for s in smart:
                extra = [f"{s['temp']} °C"] if s["temp"] is not None else []
                if s["wear"] is not None:
                    extra.append(f"usure {s['wear']} %")
                if s["hours"] is not None:
                    extra.append(f"{s['hours']} h d'utilisation")
                parts.append((f"{s['name']} ({s['media']}, {fmt(s['size'])}) : santé {s['health']}"
                              + ("  ·  " + "  ·  ".join(extra) if extra else "") + "\n", s["sev"]))
        else:
            parts.append(("Informations SMART indisponibles (droits administrateur ou disque non compatible).\n", ""))
        parts.append(("\nEspace libre\n", "h"))
        for d in res.get("disks") or []:
            parts.append((f"{d['mount']} : {fmt(d['free'])} libres sur {fmt(d['total'])} ({d['free_pct']:.0f} %)\n",
                          d["sev"]))
        days, rem = divmod(int(res["uptime"]), 86400)
        parts.append((f"\nTemps d'activité : {days} j {rem // 3600} h" +
                      ("  (un redémarrage est conseillé)" if days >= 7 else "") + "\n", "warn" if days >= 7 else ""))
        write_text(self.info, parts)
        self.app.status.config(text="Analyse de stabilité terminée.")

    def elevated(self, exe, args):
        if not run_elevated(exe, args):
            messagebox.showwarning("Droits administrateur", "L'élévation a été refusée : outil non lancé.")

    def t_mem(self):
        if messagebox.askyesno("Test de la RAM", "Windows doit redémarrer pour tester la mémoire (quelques minutes). "
                                                 "Enregistrez votre travail avant de continuer. Lancer l'outil ?"):
            self.elevated("mdsched.exe", "")

    def t_chkdsk(self):
        if self.app.ensure_admin("La vérification du disque"):
            DiskCheckWindow(self.app, f"Vérification du disque {SYS_DRIVE}", SYS_DRIVE)

    def t_chkdsk_fix(self):
        if not self.app.ensure_admin("La réparation du disque"):
            return
        if messagebox.askyesno("Réparer le disque", f"Lance chkdsk {SYS_DRIVE} /f : si des erreurs sont trouvées, la "
                                                    "réparation se fera au prochain redémarrage (le disque système "
                                                    "est en cours d'utilisation). Continuer ?"):
            DiskCheckWindow(self.app, f"Réparation du disque {SYS_DRIVE}", SYS_DRIVE, fix=True)
