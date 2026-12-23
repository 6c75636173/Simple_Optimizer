# RAM Optimizer (version WinUI 3)

Réécriture de RAM Optimizer en C# avec WinUI 3 : interface native de Windows 11, fenêtre translucide (Mica ou acrylique) et cartes arrondies inspirées du style « verre ».

## État d'avancement

| Fonction | État |
|---|---|
| Mémoire et processeur en direct, libération de la mémoire, libération automatique à un seuil choisi | Disponible |
| Température et charge du processeur et de la carte graphique, courbes, alertes de surchauffe | Disponible |
| Processus : tri, priorité, fin de tâche (processus système protégés) | Disponible |
| Analyse de l'espace disque, corbeille, optimisation (TRIM ou défragmentation) | Disponible |
| Nettoyage (temporaires, caches, corbeille, etc.) | Disponible |
| Démarrage : programmes et services lancés avec Windows | Disponible |
| 78 tweaks réversibles, profils Utilisateur et Développeur, point de restauration | Disponible |
| Thème clair, sombre ou système, choix Mica ou acrylique | Disponible |
| Démarrage de l'application avec Windows (droits administrateur, au choix) | Disponible |
| Applications, diagnostic, historique et analyse | À porter depuis la version Python |

## Prérequis

- Windows 10 (1809) ou Windows 11, 64 bits
- [Visual Studio 2022](https://visualstudio.microsoft.com/) avec la charge de travail « Développement .NET Desktop », ou le [SDK .NET 8](https://dotnet.microsoft.com/download)

## Créer le programme (un seul fichier)

1. Double-cliquez sur `build.bat` (une connexion Internet est nécessaire pour télécharger les composants).
2. Récupérez `dist\RamOptimizer.exe` : c'est un fichier unique, à copier où vous voulez.

Au premier lancement, le programme se décompresse dans `%LOCALAPPDATA%\RamOptimizer\app` (quelques secondes), puis démarre normalement. Pour le supprimer complètement, supprimez `RamOptimizer.exe` et ce dossier, ainsi que `%APPDATA%\RamOptimizer`.

Vous pouvez aussi ouvrir `RamOptimizer\RamOptimizer.csproj` dans Visual Studio pour développer, en x64.

## En cas d'erreur `MSB4062` (Pri.Tasks.dll introuvable)

Cette erreur signifie que les outils de génération de ressources de Windows App SDK manquent. Le projet les télécharge normalement par NuGet. Si l'erreur persiste, installez [Visual Studio 2022 Community](https://visualstudio.microsoft.com/) avec la charge de travail « Développement .NET Desktop », ouvrez `RamOptimizer\RamOptimizer.csproj`, choisissez la configuration Release et la plateforme x64, puis « Générer ».

## Lancer avec Windows

1. Copiez `RamOptimizer.exe` à son emplacement définitif, de préférence `C:\Program Files\RamOptimizer\`.
2. Ouvrez l'application, puis Paramètres, et activez « Lancer au démarrage de Windows ».

L'application crée une tâche planifiée qui démarre à l'ouverture de votre session, avec les droits administrateur et sans fenêtre de confirmation. Désactivez l'option pour la supprimer. Rien n'est activé par défaut.

Évitez un dossier modifiable sans droits administrateur, comme Téléchargements : un autre programme pourrait y remplacer le fichier et obtenir ainsi les droits administrateur.

## Températures

Les températures sont lues avec [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor). Pour le processeur, cette bibliothèque a besoin du pilote [PawnIO](https://pawnio.eu) : la page Température propose de l'installer (via winget) si besoin. Après l'installation, quittez l'application puis relancez-la.

Si votre carte graphique NVIDIA n'est pas reconnue par la bibliothèque, l'application interroge `nvidia-smi`, livré avec le pilote NVIDIA. Sur un portable hybride, cela peut réveiller la carte : les mesures se font alors toutes les 10 secondes en arrière-plan, et toutes les 2 secondes quand la page Température est ouverte.

## Zone de notification

Fermer la fenêtre avec la croix réduit l'application dans la zone de notification : la libération automatique et les alertes de surchauffe continuent. Un clic sur l'icône rouvre la fenêtre ; un clic droit propose « Quitter ». Cette option se désactive dans les Paramètres. Lancée avec Windows, l'application démarre directement réduite.

## Précautions

- Le programme demande les droits administrateur à chaque lancement.
- Vérifiez chaque élément avant de l'envoyer à la corbeille ; l'espace n'est libéré qu'une fois la corbeille vidée.
- Un antivirus peut signaler à tort un programme que vous venez de construire. Ne l'autorisez que si vous connaissez son code.

## Structure

- `RamOptimizer/MainWindow.*` : fenêtre, navigation, thème et matière
- `RamOptimizer/Pages/` : pages Mémoire, Disque et Paramètres
- `RamOptimizer/Native.cs`, `DiskTools.cs`, `Startup.cs`, `Settings.cs` : logique
- `RamOptimizer/Assets/` : logo, icône et liste des tweaks
- `Launcher/` : lanceur qui produit l'exe unique
