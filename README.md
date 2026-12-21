<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banniere-sombre.svg">
  <img src="docs/banniere-clair.svg" alt="EncreSync : tes notes de reMarkable Paper Pro sur ton PC, par câble USB">
</picture>

[![Dernière version](https://img.shields.io/github/v/release/Molik06/EncreSync?style=for-the-badge&label=version&color=161616)](https://github.com/Molik06/EncreSync/releases/latest)
[![Windows 10 et 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=for-the-badge)](#installer)
[![Python 3.15 inclus](https://img.shields.io/badge/Python%203.15-inclus-3776AB?style=for-the-badge&logo=python&logoColor=white)](#développer)
[![Tous droits réservés](https://img.shields.io/badge/licence-tous%20droits%20r%C3%A9serv%C3%A9s-B71C1C?style=for-the-badge)](#licence)
[![Build](https://img.shields.io/github/actions/workflow/status/Molik06/EncreSync/release.yml?branch=main&event=push&style=for-the-badge&label=build)](https://github.com/Molik06/EncreSync/actions/workflows/release.yml)

# EncreSync

> ✒️ **Projet indépendant, code source consultable** (tous droits réservés), non affilié à reMarkable AS. Il passe uniquement par l'interface web USB intégrée à la tablette.

**Tes notes de [reMarkable Paper Pro](https://remarkable.com/products/remarkable-paper/pro) sur ton PC Windows, par simple câble USB. Sans Wi-Fi, sans compte, sans abonnement.**

**Tu branches, c'est synchronisé.** Tous tes carnets et documents arrivent sur ton PC en PDF lisibles partout, annotations comprises, avec l'archive native `.rmdoc` en prime. Tes cours sont rangés dans tes dossiers de matières et les anciennes versions restent consultables.

**Ta tablette reste d'origine.** La synchro va dans un seul sens, tablette → PC : EncreSync ne modifie et ne supprime jamais rien sur la Paper Pro. Il y écrit uniquement les PDF, EPUB et articles que tu choisis d'envoyer.

[Installer](#installer) · [Démarrage rapide](#démarrage-rapide) · [Fonctionnalités](#fonctionnalités) · [Comment ça marche](#comment-ça-marche) · [Dépannage](#dépannage) · [Sécurité](#sécurité) · [Développer](#développer) · [Changelog](CHANGELOG.md)

> **Exe non signé.** Au premier lancement, Windows SmartScreen affiche un avertissement : clique **Informations complémentaires → Exécuter quand même**. Chaque exe est construit par GitHub Actions à partir du code de ce dépôt ([journal des builds](https://github.com/Molik06/EncreSync/actions/workflows/release.yml)).

<p align="center">
  <img src="docs/synchro.gif" width="860" alt="Une vraie synchronisation : dix documents récupérés et rangés en quelques secondes">
</p>

## Installer

<p align="center">
  <a href="https://github.com/Molik06/EncreSync/releases/latest/download/EncreSync-Setup.exe"><img src="https://img.shields.io/badge/T%C3%A9l%C3%A9charger-EncreSync--Setup.exe-161616?style=for-the-badge" height="40" alt="Télécharger EncreSync-Setup.exe"></a>
</p>

Lance `EncreSync-Setup.exe`, coche tes options, clique **Installer**. L'installateur récupère la dernière version sur GitHub, vérifie son empreinte SHA-256 et l'installe pour ton compte Windows.

- **Pas de droits administrateur.**
- **Pas de Python à installer** : Python 3.15 est inclus dans l'application.
- **Pas de compte ni de jeton** : le dépôt est public.

| Option de l'installateur | Par défaut | Effet |
|---|:-:|---|
| Créer un raccourci sur le Bureau | ✅ | Le menu Démarrer a toujours son raccourci. |
| Lancer EncreSync avec Windows | ✅ | Démarre réduit dans la zone de notification : la synchro part dès que la tablette est branchée. |
| Ouvrir EncreSync à la fin | ✅ | |

| Élément | Emplacement |
|---|---|
| Application | `%LOCALAPPDATA%\Programs\EncreSync` |
| Réglages et journal technique | `%APPDATA%\EncreSync` |
| Tes notes (PDF + `.rmdoc`) | `Documents\Tablette`, modifiable dans **Réglages** |
| Historique des versions et corbeille | `Documents\Tablette\.encresync` (30 jours par défaut) |

**Mises à jour.** EncreSync vérifie GitHub au démarrage puis toutes les 6 heures et te propose la nouvelle version, sans jamais l'imposer. Un clic suffit : téléchargement, contrôle SHA-256, auto-test de la nouvelle version, remplacement, redémarrage. **Réglages → Mises à jour → Revenir à la version précédente** annule une mise à jour.

**Désinstaller.** Paramètres Windows → Applications → EncreSync → Désinstaller. Tes notes et tes réglages restent en place.

## Démarrage rapide

1. Sur la tablette : **Paramètres → Stockage → Interface web USB**, active-le.
2. Branche le câble USB-C et déverrouille la tablette : EncreSync affiche **Tablette connectée**.
3. Clique **Synchroniser maintenant**, ou laisse la synchro automatique faire. Tes PDF arrivent dans `Documents\Tablette` avec la même arborescence que sur la tablette.
4. *(Facultatif)* Page **Matières** : associe un dossier de la tablette (`Cours/Maths`) à ton dossier de cours sur le PC.

> [!TIP]
> Test express : ouvre <http://10.11.99.1> dans ton navigateur. Si la page de ta tablette s'affiche, EncreSync la voit aussi.

## Fonctionnalités

| | Fonction | Ce que ça fait |
|:-:|---|---|
| 🔌 | **Synchro USB** | PDF (notes + annotations) et archive native `.rmdoc`. Seul ce qui a changé est retéléchargé. |
| 🎓 | **Matières** | Copie tes carnets et tes cours annotés dans tes dossiers de cours (OneDrive, Drive…). Sens unique, rien n'y est jamais supprimé. |
| 🏷️ | **Étiquettes** | Tes étiquettes de la tablette deviennent des signets dans les PDF, et un index `Étiquettes.html` ouvre chaque exercice à la bonne page. [Détails](#étiquettes). |
| 🔎 | **Bibliothèque** | L'arborescence de la tablette, avec une recherche dans les noms et dans le texte des carnets convertis. |
| ✍️ | **Écriture → texte** | Conversion MyScript avec tes propres clés gratuites, export Markdown compatible Obsidian. Optionnelle. |
| 📥 | **Ajouter** | Glisse des PDF et EPUB, ou colle l'adresse d'un article web : il arrive en EPUB propre, sans pubs. |
| 🕓 | **Historique et corbeille** | Anciennes versions et fichiers retirés gardés 7 à 365 jours. |
| 🔄 | **Mises à jour** | Vérification automatique, installation en un clic, retour à la version précédente. |
| 🖊️ | **Tablette graphique** | Le stylet pilote ton PC par le câble : pression, inclinaison, survol et gomme, comme une Wacom. [Détails](#tablette-graphique). |
| 🖼️ | **Fonds de veille** | Tes dessins comme écrans de veille aléatoires (outil séparé, [optionnel](#fonds-de-veille-optionnel)). |

<table>
  <tr>
    <td width="50%"><img src="docs/sync.png" alt="Page Synchronisation"><p align="center"><b>Synchronisation</b> : progression, statistiques, journal</p></td>
    <td width="50%"><img src="docs/bibliotheque.png" alt="Page Bibliothèque"><p align="center"><b>Bibliothèque</b> : la recherche fouille jusque dans l'écriture</p></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/matieres.png" alt="Page Matières"><p align="center"><b>Matières</b> : tes cours rangés tout seuls</p></td>
    <td width="50%"><img src="docs/ajouter.png" alt="Page Ajouter"><p align="center"><b>Ajouter</b> : PDF, EPUB et articles web vers la tablette</p></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/reglages.png" alt="Page Réglages"><p align="center"><b>Réglages</b> : dossier, formats, conversion en texte</p></td>
    <td width="50%" align="center"><img src="docs/mise_a_jour.png" alt="Proposition de mise à jour"><p align="center"><b>Mises à jour</b> : proposées, jamais imposées</p></td>
  </tr>
</table>

## Comment ça marche

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/tablette-3d-sombre.gif">
    <img src="docs/tablette-3d-clair.gif" width="300" alt="Illustration animée : une tablette générique sur laquelle s'écrit une page de notes">
  </picture>
</p>

La Paper Pro embarque une petite interface web, joignable en USB à l'adresse `10.11.99.1` : c'est le réglage **Interface web USB**. EncreSync s'en sert pour lister tes documents et demander à la tablette d'exporter chacun en PDF, comme le ferait la page web officielle. La différence : tout est automatique, et seuls les documents modifiés sont retéléchargés.

```mermaid
flowchart LR
    T["Paper Pro<br/>interface web USB"] -->|"câble USB-C · 10.11.99.1"| E["EncreSync<br/>sur ton PC"]
    E --> P["Documents › Tablette<br/>PDF + .rmdoc + historique"]
    E --> M["Dossiers de cours<br/>OneDrive, Drive…"]
    E -.->|"si activé"| X["Texte .md<br/>via MyScript"]
    E -.->|"ce que tu envoies"| T
```

| | Synchro cloud officielle | EncreSync |
|---|---|---|
| Liaison | Wi-Fi + compte reMarkable | Câble USB-C, sans compte |
| Où vont tes notes | Cloud reMarkable, puis tes appareils | Directement sur ton PC |
| Internet nécessaire | Oui | Non |
| Stockage illimité | Avec l'abonnement Connect | Limité par ton disque, gratuit |

## Dépannage

<details>
<summary><b>« Tablette non détectée »</b></summary>

- Déverrouille la tablette : en veille, la liaison USB est coupée.
- Vérifie **Paramètres → Stockage → Interface web USB**. Selon la version de l'OS, il faut le réactiver à chaque branchement.
- Ouvre <http://10.11.99.1> dans ton navigateur. Si la page de la tablette n'apparaît pas, le problème vient du câble ou du réglage, pas d'EncreSync.
- Essaie un autre câble (certains ne font que la charge) et un autre port, sans hub.
- Coupe ton VPN le temps de la synchro : certains redirigent tout le trafic, y compris `10.11.99.1`.

</details>

<details>
<summary><b>Windows SmartScreen : « Windows a protégé votre ordinateur »</b></summary>

- Normal pour un exe non signé : un certificat de signature est payant, ce projet n'en a pas.
- Clique **Informations complémentaires → Exécuter quand même**.
- Tu veux vérifier avant ? Chaque exe est construit et testé par [GitHub Actions](https://github.com/Molik06/EncreSync/actions/workflows/release.yml) à partir du code public, et la page de la version publie l'empreinte SHA-256 de l'archive.

</details>

<details>
<summary><b>L'antivirus bloque ou met EncreSync en quarantaine</b></summary>

- Faux positif courant pour les applications Python empaquetées avec PyInstaller.
- Restaure le fichier, puis ajoute une exclusion pour `%LOCALAPPDATA%\Programs\EncreSync`.
- Signale le faux positif à l'éditeur de ton antivirus.

</details>

<details>
<summary><b>La synchro est lente ou reste sur « rendu sur la tablette… »</b></summary>

- C'est la tablette qui fabrique chaque PDF : un gros carnet peut demander plusieurs dizaines de secondes.
- La première synchro récupère tout ; les suivantes, seulement ce qui a changé.
- Garde la tablette déverrouillée pendant la synchro.
- **Arrêter** puis relancer ne perd rien : les documents déjà à jour sont sautés.

</details>

<details>
<summary><b>Des noms s'affichent avec des accents cassés (« Fonds d'Ã©cran »)</b></summary>

- Bug corrigé en 1.2.2. Mets à jour EncreSync puis relance une synchro : les noms sont corrigés au passage.

</details>

<details>
<summary><b>Un cours n'apparaît pas dans mon dossier de matière</b></summary>

- Voulu : seuls les carnets et les cours **que tu as annotés** sont copiés. Un PDF non annoté reste dans `Documents\Tablette`.
- Si un fichier du même nom existe déjà, la copie reçoit le suffixe `_paper` : ton fichier n'est jamais écrasé.
- Vérifie la correspondance dans **Matières** : le dossier du PC doit exister.

</details>

<details>
<summary><b>La mise à jour échoue</b></summary>

- Ferme complètement EncreSync (icône près de l'horloge → Quitter), puis réessaie : un fichier ouvert bloque le remplacement.
- Rien n'est cassé : en cas d'échec, l'ancienne version est remise automatiquement.
- Un souci avec la nouvelle version ? **Réglages → Mises à jour → Revenir à la version précédente**.
- En dernier recours, relance `EncreSync-Setup.exe` : tes notes et tes réglages sont conservés.

</details>

<details>
<summary><b>Le dossier synchronisé est dans OneDrive et des fichiers sont « en cours d'utilisation »</b></summary>

- EncreSync patiente et réessaie quand OneDrive, Drive ou un antivirus verrouille brièvement un fichier.
- Si l'erreur persiste, mets OneDrive en pause pendant la synchro ou choisis un dossier local dans **Réglages**.

</details>

<details>
<summary><b>Écriture → texte : clés MyScript refusées ou quota atteint</b></summary>

- Copie la **clé d'application** et la **clé HMAC** depuis [developer.myscript.com](https://developer.myscript.com), sans espace en trop, puis clique **Tester les clés**.
- Le compte gratuit a un quota mensuel : EncreSync n'envoie que les pages nouvelles ou modifiées pour l'économiser.

</details>

<details>
<summary><b>Fonds de veille : l'écran d'origine est revenu</b></summary>

- Après un redémarrage de la tablette, xovi n'est plus actif : lance `xovi-fonds.bat` → **6. Relancer xovi**.
- Le choix **5** installe aussi une image de secours, affichée même quand xovi est arrêté.

</details>

<details>
<summary><b>Tablette graphique : « la tablette demande un mot de passe » ou le stylet ne bouge pas</b></summary>

- Page **Tablette graphique → Installer la clé SSH**, une seule fois. Le mot de passe root se tape dans la console qui s'ouvre.
- Le mode développeur doit être activé sur la tablette (sans lui, pas de SSH).
- Le trait n'a pas d'épaisseur variable : l'appli doit accepter les stylets Windows (Krita : **Réglages → Tablette → Windows Ink**). Sinon, choisis le mode **Souris**.
- Le pointeur n'atteint pas un bord : trace une fois jusqu'aux 4 coins, les limites du capteur sont mesurées et enregistrées.

</details>

<details>
<summary><b>Une étiquette ajoutée sur la tablette n'apparaît pas</b></summary>

- Sans clé SSH, la synchro ne voit pas les étiquettes ajoutées seules : **Bibliothèque → Relire les étiquettes**, ou installe la clé (page **Tablette graphique**, une fois).
- L'index s'ouvre dans ton navigateur. Le lecteur PDF intégré à Edge, Chrome ou Firefox respecte le saut de page ; certaines visionneuses l'ignorent.
- Un PDF que tu as modifié sur le PC n'est jamais retouché : ses signets ne sont plus mis à jour.

</details>

<details>
<summary><b>Signaler un bug</b></summary>

- **Réglages → Ouvrir le journal technique**, ou `%APPDATA%\EncreSync\encresync.log`.
- Il contient les noms de tes documents : relis-le avant de le joindre à une [issue](https://github.com/Molik06/EncreSync/issues).
- Une faille de sécurité se signale en privé : voir [SECURITY.md](SECURITY.md).

</details>

## Étiquettes

Les étiquettes que tu poses sur la tablette suivent tes cours sur le PC.

| | |
|---|---|
| **Étiquettes de page** | « Exercice 1 », « Rappels »… deviennent des **signets** dans le PDF exporté. Les pages qui se suivent sont regroupées : *Exercice 1 (p. 4–8)*. Les pages du PDF ne changent pas. |
| **Étiquettes de carnet** | Rangent l'index par matière : *Analyse*, *Électrocinétique*… |
| **Index** | `Étiquettes.html` dans ton dossier synchronisé et dans chaque dossier de matière. Recherche (« td7 exercice 6 »), filtres par étiquette, un clic ouvre le PDF à la bonne page. |
| **Bibliothèque** | Les étiquettes s'affichent sous chaque carnet, `#rappels` filtre, un double-clic ouvre à la page. |

La tablette ne signale pas l'ajout d'une étiquette comme une modification. Avec la clé SSH de la [tablette graphique](#tablette-graphique), les étiquettes sont relues en direct à chaque synchro, en lecture seule. Sans clé, **Bibliothèque → Relire les étiquettes** les rafraîchit. Option désactivable dans **Réglages**.

## Tablette graphique

Le stylet de la Paper Pro devient un stylet pour Windows, par le câble USB, sans Wi-Fi ni compte.

| | |
|---|---|
| **Ce qui passe** | Position, pression (4096 niveaux), inclinaison (±60°), survol, gomme, bouton latéral. Environ 570 rapports par seconde. |
| **Applis** | Toute appli qui accepte les stylets Windows : Krita, OneNote, Photoshop, Xournal++, Whiteboard… Mode **Souris** pour les autres. |
| **Réglages** | Écran, tenue (portrait ou paysage), zone utilisée, sensibilité à la pression. Activation aussi depuis l'icône près de l'horloge. |
| **Tablette** | EncreSync lit seulement le stylet (`cat` de son périphérique, par SSH). Rien n'est modifié sur la tablette. La seule écriture est l'ajout de ta clé, une fois. |
| **Prérequis** | Mode développeur activé, client OpenSSH de Windows (présent par défaut sur Windows 10 et 11). |

La tablette continue d'afficher ce que tu traces : ouvre un carnet vierge dédié avant de commencer.

## Fonds de veille (optionnel)

`xovi-fonds.bat` transforme tes dessins (carnet **Fonds d'écran**, PDF, PNG, JPG) en écrans de veille aléatoires, grâce à [xovi](https://github.com/asivery/rm-xovi-extensions) et à l'extension [randomSleepScreen](https://github.com/ingatellent/xovi-qmd-extensions). Testé avec l'OS 3.29 de la Paper Pro.

> [!WARNING]
> Cet outil a besoin du **mode développeur**. L'activer **réinitialise la tablette**, qui est alors entièrement effacée : synchronise tout avec EncreSync avant. EncreSync lui-même n'en a pas besoin.

| Menu | Quand |
|:-:|---|
| **1** | Une fois : installe ta clé SSH. Le mot de passe root, affiché dans les réglages de la tablette en mode développeur, est demandé une seule fois. |
| **2** | Avant d'installer : copie brute complète de la tablette sur le PC (lecture seule). |
| **3** | Une fois : installe xovi + randomSleepScreen. Versions figées, vérifiées par SHA-256. |
| **4** / **5** | Envoie tes dessins (5 remplace les anciens et ajoute une image de secours). |
| **6** | Après chaque redémarrage de la tablette. |
| **7** | Retire xovi : tes dessins restent sur le PC. |

## Sécurité

| Domaine | Garantie |
|---|---|
| **Tablette** | La synchro passe par une vue en lecture seule qui refuse toute écriture. Seuls les fichiers que tu envoies sont écrits. Étiquettes et tablette graphique : lecture seule par SSH (`cat`), avec ta clé. |
| **Réseau** | Aucun compte, aucun serveur EncreSync. Connexions sortantes : la tablette en USB, GitHub pour les mises à jour, MyScript si tu l'actives, les sites des articles que tu ajoutes. |
| **Secrets** | Aucun identifiant dans le code. Tes clés MyScript sont chiffrées par Windows (DPAPI), lisibles par ta seule session. |
| **Mises à jour** | HTTPS uniquement, taille et SHA-256 vérifiées, extraction protégée, auto-test avant remplacement, retour automatique en cas d'échec. |
| **Build** | Chaque exe est construit et testé par GitHub Actions depuis ce dépôt public, avec des dépendances aux versions figées. Les pull requests ne peuvent rien publier. |

Détails et signalement d'une faille : [SECURITY.md](SECURITY.md).

## Développer

Python **3.14 ou plus récent** (3.15 recommandé, c'est la version de l'exe).

```
git clone https://github.com/Molik06/EncreSync.git
cd EncreSync
python -m pip install -r requirements.txt -c requirements-build.txt
python run.py
```

`requirements-build.txt` fige les versions exactes avec lesquelles l'exe est construit ; Dependabot propose les mises à jour, testées par la CI avant toute publication.

Tests (une fausse tablette HTTP et un faux SSH remplacent la vraie, aucun matériel requis) :

```
python tests/test_sync.py
python tests/test_matieres.py
python tests/test_updater.py
python tests/test_xovi_fonds.py     # Linux ou macOS : le faux SSH est en bash
python -m pip install ruff && ruff check .
```

`build.bat` construit l'exe avec PyInstaller, lance les tests et l'installe sur ton PC. `python tools/readme_assets.py` régénère les visuels de cette page (Pillow et numpy requis).

```
encre/            l'application (PySide6)
  device.py       client de l'interface web USB de la tablette
  sync.py         moteur de synchro : manifeste, versions, corbeille, matières
  text.py         .rmdoc → texte (MyScript) → Markdown
  webarticle.py   article web → EPUB
  updater.py      mises à jour : GitHub, SHA-256, remplacement atomique, retour arrière
  ui/             une page de l'interface par module
installer/        EncreSync-Setup.exe (C#, .NET Framework inclus dans Windows)
tools/            publication, visuels du README, outil des fonds de veille
tests/            fausse tablette, 7 suites de tests, test de bout en bout Windows
```

**Publier une version.** Incrémente `__version__` dans `encre/__init__.py`, ajoute la section correspondante dans le [CHANGELOG](CHANGELOG.md), pousse sur `main`. La CI vérifie le code sous Linux, construit et teste l'exe sous Windows (installation, mise à jour, désinstallation), publie une pré-version, la réinstalle depuis GitHub, puis la promeut en dernière version.

Les signalements de bugs et les idées sont bienvenus dans les [issues](https://github.com/Molik06/EncreSync/issues). Les pull requests ne sont pas acceptées : le code n'est pas sous licence libre (voir [Licence](#licence)).

## Marques

reMarkable et Paper Pro sont des marques de reMarkable AS. EncreSync n'est ni affilié à reMarkable AS, ni approuvé ou sponsorisé par cette société. Les autres marques citées appartiennent à leurs propriétaires.

## Licence

**Aucune licence : tous droits réservés © 2026 Molik06.**

Le code est public pour la transparence (tu peux vérifier ce que fait l'exe) et EncreSync est gratuit pour un usage personnel. En revanche, sans autorisation écrite de l'auteur, il est interdit de copier, modifier, redistribuer ou republier tout ou partie de ce code, des visuels ou de l'exe. Les conditions d'utilisation de GitHub permettent seulement de consulter le dépôt et d'en créer un fork sur GitHub.

L'exe embarque Qt pour Python (PySide6), distribué sous LGPLv3 : ses bibliothèques restent des fichiers séparés et remplaçables dans le dossier d'installation. xovi et randomSleepScreen ne sont pas inclus : l'outil des fonds de veille les télécharge depuis leurs dépôts d'origine.
