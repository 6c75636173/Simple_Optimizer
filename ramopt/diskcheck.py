import codecs
import os
import re
import subprocess

from .core import CRITICAL_EXES, _NOWIN, _ps_json
from .analysis import CHKDSK_CODES, DENIED_MARKERS, OEM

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
