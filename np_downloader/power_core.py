# -*- coding: utf-8 -*-
"""
NP Downloader : noyau de calcul, sans dépendance à QGIS.

Bibliothèques : Python 3.9+ (bibliothèque standard uniquement : csv, json, math, urllib).

Deux sources de données quotidiennes, toutes deux interrogées point par point :
  - NASA POWER (MERRA-2) : cellules de 0,5° en latitude sur 0,625° en longitude (environ 55 km) ;
  - ERA5 via l'API d'archive Open-Meteo : cellules de 0,25° (environ 28 km).

Choix méthodologique : l'API régionale de NASA POWER impose une boîte d'au moins 2° de côté.
Pour fonctionner quelle que soit la taille de la zone d'étude, on interroge l'API « point »
sur le centre de chaque cellule de la grille de la source qui recoupe la zone. Une ville tient
dans une seule cellule NASA POWER ; une région en demande plusieurs.
"""
import calendar
import csv
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from .i18n import tr
except ImportError:       # exécution hors du paquet (tests)
    from i18n import tr

API_NASA = "https://power.larc.nasa.gov/api/temporal/daily/point"
API_NASA_MONTHLY = "https://power.larc.nasa.gov/api/temporal/monthly/point"
API_ERA5 = "https://archive-api.open-meteo.com/v1/archive"
USER_AGENT = {"User-Agent": "NP-Downloader/1.1 (QGIS)"}
NODATA = -999.0  # valeur « donnée absente » de NASA POWER

# Pas de temps proposés.
STEPS = ["quotidien", "mensuel", "annuel"]

# Paramètres cumulés par mois (somme) ; les autres sont moyennés.
SOMME_MENSUELLE = {"PRECTOTCORR", "EVLAND", "precipitation_sum", "FROST_DAYS"}
# L'API mensuelle de NASA les donne en mm/jour : à multiplier par le nombre de jours.
# FROST_DAYS y est déjà un total de jours.
MOYENNE_JOURNALIERE = {"PRECTOTCORR", "EVLAND"}
# Directions (degrés) : moyenne circulaire, jamais arithmétique (350° et 10° donnent 0°, pas 180°).
DIRECTIONS = {"WD2M", "WD10M"}

# L'API « point » de NASA POWER refuse plus de 20 paramètres par requête.
NASA_MAX_PARAMS = 20

# Paramètres NASA par groupe, dans l'ordre du Data Access Viewer.
NASA_GROUPES = [
    ("grp_soil", ["GWETTOP", "GWETROOT", "GWETPROF"]),
    ("grp_water", ["PRECTOTCORR", "PW", "EVPTRNS", "EVLAND"]),
    ("grp_temp", ["T2M", "T2M_MAX", "T2M_MIN", "T2M_RANGE", "T2MDEW", "T2MWET",
                  "TS", "TS_MAX", "TS_MIN", "FROST_DAYS"]),
    ("grp_humidity", ["RH2M", "QV2M"]),
    ("grp_wind", ["WS2M", "WS2M_MAX", "WS2M_MIN", "WS2M_RANGE", "WD2M", "U2M", "V2M",
                  "WS10M", "WS10M_MAX", "WS10M_MIN", "WD10M"]),
    ("grp_radiation", ["ALLSKY_SFC_SW_DWN", "ALLSKY_SFC_LW_DWN", "ALLSKY_SFC_SW_UP", "ALLSKY_SRF_ALB"]),
    ("grp_atmosphere", ["PS"]),
    ("grp_soil_temp", ["TSURF", "TSOIL1", "TSOIL2", "TSOIL3", "TSOIL4", "TSOIL5", "TSOIL6"]),
]

SOURCES = {
    "nasa": {
        "fichier": "NASA_POWER",
        "lat_step": 0.5,
        "lon_step": 0.625,
        "max_cells": 100,
        # Aux pas mensuel et annuel, chaque requête est très légère : on accepte plus de cellules.
        "max_cells_series": 400,
        # (clé du groupe, codes) ; coches par défaut dans "defaut"
        "groupes": NASA_GROUPES,
        "defaut": {"PRECTOTCORR", "T2M"},
    },
    "era5": {
        "fichier": "ERA5",
        "lat_step": 0.25,
        "lon_step": 0.25,
        # Le quota gratuit d'Open-Meteo compte chaque longue requête pour plusieurs appels.
        "max_cells": 60,
        "groupes": [(None, ["precipitation_sum", "temperature_2m_mean", "temperature_2m_max",
                            "temperature_2m_min", "wind_speed_10m_max", "shortwave_radiation_sum"])],
        "defaut": {"precipitation_sum", "temperature_2m_mean"},
    },
}

# Paramètres moyennés sur la période pour la couche des cellules.
TEMPERATURE_MOYENNE = {"T2M", "temperature_2m_mean"}


def mean_value(p, values):
    """Moyenne d'une série : circulaire (vectorielle) pour les directions, arithmétique sinon.

    Retourne None si les directions s'annulent (aucune direction dominante).
    """
    if p not in DIRECTIONS:
        return round(sum(values) / len(values), 2)
    x = sum(math.cos(math.radians(v)) for v in values)
    y = sum(math.sin(math.radians(v)) for v in values)
    if math.hypot(x, y) / len(values) < 1e-6:
        return None
    return round(math.degrees(math.atan2(y, x)) % 360, 2) % 360


class PowerError(Exception):
    """Erreur lisible renvoyée à l'utilisateur."""


# ---------------------------------------------------------------------- grille
def grid_cells(west, south, east, north, lat_step, lon_step):
    """Centres des cellules dont la surface recoupe la boîte (WGS 84).

    Les centres sont en latitude -90 + lat_step·k et en longitude -180 + lon_step·j.
    Retourne une liste de (lon, lat).
    """
    if not (north > south and east > west):
        raise PowerError(tr("bad_extent"))
    kmin = math.floor((south - lat_step / 2 + 90.0) / lat_step) + 1
    kmax = math.ceil((north + lat_step / 2 + 90.0) / lat_step) - 1
    jmin = math.floor((west - lon_step / 2 + 180.0) / lon_step) + 1
    jmax = math.ceil((east + lon_step / 2 + 180.0) / lon_step) - 1
    cells = []
    for k in range(kmin, kmax + 1):
        lat = -90.0 + lat_step * k
        if lat < -90.0 or lat > 90.0:
            continue
        for j in range(jmin, jmax + 1):
            lon = -180.0 + lon_step * j
            cells.append((round(lon, 4), round(lat, 4)))
    return cells


def snap_to_grid(lon, lat, lat_step, lon_step):
    """Centre (lon, lat) de la cellule de la grille qui contient le point."""
    lat_c = -90.0 + lat_step * round((lat + 90.0) / lat_step)
    lon_c = -180.0 + lon_step * round((lon + 180.0) / lon_step)
    return round(lon_c, 4), round(lat_c, 4)


def cell_rect(lon, lat, lat_step, lon_step):
    """Rectangle (ouest, sud, est, nord) de la cellule centrée en (lon, lat)."""
    return (lon - lon_step / 2, lat - lat_step / 2, lon + lon_step / 2, lat + lat_step / 2)


def cell_wkt(lon, lat, lat_step, lon_step):
    """Polygone WKT de la cellule, pour une couche de cellules en CSV."""
    w, s, e, n = cell_rect(lon, lat, lat_step, lon_step)
    return f"POLYGON(({w:.5f} {s:.5f},{e:.5f} {s:.5f},{e:.5f} {n:.5f},{w:.5f} {n:.5f},{w:.5f} {s:.5f}))"


# ---------------------------------------------------------------------- URL et lecture
def _iso(day):
    """AAAAMMJJ -> AAAA-MM-JJ."""
    return f"{day[0:4]}-{day[4:6]}-{day[6:8]}"


def build_url(source, lon, lat, start, end, params):
    """URL de la requête quotidienne d'un point. start et end au format AAAAMMJJ."""
    if source == "nasa":
        query = urllib.parse.urlencode(
            {
                "parameters": ",".join(params), "community": "AG",
                "longitude": f"{lon:.4f}", "latitude": f"{lat:.4f}",
                "start": start, "end": end, "format": "JSON",
            },
            safe=",",
        )
        return f"{API_NASA}?{query}"
    query = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
            "start_date": _iso(start), "end_date": _iso(end),
            "daily": ",".join(params), "models": "era5", "timezone": "GMT",
        },
        safe=",",
    )
    return f"{API_ERA5}?{query}"


def _message_from_body(body):
    """Extrait le message d'erreur renvoyé par l'API (JSON ou texte)."""
    try:
        data = json.loads(body)
    except ValueError:
        return body[:300].strip()
    for key in ("reason", "messages", "detail", "errors", "message"):
        if key in data:
            return str(data[key])[:500]
    return body[:300].strip()


def parse_nasa(payload, params):
    """Réponse NASA POWER -> liste de lignes {date, PARAM1, PARAM2, ...}."""
    try:
        series = payload["properties"]["parameter"]
    except (KeyError, TypeError):
        raise PowerError(tr("bad_nasa"))
    dates = set()
    for p in params:
        dates.update(series.get(p, {}).keys())
    rows = []
    for d in sorted(dates):
        row = {"date": _iso(d)}
        for p in params:
            value = series.get(p, {}).get(d)
            row[p] = None if value is None or float(value) == NODATA else float(value)
        rows.append(row)
    return rows


def parse_era5(payload, params):
    """Réponse Open-Meteo -> liste de lignes {date, PARAM1, PARAM2, ...}."""
    try:
        daily = payload["daily"]
        days = daily["time"]
    except (KeyError, TypeError):
        raise PowerError(tr("bad_era5"))
    rows = []
    for i, day in enumerate(days):
        row = {"date": day}
        for p in params:
            values = daily.get(p)
            value = values[i] if values is not None and i < len(values) else None
            row[p] = None if value is None else float(value)
        rows.append(row)
    # Une variable entièrement vide ne doit jamais passer en silence.
    for p in params:
        if rows and all(r[p] is None for r in rows):
            raise PowerError(tr("era5_empty", p=p))
    return rows


PARSERS = {"nasa": parse_nasa, "era5": parse_era5}


def _get_json(url, timeout=120, retries=2):
    """Requête GET renvoyant le JSON décodé. Réessaie sur les erreurs passagères."""
    request = urllib.request.Request(url, headers=USER_AGENT)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise PowerError(f"HTTP {exc.code} : {_message_from_body(body)}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            raise PowerError(tr("no_connection", error=exc)) from exc
        except ValueError as exc:
            raise PowerError(tr("unreadable")) from exc


def chunks(params, size=NASA_MAX_PARAMS):
    """Découpe la liste des paramètres en lots acceptés par l'API."""
    params = list(params)
    return [params[i:i + size] for i in range(0, len(params), size)]


def _nasa_series(urls, timeout, retries):
    """Interroge chaque URL et réunit les séries {paramètre: {date: valeur}}."""
    series = {}
    for url in urls:
        payload = _get_json(url, timeout, retries)
        try:
            series.update(payload["properties"]["parameter"])
        except (KeyError, TypeError):
            raise PowerError(tr("bad_nasa"))
    return series


def fetch_point(source, lon, lat, start, end, params, timeout=120, retries=2):
    """Télécharge la série quotidienne d'un point."""
    if source == "nasa":
        urls = [build_url(source, lon, lat, start, end, lot) for lot in chunks(params)]
        series = _nasa_series(urls, timeout, retries)
        return parse_nasa({"properties": {"parameter": series}}, params)
    payload = _get_json(build_url(source, lon, lat, start, end, params), timeout, retries)
    return PARSERS[source](payload, params)


def fetch_nasa_series(lon, lat, start, end, params, step, timeout=120, retries=2):
    """Série mensuelle ou annuelle d'un point, directement depuis l'API mensuelle de NASA POWER.

    NASA donne des moyennes journalières : la pluie (mm/jour) est convertie en mm/mois
    (x jours du mois) ou en mm/an (x jours de l'année). Clé AAAA13 = valeur annuelle.
    Les mois sont retenus dans [start, end] ; une année n'est retenue que si elle tient
    entièrement dans la période. start et end au format AAAAMMJJ.
    """
    urls = []
    for lot in chunks(params):
        query = urllib.parse.urlencode(
            {
                "parameters": ",".join(lot), "community": "AG",
                "longitude": f"{lon:.4f}", "latitude": f"{lat:.4f}",
                "start": start[:4], "end": end[:4], "format": "JSON",
            },
            safe=",",
        )
        urls.append(f"{API_NASA_MONTHLY}?{query}")
    series = _nasa_series(urls, timeout, retries)
    keys = set()
    for p in params:
        keys.update(series.get(p, {}).keys())
    rows = []
    for key in sorted(keys):
        year, month = key[:4], key[4:]
        if step == "mensuel":
            if month == "13" or not (start[:6] <= key <= end[:6]):
                continue
            label, days = f"{year}-{month}", calendar.monthrange(int(year), int(month))[1]
        else:
            if month != "13" or not (f"{year}0101" >= start and f"{year}1231" <= end):
                continue
            label, days = year, 366 if calendar.isleap(int(year)) else 365
        row = {"date": label}
        for p in params:
            value = series.get(p, {}).get(key)
            if value is None or float(value) == NODATA:
                row[p] = None
            else:
                row[p] = round(float(value) * days, 2) if p in MOYENNE_JOURNALIERE else float(value)
        if any(row[p] is not None for p in params):
            rows.append(row)
    return rows


def aggregate_daily(rows, params, step):
    """Agrège les lignes quotidiennes d'une cellule en lignes mensuelles ou annuelles.

    Pluie : somme ramenée à la durée complète du mois ou de l'année ; autres variables :
    moyenne. Une année n'est retenue que si elle a au moins 360 jours valides.
    """
    size = 7 if step == "mensuel" else 4
    groups = {}
    for r in rows:
        groups.setdefault(r["date"][:size], []).append(r)
    out = []
    for label, items in sorted(groups.items()):
        year = int(label[:4])
        days = (calendar.monthrange(year, int(label[5:7]))[1] if step == "mensuel"
                else 366 if calendar.isleap(year) else 365)
        row = {"date": label}
        for p in params:
            values = [r[p] for r in items if r[p] is not None]
            if not values or (step == "annuel" and len(values) < 360):
                row[p] = None
            elif p in SOMME_MENSUELLE:
                row[p] = round(sum(values) / len(values) * days, 2)
            else:
                row[p] = mean_value(p, values)
        if any(row[p] is not None for p in params):
            out.append(row)
    return out


# ---------------------------------------------------------------------- CSV
# Format d'écriture des CSV. "excel" : point-virgule, virgule décimale, UTF-8 avec BOM (s'ouvre
# directement en colonnes dans un Excel français). "qgis" : virgule, point décimal, UTF-8.
_FORMAT = {"sep": ",", "dec": ".", "enc": "utf-8"}


def set_format(name):
    """Choisit le format d'écriture : "excel" ou "qgis"."""
    if name == "excel":
        _FORMAT.update(sep=";", dec=",", enc="utf-8-sig")
    else:
        _FORMAT.update(sep=",", dec=".", enc="utf-8")


def csv_options():
    """(séparateur, séparateur décimal) du format courant, pour relire les fichiers dans QGIS."""
    return _FORMAT["sep"], _FORMAT["dec"]


def _open(path):
    return open(path, "w", newline="", encoding=_FORMAT["enc"])


def _writer(handle):
    return csv.writer(handle, delimiter=_FORMAT["sep"])


def _row(values):
    """Ligne CSV : None -> vide ; nombres décimaux avec le séparateur du format ; texte inchangé."""
    out = []
    for v in values:
        if v is None:
            out.append("")
        elif isinstance(v, float):
            out.append(str(v).replace(".", _FORMAT["dec"]))
        else:
            out.append(v)
    return out


def _cell(value):
    return "" if value is None else value


def write_daily_csv(path, records, params):
    """CSV quotidien : id, lon, lat, date, puis un champ par paramètre."""
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow(["id", "lon", "lat", "date"] + list(params))
        for r in records:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["date"]] + [r[p] for p in params]))


def monthly_columns(params):
    return [f"{p}_somme" if p in SOMME_MENSUELLE else f"{p}_moy" for p in params]


def monthly_summary(records, params):
    """Résumé mensuel par cellule : somme pour la pluie, moyenne pour le reste."""
    groups = {}
    for r in records:
        groups.setdefault((r["id"], r["date"][:7]), []).append(r)
    out = []
    for (cell_id, month), items in sorted(groups.items()):
        rec = {"id": cell_id, "lon": items[0]["lon"], "lat": items[0]["lat"],
               "mois": month, "nb_jours": len(items)}
        for p, col in zip(params, monthly_columns(params)):
            values = [r[p] for r in items if r[p] is not None]
            if not values:
                rec[col] = None
            elif p in SOMME_MENSUELLE:
                rec[col] = round(sum(values), 2)
            else:
                rec[col] = mean_value(p, values)
        out.append(rec)
    return out


def write_monthly_csv(path, summary, params):
    cols = monthly_columns(params)
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow(["id", "lon", "lat", "mois", "nb_jours"] + cols)
        for r in summary:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["mois"], r["nb_jours"]]
                                 + [r[c] for c in cols]))


def cell_columns(params):
    """Colonnes de la couche des cellules : cumul annuel moyen pour la pluie, moyenne sinon."""
    return [f"{p}_cumul_annuel_moy" if p in SOMME_MENSUELLE else f"{p}_moy_periode" for p in params]


def annual_total(items, p, min_days=360):
    """Cumul annuel moyen d'une variable à sommer, calculé sur les années civiles quasi complètes.

    Une année compte si elle a au moins min_days jours valides ; son cumul est ramené à
    365,25 jours. Retourne (valeur ou None, nombre d'années retenues).
    """
    by_year = {}
    for r in items:
        if r[p] is not None:
            by_year.setdefault(r["date"][:4], []).append(r[p])
    totals = [sum(v) / len(v) * 365.25 for v in by_year.values() if len(v) >= min_days]
    if not totals:
        return None, 0
    return round(sum(totals) / len(totals), 1), len(totals)


def cell_summary(records, params, lat_step, lon_step):
    """Une ligne par cellule : polygone WKT, moyenne sur la période, cumul annuel moyen de pluie.

    Le cumul annuel moyen n'est calculé que sur des années civiles quasi complètes
    (voir annual_total) : sur une période de moins d'un an il reste vide, au lieu d'une
    extrapolation trompeuse. nb_annees donne le nombre d'années retenues.
    """
    by_cell = {}
    for r in records:
        by_cell.setdefault(r["id"], []).append(r)
    out = []
    for cell_id, items in sorted(by_cell.items()):
        first = items[0]
        rec = {"id": cell_id, "lon": first["lon"], "lat": first["lat"],
               "wkt": cell_wkt(first["lon"], first["lat"], lat_step, lon_step),
               "nb_jours": len(items), "nb_annees": 0}
        for p, col in zip(params, cell_columns(params)):
            if p in SOMME_MENSUELLE:
                rec[col], rec["nb_annees"] = annual_total(items, p)
                continue
            values = [r[p] for r in items if r[p] is not None]
            rec[col] = mean_value(p, values) if values else None
        out.append(rec)
    return out


def write_cells_csv(path, summary, params, count_name="nb_jours"):
    cols = cell_columns(params)
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow(["id", "lon", "lat", count_name, "nb_annees"] + cols + ["wkt"])
        for r in summary:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["nb_jours"], r["nb_annees"]]
                                 + [r[c] for c in cols] + [r["wkt"]]))


def write_series_csv(path, records, params, label):
    """CSV mensuel ou annuel : id, lon, lat, <label> (mois ou annee), puis un champ par paramètre."""
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow(["id", "lon", "lat", label] + list(params))
        for r in records:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["date"]] + [r[p] for p in params]))


def cell_summary_series(records, params, lat_step, lon_step, step):
    """Résumé par cellule à partir de lignes mensuelles ou annuelles.

    Pluie : cumul annuel moyen (somme des 12 mois pour les années à 12 mois complets si le pas
    est mensuel ; moyenne des années sinon). Autres variables : moyenne de la période.
    nb_jours porte ici le nombre de périodes (mois ou années) de la cellule.
    """
    by_cell = {}
    for r in records:
        by_cell.setdefault(r["id"], []).append(r)
    out = []
    for cell_id, items in sorted(by_cell.items()):
        first = items[0]
        rec = {"id": cell_id, "lon": first["lon"], "lat": first["lat"],
               "wkt": cell_wkt(first["lon"], first["lat"], lat_step, lon_step),
               "nb_jours": len(items), "nb_annees": 0}
        for p, col in zip(params, cell_columns(params)):
            values = [r[p] for r in items if r[p] is not None]
            if p in SOMME_MENSUELLE:
                if step == "mensuel":
                    by_year = {}
                    for r in items:
                        if r[p] is not None:
                            by_year.setdefault(r["date"][:4], []).append(r[p])
                    totals = [sum(v) for v in by_year.values() if len(v) == 12]
                else:
                    totals = values
                rec[col] = round(sum(totals) / len(totals), 1) if totals else None
                rec["nb_annees"] = len(totals)
            else:
                rec[col] = mean_value(p, values) if values else None
        out.append(rec)
    return out
