# -*- coding: utf-8 -*-
"""
NP Downloader : textes de l'interface en français et en anglais.
Bibliothèques : Python 3.9+ (aucune dépendance).
"""
LANGUES = ("fr", "en")
_LANG = {"code": "fr"}


def set_language(code):
    _LANG["code"] = code if code in LANGUES else "en"


def language():
    return _LANG["code"]


def tr(key, **kwargs):
    """Texte de la clé dans la langue courante, avec substitution des {champs}."""
    text = TEXTS[key][LANGUES.index(_LANG["code"])]
    return text.format(**kwargs) if kwargs else text


# clé : (français, anglais)
TEXTS = {
    # bandeau et colonnes
    "subtitle": ("Données climatiques · NASA POWER et ERA5", "Climate data · NASA POWER and ERA5"),
    "sec_area": ("ZONE D'ÉTUDE", "STUDY AREA"),
    "sec_source": ("SOURCE DES DONNÉES", "DATA SOURCE"),
    "mode_canvas": ("Canevas", "Map canvas"),
    "mode_layer": ("Couche", "Layer"),
    "mode_point": ("Point", "Point"),
    "mode_box": ("Emprise", "Extent"),
    "src_nasa": ("NASA POWER (MERRA-2, environ 55 km)", "NASA POWER (MERRA-2, about 55 km)"),
    "src_era5": ("ERA5 via Open-Meteo (environ 28 km)", "ERA5 via Open-Meteo (about 28 km)"),
    "sec_coords": ("COORDONNÉES RETENUES (WGS 84)", "SELECTED COORDINATES (WGS 84)"),
    "no_area": ("Aucune zone prise pour l'instant.", "No area selected yet."),
    # pages de saisie
    "canvas_help": (
        "Cadre la carte sur ta zone d'étude, puis clique sur le bouton. L'emprise visible à l'écran "
        "est reprojetée en WGS 84 et convertie en cellules de la source. La carte ne bouge pas.",
        "Frame the map on your study area, then click the button. The visible extent is reprojected "
        "to WGS 84 and converted to the source grid cells. The map does not move."),
    "btn_canvas": ("Prendre le canevas", "Use map canvas"),
    "layer_label": ("Couche de la zone d'étude (ou masque) :", "Study area (or mask) layer:"),
    "chk_touch": ("Seulement les cellules qui touchent la couche", "Only cells that touch the layer"),
    "btn_layer": ("Prendre la couche", "Use layer"),
    "point_label": ("Degrés décimaux, point comme séparateur :", "Decimal degrees, dot as separator:"),
    "ph_lat": ("Latitude, ex. 7.40", "Latitude, e.g. 7.40"),
    "ph_lon": ("Longitude, ex. -7.56", "Longitude, e.g. -7.56"),
    "btn_point": ("Placer le point", "Set point"),
    "box_label": ("Emprise en degrés décimaux (WGS 84) :", "Extent in decimal degrees (WGS 84):"),
    "north": ("Nord", "North"),
    "south": ("Sud", "South"),
    "west": ("Ouest", "West"),
    "east": ("Est", "East"),
    "btn_box": ("Valider l'emprise", "Set extent"),
    # variables et période
    "box_vars": ("Variables", "Variables"),
    "grp_soil": ("Humidité du sol", "Soil moisture / wetness"),
    "grp_water": ("Précipitations et eau", "Precipitation and water"),
    "grp_temp": ("Températures", "Temperatures"),
    "grp_humidity": ("Humidité de l'air", "Humidity"),
    "grp_wind": ("Vent", "Wind"),
    "grp_radiation": ("Rayonnement", "Radiation"),
    "grp_atmosphere": ("Atmosphère", "Atmospheric"),
    "grp_soil_temp": ("Température du sol", "Soil temperature"),
    "box_period": ("Période (mois entiers)", "Period (whole months)"),
    "step": ("Pas de temps", "Time step"),
    "step_quotidien": ("Quotidien", "Daily"),
    "step_mensuel": ("Mensuel", "Monthly"),
    "step_annuel": ("Annuel", "Annual"),
    "preset": ("Raccourci", "Shortcut"),
    "preset_0": ("Raccourci...", "Shortcut..."),
    "preset_1": ("Dernière année complète", "Last full year"),
    "preset_5": ("5 dernières années complètes", "Last 5 full years"),
    "preset_10": ("10 dernières années complètes", "Last 10 full years"),
    "preset_30": ("30 dernières années complètes", "Last 30 full years"),
    "start": ("Début", "Start"),
    "end": ("Fin", "End"),
    "months": (
        "janvier,février,mars,avril,mai,juin,juillet,août,septembre,octobre,novembre,décembre",
        "January,February,March,April,May,June,July,August,September,October,November,December"),
    # sortie
    "box_out": ("Sortie", "Output"),
    "folder": ("Dossier :", "Folder:"),
    "folder_title": ("Dossier de sortie", "Output folder"),
    "chk_monthly": ("Résumé mensuel", "Monthly summary"),
    "chk_cells": ("Couche des cellules (moyennes)", "Cell layer (averages)"),
    "chk_load": ("Ajouter à QGIS", "Add to QGIS"),
    "csv_format": ("Format CSV :", "CSV format:"),
    "fmt_excel": ("Excel français (point-virgule, virgule décimale)", "French Excel (semicolon, decimal comma)"),
    "fmt_qgis": ("QGIS / Python (virgule, point décimal)", "QGIS / Python / English Excel (comma, decimal point)"),
    "btn_stop": ("Arrêter", "Stop"),
    "btn_close": ("Fermer", "Close"),
    "btn_go": ("Télécharger", "Download"),
    # messages
    "preview": ("Cellules NP (aperçu)", "NP cells (preview)"),
    "bad_crs": ("Le système de coordonnées de la carte est invalide.", "The map coordinate system is invalid."),
    "bad_reproj": ("Impossible de reprojeter l'emprise de la carte en WGS 84.", "Cannot reproject the map extent to WGS 84."),
    "bad_value": ("{name} : valeur invalide (écris par exemple 7.40).", "{name}: invalid value (type for example 7.40)."),
    "out_of_range": ("{name} doit être compris entre {low} et {high}.", "{name} must be between {low} and {high}."),
    "need_canvas": ("Clique d'abord sur « Prendre le canevas ».", "Click “Use map canvas” first."),
    "need_layer": ("Choisis une couche pour la zone d'étude.", "Choose a study area layer."),
    "layer_no_crs": ("La couche n'a pas de système de coordonnées défini.", "The layer has no coordinate system."),
    "layer_empty": ("La couche est vide ou son emprise est nulle.", "The layer is empty or its extent is null."),
    "no_touch": ("Aucune cellule ne touche la couche : toutes les cellules de l'emprise sont gardées.",
                 "No cell touches the layer: all cells of its extent are kept."),
    "advice_nasa": ("Zoome davantage sur la région voulue ou réduis l'emprise.",
                    "Zoom in on the region or reduce the extent."),
    "advice_era5": ("Réduis la zone d'étude ou choisis la source NASA POWER, dont les cellules sont plus grandes.",
                    "Reduce the study area or choose NASA POWER, whose cells are larger."),
    "too_many": ("{n} cellules à télécharger : c'est trop (maximum {maximum} pour cette source). {advice}",
                 "{n} cells to download: too many (maximum {maximum} for this source). {advice}"),
    "no_cell": ("Aucune cellule ne recoupe la zone.", "No cell intersects the area."),
    "point_info": ("Point : latitude {lat}, longitude {lon}\nCellule de la grille : centre {clat}, {clon}",
                   "Point: latitude {lat}, longitude {lon}\nGrid cell centre: {clat}, {clon}"),
    "bbox_info": ("Nord {n}   Sud {s}\nOuest {w}   Est {e}", "North {n}   South {s}\nWest {w}   East {e}"),
    "cells_info": ("{n} cellule(s) de la source choisie.", "{n} cell(s) of the selected source."),
    "stop_asked": ("Arrêt demandé, fin de la requête en cours...", "Stop requested, finishing the current request..."),
    "need_var": ("Coche au moins une variable.", "Tick at least one variable."),
    "end_clamped": ("Fin ramenée au {date} (les données les plus récentes arrivent avec quelques jours de retard).",
                    "End moved to {date} (the latest data arrive a few days late)."),
    "start_after_end": ("La date de début est après la date de fin.", "The start date is after the end date."),
    "need_full_year": (
        "Le pas annuel demande au moins une année civile entière dans la période (de janvier à décembre).",
        "The annual step needs at least one full calendar year (January to December)."),
    "need_folder": ("Choisis un dossier de sortie existant.", "Choose an existing output folder."),
    "resume": ("Reprise : {n} cellule(s) déjà reçue(s), on continue avec les autres.",
               "Resuming: {n} cell(s) already received, continuing with the others."),
    "quota": ("  Quota du serveur atteint : pause de 60 s, puis nouvel essai.",
              "  Server quota reached: waiting 60 s, then retrying."),
    "probing": ("Vérification de la source (requête test)...", "Checking the source (test request)..."),
    "probe_empty": ("La source ne fournit aucune valeur pour : {vars}. Décoche ces variables ou change de source.",
                    "The source returns no value for: {vars}. Untick them or change the source."),
    "probe_ok": ("  Source vérifiée, toutes les variables répondent.", "  Source checked, all variables respond."),
    "cell_progress": ("Cellule {i}/{total} ({lat}, {lon})...", "Cell {i}/{total} ({lat}, {lon})..."),
    "cell_failed": ("  Échec : {error}", "  Failed: {error}"),
    "received": ("  {n} {unit} reçus.", "  {n} {unit} received."),
    "unit_quotidien": ("jours", "days"),
    "unit_mensuel": ("mois", "months"),
    "unit_annuel": ("années", "years"),
    "nothing": ("Aucune donnée n'a été téléchargée. Le détail est dans le journal de la fenêtre.",
                "No data was downloaded. See the log in the window."),
    "incomplete_log": ("Téléchargement incomplet : relance « Télécharger » pour reprendre où il s'est arrêté.",
                       "Incomplete download: click “Download” again to resume."),
    "incomplete_ask": (
        "{done} cellule(s) sur {total} reçues.\nEnregistrer maintenant les données partielles ?\n"
        "(Non : tu pourras reprendre le téléchargement ensuite.)",
        "{done} of {total} cell(s) received.\nSave the partial data now?\n"
        "(No: you can resume the download later.)"),
    "yes": ("Oui", "Yes"),
    "no": ("Non", "No"),
    "exists": ("Des fichiers du même nom existent déjà dans ce dossier :\n{files}",
               "Files with the same name already exist in this folder:\n{files}"),
    "replace": ("Remplacer", "Replace"),
    "keep": ("Garder les deux", "Keep both"),
    "cancel": ("Annuler", "Cancel"),
    "write_cancelled": ("Écriture annulée : les données téléchargées ne sont pas enregistrées.",
                        "Writing cancelled: the downloaded data are not saved."),
    "layer_quotidien": ("NP quotidien", "NP daily"),
    "layer_mensuel": ("NP mensuel", "NP monthly"),
    "layer_annuel": ("NP annuel", "NP annual"),
    "layer_cells": ("NP cellules", "NP cells"),
    "rain_month": ("Pluie et évaporation exprimées en mm par mois.", "Rainfall and evaporation in mm per month."),
    "rain_year": ("Pluie et évaporation exprimées en mm par an.", "Rainfall and evaporation in mm per year."),
    "written": ("Fichier écrit : {path}", "File written: {path}"),
    "no_full_year": ("Aucune année complète : les cumuls annuels ne sont pas calculés.",
                     "No full year: annual totals are not computed."),
    "write_error": (
        "Écriture impossible ({error}). Si le fichier est ouvert dans Excel, ferme-le puis recommence.",
        "Cannot write ({error}). If the file is open in Excel, close it and try again."),
    "saved": ("{n} lignes enregistrées dans {folder}.", "{n} rows saved in {folder}."),
    "failed_cells": (" Cellules en échec : {cells}.", " Failed cells: {cells}."),
    "stopped": (" Téléchargement arrêté avant la fin.", " Download stopped before the end."),
    "load_failed": ("Impossible de charger {path} dans QGIS (le fichier reste utilisable).{detail}",
                    "Cannot load {path} in QGIS (the file is still usable).{detail}"),
    "running": ("Un téléchargement est en cours : clique sur Arrêter d'abord.",
                "A download is running: click Stop first."),
    # erreurs réseau (power_core)
    "bad_extent": ("L'emprise est invalide (nord > sud et est > ouest requis).",
                   "Invalid extent (north > south and east > west required)."),
    "bad_nasa": ("Réponse inattendue de NASA POWER (pas de données).", "Unexpected NASA POWER response (no data)."),
    "bad_era5": ("Réponse inattendue d'Open-Meteo (pas de données).", "Unexpected Open-Meteo response (no data)."),
    "era5_empty": ("Open-Meteo ne fournit aucune valeur pour {p} sur cette période.",
                   "Open-Meteo returns no value for {p} over this period."),
    "no_connection": ("Connexion impossible : {error}", "Cannot connect: {error}"),
    "unreadable": ("Réponse illisible du serveur.", "Unreadable server response."),
}

# code : (libellé français, libellé anglais). Unités de la communauté « AG » de NASA POWER.
PARAMS = {
    "GWETTOP": ("Humidité du sol en surface, 0-5 cm (0 à 1)", "Surface soil wetness, 0-5 cm (0 to 1)"),
    "GWETROOT": ("Humidité de la zone racinaire, 0-100 cm (0 à 1)", "Root zone soil wetness, 0-100 cm (0 to 1)"),
    "GWETPROF": ("Humidité du profil de sol (0 à 1)", "Profile soil wetness (0 to 1)"),
    "PRECTOTCORR": ("Précipitations corrigées (mm/jour)", "Precipitation corrected (mm/day)"),
    "PW": ("Eau précipitable (cm)", "Precipitable water (cm)"),
    "EVPTRNS": ("Flux d'énergie d'évapotranspiration (MJ/m²/jour)", "Evapotranspiration energy flux (MJ/m²/day)"),
    "T2M": ("Température moyenne à 2 m (°C)", "Mean temperature at 2 m (°C)"),
    "T2M_MAX": ("Température maximale à 2 m (°C)", "Maximum temperature at 2 m (°C)"),
    "T2M_MIN": ("Température minimale à 2 m (°C)", "Minimum temperature at 2 m (°C)"),
    "T2M_RANGE": ("Amplitude thermique à 2 m (°C)", "Temperature range at 2 m (°C)"),
    "T2MDEW": ("Point de rosée ou de gelée à 2 m (°C)", "Dew/frost point at 2 m (°C)"),
    "T2MWET": ("Température du thermomètre mouillé à 2 m (°C)", "Wet bulb temperature at 2 m (°C)"),
    "TS": ("Température de surface du sol (°C)", "Earth skin temperature (°C)"),
    "TS_MAX": ("Température de surface maximale (°C)", "Maximum earth skin temperature (°C)"),
    "TS_MIN": ("Température de surface minimale (°C)", "Minimum earth skin temperature (°C)"),
    "FROST_DAYS": ("Jours de gel (jours)", "Frost days (days)"),
    "RH2M": ("Humidité relative à 2 m (%)", "Relative humidity at 2 m (%)"),
    "QV2M": ("Humidité spécifique à 2 m (g/kg)", "Specific humidity at 2 m (g/kg)"),
    "WS2M": ("Vitesse du vent à 2 m (m/s)", "Wind speed at 2 m (m/s)"),
    "WS2M_MAX": ("Vent maximal à 2 m (m/s)", "Maximum wind speed at 2 m (m/s)"),
    "WS2M_MIN": ("Vent minimal à 2 m (m/s)", "Minimum wind speed at 2 m (m/s)"),
    "WS2M_RANGE": ("Amplitude du vent à 2 m (m/s)", "Wind speed range at 2 m (m/s)"),
    "U2M": ("Vent vers l'est (U) à 2 m (m/s)", "Eastward wind (U) at 2 m (m/s)"),
    "V2M": ("Vent vers le nord (V) à 2 m (m/s)", "Northward wind (V) at 2 m (m/s)"),
    "ALLSKY_SFC_SW_DWN": ("Rayonnement solaire descendant (MJ/m²/jour)", "Solar shortwave downward radiation (MJ/m²/day)"),
    "ALLSKY_SFC_LW_DWN": ("Grandes longueurs d'onde descendant (MJ/m²/jour)", "Longwave downward irradiance (MJ/m²/day)"),
    "ALLSKY_SFC_SW_UP": ("Courtes longueurs d'onde montant (MJ/m²/jour)", "Shortwave upward irradiance (MJ/m²/day)"),
    "ALLSKY_SRF_ALB": ("Albédo de surface (sans unité)", "Surface albedo (dimensionless)"),
    "PS": ("Pression de surface (kPa)", "Surface pressure (kPa)"),
    "EVLAND": ("Évaporation des terres (mm/jour)", "Land evaporation (mm/day)"),
    "WD2M": ("Direction du vent à 2 m (degrés)", "Wind direction at 2 m (degrees)"),
    "WS10M": ("Vitesse du vent à 10 m (m/s)", "Wind speed at 10 m (m/s)"),
    "WS10M_MAX": ("Vent maximal à 10 m (m/s)", "Maximum wind speed at 10 m (m/s)"),
    "WS10M_MIN": ("Vent minimal à 10 m (m/s)", "Minimum wind speed at 10 m (m/s)"),
    "WD10M": ("Direction du vent à 10 m (degrés)", "Wind direction at 10 m (degrees)"),
    "TSURF": ("Température de la couche de surface (°C)", "Surface layer temperature (°C)"),
    "TSOIL1": ("Température du sol, couche 1 (°C)", "Soil temperature, layer 1 (°C)"),
    "TSOIL2": ("Température du sol, couche 2 (°C)", "Soil temperature, layer 2 (°C)"),
    "TSOIL3": ("Température du sol, couche 3 (°C)", "Soil temperature, layer 3 (°C)"),
    "TSOIL4": ("Température du sol, couche 4 (°C)", "Soil temperature, layer 4 (°C)"),
    "TSOIL5": ("Température du sol, couche 5 (°C)", "Soil temperature, layer 5 (°C)"),
    "TSOIL6": ("Température du sol, couche 6 (°C)", "Soil temperature, layer 6 (°C)"),
    "precipitation_sum": ("Précipitations (mm/jour)", "Precipitation (mm/day)"),
    "temperature_2m_mean": ("Température moyenne à 2 m (°C)", "Mean temperature at 2 m (°C)"),
    "temperature_2m_max": ("Température maximale à 2 m (°C)", "Maximum temperature at 2 m (°C)"),
    "temperature_2m_min": ("Température minimale à 2 m (°C)", "Minimum temperature at 2 m (°C)"),
    "wind_speed_10m_max": ("Vent maximal à 10 m (km/h)", "Maximum wind speed at 10 m (km/h)"),
    "shortwave_radiation_sum": ("Rayonnement solaire (MJ/m²/jour)", "Solar radiation (MJ/m²/day)"),
}


def param_label(code):
    return PARAMS[code][LANGUES.index(_LANG["code"])]
