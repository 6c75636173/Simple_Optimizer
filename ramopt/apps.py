import fnmatch
import os

from .core import _ps_json
from .maintenance import APP_CATALOG, _ps

def catalog_lookup(name):
    for pat, friendly, risk, desc in APP_CATALOG:
        if fnmatch.fnmatch(name.lower(), pat.lower()):
            return friendly, risk, desc
    return None


def list_apps():
    rows = _ps_json("Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.NonRemovable } | "
                    "Select-Object Name,PackageFamilyName | ConvertTo-Json -Compress", 120)
    out, seen = [], set()
    for r in rows:
        n = r.get("Name") or ""
        info = catalog_lookup(n)
        if info and n not in seen:
            seen.add(n)
            out.append(dict(name=n, pfn=r.get("PackageFamilyName") or "", friendly=info[0], risk=info[1],
                            desc=info[2], state="Installée"))
    out.sort(key=lambda a: (a["risk"] != "safe", a["friendly"].lower()))
    return out


def remove_app(name):
    q = name.replace("'", "''")
    rc, _o, err = _ps("Get-AppxPackage -Name '" + q + "' | Remove-AppxPackage -ErrorAction Stop")
    return rc == 0, err


def restore_app(name, pfn):
    q = name.replace("'", "''")
    rc, _o, _e = _ps("$p = Get-AppxPackage -AllUsers -Name '" + q + "'; if (-not $p) { exit 2 }; "
                     "$p | ForEach-Object { Add-AppxPackage -DisableDevelopmentMode -Register "
                     "($_.InstallLocation + '\\AppXManifest.xml') -ErrorAction Stop }")
    if rc == 0:
        return "restored"
    if pfn:
        try:
            os.startfile("ms-windows-store://pdp/?PFN=" + pfn)
            return "store"
        except OSError:
            pass
    return "fail"


# ---- diagnostic de stabilité --------------------------------------------------------
BUGCHECKS = {
    0x0A: ("IRQL_NOT_LESS_OR_EQUAL", "Pilote ou matériel fautif : mettez à jour les pilotes récents."),
    0x1A: ("MEMORY_MANAGEMENT", "Souvent lié à la RAM : lancez le Diagnostic de mémoire Windows."),
    0x1E: ("KMODE_EXCEPTION_NOT_HANDLED", "Un pilote a planté : mettez à jour ou retirez le dernier pilote installé."),
    0x24: ("NTFS_FILE_SYSTEM", "Erreur du système de fichiers : vérifiez le disque (chkdsk)."),
    0x3B: ("SYSTEM_SERVICE_EXCEPTION", "Souvent le pilote graphique : réinstallez-le proprement."),
    0x50: ("PAGE_FAULT_IN_NONPAGED_AREA", "RAM, disque ou pilote : testez la RAM et le disque."),
    0x7A: ("KERNEL_DATA_INPAGE_ERROR", "Disque ou câble défaillant : vérifiez l'état du disque."),
    0x7B: ("INACCESSIBLE_BOOT_DEVICE", "Windows ne retrouve plus le disque de démarrage."),
    0x7E: ("SYSTEM_THREAD_EXCEPTION_NOT_HANDLED", "Pilote fautif : mettez à jour les pilotes."),
    0x9F: ("DRIVER_POWER_STATE_FAILURE", "Pilote et gestion de l'énergie : mettez à jour pilotes et BIOS, "
                                          "désactivez le démarrage rapide."),
    0xC2: ("BAD_POOL_CALLER", "Pilote fautif : mettez à jour les pilotes."),
    0xD1: ("DRIVER_IRQL_NOT_LESS_OR_EQUAL", "Pilote fautif (souvent réseau ou graphique)."),
    0xEF: ("CRITICAL_PROCESS_DIED", "Fichiers système abîmés : lancez DISM + SFC (onglet Tweaks, Outils)."),
    0xF4: ("CRITICAL_OBJECT_TERMINATION", "Disque ou fichiers système : chkdsk puis SFC."),
    0x116: ("VIDEO_TDR_FAILURE", "Pilote graphique : réinstallez-le proprement et surveillez la température."),
    0x119: ("VIDEO_SCHEDULER_INTERNAL_ERROR", "Pilote graphique."),
    0x124: ("WHEA_UNCORRECTABLE_ERROR", "Erreur matérielle : processeur, RAM, alimentation ou surchauffe."),
    0x133: ("DPC_WATCHDOG_VIOLATION", "Pilote bloqué : mettez à jour pilotes de stockage/SSD et BIOS."),
    0x139: ("KERNEL_SECURITY_CHECK_FAILURE", "Pilote ou RAM : mettez à jour les pilotes et testez la RAM."),
    0x13A: ("KERNEL_MODE_HEAP_CORRUPTION", "Pilote fautif : mettez à jour les pilotes."),
}
KIND_LABEL = {"bsod": "Écran bleu", "unexpected": "Arrêt inattendu", "gpu": "Pilote graphique relancé",
              "disk": "Erreur de disque", "hardware": "Erreur matérielle", "service": "Service planté",
              "app": "Application plantée", "hang": "Application bloquée"}
KIND_TIP = {
    "unexpected": "Le PC s'est éteint sans arrêt propre. Si cela se répète : alimentation, température, pilotes.",
    "gpu": "Le pilote graphique a cessé de répondre puis a été relancé : pilote GPU ou surchauffe.",
    "disk": "Vérifiez l'état du disque (SMART) et ses câbles, puis lancez chkdsk.",
    "hardware": "Erreur signalée par le matériel (processeur, RAM, bus) : souvent sans gravité si isolée.",
    "service": "Un service Windows s'est arrêté seul.",
    "app": "", "hang": "Le programme a cessé de répondre.", "bsod": "",
}
EVENT_SCRIPT = r"""
$since = (Get-Date).AddDays(-{days})
$q = @(
 @{k='unexpected'; f=@{LogName='System'; ProviderName='Microsoft-Windows-Kernel-Power'; Id=41}},
 @{k='bsod'; f=@{LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'; Id=1001}},
 @{k='unexpected2'; f=@{LogName='System'; ProviderName='EventLog'; Id=6008}},
 @{k='gpu'; f=@{LogName='System'; ProviderName='Display'; Id=4101}},
 @{k='disk'; f=@{LogName='System'; ProviderName='disk'; Id=7,11,15,51,153}},
 @{k='disk'; f=@{LogName='System'; ProviderName='Ntfs'; Id=55,140}},
 @{k='hardware'; f=@{LogName='System'; ProviderName='Microsoft-Windows-WHEA-Logger'}},
 @{k='service'; f=@{LogName='System'; ProviderName='Service Control Manager'; Id=7031,7034}},
 @{k='app'; f=@{LogName='Application'; ProviderName='Application Error'; Id=1000}},
 @{k='hang'; f=@{LogName='Application'; ProviderName='Application Hang'; Id=1002}}
)
$r = foreach ($x in $q) {
  $x.f.StartTime = $since
  try {
    Get-WinEvent -FilterHashtable $x.f -MaxEvents 300 -ErrorAction Stop | ForEach-Object {
      [pscustomobject]@{k=$x.k; t=$_.TimeCreated.ToString('s'); id=$_.Id;
        p0=$(if ($_.Properties.Count -gt 0) { "$($_.Properties[0].Value)" });
        p3=$(if ($_.Properties.Count -gt 3) { "$($_.Properties[3].Value)" })}
    }
  } catch { }
}
@($r) | ConvertTo-Json -Compress
"""
SMART_SCRIPT = r"""Get-PhysicalDisk | ForEach-Object { $c = $_ | Get-StorageReliabilityCounter; [pscustomobject]@{name=[string]$_.FriendlyName; media=[string]$_.MediaType; health=[string]$_.HealthStatus; size=[int64]$_.Size; temp=$c.Temperature; wear=$c.Wear; hours=$c.PowerOnHours} } | ConvertTo-Json -Compress"""
HEALTH_FR = {"Healthy": "Bonne", "Warning": "À surveiller", "Unhealthy": "Mauvaise"}
_SEV = {"ok": 0, "warn": 1, "bad": 2}
