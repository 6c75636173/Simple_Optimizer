<div align="center">

<img src="RamOptimizer/Assets/logo.png" width="96" alt="">

# RAM Optimizer

**Surveillez votre PC, faites le ménage et réglez Windows, avec un retour en arrière à chaque étape.**

[![Télécharger](https://img.shields.io/badge/T%C3%A9l%C3%A9charger-RAM%20Optimizer-3D86FF?style=for-the-badge)](https://github.com/6c75636173/Simple_Optimizer/releases/latest)

![Windows 10 et 11](https://img.shields.io/badge/Windows-10%20et%2011%20(64%20bits)-3D86FF)
![C# et WinUI 3](https://img.shields.io/badge/C%23-WinUI%203-8B5CF6)
![78 réglages réversibles](https://img.shields.io/badge/r%C3%A9glages-78%20r%C3%A9versibles-F97316)
![Licence MIT](https://img.shields.io/badge/licence-MIT-22A35A)

[Fonctions](#fonctions) · [Installation](#installation) · [Retour en arrière](#retour-en-arrière) · [Précautions](#précautions) · [Compiler](#compiler) · [Nouveautés](CHANGELOG.md)

</div>

## Fonctions

### Surveiller

| Page | Ce qu'elle montre |
|---|---|
| **Mémoire** | Mémoire et processeur en direct, libération à la demande ou à partir d'un seuil |
| **Processus** | Les logiciels ouverts, leur priorité, et la fin de tâche. Les processus de Windows sont protégés |
| **Température** | Processeur et carte graphique, avec courbes et alerte de surchauffe |
| **Batterie** | Santé, cycles, plan d'alimentation selon le branchement, rappel à 80 % |
| **Historique** | 24 heures de mémoire et de processeur, avec le logiciel responsable des pics |

### Entretenir

| Page | Ce qu'elle fait |
|---|---|
| **Disque** | Trouve ce qui prend de la place, optimise le disque (TRIM ou défragmentation) |
| **Nettoyage** | Fichiers temporaires, caches et corbeille |
| **Démarrage** | Programmes et services lancés avec Windows. Rien n'est désinstallé |
| **Applications** | Retire les applis préinstallées, et peut les remettre |
| **Tweaks** | 78 réglages de Windows : vie privée, mémoire, interface, services, jeux. Chacun indique ce qu'il apporte et ce qu'il fait perdre |

### Comprendre

| Page | Ce qu'elle fait |
|---|---|
| **Diagnostic** | Plantages, espace disque et santé des disques (SMART) |
| **Conseils** | Ce qui mérite votre attention sur ce PC |

L'interface suit Windows 11 : fenêtre translucide, thème clair ou sombre.

> [!NOTE]
> Libérer la mémoire a un **effet temporaire** : Windows la gère déjà bien et recharge ce dont il a besoin. C'est utile avant un gros logiciel, pas toutes les cinq minutes.

## Installation

**Il vous faut** Windows 10 (version 1809 ou plus récente) ou Windows 11, en 64 bits.

1. Téléchargez `RamOptimizer.exe` dans la [dernière version](https://github.com/6c75636173/Simple_Optimizer/releases/latest).
2. Placez-le dans un dossier définitif, de préférence `C:\Program Files\RamOptimizer`.
3. Lancez-le et acceptez les droits administrateur : ils servent à modifier les réglages de Windows.

Le premier lancement prend quelques secondes de plus, le temps de préparer les fichiers. L'appli n'est pas signée : Windows peut afficher un avertissement (« Informations complémentaires », puis « Exécuter quand même »).

**Pour la mettre à jour** : Paramètres, puis **Vérifier les mises à jour**. La page de téléchargement s'ouvre, l'installation reste manuelle.

**Lancer avec Windows** : l'option est dans les Paramètres, éteinte au départ. Fermer la fenêtre garde l'appli près de l'horloge ; un clic droit sur l'icône propose **Quitter**.

<details>
<summary>Supprimer complètement l'appli</summary>
<br>

1. Dans les Paramètres, désactivez « Lancer au démarrage de Windows », puis quittez l'appli.
2. Supprimez `RamOptimizer.exe`, `%LOCALAPPDATA%\RamOptimizer` et `%APPDATA%\RamOptimizer`.

Ce dernier dossier contient la sauvegarde de vos réglages d'origine : annulez vos tweaks **avant** de l'effacer.

</details>

## Retour en arrière

Avant chaque tweak, l'appli note la vraie valeur du registre et des services sur votre PC. **Annuler**, ou **Tout remettre comme avant**, rétablit exactement cet état. Elle propose aussi de créer un point de restauration.

Seule exception : les réglages qui passent par une commande (veille du disque, hibernation, NTFS) reviennent à la valeur par défaut de Windows.

## Précautions

- Lisez ce que chaque tweak fait perdre avant de l'activer : certains coupent une fonction, comme l'impression ou la recherche.
- Vérifiez les fichiers avant de les envoyer à la corbeille. L'espace n'est libéré qu'une fois la corbeille vidée.
- Ne laissez pas l'appli dans Téléchargements si elle démarre avec Windows : un autre programme pourrait remplacer le fichier et obtenir les droits administrateur.

## Températures

Elles sont lues avec [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor). Pour le processeur, il faut le pilote [PawnIO](https://pawnio.eu) : la page Température propose de l'installer. Relancez ensuite l'appli.

Si votre carte NVIDIA n'est pas reconnue, l'appli interroge `nvidia-smi`. Sur un portable à deux cartes graphiques, cela peut réveiller la carte : la mesure se fait alors toutes les 10 secondes, et toutes les 2 secondes quand la page est ouverte.

## Compiler

Il faut le [SDK .NET 8](https://dotnet.microsoft.com/download) et une connexion Internet. Double-cliquez sur `build.bat` : le programme arrive dans `dist\RamOptimizer.exe`. Si [Inno Setup](https://jrsoftware.org/isinfo.php) est installé, l'installateur `dist\RamOptimizer-Setup.exe` est créé aussi.

Pour développer, ouvrez `RamOptimizer\RamOptimizer.csproj` dans Visual Studio 2022, en x64.

**Publier une version** : changez le numéro dans `Directory.Build.props`, ajoutez une section avec le même numéro en haut de `CHANGELOG.md`, puis envoyez sur `main`. GitHub construit et publie le reste.

<details>
<summary>Erreur <code>MSB4062</code> (Pri.Tasks.dll introuvable)</summary>
<br>

Les outils de Windows App SDK manquent. Installez [Visual Studio 2022 Community](https://visualstudio.microsoft.com/) avec la charge de travail « Développement .NET Desktop », ouvrez le projet, choisissez **Release** et **x64**, puis « Générer ».

</details>

<details>
<summary>Organisation du code</summary>
<br>

| Dossier ou fichier | Rôle |
|---|---|
| `RamOptimizer/Pages/` | Une page par fonction |
| `RamOptimizer/MainWindow.*` | Fenêtre, navigation et thème |
| `RamOptimizer/*.cs` | Logique : mémoire, processus, disque, tweaks, capteurs, mises à jour |
| `RamOptimizer/Assets/` | Logo, liste des tweaks et des applications |
| `Launcher/` | Lanceur qui réunit tout dans un seul exe |

</details>

## Licence

[MIT](LICENSE).
