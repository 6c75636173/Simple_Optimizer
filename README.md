# RAM & CPU Optimizer

Application Windows pour surveiller et régler votre PC, avec la stabilité comme priorité.

## Fonctionnalités

- Suivi et libération de la mémoire, gestion des processus et du processeur
- Analyse, historique et diagnostic
- Gestion du démarrage et des applications
- Tweaks Windows et nettoyage
- Analyse de l'espace disque et optimisation des lecteurs (TRIM ou défragmentation)
- Interface au style iOS, en thème sombre ou clair (Pillow requis pour les boutons arrondis et les interrupteurs)

## Créer l'exécutable

1. Installez [Python 3](https://www.python.org/downloads/) en cochant « Add python.exe to PATH ».
2. Double-cliquez sur `build.bat` (une connexion Internet est nécessaire).
3. Récupérez `RamOptimizer.exe` dans le dossier `dist`.

L'exécutable fonctionne sans installation de Python. Il demande les droits administrateur à chaque lancement manuel.

## Lancer au démarrage de Windows

1. Placez d'abord `RamOptimizer.exe` dans son emplacement définitif, de préférence `C:\Program Files\RamOptimizer\`.
2. Ouvrez l'application et cochez « Lancer au démarrage de Windows ».

L'application crée alors une tâche planifiée : elle démarre à l'ouverture de votre session, avec les droits administrateur et sans fenêtre de confirmation. Décochez la case pour supprimer la tâche. Ce choix vous appartient : rien n'est activé par défaut.

Si vous déplacez l'exécutable, décochez puis recochez la case. Évitez un dossier comme Téléchargements : un autre programme pourrait y remplacer le fichier et obtenir ainsi les droits administrateur.

La case suppose que votre compte Windows est lui-même administrateur.

## Lancer depuis le code source

```
python -m pip install -r requirements.txt
python main.py
```

## Précautions

- Créez un point de restauration avant d'appliquer des tweaks.
- Vérifiez chaque élément avant de le supprimer. La corbeille doit être vidée pour libérer l'espace.
- Un antivirus peut signaler à tort un exécutable créé avec PyInstaller. Ne l'autorisez que si vous l'avez construit vous-même à partir d'un code que vous connaissez.
- Pour changer de thème, choisissez-le puis quittez complètement l'application avant de la relancer.

## Structure

- `main.py` : point d'entrée
- `ramopt/` : modules de l'application (les fichiers `ui_*.py` contiennent l'interface)
- `build.bat` : création de l'exécutable
