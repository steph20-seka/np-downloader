# NP Downloader

Plugin QGIS (3.30 et plus) pour télécharger les données climatiques de NASA POWER ou d'ERA5 (via Open-Meteo)
(pluie, température, humidité, vent, rayonnement), au pas quotidien, mensuel ou annuel.

## Utilisation

1. Menu Web > NP Downloader.
2. Choisis la zone : **Canevas** (l'emprise affichée à l'écran), **Couche**, **Point** ou **Emprise**.
3. Clique sur le bouton de la page : les coordonnées WGS 84 et les cellules NASA POWER s'affichent.
4. Choisis les variables, la période et le dossier de sortie, puis **Télécharger**.

Résultat : un seul CSV pour toute la période et toutes les cellules (colonne `id`), ajouté à QGIS.
Le format du CSV se règle dans la fenêtre : « Excel français » (point-virgule, virgule décimale, directement lisible dans Excel) ou « QGIS / Python » (virgule, point décimal).

## Langue / Language

Bouton **Français / English** en haut à droite ; le choix est mémorisé. Les noms de fichiers et de colonnes
(table attributaire) suivent la langue active au moment du téléchargement. English: use the button at the top right of the window.

## Variables NASA POWER

42 variables (humidité et température du sol, eau, températures, humidité, vent, rayonnement, pression), unités de la communauté AG :
rayonnement en MJ/m²/jour. NASA limite à 20 variables par requête : au-delà, le plugin en envoie plusieurs.
Les directions du vent sont moyennées de façon circulaire.
L'eau précipitable (PW) et l'albédo ne commencent qu'en 2001 chez NASA : le plugin le signale et laisse ces années vides.
Aux pas mensuel et annuel, les « maximum » et « minimum » de NASA sont les extrêmes de la période.

## Limites

- Résolution NASA POWER : 0,5° en latitude sur 0,625° en longitude (environ 55 km).
- Maximum 100 cellules par téléchargement au pas quotidien, 400 aux pas mensuel et annuel (NASA POWER).
- Le pas annuel demande au moins une année civile complète. Les valeurs de la dernière année peuvent être provisoires côté NASA : à recouper avec des stations.

## Sources

- **NASA POWER** (MERRA-2) : cellules de 0,5° sur 0,625° (environ 55 km), jusqu'à 100 cellules.
- **ERA5** via Open-Meteo : cellules de 0,25° (environ 28 km), jusqu'à 60 cellules (le modèle ERA5 d'Open-Meteo ne fournit pas la pluie, le vent ni le rayonnement en valeurs quotidiennes)
  (le quota gratuit d'Open-Meteo compte chaque longue requête pour plusieurs appels).

## Ce que vous obtenez

Deux sortes de tables, reconnaissables à leur nom :

| Nom | Contenu | À quoi elle sert |
|---|---|---|
| `..._POUR_CARTE` | un seul point par emplacement, une colonne par année et la moyenne | cartes, IDW, krigeage |
| `..._HISTORIQUE_...` | une ligne par point et par date | graphiques, calculs, Excel |

En anglais : `FOR_MAP` et `HISTORY`. La table pour carte demande au moins une année complète.

- **CSV**, toujours produit, dans le dossier de sortie.
- **Couches SIG** de points : GeoPackage (noms complets) ou Shapefile (colonnes de 10 caractères, un `.qml` affiche
  les noms complets dans QGIS).
- **Empilées** : toutes les variables dans la même table. **Séparées** : une table par variable.

Dans QGIS : un groupe par téléchargement, les tables pour carte en haut, l'historique en dessous, décoché.

Bilan par année : pluie, évaporation et jours de gel cumulés, directions du vent en moyenne circulaire, autres
variables moyennées. Le journal signale une pluie annuelle anormalement faible.
