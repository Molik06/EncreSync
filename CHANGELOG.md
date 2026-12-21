# Journal des versions

## 1.5.0 — 2026-12-21
- **Étiquettes** : les étiquettes de page de la tablette (« Exercice 1 », « Rappels »…) deviennent des signets dans les PDF exportés, avec les pages consécutives regroupées (*Exercice 1 (p. 4–8)*). Les signets d'origine des PDF importés sont gardés. Les pages ne changent pas.
- **Index `Étiquettes.html`** dans le dossier synchronisé et dans chaque matière : rangé par matière (étiquette du carnet), recherche, filtres, ouverture du PDF à la bonne page.
- **Bibliothèque** : étiquettes sous chaque carnet, filtre `#étiquette`, ouverture à la page, boutons « Index des étiquettes » et « Relire les étiquettes ».
- La tablette ne date pas l'ajout d'une étiquette : relecture directe par SSH (lecture seule) quand la clé est installée, sinon depuis les archives. Mise à jour des signets sans retéléchargement ; un PDF modifié sur le PC n'est jamais retouché.
- Option dans Réglages, activée par défaut.

## 1.4.1 — 2026-12-21
- **Correction** : avec le thème sombre de Windows, le texte des fenêtres de mise à jour et des messages était invisible (noir sur fond noir). EncreSync impose désormais son thème clair partout.
- La barre de progression des mises à jour n'affiche plus de pourcentage écrasé.

## 1.4.0 — 2026-12-21
- **Tablette graphique** (nouvelle page) : le stylet de la Paper Pro pilote le PC par le câble USB. Stylet Windows avec pression, inclinaison, survol, gomme et bouton latéral, ou mode souris. Choix de l'écran, de la tenue (portrait ou paysage), de la zone et de la sensibilité. Activation aussi depuis l'icône près de l'horloge.
- Lecture seule du stylet par SSH : rien n'est modifié sur la tablette. Installation de la clé SSH en un clic, mot de passe tapé dans une console, jamais vu par EncreSync.
- Tests : décodage, conversion et suite d'actions vérifiés sur une vraie capture de Paper Pro ; injection Windows testée à chaque build.

## 1.3.2 — 2026-12-08
- **Installateur** : la fenêtre s'adapte à l'échelle d'affichage de Windows (125 %, 150 %…). Avant, la première case était masquée et les boutons coupés. Contrôle automatique de la mise en page à chaque build.
- **Licence** : le code n'est plus sous licence MIT, tous droits réservés.

## 1.3.1 — 2026-12-08
- **Dépôt public** : l'installation et les mises à jour ne demandent plus aucun jeton. Le jeton GitHub enregistré par la 1.3.0 est effacé automatiquement du PC.
- **Installateur** : trois options à cocher (raccourci Bureau, lancer avec Windows, ouvrir à la fin). Python 3.15 est inclus dans l'exe : rien d'autre à installer.
- **Correction** : l'option « Lancer avec Windows » ne s'activait pas.
- **Sécurité** : canal local de l'appli réservé à ta session Windows ; variables de test ignorées par l'exe distribué ; xovi et le mod fonds d'écran figés sur une version vérifiée par SHA-256.
- **Code** : interface découpée en un module par page, lint `ruff`, tests Linux + Windows à chaque envoi, Dependabot.
- **README** refait : installation en une minute, vraies captures de l'appli, guide de dépannage.

## 1.3.0 — 2026-12-08
- **Installateur `EncreSync-Setup.exe`** : télécharge la dernière version depuis GitHub (dépôt privé, jeton en lecture seule chiffré par Windows), vérifie son empreinte SHA-256 et son auto-test, puis l'installe sans droits administrateur.
- **Mises à jour** : vérification au démarrage puis toutes les 6 heures, fenêtre de proposition avec les nouveautés, bouton « Vérifier maintenant » dans les Réglages et dans le menu de l'icône. Jamais pendant une synchro ou un envoi.
- **Remplacement sûr** : la nouvelle version est copiée à côté, puis mise en place en deux renommages ; en cas de problème, l'ancienne version revient automatiquement. Bouton « Revenir à la version précédente ».
- EncreSync apparaît dans **Paramètres Windows › Applications** (désinstallation propre ; notes et réglages conservés).

## 1.2.2 — 2026-12-08
- Correction : les noms avec accents étaient mal lus depuis la tablette (« Ã© » au lieu de « é ») ; les fichiers déjà synchronisés sont renommés automatiquement.
- Fonds d'écran : le carnet « Fonds d'écran » est trouvé même écrit sans accents.

## 1.2.1 — 2026-12-07
- Matières en sens unique (tablette → PC) : l'envoi automatique PC → tablette est retiré, la synchro ne peut plus rien écrire sur la tablette.

## 1.2.0 — 2026-12-07
- Matières : chaque dossier de la tablette peut être relié à un dossier de cours du PC (seuls les PDF annotés y vont, suffixe `_paper` en cas de nom déjà pris, rien n'y est jamais supprimé).

## 1.1.0 — 2026-12-06
- Audit : écritures atomiques, historique des versions et corbeille, tablette en lecture seule pendant la synchro, envois sérialisés, article web → EPUB.

## 1.0.0 — 2026-12-06
- Première version : synchro USB automatique au branchement, barre de progression, synchro différentielle, envoi de PDF/EPUB, conversion de l'écriture en texte (MyScript).
