import os
import subprocess
import time

from .core import _NOWIN

# ---- outils ---------------------------------------------------------------------
def _ps(cmd):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                       text=True, encoding="oem", errors="replace", creationflags=_NOWIN)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def create_restore_point():
    rc, _o, _e = _ps("Checkpoint-Computer -Description 'RAM Optimizer' -RestorePointType MODIFY_SETTINGS")
    return rc == 0


def defender_list():
    rc, out, _e = _ps("(Get-MpPreference).ExclusionPath")
    return [ln.strip() for ln in out.splitlines() if ln.strip()] if rc == 0 else []


def defender_add(path):
    q = path.replace("'", "''")
    rc, _o, err = _ps("Add-MpPreference -ExclusionPath '" + q + "'")
    return rc == 0, err


def defender_remove(path):
    q = path.replace("'", "''")
    rc, _o, err = _ps("Remove-MpPreference -ExclusionPath '" + q + "'")
    return rc == 0, err


def clean_temp():
    freed, now = 0, time.time()
    dirs = {os.environ.get("TEMP"), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")}
    for d in filter(None, dirs):
        for root, subdirs, files in os.walk(d, topdown=False):
            for f in files:
                fp = os.path.join(root, f)
                try:
                    if now - os.path.getmtime(fp) < 3600:
                        continue
                    size = os.path.getsize(fp)
                    os.remove(fp)
                    freed += size
                except OSError:
                    pass
            for sd in subdirs:
                try:
                    os.rmdir(os.path.join(root, sd))
                except OSError:
                    pass
    return freed


# ---- applications préinstallées ---------------------------------------------------
APP_CATALOG = [
    ("Microsoft.549981C3F5F10", "Cortana", "safe", "Ancien assistant vocal de Microsoft, abandonné."),
    ("Clipchamp.Clipchamp", "Clipchamp", "safe", "Éditeur vidéo de Microsoft, rarement utilisé."),
    ("Microsoft.MicrosoftSolitaireCollection", "Solitaire Collection", "safe", "Jeux de cartes avec publicités."),
    ("*CandyCrush*", "Candy Crush", "safe", "Jeu sponsorisé préinstallé."),
    ("Microsoft.BingNews", "Actualités", "safe", "Flux d'actualités de Microsoft."),
    ("Microsoft.BingWeather", "Météo", "safe", "Application météo (la météo reste disponible sur Internet)."),
    ("Microsoft.BingFinance", "Finance", "safe", "Application de cours de bourse."),
    ("Microsoft.BingSports", "Sports", "safe", "Application de résultats sportifs."),
    ("Microsoft.BingSearch", "Recherche Bing", "safe", "Raccourci de recherche web de Microsoft."),
    ("Microsoft.GetHelp", "Obtenir de l'aide", "safe", "Assistance Microsoft intégrée, rarement utile."),
    ("Microsoft.Getstarted", "Astuces", "safe", "Conseils d'utilisation de Windows."),
    ("Microsoft.MicrosoftOfficeHub", "Microsoft 365 (raccourci)",
     "safe", "Simple raccourci vers Office. Word et Excel installés ne sont pas touchés."),
    ("Microsoft.WindowsFeedbackHub", "Hub de commentaires", "safe", "Envoi d'avis à Microsoft."),
    ("Microsoft.People", "Contacts", "safe", "Carnet d'adresses de Windows, peu utilisé."),
    ("Microsoft.WindowsMaps", "Cartes", "safe", "Application de cartes de Microsoft."),
    ("Microsoft.MixedReality.Portal", "Réalité mixte", "safe", "Pour casques de réalité virtuelle Microsoft."),
    ("Microsoft.Microsoft3DViewer", "Visionneuse 3D", "safe", "Affiche des modèles 3D."),
    ("Microsoft.Print3D", "Print 3D", "safe", "Impression 3D."),
    ("Microsoft.3DBuilder", "3D Builder", "safe", "Création de modèles 3D."),
    ("Microsoft.MSPaint", "Paint 3D", "safe", "Version 3D de Paint (le Paint classique reste installé)."),
    ("Microsoft.OneConnect", "Forfaits mobiles", "safe", "Achat de forfaits de données mobiles."),
    ("Microsoft.Wallet", "Portefeuille", "safe", "Ancien portefeuille de paiement."),
    ("Microsoft.PowerAutomateDesktop", "Power Automate", "safe", "Automatisation de tâches, rarement utilisée."),
    ("Disney.*", "Disney+", "safe", "Application de streaming préinstallée."),
    ("*Netflix*", "Netflix", "safe", "Application de streaming préinstallée."),
    ("*TikTok*", "TikTok", "safe", "Application sponsorisée préinstallée."),
    ("*Facebook*", "Facebook", "safe", "Application sponsorisée préinstallée."),
    ("*Instagram*", "Instagram", "safe", "Application sponsorisée préinstallée."),
    ("*Twitter*", "X / Twitter", "safe", "Application sponsorisée préinstallée."),
    ("*LinkedIn*", "LinkedIn", "safe", "Application sponsorisée préinstallée."),
    ("*PrimeVideo*", "Prime Video", "safe", "Application de streaming préinstallée."),
    ("*Duolingo*", "Duolingo", "safe", "Application sponsorisée préinstallée."),
    ("*AdobeExpress*", "Adobe Express", "safe", "Application sponsorisée préinstallée."),
    ("Microsoft.Todos", "Microsoft To Do", "mod", "Liste de tâches : gardez-la si vous l'utilisez."),
    ("Microsoft.MicrosoftStickyNotes", "Pense-bêtes", "mod", "Notes adhésives du bureau : gardez-les si vous les utilisez."),
    ("Microsoft.YourPhone", "Liaison avec le téléphone", "mod", "Synchronise votre téléphone Android/iPhone avec le PC."),
    ("Microsoft.ZuneMusic", "Lecteur multimédia", "mod", "Lecteur de musique de Windows : gardez-le si vous l'utilisez."),
    ("Microsoft.ZuneVideo", "Films et TV", "mod", "Lecteur vidéo de Windows : gardez-le si vous l'utilisez."),
    ("microsoft.windowscommunicationsapps", "Courrier et Calendrier", "mod",
     "Messagerie de Windows : gardez-la si vous l'utilisez."),
    ("Microsoft.OutlookForWindows", "Nouvel Outlook", "mod", "Messagerie Outlook : gardez-la si vous l'utilisez."),
    ("Microsoft.SkypeApp", "Skype", "mod", "Appels et messages Skype."),
    ("MicrosoftTeams", "Microsoft Teams (grand public)", "mod", "Visioconférence : gardez-la si vous l'utilisez."),
    ("MSTeams", "Microsoft Teams", "mod", "Visioconférence : gardez-la si vous l'utilisez."),
    ("Microsoft.Copilot", "Copilot", "mod", "Assistant IA de Microsoft."),
    ("Microsoft.Windows.DevHome", "Dev Home", "mod", "Tableau de bord pour développeurs."),
    ("SpotifyAB.SpotifyMusic", "Spotify (version Store)", "mod", "Gardez-le si vous écoutez de la musique avec."),
    ("Microsoft.GamingApp", "Application Xbox", "mod", "Nécessaire pour Game Pass et les jeux Microsoft Store."),
    ("Microsoft.XboxGamingOverlay", "Xbox Game Bar", "mod",
     "Barre de jeu (Win+G). Sans elle, Win+G peut afficher un message d'erreur."),
    ("Microsoft.XboxGameOverlay", "Xbox Game Overlay", "mod", "Surcouche de jeu Xbox."),
    ("Microsoft.Xbox.TCUI", "Xbox (interface)", "mod", "Fenêtres de connexion Xbox dans certains jeux."),
    ("Microsoft.XboxApp", "Xbox (ancienne)", "mod", "Ancienne application Xbox."),
]
