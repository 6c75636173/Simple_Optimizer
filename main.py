"""
RAM Optimizer - optimiseur de mémoire et processeur Windows orienté STABILITÉ.

Installation :   pip install psutil pystray pillow
Lancement :      python ram_optimizer.py   (demande tout seul les droits admin via UAC)
Onglets :        Mémoire | Processus & CPU | Analyse | Historique | Démarrage | Tweaks | Applications | Nettoyage | Diagnostic
Persistance :    fermer la fenêtre = réduction dans la zone de notification ;
                 règles IFEO, tâches planifiées et tweaks registre persistent après redémarrage même app fermée.
"""
import codecs
import ctypes
import ctypes.wintypes as wt
import datetime
import fnmatch
import json
import os
import queue
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import Counter, defaultdict
from tkinter import filedialog, messagebox, simpledialog, ttk

import psutil

try:
    import winreg
except ImportError:  # pas Windows (tests)
    winreg = None

try:  # icône de zone de notification (optionnel)
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None

# ----------------------------------------------------------------------------
# Listes de sécurité
# ----------------------------------------------------------------------------
# Jamais touchés (ni trim, ni kill)
PROTECTED = {
    "system", "system idle process", "registry", "memory compression", "smss.exe",
    "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe",
    "svchost.exe", "dwm.exe", "fontdrvhost.exe", "explorer.exe", "msmpeng.exe",
    "securityhealthservice.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
}
# Jamais modifiés via IFEO (stabilité noyau / audio / interface)
CRITICAL_EXES = PROTECTED | {
    "audiodg.exe", "wudfhost.exe", "dashost.exe", "dllhost.exe", "runtimebroker.exe",
    "searchindexer.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "textinputhost.exe", "applicationframehost.exe", "smartscreen.exe", "spoolsv.exe",
    "conhost.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "python.exe", "pythonw.exe",
    "ram_optimizer.exe",
}
# Épargnés lors du trim (pour éviter des ralentissements) — modifiable dans l'UI
DEV_DEFAULT = {
    "node.exe", "npm.exe", "java.exe", "dotnet.exe", "php.exe", "php-cgi.exe",
    "postgres.exe", "mysqld.exe", "mongod.exe", "redis-server.exe", "nginx.exe",
    "httpd.exe", "docker.exe", "com.docker.backend.exe", "dockerd.exe",
    "code.exe", "devenv.exe", "idea64.exe", "pycharm64.exe", "webstorm64.exe",
    "git.exe", "vmmem", "vmmemwsl", "wsl.exe", "wslhost.exe", "python.exe", "pythonw.exe",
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


def _pythonw_or_exe():
    exe = sys.executable
    if not getattr(sys, "frozen", False):
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pyw):
            exe = pyw  # pas de console noire
    return exe


def _launch_args(extra=()):
    """(exécutable, [arguments]) pour relancer l'app, en script ou en .exe."""
    if getattr(sys, "frozen", False):
        return sys.executable, list(extra)
    return _pythonw_or_exe(), [os.path.abspath(sys.argv[0]), *extra]


def relaunch_as_admin():
    """Relance l'app avec élévation UAC si elle n'est pas déjà admin."""
    if is_admin():
        return
    exe, args = _launch_args(sys.argv[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, subprocess.list2cmdline(args), None, 1)
    if rc > 32:  # accepté par l'utilisateur -> on quitte l'instance non-admin
        sys.exit(0)
    # UAC refusé : on continue en mode limité


_mutex = None
SYS_DRIVE = os.environ.get("SystemDrive", "C:")


def already_running() -> bool:
    global _mutex
    kernel32.CreateMutexW.restype = wt.HANDLE
    _mutex = kernel32.CreateMutexW(None, False, "Global\\RamOptimizerSingleton")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def release_mutex():
    global _mutex
    if _mutex:
        kernel32.CloseHandle(_mutex)
        _mutex = None


def restart_as_admin() -> bool:
    """Relance l'app avec élévation UAC (sans --tray, pour afficher la fenêtre). True si l'élévation est acceptée."""
    exe, args = _launch_args([a for a in sys.argv[1:] if a != "--tray"])
    release_mutex()  # sinon la nouvelle instance se croirait en double
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, subprocess.list2cmdline(args), None, 1) > 32:
        return True
    already_running()  # élévation refusée : on reprend le verrou
    return False


def run_elevated(exe, args) -> bool:
    """Lance un outil externe avec les droits administrateur (invite UAC si nécessaire)."""
    params = args if isinstance(args, str) else subprocess.list2cmdline(args)
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32


SETTINGS_PATH = os.path.join(os.environ.get("APPDATA", "."), "RamOptimizer", "settings.json")


def load_settings() -> dict:
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d: dict):
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
    except OSError:
        pass


TASK_NAME = "RamOptimizer"
_NOWIN = 0x08000000  # CREATE_NO_WINDOW


def autostart_enabled() -> bool:
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME],
                       capture_output=True, creationflags=_NOWIN)
    return r.returncode == 0


def set_autostart(on: bool) -> bool:
    """Tâche planifiée à l'ouverture de session, niveau le plus élevé (pas d'UAC)."""
    if not on:
        r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                           capture_output=True, creationflags=_NOWIN)
        return r.returncode == 0
    exe, args = _launch_args(["--tray"])
    q = lambda t: t.replace("'", "''")
    ps = (
        f"$a = New-ScheduledTaskAction -Execute '{q(exe)}' -Argument '{q(subprocess.list2cmdline(args))}'; "
        "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
        "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Highest; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Seconds 0); "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $a -Trigger $t -Principal $p "
        "-Settings $s -Force | Out-Null"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, creationflags=_NOWIN)
    return r.returncode == 0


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


def free_memory(spare: set, use_spare: bool, min_mb: int = MIN_TRIM_MB):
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
            if mi.rss < min_mb * 1024 * 1024:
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
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:.2f} Go"
    if b >= 1024 ** 2:
        return f"{b / 1024 ** 2:.0f} Mo"
    if b >= 1024:
        return f"{b / 1024:.0f} Ko"
    return f"{int(b)} o"


# ----------------------------------------------------------------------------
# BEGIN LOGIC - registre, services, démarrage, tweaks, CPU/processus (sans interface)
# ----------------------------------------------------------------------------
HKCU = winreg.HKEY_CURRENT_USER if winreg else None
HKLM = winreg.HKEY_LOCAL_MACHINE if winreg else None
_WOW64 = winreg.KEY_WOW64_64KEY if winreg else 0


def reg_get(root, path, name):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | _WOW64) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_set(root, path, name, value, kind=None):
    if kind is None:
        kind = winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE | _WOW64) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def reg_del(root, path, name):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_SET_VALUE | _WOW64) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def reg_enum(root, path):
    out = []
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | _WOW64) as k:
            i = 0
            while True:
                try:
                    n, v, _t = winreg.EnumValue(k, i)
                except OSError:
                    break
                out.append((n, v))
                i += 1
    except OSError:
        pass
    return out


# ---- Processus & Processeur (persistant via IFEO, Registre, Tâches planifiées) ----
IFEO_ROOT = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
IFEO_PRIO_LABELS = {
    1: "Basse (persistant)",
    5: "Inférieure à la normale",
    2: "Normale",
    6: "Supérieure à la normale",
    3: "Haute",
}


def _norm_exe(exe: str) -> str:
    exe = os.path.basename((exe or "").strip().strip('"')).lower()
    if exe and not exe.endswith(".exe"):
        exe += ".exe"
    return exe


def ifeo_get_rules() -> dict:
    """Retourne {exe_lower: cpu_prio_int} depuis HKLM\\...\\Image File Execution Options."""
    rules = {}
    if winreg is None:
        return rules
    try:
        with winreg.OpenKey(HKLM, IFEO_ROOT, 0, winreg.KEY_READ | _WOW64) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                prio = reg_get(HKLM, f"{IFEO_ROOT}\\{sub}\\PerfOptions", "CpuPriorityClass")
                if isinstance(prio, int) and prio != 2:
                    rules[sub.lower()] = prio
    except OSError:
        pass
    return rules


def ifeo_set_low_priority(exe: str, enable: bool) -> int:
    """Applique ou retire une priorité CPU Basse + E/S Très basse persistante (IFEO PerfOptions),
    et met à jour immédiatement les instances en cours. Retourne le nombre de PID modifiés."""
    exe = _norm_exe(exe)
    if not exe or exe in CRITICAL_EXES:
        raise ValueError(f"Exécutable protégé ou invalide : {exe}")
    perf_path = f"{IFEO_ROOT}\\{exe}\\PerfOptions"
    if enable:
        reg_set(HKLM, perf_path, "CpuPriorityClass", 1)  # 1 = IDLE_PRIORITY_CLASS
        reg_set(HKLM, perf_path, "IoPriority", 0)        # 0 = Very Low I/O
        target_nice = getattr(psutil, "IDLE_PRIORITY_CLASS", 64)
    else:
        reg_del(HKLM, perf_path, "CpuPriorityClass")
        reg_del(HKLM, perf_path, "IoPriority")
        if winreg is not None:
            try:
                with winreg.OpenKey(HKLM, f"{IFEO_ROOT}\\{exe}", 0, winreg.KEY_WRITE | _WOW64) as k:
                    winreg.DeleteKey(k, "PerfOptions")
            except OSError:
                pass
            try:
                with winreg.OpenKey(HKLM, IFEO_ROOT, 0, winreg.KEY_WRITE | _WOW64) as k:
                    winreg.DeleteKey(k, exe)
            except OSError:
                pass
        target_nice = getattr(psutil, "NORMAL_PRIORITY_CLASS", 32)

    changed = 0
    me = os.getpid()
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if p.info["pid"] in (0, 4, me):
                continue
            if (p.info["name"] or "").lower() == exe:
                p.nice(target_nice)
                changed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return changed


class CpuProcessTracker:
    """Calcule la charge CPU par groupe de processus sans bloquer l'interface."""
    def __init__(self):
        self._cache = {}  # (pid, create_time) -> psutil.Process

    def sample(self):
        ncpu = psutil.cpu_count(logical=True) or 1
        groups = defaultdict(lambda: {"pids": [], "threads": 0, "cpu": 0.0, "rss": 0})
        alive = set()
        total_procs = 0
        total_threads = 0

        for p in psutil.process_iter(["pid", "name", "create_time", "num_threads", "memory_info"]):
            try:
                pid = p.info["pid"]
                if pid == 0:
                    continue
                ct = p.info["create_time"] or 0.0
                key = (pid, ct)
                alive.add(key)
                proc = self._cache.get(key)
                if proc is None:
                    proc = psutil.Process(pid)
                    proc.cpu_percent(None)  # amorce le compteur
                    self._cache[key] = proc
                    cpu_val = 0.0
                else:
                    cpu_val = proc.cpu_percent(None) / ncpu

                name = p.info["name"] or "?"
                nt = p.info["num_threads"] or 0
                mi = p.info["memory_info"]
                rss = mi.rss if mi else 0

                g = groups[name]
                g["pids"].append(pid)
                g["threads"] += nt
                g["cpu"] += cpu_val
                g["rss"] += rss
                total_procs += 1
                total_threads += nt
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        for k in list(self._cache):
            if k not in alive:
                del self._cache[k]
        return groups, total_procs, total_threads


# Tâches planifiées Windows en arrière-plan connues pour consommer CPU / créer des processus
KNOWN_BG_TASKS = [
    (r"\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser",
     "Télémétrie de compatibilité (CompatTelRunner.exe)", "Optionnel",
     "Analyse régulièrement vos programmes et disques : provoque souvent de gros pics CPU/disque."),
    (r"\Microsoft\Windows\Application Experience\ProgramDataUpdater",
     "Collecte télémétrie des programmes", "Optionnel",
     "Envoie des statistiques sur les logiciels installés à Microsoft."),
    (r"\Microsoft\Windows\Application Experience\StartupAppTask",
     "Analyse des applications au démarrage", "Optionnel",
     "Inventorie les programmes de démarrage pour la télémétrie Windows."),
    (r"\Microsoft\Windows\Autochk\Proxy",
     "Télémétrie vérification disque (Autochk)", "Optionnel",
     "Collecte des données de diagnostic disque pour Microsoft."),
    (r"\Microsoft\Windows\Customer Experience Improvement Program\Consolidator",
     "Programme d'amélioration (CEIP Consolidator)", "Optionnel",
     "Regroupe et envoie des rapports d'utilisation en arrière-plan."),
    (r"\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip",
     "Statistiques périphériques USB (CEIP)", "Optionnel",
     "Collecte des statistiques sur vos périphériques USB."),
    (r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector",
     "Collecteur de diagnostic disque", "Optionnel",
     "Analyse périodiquement les disques pour la télémétrie."),
    (r"\Microsoft\Windows\Feedback\Siuf\DmClient",
     "Demandes d'avis Windows (Feedback)", "Optionnel",
     "Déclenche les notifications de demande d'avis Windows."),
    (r"\Microsoft\Windows\Feedback\Siuf\DmClientOnScenarioDownload",
     "Demandes d'avis Windows (scénarios)", "Optionnel",
     "Télécharge des scénarios de sondage en arrière-plan."),
    (r"\Microsoft\Windows\Maps\MapsToastTask",
     "Notifications Cartes Windows", "Optionnel",
     "Vérifie les notifications pour l'application Cartes."),
    (r"\Microsoft\Windows\Maps\MapsUpdateTask",
     "Mise à jour des cartes hors-ligne", "Optionnel",
     "Télécharge des mises à jour de cartes en arrière-plan."),
    (r"\Microsoft\Windows\Windows Error Reporting\QueueReporting",
     "Envoi différé des rapports d'erreurs", "Optionnel",
     "Envoie les rapports de plantage à Microsoft en arrière-plan."),
    (r"\Microsoft\Windows\CloudExperienceHost\CreateObjectTask",
     "Suggestions compte cloud Windows", "Optionnel",
     "Prépare des écrans promotionnels liés au compte Microsoft."),
    (r"\Microsoft\Windows\Diagnosis\Scheduled",
     "Maintenance de diagnostic Windows", "Optionnel",
     "Exécute des scripts de diagnostic automatiques en arrière-plan."),
]


def collect_bg_tasks():
    """Liste les tâches planifiées en arrière-plan (Windows connues + tâches tiers à la racine)."""
    rows = _ps_json(
        "Get-ScheduledTask | Where-Object { $_.TaskPath -eq '\\' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Application Experience\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Customer Experience Improvement Program\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Autochk\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\DiskDiagnostic\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Feedback\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Maps\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Windows Error Reporting\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\CloudExperienceHost\\*' -or "
        "$_.TaskPath -like '\\Microsoft\\Windows\\Diagnosis\\*' } | "
        "Select-Object TaskName,TaskPath,State | ConvertTo-Json -Compress", 60
    )
    known_map = {p.lower(): (label, hint_txt, desc) for p, label, hint_txt, desc in KNOWN_BG_TASKS}
    out = []
    for r in rows:
        tname = r.get("TaskName") or ""
        tpath = r.get("TaskPath") or "\\"
        full = (tpath + tname).replace("\\\\", "\\")
        if tname == TASK_NAME:  # ne pas toucher à RAM Optimizer lui-même
            continue
        state_val = r.get("State")
        # PowerShell ConvertTo-Json peut renvoyer int (3=Ready, 4=Running, 1=Disabled) ou str
        if isinstance(state_val, int):
            enabled = state_val != 1
        else:
            enabled = str(state_val).lower() != "disabled"

        info = known_map.get(full.lower())
        if info:
            label, h_txt, desc = info
            cat = "Windows (télémétrie / fond)"
        elif tpath == "\\":
            low = tname.lower()
            if any(w in low for w in ("defender", "security", "audio", "realtek")):
                h_txt = "À garder"
            else:
                h_txt = "Optionnel"
            label = tname
            cat = "Tiers / Racine"
            desc = "Tâche planifiée ajoutée par un logiciel tiers (mises à jour, lanceur, télémétrie)."
        else:
            continue
        out.append(dict(full=full, name=label, cat=cat, enabled=enabled, hint=h_txt, desc=desc))
    out.sort(key=lambda x: (not x["enabled"], x["hint"] != "Optionnel", x["name"].lower()))
    return out


def set_bg_task(full_path: str, enable: bool):
    flag = "/Enable" if enable else "/Disable"
    r = subprocess.run(["schtasks", "/Change", "/TN", full_path, flag],
                       capture_output=True, text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "schtasks refusé").strip())


# ---- services ---------------------------------------------------------------
SVC_KEY = r"SYSTEM\CurrentControlSet\Services"


def svc_mode(name):
    """auto | delayed-auto | demand | disabled | boot | None (service absent)."""
    path = SVC_KEY + "\\" + name
    start = reg_get(HKLM, path, "Start")
    if start is None:
        return None
    if start == 2:
        return "delayed-auto" if reg_get(HKLM, path, "DelayedAutostart") == 1 else "auto"
    return {3: "demand", 4: "disabled"}.get(start, "boot")


def _sc(*args):
    return subprocess.run(["sc", *args], capture_output=True, creationflags=_NOWIN).returncode == 0


def svc_set_mode(name, mode):
    return _sc("config", name, "start=", mode)


def svc_stop(name):
    _sc("stop", name)


def svc_start(name):
    _sc("start", name)


def run_checked(cmd):
    r = subprocess.run(cmd, capture_output=True, creationflags=_NOWIN)
    if r.returncode != 0:
        raise RuntimeError("commande refusée : " + " ".join(cmd))


# ---- applications au démarrage ----------------------------------------------
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
RUNKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUNKEY32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
REG_SOURCES = [
    ("Registre (utilisateur)", HKCU, RUNKEY, HKCU, APPROVED + r"\Run"),
    ("Registre (machine)", HKLM, RUNKEY, HKLM, APPROVED + r"\Run"),
    ("Registre (machine 32 bits)", HKLM, RUNKEY32, HKLM, APPROVED + r"\Run32"),
]
_SM = r"Microsoft\Windows\Start Menu\Programs\Startup"
FOLDERS = [
    ("Dossier Démarrage (utilisateur)", os.path.join(os.environ.get("APPDATA", ""), _SM), HKCU),
    ("Dossier Démarrage (commun)", os.path.join(os.environ.get("PROGRAMDATA", ""), _SM), HKLM),
]

KEEP_WORDS = ("securityhealth", "defender", "windows security", "ctfmon", "realtek", "rthd",
              "synaptics", "touchpad", "elantech")
DEV_WORDS = ("postgres", "mysql", "mariadb", "mongo", "redis", "docker", "sqlserver", "mssql",
             "apache", "nginx", "wamp", "xampp", "vmware", "virtualbox", "wsl")
OPT_WORDS = ("discord", "spotify", "steam", "epic", "teams", "onedrive", "adobe", "skype",
             "githubdesktop", "github desktop", "armoury", "asus", "glass", "ccleaner", "opera",
             "brave", "zoom", "slack", "whatsapp", "telegram", "battle.net", "ubisoft", "uplay",
             "riot", "logitech", "razer", "corsair", "icue", "dropbox", "google drive", "updater",
             "update", "overlay", "microsoftedgeautolaunch", "msedge", "jusched", "utorrent",
             "bittorrent", "itunes", "quicktime", "acrotray", "yourphone", "phone link", "cortana")


def exe_name(cmd):
    cmd = os.path.expandvars((cmd or "").strip())
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        path = cmd[1:end] if end > 0 else cmd[1:]
    else:
        m = re.match(r"(.+?\.(?:exe|bat|cmd|com))(\s|$)", cmd, re.I)
        path = m.group(1) if m else (cmd.split(" ")[0] if cmd else "")
    return os.path.basename(path).lower()


def hint(e, profile="dev"):
    s = (e["name"] + " " + e["cmd"]).lower()
    if any(w in s for w in KEEP_WORDS):
        return "À garder"
    if any(w in s for w in DEV_WORDS):
        return "Optionnel" if profile == "user" else "Dev (à la demande)"
    if any(w in s for w in OPT_WORDS):
        return "Optionnel"
    return ""


def approved_enabled(root, path, name):
    v = reg_get(root, path, name)
    if isinstance(v, (bytes, bytearray)) and v:
        return v[0] % 2 == 0  # 02/06 = activé, 03/07 = désactivé
    return True


def set_approved(root, path, name, enabled):
    if enabled:
        data = bytes([2, 0, 0, 0]) + bytes(8)
    else:
        ft = int((time.time() + 11644473600) * 10_000_000)
        data = bytes([3, 0, 0, 0]) + struct.pack("<Q", ft)
    reg_set(root, path, name, data, winreg.REG_BINARY)


def collect_startup(svc_orig, profile="dev"):
    by_proc = {n.lower(): g["rss"] for n, g in snapshot().items()}
    entries = []
    for label, root, path, aroot, apath in REG_SOURCES:
        for name, val in reg_enum(root, path):
            if not isinstance(val, str):
                continue
            e = dict(kind="reg", name=name, type="Démarrage", cmd=val, exe=exe_name(val),
                     aroot=aroot, apath=apath, aname=name)
            e["enabled"] = approved_enabled(aroot, apath, name)
            entries.append(e)
    for label, folder, aroot in FOLDERS:
        if not os.path.isdir(folder):
            continue
        for f in os.listdir(folder):
            if f.lower() == "desktop.ini":
                continue
            e = dict(kind="folder", name=os.path.splitext(f)[0], type="Démarrage",
                     cmd=os.path.join(folder, f), exe="", aroot=aroot,
                     apath=APPROVED + r"\StartupFolder", aname=f)
            e["enabled"] = approved_enabled(aroot, e["apath"], f)
            entries.append(e)
    for e in entries:
        e["ram"] = by_proc.get(e["exe"], 0)

    try:  # services tiers lancés automatiquement
        for sv in psutil.win_service_iter():
            try:
                n = sv.name()
                st = sv.start_type()
                if st != "automatic" and n not in svc_orig:
                    continue
                bp = sv.binpath() or ""
                low = bp.lower()
                if "\\windows\\" in low or "svchost" in low:
                    continue
                ram = 0
                pid = sv.pid()
                if pid:
                    try:
                        ram = psutil.Process(pid).memory_info().rss
                    except psutil.Error:
                        pass
                entries.append(dict(kind="service", name=sv.display_name() or n, sname=n,
                                    type="Service", cmd=bp, exe=exe_name(bp), ram=ram,
                                    enabled=(st == "automatic")))
            except Exception:
                continue
    except Exception:
        pass
    for e in entries:
        e["hint"] = hint(e, profile)
    entries.sort(key=lambda e: (-e["ram"], e["name"].lower()))
    return entries


def set_entry(e, enabled, svc_orig):
    if e["kind"] in ("reg", "folder"):
        set_approved(e["aroot"], e["apath"], e["aname"], enabled)
        return
    n = e["sname"]
    if not enabled:
        cur = svc_mode(n)
        if cur in ("auto", "delayed-auto"):
            svc_orig[n] = cur
        if not svc_set_mode(n, "demand"):
            raise RuntimeError("sc config refusé (droits admin ?)")
        svc_stop(n)
    else:
        if not svc_set_mode(n, svc_orig.get(n, "auto")):
            raise RuntimeError("sc config refusé (droits admin ?)")
        svc_orig.pop(n, None)


# ---- tweaks -------------------------------------------------------------------
RISK = {"safe": "Sûr", "mod": "Modéré", "adv": "Avancé"}


class Tweak:
    def __init__(self, tid, cat, name, what, win, lose, tag, risk="safe", rec="ud",
                 regs=(), svcs=(), cmd_on=None, cmd_off=None, detect=None,
                 reboot=False, explorer=False, only="", fn_on=None, fn_off=None):
        self.id, self.cat, self.name = tid, cat, name
        self.what, self.win, self.lose, self.tag, self.risk, self.rec = what, win, lose, tag, risk, rec
        self.regs, self.svcs = list(regs), list(svcs)
        self.cmd_on, self.cmd_off, self.detect_fn = cmd_on, cmd_off, detect
        self.reboot, self.explorer, self.only = reboot, explorer, only
        self.fn_on, self.fn_off = fn_on, fn_off

    def needs_admin(self):
        return (any(r[0] == HKLM for r in self.regs) or bool(self.svcs)
                or bool(self.cmd_on) or bool(self.fn_on))

    def is_rec(self, profile):
        return ("u" if profile == "user" else "d") in self.rec

    def visible(self, profile):
        return not (self.only == "d" and profile == "user")

    def state(self):
        """True = appliqué, False = non appliqué, None = indisponible."""
        try:
            if self.detect_fn:
                return self.detect_fn()
            checks = [reg_get(r, p, n) == on for r, p, n, on, _off in self.regs]
            for s, _restore in self.svcs:
                m = svc_mode(s)
                if m is not None:
                    checks.append(m == "disabled")
            return all(checks) if checks else None
        except Exception:
            return None

    def apply(self):
        for r, p, n, on, _off in self.regs:
            reg_set(r, p, n, on)
        for s, _restore in self.svcs:
            if svc_mode(s) is not None:
                if not svc_set_mode(s, "disabled"):
                    raise RuntimeError("sc config refusé pour " + s)
                svc_stop(s)
        if self.cmd_on:
            run_checked(self.cmd_on)
        if self.fn_on:
            self.fn_on()

    def revert(self):
        for r, p, n, _on, off in self.regs:
            if off is None:
                reg_del(r, p, n)
            else:
                reg_set(r, p, n, off)
        for s, restore in self.svcs:
            if svc_mode(s) is not None:
                if not svc_set_mode(s, restore):
                    raise RuntimeError("sc config refusé pour " + s)
                if restore.startswith("auto"):
                    svc_start(s)
        if self.cmd_off:
            run_checked(self.cmd_off)
        if self.fn_off:
            self.fn_off()


# ---- Helpers détection / alimentation / réseau ------------------------------
_PWR_SCHEMES = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"
_HIGH_PERF_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
_ULT_PERF_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"
_BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"


def _active_scheme():
    v = reg_get(HKLM, _PWR_SCHEMES, "ActivePowerScheme")
    return (v or "").strip().lower()


def _power_ac_val(sub_guid, set_guid):
    sch = _active_scheme()
    if not sch:
        return None
    return reg_get(HKLM, rf"{_PWR_SCHEMES}\{sch}\{sub_guid}\{set_guid}", "ACSettingIndex")


def _high_perf_active():
    sch = _active_scheme()
    if not sch:
        return None
    if sch in (_HIGH_PERF_GUID, _ULT_PERF_GUID):
        return True
    name = (reg_get(HKLM, rf"{_PWR_SCHEMES}\{sch}", "FriendlyName") or "").lower()
    return ("performances" in name and ("élev" in name or "optim" in name)) or "high performance" in name


def _set_high_perf(enable: bool):
    if not enable:
        run_checked(["powercfg", "/setactive", _BALANCED_GUID])
        return
    r = subprocess.run(["powercfg", "/setactive", _HIGH_PERF_GUID],
                       capture_output=True, text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    if r.returncode == 0:
        return
    # Sur certains portables Modern Standby, le mode est masqué : on le duplique puis on l'active
    r2 = subprocess.run(["powercfg", "-duplicatescheme", _HIGH_PERF_GUID],
                        capture_output=True, text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", r2.stdout or "")
    if not m:
        raise RuntimeError("Impossible d'activer le mode Performances élevées.")
    run_checked(["powercfg", "/setactive", m.group(1)])


_TCP_IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"


def _tcp_iface_keys():
    out = []
    if winreg is None:
        return out
    try:
        with winreg.OpenKey(HKLM, _TCP_IFACES, 0, winreg.KEY_READ | _WOW64) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                p = _TCP_IFACES + "\\" + sub
                if reg_get(HKLM, p, "DhcpIPAddress") or reg_get(HKLM, p, "IPAddress"):
                    out.append(p)
    except OSError:
        pass
    return out


def _tcp_low_latency_state():
    keys = _tcp_iface_keys()
    if not keys:
        return None
    return all(reg_get(HKLM, p, "TcpAckFrequency") == 1 and reg_get(HKLM, p, "TCPNoDelay") == 1 for p in keys)


def _set_tcp_low_latency(enable: bool):
    for p in _tcp_iface_keys():
        if enable:
            reg_set(HKLM, p, "TcpAckFrequency", 1)
            reg_set(HKLM, p, "TCPNoDelay", 1)
        else:
            reg_del(HKLM, p, "TcpAckFrequency")
            reg_del(HKLM, p, "TCPNoDelay")


def build_cpu_tweaks():
    """Réglages persistants dédiés au processeur, à l'alimentation et à la réduction des processus."""
    ram_kb = max(0x04000000, int(psutil.virtual_memory().total // 1024) * 2)
    CPU_PROC = "Processeur et réduction des processus (persistants)"
    SUB_PROC = "54533251-82be-4824-96c1-47b60b740d00"
    SET_PARK = "0cc5b647-c1df-4637-891a-dec35c318583"
    SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
    SET_USB = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
    SUB_PCIE = "501a4d13-42af-4429-9fd1-a8218c268e20"
    SET_ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"

    return [
        Tweak("svchost_merge", CPU_PROC, "Regrouper les services Windows (réduit le nombre de processus)",
              "Depuis Windows 10, Windows isole chaque service dans son propre processus svchost.exe dès que le PC "
              "a plus de 3,5 Go de RAM, créant souvent 60 à 90 processus en arrière-plan.",
              "Environ 30 à 55 processus en moins dès le démarrage de Windows, moins de surcharge système et un peu "
              "plus de RAM libre (persiste après redémarrage même app fermée).",
              "Si un service plante, il peut redémarrer les autres services du même groupe. Redémarrage nécessaire.",
              "Processus", risk="safe", rec="ud", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control", "SvcHostSplitThresholdInKB", ram_kb, 0x380000)],
              detect=lambda: (reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control", "SvcHostSplitThresholdInKB") or 0)
                              >= psutil.virtual_memory().total // 1024),
        Tweak("fg_priority", CPU_PROC, "Donner la priorité CPU aux applications au premier plan",
              "Règle l'ordonnanceur processeur de Windows (Win32PrioritySeparation) pour accorder des cycles CPU plus "
              "réactifs à la fenêtre que vous utilisez activement.",
              "Moins de micro-saccades et meilleure réactivité quand d'autres programmes tournent en arrière-plan.",
              "Les tâches lourdes minimisées avancent légèrement moins vite.",
              "CPU", risk="safe", rec="ud",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", 0x26, 2)]),
        Tweak("core_parking_off", CPU_PROC, "Empêcher la mise en veille des cœurs CPU (Core Parking)",
              "Windows endort régulièrement une partie des cœurs physiques du processeur sur secteur pour économiser "
              "quelques watts, ce qui crée un léger délai au réveil lors des pics de charge.",
              "Tous les cœurs restent disponibles instantanément (100 % actifs sur secteur), réduisant les latences.",
              "Consommation électrique légèrement supérieure sur secteur (aucun impact sur batterie).",
              "CPU", risk="safe", rec="d",
              cmd_on=["cmd", "/c", "powercfg -setacvalueindex scheme_current sub_processor CPMINCORES 100 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", "powercfg -setacvalueindex scheme_current sub_processor CPMINCORES 5 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_PROC, SET_PARK) == 100),
        Tweak("power_high_perf", CPU_PROC, "Activer le mode d'alimentation « Performances élevées »",
              "Le mode « Usage normal » baisse fortement la fréquence du processeur au repos et ralentit sa montée "
              "en charge lors d'actions brèves.",
              "Fréquences processeur plus stables, ouverture plus rapide des applications et meilleurs FPS.",
              "Ventilation un peu plus présente et autonomie réduite sur ordinateur portable.",
              "Alimentation", risk="mod", rec="d",
              fn_on=lambda: _set_high_perf(True),
              fn_off=lambda: _set_high_perf(False),
              detect=_high_perf_active),
        Tweak("mmcss_gaming", CPU_PROC, "Optimiser l'ordonnanceur multimédia et jeux (MMCSS)",
              "Par défaut, Windows réserve 20 % du temps processeur aux tâches de fond et bride le trafic réseau "
              "pendant la lecture audio/vidéo.",
              "Réduit la réserve d'arrière-plan à 10 % et lève le bridage réseau pour plus de fluidité.",
              "Rien de visible au quotidien.",
              "CPU / Réseau", risk="safe", rec="ud",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
                     "SystemResponsiveness", 10, 20),
                    (HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
                     "NetworkThrottlingIndex", 0xFFFFFFFF, 10)]),
        Tweak("gpu_hw_sched", CPU_PROC, "Activer la planification GPU à accélération matérielle (HAGS)",
              "Confie directement au processeur dédié de la carte graphique la gestion de sa mémoire vidéo au lieu "
              "de faire passer chaque trame par le CPU.",
              "Soulage le processeur et réduit la latence d'affichage dans les jeux et applications graphiques.",
              "Nécessite un redémarrage (Windows 10 2004+ / Windows 11 avec GPU récent).",
              "CPU / GPU", risk="safe", rec="ud", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2, 1)]),
        Tweak("maint_off", CPU_PROC, "Désactiver la maintenance automatique de Windows",
              "Windows lance chaque jour en arrière-plan des tâches de diagnostic, d'optimisation et de vérification "
              "qui réveillent plusieurs processus et sollicitent le processeur.",
              "Évite les pics CPU et disque imprévus lorsque vous utilisez votre PC.",
              "Les tâches de maintenance planifiées ne tournent plus toutes seules.",
              "CPU / Processus", risk="safe", rec="ud",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance",
                     "MaintenanceDisabled", 1, None)]),
        Tweak("wer_fault_ui", CPU_PROC, "Bloquer le lancement de WerFault.exe lors des plantages",
              "Quand un programme cesse de répondre, Windows lance l'outil WerFault.exe qui analyse la mémoire et "
              "bloque souvent la fermeture rapide du logiciel.",
              "Un processus en moins et fermeture immédiate des programmes plantés.",
              "Plus de fenêtre « Windows recherche une solution au problème ».",
              "Processus", risk="safe", rec="ud",
              regs=[(HKCU, r"Software\Microsoft\Windows\Windows Error Reporting", "DontShowUI", 1, None)]),
        Tweak("usb_suspend_off", CPU_PROC, "Désactiver la suspension sélective des ports USB (secteur)",
              "Windows coupe périodiquement l'alimentation des contrôleurs USB inactifs pour économiser l'énergie.",
              "Supprime les micro-latences de souris, clavier, casque USB ou carte son externe.",
              "Consommation négligeable supplémentaire sur les ports USB.",
              "Alimentation", risk="safe", rec="d",
              cmd_on=["cmd", "/c", f"powercfg -setacvalueindex scheme_current {SUB_USB} {SET_USB} 0 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", f"powercfg -setacvalueindex scheme_current {SUB_USB} {SET_USB} 1 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_USB, SET_USB) == 0),
        Tweak("pcie_aspm_off", CPU_PROC, "Désactiver l'économie d'énergie PCI Express (ASPM) sur secteur",
              "L'état ASPM met en veille partielle les lignes PCIe (carte graphique, SSD NVMe, carte Wi-Fi) entre "
              "deux accès.",
              "Temps de réponse plus courts pour le GPU, le SSD NVMe et le réseau.",
              "Légère hausse de consommation au repos sur secteur.",
              "Alimentation", risk="safe", rec="d",
              cmd_on=["cmd", "/c", "powercfg -setacvalueindex scheme_current SUB_PCIEXPRESS ASPM 0 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", "powercfg -setacvalueindex scheme_current SUB_PCIEXPRESS ASPM 2 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_PCIE, SET_ASPM) == 0),
        Tweak("dps_off", CPU_PROC, "Désactiver le service de stratégie de diagnostic (DPS)",
              "Le service DPS surveille en permanence les composants système pour tenter de détecter des pannes, "
              "consommant régulièrement du temps processeur.",
              "Un processus/service de fond actif en moins et moins de pics CPU.",
              "Les assistants automatiques de résolution de problèmes Windows ne détectent plus les pannes seuls.",
              "CPU / Processus", risk="mod", rec="d", svcs=[("DPS", "auto")]),
        Tweak("power_throttle", CPU_PROC, "Désactiver le bridage énergétique du processeur (Power Throttling)",
              "Windows réduit volontairement la fréquence CPU de certains processus jugés secondaires pour économiser "
              "de l'énergie.",
              "Le processeur garde toute sa réactivité sans bridage artificiel.",
              "Consomme un peu plus de batterie sur un ordinateur portable.",
              "CPU", risk="mod", rec="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling",
                     "PowerThrottlingOff", 1, None)]),
    ]


def _lastaccess_disabled():
    v = reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate")
    return v is not None and (v & 1) == 1


def build_extra_tweaks():
    """Tweaks complémentaires : interface, jeu, confidentialité, réseau, sécurité, services."""
    CV = r"Software\Microsoft\Windows\CurrentVersion"
    ADV = CV + r"\Explorer\Advanced"
    POL = r"SOFTWARE\Policies\Microsoft"
    MOUSE = r"Control Panel\Mouse"
    MENU = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}"
    UI, PRIV, NET = "Fluidité et interface", "Vie privée et télémétrie", "Réseau et latence"
    CONF, DEV, SVC = "Confort et sécurité", "Développeur", "Services Windows optionnels"
    GAME = "Jeu et souris"
    T = Tweak
    return [
        T("classic_menu", UI, "Menu contextuel classique (Windows 11)",
          "Rétablit le clic droit complet de Windows 10.", "Un clic de moins pour accéder à toutes les options.",
          "Vous perdez le menu compact de Windows 11.", "Interface",
          regs=[(HKCU, MENU + r"\InprocServer32", "", "", None)],
          cmd_off=["reg", "delete", "HKCU\\" + MENU, "/f"], explorer=True),
        T("end_task", UI, "« Fin de tâche » dans la barre des tâches (Windows 11)",
          "Ajoute l'option au clic droit d'une application.", "Fermer une application bloquée sans le Gestionnaire.",
          "Le travail non enregistré est perdu si vous l'utilisez.", "Interface",
          regs=[(HKCU, ADV + r"\TaskbarDeveloperSettings", "TaskbarEndTask", 1, 0)]),
        T("thispc", UI, "Ouvrir l'Explorateur sur « Ce PC »",
          "Remplace la page d'accueil et ses fichiers récents.", "Ouverture plus directe vers les disques.",
          "Plus de fichiers récents à l'ouverture.", "Interface",
          regs=[(HKCU, ADV, "LaunchTo", 1, 2)], explorer=True),
        T("taskview_off", UI, "Masquer le bouton Vue des tâches",
          "Retire le bouton de la barre des tâches.", "Barre des tâches allégée.",
          "Utilisez Win+Tab à la place.", "Interface",
          regs=[(HKCU, ADV, "ShowTaskViewButton", 0, 1)]),
        T("wallpaper_q", UI, "Fond d'écran sans compression JPEG",
          "Windows recompresse le fond d'écran par défaut.", "Image plus nette.",
          "Fichier mis en cache un peu plus lourd. Réappliquez le fond ensuite.", "Visuel",
          regs=[(HKCU, r"Control Panel\Desktop", "JPEGImportQuality", 100, None)]),
        T("mouse_accel", GAME, "Désactiver l'accélération de la souris",
          "Le curseur suit exactement le mouvement de la main.", "Visée plus régulière dans les jeux.",
          "Sensation différente sur le bureau. Reconnexion nécessaire.", "Souris", rec="",
          regs=[(HKCU, MOUSE, "MouseSpeed", "0", "1"), (HKCU, MOUSE, "MouseThreshold1", "0", "6"),
                (HKCU, MOUSE, "MouseThreshold2", "0", "10")], reboot=True),
        T("game_mode", GAME, "Forcer le Mode Jeu",
          "Windows donne la priorité au jeu au premier plan.", "Moins d'interruptions pendant le jeu.",
          "Rarement, certains jeux ou logiciels de capture se comportent moins bien.", "Jeu", rec="u",
          regs=[(HKCU, r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, None)]),
        T("sticky_keys", GAME, "Désactiver le raccourci des touches rémanentes",
          "5 appuis sur Maj ouvrent une fenêtre d'accessibilité.", "Plus d'interruption en plein jeu.",
          "Le raccourci d'activation ne fonctionne plus. Reconnexion nécessaire.", "Clavier",
          regs=[(HKCU, r"Control Panel\Accessibility\StickyKeys", "Flags", "506", "510")], reboot=True),
        T("tailored", PRIV, "Désactiver les expériences personnalisées",
          "Microsoft adapte conseils et pubs à vos données de diagnostic.", "Moins de profilage.",
          "Conseils moins ciblés.", "Vie privée",
          regs=[(HKCU, CV + r"\Privacy", "TailoredExperiencesWithDiagnosticDataEnabled", 0, 1)]),
        T("edge_sidebar", PRIV, "Désactiver la barre latérale d'Edge",
          "Panneau avec Copilot et services web.", "Edge plus léger.",
          "Edge affiche « géré par votre organisation ».", "Edge", rec="",
          regs=[(HKLM, POL + r"\Edge", "HubsSidebarEnabled", 0, None)]),
        T("llmnr_off", NET, "Désactiver LLMNR",
          "Ancienne résolution de noms sur le réseau local, exploitable par un attaquant.",
          "Réseau public plus sûr.", "De vieux appareils peuvent ne plus être trouvés par leur nom.",
          "Sécurité", risk="mod", rec="",
          regs=[(HKLM, POL + r"\Windows NT\DNSClient", "EnableMulticast", 0, None)], reboot=True),
        T("autorun_off", CONF, "Désactiver l'exécution automatique des clés USB",
          "Empêche le lancement automatique depuis un support amovible.", "Protection contre les clés piégées.",
          "Il faut ouvrir les supports à la main.", "Sécurité",
          regs=[(HKLM, CV + r"\Policies\Explorer", "NoDriveTypeAutoRun", 255, None)], reboot=True),
        T("verbose_status", CONF, "Messages détaillés au démarrage et à l'arrêt",
          "Affiche l'étape en cours.", "Aide à repérer ce qui ralentit.", "Écrans un peu plus bavards.",
          "Diagnostic", rec="d",
          regs=[(HKLM, CV + r"\Policies\System", "VerboseStatus", 1, None)]),
        T("bsod_details", CONF, "Détails techniques sur les écrans bleus",
          "Affiche les paramètres du plantage.", "Diagnostic plus facile.", "Écran bleu plus technique.",
          "Diagnostic", rec="d",
          regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\CrashControl", "DisplayParameters", 1, 0)]),
        T("dev_mode", DEV, "Activer le mode développeur",
          "Autorise les liens symboliques sans admin et l'installation d'apps hors Store.",
          "Outils de développement plus simples.", "Sécurité un peu réduite.", "Dev", risk="mod", rec="", only="d",
          regs=[(HKLM, "SOFTWARE\\" + r"Microsoft\Windows\CurrentVersion\AppModelUnlock",
                 "AllowDevelopmentWithoutDevLicense", 1, 0)]),
        T("svc_insider", SVC, "Désactiver le service Windows Insider",
          "Sert uniquement aux versions de test de Windows.", "Un service en moins.",
          "Impossible de rejoindre le programme Insider.", "Services", rec="ud", svcs=[("wisvc", "demand")]),
        T("svc_phone", SVC, "Désactiver le service téléphonique (PhoneSvc)",
          "Gère la téléphonie sur l'appareil.", "Un service en moins.",
          "Mobile connecté peut perdre les appels.", "Services", risk="mod", rec="",
          svcs=[("PhoneSvc", "demand")]),
        T("svc_pay", SVC, "Désactiver les services de paiement et NFC",
          "Portefeuille Windows et paiements sans contact.", "Deux services en moins.",
          "Paiement NFC indisponible.", "Services", rec="",
          svcs=[("SEMgrSvc", "demand"), ("WalletService", "demand")]),
    ]


def build_tweaks():
    ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
    CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
    POL_SYS = r"SOFTWARE\Policies\Microsoft\Windows\System"
    cdm_values = ["SystemPaneSuggestionsEnabled", "SubscribedContent-338387Enabled",
                  "SubscribedContent-338388Enabled", "SubscribedContent-338389Enabled",
                  "SubscribedContent-310093Enabled", "SubscribedContent-353694Enabled",
                  "SubscribedContent-353696Enabled", "SilentInstalledAppsEnabled",
                  "SoftLandingEnabled", "RotatingLockScreenOverlayEnabled", "ContentDeliveryAllowed"]
    MEM = "Libérer de la mémoire (RAM)"
    NET = "Réseau et latence"
    PRIV = "Vie privée et télémétrie"
    STAB = "Stabilité et disque"
    UI = "Fluidité et interface"
    CONF = "Confort et sécurité"
    DEV = "Développeur"
    SVC = "Services Windows optionnels"

    SUB_DISK = "0012ee47-9041-4b5d-9b77-535fba8b1442"
    SET_DISK = "6738e2c4-e8a5-4a42-b16a-e040e769756e"

    return [
        # ------------------------------------------------------------ RAM
        Tweak("sysmain", MEM, "Désactiver SysMain (Superfetch)",
              "SysMain devine quelles applications vous allez ouvrir et les charge d'avance en mémoire. "
              "C'était utile avec les anciens disques durs ; sur un SSD, c'est du travail inutile qui occupe de la RAM.",
              "Plus de RAM libre et moins d'activité disque en arrière-plan.",
              "Sur un disque dur classique (HDD), vos applications s'ouvriront plus lentement.",
              "RAM", risk="mod", svcs=[("SysMain", "auto")]),
        Tweak("wsearch", MEM, "Désactiver l'indexation de la recherche (Windows Search)",
              "Windows parcourt en permanence vos fichiers pour construire un index, afin que la recherche du menu "
              "Démarrer soit rapide. Ce travail consomme de la RAM et du disque.",
              "Moins de RAM et de disque utilisés en arrière-plan, surtout si vous avez beaucoup de fichiers.",
              "La recherche de fichiers (menu Démarrer, Explorateur) devient plus lente.",
              "RAM", risk="mod", rec="d", svcs=[("WSearch", "delayed-auto")]),
        Tweak("bgapps", MEM, "Bloquer les applications en arrière-plan",
              "Beaucoup d'applications du Microsoft Store (Météo, Cartes, Mail, Photos…) continuent de tourner "
              "en cachette même quand vous ne les utilisez pas.",
              "Moins de processus invisibles : moins de RAM et de batterie consommées.",
              "Ces applications n'affichent plus de notifications tant que vous ne les ouvrez pas.",
              "RAM", risk="mod",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy", "LetAppsRunInBackground", 2, None)]),
        Tweak("widgets", MEM, "Supprimer le panneau Widgets / Actualités",
              "Le panneau météo et actualités de la barre des tâches charge un navigateur caché (WebView) "
              "qui reste en mémoire en permanence.",
              "Libère de la RAM et supprime les processus msedgewebview2 associés.",
              "Plus de météo ni d'actualités en un clic dans la barre des tâches.",
              "RAM", explorer=True,
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Dsh", "AllowNewsAndInterests", 0, None)]),
        Tweak("copilot_off", MEM, "Désactiver Microsoft Copilot et son préchargement",
              "Windows intègre Copilot à la barre des tâches et précharge des composants web en mémoire.",
              "Moins de RAM utilisée en arrière-plan et suppression de l'icône Copilot.",
              "L'assistant Copilot intégré à Windows n'est plus accessible.",
              "RAM", explorer=True,
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1, None)]),
        Tweak("gamedvr", MEM, "Désactiver l'enregistrement de jeu Xbox (Game DVR)",
              "Windows peut enregistrer vos parties en arrière-plan pour pouvoir sauvegarder « les 30 dernières "
              "secondes » à la demande.",
              "Moins de RAM et de GPU utilisés pendant le jeu.",
              "Le raccourci Win+G et la sauvegarde des derniers instants ne marchent plus (OBS, NVIDIA ShadowPlay "
              "et les autres outils continuent de fonctionner).",
              "RAM",
              regs=[(HKCU, r"System\GameConfigStore", "GameDVR_Enabled", 0, 1),
                    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0, 1)]),
        Tweak("svcmisc", MEM, "Arrêter 3 services inutiles (cartes hors-ligne, démo magasin, partage multimédia)",
              "Trois petits services Windows que presque personne n'utilise : le téléchargement de cartes "
              "hors-ligne, le mode démonstration des magasins et le partage de vidéos/musiques sur le réseau.",
              "Quelques processus en moins en arrière-plan.",
              "Plus de cartes hors-ligne ni de partage multimédia sur votre réseau local.",
              "RAM", svcs=[("MapsBroker", "delayed-auto"), ("RetailDemo", "demand"), ("WMPNetworkSvc", "demand")]),
        Tweak("wer", MEM, "Désactiver l'envoi des rapports d'erreurs à Microsoft",
              "Quand un programme plante, Windows prépare un rapport de plantage et l'envoie à Microsoft.",
              "Un service et des envois en arrière-plan en moins.",
              "Microsoft ne reçoit plus vos rapports de plantage. Cela n'affecte pas le fonctionnement du PC.",
              "RAM", svcs=[("WerSvc", "demand")],
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled", 1, None)]),
        Tweak("edge", MEM, "Empêcher Edge de rester en mémoire",
              "Même si vous utilisez un autre navigateur, Microsoft Edge se précharge au démarrage de Windows et "
              "reste actif en arrière-plan pour s'ouvrir plus vite.",
              "Libère de la RAM (processus msedge.exe en moins) et allège un peu le démarrage de Windows.",
              "Edge met une à deux secondes de plus à s'ouvrir, et affiche « géré par votre organisation » "
              "dans ses paramètres (sans conséquence).",
              "RAM",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "StartupBoostEnabled", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "BackgroundModeEnabled", 0, None)]),
        Tweak("chrome_bg", MEM, "Empêcher Google Chrome de rester actif après fermeture",
              "Par défaut, Chrome continue d'exécuter des extensions et processus en arrière-plan même lorsque "
              "toutes ses fenêtres sont fermées.",
              "Libère toute la RAM occupée par Chrome dès que vous fermez le navigateur.",
              "Les notifications web Chrome n'arrivent plus quand le navigateur est fermé.",
              "RAM",
              regs=[(HKLM, r"SOFTWARE\Policies\Google\Chrome", "BackgroundModeEnabled", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Google\Chrome", "StartupBoostEnabled", 0, None)]),
        Tweak("office_telemetry", MEM, "Désactiver la télémétrie en arrière-plan de Microsoft Office",
              "Les applications Office (Word, Excel, Outlook) collectent et envoient régulièrement des journaux "
              "d'utilisation en arrière-plan.",
              "Moins d'activité disque, réseau et mémoire liée à Office.",
              "Rien de visible dans Word ou Excel.",
              "RAM",
              regs=[(HKCU, r"Software\Policies\Microsoft\office\16.0\osm", "Enablelogging", 0, None),
                    (HKCU, r"Software\Policies\Microsoft\office\16.0\osm", "EnableUpload", 0, None)]),
        Tweak("prefetch_boot", MEM, "Limiter Prefetch au démarrage uniquement",
              "Windows met en cache sur le disque et en mémoire les traces de lancement de tous les programmes, "
              "ce qui est superflu avec un SSD rapide.",
              "Allège la gestion mémoire du système sur SSD.",
              "Rien de perceptible sur SSD.",
              "RAM", rec="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters",
                     "EnablePrefetcher", 2, 3)]),
        Tweak("clear_pagefile_off", MEM, "Ne pas vider le fichier d'échange à l'arrêt du PC",
              "Si une stratégie de sécurité force l'effacement du fichier pagefile.sys à chaque arrêt, Windows met "
              "plusieurs minutes à s'éteindre.",
              "Garantit un arrêt rapide du PC.",
              "Rien pour un usage domestique ou développement courant.",
              "Disque",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
                     "ClearPageFileAtShutdown", 0, None)]),
        Tweak("storagesense_off", MEM, "Désactiver l'Assistant Stockage automatique",
              "Windows analyse périodiquement vos disques en arrière-plan pour nettoyer automatiquement certains "
              "fichiers temporaires.",
              "Évite les scans disque imprévus (vous gardez le contrôle via l'onglet Nettoyage).",
              "Le nettoyage automatique de la corbeille/temporaires par Windows ne se fait plus tout seul.",
              "Disque", rec="",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy",
                     "01", 0, 1)]),

        # ------------------------------------------------------------ Réseau
        Tweak("tcp_nodelay", NET, "Réduire la latence réseau (désactiver l'algorithme de Nagle)",
              "Par défaut, Windows regroupe plusieurs petits paquets TCP avant de les envoyer (TcpAckFrequency / "
              "TCPNoDelay), ajoutant jusqu'à 200 ms de délai.",
              "Réduit le ping et améliore la réactivité dans les jeux en ligne, le SSH et les appels vidéo.",
              "Très légère augmentation du trafic d'acquittement réseau.",
              "Réseau", rec="d",
              fn_on=lambda: _set_tcp_low_latency(True),
              fn_off=lambda: _set_tcp_low_latency(False),
              detect=_tcp_low_latency_state),
        Tweak("wpad_off", NET, "Désactiver la détection automatique de proxy (WPAD)",
              "À chaque connexion réseau, Windows cherche un serveur proxy automatique sur votre réseau local, "
              "ralentissant le premier chargement des sites.",
              "Connexions web plus rapides et sollicitation réduite du service WinHttpAutoProxySvc.",
              "À garder activé uniquement si votre entreprise utilise un proxy automatique WPAD.",
              "Réseau",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings", "AutoDetect", 0, 1)]),
        Tweak("teredo_off", NET, "Désactiver les tunnels IPv6 anciens (Teredo / ISATAP)",
              "Windows maintient des interfaces virtuelles pour encapsuler de l'IPv6 dans de l'IPv4, inutiles sur "
              "les connexions modernes (et conserve l'IPv6 natif).",
              "Simplifie la pile réseau et évite des requêtes de résolution inutiles.",
              "Certains anciens jeux Xbox/Microsoft utilisant Teredo pour le multijoueur peer-to-peer peuvent "
              "nécessiter sa réactivation.",
              "Réseau", rec="d", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters", "DisabledComponents", 0x01, 0)]),

        # ------------------------------------------------------------ vie privée
        Tweak("telemetry", PRIV, "Limiter la télémétrie (envoi de données à Microsoft)",
              "Windows envoie régulièrement à Microsoft des informations sur la façon dont vous utilisez votre PC "
              "et sur les plantages rencontrés.",
              "Moins de trafic réseau, de processus et de données qui quittent votre PC.",
              "Rien de visible.",
              "Vie privée", svcs=[("DiagTrack", "auto"), ("dmwappushservice", "demand")],
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", 0, None)]),
        Tweak("copilot_recall_off", PRIV, "Désactiver Windows Recall (captures d'écran IA)",
              "La fonctionnalité Recall enregistre régulièrement des captures de votre écran pour permettre une "
              "recherche par IA, sollicitant CPU, NPU, RAM et disque.",
              "Protège la confidentialité de votre écran et économise beaucoup de ressources.",
              "La recherche dans l'historique visuel Recall est désactivée.",
              "Vie privée / RAM",
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1, None)]),
        Tweak("ads", PRIV, "Supprimer publicités et suggestions Windows",
              "Windows affiche des « suggestions » : applications sponsorisées dans le menu Démarrer, astuces, "
              "offres, et réinstalle parfois des applis tout seul.",
              "Un menu Démarrer propre et moins de téléchargements en arrière-plan.",
              "Rien de visible.",
              "Vie privée",
              regs=[(HKCU, CDM, v, 0, 1) for v in cdm_values] +
                   [(HKCU, ADV, "Start_IrisRecommendations", 0, 1),
                    (HKCU, ADV, "ShowSyncProviderNotifications", 0, 1),
                    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\UserProfileEngagement",
                     "ScoobeSystemSettingEnabled", 0, 1)]),
        Tweak("websearch", PRIV, "Retirer la recherche Internet (Bing) du menu Démarrer",
              "Quand vous tapez dans le menu Démarrer, Windows envoie aussi votre texte à Bing.",
              "Une recherche plus rapide et plus privée, limitée à vos fichiers et applications.",
              "Les résultats Internet n'apparaissent plus dans le menu Démarrer.",
              "Vie privée", explorer=True,
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", 1, None)]),
        Tweak("adid", PRIV, "Désactiver l'identifiant publicitaire",
              "Windows vous attribue un identifiant unique que les applications utilisent pour vous montrer des "
              "publicités ciblées.",
              "Moins de pistage publicitaire.",
              "Les pubs dans les applications restent, mais sont moins personnalisées.",
              "Vie privée",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0, 1)]),
        Tweak("activity", PRIV, "Désactiver l'historique d'activité (Timeline)",
              "Windows garde la trace des fichiers et applications que vous ouvrez, pour vous les faire retrouver "
              "sur d'autres appareils.",
              "Moins de collecte de données et d'écritures sur le disque.",
              "Vous ne retrouvez plus votre activité passée sur vos autres appareils.",
              "Vie privée",
              regs=[(HKLM, POL_SYS, "EnableActivityFeed", 0, None),
                    (HKLM, POL_SYS, "PublishUserActivities", 0, None),
                    (HKLM, POL_SYS, "UploadUserActivities", 0, None)]),
        Tweak("clipboard_sync_off", PRIV, "Désactiver l'historique et la synchronisation cloud du presse-papiers",
              "Le service cbdhsvc garde en mémoire tout ce que vous copiez (texte, images) et peut l'envoyer sur "
              "les serveurs Microsoft.",
              "Allège le service utilisateur du presse-papiers et évite l'envoi de vos copier-coller.",
              "Le raccourci Win+V n'affiche plus l'historique des éléments copiés.",
              "Vie privée / RAM", rec="",
              regs=[(HKLM, POL_SYS, "AllowCrossDeviceClipboard", 0, None),
                    (HKLM, POL_SYS, "AllowClipboardHistory", 0, None)]),
        Tweak("tracking", PRIV, "Ne plus suivre les applications les plus utilisées",
              "Windows compte quelles applications vous lancez pour remplir la liste « les plus utilisées ».",
              "Moins de pistage local.",
              "La liste « Les plus utilisées » du menu Démarrer disparaît.",
              "Vie privée", regs=[(HKCU, ADV, "Start_TrackProgs", 0, 1)]),
        Tweak("inputpers", PRIV, "Arrêter la collecte de ce que vous tapez et écrivez",
              "Windows apprend de votre frappe et de votre écriture manuscrite pour améliorer ses suggestions.",
              "Moins de données personnelles collectées.",
              "Les suggestions de mots s'améliorent moins avec le temps.",
              "Vie privée",
              regs=[(HKCU, r"Software\Microsoft\Input\TIPC", "Enabled", 0, 1),
                    (HKCU, r"Software\Microsoft\InputPersonalization", "RestrictImplicitInkCollection", 1, 0),
                    (HKCU, r"Software\Microsoft\InputPersonalization", "RestrictImplicitTextCollection", 1, 0)]),
        Tweak("stats", PRIV, "Quitter les programmes de statistiques d'usage (CEIP)",
              "Programmes d'« amélioration de l'expérience » qui envoient à Microsoft des statistiques sur les "
              "logiciels installés et leur usage.",
              "Moins de collecte et de tâches en arrière-plan.",
              "Rien de visible.",
              "Vie privée",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\SQMClient\Windows", "CEIPEnable", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppCompat", "AITEnable", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppCompat", "DisableInventory", 1, None)]),
        Tweak("feedback", PRIV, "Désactiver les demandes d'avis de Windows",
              "De temps en temps, Windows affiche une fenêtre pour vous demander votre avis.",
              "Plus de fenêtres intempestives.",
              "Rien.",
              "Vie privée", regs=[(HKCU, r"Software\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod", 0, None)]),
        Tweak("speech", PRIV, "Désactiver la reconnaissance vocale en ligne",
              "La dictée vocale de Windows envoie votre voix aux serveurs de Microsoft pour la transcrire.",
              "Votre voix n'est plus envoyée sur Internet.",
              "La dictée vocale en ligne (Win+H) ne fonctionne plus.",
              "Vie privée", risk="mod", rec="",
              regs=[(HKCU, r"Software\Microsoft\Speech_OneCore\Settings\OnlineSpeechPrivacy", "HasAccepted", 0, None)]),
        Tweak("location", PRIV, "Désactiver le service de localisation",
              "Permet à Windows et aux applications de connaître votre position (Wi-Fi, GPS).",
              "Plus de vie privée, et un service en moins.",
              "Météo, cartes et « Localiser mon appareil » ne trouvent plus votre position.",
              "Vie privée", risk="mod", rec="", svcs=[("lfsvc", "demand")]),
        Tweak("find_my_device_off", PRIV, "Désactiver « Localiser mon appareil »",
              "Windows envoie périodiquement la position du PC à votre compte Microsoft.",
              "Moins d'activité réseau en arrière-plan.",
              "Impossible de localiser ou verrouiller le PC à distance depuis votre compte Microsoft.",
              "Vie privée", risk="mod", rec="",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\FindMyDevice", "AllowFindMyDevice", 0, None)]),

        # ------------------------------------------------------------ stabilité / disque
        Tweak("faststart", STAB, "Désactiver le démarrage rapide",
              "Quand vous cliquez sur « Arrêter », Windows ne s'éteint pas vraiment : il garde une partie de lui-même "
              "en mémoire pour redémarrer plus vite. Avec le temps, des erreurs et de la mémoire mal libérée "
              "s'accumulent.",
              "Un vrai arrêt à chaque fois : le PC repart propre, avec toute la RAM libre et moins de bugs étranges.",
              "Le démarrage prend quelques secondes de plus.",
              "Stabilité", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled", 0, 1)]),
        Tweak("noreboot", STAB, "Empêcher Windows de redémarrer tout seul",
              "Après une mise à jour, Windows peut redémarrer votre PC de lui-même, même quand vous travaillez.",
              "Plus de travail perdu à cause d'un redémarrage surprise.",
              "C'est à vous de penser à redémarrer pour terminer les mises à jour.",
              "Stabilité",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
                     "NoAutoRebootWithLoggedOnUsers", 1, None)]),
        Tweak("maint_wake_off", STAB, "Empêcher la maintenance Windows de réveiller le PC",
              "Windows peut sortir votre ordinateur de veille la nuit pour exécuter ses tâches planifiées.",
              "Plus de réveils intempestifs du PC en veille.",
              "La maintenance s'exécutera uniquement lorsque le PC est déjà allumé.",
              "Stabilité",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance", "WakeUp", 0, None)]),
        Tweak("disk_sleep_off", STAB, "Empêcher la mise en veille des disques durs",
              "Windows arrête la rotation des disques secondaires après 20 minutes d'inactivité, provoquant un gel "
              "de 2 à 5 secondes lors de leur réveil.",
              "Accès immédiat à tous vos disques sans micro-blocages de l'Explorateur.",
              "Consommation légèrement supérieure si vous avez un disque dur mécanique secondaire.",
              "Disque", rec="d",
              cmd_on=["cmd", "/c", "powercfg -change -disk-timeout-ac 0 && powercfg -change -disk-timeout-dc 0"],
              cmd_off=["cmd", "/c", "powercfg -change -disk-timeout-ac 20 && powercfg -change -disk-timeout-dc 10"],
              detect=lambda: _power_ac_val(SUB_DISK, SET_DISK) == 0),
        Tweak("hibernate", STAB, "Désactiver l'hibernation",
              "L'hibernation éteint le PC en copiant tout ce qui est ouvert (applications, documents) dans un gros "
              "fichier sur le disque, hiberfil.sys. Au rallumage, vous retrouvez tout comme avant. Ce fichier prend "
              "environ 40 % de la taille de votre RAM.",
              "Libère plusieurs Go d'espace disque (pas de la RAM, du stockage).",
              "Plus d'hibernation (la mise en veille normale continue de marcher) et le démarrage rapide est aussi "
              "désactivé. À éviter sur un portable si vous utilisez l'hibernation.",
              "Disque", risk="mod", rec="", reboot=True,
              cmd_on=["powercfg", "/h", "off"], cmd_off=["powercfg", "/h", "on"],
              detect=lambda: reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled") == 0),
        Tweak("drivers", STAB, "Ne plus laisser Windows Update changer vos pilotes",
              "Windows remplace parfois vos pilotes (carte graphique, Wi-Fi…) par une version générique ou plus "
              "récente qui peut causer des écrans noirs ou des plantages.",
              "Moins de plantages après les mises à jour : vous gardez les pilotes qui fonctionnent.",
              "C'est à vous d'installer les nouveaux pilotes (site de NVIDIA, AMD ou du constructeur du PC).",
              "Stabilité", risk="mod", rec="",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate",
                     "ExcludeWUDriversInQualityUpdate", 1, None)]),
        Tweak("dopt", STAB, "Arrêter le partage de mises à jour avec d'autres PC",
              "Par défaut, Windows peut envoyer des morceaux de ses mises à jour à d'autres ordinateurs sur "
              "Internet, un peu comme le torrent.",
              "Économise votre connexion Internet et du travail en arrière-plan.",
              "Rien de visible.",
              "Réseau",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization", "DODownloadMode", 0, None)]),
        Tweak("lastaccess", STAB, "Réduire les écritures inutiles sur le disque",
              "Windows note la date de dernier accès de chaque fichier que vous ouvrez, ce qui provoque des écritures "
              "constantes sur le disque.",
              "Moins d'usure du SSD et un disque un peu plus réactif.",
              "Rien de visible (l'Explorateur n'affiche plus la date de dernier accès).",
              "Disque", cmd_on=["fsutil", "behavior", "set", "disablelastaccess", "1"],
              cmd_off=["fsutil", "behavior", "set", "disablelastaccess", "2"], detect=_lastaccess_disabled),
        Tweak("ntfs_8dot3_off", STAB, "Désactiver les noms de fichiers courts MS-DOS (8.3)",
              "Pour compatibilité avec les programmes des années 1990, NTFS génère un second nom court pour chaque "
              "fichier créé.",
              "Accélère nettement les opérations sur de grands dossiers (node_modules, dépôts Git, compilations).",
              "Seuls d'éventuels logiciels MS-DOS 16 bits très anciens pourraient être affectés.",
              "Disque", rec="d",
              cmd_on=["fsutil", "behavior", "set", "disable8dot3", "1"],
              cmd_off=["fsutil", "behavior", "set", "disable8dot3", "0"],
              detect=lambda: reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem",
                                     "NtfsDisable8dot3NameCreation") == 1),

        # ------------------------------------------------------------ interface
        Tweak("transparency", UI, "Désactiver la transparence",
              "Les effets de verre dépoli (barre des tâches, menus) obligent Windows à recalculer l'image en "
              "permanence.",
              "Moins de RAM et de GPU utilisés par le gestionnaire de fenêtres (dwm.exe), interface plus réactive.",
              "Menus et barre des tâches deviennent opaques : c'est le seul changement visible.",
              "RAM",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                     "EnableTransparency", 0, 1)]),
        Tweak("animations", UI, "Réduire les animations des fenêtres",
              "Les fenêtres s'animent quand elles s'ouvrent, se réduisent ou se ferment.",
              "Une interface plus nerveuse, sans attente.",
              "C'est moins « joli » : les fenêtres apparaissent instantanément. Nécessite de redémarrer.",
              "Fluidité", rec="u", reboot=True,
              regs=[(HKCU, r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "0", "1"),
                    (HKCU, ADV, "TaskbarAnimations", 0, 1)]),
        Tweak("menu_delay_zero", UI, "Accélérer l'ouverture des sous-menus (20 ms)",
              "Windows attend volontairement 400 millisecondes avant d'afficher un sous-menu au survol de la souris.",
              "Navigation beaucoup plus vive dans les menus contextuels et l'Explorateur.",
              "Rien.",
              "Fluidité",
              regs=[(HKCU, r"Control Panel\Desktop", "MenuShowDelay", "20", "400")]),
        Tweak("lockscreen_blur_off", UI, "Désactiver l'effet de flou sur l'écran de connexion",
              "L'effet acrylique floute l'image de fond à l'ouverture de session.",
              "Affichage plus rapide du champ de mot de passe.",
              "L'arrière-plan de connexion reste net au lieu d'être flouté.",
              "Fluidité",
              regs=[(HKLM, POL_SYS, "DisableAcrylicBackgroundOnLogon", 1, None)]),
        Tweak("searchhl", UI, "Retirer les illustrations de la barre de recherche",
              "La barre de recherche affiche des images et des événements du jour (« faits marquants ») "
              "téléchargés depuis Internet.",
              "Moins de réseau et de travail pour la recherche.",
              "La barre de recherche redevient classique.",
              "Fluidité", explorer=True,
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\SearchSettings",
                     "IsDynamicSearchBoxEnabled", 0, 1)]),
        Tweak("aeropeek", UI, "Désactiver l'aperçu au survol de la barre des tâches",
              "Quand vous survolez une vignette dans la barre des tâches, Windows affiche la fenêtre en grand.",
              "Un peu moins de travail pour le gestionnaire de fenêtres.",
              "Plus d'aperçu en grand au survol.",
              "Fluidité", rec="u",
              regs=[(HKCU, r"Software\Microsoft\Windows\DWM", "EnableAeroPeek", 0, 1)]),
        Tweak("snap_assist_off", UI, "Désactiver les suggestions d'ancrage de fenêtres (Snap Assist)",
              "Quand vous collez une fenêtre sur un côté de l'écran, Windows affiche toutes les autres fenêtres "
              "en miniature pour vous proposer de remplir l'autre moitié.",
              "Moins de calculs graphiques lors du déplacement des fenêtres.",
              "Vous placez manuellement la seconde fenêtre.",
              "Fluidité", rec="",
              regs=[(HKCU, ADV, "SnapAssist", 0, 1)]),
        Tweak("startdelay", UI, "Supprimer le délai de lancement des applications au démarrage",
              "Windows attend plusieurs secondes avant de lancer vos programmes de démarrage, pour ne pas ralentir "
              "l'ouverture de session.",
              "Vos applications de démarrage s'ouvrent plus tôt.",
              "Si vous gardez beaucoup d'applications au démarrage, l'ouverture de session paraît plus chargée.",
              "Fluidité", rec="",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Serialize",
                     "StartupDelayInMSec", 0, None)]),

        # ------------------------------------------------------------ confort / sécurité
        Tweak("fileext", CONF, "Afficher les extensions de fichiers",
              "Windows cache la fin des noms de fichiers (.pdf, .exe, .docx).",
              "Vous voyez le vrai type de chaque fichier, ce qui protège des pièges du genre facture.pdf.exe.",
              "Rien.",
              "Sécurité", explorer=True, regs=[(HKCU, ADV, "HideFileExt", 0, 1)]),
        Tweak("hidden", CONF, "Afficher les fichiers cachés",
              "Certains dossiers et fichiers sont invisibles par défaut.",
              "Vous voyez tout ce que contient votre disque.",
              "Vous pouvez supprimer un fichier important par erreur : à utiliser avec prudence.",
              "Confort", risk="mod", rec="", explorer=True, regs=[(HKCU, ADV, "Hidden", 1, 2)]),

        # ------------------------------------------------------------ développeur
        Tweak("longpaths", DEV, "Autoriser les chemins de fichiers très longs",
              "Windows refuse par défaut les chemins de plus de 260 caractères, fréquents avec node_modules.",
              "Fini les erreurs « chemin trop long » dans les builds et les copies.",
              "Rien.",
              "Confort", rec="d", reboot=True, only="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled", 1, 0)]),

        # ------------------------------------------------------------ services optionnels
        Tweak("svc_fax", SVC, "Désactiver le service de télécopie (Fax)",
              "Service permettant d'envoyer et recevoir des fax via un modem.",
              "Un service inutile en moins.",
              "Plus d'envoi de fax matériel.",
              "Services", risk="safe", rec="ud", svcs=[("Fax", "demand")]),
        Tweak("svc_tapi", SVC, "Désactiver le service de téléphonie (TapiSrv)",
              "Gère les anciens modems téléphoniques et lignes commutées.",
              "Un service hérité en moins.",
              "Inutile sauf logiciel de téléphonie analogique spécifique.",
              "Services", risk="safe", rec="ud", svcs=[("TapiSrv", "demand")]),
        Tweak("svc_remote_reg", SVC, "Désactiver le Registre à distance (RemoteRegistry)",
              "Permet à un administrateur réseau de modifier le registre de ce PC à distance.",
              "Renforce la sécurité et supprime un service.",
              "Rien sur un PC personnel.",
              "Sécurité", risk="safe", rec="ud", svcs=[("RemoteRegistry", "demand")]),
        Tweak("svc_wpc", SVC, "Désactiver le Contrôle parental Windows (WpcMonSvc)",
              "Surveille les limites de temps d'écran et restrictions familiales.",
              "Un service de surveillance en moins.",
              "Le contrôle parental Microsoft Family ne s'applique plus sur ce PC.",
              "Services", risk="safe", rec="ud", svcs=[("WpcMonSvc", "demand")]),
        Tweak("svc_smartcard", SVC, "Désactiver les services de carte à puce",
              "Gère les lecteurs physiques de cartes à puce (badges d'entreprise, cartes bancaires).",
              "Deux services en moins.",
              "À garder activé si vous utilisez un lecteur de carte à puce ou carte Vitale.",
              "Services", risk="safe", rec="ud", svcs=[("SCardSvr", "demand"), ("ScDeviceEnum", "demand")]),
        Tweak("svc_xbox", SVC, "Désactiver les 4 services Xbox (Live, sauvegardes, accessoires)",
              "Services gérant la connexion au réseau Xbox Live, les sauvegardes cloud et manettes sans fil Xbox.",
              "Quatre services en moins en arrière-plan.",
              "Les jeux Microsoft Store / Game Pass ne pourront plus se connecter à votre compte Xbox.",
              "Services", risk="safe", rec="",
              svcs=[("XblAuthManager", "demand"), ("XblGameSave", "demand"),
                    ("XboxGipSvc", "demand"), ("XboxNetApiSvc", "demand")]),
        Tweak("svc_biometric", SVC, "Désactiver le service biométrique Windows (WbioSrvc)",
              "Gère les lecteurs d'empreintes digitales et la reconnaissance faciale Windows Hello.",
              "Un service et un processus en moins si votre PC n'a pas de capteur biométrique.",
              "Connexion par empreinte ou visage désactivée (le code PIN et le mot de passe fonctionnent toujours).",
              "Services", risk="mod", rec="", svcs=[("WbioSrvc", "demand")]),
        Tweak("svc_pcasvc", SVC, "Désactiver l'Assistant Compatibilité des programmes (PcaSvc)",
              "Surveille les anciens installeurs pour proposer un mode de compatibilité Windows XP/7.",
              "Moins de surveillance d'exécution en arrière-plan.",
              "Les anciens programmes ne basculent plus automatiquement en mode compatibilité.",
              "Services", risk="mod", rec="", svcs=[("PcaSvc", "auto")]),
        Tweak("spooler", SVC, "Désactiver le spouleur d'impression (Spooler)",
              "Le service qui gère les imprimantes tourne en permanence, même si vous n'avez pas d'imprimante.",
              "Un service en moins, et une porte souvent visée par des attaques fermée.",
              "Vous ne pouvez plus imprimer (ni « Imprimer en PDF ») tant que ce n'est pas restauré.",
              "Services", risk="adv", rec="", svcs=[("Spooler", "auto")]),
    ] + build_extra_tweaks()


# ---- outils ---------------------------------------------------------------------
def _ps(cmd):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                       text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def create_restore_point():
    rc, _o, _e = _ps("Checkpoint-Computer -Description 'RAM Optimizer' -RestorePointType MODIFY_SETTINGS")
    return rc == 0


def defender_list():
    rc, out, _e = _ps("(Get-MpPreference).ExclusionPath")
    return [ln.strip() for ln in out.splitlines() if ln.strip()] if rc == 0 else []


def defender_add(path):
    q = path.replace("'", "''")
    rc, _o, err = _ps("Add-MpPreference -ExclusionPath '" + q + "'")
    return rc == 0, err


def defender_remove(path):
    q = path.replace("'", "''")
    rc, _o, err = _ps("Remove-MpPreference -ExclusionPath '" + q + "'")
    return rc == 0, err


def clean_temp():
    freed, now = 0, time.time()
    dirs = {os.environ.get("TEMP"), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")}
    for d in filter(None, dirs):
        for root, subdirs, files in os.walk(d, topdown=False):
            for f in files:
                fp = os.path.join(root, f)
                try:
                    if now - os.path.getmtime(fp) < 3600:
                        continue
                    size = os.path.getsize(fp)
                    os.remove(fp)
                    freed += size
                except OSError:
                    pass
            for sd in subdirs:
                try:
                    os.rmdir(os.path.join(root, sd))
                except OSError:
                    pass
    return freed


# ---- PowerShell -> JSON ---------------------------------------------------------
def _ps_json(script, timeout=180):
    pre = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='SilentlyContinue'; "
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", pre + script], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", creationflags=_NOWIN, timeout=timeout)
    except subprocess.TimeoutExpired:
        return []
    out = (r.stdout or "").strip()
    if not out:
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    if isinstance(data, dict):
        return [data]
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


# ---- applications préinstallées ---------------------------------------------------
APP_CATALOG = [
    ("Microsoft.549981C3F5F10", "Cortana", "safe", "Ancien assistant vocal de Microsoft, abandonné."),
    ("Clipchamp.Clipchamp", "Clipchamp", "safe", "Éditeur vidéo de Microsoft, rarement utilisé."),
    ("Microsoft.MicrosoftSolitaireCollection", "Solitaire Collection", "safe", "Jeux de cartes avec publicités."),
    ("*CandyCrush*", "Candy Crush", "safe", "Jeu sponsorisé préinstallé."),
    ("Microsoft.BingNews", "Actualités", "safe", "Flux d'actualités de Microsoft."),
    ("Microsoft.BingWeather", "Météo", "safe", "Application météo (la météo reste disponible sur Internet)."),
    ("Microsoft.BingFinance", "Finance", "safe", "Application de cours de bourse."),
    ("Microsoft.BingSports", "Sports", "safe", "Application de résultats sportifs."),
    ("Microsoft.BingSearch", "Recherche Bing", "safe", "Raccourci de recherche web de Microsoft."),
    ("Microsoft.GetHelp", "Obtenir de l'aide", "safe", "Assistance Microsoft intégrée, rarement utile."),
    ("Microsoft.Getstarted", "Astuces", "safe", "Conseils d'utilisation de Windows."),
    ("Microsoft.MicrosoftOfficeHub", "Microsoft 365 (raccourci)",
     "safe", "Simple raccourci vers Office. Word et Excel installés ne sont pas touchés."),
    ("Microsoft.WindowsFeedbackHub", "Hub de commentaires", "safe", "Envoi d'avis à Microsoft."),
    ("Microsoft.People", "Contacts", "safe", "Carnet d'adresses de Windows, peu utilisé."),
    ("Microsoft.WindowsMaps", "Cartes", "safe", "Application de cartes de Microsoft."),
    ("Microsoft.MixedReality.Portal", "Réalité mixte", "safe", "Pour casques de réalité virtuelle Microsoft."),
    ("Microsoft.Microsoft3DViewer", "Visionneuse 3D", "safe", "Affiche des modèles 3D."),
    ("Microsoft.Print3D", "Print 3D", "safe", "Impression 3D."),
    ("Microsoft.3DBuilder", "3D Builder", "safe", "Création de modèles 3D."),
    ("Microsoft.MSPaint", "Paint 3D", "safe", "Version 3D de Paint (le Paint classique reste installé)."),
    ("Microsoft.OneConnect", "Forfaits mobiles", "safe", "Achat de forfaits de données mobiles."),
    ("Microsoft.Wallet", "Portefeuille", "safe", "Ancien portefeuille de paiement."),
    ("Microsoft.PowerAutomateDesktop", "Power Automate", "safe", "Automatisation de tâches, rarement utilisée."),
    ("Disney.*", "Disney+", "safe", "Application de streaming préinstallée."),
    ("*Netflix*", "Netflix", "safe", "Application de streaming préinstallée."),
    ("*TikTok*", "TikTok", "safe", "Application sponsorisée préinstallée."),
    ("*Facebook*", "Facebook", "safe", "Application sponsorisée préinstallée."),
    ("*Instagram*", "Instagram", "safe", "Application sponsorisée préinstallée."),
    ("*Twitter*", "X / Twitter", "safe", "Application sponsorisée préinstallée."),
    ("*LinkedIn*", "LinkedIn", "safe", "Application sponsorisée préinstallée."),
    ("*PrimeVideo*", "Prime Video", "safe", "Application de streaming préinstallée."),
    ("*Duolingo*", "Duolingo", "safe", "Application sponsorisée préinstallée."),
    ("*AdobeExpress*", "Adobe Express", "safe", "Application sponsorisée préinstallée."),
    ("Microsoft.Todos", "Microsoft To Do", "mod", "Liste de tâches : gardez-la si vous l'utilisez."),
    ("Microsoft.MicrosoftStickyNotes", "Pense-bêtes", "mod", "Notes adhésives du bureau : gardez-les si vous les utilisez."),
    ("Microsoft.YourPhone", "Liaison avec le téléphone", "mod", "Synchronise votre téléphone Android/iPhone avec le PC."),
    ("Microsoft.ZuneMusic", "Lecteur multimédia", "mod", "Lecteur de musique de Windows : gardez-le si vous l'utilisez."),
    ("Microsoft.ZuneVideo", "Films et TV", "mod", "Lecteur vidéo de Windows : gardez-le si vous l'utilisez."),
    ("microsoft.windowscommunicationsapps", "Courrier et Calendrier", "mod",
     "Messagerie de Windows : gardez-la si vous l'utilisez."),
    ("Microsoft.OutlookForWindows", "Nouvel Outlook", "mod", "Messagerie Outlook : gardez-la si vous l'utilisez."),
    ("Microsoft.SkypeApp", "Skype", "mod", "Appels et messages Skype."),
    ("MicrosoftTeams", "Microsoft Teams (grand public)", "mod", "Visioconférence : gardez-la si vous l'utilisez."),
    ("MSTeams", "Microsoft Teams", "mod", "Visioconférence : gardez-la si vous l'utilisez."),
    ("Microsoft.Copilot", "Copilot", "mod", "Assistant IA de Microsoft."),
    ("Microsoft.Windows.DevHome", "Dev Home", "mod", "Tableau de bord pour développeurs."),
    ("SpotifyAB.SpotifyMusic", "Spotify (version Store)", "mod", "Gardez-le si vous écoutez de la musique avec."),
    ("Microsoft.GamingApp", "Application Xbox", "mod", "Nécessaire pour Game Pass et les jeux Microsoft Store."),
    ("Microsoft.XboxGamingOverlay", "Xbox Game Bar", "mod",
     "Barre de jeu (Win+G). Sans elle, Win+G peut afficher un message d'erreur."),
    ("Microsoft.XboxGameOverlay", "Xbox Game Overlay", "mod", "Surcouche de jeu Xbox."),
    ("Microsoft.Xbox.TCUI", "Xbox (interface)", "mod", "Fenêtres de connexion Xbox dans certains jeux."),
    ("Microsoft.XboxApp", "Xbox (ancienne)", "mod", "Ancienne application Xbox."),
]


def catalog_lookup(name):
    for pat, friendly, risk, desc in APP_CATALOG:
        if fnmatch.fnmatch(name.lower(), pat.lower()):
            return friendly, risk, desc
    return None


def list_apps():
    rows = _ps_json("Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.NonRemovable } | "
                    "Select-Object Name,PackageFamilyName | ConvertTo-Json -Compress", 120)
    out, seen = [], set()
    for r in rows:
        n = r.get("Name") or ""
        info = catalog_lookup(n)
        if info and n not in seen:
            seen.add(n)
            out.append(dict(name=n, pfn=r.get("PackageFamilyName") or "", friendly=info[0], risk=info[1],
                            desc=info[2], state="Installée"))
    out.sort(key=lambda a: (a["risk"] != "safe", a["friendly"].lower()))
    return out


def remove_app(name):
    q = name.replace("'", "''")
    rc, _o, err = _ps("Get-AppxPackage -Name '" + q + "' | Remove-AppxPackage -ErrorAction Stop")
    return rc == 0, err


def restore_app(name, pfn):
    q = name.replace("'", "''")
    rc, _o, _e = _ps("$p = Get-AppxPackage -AllUsers -Name '" + q + "'; if (-not $p) { exit 2 }; "
                     "$p | ForEach-Object { Add-AppxPackage -DisableDevelopmentMode -Register "
                     "($_.InstallLocation + '\\AppXManifest.xml') -ErrorAction Stop }")
    if rc == 0:
        return "restored"
    if pfn:
        try:
            os.startfile("ms-windows-store://pdp/?PFN=" + pfn)
            return "store"
        except OSError:
            pass
    return "fail"


# ---- diagnostic de stabilité --------------------------------------------------------
BUGCHECKS = {
    0x0A: ("IRQL_NOT_LESS_OR_EQUAL", "Pilote ou matériel fautif : mettez à jour les pilotes récents."),
    0x1A: ("MEMORY_MANAGEMENT", "Souvent lié à la RAM : lancez le Diagnostic de mémoire Windows."),
    0x1E: ("KMODE_EXCEPTION_NOT_HANDLED", "Un pilote a planté : mettez à jour ou retirez le dernier pilote installé."),
    0x24: ("NTFS_FILE_SYSTEM", "Erreur du système de fichiers : vérifiez le disque (chkdsk)."),
    0x3B: ("SYSTEM_SERVICE_EXCEPTION", "Souvent le pilote graphique : réinstallez-le proprement."),
    0x50: ("PAGE_FAULT_IN_NONPAGED_AREA", "RAM, disque ou pilote : testez la RAM et le disque."),
    0x7A: ("KERNEL_DATA_INPAGE_ERROR", "Disque ou câble défaillant : vérifiez l'état du disque."),
    0x7B: ("INACCESSIBLE_BOOT_DEVICE", "Windows ne retrouve plus le disque de démarrage."),
    0x7E: ("SYSTEM_THREAD_EXCEPTION_NOT_HANDLED", "Pilote fautif : mettez à jour les pilotes."),
    0x9F: ("DRIVER_POWER_STATE_FAILURE", "Pilote et gestion de l'énergie : mettez à jour pilotes et BIOS, "
                                          "désactivez le démarrage rapide."),
    0xC2: ("BAD_POOL_CALLER", "Pilote fautif : mettez à jour les pilotes."),
    0xD1: ("DRIVER_IRQL_NOT_LESS_OR_EQUAL", "Pilote fautif (souvent réseau ou graphique)."),
    0xEF: ("CRITICAL_PROCESS_DIED", "Fichiers système abîmés : lancez DISM + SFC (onglet Tweaks, Outils)."),
    0xF4: ("CRITICAL_OBJECT_TERMINATION", "Disque ou fichiers système : chkdsk puis SFC."),
    0x116: ("VIDEO_TDR_FAILURE", "Pilote graphique : réinstallez-le proprement et surveillez la température."),
    0x119: ("VIDEO_SCHEDULER_INTERNAL_ERROR", "Pilote graphique."),
    0x124: ("WHEA_UNCORRECTABLE_ERROR", "Erreur matérielle : processeur, RAM, alimentation ou surchauffe."),
    0x133: ("DPC_WATCHDOG_VIOLATION", "Pilote bloqué : mettez à jour pilotes de stockage/SSD et BIOS."),
    0x139: ("KERNEL_SECURITY_CHECK_FAILURE", "Pilote ou RAM : mettez à jour les pilotes et testez la RAM."),
    0x13A: ("KERNEL_MODE_HEAP_CORRUPTION", "Pilote fautif : mettez à jour les pilotes."),
}
KIND_LABEL = {"bsod": "Écran bleu", "unexpected": "Arrêt inattendu", "gpu": "Pilote graphique relancé",
              "disk": "Erreur de disque", "hardware": "Erreur matérielle", "service": "Service planté",
              "app": "Application plantée", "hang": "Application bloquée"}
KIND_TIP = {
    "unexpected": "Le PC s'est éteint sans arrêt propre. Si cela se répète : alimentation, température, pilotes.",
    "gpu": "Le pilote graphique a cessé de répondre puis a été relancé : pilote GPU ou surchauffe.",
    "disk": "Vérifiez l'état du disque (SMART) et ses câbles, puis lancez chkdsk.",
    "hardware": "Erreur signalée par le matériel (processeur, RAM, bus) : souvent sans gravité si isolée.",
    "service": "Un service Windows s'est arrêté seul.",
    "app": "", "hang": "Le programme a cessé de répondre.", "bsod": "",
}
EVENT_SCRIPT = r"""
$since = (Get-Date).AddDays(-{days})
$q = @(
 @{k='unexpected'; f=@{LogName='System'; ProviderName='Microsoft-Windows-Kernel-Power'; Id=41}},
 @{k='bsod'; f=@{LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'; Id=1001}},
 @{k='unexpected2'; f=@{LogName='System'; ProviderName='EventLog'; Id=6008}},
 @{k='gpu'; f=@{LogName='System'; ProviderName='Display'; Id=4101}},
 @{k='disk'; f=@{LogName='System'; ProviderName='disk'; Id=7,11,15,51,153}},
 @{k='disk'; f=@{LogName='System'; ProviderName='Ntfs'; Id=55,140}},
 @{k='hardware'; f=@{LogName='System'; ProviderName='Microsoft-Windows-WHEA-Logger'}},
 @{k='service'; f=@{LogName='System'; ProviderName='Service Control Manager'; Id=7031,7034}},
 @{k='app'; f=@{LogName='Application'; ProviderName='Application Error'; Id=1000}},
 @{k='hang'; f=@{LogName='Application'; ProviderName='Application Hang'; Id=1002}}
)
$r = foreach ($x in $q) {
  $x.f.StartTime = $since
  try {
    Get-WinEvent -FilterHashtable $x.f -MaxEvents 300 -ErrorAction Stop | ForEach-Object {
      [pscustomobject]@{k=$x.k; t=$_.TimeCreated.ToString('s'); id=$_.Id;
        p0=$(if ($_.Properties.Count -gt 0) { "$($_.Properties[0].Value)" });
        p3=$(if ($_.Properties.Count -gt 3) { "$($_.Properties[3].Value)" })}
    }
  } catch { }
}
@($r) | ConvertTo-Json -Compress
"""
SMART_SCRIPT = r"""Get-PhysicalDisk | ForEach-Object { $c = $_ | Get-StorageReliabilityCounter; [pscustomobject]@{name=[string]$_.FriendlyName; media=[string]$_.MediaType; health=[string]$_.HealthStatus; size=[int64]$_.Size; temp=$c.Temperature; wear=$c.Wear; hours=$c.PowerOnHours} } | ConvertTo-Json -Compress"""
HEALTH_FR = {"Healthy": "Bonne", "Warning": "À surveiller", "Unhealthy": "Mauvaise"}
_SEV = {"ok": 0, "warn": 1, "bad": 2}


def _worse(a, b):
    return a if _SEV[a] >= _SEV[b] else b


def bugcheck_info(text):
    m = re.search(r"0x([0-9a-fA-F]+)", text or "")
    if not m:
        return None, ""
    code = int(m.group(1), 16)
    return BUGCHECKS.get(code, ("code 0x%X" % code, "Recherchez ce code d'arrêt sur le site de Microsoft "
                                                      "pour identifier la cause."))


def scan_events(days=30):
    return _ps_json(EVENT_SCRIPT.replace("{days}", str(int(days))), 240)


def stability_verdict(counts):
    crit = (counts.get("bsod", 0) * 3 + counts.get("hardware", 0) * 3 + counts.get("disk", 0) * 3 +
            counts.get("unexpected", 0) * 2 + counts.get("gpu", 0))
    if crit == 0:
        return ("Bonne", "ok") if counts.get("app", 0) < 15 else ("À surveiller", "warn")
    return ("À surveiller", "warn") if crit < 6 else ("Problématique", "bad")


def _parse_time(t):
    try:
        return datetime.datetime.fromisoformat(t)
    except (TypeError, ValueError):
        return None


def summarize_events(events):
    items = []
    for e in events:
        if not isinstance(e, dict):
            continue
        k = "unexpected" if e.get("k") == "unexpected2" else e.get("k")
        t = _parse_time(e.get("t"))
        if k in KIND_LABEL and t is not None:
            items.append(dict(k=k, t=t, p0=e.get("p0") or "", p3=e.get("p3") or ""))
    items.sort(key=lambda x: x["t"])
    bsods = [x["t"] for x in items if x["k"] == "bsod"]
    kept, last_unexp = [], None
    for x in items:
        if x["k"] == "unexpected":
            if any(abs((x["t"] - b).total_seconds()) <= 900 for b in bsods):
                continue
            if last_unexp and (x["t"] - last_unexp).total_seconds() <= 600:
                continue
            last_unexp = x["t"]
        kept.append(x)
    counts = Counter(x["k"] for x in kept)
    apps, svcs, rows = Counter(), Counter(), []
    for x in reversed(kept):
        k, detail, tip = x["k"], x["p0"], KIND_TIP.get(x["k"], "")
        if k == "bsod":
            name, tip2 = bugcheck_info(x["p0"])
            detail, tip = (name or "code inconnu"), (tip2 or tip)
        elif k == "app":
            apps[x["p0"]] += 1
            if x["p3"] and x["p3"].lower() != x["p0"].lower():
                detail = x["p0"] + " (module : " + x["p3"] + ")"
        elif k == "service":
            svcs[x["p0"]] += 1
        rows.append(dict(time=x["t"].strftime("%d/%m %H:%M"), kind=k, label=KIND_LABEL[k], detail=detail, tip=tip))
    return dict(rows=rows, counts=dict(counts), apps=apps.most_common(5), services=svcs.most_common(5),
                verdict=stability_verdict(counts))


def disk_report():
    out = []
    for p in psutil.disk_partitions(all=False):
        if "fixed" not in (p.opts or "").lower():
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        free_pct = u.free / u.total * 100 if u.total else 100
        sev = "bad" if (free_pct < 10 or u.free < 10 * 1024 ** 3) else ("warn" if free_pct < 20 else "ok")
        out.append(dict(mount=p.mountpoint, total=u.total, free=u.free, free_pct=free_pct, sev=sev))
    return out


def smart_report():
    out = []
    for r in _ps_json(SMART_SCRIPT, 90):
        health = r.get("health") or ""
        sev, issues = "ok", []
        if health == "Unhealthy":
            sev = "bad"
            issues.append("santé : Mauvaise")
        elif health == "Warning":
            sev = "warn"
            issues.append("santé : À surveiller")
        wear, temp = r.get("wear"), r.get("temp")
        if isinstance(wear, (int, float)) and wear >= 80:
            sev = _worse(sev, "bad" if wear >= 95 else "warn")
            issues.append(f"usure : {wear} %")
        if isinstance(temp, (int, float)) and temp >= 70:
            sev = _worse(sev, "warn")
            issues.append(f"température : {temp} °C")
        out.append(dict(name=(r.get("name") or "Disque").strip(), media=r.get("media") or "?",
                        health=HEALTH_FR.get(health, health or "?"), size=r.get("size") or 0, temp=temp,
                        wear=wear, hours=r.get("hours"), sev=sev, issues=issues))
    return out


# ---- nettoyage ------------------------------------------------------------------------
def _win(*p):
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), *p)


def _pd(*p):
    return os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), *p)


def _la(*p):
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), *p)


def _browser_cache_dirs():
    la, ra = os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", "")
    roots = [os.path.join(la, r"Google\Chrome\User Data"), os.path.join(la, r"Microsoft\Edge\User Data"),
             os.path.join(la, r"BraveSoftware\Brave-Browser\User Data"), os.path.join(la, r"Vivaldi\User Data"),
             os.path.join(ra, r"Opera Software\Opera Stable"), os.path.join(ra, r"Opera Software\Opera GX Stable"),
             os.path.join(la, r"Opera Software\Opera Stable"), os.path.join(la, r"Opera Software\Opera GX Stable")]
    names = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")
    dirs = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        bases = [root]
        try:
            bases += [os.path.join(root, d) for d in os.listdir(root) if d == "Default" or d.startswith("Profile ")]
        except OSError:
            pass
        for b in bases:
            for n in names:
                d = os.path.join(b, n)
                if os.path.isdir(d):
                    dirs.append(d)
    ff = os.path.join(la, r"Mozilla\Firefox\Profiles")
    if os.path.isdir(ff):
        for d in os.listdir(ff):
            c = os.path.join(ff, d, "cache2")
            if os.path.isdir(c):
                dirs.append(c)
    return dirs


CLEAN_ITEMS = [
    dict(id="temp_user", name="Fichiers temporaires (votre session)", risk="safe", default=True, min_age=3600,
         desc="Fichiers laissés par les programmes dans votre dossier temporaire. Seuls ceux de plus d'une "
              "heure sont supprimés.",
         dirs=lambda: [os.environ.get("TEMP")]),
    dict(id="temp_win", name="Fichiers temporaires de Windows", risk="safe", default=True, min_age=3600,
         desc="Même chose pour le dossier temporaire du système.", dirs=lambda: [_win("Temp")]),
    dict(id="wu", name="Cache de Windows Update", risk="safe", default=True, min_age=0, stop=("wuauserv", "bits"),
         desc="Fichiers de mises à jour déjà téléchargés. Windows les retélécharge si nécessaire.",
         dirs=lambda: [_win("SoftwareDistribution", "Download")]),
    dict(id="do", name="Cache de livraison des mises à jour", risk="safe", default=True, min_age=0,
         desc="Copies de mises à jour gardées pour les partager avec d'autres PC.",
         dirs=lambda: [_win("ServiceProfiles", "NetworkService", "AppData", "Local", "Microsoft", "Windows",
                            "DeliveryOptimization", "Cache")]),
    dict(id="thumbs", name="Miniatures de l'Explorateur", risk="safe", default=True, min_age=0,
         pattern="thumbcache_*.db",
         desc="Aperçus d'images et de vidéos : Windows les recrée automatiquement.",
         dirs=lambda: [_la("Microsoft", "Windows", "Explorer")]),
    dict(id="browsers", name="Caches des navigateurs", risk="safe", default=True, min_age=0,
         desc="Images et fichiers de sites gardés en cache. Mots de passe, historique et sessions ne sont pas "
              "touchés. Fermez le navigateur pour tout nettoyer ; les sites se chargent un peu plus lentement la "
              "première fois.",
         dirs=_browser_cache_dirs),
    dict(id="wer", name="Rapports d'erreurs Windows", risk="safe", default=True, min_age=0,
         desc="Rapports de plantage déjà générés.",
         dirs=lambda: [_pd("Microsoft", "Windows", "WER", "ReportArchive"),
                       _pd("Microsoft", "Windows", "WER", "ReportQueue")]),
    dict(id="recycle", name="Corbeille", risk="mod", default=False, special="recycle",
         desc="Fichiers supprimés mais pas encore effacés définitivement. Vérifiez qu'elle ne contient rien "
              "d'utile : le vidage est irréversible."),
    dict(id="shaders", name="Caches graphiques des jeux (shaders)", risk="mod", default=False, min_age=0,
         desc="Les jeux les recréent : léger ralentissement au prochain lancement de chaque jeu.",
         dirs=lambda: [_la("D3DSCache"), _la("NVIDIA", "DXCache"), _la("NVIDIA", "GLCache"), _la("AMD", "DxCache")]),
    dict(id="dumps", name="Rapports de plantage (écrans bleus)", risk="mod", default=False, min_age=0,
         desc="Fichiers utiles pour diagnostiquer un écran bleu. Gardez-les tant que vous avez des plantages.",
         dirs=lambda: [_win("Minidump")], files=lambda: [_win("MEMORY.DMP")]),
]


ADMIN_CLEAN_IDS = {"temp_win", "wu", "do", "wer", "dumps"}


class _RBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("size", ctypes.c_longlong), ("items", ctypes.c_longlong)]


def recycle_size():
    info = _RBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        return 0
    return info.size


def recycle_empty():
    n = recycle_size()
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
    return n


def dir_size(path, min_age=0, pattern=None):
    total, now = 0, time.time()
    for root, _d, files in os.walk(path):
        for f in files:
            if pattern and not fnmatch.fnmatch(f, pattern):
                continue
            try:
                st = os.lstat(os.path.join(root, f))
                if min_age and now - st.st_mtime < min_age:
                    continue
                total += st.st_size
            except OSError:
                pass
    return total


def purge_dir(path, min_age=0, pattern=None):
    freed, now = 0, time.time()
    for root, subdirs, files in os.walk(path, topdown=False):
        for f in files:
            if pattern and not fnmatch.fnmatch(f, pattern):
                continue
            fp = os.path.join(root, f)
            try:
                st = os.lstat(fp)
                if min_age and now - st.st_mtime < min_age:
                    continue
                try:
                    os.remove(fp)
                except PermissionError:
                    os.chmod(fp, stat.S_IWRITE)
                    os.remove(fp)
                freed += st.st_size
            except OSError:
                pass
        if not pattern:
            for sd in subdirs:
                try:
                    os.rmdir(os.path.join(root, sd))
                except OSError:
                    pass
    return freed


def _item_dirs(item):
    return [d for d in (item["dirs"]() if "dirs" in item else []) if d and os.path.isdir(d)]


def scan_item(item):
    if item.get("special") == "recycle":
        return recycle_size()
    total = sum(dir_size(d, item.get("min_age", 0), item.get("pattern")) for d in _item_dirs(item))
    for f in (item["files"]() if "files" in item else []):
        try:
            total += os.path.getsize(f)
        except OSError:
            pass
    return total


def scan_all_cleanup():
    out = {}
    for item in CLEAN_ITEMS:
        try:
            out[item["id"]] = scan_item(item)
        except Exception:
            out[item["id"]] = 0
    return out


def _svc_running(name):
    try:
        return psutil.win_service_get(name).status() == "running"
    except Exception:
        return False


def clean_item(item):
    if item.get("special") == "recycle":
        return recycle_empty()
    stops = [s for s in item.get("stop", ()) if _svc_running(s)]
    for s in stops:
        svc_stop(s)
    if stops:
        time.sleep(3)
    freed = 0
    try:
        for d in _item_dirs(item):
            freed += purge_dir(d, item.get("min_age", 0), item.get("pattern"))
        for f in (item["files"]() if "files" in item else []):
            try:
                size = os.path.getsize(f)
                os.remove(f)
                freed += size
            except OSError:
                pass
    finally:
        for s in stops:
            svc_start(s)
    return freed


# ---- historique de la RAM ---------------------------------------------------------------
HIST_PATH = os.path.join(os.environ.get("APPDATA", "."), "RamOptimizer", "history.json")
HIST_HOURS = 12


def hist_prune(hist, now=None, hours=HIST_HOURS):
    cut = (now or time.time()) - hours * 3600
    return [h for h in hist if h[0] >= cut]


def hist_load():
    try:
        with open(HIST_PATH, encoding="utf-8") as f:
            data = json.load(f)
        good = []
        for h in data:
            if isinstance(h, list) and len(h) >= 3 and all(isinstance(x, (int, float)) for x in h[:3]):
                good.append((h + ["", 0])[:5] if len(h) < 5 else h[:5])
        return hist_prune(good)
    except Exception:
        return []


def hist_save(hist):
    try:
        os.makedirs(os.path.dirname(HIST_PATH), exist_ok=True)
        with open(HIST_PATH, "w", encoding="utf-8") as f:
            json.dump(hist, f)
    except OSError:
        pass


def top_peaks(hist, since, n=5, gap=900):
    out = []
    for h in sorted((h for h in hist if h[0] >= since), key=lambda h: -h[1]):
        if all(abs(h[0] - o[0]) >= gap for o in out):
            out.append(h)
        if len(out) >= n:
            break
    return out


# ---- assistant d'analyse -------------------------------------------------------------------
BROWSERS = {"opera.exe": "Opera / Opera GX", "chrome.exe": "Chrome", "msedge.exe": "Edge",
            "firefox.exe": "Firefox", "brave.exe": "Brave", "vivaldi.exe": "Vivaldi"}
BROWSER_TIPS = {
    "opera.exe": "Dans Opera GX, ouvrez GX Control et activez le « Limiteur de RAM » ainsi que « Hot Tabs Killer ». "
                 "Fermez aussi les onglets que vous n'utilisez plus.",
    "chrome.exe": "Activez « Économiseur de mémoire » (Paramètres > Performances) et fermez les onglets inutiles.",
    "msedge.exe": "Activez « Onglets en veille » (Paramètres > Système et performances) et fermez les onglets inutiles.",
    "firefox.exe": "Fermez les onglets inutiles ; Firefox décharge automatiquement les onglets anciens quand la RAM manque.",
    "brave.exe": "Fermez les onglets inutiles et désactivez les extensions que vous n'utilisez pas.",
    "vivaldi.exe": "Fermez les onglets inutiles ou utilisez « Mettre les onglets en veille ».",
}


def gather_context(profile, svc_orig, removed_apps, with_events=True):
    ctx = {}
    try:
        vm = psutil.virtual_memory()
        ctx["ram"] = dict(total=vm.total, used=vm.used, avail=vm.available, pct=vm.percent)
    except Exception:
        pass
    try:
        groups = snapshot()
        ctx["groups"] = {n: g["rss"] for n, g in groups.items()}
        ctx["counts"] = {n: len(g["pids"]) for n, g in groups.items()}
        ctx["total_procs"] = sum(len(g["pids"]) for g in groups.values())
    except Exception:
        pass
    for key, fn in (("startup", lambda: collect_startup(svc_orig, profile)), ("apps", list_apps),
                    ("cleanup", scan_all_cleanup), ("disks", disk_report), ("smart", smart_report)):
        try:
            ctx[key] = fn()
        except Exception:
            pass
    try:
        ctx["tweaks"] = [t.name for t in build_tweaks()
                         if t.visible(profile) and t.is_rec(profile) and t.state() is False]
        ctx["cpu_tweaks"] = [t.name for t in build_cpu_tweaks()
                             if t.visible(profile) and t.is_rec(profile) and t.state() is False]
    except Exception:
        pass
    try:
        ctx["uptime"] = time.time() - psutil.boot_time()
    except Exception:
        pass
    if with_events:
        try:
            ctx["events"] = summarize_events(scan_events(30))
        except Exception:
            pass
    return ctx


def build_recommendations(ctx, profile="dev"):
    recs = []
    GB = 1024 ** 3

    def add(sev, impact, title, detail, action=None, size=0):
        recs.append(dict(sev=sev, impact=impact, title=title, detail=detail, action=action, size=size))

    ev = ctx.get("events")
    if ev:
        label, level = ev["verdict"]
        c = ev["counts"]
        parts = []
        for k, sing, plur in (("bsod", "écran bleu", "écrans bleus"), ("unexpected", "arrêt inattendu", "arrêts inattendus"),
                              ("gpu", "plantage du pilote graphique", "plantages du pilote graphique"),
                              ("disk", "erreur de disque", "erreurs de disque"),
                              ("hardware", "erreur matérielle", "erreurs matérielles"),
                              ("app", "plantage d'application", "plantages d'applications")):
            n = c.get(k, 0)
            if n:
                parts.append(f"{n} {sing if n == 1 else plur}")
        if level == "ok" and not parts:
            add("info", "Stabilité", "Aucun plantage détecté ces 30 derniers jours", "Votre système paraît stable.")
        elif level == "ok":
            add("info", "Stabilité", "Quelques plantages d'applications ces 30 derniers jours",
                ", ".join(parts) + ". Rien d'alarmant.", "tab:diag")
        else:
            add("crit" if level == "bad" else "warn", "Stabilité", f"Stabilité : {label.lower()} (" + ", ".join(parts) + ")",
                "Ouvrez l'onglet Diagnostic pour voir les dates et les causes probables.", "tab:diag", size=10 ** 13)

    for s in ctx.get("smart") or []:
        if s["sev"] != "ok":
            add("crit" if s["sev"] == "bad" else "warn", "Santé du disque", f"Disque « {s['name']} » : " + ", ".join(s["issues"]),
                "Sauvegardez vos données importantes sans attendre, puis consultez l'onglet Diagnostic.",
                "tab:diag", size=10 ** 13 - 1)
    for d in ctx.get("disks") or []:
        if d["sev"] != "ok":
            add("warn", f"{fmt(d['free'])} libres", f"Le disque {d['mount']} est presque plein",
                "Windows a besoin d'au moins 10 à 15 % d'espace libre pour rester fluide et installer ses mises à jour. "
                "Commencez par le nettoyage.", "tab:cleanup", size=10 ** 12)

    ram = ctx.get("ram")
    if ram and ram["pct"] >= 85:
        add("warn", f"{ram['pct']:.0f} % utilisée", "La mémoire est presque saturée",
            "Windows doit alors utiliser le disque comme mémoire, ce qui ralentit tout. Libérez la RAM maintenant, "
            "puis fermez ce qui est le plus lourd (voir plus bas).", "free", size=10 ** 11)
    elif ram and ram["pct"] >= 70:
        add("info", f"{ram['pct']:.0f} % utilisée", "La mémoire est bien remplie",
            "Rien d'urgent, mais lancer une application lourde pourrait la saturer.", "free", size=10 ** 10)

    n_procs = ctx.get("total_procs", 0)
    cpu_tw = ctx.get("cpu_tweaks") or []
    if n_procs >= 140 or cpu_tw:
        add("info", f"{n_procs} processus actifs" if n_procs else "CPU & Processus",
            f"{len(cpu_tw)} réglage(s) CPU / réduction de processus disponible(s)",
            "Regroupez les services Windows (svchost.exe) et désactivez les tâches planifiées en arrière-plan "
            "dans l'onglet Processus & CPU (persiste après redémarrage).", "tab:cpu", size=10 ** 7)

    groups, counts = ctx.get("groups") or {}, ctx.get("counts") or {}
    low = {n.lower(): v for n, v in groups.items()}
    lowc = {n.lower(): v for n, v in counts.items()}
    for exe, label in BROWSERS.items():
        v = low.get(exe, 0)
        if v >= 1.2 * GB:
            n = lowc.get(exe)
            add("warn" if v >= 2 * GB else "info", f"{fmt(v)} utilisés",
                f"{label} utilise {fmt(v)}" + (f" ({n} processus)" if n else ""), BROWSER_TIPS[exe], size=v)
    skip = set(PROTECTED) | set(BROWSERS) | {"vmmem", "vmmemwsl"}
    if profile == "dev":
        skip |= set(DEV_DEFAULT)
    heavy = sorted(((n, v) for n, v in low.items() if n not in skip and v >= 800 * 1024 ** 2), key=lambda x: -x[1])[:3]
    for n, v in heavy:
        add("info", f"{fmt(v)} utilisés", f"{n} utilise {fmt(v)}",
            "Si vous ne vous en servez pas en ce moment, fermez-le pour récupérer cette mémoire.", size=v)
    if profile == "dev":
        v = max(low.get("vmmem", 0), low.get("vmmemwsl", 0))
        if v >= 2 * GB:
            add("warn", f"{fmt(v)} utilisés", f"WSL2 / Docker utilise {fmt(v)}",
                "Plafonnez sa mémoire avec le bouton « Config WSL2 / Docker » de l'onglet Mémoire.", "tab:mem", size=v)

    opt = [e for e in ctx.get("startup") or [] if e["enabled"] and e["hint"] == "Optionnel"]
    if opt:
        total = sum(e["ram"] for e in opt)
        names = ", ".join(e["name"] for e in opt[:5]) + ("…" if len(opt) > 5 else "")
        add("info", f"≈ {fmt(total)} récupérables" if total else f"{len(opt)} éléments",
            f"{len(opt)} application(s) de démarrage optionnelle(s)",
            "Elles se lancent à chaque démarrage et restent en mémoire : " + names + ".", "tab:startup", size=total)
    pending = ctx.get("tweaks") or []
    if pending:
        add("info", "RAM, vie privée, stabilité", f"{len(pending)} réglage(s) recommandé(s) pas encore appliqué(s)",
            "Par exemple : " + ", ".join(pending[:4]) + ("…" if len(pending) > 4 else "") + ".", "tab:tweaks", size=10 ** 6)
    safe_apps = [a for a in ctx.get("apps") or [] if a["risk"] == "safe"]
    if safe_apps:
        add("info", f"{len(safe_apps)} applications", "Applications préinstallées inutiles",
            ", ".join(a["friendly"] for a in safe_apps[:6]) + ("…" if len(safe_apps) > 6 else "") +
            ". Réinstallables à tout moment depuis le Microsoft Store.", "tab:apps", size=10 ** 5)
    cl = ctx.get("cleanup")
    if cl:
        total = sum(cl.get(i["id"], 0) for i in CLEAN_ITEMS if i["default"])
        if total >= 300 * 1024 ** 2:
            add("info", f"{fmt(total)} récupérables", "Fichiers inutiles à nettoyer",
                "Fichiers temporaires, caches de navigateurs et de Windows Update.", "tab:cleanup", size=total)
    up = ctx.get("uptime")
    if up and up >= 7 * 86400:
        add("info", f"{int(up // 86400)} jours", "Votre PC n'a pas été redémarré depuis longtemps",
            "Un redémarrage libère la mémoire accumulée. Choisissez « Redémarrer » : « Arrêter » ne remet pas "
            "tout à zéro tant que le démarrage rapide est actif.", size=10 ** 4)

    order = {"crit": 0, "warn": 1, "info": 2}
    recs.sort(key=lambda r: (order[r["sev"]], -r["size"]))
    if not recs:
        add("info", "", "Rien d'urgent", "Votre PC est en bonne forme.")
    return recs


# ---- vérification du disque exécutée par l'application (sortie visible) ---------------------
OEM = "oem"
DENIED_MARKERS = ("accès refusé", "acces refuse", "access is denied", "privilèges suffisants",
                  "sufficient privileges", "accès est refusé")
CHKDSK_CODES = {0: ("ok", "Aucune erreur détectée."),
                1: ("ok", "Des erreurs ont été trouvées et corrigées."),
                2: ("warn", "Nettoyage effectué ; des erreurs peuvent subsister : utilisez « Réparer »."),
                3: ("bad", "Vérification impossible ou erreurs non corrigées.")}
DENIED_HELP = ("Windows refuse de lancer ou d'utiliser l'outil, même avec les droits administrateur. Pistes :\n"
               "• mettez en pause quelques minutes l'antivirus ou l'anti-triche tiers, puis réessayez ;\n"
               "• vérifiez Sécurité Windows > Protection contre les virus > Gérer les paramètres ;\n"
               "• lancez DISM + SFC (onglet Tweaks > Outils) : ils réparent un chkdsk.exe modifié ;\n"
               "• si le PC est géré par une entreprise ou a été « durci » par un script, une stratégie "
               "(AppLocker, restrictions logicielles) peut interdire l'outil.")


def looks_denied(text):
    low = (text or "").lower()
    return any(m in low for m in DENIED_MARKERS)


def stream_command(cmd, on_text, stdin_text=None, encoding=None, cwd=None):
    enc = encoding or OEM
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin_text else None, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, creationflags=_NOWIN, cwd=cwd)
    if stdin_text:
        try:
            p.stdin.write(stdin_text.encode(enc, "replace"))
            p.stdin.close()
        except OSError:
            pass
    dec = codecs.getincrementaldecoder(enc)(errors="replace")
    while True:
        chunk = p.stdout.read1(512) if hasattr(p.stdout, "read1") else p.stdout.read(512)
        if not chunk:
            break
        txt = dec.decode(chunk)
        if txt:
            on_text(txt)
    tail = dec.decode(b"", final=True)
    if tail:
        on_text(tail)
    return p.wait()


def _repair_volume_verdict(code, text):
    low = (text or "").lower()
    if looks_denied(text) or "not recognized" in low or "n'est pas reconnu" in low:
        return None
    if "noerrorsfound" in low:
        return "ok", "Aucune erreur détectée (via Repair-Volume)."
    if "error" in low:
        return "warn", "Des erreurs ont été signalées : utilisez « Réparer »."
    if code == 0 and low.strip():
        return "warn", "Résultat de Repair-Volume : " + text.strip()[:120]
    return None


BLOCK_PS = r"""
$ErrorActionPreference = 'Stop'
$exe = Join-Path $env:SystemRoot 'System32\{exe}'
$o = [ordered]@{}
$o.exists = Test-Path $exe
try { $o.signature = [string](Get-AuthenticodeSignature $exe).Status } catch { $o.signature = '' }
try { $o.acl = (icacls $exe | Out-String) } catch { $o.acl = '' }
try { $o.ifeo = [string](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\{exe}').Debugger } catch { $o.ifeo = '' }
$o.srp = [bool]((Test-Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Safer\CodeIdentifiers\0\Paths') -or (Test-Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Safer\CodeIdentifiers\131072\Paths'))
$o.applocker = [bool](Test-Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\SrpV2')
try { $mp = Get-MpPreference; $o.cfa = [int]$mp.EnableControlledFolderAccess; $o.asr = @($mp.AttackSurfaceReductionRules_Ids).Count } catch { $o.cfa = -1; $o.asr = -1 }
try { $o.av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { [string]$_.displayName }) } catch { $o.av = @() }
try { $o.blocks = @(Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Windows Defender/Operational'; Id=1121,1123,1124; StartTime=(Get-Date).AddDays(-14)} -MaxEvents 200 | Where-Object { $_.Message -match '{exe}' } | Select-Object -First 3 | ForEach-Object { $_.TimeCreated.ToString('s') }) } catch { $o.blocks = @() }
$tools = [ordered]@{}
foreach ($t in '{exe}','fsutil.exe','sfc.exe','dism.exe') {
  try { $null = & (Join-Path $env:SystemRoot "System32\$t") '/?'; $tools[$t] = 'ok' } catch { $tools[$t] = [string]$_.Exception.Message }
}
$o.tools = $tools
$o | ConvertTo-Json -Compress -Depth 4
"""


def diagnose_tool_block(exe="chkdsk.exe"):
    rows = _ps_json(BLOCK_PS.replace("{exe}", exe), 90)
    return rows[0] if rows else {}


def _tool_blocked(msg):
    low = str(msg).lower()
    return msg != "ok" and (looks_denied(msg) or "pas pu s" in low or "could not be run" in low or "blocked" in low)


def interpret_block(info, exe="chkdsk.exe"):
    if not info:
        return [("warn", "Le diagnostic n'a pas pu s'exécuter (PowerShell indisponible ou lui aussi bloqué).")]
    out = []
    if info.get("exists") is False:
        out.append(("bad", f"{exe} est introuvable dans System32 : fichier supprimé ou renommé. Lancez DISM + SFC."))
    sig = info.get("signature") or ""
    if sig and sig != "Valid":
        out.append(("bad", f"La signature de {exe} n'est pas valide ({sig}) : fichier modifié ou corrompu."))
    deny = [ln.strip() for ln in (info.get("acl") or "").splitlines() if re.search(r"\(DENY\)", ln, re.I)]
    if deny:
        out.append(("bad", "Les permissions du fichier contiennent un refus explicite : " + deny[0]))
    if info.get("ifeo"):
        out.append(("bad", "Une redirection de démarrage (Image File Execution Options) est définie : " + info["ifeo"]))
    if info.get("srp") or info.get("applocker"):
        out.append(("bad", "Une stratégie de restriction logicielle ou AppLocker est configurée sur ce PC : "
                           "cause très probable."))
    blocks = info.get("blocks") or []
    if blocks:
        out.append(("bad", f"Windows Defender a bloqué {exe} récemment ({len(blocks)} événement(s), dernier : {blocks[0]})."))
    asr = info.get("asr")
    if isinstance(asr, int) and asr > 0:
        out.append(("warn", f"{asr} règle(s) de réduction de la surface d'attaque (ASR) de Defender sont actives."))
    if info.get("cfa") == 1:
        out.append(("warn", "L'accès contrôlé aux dossiers de Defender est activé."))
    av = info.get("av") or []
    av = [av] if isinstance(av, str) else av
    third = [a for a in av if "defender" not in a.lower()]
    if third:
        out.append(("warn", "Logiciel(s) de sécurité tiers détecté(s) : " + ", ".join(third) +
                            ". Ils peuvent bloquer des outils système : mettez-les en pause pour tester."))
    tools = info.get("tools") or {}
    blocked = sorted(t for t, v in tools.items() if _tool_blocked(v))
    if len(blocked) >= 2:
        out.append(("bad", "Plusieurs outils système sont bloqués (" + ", ".join(blocked) +
                           ") : c'est une restriction globale (sécurité ou stratégie), pas un fichier abîmé."))
    elif blocked == [exe]:
        out.append(("warn", f"Seul {exe} est bloqué ; les autres outils système démarrent : blocage ciblé sur ce fichier."))
    elif tools and exe in tools and not blocked:
        out.append(("info", f"{exe} démarre pour ce test : le refus vient peut-être du contexte de lancement."))
    if not any(lvl in ("bad", "warn") for lvl, _t in out):
        out.append(("info", "Aucune cause évidente trouvée : le blocage vient probablement d'un pilote de sécurité "
                            "(antivirus, anti-triche) ou d'une stratégie qui ne laisse pas de trace visible."))
    return out


def format_block_report(findings, exe="chkdsk.exe"):
    sym = {"bad": "✖", "warn": "⚠", "info": "•"}
    return f"Diagnostic du blocage de {exe} :\n" + "\n".join(f"  {sym[lvl]} {txt}" for lvl, txt in findings)


def run_disk_check(drive, on_text, fix=False):
    cwd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    buf = []

    def collect(t):
        buf.append(t)
        on_text(t)

    def blocked_report():
        try:
            on_text("\n\nRecherche de la cause du blocage…\n\n")
            on_text(format_block_report(interpret_block(diagnose_tool_block("chkdsk.exe"))) + "\n")
        except Exception as ex:
            on_text(f"(diagnostic impossible : {ex})\n")

    args = ["chkdsk", drive, "/f"] if fix else ["chkdsk", drive, "/scan"]
    on_text("> " + " ".join(args) + "\n\n")
    try:
        code = stream_command(args, collect, stdin_text="O\nY\n" if fix else None, cwd=cwd)
        started = True
    except OSError as ex:
        code, started = None, False
        collect(f"Impossible de lancer chkdsk : {ex}\n")
    denied = (not started) or looks_denied("".join(buf))
    if fix:
        if denied:
            blocked_report()
            return "bad", "Accès refusé par Windows."
        return "ok", "Si une réparation au redémarrage est annoncée ci-dessus, elle aura lieu au prochain démarrage."
    if not denied:
        return CHKDSK_CODES.get(code, ("warn", f"chkdsk s'est terminé avec le code {code} : lisez le détail."))
    letter = drive.rstrip(":\\/")[:1]
    on_text(f"\n\nchkdsk est bloqué. Essai avec l'outil PowerShell équivalent…\n\n> Repair-Volume -DriveLetter {letter} -Scan\n\n")
    buf2 = []

    def collect2(t):
        buf2.append(t)
        on_text(t)

    try:
        code2 = stream_command(["powershell", "-NoProfile", "-Command", f"Repair-Volume -DriveLetter {letter} -Scan"],
                               collect2, cwd=cwd)
    except OSError as ex:
        code2 = None
        collect2(f"Impossible de lancer PowerShell : {ex}\n")
    verdict = _repair_volume_verdict(code2, "".join(buf2))
    if verdict:
        return verdict
    blocked_report()
    return "bad", "Accès refusé par Windows."
# ---- minimum de processus ---------------------------------------------------
MIN_TWEAK_IDS = ("svchost_merge", "bgapps", "widgets", "copilot_off", "gamedvr", "svcmisc", "wer", "edge",
                 "chrome_bg", "sysmain", "wsearch", "telemetry", "dps_off", "maint_off", "svc_fax", "svc_tapi",
                 "svc_remote_reg", "svc_wpc", "svc_smartcard", "svc_xbox", "svc_biometric", "svc_pcasvc",
                 "spooler")
MIN_NEVER_KILL = CRITICAL_EXES | {"rundll32.exe", "wscript.exe", "cscript.exe", "msiexec.exe"}


def collect_min_items(svc_orig, profile="dev"):
    """Tout ce qui peut être désactivé durablement pour réduire le nombre de processus."""
    items = []
    seen = set()
    for t in build_cpu_tweaks() + build_tweaks():
        if t.id not in MIN_TWEAK_IDS or t.id in seen or not t.visible(profile):
            continue
        seen.add(t.id)
        st = t.state()
        if st is None:
            continue
        # carte à puce exclue du conseil : lecteurs de carte Vitale, badges
        advised = t.risk == "safe" and bool(t.rec) and t.id != "svc_smartcard"
        items.append(dict(src="tweak", obj=t, name=t.name, type="Windows", off=st,
                          advised=advised, info=t.lose))
    for e in collect_startup(svc_orig, profile):
        items.append(dict(src="startup", obj=e, name=e["name"], type=e["type"], off=not e["enabled"],
                          advised=e["hint"] == "Optionnel", info=e["cmd"]))
    for t in collect_bg_tasks():
        items.append(dict(src="task", obj=t, name=t["name"], type="Tâche planifiée", off=not t["enabled"],
                          advised=t["hint"] == "Optionnel", info=t["desc"]))
    items.sort(key=lambda x: (x["off"], not x["advised"], x["type"], x["name"].lower()))
    return items


def set_min_item(item, disable, svc_orig):
    """Écrit le changement dans Windows : il reste après redémarrage, sans l'application."""
    o = item["obj"]
    if item["src"] == "tweak":
        (o.apply if disable else o.revert)()
    elif item["src"] == "task":
        set_bg_task(o["full"], not disable)
    else:
        set_entry(o, not disable, svc_orig)
        exe = o.get("exe")
        if disable and o["kind"] != "service" and exe and exe not in MIN_NEVER_KILL:
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    if (p.info["name"] or "").lower() == exe and p.info["pid"] != os.getpid():
                        p.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
# END LOGIC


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
    t.tag_configure("ok", foreground="#1e8c50")
    t.tag_configure("warn", foreground="#c27a00")
    t.tag_configure("bad", foreground="#c0392b")
    return t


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
        self.tree.tag_configure("off", foreground="#1e8c50")
        self.info = ttk.Label(self, padding=(6, 6), foreground="#666666", wraplength=860, justify="left",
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
        self.cpu_detail = ttk.Label(top, foreground="#555555",
                                    text="Les règles de priorité (IFEO), réglages système et tâches planifiées "
                                         "désactivées persistent après redémarrage même lorsque l'app est fermée.")
        self.cpu_detail.pack(anchor="w")

        # --- Sous-onglets
        sub = ttk.Notebook(self)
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
        self.proc_tree.tag_configure("low", foreground="#1e8c50")
        self.proc_tree.tag_configure("offline", foreground="#777777")
        ttk.Label(p_tab, padding=(6, 6), foreground="#666666", wraplength=860, justify="left",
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
        self.cpu_tree.tag_configure("on", foreground="#1e8c50")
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
        self.task_tree.tag_configure("off", foreground="#888888")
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
        self.tree.tag_configure("off", foreground="#888888")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        self.summary = ttk.Label(self, padding=(10, 6))
        self.summary.pack(fill="x")
        ttk.Label(self, padding=(10, 0, 10, 8), foreground="#666666", wraplength=840, justify="left",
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
        self.tree.tag_configure("on", foreground="#1e8c50")
        self.tree.tag_configure("na", foreground="#888888")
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
        ttk.Label(bar, foreground="#666666", text="  L'analyse ne modifie rien : elle propose des actions chiffrées."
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
        self.tree.tag_configure("crit", foreground="#c0392b")
        self.tree.tag_configure("warn", foreground="#c27a00")
        self.tree.tag_configure("info", foreground="#2c3e50")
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
        ttk.Label(bar, foreground="#666666", text="Une mesure par minute, conservée 12 h même après redémarrage "
                  "de l'application. Survolez la courbe pour voir qui consommait.").pack(side="left", padx=10)
        self.canvas = tk.Canvas(self, background="#ffffff", highlightthickness=1, highlightbackground="#cccccc",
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
            c.create_line(L, y_of(pct), w - R, y_of(pct), fill="#e3e3e3")
            c.create_text(L - 6, y_of(pct), text=f"{pct} %", anchor="e", fill="#777777", font=("Segoe UI", 8))
        for i in range(7):
            ts = t0 + i * span / 6
            x = L + i * pw / 6
            c.create_line(x, T, x, T + ph, fill="#f0f0f0")
            c.create_text(x, T + ph + 12, text=time.strftime("%H:%M", time.localtime(ts)), fill="#777777",
                          font=("Segoe UI", 8))
        thr = self.app.thr()
        c.create_line(L, y_of(thr), w - R, y_of(thr), fill="#c0392b", dash=(4, 3))
        c.create_text(w - R - 4, y_of(thr) - 8, text=f"seuil auto {thr} %", anchor="e", fill="#c0392b",
                      font=("Segoe UI", 8))
        if len(self.pts) < 2:
            c.create_text(w / 2, h / 2, text="Pas encore assez de données : une mesure est prise chaque minute.",
                          fill="#777777")
            self.xs = []
            self.fill_peaks(t0)
            return
        self.xs = [L + (p[0] - t0) / span * pw for p in self.pts]
        ys = [y_of(p[1]) for p in self.pts]
        flat = [v for xy in zip(self.xs, ys) for v in xy]
        c.create_polygon([self.xs[0], T + ph] + flat + [self.xs[-1], T + ph], fill="#d5f0e0", outline="")
        c.create_line(*flat, fill="#1e8c50", width=2)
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
        c.create_line(x, T, x, T + ph, fill="#888888", tags="hover")
        txt = (f"{time.strftime('%H:%M', time.localtime(p[0]))} · {p[1]:.0f} % ({fmt(p[2] * 1048576)})" +
               (f" · plus gros : {p[3]} ({fmt(p[4] * 1048576)})" if p[3] else ""))
        anchor = "e" if x > L + pw / 2 else "w"
        c.create_text(x + (-6 if anchor == "e" else 6), T + 8, text=txt, anchor=anchor, tags="hover",
                      font=("Segoe UI", 9, "bold"), fill="#222222")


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
        self.tree.tag_configure("gone", foreground="#888888")
        ttk.Label(self, padding=(10, 8), foreground="#555555", wraplength=860, justify="left",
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
        ttk.Label(self, padding=(10, 0, 10, 8), foreground="#555555", wraplength=860, justify="left",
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
        colors = {"ok": "#1e8c50", "warn": "#c27a00", "bad": "#c0392b"}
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
                            foreground="#666666")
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
        colors = {"ok": "#1e8c50", "warn": "#c27a00", "bad": "#c0392b"}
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


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RAM & CPU Optimizer — stabilité d'abord")
        self.geometry("980x720")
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
            banner = tk.Frame(self, background="#fff3cd")
            banner.pack(fill="x")
            tk.Label(banner, background="#fff3cd", foreground="#664d03", anchor="w", wraplength=700, justify="left",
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
        ttk.Label(prof, foreground="#666666",
                  text="Utilisateur : RAM libérée au maximum, conseils simplifiés.  "
                       "Développeur : outils de dev épargnés, options en plus.").pack(side="left", padx=6)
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
        for tab, title in ((self.cpu_tab, "Processus & CPU"), (self.analyze_tab, "Analyse"),
                           (self.history_tab, "Historique"), (self.startup_tab, "Démarrage"),
                           (self.tweaks_tab, "Tweaks"), (self.apps_tab, "Applications"),
                           (self.cleanup_tab, "Nettoyage"), (self.diag_tab, "Diagnostic")):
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
                       "removed_apps": self.removed_apps})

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


if __name__ == "__main__":
    relaunch_as_admin()
    if already_running():
        if "--tray" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(
                None, "RAM Optimizer est déjà lancé (icône dans la zone de notification).",
                "RAM Optimizer", 0x40)
        sys.exit(0)
    App().mainloop()