import os
import psutil
import re
import struct
import subprocess
import time
from collections import defaultdict

from .core import CRITICAL_EXES, HKCU, HKLM, TASK_NAME, _NOWIN, _WOW64, _ps_json, snapshot, winreg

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
