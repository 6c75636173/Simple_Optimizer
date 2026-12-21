import os
import psutil
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .theme import col
from .core import (
    DEV_DEFAULT,
    MIN_TRIM_MB,
    PROTECTED,
    autostart_enabled,
    fmt,
    free_memory,
    is_admin,
    load_settings,
    restart_as_admin,
    save_settings,
    set_autostart,
    snapshot,
)
from .history import hist_load, hist_prune, hist_save
from .ui_cpu import CpuTab
from .ui_tweaks import StartupTab, TweaksTab
from .ui_tools import AnalyzeTab, AppsTab, HistoryTab
from .theme import THEME, apply_theme
from .ui_disk import DiskTab
from .ui_maintenance import CleanupTab, DiagTab

try:  # icône de zone de notification (optionnel)
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        apply_theme(self)
        self.title("RAM & CPU Optimizer — stabilité d'abord")
        self.geometry("1060x760")
        self.minsize(860, 580)
        self.cfg = load_settings()
        self.spare = set(self.cfg.get("spare", DEV_DEFAULT))
        self.last_auto = 0.0
        self.groups = {}
        self.q = queue.Queue()
        self.tray = None
        self.svc_orig = dict(self.cfg.get("svc_orig", {}))
        self.profile = self.cfg.get("profile", "dev")
        self.removed_apps = dict(self.cfg.get("removed_apps", {}))
        self.hist = hist_load()

        # --- barre d'état (en bas) puis onglets
        self.status = ttk.Label(self, text="Administrateur : " + ("oui" if is_admin() else
                                "non (purge de la standby list, services et tweaks système indisponibles)"),
                                padding=(10, 4, 10, 8))
        self.status.pack(side="bottom", fill="x")
        if not is_admin():
            banner = tk.Frame(self, background=col("#3a2f12"))
            banner.pack(fill="x")
            tk.Label(banner, background=col("#3a2f12"), foreground=col("#ffd666"), anchor="w", wraplength=700, justify="left",
                     text="Mode limité : tweaks système, règles CPU persistantes, services, SMART… nécessitent "
                          "les droits administrateur.").pack(side="left", padx=10, pady=4)
            ttk.Button(banner, text="Relancer en administrateur", command=self.relaunch_admin
                       ).pack(side="right", padx=10, pady=3)
        prof = ttk.Frame(self, padding=(10, 8, 10, 0))
        prof.pack(fill="x")
        ttk.Label(prof, text="Profil :").pack(side="left")
        self.prof_box = ttk.Combobox(prof, values=("Utilisateur", "Développeur"), state="readonly", width=14)
        self.prof_box.set("Utilisateur" if self.profile == "user" else "Développeur")
        self.prof_box.pack(side="left", padx=6)
        self.prof_box.bind("<<ComboboxSelected>>", self.on_profile)
        ttk.Label(prof, foreground=col("#9aa4b8"),
                  text="Utilisateur : RAM libérée au maximum, conseils simplifiés.  "
                       "Développeur : outils de dev épargnés, options en plus.").pack(side="left", padx=6)
        self.theme_box = ttk.Combobox(prof, values=("Sombre", "Clair"), state="readonly", width=8)
        self.theme_box.set("Clair" if THEME == "light" else "Sombre")
        self.theme_box.pack(side="right")
        self.theme_box.bind("<<ComboboxSelected>>", self.on_theme)
        ttk.Label(prof, text="Thème :").pack(side="right", padx=6)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        mem = ttk.Frame(self.nb)
        self.nb.add(mem, text=" Mémoire ")
        self.mem_tab = mem

        # --- jauge RAM
        top = ttk.Frame(mem, padding=10)
        top.pack(fill="x")
        self.ram_label = ttk.Label(top, font=("Segoe UI", 11, "bold"))
        self.ram_label.pack(anchor="w")
        self.bar = ttk.Progressbar(top, maximum=100)
        self.bar.pack(fill="x", pady=4)
        self.detail = ttk.Label(top)
        self.detail.pack(anchor="w")

        # --- boutons
        btns = ttk.Frame(mem, padding=(10, 0))
        btns.pack(fill="x")
        ttk.Button(btns, text="Libérer la RAM", command=self.do_free).pack(side="left")
        ttk.Button(btns, text="Terminer la sélection", command=self.do_kill).pack(side="left", padx=6)
        ttk.Button(btns, text="Config WSL2 / Docker", command=self.do_wsl).pack(side="left")
        ttk.Button(btns, text="Épargnés…", command=self.edit_spare).pack(side="left", padx=6)

        # --- options
        opt = ttk.Frame(mem, padding=10)
        opt.pack(fill="x")
        self.use_spare = tk.BooleanVar(value=self.cfg.get("use_spare", True))
        ttk.Checkbutton(opt, text="Épargner les outils de dev", variable=self.use_spare).pack(side="left")
        self.auto = tk.BooleanVar(value=self.cfg.get("auto", False))
        ttk.Checkbutton(opt, text="Mode auto si RAM ≥", variable=self.auto).pack(side="left", padx=(16, 4))
        self.threshold = tk.IntVar(value=self.cfg.get("threshold", 85))
        ttk.Spinbox(opt, from_=60, to=95, width=4, textvariable=self.threshold).pack(side="left")
        ttk.Label(opt, text="%").pack(side="left")
        self.autostart = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(opt, text="Lancer au démarrage de Windows", variable=self.autostart,
                        command=self.toggle_autostart).pack(side="left", padx=(16, 0))

        # --- table
        cols = ("name", "count", "mem")
        self.tree = ttk.Treeview(mem, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("name", "Processus", 320), ("count", "Instances", 90), ("mem", "Mémoire", 120)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c == "name" else "e")
        self.tree.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.cpu_tab = CpuTab(self.nb, self)
        self.analyze_tab = AnalyzeTab(self.nb, self)
        self.history_tab = HistoryTab(self.nb, self)
        self.startup_tab = StartupTab(self.nb, self)
        self.tweaks_tab = TweaksTab(self.nb, self)
        self.apps_tab = AppsTab(self.nb, self)
        self.cleanup_tab = CleanupTab(self.nb, self)
        self.diag_tab = DiagTab(self.nb, self)
        self.disk_tab = DiskTab(self.nb, self)
        for tab, title in ((self.cpu_tab, "Processus & CPU"), (self.analyze_tab, "Analyse"),
                           (self.history_tab, "Historique"), (self.startup_tab, "Démarrage"),
                           (self.tweaks_tab, "Tweaks"), (self.apps_tab, "Applications"),
                           (self.cleanup_tab, "Nettoyage"), (self.diag_tab, "Diagnostic"),
                           (self.disk_tab, "Disque")):
            self.nb.add(tab, text=" " + title + " ")
        self.nb.bind("<<NotebookTabChanged>>", self.on_tab)

        for v in (self.use_spare, self.auto, self.threshold):
            v.trace_add("write", self.save)

        self.start_tray()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if "--tray" in sys.argv and self.tray:
            self.withdraw()
        self.poll_queue()
        self.after(4000, self.sample)
        self.refresh()

    # -- rafraîchissement
    def refresh(self):
        vm = psutil.virtual_memory()
        self.bar["value"] = vm.percent
        self.ram_label.config(text=f"RAM : {fmt(vm.used)} / {fmt(vm.total)}  ({vm.percent:.0f} %)")
        sw = psutil.swap_memory()
        self.detail.config(text=f"Disponible : {fmt(vm.available)}   |   Fichier d'échange : {fmt(sw.used)} / {fmt(sw.total)}")

        hidden = self.state() == "withdrawn"
        if not hidden:
            self.groups = snapshot()
            top = sorted(self.groups.items(), key=lambda kv: kv[1]["rss"], reverse=True)[:30]
            sel = self.tree.selection()
            sel_name = self.tree.item(sel[0])["values"][0] if sel else None
            self.tree.delete(*self.tree.get_children())
            for name, g in top:
                iid = self.tree.insert("", "end", values=(name, len(g["pids"]), fmt(g["rss"])))
                if name == sel_name:
                    self.tree.selection_set(iid)
            self.cpu_tab.update_live()

        if self.auto.get() and vm.percent >= self.thr() and time.time() - self.last_auto > 60:
            self.last_auto = time.time()
            self.do_free(silent=True)
        self.after(6000 if hidden else 3000, self.refresh)

    # -- actions
    def do_free(self, silent=False):
        self.status.config(text="Libération en cours…")
        self.update_idletasks()
        trimmed, purged, gained = free_memory(self.spare, self.use_spare.get(),
                                              20 if self.profile == "user" else MIN_TRIM_MB)
        msg = (f"{trimmed} processus allégés, standby list "
               f"{'purgée' if purged else 'non purgée (droits admin requis)'}, "
               f"gain immédiat : {fmt(max(gained, 0))}")
        self.status.config(text=msg)
        if not silent:
            messagebox.showinfo("Terminé", msg)

    def do_kill(self):
        sel = self.tree.selection()
        if not sel:
            return
        name = self.tree.item(sel[0])["values"][0]
        if name.lower() in PROTECTED or name.lower() in {"system", "registry"}:
            messagebox.showwarning("Refusé", f"{name} est protégé.")
            return
        g = self.groups.get(name)
        if not g:
            return
        if os.getpid() in g["pids"]:
            messagebox.showwarning("Refusé", "Impossible de terminer RAM Optimizer lui-même.")
            return
        if not messagebox.askyesno(
                "Confirmer",
                f"Terminer {len(g['pids'])} processus « {name} » ?\nLes données non sauvegardées seront perdues."):
            return
        killed = 0
        for pid in g["pids"]:
            try:
                psutil.Process(pid).terminate()
                killed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        self.status.config(text=f"{killed} processus « {name} » terminé(s).")

    def edit_spare(self):
        txt = simpledialog.askstring(
            "Processus épargnés",
            "Noms séparés par des virgules (jamais allégés) :",
            initialvalue=", ".join(sorted(self.spare)), parent=self)
        if txt is not None:
            self.spare = {t.strip().lower() for t in txt.split(",") if t.strip()}
            self.save()

    # -- onglets et tâches de fond
    def on_tab(self, _=None):
        w = self.nametowidget(self.nb.select())
        if hasattr(w, "on_show"):
            w.on_show()

    def goto(self, widget):
        self.nb.select(widget)

    def ensure_admin(self, what):
        if is_admin():
            return True
        if messagebox.askyesno("Droits administrateur requis",
                               f"{what} nécessite les droits administrateur.\n\n"
                               "Relancer RAM Optimizer en administrateur maintenant ?"):
            self.relaunch_admin()
        else:
            self.status.config(text="Action annulée : droits administrateur requis.")
        return False

    def relaunch_admin(self):
        self.save()
        hist_save(self.hist)
        if restart_as_admin():
            self.quit_app()
        else:
            messagebox.showwarning("Droits administrateur", "L'élévation a été refusée ou a échoué : "
                                                            "l'application reste en mode limité.")

    def on_theme(self, _=None):
        self.cfg["theme"] = "light" if self.theme_box.get() == "Clair" else "dark"
        save_settings(self.cfg)
        messagebox.showinfo("Thème", "Le thème sera appliqué au prochain démarrage.\n"
                            "Quittez complètement l'application, y compris l'icône près de l'horloge.")

    def on_profile(self, _=None):
        self.profile = "user" if self.prof_box.get() == "Utilisateur" else "dev"
        self.use_spare.set(self.profile == "dev")
        self.save()
        self.cpu_tab.rebuild_cpu_tweaks()
        self.cpu_tab.min_tab.loaded = False
        self.cpu_tab.on_sub_tab()
        self.tweaks_tab.rebuild()
        self.startup_tab.loaded = False
        self.on_tab()

    def bg(self, fn, cb, on_err=None):
        def run():
            try:
                r = fn()
            except Exception as ex:
                def fail(e=ex):
                    if on_err:
                        on_err()
                    self.show_error(e)
                self.q.put(fail)
                return
            self.q.put(lambda: cb(r))
        threading.Thread(target=run, daemon=True).start()

    def sample(self):
        def job():
            vm = psutil.virtual_memory()
            top = ("", 0)
            for n, g in snapshot().items():
                if n.lower() not in PROTECTED and g["rss"] > top[1]:
                    top = (n, g["rss"])
            return [int(time.time()), round(vm.percent, 1), int(vm.used / 1048576), top[0], int(top[1] / 1048576)]

        def done(row):
            self.hist = hist_prune(self.hist + [row])
            self.n_samples = getattr(self, "n_samples", 0) + 1
            if self.n_samples % 5 == 0:
                hist_save(self.hist)
            if self.state() != "withdrawn" and self.nametowidget(self.nb.select()) is self.history_tab:
                self.history_tab.redraw()

        try:
            self.bg(job, done)
        finally:
            self.after(60000, self.sample)

    def show_error(self, ex):
        self.status.config(text="Erreur : " + str(ex))
        messagebox.showerror("Erreur", str(ex))

    # -- persistance / tray
    def thr(self) -> int:
        try:
            return int(self.threshold.get())
        except tk.TclError:
            return 85

    def save(self, *_):
        save_settings({"spare": sorted(self.spare), "use_spare": self.use_spare.get(),
                       "auto": self.auto.get(), "threshold": self.thr(),
                       "svc_orig": self.svc_orig, "profile": self.profile,
                       "removed_apps": self.removed_apps,
                       "theme": self.cfg.get("theme", "dark")})

    def toggle_autostart(self):
        want = self.autostart.get()
        if not self.ensure_admin("Le démarrage automatique avec Windows (tâche planifiée)"):
            self.autostart.set(not want)
            return
        if not set_autostart(want):
            self.autostart.set(not want)
            messagebox.showerror("Échec", "Impossible de modifier la tâche de démarrage "
                                          "(lancez l'application en administrateur).")

    def start_tray(self):
        if pystray is None:
            return
        img = Image.new("RGB", (64, 64), (30, 140, 80))
        d = ImageDraw.Draw(img)
        d.rectangle([12, 20, 52, 44], outline="white", width=4)
        for x in (20, 30, 40):
            d.line([x, 44, x, 52], fill="white", width=3)
        menu = pystray.Menu(
            pystray.MenuItem("Afficher", lambda: self.q.put("show"), default=True),
            pystray.MenuItem("Libérer la RAM", lambda: self.q.put("free")),
            pystray.MenuItem("Quitter", lambda: self.q.put("quit")),
        )
        self.tray = pystray.Icon("RamOptimizer", img, "RAM Optimizer", menu)
        self.tray.run_detached()

    def poll_queue(self):
        try:
            while True:
                cmd = self.q.get_nowait()
                if callable(cmd):
                    cmd()
                elif cmd == "show":
                    self.deiconify()
                    self.lift()
                    self.focus_force()
                elif cmd == "free":
                    self.do_free(silent=True)
                elif cmd == "quit":
                    self.quit_app()
        except queue.Empty:
            pass
        self.after(250, self.poll_queue)

    def on_close(self):
        if self.tray:
            self.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        hist_save(self.hist)
        if self.tray:
            self.tray.stop()
        self.destroy()

    def do_wsl(self):
        total_gb = psutil.virtual_memory().total / 1024 ** 3
        default = max(2, int(total_gb * 0.4))
        gb = simpledialog.askinteger(
            "Plafond RAM WSL2",
            f"Limite de RAM pour WSL2 / Docker Desktop (Go).\nVotre PC : {total_gb:.0f} Go. Conseillé : {default}.",
            initialvalue=default, minvalue=1, maxvalue=int(total_gb), parent=self)
        if not gb:
            return
        path = os.path.join(os.environ["USERPROFILE"], ".wslconfig")
        if os.path.exists(path):
            shutil.copy(path, path + ".bak")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"[wsl2]\nmemory={gb}GB\nswap=2GB\n\n[experimental]\nautoMemoryReclaim=gradual\n")
        messagebox.showinfo(
            "Fichier écrit",
            f"{path} créé (sauvegarde .bak si existant).\nExécutez « wsl --shutdown » puis relancez Docker/WSL.")
