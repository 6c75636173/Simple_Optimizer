import os
import psutil

from .registry import collect_bg_tasks, collect_startup, set_bg_task, set_entry
from .tweaks import build_cpu_tweaks, build_tweaks
from .diskcheck import MIN_NEVER_KILL, MIN_TWEAK_IDS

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
