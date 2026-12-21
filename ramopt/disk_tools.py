"""Analyse de l'espace disque, corbeille et optimisation des lecteurs (sans interface)."""
import ctypes
import ctypes.wintypes as wt
import heapq
import os
import stat

import psutil

_REPARSE = 0x400  # jonctions et liens : jamais suivis
_NO_DELETE = ("windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
              "system volume information", "recovery", "boot", "efi", "appdata")


def fixed_drives():
    return [p.mountpoint for p in psutil.disk_partitions() if "fixed" in p.opts and p.fstype]


def scan_space(root, top=200, progress=None):
    """(plus gros fichiers, plus gros dossiers, nb illisibles) ; listes de (taille, chemin)."""
    files, sizes, parents, order, skipped, count = [], {}, {}, [], 0, 0
    stack = [root]
    while stack:
        folder = stack.pop()
        order.append(folder)
        sizes[folder] = 0
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if getattr(st, "st_file_attributes", 0) & _REPARSE:
                            continue
                        if stat.S_ISDIR(st.st_mode):
                            parents[e.path] = folder
                            stack.append(e.path)
                        elif stat.S_ISREG(st.st_mode):
                            sizes[folder] += st.st_size
                            count += 1
                            if len(files) < top:
                                heapq.heappush(files, (st.st_size, e.path))
                            else:
                                heapq.heappushpop(files, (st.st_size, e.path))
                            if progress and count % 5000 == 0:
                                progress(count)
                    except OSError:
                        skipped += 1
        except OSError:
            skipped += 1
    for folder in reversed(order):  # enfants avant parents
        if folder in parents:
            sizes[parents[folder]] += sizes[folder]
    dirs = heapq.nlargest(top, ((s, p) for p, s in sizes.items() if p != root))
    return sorted(files, reverse=True), dirs, skipped


def deletable(path) -> bool:
    """Refuse la racine, les dossiers système, AppData et les dossiers de profil entiers."""
    parts = [p.lower() for p in os.path.splitdrive(os.path.normpath(path))[1].split(os.sep) if p]
    if not parts or any(p in _NO_DELETE for p in parts):
        return False
    if len(parts) == 1 and parts[0] in ("users", "pagefile.sys", "hiberfil.sys", "swapfile.sys"):
        return False
    if parts[0] != "users":
        return True
    std = ("documents", "desktop", "downloads", "pictures", "videos", "music", "onedrive")
    return len(parts) > 3 or (len(parts) == 3 and parts[2] not in std)


class _SHFILEOP(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("aborted", wt.BOOL), ("map", ctypes.c_void_p),
                ("title", wt.LPCWSTR)]


def to_recycle_bin(path) -> bool:
    # FOF_ALLOWUNDO | FOF_WANTNUKEWARNING : Windows avertit avant toute suppression définitive
    op = _SHFILEOP(wFunc=3, pFrom=os.path.abspath(path) + "\0", fFlags=0x40 | 0x4000 | 0x10)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted
