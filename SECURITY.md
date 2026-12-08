# Sécurité

## Signaler une faille

Merci de **ne pas ouvrir d'issue publique** pour une faille de sécurité.
Utilise l'onglet **Security → Report a vulnerability** du dépôt (signalement privé GitHub).
Indique la version d'EncreSync, les étapes pour reproduire et l'impact possible.

## Ce qu'EncreSync garantit

| Domaine | Garantie |
|---|---|
| Tablette | La synchronisation ne fait **que lire** : la tablette est passée à travers une vue en lecture seule qui refuse toute écriture. Seuls les fichiers que tu envoies toi-même (page « Ajouter ») sont écrits. |
| Réseau | Aucun compte, aucun serveur EncreSync. Les seules connexions sortantes : la tablette en USB (`10.11.99.1`), GitHub pour les mises à jour, MyScript seulement si tu actives la conversion en texte, et les sites des articles que tu ajoutes. |
| Secrets | Aucun identifiant dans le code ni dans le dépôt. Tes clés MyScript sont chiffrées par Windows (DPAPI) et ne sont lisibles que par ta session. |
| Mises à jour | Téléchargées uniquement en HTTPS depuis les Releases de ce dépôt, taille et SHA-256 vérifiées, extraction protégée (`..`, chemins absolus, liens refusés), auto-test de la nouvelle version **avant** remplacement, retour automatique à l'ancienne version en cas d'échec. |
| Exe distribué | Les variables d'environnement de test (`ENCRESYNC_*`) sont ignorées : rien ne peut détourner la source des mises à jour. |
| Mod fonds d'écran (facultatif) | xovi et randomSleepScreen sont figés sur une version précise et vérifiés par SHA-256 avant d'être copiés sur la tablette. |
| Compilation | Chaque version est construite et testée sur les serveurs de GitHub, à partir du code public de ce dépôt. Les pull requests ne peuvent rien publier. |
| Dépendances | Versions exactes figées pour l'exe (`requirements-build.txt`) ; chaque mise à jour proposée par Dependabot passe par toute la CI avant d'être publiée. |

## Limites connues

- Les exe ne sont pas signés numériquement : Windows SmartScreen affiche un avertissement au premier lancement.
- L'intégrité d'une mise à jour repose sur HTTPS et sur l'accès en écriture à ce dépôt GitHub.
