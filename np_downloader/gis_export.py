# -*- coding: utf-8 -*-
"""
NP Downloader : écriture des couches de points en GeoPackage ou en Shapefile (WGS 84).
Bibliothèques : GDAL/OGR 3.x (osgeo, fourni avec QGIS).

Une table est un couple (colonnes, lignes) :
  colonnes = [(nom_long, nom_court, type)], type parmi "str", "real", "int", "date" (AAAA-MM-JJ) ;
  lignes   = [(lon, lat, [valeurs])].
"""
import os

from osgeo import ogr, osr

_TYPES = {"str": ogr.OFTString, "real": ogr.OFTReal, "int": ogr.OFTInteger, "date": ogr.OFTDate}


def _wgs84():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _create(driver_name, path):
    """Crée une source de données neuve ; l'ancien fichier du même nom est supprimé."""
    driver = ogr.GetDriverByName(driver_name)
    if os.path.exists(path):
        driver.DeleteDataSource(path)
        if os.path.exists(path):
            raise OSError(path)
    source = driver.CreateDataSource(path)
    if source is None:
        raise OSError(path)
    return source


def _fill(source, name, table, short, options):
    columns, rows = table
    layer = source.CreateLayer(name, _wgs84(), ogr.wkbPoint, options)
    if layer is None:
        raise OSError(name)
    for long_name, short_name, kind in columns:
        if layer.CreateField(ogr.FieldDefn(short_name if short else long_name, _TYPES[kind])) != 0:
            raise OSError(f"{name} : {long_name}")
    definition = layer.GetLayerDefn()
    layer.StartTransaction()   # sans effet sur un Shapefile, indispensable à la vitesse en GeoPackage
    for lon, lat, values in rows:
        feature = ogr.Feature(definition)
        for i, ((_long, _short, kind), value) in enumerate(zip(columns, values)):
            if value is None:
                continue
            if kind == "date":
                year, month, day = (int(x) for x in value.split("-"))
                feature.SetField(i, year, month, day, 0, 0, 0, 0)
            elif kind == "int":
                feature.SetField(i, int(value))
            else:
                feature.SetField(i, value)
        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint_2D(float(lon), float(lat))
        feature.SetGeometry(point)
        if layer.CreateFeature(feature) != 0:
            raise OSError(name)
    layer.CommitTransaction()


def write_gpkg(path, tables, progress=None):
    """Un seul GeoPackage, une couche par entrée de tables = [(nom_de_couche, table)]."""
    source = _create("GPKG", path)
    for name, table in tables:
        _fill(source, name, table, False, [])
        if progress:
            progress(name)
    source = None   # ferme et écrit le fichier


def write_shp(path, table):
    """Un Shapefile (noms de colonnes courts : le format s'arrête à 10 caractères)."""
    source = _create("ESRI Shapefile", path)
    _fill(source, os.path.splitext(os.path.basename(path))[0], table, True, ["ENCODING=UTF-8"])
    source = None
