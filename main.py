"""
RAM Optimizer - optimiseur de mémoire et processeur Windows orienté STABILITÉ.

Installation :   pip install psutil pystray pillow
Lancement :      python ram_optimizer.py   (demande tout seul les droits admin via UAC)
Onglets :        Mémoire | Processus & CPU | Analyse | Historique | Démarrage | Tweaks | Applications | Nettoyage | Diagnostic
Persistance :    fermer la fenêtre = réduction dans la zone de notification ;
                 règles IFEO, tâches planifiées et tweaks registre persistent après redémarrage même app fermée.
"""
import ctypes
import sys

from ramopt.core import already_running, relaunch_as_admin
from ramopt.app import App

if __name__ == "__main__":
    relaunch_as_admin()
    if already_running():
        if "--tray" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(
                None, "RAM Optimizer est déjà lancé (icône dans la zone de notification).",
                "RAM Optimizer", 0x40)
        sys.exit(0)
    App().mainloop()
