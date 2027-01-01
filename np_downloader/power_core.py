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
    from .i18n import field, short, tr
except ImportError:       # exécution hors du paquet (tests)
    from i18n import field, short, tr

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
    if not url.startswith("https://"):  # jamais de file:// ni d'autre schéma
        raise PowerError(f"URL : {url}")
    request = urllib.request.Request(url, headers=USER_AGENT)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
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


def _nasa_monthly_raw(lon, lat, start, end, params, timeout, retries):
    """Séries brutes de l'API mensuelle (clés AAAAMM, AAAA13 = année)."""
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
    return _nasa_series(urls, timeout, retries)


def fetch_nasa_monthly_and_annual(lon, lat, start, end, params, timeout=120, retries=2):
    """(lignes mensuelles, lignes annuelles) à partir des mêmes réponses."""
    series = _nasa_monthly_raw(lon, lat, start, end, params, timeout, retries)
    return (_series_rows(series, params, start, end, "mensuel"),
            _series_rows(series, params, start, end, "annuel"))


def fetch_nasa_series(lon, lat, start, end, params, step, timeout=120, retries=2):
    """Série mensuelle ou annuelle d'un point, directement depuis l'API mensuelle de NASA POWER.

    NASA donne des moyennes journalières : la pluie (mm/jour) est convertie en mm/mois
    (x jours du mois) ou en mm/an (x jours de l'année). Clé AAAA13 = valeur annuelle.
    Les mois sont retenus dans [start, end] ; une année n'est retenue que si elle tient
    entièrement dans la période. start et end au format AAAAMMJJ.
    """
    series = _nasa_monthly_raw(lon, lat, start, end, params, timeout, retries)
    return _series_rows(series, params, start, end, step)


def _series_rows(series, params, start, end, step):
    """Lignes mensuelles ou annuelles tirées des séries brutes de l'API mensuelle."""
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


def write_daily_csv(path, records, params):
    """CSV quotidien : id, lon, lat, date, puis un champ par paramètre (noms dans la langue courante)."""
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow([field(k) for k in ["id", "lon", "lat", "date"] + list(params)])
        for r in records:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["date"]] + [r[p] for p in params]))


def monthly_columns(params):
    return [f"{field(p)}_{field('somme' if p in SOMME_MENSUELLE else 'moy')}" for p in params]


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
        writer.writerow([field(k) for k in ("id", "lon", "lat", "mois", "nb_jours")] + cols)
        for r in summary:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["mois"], r["nb_jours"]]
                                 + [r[c] for c in cols]))


def write_series_csv(path, records, params, label):
    """CSV mensuel ou annuel : id, lon, lat, <label> ("mois" ou "annee"), puis un champ par paramètre."""
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow([field(k) for k in ["id", "lon", "lat", label] + list(params)])
        for r in records:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["date"]] + [r[p] for p in params]))


# ---------------------------------------------------------------------- bilan annuel et tables SIG
def write_annual_csv(path, records, params):
    """Bilan par année : id, lon, lat, annee, puis somme ou moyenne de chaque variable."""
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow([field(k) for k in ("id", "lon", "lat", "annee")] + monthly_columns(params))
        for r in records:
            writer.writerow(_row([r["id"], r["lon"], r["lat"], r["date"]] + [r[p] for p in params]))


def table(records, params, level, summary=False):
    """Table (colonnes, lignes) pour gis_export.

    level : "quotidien", "mensuel" ou "annuel". summary=True : résumé calculé par le plugin
    (colonnes suffixées _somme/_moy ; le résumé mensuel vient de monthly_summary).
    """
    from_daily = summary and level == "mensuel"
    date_key = "mois" if from_daily else "date"
    name, kind = {"quotidien": ("date", "date"), "mensuel": ("mois", "str"), "annuel": ("annee", "int")}[level]
    columns = [(field(k), field(k), t) for k, t in (("id", "str"), ("lon", "real"), ("lat", "real"))]
    columns.append((field(name), field(name), kind))
    if from_daily:
        columns.append((field("nb_jours"), field("nb_jours"), "int"))
    long_names = monthly_columns(params) if summary else [field(p) for p in params]
    columns += [(long, short(p), "real") for long, p in zip(long_names, params)]
    keys = long_names if from_daily else list(params)
    rows = []
    for r in records:
        values = [r["id"], r["lon"], r["lat"], r[date_key]]
        if from_daily:
            values.append(r["nb_jours"])
        rows.append((r["lon"], r["lat"], values + [r[k] for k in keys]))
    return columns, rows


# ---------------------------------------------------------------------- interpolation
def interpolation_table(records, params):
    """Un seul point par emplacement : une colonne par année, puis la moyenne de la période.

    records : bilans annuels (date = année). C'est la forme attendue par IDW ou le krigeage :
    des points sans doublon, la valeur à interpoler dans un champ. La moyenne reste vide pour
    un point auquel il manque une année, pour ne pas comparer des périodes différentes.
    Retourne (colonnes, lignes) au format de gis_export.
    """
    years = sorted({r["date"] for r in records})
    points = {}
    for r in records:
        points.setdefault(r["id"], {})[r["date"]] = r
    columns = [(field(k), field(k), t) for k, t in (("id", "str"), ("lon", "real"), ("lat", "real"))]
    for p in params:
        prefix = f"{field(p)}_"
        for year in years:
            short_name = f"{field('an')}_{year}" if len(params) == 1 else f"{short(p)[:5]}_{year}"
            columns.append((f"{prefix}{year}", short_name, "real"))
        mean_short = field("moyenne") if len(params) == 1 else f"{short(p)[:6]}_moy"
        columns.append((f"{prefix}{field('moy')}_{years[0]}_{years[-1]}", mean_short, "real"))
    columns = _unique_short(columns)
    rows = []
    for cell_id, by_year in sorted(points.items()):
        first = next(iter(by_year.values()))
        values = [cell_id, first["lon"], first["lat"]]
        for p in params:
            series = [by_year[y][p] if y in by_year else None for y in years]
            complete = all(v is not None for v in series)
            values += series + [mean_value(p, series) if complete else None]
        rows.append((first["lon"], first["lat"], values))
    return columns, rows


def _unique_short(columns):
    """Noms courts distincts (10 caractères au maximum), même avec beaucoup de variables réunies."""
    seen, out = set(), []
    for long_name, short_name, kind in columns:
        name, n = short_name[:10], 1
        while name in seen:
            n += 1
            name = f"{short_name[:10 - len(str(n))]}{n}"
        seen.add(name)
        out.append((long_name, name, kind))
    return out


def write_table_csv(path, table_):
    columns, rows = table_
    with _open(path) as handle:
        writer = _writer(handle)
        writer.writerow([long_name for long_name, _short, _kind in columns])
        for _lon, _lat, values in rows:
            writer.writerow(_row(values))


def suspect_rain(records, params, ratio=0.2, floor=100.0):
    """Années dont la pluie annuelle est très inférieure à la médiane des autres, point par point.

    Seuil volontairement large (moins de 20 % d'une médiane d'au moins 100 mm) : il signale
    une anomalie probable de la source, sans rien corriger. Retourne [(id, année, valeur, médiane)].
    """
    found = []
    for p in params:
        if p not in ("PRECTOTCORR", "precipitation_sum"):
            continue
        points = {}
        for r in records:
            if r[p] is not None:
                points.setdefault(r["id"], []).append((r["date"], r[p]))
        for cell_id, series in sorted(points.items()):
            if len(series) < 3:
                continue
            for year, value in series:
                others = sorted(v for y, v in series if y != year)
                middle = len(others) // 2
                median = others[middle] if len(others) % 2 else (others[middle - 1] + others[middle]) / 2
                if median >= floor and value < ratio * median:
                    found.append((cell_id, year, value, median))
    return found
