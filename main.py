"""
RAM Optimizer - optimiseur de mémoire Windows orienté STABILITÉ.

Installation :   pip install psutil
Lancement :      python ram_optimizer.py      (en administrateur pour purger la standby list)

Ce que fait l'outil :
  - Affiche l'utilisation de la RAM et les plus gros consommateurs (regroupés par nom).
  - "Libérer la RAM" : réduit le working set des processus inactifs (EmptyWorkingSet)
    + purge de la standby list (si administrateur). Rien n'est tué.
  - Mode auto : déclenche la libération quand la RAM dépasse un seuil.
  - Terminer un groupe de processus (avec confirmation, processus système refusés).
  - Génère un .wslconfig pour plafonner la RAM de WSL2 / Docker (souvent le plus gros gain).
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import time
import tkinter as tk
from collections import defaultdict
from tkinter import messagebox, simpledialog, ttk

import psutil

# ----------------------------------------------------------------------------
# Listes de sécurité
# ----------------------------------------------------------------------------
# Jamais touchés (ni trim, ni kill)
PROTECTED = {
    "system", "system idle process", "registry", "memory compression", "smss.exe",
    "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe",
    "svchost.exe", "dwm.exe", "fontdrvhost.exe", "explorer.exe", "msmpeng.exe",
    "securityhealthservice.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "python.exe", "pythonw.exe",  # ce script lui-même
}
# Épargnés lors du trim (pour éviter des ralentissements) — modifiable dans l'UI
DEV_DEFAULT = {
    "node.exe", "npm.exe", "java.exe", "dotnet.exe", "php.exe", "php-cgi.exe",
    "postgres.exe", "mysqld.exe", "mongod.exe", "redis-server.exe", "nginx.exe",
    "httpd.exe", "docker.exe", "com.docker.backend.exe", "dockerd.exe",
    "code.exe", "devenv.exe", "idea64.exe", "pycharm64.exe", "webstorm64.exe",
    "git.exe", "vmmem", "vmmemwsl", "wsl.exe", "wslhost.exe",
}
MIN_TRIM_MB = 50  # on ne touche pas aux processus plus petits

# ----------------------------------------------------------------------------
# API Windows
# ----------------------------------------------------------------------------
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")

kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.GetCurrentProcess.restype = wt.HANDLE
psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]

PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_INFORMATION = 0x0400


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def trim_process(pid: int) -> bool:
    h = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False
    try:
        return bool(psapi.EmptyWorkingSet(h))
    finally:
        kernel32.CloseHandle(h)


def _enable_privilege(name: str) -> bool:
    class LUID(ctypes.Structure):
        _fields_ = [("Low", wt.DWORD), ("High", wt.LONG)]

    class LUID_ATTR(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attr", wt.DWORD)]

    class TOKEN_PRIV(ctypes.Structure):
        _fields_ = [("Count", wt.DWORD), ("Priv", LUID_ATTR * 1)]

    token = wt.HANDLE()
    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x28, ctypes.byref(token)):
        return False
    luid = LUID()
    if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
        return False
    tp = TOKEN_PRIV(1, (LUID_ATTR * 1)(LUID_ATTR(luid, 2)))  # SE_PRIVILEGE_ENABLED
    advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
    ok = ctypes.get_last_error() == 0
    kernel32.CloseHandle(token)
    return ok


def purge_standby_list() -> bool:
    """Vide la standby list (cache fichiers inactif). Nécessite les droits admin."""
    if not is_admin() or not _enable_privilege("SeProfileSingleProcessPrivilege"):
        return False
    cmd = ctypes.c_int(4)  # MemoryPurgeStandbyList
    # SystemMemoryListInformation = 80
    status = ntdll.NtSetSystemInformation(80, ctypes.byref(cmd), ctypes.sizeof(cmd))
    return status == 0


# ----------------------------------------------------------------------------
# Logique
# ----------------------------------------------------------------------------
def snapshot():
    """Retourne {nom: {'pids': [...], 'rss': octets}}."""
    groups = defaultdict(lambda: {"pids": [], "rss": 0})
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mi = p.info["memory_info"]
            if mi is None:
                continue
            g = groups[(p.info["name"] or "?")]
            g["pids"].append(p.info["pid"])
            g["rss"] += mi.rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return groups


def free_memory(spare: set, use_spare: bool):
    before = psutil.virtual_memory().available
    trimmed = 0
    me = os.getpid()
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            name = (p.info["name"] or "").lower()
            mi = p.info["memory_info"]
            if p.info["pid"] in (0, 4, me) or name in PROTECTED or mi is None:
                continue
            if use_spare and name in spare:
                continue
            if mi.rss < MIN_TRIM_MB * 1024 * 1024:
                continue
            if trim_process(p.info["pid"]):
                trimmed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    purged = purge_standby_list()
    time.sleep(0.5)
    gained = psutil.virtual_memory().available - before
    return trimmed, purged, gained


def fmt(b):
    return f"{b / 1024 ** 3:.2f} Go" if b >= 1024 ** 3 else f"{b / 1024 ** 2:.0f} Mo"


# ----------------------------------------------------------------------------
# Interface
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RAM Optimizer — stabilité d'abord")
        self.geometry("720x560")
        self.minsize(640, 480)
        self.spare = set(DEV_DEFAULT)
        self.last_auto = 0.0
        self.groups = {}

        # --- jauge RAM
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        self.ram_label = ttk.Label(top, font=("Segoe UI", 11, "bold"))
        self.ram_label.pack(anchor="w")
        self.bar = ttk.Progressbar(top, maximum=100)
        self.bar.pack(fill="x", pady=4)
        self.detail = ttk.Label(top)
        self.detail.pack(anchor="w")

        # --- boutons
        btns = ttk.Frame(self, padding=(10, 0))
        btns.pack(fill="x")
        ttk.Button(btns, text="Libérer la RAM", command=self.do_free).pack(side="left")
        ttk.Button(btns, text="Terminer la sélection", command=self.do_kill).pack(side="left", padx=6)
        ttk.Button(btns, text="Config WSL2 / Docker", command=self.do_wsl).pack(side="left")
        ttk.Button(btns, text="Épargnés…", command=self.edit_spare).pack(side="left", padx=6)

        # --- options
        opt = ttk.Frame(self, padding=10)
        opt.pack(fill="x")
        self.use_spare = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Épargner les outils de dev", variable=self.use_spare).pack(side="left")
        self.auto = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="Mode auto si RAM ≥", variable=self.auto).pack(side="left", padx=(16, 4))
        self.threshold = tk.IntVar(value=85)
        ttk.Spinbox(opt, from_=60, to=95, width=4, textvariable=self.threshold).pack(side="left")
        ttk.Label(opt, text="%").pack(side="left")

        # --- table
        cols = ("name", "count", "mem")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("name", "Processus", 320), ("count", "Instances", 90), ("mem", "Mémoire", 120)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c == "name" else "e")
        self.tree.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.status = ttk.Label(self, text="Administrateur : " + ("oui" if is_admin() else
                                "non (la purge de la standby list sera ignorée)"), padding=(10, 0, 10, 8))
        self.status.pack(fill="x")

        self.refresh()

    # -- rafraîchissement
    def refresh(self):
        vm = psutil.virtual_memory()
        self.bar["value"] = vm.percent
        self.ram_label.config(text=f"RAM : {fmt(vm.used)} / {fmt(vm.total)}  ({vm.percent:.0f} %)")
        sw = psutil.swap_memory()
        self.detail.config(text=f"Disponible : {fmt(vm.available)}   |   Fichier d'échange : {fmt(sw.used)} / {fmt(sw.total)}")

        self.groups = snapshot()
        top = sorted(self.groups.items(), key=lambda kv: kv[1]["rss"], reverse=True)[:30]
        sel = self.tree.selection()
        sel_name = self.tree.item(sel[0])["values"][0] if sel else None
        self.tree.delete(*self.tree.get_children())
        for name, g in top:
            iid = self.tree.insert("", "end", values=(name, len(g["pids"]), fmt(g["rss"])))
            if name == sel_name:
                self.tree.selection_set(iid)

        if self.auto.get() and vm.percent >= self.threshold.get() and time.time() - self.last_auto > 60:
            self.last_auto = time.time()
            self.do_free(silent=True)
        self.after(3000, self.refresh)

    # -- actions
    def do_free(self, silent=False):
        self.status.config(text="Libération en cours…")
        self.update_idletasks()
        trimmed, purged, gained = free_memory(self.spare, self.use_spare.get())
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


if __name__ == "__main__":
    App().mainloop()