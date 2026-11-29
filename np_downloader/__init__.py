# -*- coding: utf-8 -*-
"""NP Downloader : point d'entrée du plugin QGIS."""


def classFactory(iface):
    from .np_downloader import NpDownloader
    return NpDownloader(iface)
