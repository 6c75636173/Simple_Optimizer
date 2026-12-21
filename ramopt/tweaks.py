import psutil
import re
import subprocess

from .core import HKCU, HKLM, _NOWIN, _WOW64, winreg
from .registry import (
    reg_del,
    reg_get,
    reg_set,
    run_checked,
    svc_mode,
    svc_set_mode,
    svc_start,
    svc_stop,
)

class Tweak:
    def __init__(self, tid, cat, name, what, win, lose, tag, risk="safe", rec="ud",
                 regs=(), svcs=(), cmd_on=None, cmd_off=None, detect=None,
                 reboot=False, explorer=False, only="", fn_on=None, fn_off=None):
        self.id, self.cat, self.name = tid, cat, name
        self.what, self.win, self.lose, self.tag, self.risk, self.rec = what, win, lose, tag, risk, rec
        self.regs, self.svcs = list(regs), list(svcs)
        self.cmd_on, self.cmd_off, self.detect_fn = cmd_on, cmd_off, detect
        self.reboot, self.explorer, self.only = reboot, explorer, only
        self.fn_on, self.fn_off = fn_on, fn_off

    def needs_admin(self):
        return (any(r[0] == HKLM for r in self.regs) or bool(self.svcs)
                or bool(self.cmd_on) or bool(self.fn_on))

    def is_rec(self, profile):
        return ("u" if profile == "user" else "d") in self.rec

    def visible(self, profile):
        return not (self.only == "d" and profile == "user")

    def state(self):
        """True = appliqué, False = non appliqué, None = indisponible."""
        try:
            if self.detect_fn:
                return self.detect_fn()
            checks = [reg_get(r, p, n) == on for r, p, n, on, _off in self.regs]
            for s, _restore in self.svcs:
                m = svc_mode(s)
                if m is not None:
                    checks.append(m == "disabled")
            return all(checks) if checks else None
        except Exception:
            return None

    def apply(self):
        for r, p, n, on, _off in self.regs:
            reg_set(r, p, n, on)
        for s, _restore in self.svcs:
            if svc_mode(s) is not None:
                if not svc_set_mode(s, "disabled"):
                    raise RuntimeError("sc config refusé pour " + s)
                svc_stop(s)
        if self.cmd_on:
            run_checked(self.cmd_on)
        if self.fn_on:
            self.fn_on()

    def revert(self):
        for r, p, n, _on, off in self.regs:
            if off is None:
                reg_del(r, p, n)
            else:
                reg_set(r, p, n, off)
        for s, restore in self.svcs:
            if svc_mode(s) is not None:
                if not svc_set_mode(s, restore):
                    raise RuntimeError("sc config refusé pour " + s)
                if restore.startswith("auto"):
                    svc_start(s)
        if self.cmd_off:
            run_checked(self.cmd_off)
        if self.fn_off:
            self.fn_off()


# ---- Helpers détection / alimentation / réseau ------------------------------
_PWR_SCHEMES = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"
_HIGH_PERF_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
_ULT_PERF_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"
_BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"


def _active_scheme():
    v = reg_get(HKLM, _PWR_SCHEMES, "ActivePowerScheme")
    return (v or "").strip().lower()


def _power_ac_val(sub_guid, set_guid):
    sch = _active_scheme()
    if not sch:
        return None
    return reg_get(HKLM, rf"{_PWR_SCHEMES}\{sch}\{sub_guid}\{set_guid}", "ACSettingIndex")


def _high_perf_active():
    sch = _active_scheme()
    if not sch:
        return None
    if sch in (_HIGH_PERF_GUID, _ULT_PERF_GUID):
        return True
    name = (reg_get(HKLM, rf"{_PWR_SCHEMES}\{sch}", "FriendlyName") or "").lower()
    return ("performances" in name and ("élev" in name or "optim" in name)) or "high performance" in name


def _set_high_perf(enable: bool):
    if not enable:
        run_checked(["powercfg", "/setactive", _BALANCED_GUID])
        return
    r = subprocess.run(["powercfg", "/setactive", _HIGH_PERF_GUID],
                       capture_output=True, text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    if r.returncode == 0:
        return
    # Sur certains portables Modern Standby, le mode est masqué : on le duplique puis on l'active
    r2 = subprocess.run(["powercfg", "-duplicatescheme", _HIGH_PERF_GUID],
                        capture_output=True, text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", r2.stdout or "")
    if not m:
        raise RuntimeError("Impossible d'activer le mode Performances élevées.")
    run_checked(["powercfg", "/setactive", m.group(1)])


_TCP_IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"


def _tcp_iface_keys():
    out = []
    if winreg is None:
        return out
    try:
        with winreg.OpenKey(HKLM, _TCP_IFACES, 0, winreg.KEY_READ | _WOW64) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                p = _TCP_IFACES + "\\" + sub
                if reg_get(HKLM, p, "DhcpIPAddress") or reg_get(HKLM, p, "IPAddress"):
                    out.append(p)
    except OSError:
        pass
    return out


def _tcp_low_latency_state():
    keys = _tcp_iface_keys()
    if not keys:
        return None
    return all(reg_get(HKLM, p, "TcpAckFrequency") == 1 and reg_get(HKLM, p, "TCPNoDelay") == 1 for p in keys)


def _set_tcp_low_latency(enable: bool):
    for p in _tcp_iface_keys():
        if enable:
            reg_set(HKLM, p, "TcpAckFrequency", 1)
            reg_set(HKLM, p, "TCPNoDelay", 1)
        else:
            reg_del(HKLM, p, "TcpAckFrequency")
            reg_del(HKLM, p, "TCPNoDelay")


def build_cpu_tweaks():
    """Réglages persistants dédiés au processeur, à l'alimentation et à la réduction des processus."""
    ram_kb = max(0x04000000, int(psutil.virtual_memory().total // 1024) * 2)
    CPU_PROC = "Processeur et réduction des processus (persistants)"
    SUB_PROC = "54533251-82be-4824-96c1-47b60b740d00"
    SET_PARK = "0cc5b647-c1df-4637-891a-dec35c318583"
    SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
    SET_USB = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
    SUB_PCIE = "501a4d13-42af-4429-9fd1-a8218c268e20"
    SET_ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"

    return [
        Tweak("svchost_merge", CPU_PROC, "Regrouper les services Windows (réduit le nombre de processus)",
              "Depuis Windows 10, Windows isole chaque service dans son propre processus svchost.exe dès que le PC "
              "a plus de 3,5 Go de RAM, créant souvent 60 à 90 processus en arrière-plan.",
              "Environ 30 à 55 processus en moins dès le démarrage de Windows, moins de surcharge système et un peu "
              "plus de RAM libre (persiste après redémarrage même app fermée).",
              "Si un service plante, il peut redémarrer les autres services du même groupe. Redémarrage nécessaire.",
              "Processus", risk="safe", rec="ud", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control", "SvcHostSplitThresholdInKB", ram_kb, 0x380000)],
              detect=lambda: (reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control", "SvcHostSplitThresholdInKB") or 0)
                              >= psutil.virtual_memory().total // 1024),
        Tweak("fg_priority", CPU_PROC, "Donner la priorité CPU aux applications au premier plan",
              "Règle l'ordonnanceur processeur de Windows (Win32PrioritySeparation) pour accorder des cycles CPU plus "
              "réactifs à la fenêtre que vous utilisez activement.",
              "Moins de micro-saccades et meilleure réactivité quand d'autres programmes tournent en arrière-plan.",
              "Les tâches lourdes minimisées avancent légèrement moins vite.",
              "CPU", risk="safe", rec="ud",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", 0x26, 2)]),
        Tweak("core_parking_off", CPU_PROC, "Empêcher la mise en veille des cœurs CPU (Core Parking)",
              "Windows endort régulièrement une partie des cœurs physiques du processeur sur secteur pour économiser "
              "quelques watts, ce qui crée un léger délai au réveil lors des pics de charge.",
              "Tous les cœurs restent disponibles instantanément (100 % actifs sur secteur), réduisant les latences.",
              "Consommation électrique légèrement supérieure sur secteur (aucun impact sur batterie).",
              "CPU", risk="safe", rec="d",
              cmd_on=["cmd", "/c", "powercfg -setacvalueindex scheme_current sub_processor CPMINCORES 100 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", "powercfg -setacvalueindex scheme_current sub_processor CPMINCORES 5 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_PROC, SET_PARK) == 100),
        Tweak("power_high_perf", CPU_PROC, "Activer le mode d'alimentation « Performances élevées »",
              "Le mode « Usage normal » baisse fortement la fréquence du processeur au repos et ralentit sa montée "
              "en charge lors d'actions brèves.",
              "Fréquences processeur plus stables, ouverture plus rapide des applications et meilleurs FPS.",
              "Ventilation un peu plus présente et autonomie réduite sur ordinateur portable.",
              "Alimentation", risk="mod", rec="d",
              fn_on=lambda: _set_high_perf(True),
              fn_off=lambda: _set_high_perf(False),
              detect=_high_perf_active),
        Tweak("mmcss_gaming", CPU_PROC, "Optimiser l'ordonnanceur multimédia et jeux (MMCSS)",
              "Par défaut, Windows réserve 20 % du temps processeur aux tâches de fond et bride le trafic réseau "
              "pendant la lecture audio/vidéo.",
              "Réduit la réserve d'arrière-plan à 10 % et lève le bridage réseau pour plus de fluidité.",
              "Rien de visible au quotidien.",
              "CPU / Réseau", risk="safe", rec="ud",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
                     "SystemResponsiveness", 10, 20),
                    (HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
                     "NetworkThrottlingIndex", 0xFFFFFFFF, 10)]),
        Tweak("gpu_hw_sched", CPU_PROC, "Activer la planification GPU à accélération matérielle (HAGS)",
              "Confie directement au processeur dédié de la carte graphique la gestion de sa mémoire vidéo au lieu "
              "de faire passer chaque trame par le CPU.",
              "Soulage le processeur et réduit la latence d'affichage dans les jeux et applications graphiques.",
              "Nécessite un redémarrage (Windows 10 2004+ / Windows 11 avec GPU récent).",
              "CPU / GPU", risk="safe", rec="ud", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2, 1)]),
        Tweak("maint_off", CPU_PROC, "Désactiver la maintenance automatique de Windows",
              "Windows lance chaque jour en arrière-plan des tâches de diagnostic, d'optimisation et de vérification "
              "qui réveillent plusieurs processus et sollicitent le processeur.",
              "Évite les pics CPU et disque imprévus lorsque vous utilisez votre PC.",
              "Les tâches de maintenance planifiées ne tournent plus toutes seules.",
              "CPU / Processus", risk="safe", rec="ud",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance",
                     "MaintenanceDisabled", 1, None)]),
        Tweak("wer_fault_ui", CPU_PROC, "Bloquer le lancement de WerFault.exe lors des plantages",
              "Quand un programme cesse de répondre, Windows lance l'outil WerFault.exe qui analyse la mémoire et "
              "bloque souvent la fermeture rapide du logiciel.",
              "Un processus en moins et fermeture immédiate des programmes plantés.",
              "Plus de fenêtre « Windows recherche une solution au problème ».",
              "Processus", risk="safe", rec="ud",
              regs=[(HKCU, r"Software\Microsoft\Windows\Windows Error Reporting", "DontShowUI", 1, None)]),
        Tweak("usb_suspend_off", CPU_PROC, "Désactiver la suspension sélective des ports USB (secteur)",
              "Windows coupe périodiquement l'alimentation des contrôleurs USB inactifs pour économiser l'énergie.",
              "Supprime les micro-latences de souris, clavier, casque USB ou carte son externe.",
              "Consommation négligeable supplémentaire sur les ports USB.",
              "Alimentation", risk="safe", rec="d",
              cmd_on=["cmd", "/c", f"powercfg -setacvalueindex scheme_current {SUB_USB} {SET_USB} 0 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", f"powercfg -setacvalueindex scheme_current {SUB_USB} {SET_USB} 1 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_USB, SET_USB) == 0),
        Tweak("pcie_aspm_off", CPU_PROC, "Désactiver l'économie d'énergie PCI Express (ASPM) sur secteur",
              "L'état ASPM met en veille partielle les lignes PCIe (carte graphique, SSD NVMe, carte Wi-Fi) entre "
              "deux accès.",
              "Temps de réponse plus courts pour le GPU, le SSD NVMe et le réseau.",
              "Légère hausse de consommation au repos sur secteur.",
              "Alimentation", risk="safe", rec="d",
              cmd_on=["cmd", "/c", "powercfg -setacvalueindex scheme_current SUB_PCIEXPRESS ASPM 0 && powercfg -setactive scheme_current"],
              cmd_off=["cmd", "/c", "powercfg -setacvalueindex scheme_current SUB_PCIEXPRESS ASPM 2 && powercfg -setactive scheme_current"],
              detect=lambda: _power_ac_val(SUB_PCIE, SET_ASPM) == 0),
        Tweak("dps_off", CPU_PROC, "Désactiver le service de stratégie de diagnostic (DPS)",
              "Le service DPS surveille en permanence les composants système pour tenter de détecter des pannes, "
              "consommant régulièrement du temps processeur.",
              "Un processus/service de fond actif en moins et moins de pics CPU.",
              "Les assistants automatiques de résolution de problèmes Windows ne détectent plus les pannes seuls.",
              "CPU / Processus", risk="mod", rec="d", svcs=[("DPS", "auto")]),
        Tweak("power_throttle", CPU_PROC, "Désactiver le bridage énergétique du processeur (Power Throttling)",
              "Windows réduit volontairement la fréquence CPU de certains processus jugés secondaires pour économiser "
              "de l'énergie.",
              "Le processeur garde toute sa réactivité sans bridage artificiel.",
              "Consomme un peu plus de batterie sur un ordinateur portable.",
              "CPU", risk="mod", rec="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling",
                     "PowerThrottlingOff", 1, None)]),
    ]


def _lastaccess_disabled():
    v = reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate")
    return v is not None and (v & 1) == 1


def build_extra_tweaks():
    """Tweaks complémentaires : interface, jeu, confidentialité, réseau, sécurité, services."""
    CV = r"Software\Microsoft\Windows\CurrentVersion"
    ADV = CV + r"\Explorer\Advanced"
    POL = r"SOFTWARE\Policies\Microsoft"
    MOUSE = r"Control Panel\Mouse"
    MENU = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}"
    UI, PRIV, NET = "Fluidité et interface", "Vie privée et télémétrie", "Réseau et latence"
    CONF, DEV, SVC = "Confort et sécurité", "Développeur", "Services Windows optionnels"
    GAME = "Jeu et souris"
    T = Tweak
    return [
        T("classic_menu", UI, "Menu contextuel classique (Windows 11)",
          "Rétablit le clic droit complet de Windows 10.", "Un clic de moins pour accéder à toutes les options.",
          "Vous perdez le menu compact de Windows 11.", "Interface",
          regs=[(HKCU, MENU + r"\InprocServer32", "", "", None)],
          cmd_off=["reg", "delete", "HKCU\\" + MENU, "/f"], explorer=True),
        T("end_task", UI, "« Fin de tâche » dans la barre des tâches (Windows 11)",
          "Ajoute l'option au clic droit d'une application.", "Fermer une application bloquée sans le Gestionnaire.",
          "Le travail non enregistré est perdu si vous l'utilisez.", "Interface",
          regs=[(HKCU, ADV + r"\TaskbarDeveloperSettings", "TaskbarEndTask", 1, 0)]),
        T("thispc", UI, "Ouvrir l'Explorateur sur « Ce PC »",
          "Remplace la page d'accueil et ses fichiers récents.", "Ouverture plus directe vers les disques.",
          "Plus de fichiers récents à l'ouverture.", "Interface",
          regs=[(HKCU, ADV, "LaunchTo", 1, 2)], explorer=True),
        T("taskview_off", UI, "Masquer le bouton Vue des tâches",
          "Retire le bouton de la barre des tâches.", "Barre des tâches allégée.",
          "Utilisez Win+Tab à la place.", "Interface",
          regs=[(HKCU, ADV, "ShowTaskViewButton", 0, 1)]),
        T("wallpaper_q", UI, "Fond d'écran sans compression JPEG",
          "Windows recompresse le fond d'écran par défaut.", "Image plus nette.",
          "Fichier mis en cache un peu plus lourd. Réappliquez le fond ensuite.", "Visuel",
          regs=[(HKCU, r"Control Panel\Desktop", "JPEGImportQuality", 100, None)]),
        T("mouse_accel", GAME, "Désactiver l'accélération de la souris",
          "Le curseur suit exactement le mouvement de la main.", "Visée plus régulière dans les jeux.",
          "Sensation différente sur le bureau. Reconnexion nécessaire.", "Souris", rec="",
          regs=[(HKCU, MOUSE, "MouseSpeed", "0", "1"), (HKCU, MOUSE, "MouseThreshold1", "0", "6"),
                (HKCU, MOUSE, "MouseThreshold2", "0", "10")], reboot=True),
        T("game_mode", GAME, "Forcer le Mode Jeu",
          "Windows donne la priorité au jeu au premier plan.", "Moins d'interruptions pendant le jeu.",
          "Rarement, certains jeux ou logiciels de capture se comportent moins bien.", "Jeu", rec="u",
          regs=[(HKCU, r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, None)]),
        T("sticky_keys", GAME, "Désactiver le raccourci des touches rémanentes",
          "5 appuis sur Maj ouvrent une fenêtre d'accessibilité.", "Plus d'interruption en plein jeu.",
          "Le raccourci d'activation ne fonctionne plus. Reconnexion nécessaire.", "Clavier",
          regs=[(HKCU, r"Control Panel\Accessibility\StickyKeys", "Flags", "506", "510")], reboot=True),
        T("tailored", PRIV, "Désactiver les expériences personnalisées",
          "Microsoft adapte conseils et pubs à vos données de diagnostic.", "Moins de profilage.",
          "Conseils moins ciblés.", "Vie privée",
          regs=[(HKCU, CV + r"\Privacy", "TailoredExperiencesWithDiagnosticDataEnabled", 0, 1)]),
        T("edge_sidebar", PRIV, "Désactiver la barre latérale d'Edge",
          "Panneau avec Copilot et services web.", "Edge plus léger.",
          "Edge affiche « géré par votre organisation ».", "Edge", rec="",
          regs=[(HKLM, POL + r"\Edge", "HubsSidebarEnabled", 0, None)]),
        T("llmnr_off", NET, "Désactiver LLMNR",
          "Ancienne résolution de noms sur le réseau local, exploitable par un attaquant.",
          "Réseau public plus sûr.", "De vieux appareils peuvent ne plus être trouvés par leur nom.",
          "Sécurité", risk="mod", rec="",
          regs=[(HKLM, POL + r"\Windows NT\DNSClient", "EnableMulticast", 0, None)], reboot=True),
        T("autorun_off", CONF, "Désactiver l'exécution automatique des clés USB",
          "Empêche le lancement automatique depuis un support amovible.", "Protection contre les clés piégées.",
          "Il faut ouvrir les supports à la main.", "Sécurité",
          regs=[(HKLM, CV + r"\Policies\Explorer", "NoDriveTypeAutoRun", 255, None)], reboot=True),
        T("verbose_status", CONF, "Messages détaillés au démarrage et à l'arrêt",
          "Affiche l'étape en cours.", "Aide à repérer ce qui ralentit.", "Écrans un peu plus bavards.",
          "Diagnostic", rec="d",
          regs=[(HKLM, CV + r"\Policies\System", "VerboseStatus", 1, None)]),
        T("bsod_details", CONF, "Détails techniques sur les écrans bleus",
          "Affiche les paramètres du plantage.", "Diagnostic plus facile.", "Écran bleu plus technique.",
          "Diagnostic", rec="d",
          regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\CrashControl", "DisplayParameters", 1, 0)]),
        T("dev_mode", DEV, "Activer le mode développeur",
          "Autorise les liens symboliques sans admin et l'installation d'apps hors Store.",
          "Outils de développement plus simples.", "Sécurité un peu réduite.", "Dev", risk="mod", rec="", only="d",
          regs=[(HKLM, "SOFTWARE\\" + r"Microsoft\Windows\CurrentVersion\AppModelUnlock",
                 "AllowDevelopmentWithoutDevLicense", 1, 0)]),
        T("svc_insider", SVC, "Désactiver le service Windows Insider",
          "Sert uniquement aux versions de test de Windows.", "Un service en moins.",
          "Impossible de rejoindre le programme Insider.", "Services", rec="ud", svcs=[("wisvc", "demand")]),
        T("svc_phone", SVC, "Désactiver le service téléphonique (PhoneSvc)",
          "Gère la téléphonie sur l'appareil.", "Un service en moins.",
          "Mobile connecté peut perdre les appels.", "Services", risk="mod", rec="",
          svcs=[("PhoneSvc", "demand")]),
        T("svc_pay", SVC, "Désactiver les services de paiement et NFC",
          "Portefeuille Windows et paiements sans contact.", "Deux services en moins.",
          "Paiement NFC indisponible.", "Services", rec="",
          svcs=[("SEMgrSvc", "demand"), ("WalletService", "demand")]),
    ]


def build_tweaks():
    ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
    CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
    POL_SYS = r"SOFTWARE\Policies\Microsoft\Windows\System"
    cdm_values = ["SystemPaneSuggestionsEnabled", "SubscribedContent-338387Enabled",
                  "SubscribedContent-338388Enabled", "SubscribedContent-338389Enabled",
                  "SubscribedContent-310093Enabled", "SubscribedContent-353694Enabled",
                  "SubscribedContent-353696Enabled", "SilentInstalledAppsEnabled",
                  "SoftLandingEnabled", "RotatingLockScreenOverlayEnabled", "ContentDeliveryAllowed"]
    MEM = "Libérer de la mémoire (RAM)"
    NET = "Réseau et latence"
    PRIV = "Vie privée et télémétrie"
    STAB = "Stabilité et disque"
    UI = "Fluidité et interface"
    CONF = "Confort et sécurité"
    DEV = "Développeur"
    SVC = "Services Windows optionnels"

    SUB_DISK = "0012ee47-9041-4b5d-9b77-535fba8b1442"
    SET_DISK = "6738e2c4-e8a5-4a42-b16a-e040e769756e"

    return [
        # ------------------------------------------------------------ RAM
        Tweak("sysmain", MEM, "Désactiver SysMain (Superfetch)",
              "SysMain devine quelles applications vous allez ouvrir et les charge d'avance en mémoire. "
              "C'était utile avec les anciens disques durs ; sur un SSD, c'est du travail inutile qui occupe de la RAM.",
              "Plus de RAM libre et moins d'activité disque en arrière-plan.",
              "Sur un disque dur classique (HDD), vos applications s'ouvriront plus lentement.",
              "RAM", risk="mod", svcs=[("SysMain", "auto")]),
        Tweak("wsearch", MEM, "Désactiver l'indexation de la recherche (Windows Search)",
              "Windows parcourt en permanence vos fichiers pour construire un index, afin que la recherche du menu "
              "Démarrer soit rapide. Ce travail consomme de la RAM et du disque.",
              "Moins de RAM et de disque utilisés en arrière-plan, surtout si vous avez beaucoup de fichiers.",
              "La recherche de fichiers (menu Démarrer, Explorateur) devient plus lente.",
              "RAM", risk="mod", rec="d", svcs=[("WSearch", "delayed-auto")]),
        Tweak("bgapps", MEM, "Bloquer les applications en arrière-plan",
              "Beaucoup d'applications du Microsoft Store (Météo, Cartes, Mail, Photos…) continuent de tourner "
              "en cachette même quand vous ne les utilisez pas.",
              "Moins de processus invisibles : moins de RAM et de batterie consommées.",
              "Ces applications n'affichent plus de notifications tant que vous ne les ouvrez pas.",
              "RAM", risk="mod",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy", "LetAppsRunInBackground", 2, None)]),
        Tweak("widgets", MEM, "Supprimer le panneau Widgets / Actualités",
              "Le panneau météo et actualités de la barre des tâches charge un navigateur caché (WebView) "
              "qui reste en mémoire en permanence.",
              "Libère de la RAM et supprime les processus msedgewebview2 associés.",
              "Plus de météo ni d'actualités en un clic dans la barre des tâches.",
              "RAM", explorer=True,
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Dsh", "AllowNewsAndInterests", 0, None)]),
        Tweak("copilot_off", MEM, "Désactiver Microsoft Copilot et son préchargement",
              "Windows intègre Copilot à la barre des tâches et précharge des composants web en mémoire.",
              "Moins de RAM utilisée en arrière-plan et suppression de l'icône Copilot.",
              "L'assistant Copilot intégré à Windows n'est plus accessible.",
              "RAM", explorer=True,
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1, None)]),
        Tweak("gamedvr", MEM, "Désactiver l'enregistrement de jeu Xbox (Game DVR)",
              "Windows peut enregistrer vos parties en arrière-plan pour pouvoir sauvegarder « les 30 dernières "
              "secondes » à la demande.",
              "Moins de RAM et de GPU utilisés pendant le jeu.",
              "Le raccourci Win+G et la sauvegarde des derniers instants ne marchent plus (OBS, NVIDIA ShadowPlay "
              "et les autres outils continuent de fonctionner).",
              "RAM",
              regs=[(HKCU, r"System\GameConfigStore", "GameDVR_Enabled", 0, 1),
                    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0, 1)]),
        Tweak("svcmisc", MEM, "Arrêter 3 services inutiles (cartes hors-ligne, démo magasin, partage multimédia)",
              "Trois petits services Windows que presque personne n'utilise : le téléchargement de cartes "
              "hors-ligne, le mode démonstration des magasins et le partage de vidéos/musiques sur le réseau.",
              "Quelques processus en moins en arrière-plan.",
              "Plus de cartes hors-ligne ni de partage multimédia sur votre réseau local.",
              "RAM", svcs=[("MapsBroker", "delayed-auto"), ("RetailDemo", "demand"), ("WMPNetworkSvc", "demand")]),
        Tweak("wer", MEM, "Désactiver l'envoi des rapports d'erreurs à Microsoft",
              "Quand un programme plante, Windows prépare un rapport de plantage et l'envoie à Microsoft.",
              "Un service et des envois en arrière-plan en moins.",
              "Microsoft ne reçoit plus vos rapports de plantage. Cela n'affecte pas le fonctionnement du PC.",
              "RAM", svcs=[("WerSvc", "demand")],
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled", 1, None)]),
        Tweak("edge", MEM, "Empêcher Edge de rester en mémoire",
              "Même si vous utilisez un autre navigateur, Microsoft Edge se précharge au démarrage de Windows et "
              "reste actif en arrière-plan pour s'ouvrir plus vite.",
              "Libère de la RAM (processus msedge.exe en moins) et allège un peu le démarrage de Windows.",
              "Edge met une à deux secondes de plus à s'ouvrir, et affiche « géré par votre organisation » "
              "dans ses paramètres (sans conséquence).",
              "RAM",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "StartupBoostEnabled", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "BackgroundModeEnabled", 0, None)]),
        Tweak("chrome_bg", MEM, "Empêcher Google Chrome de rester actif après fermeture",
              "Par défaut, Chrome continue d'exécuter des extensions et processus en arrière-plan même lorsque "
              "toutes ses fenêtres sont fermées.",
              "Libère toute la RAM occupée par Chrome dès que vous fermez le navigateur.",
              "Les notifications web Chrome n'arrivent plus quand le navigateur est fermé.",
              "RAM",
              regs=[(HKLM, r"SOFTWARE\Policies\Google\Chrome", "BackgroundModeEnabled", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Google\Chrome", "StartupBoostEnabled", 0, None)]),
        Tweak("office_telemetry", MEM, "Désactiver la télémétrie en arrière-plan de Microsoft Office",
              "Les applications Office (Word, Excel, Outlook) collectent et envoient régulièrement des journaux "
              "d'utilisation en arrière-plan.",
              "Moins d'activité disque, réseau et mémoire liée à Office.",
              "Rien de visible dans Word ou Excel.",
              "RAM",
              regs=[(HKCU, r"Software\Policies\Microsoft\office\16.0\osm", "Enablelogging", 0, None),
                    (HKCU, r"Software\Policies\Microsoft\office\16.0\osm", "EnableUpload", 0, None)]),
        Tweak("prefetch_boot", MEM, "Limiter Prefetch au démarrage uniquement",
              "Windows met en cache sur le disque et en mémoire les traces de lancement de tous les programmes, "
              "ce qui est superflu avec un SSD rapide.",
              "Allège la gestion mémoire du système sur SSD.",
              "Rien de perceptible sur SSD.",
              "RAM", rec="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters",
                     "EnablePrefetcher", 2, 3)]),
        Tweak("clear_pagefile_off", MEM, "Ne pas vider le fichier d'échange à l'arrêt du PC",
              "Si une stratégie de sécurité force l'effacement du fichier pagefile.sys à chaque arrêt, Windows met "
              "plusieurs minutes à s'éteindre.",
              "Garantit un arrêt rapide du PC.",
              "Rien pour un usage domestique ou développement courant.",
              "Disque",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
                     "ClearPageFileAtShutdown", 0, None)]),
        Tweak("storagesense_off", MEM, "Désactiver l'Assistant Stockage automatique",
              "Windows analyse périodiquement vos disques en arrière-plan pour nettoyer automatiquement certains "
              "fichiers temporaires.",
              "Évite les scans disque imprévus (vous gardez le contrôle via l'onglet Nettoyage).",
              "Le nettoyage automatique de la corbeille/temporaires par Windows ne se fait plus tout seul.",
              "Disque", rec="",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy",
                     "01", 0, 1)]),

        # ------------------------------------------------------------ Réseau
        Tweak("tcp_nodelay", NET, "Réduire la latence réseau (désactiver l'algorithme de Nagle)",
              "Par défaut, Windows regroupe plusieurs petits paquets TCP avant de les envoyer (TcpAckFrequency / "
              "TCPNoDelay), ajoutant jusqu'à 200 ms de délai.",
              "Réduit le ping et améliore la réactivité dans les jeux en ligne, le SSH et les appels vidéo.",
              "Très légère augmentation du trafic d'acquittement réseau.",
              "Réseau", rec="d",
              fn_on=lambda: _set_tcp_low_latency(True),
              fn_off=lambda: _set_tcp_low_latency(False),
              detect=_tcp_low_latency_state),
        Tweak("wpad_off", NET, "Désactiver la détection automatique de proxy (WPAD)",
              "À chaque connexion réseau, Windows cherche un serveur proxy automatique sur votre réseau local, "
              "ralentissant le premier chargement des sites.",
              "Connexions web plus rapides et sollicitation réduite du service WinHttpAutoProxySvc.",
              "À garder activé uniquement si votre entreprise utilise un proxy automatique WPAD.",
              "Réseau",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings", "AutoDetect", 0, 1)]),
        Tweak("teredo_off", NET, "Désactiver les tunnels IPv6 anciens (Teredo / ISATAP)",
              "Windows maintient des interfaces virtuelles pour encapsuler de l'IPv6 dans de l'IPv4, inutiles sur "
              "les connexions modernes (et conserve l'IPv6 natif).",
              "Simplifie la pile réseau et évite des requêtes de résolution inutiles.",
              "Certains anciens jeux Xbox/Microsoft utilisant Teredo pour le multijoueur peer-to-peer peuvent "
              "nécessiter sa réactivation.",
              "Réseau", rec="d", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters", "DisabledComponents", 0x01, 0)]),

        # ------------------------------------------------------------ vie privée
        Tweak("telemetry", PRIV, "Limiter la télémétrie (envoi de données à Microsoft)",
              "Windows envoie régulièrement à Microsoft des informations sur la façon dont vous utilisez votre PC "
              "et sur les plantages rencontrés.",
              "Moins de trafic réseau, de processus et de données qui quittent votre PC.",
              "Rien de visible.",
              "Vie privée", svcs=[("DiagTrack", "auto"), ("dmwappushservice", "demand")],
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", 0, None)]),
        Tweak("copilot_recall_off", PRIV, "Désactiver Windows Recall (captures d'écran IA)",
              "La fonctionnalité Recall enregistre régulièrement des captures de votre écran pour permettre une "
              "recherche par IA, sollicitant CPU, NPU, RAM et disque.",
              "Protège la confidentialité de votre écran et économise beaucoup de ressources.",
              "La recherche dans l'historique visuel Recall est désactivée.",
              "Vie privée / RAM",
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1, None)]),
        Tweak("ads", PRIV, "Supprimer publicités et suggestions Windows",
              "Windows affiche des « suggestions » : applications sponsorisées dans le menu Démarrer, astuces, "
              "offres, et réinstalle parfois des applis tout seul.",
              "Un menu Démarrer propre et moins de téléchargements en arrière-plan.",
              "Rien de visible.",
              "Vie privée",
              regs=[(HKCU, CDM, v, 0, 1) for v in cdm_values] +
                   [(HKCU, ADV, "Start_IrisRecommendations", 0, 1),
                    (HKCU, ADV, "ShowSyncProviderNotifications", 0, 1),
                    (HKCU, r"Software\Microsoft\Windows\CurrentVersion\UserProfileEngagement",
                     "ScoobeSystemSettingEnabled", 0, 1)]),
        Tweak("websearch", PRIV, "Retirer la recherche Internet (Bing) du menu Démarrer",
              "Quand vous tapez dans le menu Démarrer, Windows envoie aussi votre texte à Bing.",
              "Une recherche plus rapide et plus privée, limitée à vos fichiers et applications.",
              "Les résultats Internet n'apparaissent plus dans le menu Démarrer.",
              "Vie privée", explorer=True,
              regs=[(HKCU, r"Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", 1, None)]),
        Tweak("adid", PRIV, "Désactiver l'identifiant publicitaire",
              "Windows vous attribue un identifiant unique que les applications utilisent pour vous montrer des "
              "publicités ciblées.",
              "Moins de pistage publicitaire.",
              "Les pubs dans les applications restent, mais sont moins personnalisées.",
              "Vie privée",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0, 1)]),
        Tweak("activity", PRIV, "Désactiver l'historique d'activité (Timeline)",
              "Windows garde la trace des fichiers et applications que vous ouvrez, pour vous les faire retrouver "
              "sur d'autres appareils.",
              "Moins de collecte de données et d'écritures sur le disque.",
              "Vous ne retrouvez plus votre activité passée sur vos autres appareils.",
              "Vie privée",
              regs=[(HKLM, POL_SYS, "EnableActivityFeed", 0, None),
                    (HKLM, POL_SYS, "PublishUserActivities", 0, None),
                    (HKLM, POL_SYS, "UploadUserActivities", 0, None)]),
        Tweak("clipboard_sync_off", PRIV, "Désactiver l'historique et la synchronisation cloud du presse-papiers",
              "Le service cbdhsvc garde en mémoire tout ce que vous copiez (texte, images) et peut l'envoyer sur "
              "les serveurs Microsoft.",
              "Allège le service utilisateur du presse-papiers et évite l'envoi de vos copier-coller.",
              "Le raccourci Win+V n'affiche plus l'historique des éléments copiés.",
              "Vie privée / RAM", rec="",
              regs=[(HKLM, POL_SYS, "AllowCrossDeviceClipboard", 0, None),
                    (HKLM, POL_SYS, "AllowClipboardHistory", 0, None)]),
        Tweak("tracking", PRIV, "Ne plus suivre les applications les plus utilisées",
              "Windows compte quelles applications vous lancez pour remplir la liste « les plus utilisées ».",
              "Moins de pistage local.",
              "La liste « Les plus utilisées » du menu Démarrer disparaît.",
              "Vie privée", regs=[(HKCU, ADV, "Start_TrackProgs", 0, 1)]),
        Tweak("inputpers", PRIV, "Arrêter la collecte de ce que vous tapez et écrivez",
              "Windows apprend de votre frappe et de votre écriture manuscrite pour améliorer ses suggestions.",
              "Moins de données personnelles collectées.",
              "Les suggestions de mots s'améliorent moins avec le temps.",
              "Vie privée",
              regs=[(HKCU, r"Software\Microsoft\Input\TIPC", "Enabled", 0, 1),
                    (HKCU, r"Software\Microsoft\InputPersonalization", "RestrictImplicitInkCollection", 1, 0),
                    (HKCU, r"Software\Microsoft\InputPersonalization", "RestrictImplicitTextCollection", 1, 0)]),
        Tweak("stats", PRIV, "Quitter les programmes de statistiques d'usage (CEIP)",
              "Programmes d'« amélioration de l'expérience » qui envoient à Microsoft des statistiques sur les "
              "logiciels installés et leur usage.",
              "Moins de collecte et de tâches en arrière-plan.",
              "Rien de visible.",
              "Vie privée",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\SQMClient\Windows", "CEIPEnable", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppCompat", "AITEnable", 0, None),
                    (HKLM, r"SOFTWARE\Policies\Microsoft\Windows\AppCompat", "DisableInventory", 1, None)]),
        Tweak("feedback", PRIV, "Désactiver les demandes d'avis de Windows",
              "De temps en temps, Windows affiche une fenêtre pour vous demander votre avis.",
              "Plus de fenêtres intempestives.",
              "Rien.",
              "Vie privée", regs=[(HKCU, r"Software\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod", 0, None)]),
        Tweak("speech", PRIV, "Désactiver la reconnaissance vocale en ligne",
              "La dictée vocale de Windows envoie votre voix aux serveurs de Microsoft pour la transcrire.",
              "Votre voix n'est plus envoyée sur Internet.",
              "La dictée vocale en ligne (Win+H) ne fonctionne plus.",
              "Vie privée", risk="mod", rec="",
              regs=[(HKCU, r"Software\Microsoft\Speech_OneCore\Settings\OnlineSpeechPrivacy", "HasAccepted", 0, None)]),
        Tweak("location", PRIV, "Désactiver le service de localisation",
              "Permet à Windows et aux applications de connaître votre position (Wi-Fi, GPS).",
              "Plus de vie privée, et un service en moins.",
              "Météo, cartes et « Localiser mon appareil » ne trouvent plus votre position.",
              "Vie privée", risk="mod", rec="", svcs=[("lfsvc", "demand")]),
        Tweak("find_my_device_off", PRIV, "Désactiver « Localiser mon appareil »",
              "Windows envoie périodiquement la position du PC à votre compte Microsoft.",
              "Moins d'activité réseau en arrière-plan.",
              "Impossible de localiser ou verrouiller le PC à distance depuis votre compte Microsoft.",
              "Vie privée", risk="mod", rec="",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\FindMyDevice", "AllowFindMyDevice", 0, None)]),

        # ------------------------------------------------------------ stabilité / disque
        Tweak("faststart", STAB, "Désactiver le démarrage rapide",
              "Quand vous cliquez sur « Arrêter », Windows ne s'éteint pas vraiment : il garde une partie de lui-même "
              "en mémoire pour redémarrer plus vite. Avec le temps, des erreurs et de la mémoire mal libérée "
              "s'accumulent.",
              "Un vrai arrêt à chaque fois : le PC repart propre, avec toute la RAM libre et moins de bugs étranges.",
              "Le démarrage prend quelques secondes de plus.",
              "Stabilité", reboot=True,
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled", 0, 1)]),
        Tweak("noreboot", STAB, "Empêcher Windows de redémarrer tout seul",
              "Après une mise à jour, Windows peut redémarrer votre PC de lui-même, même quand vous travaillez.",
              "Plus de travail perdu à cause d'un redémarrage surprise.",
              "C'est à vous de penser à redémarrer pour terminer les mises à jour.",
              "Stabilité",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
                     "NoAutoRebootWithLoggedOnUsers", 1, None)]),
        Tweak("maint_wake_off", STAB, "Empêcher la maintenance Windows de réveiller le PC",
              "Windows peut sortir votre ordinateur de veille la nuit pour exécuter ses tâches planifiées.",
              "Plus de réveils intempestifs du PC en veille.",
              "La maintenance s'exécutera uniquement lorsque le PC est déjà allumé.",
              "Stabilité",
              regs=[(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance", "WakeUp", 0, None)]),
        Tweak("disk_sleep_off", STAB, "Empêcher la mise en veille des disques durs",
              "Windows arrête la rotation des disques secondaires après 20 minutes d'inactivité, provoquant un gel "
              "de 2 à 5 secondes lors de leur réveil.",
              "Accès immédiat à tous vos disques sans micro-blocages de l'Explorateur.",
              "Consommation légèrement supérieure si vous avez un disque dur mécanique secondaire.",
              "Disque", rec="d",
              cmd_on=["cmd", "/c", "powercfg -change -disk-timeout-ac 0 && powercfg -change -disk-timeout-dc 0"],
              cmd_off=["cmd", "/c", "powercfg -change -disk-timeout-ac 20 && powercfg -change -disk-timeout-dc 10"],
              detect=lambda: _power_ac_val(SUB_DISK, SET_DISK) == 0),
        Tweak("hibernate", STAB, "Désactiver l'hibernation",
              "L'hibernation éteint le PC en copiant tout ce qui est ouvert (applications, documents) dans un gros "
              "fichier sur le disque, hiberfil.sys. Au rallumage, vous retrouvez tout comme avant. Ce fichier prend "
              "environ 40 % de la taille de votre RAM.",
              "Libère plusieurs Go d'espace disque (pas de la RAM, du stockage).",
              "Plus d'hibernation (la mise en veille normale continue de marcher) et le démarrage rapide est aussi "
              "désactivé. À éviter sur un portable si vous utilisez l'hibernation.",
              "Disque", risk="mod", rec="", reboot=True,
              cmd_on=["powercfg", "/h", "off"], cmd_off=["powercfg", "/h", "on"],
              detect=lambda: reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled") == 0),
        Tweak("drivers", STAB, "Ne plus laisser Windows Update changer vos pilotes",
              "Windows remplace parfois vos pilotes (carte graphique, Wi-Fi…) par une version générique ou plus "
              "récente qui peut causer des écrans noirs ou des plantages.",
              "Moins de plantages après les mises à jour : vous gardez les pilotes qui fonctionnent.",
              "C'est à vous d'installer les nouveaux pilotes (site de NVIDIA, AMD ou du constructeur du PC).",
              "Stabilité", risk="mod", rec="",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate",
                     "ExcludeWUDriversInQualityUpdate", 1, None)]),
        Tweak("dopt", STAB, "Arrêter le partage de mises à jour avec d'autres PC",
              "Par défaut, Windows peut envoyer des morceaux de ses mises à jour à d'autres ordinateurs sur "
              "Internet, un peu comme le torrent.",
              "Économise votre connexion Internet et du travail en arrière-plan.",
              "Rien de visible.",
              "Réseau",
              regs=[(HKLM, r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization", "DODownloadMode", 0, None)]),
        Tweak("lastaccess", STAB, "Réduire les écritures inutiles sur le disque",
              "Windows note la date de dernier accès de chaque fichier que vous ouvrez, ce qui provoque des écritures "
              "constantes sur le disque.",
              "Moins d'usure du SSD et un disque un peu plus réactif.",
              "Rien de visible (l'Explorateur n'affiche plus la date de dernier accès).",
              "Disque", cmd_on=["fsutil", "behavior", "set", "disablelastaccess", "1"],
              cmd_off=["fsutil", "behavior", "set", "disablelastaccess", "2"], detect=_lastaccess_disabled),
        Tweak("ntfs_8dot3_off", STAB, "Désactiver les noms de fichiers courts MS-DOS (8.3)",
              "Pour compatibilité avec les programmes des années 1990, NTFS génère un second nom court pour chaque "
              "fichier créé.",
              "Accélère nettement les opérations sur de grands dossiers (node_modules, dépôts Git, compilations).",
              "Seuls d'éventuels logiciels MS-DOS 16 bits très anciens pourraient être affectés.",
              "Disque", rec="d",
              cmd_on=["fsutil", "behavior", "set", "disable8dot3", "1"],
              cmd_off=["fsutil", "behavior", "set", "disable8dot3", "0"],
              detect=lambda: reg_get(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem",
                                     "NtfsDisable8dot3NameCreation") == 1),

        # ------------------------------------------------------------ interface
        Tweak("transparency", UI, "Désactiver la transparence",
              "Les effets de verre dépoli (barre des tâches, menus) obligent Windows à recalculer l'image en "
              "permanence.",
              "Moins de RAM et de GPU utilisés par le gestionnaire de fenêtres (dwm.exe), interface plus réactive.",
              "Menus et barre des tâches deviennent opaques : c'est le seul changement visible.",
              "RAM",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                     "EnableTransparency", 0, 1)]),
        Tweak("animations", UI, "Réduire les animations des fenêtres",
              "Les fenêtres s'animent quand elles s'ouvrent, se réduisent ou se ferment.",
              "Une interface plus nerveuse, sans attente.",
              "C'est moins « joli » : les fenêtres apparaissent instantanément. Nécessite de redémarrer.",
              "Fluidité", rec="u", reboot=True,
              regs=[(HKCU, r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "0", "1"),
                    (HKCU, ADV, "TaskbarAnimations", 0, 1)]),
        Tweak("menu_delay_zero", UI, "Accélérer l'ouverture des sous-menus (20 ms)",
              "Windows attend volontairement 400 millisecondes avant d'afficher un sous-menu au survol de la souris.",
              "Navigation beaucoup plus vive dans les menus contextuels et l'Explorateur.",
              "Rien.",
              "Fluidité",
              regs=[(HKCU, r"Control Panel\Desktop", "MenuShowDelay", "20", "400")]),
        Tweak("lockscreen_blur_off", UI, "Désactiver l'effet de flou sur l'écran de connexion",
              "L'effet acrylique floute l'image de fond à l'ouverture de session.",
              "Affichage plus rapide du champ de mot de passe.",
              "L'arrière-plan de connexion reste net au lieu d'être flouté.",
              "Fluidité",
              regs=[(HKLM, POL_SYS, "DisableAcrylicBackgroundOnLogon", 1, None)]),
        Tweak("searchhl", UI, "Retirer les illustrations de la barre de recherche",
              "La barre de recherche affiche des images et des événements du jour (« faits marquants ») "
              "téléchargés depuis Internet.",
              "Moins de réseau et de travail pour la recherche.",
              "La barre de recherche redevient classique.",
              "Fluidité", explorer=True,
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\SearchSettings",
                     "IsDynamicSearchBoxEnabled", 0, 1)]),
        Tweak("aeropeek", UI, "Désactiver l'aperçu au survol de la barre des tâches",
              "Quand vous survolez une vignette dans la barre des tâches, Windows affiche la fenêtre en grand.",
              "Un peu moins de travail pour le gestionnaire de fenêtres.",
              "Plus d'aperçu en grand au survol.",
              "Fluidité", rec="u",
              regs=[(HKCU, r"Software\Microsoft\Windows\DWM", "EnableAeroPeek", 0, 1)]),
        Tweak("snap_assist_off", UI, "Désactiver les suggestions d'ancrage de fenêtres (Snap Assist)",
              "Quand vous collez une fenêtre sur un côté de l'écran, Windows affiche toutes les autres fenêtres "
              "en miniature pour vous proposer de remplir l'autre moitié.",
              "Moins de calculs graphiques lors du déplacement des fenêtres.",
              "Vous placez manuellement la seconde fenêtre.",
              "Fluidité", rec="",
              regs=[(HKCU, ADV, "SnapAssist", 0, 1)]),
        Tweak("startdelay", UI, "Supprimer le délai de lancement des applications au démarrage",
              "Windows attend plusieurs secondes avant de lancer vos programmes de démarrage, pour ne pas ralentir "
              "l'ouverture de session.",
              "Vos applications de démarrage s'ouvrent plus tôt.",
              "Si vous gardez beaucoup d'applications au démarrage, l'ouverture de session paraît plus chargée.",
              "Fluidité", rec="",
              regs=[(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Serialize",
                     "StartupDelayInMSec", 0, None)]),

        # ------------------------------------------------------------ confort / sécurité
        Tweak("fileext", CONF, "Afficher les extensions de fichiers",
              "Windows cache la fin des noms de fichiers (.pdf, .exe, .docx).",
              "Vous voyez le vrai type de chaque fichier, ce qui protège des pièges du genre facture.pdf.exe.",
              "Rien.",
              "Sécurité", explorer=True, regs=[(HKCU, ADV, "HideFileExt", 0, 1)]),
        Tweak("hidden", CONF, "Afficher les fichiers cachés",
              "Certains dossiers et fichiers sont invisibles par défaut.",
              "Vous voyez tout ce que contient votre disque.",
              "Vous pouvez supprimer un fichier important par erreur : à utiliser avec prudence.",
              "Confort", risk="mod", rec="", explorer=True, regs=[(HKCU, ADV, "Hidden", 1, 2)]),

        # ------------------------------------------------------------ développeur
        Tweak("longpaths", DEV, "Autoriser les chemins de fichiers très longs",
              "Windows refuse par défaut les chemins de plus de 260 caractères, fréquents avec node_modules.",
              "Fini les erreurs « chemin trop long » dans les builds et les copies.",
              "Rien.",
              "Confort", rec="d", reboot=True, only="d",
              regs=[(HKLM, r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled", 1, 0)]),

        # ------------------------------------------------------------ services optionnels
        Tweak("svc_fax", SVC, "Désactiver le service de télécopie (Fax)",
              "Service permettant d'envoyer et recevoir des fax via un modem.",
              "Un service inutile en moins.",
              "Plus d'envoi de fax matériel.",
              "Services", risk="safe", rec="ud", svcs=[("Fax", "demand")]),
        Tweak("svc_tapi", SVC, "Désactiver le service de téléphonie (TapiSrv)",
              "Gère les anciens modems téléphoniques et lignes commutées.",
              "Un service hérité en moins.",
              "Inutile sauf logiciel de téléphonie analogique spécifique.",
              "Services", risk="safe", rec="ud", svcs=[("TapiSrv", "demand")]),
        Tweak("svc_remote_reg", SVC, "Désactiver le Registre à distance (RemoteRegistry)",
              "Permet à un administrateur réseau de modifier le registre de ce PC à distance.",
              "Renforce la sécurité et supprime un service.",
              "Rien sur un PC personnel.",
              "Sécurité", risk="safe", rec="ud", svcs=[("RemoteRegistry", "demand")]),
        Tweak("svc_wpc", SVC, "Désactiver le Contrôle parental Windows (WpcMonSvc)",
              "Surveille les limites de temps d'écran et restrictions familiales.",
              "Un service de surveillance en moins.",
              "Le contrôle parental Microsoft Family ne s'applique plus sur ce PC.",
              "Services", risk="safe", rec="ud", svcs=[("WpcMonSvc", "demand")]),
        Tweak("svc_smartcard", SVC, "Désactiver les services de carte à puce",
              "Gère les lecteurs physiques de cartes à puce (badges d'entreprise, cartes bancaires).",
              "Deux services en moins.",
              "À garder activé si vous utilisez un lecteur de carte à puce ou carte Vitale.",
              "Services", risk="safe", rec="ud", svcs=[("SCardSvr", "demand"), ("ScDeviceEnum", "demand")]),
        Tweak("svc_xbox", SVC, "Désactiver les 4 services Xbox (Live, sauvegardes, accessoires)",
              "Services gérant la connexion au réseau Xbox Live, les sauvegardes cloud et manettes sans fil Xbox.",
              "Quatre services en moins en arrière-plan.",
              "Les jeux Microsoft Store / Game Pass ne pourront plus se connecter à votre compte Xbox.",
              "Services", risk="safe", rec="",
              svcs=[("XblAuthManager", "demand"), ("XblGameSave", "demand"),
                    ("XboxGipSvc", "demand"), ("XboxNetApiSvc", "demand")]),
        Tweak("svc_biometric", SVC, "Désactiver le service biométrique Windows (WbioSrvc)",
              "Gère les lecteurs d'empreintes digitales et la reconnaissance faciale Windows Hello.",
              "Un service et un processus en moins si votre PC n'a pas de capteur biométrique.",
              "Connexion par empreinte ou visage désactivée (le code PIN et le mot de passe fonctionnent toujours).",
              "Services", risk="mod", rec="", svcs=[("WbioSrvc", "demand")]),
        Tweak("svc_pcasvc", SVC, "Désactiver l'Assistant Compatibilité des programmes (PcaSvc)",
              "Surveille les anciens installeurs pour proposer un mode de compatibilité Windows XP/7.",
              "Moins de surveillance d'exécution en arrière-plan.",
              "Les anciens programmes ne basculent plus automatiquement en mode compatibilité.",
              "Services", risk="mod", rec="", svcs=[("PcaSvc", "auto")]),
        Tweak("spooler", SVC, "Désactiver le spouleur d'impression (Spooler)",
              "Le service qui gère les imprimantes tourne en permanence, même si vous n'avez pas d'imprimante.",
              "Un service en moins, et une porte souvent visée par des attaques fermée.",
              "Vous ne pouvez plus imprimer (ni « Imprimer en PDF ») tant que ce n'est pas restauré.",
              "Services", risk="adv", rec="", svcs=[("Spooler", "auto")]),
    ] + build_extra_tweaks()
