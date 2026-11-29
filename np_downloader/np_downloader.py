# -*- coding: utf-8 -*-
"""
NP Downloader : classe du plugin (menu Web et barre d'outils).
Bibliothèques : qgis.PyQt (QGIS 3.30 et plus, PyQt5).
"""
import os

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

MENU = "NP Downloader"


class NpDownloader:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dlg = None

    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))
        self.action = QAction(icon, MENU, self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addPluginToWebMenu(MENU, self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.dlg is not None:
            self.dlg.close()
            self.dlg = None
        if self.action is not None:
            self.iface.removePluginWebMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None

    def run(self):
        from .dialog import NpDialog
        # Une seule fenêtre, non modale : on peut continuer à déplacer la carte.
        if self.dlg is not None and self.dlg.isVisible():
            self.dlg.raise_()
            self.dlg.activateWindow()
            return
        self.dlg = NpDialog(self.iface)
        self.dlg.show()
