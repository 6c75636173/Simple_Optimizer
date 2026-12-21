import datetime
import psutil
import re
from collections import Counter

from .core import _ps_json
from .apps import BUGCHECKS, EVENT_SCRIPT, HEALTH_FR, KIND_LABEL, KIND_TIP, SMART_SCRIPT, _SEV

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
