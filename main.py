"""
RAM Optimizer - optimiseur de mémoire Windows orienté STABILITÉ.

Installation :   pip install psutil pystray pillow
Lancement :      python ram_optimizer.py   (demande tout seul les droits admin via UAC)
Onglets :        Mémoire (libération de RAM) | Démarrage (apps + services) | Tweaks (façon WinUtil)
Persistance :    fermer la fenêtre = réduction dans la zone de notification ;
                 case "Lancer au démarrage de Windows" = tâche planifiée admin (sans UAC).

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
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import defaultdict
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


def already_running() -> bool:
    global _mutex
    _mutex = kernel32.CreateMutexW(None, False, "Global\\RamOptimizerSingleton")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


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
    """Tâche planifiée à l'ouverture de session, niveau le plus élevé (pas d'UAC),
    sans restriction batterie ni limite de durée."""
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
# ----------------------------------------------------------------------------
# BEGIN LOGIC - registre, services, démarrage, tweaks (sans interface)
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
             "update", "overlay")


def exe_name(cmd):
    cmd = os.path.expandvars((cmd or "").strip())
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        path = cmd[1:end] if end > 0 else cmd[1:]
    else:
        m = re.match(r"(.+?\.(?:exe|bat|cmd|com))(\s|$)", cmd, re.I)
        path = m.group(1) if m else (cmd.split(" ")[0] if cmd else "")
    return os.path.basename(path).lower()


def hint(e):
    s = (e["name"] + " " + e["cmd"]).lower()
    if any(w in s for w in KEEP_WORDS):
        return "À garder"
    if any(w in s for w in DEV_WORDS):
        return "Dev (à la demande)"
    if any(w in s for w in OPT_WORDS):
        return "Optionnel"
    return ""


def approved_enabled(root, path, name):
    v = reg_get(root, path, name)
    if isinstance(v, (bytes, bytearray)) and v:
        return v[0] % 2 == 0  # 02/06 = activé, 03/07 = désactivé (comme le Gestionnaire des tâches)
    return True


def set_approved(root, path, name, enabled):
    if enabled:
        data = bytes([2, 0, 0, 0]) + bytes(8)
    else:
        ft = int((time.time() + 11644473600) * 10_000_000)
        data = bytes([3, 0, 0, 0]) + struct.pack("<Q", ft)
    reg_set(root, path, name, data, winreg.REG_BINARY)


def collect_startup(svc_orig):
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
        e["hint"] = hint(e)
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
class Tweak:
    # regs : (racine, chemin, nom, valeur_appliquée, valeur_d'origine ou None = supprimer)
    # svcs : (nom_du_service, mode_de_restauration)
    def __init__(self, tid, cat, name, desc, regs=(), svcs=(), cmd_on=None, cmd_off=None,
                 detect=None, rec=False, reboot=False, explorer=False, warn=""):
        self.id, self.cat, self.name, self.desc = tid, cat, name, desc
        self.regs, self.svcs = list(regs), list(svcs)
        self.cmd_on, self.cmd_off, self.detect_fn = cmd_on, cmd_off, detect
        self.rec, self.reboot, self.explorer, self.warn = rec, reboot, explorer, warn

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


def build_tweaks():
    ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
    CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
    cdm_values = ["SystemPaneSuggestionsEnabled", "SubscribedContent-338388Enabled",
                  "SubscribedContent-338389Enabled", "SubscribedContent-353694Enabled",
                  "SubscribedContent-353696Enabled", "SilentInstalledAppsEnabled",
                  "SoftLandingEnabled", "RotatingLockScreenOverlayEnabled", "ContentDeliveryAllowed"]
    MEM, PRIV, STAB, UI, DEV = ("Mémoire & services", "Confidentialité & télémétrie",
                                "Stabilité", "Interface", "Confort développeur")
    return [
        Tweak("sysmain", MEM, "Désactiver SysMain (Superfetch)",
              "Arrête le préchargement des applications en RAM. Utile sur SSD, à éviter sur disque dur mécanique.",
              svcs=[("SysMain", "auto")], rec=True,
              warn="Déconseillé si votre disque système est un disque dur (HDD)."),
        Tweak("wsearch", MEM, "Désactiver l'indexation Windows Search",
              "Supprime l'indexeur (SearchIndexer.exe) qui relit vos dossiers, node_modules compris. "
              "La recherche du menu Démarrer devient plus lente.",
              svcs=[("WSearch", "delayed-auto")],
              warn="La recherche de fichiers du menu Démarrer sera plus lente."),
        Tweak("bgapps", MEM, "Désactiver les applications en arrière-plan",
              "Empêche les applications du Store de tourner en tâche de fond (stratégie système).",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy", "LetAppsRunInBackground", 2, None)],
              rec=True, warn="Les applications du Store ne recevront plus de notifications en arrière-plan."),
        Tweak("widgets", MEM, "Désactiver Widgets / Actualités",
              "Coupe le panneau Widgets et ses processus WebView associés.",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Dsh", "AllowNewsAndInterests", 0, None)],
              rec=True, explorer=True),
        Tweak("gamedvr", MEM, "Désactiver Xbox Game Bar / capture (Game DVR)",
              "Supprime la capture vidéo en arrière-plan, gourmande en RAM et GPU.",
              regs=[(HKCU, r"System\GameConfigStore", "GameDVR_Enabled", 0, 1),
                    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0, 1)],
              rec=True, warn="Le raccourci Win+G et l'enregistrement de clips ne fonctionneront plus."),

        Tweak("telemetry", PRIV, "Limiter la télémétrie",
              "Niveau de diagnostic minimal et arrêt du service DiagTrack (suivi et envoi de données).",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", 0, None)],
              svcs=[("DiagTrack", "auto")], rec=True),
        Tweak("ads", PRIV, "Supprimer suggestions, publicités et applis préinstallées",
              "Désactive les suggestions du menu Démarrer, les installations silencieuses d'applications "
              "et les recommandations.",
              regs=[(HKCU, CDM, v, 0, 1) for v in cdm_values] +
                   [(HKCU, ADV, "Start_IrisRecommendations", 0, 1),
                    (HKCU, ADV, "ShowSyncProviderNotifications", 0, 1)],
              rec=True),
        Tweak("websearch", PRIV, "Désactiver la recherche web (Bing) du menu Démarrer",
              "La recherche ne contacte plus Internet et ne lance plus de processus de recherche web.",
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", 1, None)],
              rec=True, explorer=True),

        Tweak("faststart", STAB, "Désactiver le démarrage rapide",
              "Chaque arrêt devient un vrai arrêt : RAM et pilotes repartent propres, ce qui évite fuites "
              "mémoire et bugs persistants. Démarrage un peu plus long.",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled", 0, 1)],
              rec=True, reboot=True),
        Tweak("noreboot", STAB, "Pas de redémarrage automatique par Windows Update",
              "Windows ne redémarre plus la machine tout seul quand une session est ouverte "
              "(vos serveurs locaux et votre travail sont préservés).",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
                     "NoAutoRebootWithLoggedOnUsers", 1, None)], rec=True),
        Tweak("hibernate", STAB, "Désactiver l'hibernation",
              "Supprime hiberfil.sys (environ 40 % de la RAM en espace disque). L'hibernation n'est plus possible.",
              cmd_on=["powercfg", "/h", "off"], cmd_off=["powercfg", "/h", "on"],
              detect=lambda: reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled") == 0,
              reboot=True),

        Tweak("transparency", UI, "Désactiver les effets de transparence",
              "Réduit la charge de dwm.exe (RAM et GPU) sans changer le reste de l'interface.",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                     "EnableTransparency", 0, 1)], rec=True),

        Tweak("longpaths", DEV, "Activer les chemins longs (> 260 caractères)",
              "Évite les erreurs de chemin trop long avec node_modules et les builds profonds.",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled", 1, 0)],
              rec=True, reboot=True),
        Tweak("fileext", DEV, "Afficher les extensions de fichiers",
              "Affiche .js, .env, .json… dans l'Explorateur.",
              regs=[(HKCU, ADV, "HideFileExt", 0, 1)], explorer=True),
        Tweak("hidden", DEV, "Afficher les fichiers cachés",
              "Affiche .git, .vscode, .env et autres dossiers cachés.",
              regs=[(HKCU, ADV, "Hidden", 1, 2)], explorer=True),
    ]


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
                    if now - os.path.getmtime(fp) < 3600:  # fichiers récents : probablement utilisés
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


class StartupTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.entries = []
        self.loaded = False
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

    def refresh(self):
        self.loaded = True
        self.app.status.config(text="Analyse du démarrage…")
        self.app.bg(lambda: collect_startup(self.app.svc_orig), self.fill)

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

        bar = ttk.Frame(self, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="Appliquer", command=lambda: self.run("apply")).pack(side="left")
        ttk.Button(bar, text="Restaurer", command=lambda: self.run("revert")).pack(side="left", padx=6)
        ttk.Button(bar, text="Sélectionner les recommandés", command=self.select_rec).pack(side="left")
        ttk.Button(bar, text="Rafraîchir", command=self.refresh).pack(side="left", padx=6)

        self.tree = ttk.Treeview(self, columns=("state",), selectmode="extended")
        self.tree.heading("#0", text="Tweak")
        self.tree.heading("state", text="État")
        self.tree.column("#0", width=620)
        self.tree.column("state", width=130, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=10)
        self.tree.tag_configure("on", foreground="#1e8c50")
        self.tree.tag_configure("na", foreground="#888888")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        cats = []
        for t in self.tweaks:
            if t.cat not in cats:
                cats.append(t.cat)
                self.tree.insert("", "end", iid="cat:" + t.cat, text=t.cat, open=True)
            self.tree.insert("cat:" + t.cat, "end", iid=t.id, text=t.name + ("  ★" if t.rec else ""),
                             values=("…",))

        self.desc = ttk.Label(self, wraplength=840, justify="left", padding=(10, 6),
                              text="★ = recommandé pour un poste de dev (stabilité, RAM minimale).")
        self.desc.pack(fill="x")

        tools = ttk.LabelFrame(self, text="Outils", padding=8)
        tools.pack(fill="x", padx=10, pady=(0, 8))
        items = (("Point de restauration", self.t_restore), ("Vider les fichiers temporaires", self.t_temp),
                 ("Réparer Windows (DISM + SFC)", self.t_repair), ("Exclure un dossier de Defender…", self.t_def_add),
                 ("Retirer une exclusion…", self.t_def_del), ("Redémarrer l'Explorateur", self.t_explorer))
        for i, (txt, cmd) in enumerate(items):
            ttk.Button(tools, text=txt, command=cmd).grid(row=i // 3, column=i % 3, sticky="ew", padx=4, pady=3)
        for c in range(3):
            tools.columnconfigure(c, weight=1)

    # -- états
    def refresh(self):
        for t in self.tweaks:
            st = t.state()
            txt, tag = (("✔ Appliqué", "on") if st else ("—", "")) if st is not None else ("N/A", "na")
            self.tree.item(t.id, values=(txt,), tags=(tag,) if tag else ())

    def on_select(self, _=None):
        ids = [i for i in self.tree.selection() if i in self.by_id]
        if len(ids) == 1:
            t = self.by_id[ids[0]]
            self.desc.config(text=t.desc + (("\n⚠ " + t.warn) if t.warn else ""))

    def select_rec(self):
        self.tree.selection_set([t.id for t in self.tweaks if t.rec and t.state() is False])

    # -- appliquer / restaurer
    def run(self, action):
        sel = [self.by_id[i] for i in self.tree.selection() if i in self.by_id]
        if not sel:
            return
        apply_ = action == "apply"
        msg = f"{'Appliquer' if apply_ else 'Restaurer'} {len(sel)} tweak(s) ?"
        warns = [f"• {t.name} : {t.warn}" for t in sel if t.warn and apply_]
        if warns:
            msg += "\n\nÀ savoir :\n" + "\n".join(warns)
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

    # -- outils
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
        if messagebox.askyesno("Réparer Windows", "Lance DISM puis SFC dans une console. Cela peut prendre "
                                                  "plusieurs minutes. Continuer ?"):
            subprocess.Popen(["cmd", "/k", "DISM /Online /Cleanup-Image /RestoreHealth && sfc /scannow"],
                             creationflags=0x10)  # CREATE_NEW_CONSOLE

    def t_def_add(self):
        d = filedialog.askdirectory(title="Dossier à exclure de Defender (dossier de dev)")
        if not d:
            return
        d = os.path.normpath(d)
        if not messagebox.askyesno("Sécurité", f"Defender n'analysera plus :\n{d}\n\nÀ réserver à vos dossiers "
                                               "de projets de confiance. Continuer ?"):
            return

        def done(r):
            ok, err = r
            messagebox.showinfo("Defender", "Exclusion ajoutée." if ok else "Échec : " + (err or "droits admin ?"))

        self.app.bg(lambda: defender_add(d), done)

    def t_def_del(self):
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
        # Windows relance l'Explorateur tout seul avec le bon niveau de droits
        subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], capture_output=True, creationflags=_NOWIN)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RAM Optimizer — stabilité d'abord")
        self.geometry("940x700")
        self.minsize(800, 560)
        self.cfg = load_settings()
        self.spare = set(self.cfg.get("spare", DEV_DEFAULT))
        self.last_auto = 0.0
        self.groups = {}
        self.q = queue.Queue()
        self.tray = None
        self.svc_orig = dict(self.cfg.get("svc_orig", {}))

        # --- barre d'état (en bas) puis onglets
        self.status = ttk.Label(self, text="Administrateur : " + ("oui" if is_admin() else
                                "non (purge de la standby list, services et tweaks système indisponibles)"),
                                padding=(10, 4, 10, 8))
        self.status.pack(side="bottom", fill="x")
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        mem = ttk.Frame(self.nb)
        self.nb.add(mem, text="  Mémoire  ")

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

        self.startup_tab = StartupTab(self.nb, self)
        self.nb.add(self.startup_tab, text="  Démarrage  ")
        self.tweaks_tab = TweaksTab(self.nb, self)
        self.nb.add(self.tweaks_tab, text="  Tweaks  ")
        self.nb.bind("<<NotebookTabChanged>>", self.on_tab)

        for v in (self.use_spare, self.auto, self.threshold):
            v.trace_add("write", self.save)

        self.start_tray()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if "--tray" in sys.argv and self.tray:
            self.withdraw()
        self.poll_queue()
        self.refresh()

    # -- rafraîchissement
    def refresh(self):
        vm = psutil.virtual_memory()
        self.bar["value"] = vm.percent
        self.ram_label.config(text=f"RAM : {fmt(vm.used)} / {fmt(vm.total)}  ({vm.percent:.0f} %)")
        sw = psutil.swap_memory()
        self.detail.config(text=f"Disponible : {fmt(vm.available)}   |   Fichier d'échange : {fmt(sw.used)} / {fmt(sw.total)}")

        hidden = self.state() == "withdrawn"
        if not hidden:  # inutile de dresser la liste si personne ne la regarde
            self.groups = snapshot()
            top = sorted(self.groups.items(), key=lambda kv: kv[1]["rss"], reverse=True)[:30]
            sel = self.tree.selection()
            sel_name = self.tree.item(sel[0])["values"][0] if sel else None
            self.tree.delete(*self.tree.get_children())
            for name, g in top:
                iid = self.tree.insert("", "end", values=(name, len(g["pids"]), fmt(g["rss"])))
                if name == sel_name:
                    self.tree.selection_set(iid)

        if self.auto.get() and vm.percent >= self.thr() and time.time() - self.last_auto > 60:
            self.last_auto = time.time()
            self.do_free(silent=True)
        self.after(6000 if hidden else 3000, self.refresh)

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
        if w is self.startup_tab and not self.startup_tab.loaded:
            self.startup_tab.refresh()
        elif w is self.tweaks_tab:
            self.tweaks_tab.refresh()

    def bg(self, fn, cb):
        # exécute fn dans un thread ; cb(résultat) est rappelé dans le thread de l'interface
        def run():
            try:
                r = fn()
            except Exception as ex:
                self.q.put(lambda e=ex: self.show_error(e))
                return
            self.q.put(lambda: cb(r))
        threading.Thread(target=run, daemon=True).start()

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
                       "svc_orig": self.svc_orig})

    def toggle_autostart(self):
        want = self.autostart.get()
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

    def poll_queue(self):  # les callbacks du tray passent par ici (thread-safe pour tkinter)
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
            self.withdraw()  # reste actif en arrière-plan
        else:
            self.quit_app()

    def quit_app(self):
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