import psutil
import time

from .core import DEV_DEFAULT, PROTECTED, fmt, snapshot
from .registry import collect_startup
from .tweaks import build_cpu_tweaks, build_tweaks
from .apps import list_apps
from .diagnostic import disk_report, scan_events, smart_report, summarize_events
from .cleanup import CLEAN_ITEMS, scan_all_cleanup
from .history import BROWSERS, BROWSER_TIPS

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
