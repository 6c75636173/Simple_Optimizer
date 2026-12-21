import json
import os
import time

from .cleanup import HIST_HOURS, HIST_PATH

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
