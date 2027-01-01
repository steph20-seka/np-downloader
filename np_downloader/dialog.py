# -*- coding: utf-8 -*-
"""
NP Downloader : fenêtre du plugin.

Disposition : bandeau titre, colonne de gauche pour choisir la source de la zone
(Canevas, Couche, Point, Emprise), page de saisie au centre, variables et période à droite,
sortie et suivi en bas.

Règles de sécurité :
  - le système de coordonnées du projet n'est JAMAIS modifié ;
  - toute emprise en degrés est reprojetée dans le système de la carte avant un zoom ;
  - l'emprise du canevas est reprojetée en WGS 84 avant le calcul des cellules ;
  - un rendu de couche est remplacé en entier (setRenderer), jamais modifié en place.
Textes français et anglais : i18n.py (bouton en haut à droite).
Sources : NASA POWER (cellules de 55 km) ou ERA5 via Open-Meteo (cellules de 28 km).
Bibliothèques : qgis.core / qgis.gui / qgis.PyQt (QGIS 3.30+), power_core (bibliothèque standard).
"""
import os

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature,
    QgsGeometry, QgsMapLayerProxyModel, QgsProject,
    QgsMapLayer, QgsRectangle, QgsVectorLayer, QgsWkbTypes,
)
from qgis.gui import QgsFileWidget, QgsMapLayerComboBox, QgsRubberBand
import time

from qgis.PyQt.QtCore import QDate, QSettings, QThread, QTimer, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from . import gis_export
from . import power_core as core
from .i18n import field, language, param_label, set_language, tr

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
DEFAULT_SOURCE = "nasa"
SETTINGS = "NPDownloader"
DEFAULT_FOLDER = "P:/Projets SIG"
# Les jeux de données ont quelques jours de retard : on ne demande pas plus récent.
DELAI_JOURS = 7

LARGEUR_LISTE = 380      # largeur de la liste des variables en disposition large

MODES = ["canvas", "layer", "point", "box"]

STYLE = """
QFrame#header { background: #4a5560; }
QFrame#header QLabel { color: #f3f1ec; }
QPushButton#lang { background: transparent; color: #d9d6cf; border: 1px solid #8a939b;
                   padding: 4px 10px; }
QPushButton#lang:checked { background: #f3f1ec; color: #4a5560; border-color: #f3f1ec; }
QLabel#group { color: #5d6a73; font-weight: bold; padding-top: 6px; }
QLabel#section { color: #7a7468; font-weight: bold; letter-spacing: 1px; }
QPushButton#mode { text-align: left; padding: 8px 14px; border: 1px solid #d3cfc6;
                   border-radius: 3px; background: #f4f2ed; }
QPushButton#mode:checked { background: #5d6a73; color: #f3f1ec; border-color: #5d6a73; }
QPushButton#primary { background: #9c6b4e; color: #f7f3ec; border: none; border-radius: 3px;
                      padding: 8px 16px; font-weight: bold; }
QPushButton#primary:disabled { background: #cdbcae; }
QFrame#info { background: #eeece6; border-radius: 3px; }
"""


def _vector_filter():
    """Filtre « couches vectorielles », selon la version de QGIS."""
    try:
        return Qgis.LayerFilter.VectorLayer
    except AttributeError:
        return QgsMapLayerProxyModel.VectorLayer


class Telechargeur(QThread):
    """Télécharge les cellules dans un fil séparé : la fenêtre reste utilisable.

    Le fil n'utilise que le réseau (urllib) et ne touche à aucun objet QGIS.
    """

    message = pyqtSignal(str)
    avancement = pyqtSignal(int)

    def __init__(self, source, cells, done, params, start_s, end_s, step, parent=None):
        super().__init__(parent)
        self.source, self.cells, self.done, self.step = source, cells, done, step
        self.params, self.start_s, self.end_s = params, start_s, end_s
        self.annule = False
        self.erreur_fatale = None
        self.echecs = []

    def _attendre(self, secondes):
        for _ in range(int(secondes * 2)):
            if self.annule:
                return
            time.sleep(0.5)

    def _requete(self, appel):
        """Exécute appel() ; le quota (HTTP 429) déclenche une pause puis un nouvel essai."""
        for essai in range(4):
            try:
                return appel()
            except core.PowerError as exc:
                if "HTTP 429" in str(exc) and essai < 3 and not self.annule:
                    self.message.emit(tr("quota"))
                    self._attendre(60)
                    if self.annule:
                        raise
                    continue
                raise

    def _obtenir(self, lon, lat):
        """(lignes au pas choisi, bilan annuel) d'une cellule.

        NASA a une API mensuelle qui donne aussi les années ; ERA5 est agrégé depuis le quotidien.
        """
        if self.source == "nasa" and self.step != "quotidien":
            if self.step == "annuel":
                return core.fetch_nasa_series(lon, lat, self.start_s, self.end_s, self.params, "annuel"), []
            return core.fetch_nasa_monthly_and_annual(lon, lat, self.start_s, self.end_s, self.params)
        daily = core.fetch_point(self.source, lon, lat, self.start_s, self.end_s, self.params)
        rows = daily if self.step == "quotidien" else core.aggregate_daily(daily, self.params, self.step)
        years = [] if self.step == "annuel" else core.aggregate_daily(daily, self.params, "annuel")
        return rows, years

    def _extrait(self, lon, lat, start):
        """Quelques jours (ou un mois) de données à partir de start (AAAAMMJJ)."""
        if self.step != "quotidien" and self.source == "nasa":
            return self._requete(lambda: core.fetch_nasa_series(lon, lat, start, start, self.params, "mensuel"))
        debut = QDate.fromString(start, "yyyyMMdd")
        fin = min(debut.addDays(4), QDate.fromString(self.end_s, "yyyyMMdd")).toString("yyyyMMdd")
        return self._requete(lambda: core.fetch_point(self.source, lon, lat, start, fin, self.params))

    def _sonde(self):
        """Vérifie sur la première cellule que chaque variable cochée contient des valeurs.

        Une variable vide au début mais présente à la fin de la période (série qui commence plus
        tard chez NASA) ne bloque pas le téléchargement : elle est signalée et reste vide avant.
        Seule une variable vide au début et à la fin arrête tout.
        """
        lon, lat = self.cells[0]
        self.message.emit(tr("probing"))
        rows = self._extrait(lon, lat, self.start_s)
        vides = [p for p in self.params if not any(r.get(p) is not None for r in rows)]
        if vides:
            fin = QDate.fromString(self.end_s, "yyyyMMdd")
            dernier = QDate(fin.year(), fin.month(), 1).toString("yyyyMMdd")
            rows_fin = self._extrait(lon, lat, dernier)
            tardives = [p for p in vides if any(r.get(p) is not None for r in rows_fin)]
            absentes = [p for p in vides if p not in tardives]
            if absentes:
                raise core.PowerError(tr("probe_empty", vars=", ".join(absentes)))
            self.message.emit(tr("probe_late", vars=", ".join(tardives)))
            return
        self.message.emit(tr("probe_ok"))

    def run(self):
        total = len(self.cells)
        try:
            if not self.done:
                self._sonde()
        except core.PowerError as exc:
            self.erreur_fatale = str(exc)
            return
        for i, (lon, lat) in enumerate(self.cells, start=1):
            if self.annule:
                break
            if i in self.done:
                self.avancement.emit(int(i / total * 100))
                continue
            self.message.emit(tr("cell_progress", i=i, total=total, lat=f"{lat:.3f}", lon=f"{lon:.3f}"))
            try:
                rows = self._requete(lambda: self._obtenir(lon, lat))
            except core.PowerError as exc:
                self.echecs.append(i)
                self.message.emit(tr("cell_failed", error=exc))
            else:
                self.done[i] = rows
                self.message.emit(tr("received", n=len(rows[0]), unit=tr("unit_" + self.step)))
            self.avancement.emit(int(i / total * 100))


class NpDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self._cells = []
        self._canvas_bbox = None      # emprise du canevas figée au clic, en WGS 84
        self._source = DEFAULT_SOURCE  # clé dans power_core.SOURCES
        self._cancel = False
        self._job_key, self._done, self._job, self._failed, self._worker = None, {}, None, [], None
        self._running = False
        self._preview = None          # rectangle temporaire de la zone d'étude
        self._applying_period = False
        # Message d'attente quand le serveur ne répond pas depuis un moment.
        self._silence = 0
        self._wait_timer = QTimer(self)
        self._wait_timer.setInterval(15000)
        self._wait_timer.timeout.connect(self._on_waiting)
        self._texts = []              # (fonction d'écriture, clé de texte)
        self._bbox = None             # dernière emprise validée
        # Langue mémorisée ; à défaut, celle de l'interface de QGIS.
        s = QSettings(SETTINGS, "NPDownloader")
        saved = s.value("langue", "")
        if not saved:
            locale = str(QSettings().value("locale/userLocale", "") or "")
            saved = "fr" if locale.lower().startswith("fr") else "en"
        set_language(saved)
        self.setWindowTitle("NP Downloader")
        self.setStyleSheet(STYLE)
        # Fenêtre ordinaire : boutons réduire, agrandir, fermer et bords étirables.
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                            | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint
                            | Qt.WindowCloseButtonHint)
        self.setSizeGripEnabled(True)
        self._narrow = False
        self._build_ui()
        self._measure()
        self._restore_size()
        self._reflow()
        self.finished.connect(self._remove_preview)
        self.finished.connect(self._save_size)

    # ------------------------------------------------------------------ taille
    def _restore_size(self):
        """Rouvre à la dernière taille utilisée, sans jamais dépasser l'écran."""
        self.setMinimumSize(420, 320)
        screen = self.iface.mainWindow().screen() or QApplication.primaryScreen()
        free = screen.availableGeometry()
        wanted = self._content.sizeHint()
        width = wanted.width() + 24
        height = wanted.height() + 190        # bandeau, suivi et boutons
        saved = QSettings(SETTINGS, "NPDownloader").value("taille", None)
        if saved is not None:
            width, height = saved.width(), saved.height()
        self.resize(min(width, int(free.width() * 0.92)), min(height, int(free.height() * 0.88)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self, force=False):
        """Fenêtre étroite : les colonnes passent l'une sous l'autre."""
        if not hasattr(self, "_wide_width"):
            return
        narrow = self.width() < self._wide_width
        if narrow == self._narrow and not force:
            return
        self._narrow = narrow
        self._cols.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self.param_scroll.setMinimumHeight(220 if narrow else 120)
        self._fit_params()
        self._out_layout.removeWidget(self.cb_org)
        if narrow:
            self._out_layout.addWidget(self.cb_org, 4, 1, 1, 3)
            self._out_layout.removeWidget(self.cb_gis)
            self._out_layout.addWidget(self.cb_gis, 3, 1, 1, 3)
        else:
            self._out_layout.removeWidget(self.cb_gis)
            self._out_layout.addWidget(self.cb_gis, 3, 1)
            self._out_layout.addWidget(self.cb_org, 3, 2, 1, 2)
        # Les trois cases de sortie : côte à côte en large, empilées en étroit.
        for i, check in enumerate((self.chk_monthly, self.chk_annual, self.chk_load)):
            self._out_layout.removeWidget(check)
            if narrow:
                self._out_layout.addWidget(check, 5 + i, 0, 1, 4)
            else:
                self._out_layout.addWidget(check, 1, 1 + i)

    def _measure(self):
        """Largeur nécessaire à la disposition en colonnes (elle dépend de la langue)."""
        left, center = (self._cols.itemAt(i).minimumSize().width() for i in (0, 1))
        self._wide_width = left + center + LARGEUR_LISTE + 100
        self._reflow(force=True)

    def _save_size(self, *_):
        if not (self.isMaximized() or self.isMinimized()):
            QSettings(SETTINGS, "NPDownloader").setValue("taille", self.size())

    # ------------------------------------------------------------------ langue
    def _t(self, setter, key):
        """Écrit le texte maintenant et le réécrira à chaque changement de langue."""
        setter(tr(key))
        self._texts.append((setter, key))

    def _retranslate(self):
        for setter, key in self._texts:
            setter(tr(key))
        for combo, prefix in ((self.cb_source, "src_"), (self.cb_step, "step_"),
                              (self.cb_preset, "preset_"), (self.cb_format, "fmt_"),
                              (self.cb_gis, "gis_"), (self.cb_org, "org_")):
            for i in range(combo.count()):
                combo.setItemText(i, tr(f"{prefix}{combo.itemData(i)}"))
        for combo in (self.cb_start_month, self.cb_end_month):
            for i, name in enumerate(tr("months").split(",")):
                combo.setItemText(i, name)
        for code, cb in self.param_checks.items():
            cb.setText(f"{param_label(code)}  [{code}]")
            cb.setToolTip(cb.text())
        for label, key in self._group_labels:
            label.setText(tr(key))
        self._fit_params()
        self._show_info()
        self._measure()

    def _on_language(self, button):
        set_language(button.property("langue"))
        QSettings(SETTINGS, "NPDownloader").setValue("langue", language())
        self._retranslate()

    # ------------------------------------------------------------------ interface
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        head = QHBoxLayout(header)
        head.setContentsMargins(18, 12, 18, 12)
        head.setSpacing(4)
        titles = QVBoxLayout()
        name = QLabel("<span style='font-size:17pt; font-weight:bold;'>NP Downloader</span>")
        subtitle = QLabel()
        self._t(subtitle.setText, "subtitle")
        subtitle.setWordWrap(True)
        titles.addWidget(name)
        titles.addWidget(subtitle)
        head.addLayout(titles, 1)
        self.lang_group = QButtonGroup(self)
        for code, text in (("fr", "Français"), ("en", "English")):
            btn = QPushButton(text)
            btn.setObjectName("lang")
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setProperty("langue", code)
            btn.setChecked(code == language())
            self.lang_group.addButton(btn)
            head.addWidget(btn, 0, Qt.AlignTop)
        self.lang_group.buttonClicked.connect(self._on_language)
        root.addWidget(header)

        self._content = QWidget()
        content = QVBoxLayout(self._content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        page = QScrollArea()
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        cols = QHBoxLayout(body)
        self._cols = cols
        cols.setContentsMargins(16, 14, 16, 8)
        cols.setSpacing(16)
        content.addWidget(body, 1)

        # --- colonne de gauche : source de la zone
        left = QVBoxLayout()
        lbl = QLabel()
        self._t(lbl.setText, "sec_area")
        lbl.setObjectName("section")
        left.addWidget(lbl)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = {}
        for index, key in enumerate(MODES):
            btn = QPushButton()
            self._t(btn.setText, "mode_" + key)
            btn.setObjectName("mode")
            btn.setCheckable(True)
            btn.setMinimumWidth(130)
            self.mode_group.addButton(btn, index)
            self.mode_buttons[key] = btn
            left.addWidget(btn)
        self.mode_buttons["canvas"].setChecked(True)
        left.addSpacing(10)
        lbl = QLabel()
        self._t(lbl.setText, "sec_source")
        lbl.setObjectName("section")
        left.addWidget(lbl)
        self.cb_source = QComboBox()
        for key in core.SOURCES:
            self.cb_source.addItem(tr("src_" + key), key)
        self.cb_source.setMaximumWidth(190)
        left.addWidget(self.cb_source)
        left.addStretch(1)
        cols.addLayout(left)

        # --- colonne du centre : page de saisie + coordonnées retenues
        center = QVBoxLayout()
        self.stack = QStackedWidget()
        self.stack.setMinimumSize(290, 170)
        self.stack.addWidget(self._page_canvas())
        self.stack.addWidget(self._page_layer())
        self.stack.addWidget(self._page_point())
        self.stack.addWidget(self._page_box())
        center.addWidget(self.stack)

        info = QFrame()
        info.setObjectName("info")
        info_layout = QVBoxLayout(info)
        title = QLabel()
        self._t(title.setText, "sec_coords")
        title.setObjectName("section")
        self.lbl_bbox = QLabel(tr("no_area"))
        self.lbl_cells = QLabel("")
        self.lbl_cells.setWordWrap(True)
        self.lbl_bbox.setWordWrap(True)
        info.setMinimumHeight(90)
        info_layout.addWidget(title)
        info_layout.addWidget(self.lbl_bbox)
        info_layout.addWidget(self.lbl_cells)
        center.addWidget(info)
        center.addStretch(1)
        cols.addLayout(center, 1)

        # --- colonne de droite : variables et période
        right = QVBoxLayout()
        box = QGroupBox()
        self._t(box.setTitle, "box_vars")
        vars_layout = QVBoxLayout(box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(120)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        self.param_layout = QVBoxLayout(inner)
        scroll.setWidget(inner)
        vars_layout.addWidget(scroll)
        self.param_checks = {}
        self._group_labels = []
        self.param_scroll = scroll
        self._rebuild_params()
        right.addWidget(box, 1)

        box = QGroupBox()
        self._t(box.setTitle, "box_period")
        form = QFormLayout(box)
        self.cb_preset = QComboBox()
        for years in (0, 1, 5, 10, 30):
            self.cb_preset.addItem(tr(f"preset_{years}"), years)
        self.cb_start_month, self.sp_start_year, row_start = self._period_row(2020, 1)
        self.cb_end_month, self.sp_end_year, row_end = self._period_row(2025, 12)
        self.cb_step = QComboBox()
        for code in core.STEPS:
            self.cb_step.addItem(tr("step_" + code), code)
        for key, field in (("step", self.cb_step), ("preset", self.cb_preset),
                           ("start", row_start), ("end", row_end)):
            label = QLabel()
            self._t(label.setText, key)
            form.addRow(label, field)
        right.addWidget(box)
        cols.addLayout(right)

        # --- bas : sortie, suivi, boutons
        footer = QVBoxLayout()
        footer.setContentsMargins(16, 0, 16, 12)
        out = QGroupBox()
        self._t(out.setTitle, "box_out")
        out_layout = QGridLayout(out)
        self._out_layout = out_layout
        self.fw_dir = QgsFileWidget()
        self.fw_dir.setStorageMode(QgsFileWidget.GetDirectory)
        self._t(self.fw_dir.setDialogTitle, "folder_title")
        self.chk_monthly = QCheckBox()
        self._t(self.chk_monthly.setText, "chk_monthly")
        self.chk_monthly.setChecked(True)
        self.chk_annual = QCheckBox()
        self._t(self.chk_annual.setText, "chk_annual")
        self.chk_annual.setChecked(True)
        self.chk_load = QCheckBox()
        self._t(self.chk_load.setText, "chk_load")
        self.chk_load.setChecked(True)
        lbl = QLabel()
        self._t(lbl.setText, "folder")
        out_layout.addWidget(lbl, 0, 0)
        out_layout.addWidget(self.fw_dir, 0, 1, 1, 3)
        out_layout.addWidget(self.chk_monthly, 1, 1)
        out_layout.addWidget(self.chk_annual, 1, 2)
        out_layout.addWidget(self.chk_load, 1, 3)
        self.cb_gis = QComboBox()
        for code in ("gpkg", "shp"):
            self.cb_gis.addItem(tr("gis_" + code), code)
        self.cb_org = QComboBox()
        for code in ("empile", "separe"):
            self.cb_org.addItem(tr("org_" + code), code)
        lbl = QLabel()
        self._t(lbl.setText, "gis_format")
        out_layout.addWidget(lbl, 3, 0)
        out_layout.addWidget(self.cb_gis, 3, 1)
        out_layout.addWidget(self.cb_org, 3, 2, 1, 2)
        self.cb_format = QComboBox()
        self.cb_format.addItem(tr("fmt_excel"), "excel")
        self.cb_format.addItem(tr("fmt_qgis"), "qgis")
        lbl = QLabel()
        self._t(lbl.setText, "csv_format")
        out_layout.addWidget(lbl, 2, 0)
        out_layout.addWidget(self.cb_format, 2, 1, 1, 3)
        # Listes déroulantes : elles peuvent rétrécir avec la fenêtre.
        for combo in (self.cb_gis, self.cb_org, self.cb_format):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        footer.addWidget(out)
        content.addLayout(footer)
        page.setWidget(self._content)
        root.addWidget(page, 1)

        # Suivi et boutons restent visibles quelle que soit la taille de la fenêtre.
        footer = QVBoxLayout()
        footer.setContentsMargins(16, 6, 16, 12)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(55)
        footer.addWidget(self.progress)
        footer.addWidget(self.log)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_stop = QPushButton()
        self._t(self.btn_stop.setText, "btn_stop")
        self.btn_stop.setEnabled(False)
        self.btn_close = QPushButton()
        self._t(self.btn_close.setText, "btn_close")
        self.btn_go = QPushButton()
        self._t(self.btn_go.setText, "btn_go")
        self.btn_go.setObjectName("primary")
        buttons.addWidget(self.btn_stop)
        buttons.addWidget(self.btn_close)
        buttons.addWidget(self.btn_go)
        footer.addLayout(buttons)
        root.addLayout(footer)

        self.mode_group.buttonClicked.connect(
            lambda btn: self.stack.setCurrentIndex(self.mode_group.id(btn)))
        self.cb_source.currentIndexChanged.connect(self._on_source_changed)
        self.btn_go.clicked.connect(self._on_download)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_close.clicked.connect(self.close)
        self.cb_preset.currentIndexChanged.connect(self._on_preset)
        # Une date modifiée à la main : le raccourci affiché ne serait plus vrai.
        for widget in (self.cb_start_month, self.cb_end_month):
            widget.currentIndexChanged.connect(self._clear_preset)
        for widget in (self.sp_start_year, self.sp_end_year):
            widget.valueChanged.connect(self._clear_preset)
        self.cb_step.currentIndexChanged.connect(self._on_step)
        self._load_settings()

    # --- période
    @staticmethod
    def _period_row(year, month):
        """Ligne « mois + année » : se saisit sans piège, contrairement à un champ date."""
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        cb = QComboBox()
        for name in tr("months").split(","):
            cb.addItem(name)
        cb.setCurrentIndex(month - 1)
        sp = QSpinBox()
        sp.setRange(1981, QDate.currentDate().year())
        sp.setValue(year)
        lay.addWidget(cb, 1)
        lay.addWidget(sp)
        return cb, sp, row

    def _period_dates(self):
        """(début, fin) en QDate : premier jour du mois de début, dernier jour du mois de fin."""
        start = QDate(self.sp_start_year.value(), self.cb_start_month.currentIndex() + 1, 1)
        end = QDate(self.sp_end_year.value(), self.cb_end_month.currentIndex() + 1, 1)
        return start, end.addMonths(1).addDays(-1)

    def _on_preset(self, *_):
        """Applique le raccourci choisi, qui reste affiché dans la liste."""
        years = self.cb_preset.currentData()
        if not years:
            return
        last = QDate.currentDate().year() - 1       # dernière année civile complète
        self._set_period(last - years + 1, 0, last, 11)

    def _set_period(self, start_year, start_month, end_year, end_month):
        """Écrit la période sans effacer le raccourci affiché."""
        self._applying_period = True
        self.sp_start_year.setValue(start_year)
        self.cb_start_month.setCurrentIndex(start_month)
        self.sp_end_year.setValue(end_year)
        self.cb_end_month.setCurrentIndex(end_month)
        self._applying_period = False

    def _clear_preset(self, *_):
        if not self._applying_period:
            self.cb_preset.setCurrentIndex(0)

    def _on_step(self, *_):
        # Le résumé mensuel n'a de sens qu'avec le pas quotidien.
        self.chk_monthly.setEnabled(self.cb_step.currentData() == "quotidien")

    # --- réglages mémorisés
    def _load_settings(self):
        s = QSettings(SETTINGS, "NPDownloader")
        folder = s.value("dossier", "") or ""
        if not (folder and os.path.isdir(folder)) and os.path.isdir(DEFAULT_FOLDER):
            folder = DEFAULT_FOLDER
        if folder:
            self.fw_dir.setFilePath(folder)
        fmt = self.cb_format.findData(s.value("format", "excel"))
        if fmt >= 0:
            self.cb_format.setCurrentIndex(fmt)
        step = self.cb_step.findData(s.value("pas", "quotidien"))
        if step >= 0:
            self.cb_step.setCurrentIndex(step)
        period = str(s.value("periode", "") or "").split(",")
        if len(period) == 4 and all(v.isdigit() for v in period):
            self._set_period(*(int(v) for v in period))
        preset = self.cb_preset.findData(int(s.value("raccourci", 0) or 0))
        if preset > 0:
            self.cb_preset.setCurrentIndex(preset)    # recalcule les années du raccourci
        source = s.value("source", DEFAULT_SOURCE)
        index = self.cb_source.findData(source)
        if index >= 0 and index != self.cb_source.currentIndex():
            self.cb_source.setCurrentIndex(index)      # déclenche _on_source_changed
        saved = s.value(f"variables_{self._source}", None)
        if saved:
            wanted = set(str(saved).split(","))
            for code, cb in self.param_checks.items():
                cb.setChecked(code in wanted)
        for key, combo in (("couches", self.cb_gis), ("organisation", self.cb_org)):
            index = combo.findData(s.value(key, ""))
            if index >= 0:
                combo.setCurrentIndex(index)
        for key, widget in (("mensuel", self.chk_monthly), ("bilan_annuel", self.chk_annual),
                            ("ajouter", self.chk_load)):
            value = s.value(key, None)
            if value is not None:
                widget.setChecked(str(value).lower() == "true")

    def _save_settings(self, folder, params):
        s = QSettings(SETTINGS, "NPDownloader")
        s.setValue("dossier", folder)
        s.setValue("source", self._source)
        s.setValue(f"variables_{self._source}", ",".join(params))
        s.setValue("pas", self.cb_step.currentData())
        s.setValue("periode", ",".join(str(v) for v in (
            self.sp_start_year.value(), self.cb_start_month.currentIndex(),
            self.sp_end_year.value(), self.cb_end_month.currentIndex())))
        s.setValue("raccourci", self.cb_preset.currentData() or 0)
        s.setValue("format", self.cb_format.currentData())
        s.setValue("mensuel", self.chk_monthly.isChecked())
        s.setValue("bilan_annuel", self.chk_annual.isChecked())
        s.setValue("couches", self.cb_gis.currentData())
        s.setValue("organisation", self.cb_org.currentData())
        s.setValue("ajouter", self.chk_load.isChecked())

    # --- pages de saisie
    def _page_canvas(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        text = QLabel()
        self._t(text.setText, "canvas_help")
        text.setWordWrap(True)
        self.btn_canvas = QPushButton()
        self._t(self.btn_canvas.setText, "btn_canvas")
        self.btn_canvas.setObjectName("primary")
        self.btn_canvas.clicked.connect(self._capture_canvas)
        layout.addWidget(text)
        layout.addWidget(self.btn_canvas)
        layout.addStretch(1)
        return page

    def _page_layer(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.cb_layer = QgsMapLayerComboBox()
        self.cb_layer.setFilters(_vector_filter())
        self.chk_touch = QCheckBox()
        self._t(self.chk_touch.setText, "chk_touch")
        self.chk_touch.setChecked(True)
        self.btn_layer = QPushButton()
        self._t(self.btn_layer.setText, "btn_layer")
        self.btn_layer.setObjectName("primary")
        self.btn_layer.clicked.connect(self._apply_zone)
        label = QLabel()
        self._t(label.setText, "layer_label")
        layout.addWidget(label)
        layout.addWidget(self.cb_layer)
        layout.addWidget(self.chk_touch)
        layout.addWidget(self.btn_layer)
        layout.addStretch(1)
        return page

    def _page_point(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.ed_lat = QLineEdit()
        self._t(self.ed_lat.setPlaceholderText, "ph_lat")
        self.ed_lon = QLineEdit()
        self._t(self.ed_lon.setPlaceholderText, "ph_lon")
        self.btn_point = QPushButton()
        self._t(self.btn_point.setText, "btn_point")
        self.btn_point.setObjectName("primary")
        self.btn_point.clicked.connect(self._apply_zone)
        label = QLabel()
        self._t(label.setText, "point_label")
        layout.addWidget(label)
        layout.addWidget(self.ed_lat)
        layout.addWidget(self.ed_lon)
        layout.addWidget(self.btn_point)
        layout.addStretch(1)
        return page

    def _page_box(self):
        page = QWidget()
        layout = QGridLayout(page)
        self.ed_n = QLineEdit()
        self.ed_w = QLineEdit()
        self.ed_s = QLineEdit()
        self.ed_e = QLineEdit()
        for ed, key in ((self.ed_n, "north"), (self.ed_w, "west"),
                        (self.ed_s, "south"), (self.ed_e, "east")):
            self._t(ed.setPlaceholderText, key)
        self.btn_box = QPushButton()
        self._t(self.btn_box.setText, "btn_box")
        self.btn_box.setObjectName("primary")
        self.btn_box.clicked.connect(self._apply_zone)
        label = QLabel()
        self._t(label.setText, "box_label")
        layout.addWidget(label, 0, 0, 1, 2)
        layout.addWidget(self.ed_n, 1, 0, 1, 2)
        layout.addWidget(self.ed_w, 2, 0)
        layout.addWidget(self.ed_e, 2, 1)
        layout.addWidget(self.ed_s, 3, 0, 1, 2)
        layout.addWidget(self.btn_box, 4, 0, 1, 2)
        layout.setRowStretch(5, 1)
        return page

    def _spec(self):
        return core.SOURCES[self._source]

    def _rebuild_params(self):
        """Recrée les cases à cocher des variables selon la source choisie."""
        while self.param_layout.count():
            item = self.param_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.param_checks = {}
        self._group_labels = []
        spec = self._spec()
        for group, codes in spec["groupes"]:
            if group:
                label = QLabel(tr(group))
                label.setObjectName("group")
                self._group_labels.append((label, group))
                self.param_layout.addWidget(label)
            for code in codes:
                cb = QCheckBox(f"{param_label(code)}  [{code}]")
                cb.setToolTip(cb.text())
                cb.setChecked(code in spec["defaut"])
                self.param_checks[code] = cb
                self.param_layout.addWidget(cb)
        self.param_layout.addStretch(1)
        self._fit_params()

    def _fit_params(self):
        """Largeur de la liste ajustée au plus long libellé : pas de défilement horizontal."""
        widgets = list(self.param_checks.values()) + [label for label, _ in self._group_labels]
        for widget in widgets:
            widget.ensurePolished()
        longest = max(w.sizeHint().width() for w in widgets)
        margins = self.param_layout.contentsMargins()
        bar = self.param_scroll.verticalScrollBar().sizeHint().width()
        needed = longest + margins.left() + margins.right() + bar + 8
        # En étroit, la liste suit la fenêtre et défile seule si un libellé dépasse.
        self.param_scroll.setMinimumWidth(0 if getattr(self, "_narrow", False) else min(needed, LARGEUR_LISTE))

    def _on_source_changed(self, *_):
        self._source = self.cb_source.currentData()
        self._rebuild_params()
        # La grille dépend de la source : si une zone était prise, on la recalcule.
        if self._cells:
            self._apply_zone()

    def _log(self, text):
        self.log.appendPlainText(text)
        QApplication.processEvents()

    def _mode(self):
        return MODES[self.mode_group.checkedId()]

    # ------------------------------------------------------------------ canevas
    def _capture_canvas(self):
        """Fige l'emprise visible du canevas, reprojetée en WGS 84, puis calcule les cellules."""
        canvas = self.iface.mapCanvas()
        crs = canvas.mapSettings().destinationCrs()
        if not crs.isValid():
            QMessageBox.warning(self, "NP Downloader", tr("bad_crs"))
            return
        extent = canvas.extent()
        if crs != WGS84:
            transform = QgsCoordinateTransform(crs, WGS84, QgsProject.instance().transformContext())
            try:
                extent = transform.transformBoundingBox(extent)
            except Exception:
                QMessageBox.warning(self, "NP Downloader", tr("bad_reproj"))
                return
        self._canvas_bbox = (
            max(-180.0, extent.xMinimum()), max(-90.0, extent.yMinimum()),
            min(180.0, extent.xMaximum()), min(90.0, extent.yMaximum()),
        )
        self._apply_zone()

    # ------------------------------------------------------------------ zone -> cellules
    @staticmethod
    def _number(text, name, low, high):
        try:
            value = float(text.strip().replace(",", "."))
        except ValueError:
            raise core.PowerError(tr("bad_value", name=name))
        if not low <= value <= high:
            raise core.PowerError(tr("out_of_range", name=name, low=low, high=high))
        return value

    def _compute_cells(self):
        """Retourne (cellules, emprise (O, S, E, N)) en WGS 84, selon la source choisie."""
        mode = self._mode()

        if mode == "point":
            lat = self._number(self.ed_lat.text(), "Latitude", -90, 90)
            lon = self._number(self.ed_lon.text(), "Longitude", -180, 180)
            # La donnée est celle de la cellule de la grille qui contient le point.
            return [core.snap_to_grid(lon, lat, *self._steps())], (lon, lat, lon, lat)

        if mode == "box":
            north = self._number(self.ed_n.text(), tr("north"), -90, 90)
            south = self._number(self.ed_s.text(), tr("south"), -90, 90)
            west = self._number(self.ed_w.text(), tr("west"), -180, 180)
            east = self._number(self.ed_e.text(), tr("east"), -180, 180)
            cells = core.grid_cells(west, south, east, north, *self._steps())
            return self._check_count(cells), (west, south, east, north)

        if mode == "canvas":
            if self._canvas_bbox is None:
                raise core.PowerError(tr("need_canvas"))
            west, south, east, north = self._canvas_bbox
            cells = core.grid_cells(west, south, east, north, *self._steps())
            return self._check_count(cells), (west, south, east, north)

        layer = self.cb_layer.currentLayer()
        if layer is None:
            raise core.PowerError(tr("need_layer"))
        if not layer.crs().isValid():
            raise core.PowerError(tr("layer_no_crs"))
        transform = QgsCoordinateTransform(
            layer.crs(), WGS84, QgsProject.instance().transformContext()
        )
        extent = transform.transformBoundingBox(layer.extent())
        if extent.isEmpty() or extent.isNull():
            raise core.PowerError(tr("layer_empty"))
        west, south = extent.xMinimum(), extent.yMinimum()
        east, north = extent.xMaximum(), extent.yMaximum()
        cells = core.grid_cells(west, south, east, north, *self._steps())

        if self.chk_touch.isChecked():
            geoms = []
            for feature in layer.getFeatures():
                geom = feature.geometry()
                if geom.isNull():
                    continue
                geom.transform(transform)
                geoms.append(geom)
            kept = []
            for lon, lat in cells:
                rect = QgsGeometry.fromRect(QgsRectangle(*core.cell_rect(lon, lat, *self._steps())))
                if any(g.intersects(rect) for g in geoms):
                    kept.append((lon, lat))
            if kept:
                cells = kept
            else:
                self._log(tr("no_touch"))
        return self._check_count(cells), (west, south, east, north)

    def _steps(self):
        spec = self._spec()
        return spec["lat_step"], spec["lon_step"]

    def _check_count(self, cells):
        spec = self._spec()
        maximum = spec["max_cells"]
        if self.cb_step.currentData() != "quotidien":
            maximum = spec.get("max_cells_series", maximum)
        if len(cells) > maximum:
            advice = tr("advice_nasa" if self._source == "nasa" else "advice_era5")
            raise core.PowerError(tr("too_many", n=len(cells), maximum=maximum, advice=advice))
        if not cells:
            raise core.PowerError(tr("no_cell"))
        return cells

    # ------------------------------------------------------------------ aperçu
    def _apply_zone(self):
        """Calcule les cellules de la source choisie, affiche les coordonnées et l'aperçu."""
        try:
            cells, bbox = self._compute_cells()
        except core.PowerError as exc:
            QMessageBox.warning(self, "NP Downloader", str(exc))
            return
        self._cells = cells
        self._bbox = bbox
        self._show_info()
        # Avec le canevas, la carte reste telle que l'utilisateur l'a cadrée.
        self._show_preview(cells, bbox, zoom=self._mode() != "canvas")

    def _show_info(self):
        """Coordonnées retenues et nombre de cellules, dans la langue courante."""
        if not self._bbox:
            self.lbl_bbox.setText(tr("no_area"))
            self.lbl_cells.setText("")
            return
        west, south, east, north = self._bbox
        f = "{:.4f}".format
        if west == east and south == north:
            c_lon, c_lat = self._cells[0]
            self.lbl_bbox.setText(tr("point_info", lat=f(south), lon=f(west), clat=f(c_lat), clon=f(c_lon)))
        else:
            self.lbl_bbox.setText(tr("bbox_info", n=f(north), s=f(south), w=f(west), e=f(east)))
        self.lbl_cells.setText(tr("cells_info", n=len(self._cells)))

    def _show_preview(self, cells, bbox, zoom=True):
        """Rectangle temporaire de la zone d'étude : dessiné sur le canevas, sans créer de couche."""
        self._remove_preview()
        west, south, east, north = bbox
        if west == east and south == north:   # point : on montre sa cellule de la grille
            west, south, east, north = core.cell_rect(*cells[0], *self._steps())
        rect = QgsRectangle(west, south, east, north)
        canvas = self.iface.mapCanvas()
        band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        band.setStrokeColor(QColor(156, 107, 78))
        band.setFillColor(QColor(156, 107, 78, 35))
        band.setWidth(2)
        band.setToGeometry(QgsGeometry.fromRect(rect), WGS84)
        self._preview = band
        if not zoom:
            return

        # Zoom : l'emprise en degrés est reprojetée dans le système de la carte.
        view = QgsRectangle(rect)
        view.grow(max(rect.width(), rect.height()) * 0.25)
        transform = QgsCoordinateTransform(
            WGS84, canvas.mapSettings().destinationCrs(),
            QgsProject.instance().transformContext(),
        )
        canvas.setExtent(transform.transformBoundingBox(view))
        canvas.refresh()

    def _remove_preview(self, *_):
        if self._preview is not None:
            self.iface.mapCanvas().scene().removeItem(self._preview)
            self._preview = None

    # ------------------------------------------------------------------ téléchargement
    def _on_stop(self):
        self._cancel = True
        if self._worker is not None:
            self._worker.annule = True
        self._log(tr("stop_asked"))

    def _set_running(self, running):
        self._running = running
        self.btn_go.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        self.btn_close.setEnabled(not running)
        QApplication.processEvents()

    def _on_download(self):
        try:
            # Recalcul à partir de la source choisie ; le téléchargement ne déplace jamais la carte.
            cells, bbox = self._compute_cells()
            self._cells = cells
            params = [c for c, cb in self.param_checks.items() if cb.isChecked()]
            if not params:
                raise core.PowerError(tr("need_var"))
            start, end = self._period_dates()
            latest = QDate.currentDate().addDays(-DELAI_JOURS)
            if end > latest:
                end = latest
                self._log(tr("end_clamped", date=end.toString("dd/MM/yyyy")))
            if start > end:
                raise core.PowerError(tr("start_after_end"))
            step = self.cb_step.currentData()
            if step == "annuel" and not any(
                QDate(y, 1, 1) >= start and QDate(y, 12, 31) <= end
                for y in range(start.year(), end.year() + 1)
            ):
                raise core.PowerError(tr("need_full_year"))
            folder = self.fw_dir.filePath().strip()
            if not folder or not os.path.isdir(folder):
                raise core.PowerError(tr("need_folder"))
        except core.PowerError as exc:
            QMessageBox.warning(self, "NP Downloader", str(exc))
            return

        self._save_settings(folder, params)
        start_s, end_s = start.toString("yyyyMMdd"), end.toString("yyyyMMdd")
        source, spec = self._source, self._spec()
        self.log.clear()

        # Reprise : même zone, mêmes variables, même période et même source => on garde les cellules déjà reçues.
        key = (source, step, tuple(cells), tuple(params), start_s, end_s)
        if key != self._job_key:
            self._job_key, self._done = key, {}
        elif self._done:
            self._log(tr("resume", n=len(self._done)))
        self._job = {"folder": folder, "params": params, "start_s": start_s, "end_s": end_s,
                     "spec": spec, "cells": cells, "step": step}
        self.progress.setValue(0)
        self._cancel = False
        self._show_preview(cells, bbox, zoom=False)   # effacé dès la fin du téléchargement
        self._set_running(True)

        self._worker = Telechargeur(source, cells, self._done, params, start_s, end_s, step, self)
        self._worker.message.connect(self._log)
        self._worker.message.connect(self._restart_wait)
        self._restart_wait()
        self._worker.avancement.connect(self.progress.setValue)
        self._worker.finished.connect(self._on_worker_done)
        self._worker.start()

    def _restart_wait(self, *_):
        self._silence = 0
        self._wait_timer.start()

    def _on_waiting(self):
        self._silence += self._wait_timer.interval() // 1000
        self._log(tr("waiting", s=self._silence))

    def _on_worker_done(self):
        self._wait_timer.stop()
        worker = self._worker
        self._set_running(False)
        self._remove_preview()
        if worker.erreur_fatale:
            self._job_key, self._done = None, {}
            QMessageBox.critical(self, "NP Downloader", worker.erreur_fatale)
            return
        self._cancel = worker.annule
        self._failed = list(worker.echecs)
        if not self._done:
            QMessageBox.critical(
                self, "NP Downloader",
                tr("nothing"),
            )
            return
        incomplete = len(self._done) < len(self._job["cells"])
        if incomplete:
            self._log(tr("incomplete_log"))
            box = QMessageBox(self)
            box.setWindowTitle("NP Downloader")
            box.setText(tr("incomplete_ask", done=len(self._done), total=len(self._job["cells"])))
            b_yes = box.addButton(tr("yes"), QMessageBox.YesRole)
            box.addButton(tr("no"), QMessageBox.NoRole)
            box.exec_()
            if box.clickedButton() is not b_yes:
                return
        self._finalize()

    def _finalize(self):
        job = self._job
        folder, params, spec = job["folder"], job["params"], job["spec"]
        start_s, end_s = job["start_s"], job["end_s"]
        failures = [f"C{i:02d}" for i in self._failed]
        records, years = [], []
        for i in sorted(self._done):
            lon, lat = job["cells"][i - 1]
            for source_rows, target in zip(self._done[i], (records, years)):
                for r in source_rows:
                    row = dict(r)
                    row.update({"id": f"C{i:02d}", "lon": lon, "lat": lat})
                    target.append(row)
        if len(self._done) == len(job["cells"]):
            self._job_key, self._done = None, {}   # téléchargement complet : rien à reprendre

        # Tout dans un seul dossier ; un fichier couvre toute la période et tous les points.
        # Noms de fichiers, de couches et de colonnes dans la langue choisie.
        step = job["step"]
        core.set_format(self.cb_format.currentData())
        gis, separate = self.cb_gis.currentData(), self.cb_org.currentData() == "separe"
        tag = f"{start_s}_{end_s}"
        prefix = spec["fichier"]

        # niveaux de sortie : (pas, lignes, résumé calculé ?)
        levels = [(step, records, False)]
        if step == "quotidien" and self.chk_monthly.isChecked():
            levels.append(("mensuel", core.monthly_summary(records, params), True))
        if step != "annuel" and self.chk_annual.isChecked():
            if years:
                levels.append(("annuel", years, True))
            else:
                self._log(tr("no_full_year"))

        # couches SIG : (niveau, nom de couche, table)
        layers = []
        for level, rows, summary in levels:
            for group in ([[p] for p in params] if separate else [params]):
                name = f"{field(group[0]) if separate else field('toutes')}_{field('historique')}_{field(level)}"
                layers.append((level, name, core.table(rows, group, level, summary)))

        # Table pour l'interpolation : un point par emplacement, une couche par variable.
        annual = records if step == "annuel" else years
        wide = None
        if annual and (step == "annuel" or self.chk_annual.isChecked()):
            wide = core.interpolation_table(annual, params)
            split = separate
            if not split and gis == "shp" and len(wide[0]) > 250:
                split = True
                self._log(tr("shp_too_wide"))
            if split:
                for p in params:
                    layers.append(("carte", f"{field(p)}_{field('carte')}", core.interpolation_table(annual, [p])))
            else:
                name = field(params[0]) if len(params) == 1 else field("toutes")
                layers.append(("carte", f"{name}_{field('carte')}", wide))
        for cell_id, year, value, median in core.suspect_rain(annual, params):
            self._log(tr("suspect_rain", year=year, id=cell_id, value=round(value), median=round(median)))

        names = {("csv", level): f"{prefix}_{field('historique')}_{field(level)}_{tag}.csv"
                 for level, _r, _s in levels}
        if wide:
            names["wide"] = f"{prefix}_{field('carte')}_{tag}.csv"
        if gis == "gpkg":
            names["gpkg"] = f"{prefix}_{field(step)}_{tag}.gpkg"
        else:
            for _level, name, _table in layers:
                names[("shp", name)] = f"{prefix}_{name}_{tag}.shp"
        existing = [n for n in names.values() if os.path.exists(os.path.join(folder, n))]
        replace = True
        if existing:
            box = QMessageBox(self)
            box.setWindowTitle("NP Downloader")
            shown = existing[:10] + (["..."] if len(existing) > 10 else [])
            box.setText(tr("exists", files="\n".join(shown)))
            b_replace = box.addButton(tr("replace"), QMessageBox.AcceptRole)
            b_keep = box.addButton(tr("keep"), QMessageBox.ActionRole)
            box.addButton(tr("cancel"), QMessageBox.RejectRole)
            box.exec_()
            if box.clickedButton() is b_keep:
                replace = False
            elif box.clickedButton() is not b_replace:
                self._log(tr("write_cancelled"))
                return

        def target_path(key):
            name = names[key]
            if replace:
                path = os.path.join(folder, name)
                self._release_layers(path)
                return path
            return self._free_path(folder, name)

        if replace:
            for name in existing:
                self._release_layers(os.path.join(folder, name))
            self._remove_empty_groups()
        to_load = []   # (niveau, nom de couche, source OGR, table)
        try:
            # Le CSV est toujours produit, pour travailler dans Excel.
            for level, rows, summary in levels:
                path = target_path(("csv", level))
                if not summary and level == "quotidien":
                    core.write_daily_csv(path, rows, params)
                elif not summary:
                    core.write_series_csv(path, rows, params, "mois" if level == "mensuel" else "annee")
                elif level == "mensuel":
                    core.write_monthly_csv(path, rows, params)
                else:
                    core.write_annual_csv(path, rows, params)
                self._log(tr("written", path=path))
            if wide:
                path = target_path("wide")
                core.write_table_csv(path, wide)
                self._log(tr("written", path=path))
            if step != "quotidien" and any(p in core.MOYENNE_JOURNALIERE or p == "precipitation_sum" for p in params):
                self._log(tr("rain_month" if step == "mensuel" else "rain_year"))

            self._log(tr("writing_gis"))
            QApplication.processEvents()
            if gis == "gpkg":
                path = target_path("gpkg")
                gis_export.write_gpkg(path, [(name, tab) for _l, name, tab in layers],
                                      progress=lambda _n: QApplication.processEvents())
                self._log(tr("written", path=path))
                to_load = [(level, name, f"{path}|layername={name}", tab) for level, name, tab in layers]
            else:
                for level, name, tab in layers:
                    path = target_path(("shp", name))
                    gis_export.write_shp(path, tab)
                    self._save_aliases(path, tab[0])
                    to_load.append((level, name, path, tab))
                    self._log(tr("written", path=path))
                    QApplication.processEvents()
        except OSError as exc:
            QMessageBox.critical(
                self, "NP Downloader",
                tr("write_error", error=exc),
            )
            return

        if self.chk_load.isChecked():
            self._load_layers(f"NP {field(step)} {tag}", to_load)

        message = tr("saved", n=len(records), folder=folder)
        if failures:
            message += tr("failed_cells", cells=", ".join(failures))
        if self._cancel:
            message += tr("stopped")
        self.iface.messageBar().pushSuccess("NP Downloader", message)

    @staticmethod
    def _save_aliases(path, columns):
        """Shapefile : un fichier .qml fait afficher les noms complets dans la table de QGIS."""
        layer = QgsVectorLayer(path, "alias", "ogr")
        if not layer.isValid():
            return
        for long_name, short_name, _kind in columns:
            index = layer.fields().indexOf(short_name)
            if index >= 0 and long_name != short_name:
                layer.setFieldAlias(index, long_name)
        layer.saveNamedStyle(os.path.splitext(path)[0] + ".qml", categories=QgsMapLayer.Fields)

    def _load_layers(self, title, entries):
        """Un groupe par téléchargement : les tables pour carte en haut et cochées,
        l'historique en dessous dans un sous-groupe décoché."""
        main = QgsProject.instance().layerTreeRoot().insertGroup(0, title)
        has_map = any(level == "carte" for level, _n, _s, _t in entries)
        history = None
        for level, name, source, _table in sorted(entries, key=lambda e: e[0] != "carte"):
            parent = main
            if level != "carte":
                if history is None:
                    history = main.addGroup(field("historique"))
                    history.setItemVisibilityChecked(not has_map)
                    history.setExpanded(not has_map)
                parent = history
            layer = QgsVectorLayer(source, name, "ogr")
            if not layer.isValid():
                self._log(tr("load_failed", path=source, detail=""))
                continue
            QgsProject.instance().addMapLayer(layer, False)
            parent.addLayer(layer).setExpanded(False)

    @staticmethod
    def _remove_empty_groups():
        """Retire les groupes du plugin vidés par le remplacement des fichiers."""
        root = QgsProject.instance().layerTreeRoot()
        for group in list(root.findGroups()):
            if group.name().startswith("NP "):
                for child in list(group.findGroups()):
                    if not child.findLayers():
                        group.removeChildNode(child)
                if not group.children():
                    root.removeChildNode(group)

    @staticmethod
    def _release_layers(path):
        """Retire du projet les couches qui lisent ce fichier, avant de le remplacer."""
        target = os.path.normcase(os.path.normpath(path))
        for layer in list(QgsProject.instance().mapLayers().values()):
            local = layer.source().split("|")[0]
            if os.path.normcase(os.path.normpath(local)) == target:
                QgsProject.instance().removeMapLayer(layer.id())

    @staticmethod
    def _free_path(folder, name):
        """Évite d'écraser un fichier existant en ajoutant _2, _3..."""
        base, ext = os.path.splitext(name)
        path, n = os.path.join(folder, name), 2
        while os.path.exists(path):
            path = os.path.join(folder, f"{base}_{n}{ext}")
            n += 1
        return path

    def closeEvent(self, event):
        if self._running:
            event.ignore()
            self._log(tr("running"))
            return
        self._remove_preview()
        super().closeEvent(event)
