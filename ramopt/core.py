import ctypes
import json
import os
import psutil
import subprocess
import sys
import time
import ctypes.wintypes as wt
from collections import defaultdict

try:
    import winreg
except ImportError:  # pas Windows (tests)
    winreg = None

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
