import ctypes
import fnmatch
import os
import psutil
import stat
import time
import ctypes.wintypes as wt

from .registry import svc_start, svc_stop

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
