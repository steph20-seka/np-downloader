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
    QgsFillSymbol, QgsGeometry, QgsMapLayerProxyModel, QgsProject,
    QgsRectangle, QgsSingleSymbolRenderer, QgsVectorLayer,
)
from qgis.gui import QgsFileWidget, QgsMapLayerComboBox
import time

from qgis.PyQt.QtCore import QDate, QSettings, QThread, QUrl, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from . import power_core as core
from .i18n import language, param_label, set_language, tr

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
DEFAULT_SOURCE = "nasa"
SETTINGS = "NPDownloader"
DEFAULT_FOLDER = "P:/Projets SIG"
# Les jeux de données ont quelques jours de retard : on ne demande pas plus récent.
DELAI_JOURS = 7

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
        """Lignes d'une cellule au pas choisi : NASA a une API mensuelle, ERA5 est agrégé depuis le quotidien."""
        if self.step == "quotidien":
            return core.fetch_point(self.source, lon, lat, self.start_s, self.end_s, self.params)
        if self.source == "nasa":
            return core.fetch_nasa_series(lon, lat, self.start_s, self.end_s, self.params, self.step)
        rows = core.fetch_point(self.source, lon, lat, self.start_s, self.end_s, self.params)
        return core.aggregate_daily(rows, self.params, self.step)

    def _sonde(self):
        """Un court extrait de la première cellule : chaque variable cochée doit contenir des valeurs."""
        lon, lat = self.cells[0]
        debut = QDate.fromString(self.start_s, "yyyyMMdd")
        fin = min(debut.addDays(4), QDate.fromString(self.end_s, "yyyyMMdd")).toString("yyyyMMdd")
        self.message.emit(tr("probing"))
        if self.step != "quotidien" and self.source == "nasa":
            rows = self._requete(lambda: core.fetch_nasa_series(lon, lat, self.start_s, self.start_s, self.params, "mensuel"))
        else:
            rows = self._requete(lambda: core.fetch_point(self.source, lon, lat, self.start_s, fin, self.params))
        vides = [p for p in self.params if not any(r.get(p) is not None for r in rows)]
        if vides:
            raise core.PowerError(tr("probe_empty", vars=", ".join(vides)))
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
                self.message.emit(tr("received", n=len(rows), unit=tr("unit_" + self.step)))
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
        self._preview_id = None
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
        self._build_ui()
        self.finished.connect(self._remove_preview)

    # ------------------------------------------------------------------ langue
    def _t(self, setter, key):
        """Écrit le texte maintenant et le réécrira à chaque changement de langue."""
        setter(tr(key))
        self._texts.append((setter, key))

    def _retranslate(self):
        for setter, key in self._texts:
            setter(tr(key))
        for combo, prefix in ((self.cb_source, "src_"), (self.cb_step, "step_"),
                              (self.cb_preset, "preset_"), (self.cb_format, "fmt_")):
            for i in range(combo.count()):
                combo.setItemText(i, tr(f"{prefix}{combo.itemData(i)}"))
        for combo in (self.cb_start_month, self.cb_end_month):
            for i, name in enumerate(tr("months").split(",")):
                combo.setItemText(i, name)
        for code, cb in self.param_checks.items():
            cb.setText(f"{param_label(code)}  [{code}]")
        for label, key in self._group_labels:
            label.setText(tr(key))
        self._fit_params()
        self._show_info()
        layer = QgsProject.instance().mapLayer(self._preview_id) if self._preview_id else None
        if layer is not None:
            layer.setName(tr("preview"))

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
        titles.addWidget(name)
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch(1)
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

        body = QWidget()
        cols = QHBoxLayout(body)
        cols.setContentsMargins(16, 14, 16, 8)
        cols.setSpacing(16)
        root.addWidget(body)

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
        self.stack.setMinimumSize(290, 190)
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
        info.setMinimumHeight(120)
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
        scroll.setMinimumHeight(190)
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
        self.fw_dir = QgsFileWidget()
        self.fw_dir.setStorageMode(QgsFileWidget.GetDirectory)
        self._t(self.fw_dir.setDialogTitle, "folder_title")
        self.chk_monthly = QCheckBox()
        self._t(self.chk_monthly.setText, "chk_monthly")
        self.chk_monthly.setChecked(True)
        self.chk_cells = QCheckBox()
        self._t(self.chk_cells.setText, "chk_cells")
        self.chk_cells.setChecked(True)
        self.chk_load = QCheckBox()
        self._t(self.chk_load.setText, "chk_load")
        self.chk_load.setChecked(True)
        lbl = QLabel()
        self._t(lbl.setText, "folder")
        out_layout.addWidget(lbl, 0, 0)
        out_layout.addWidget(self.fw_dir, 0, 1, 1, 3)
        out_layout.addWidget(self.chk_monthly, 1, 1)
        out_layout.addWidget(self.chk_cells, 1, 2)
        out_layout.addWidget(self.chk_load, 1, 3)
        self.cb_format = QComboBox()
        self.cb_format.addItem(tr("fmt_excel"), "excel")
        self.cb_format.addItem(tr("fmt_qgis"), "qgis")
        lbl = QLabel()
        self._t(lbl.setText, "csv_format")
        out_layout.addWidget(lbl, 2, 0)
        out_layout.addWidget(self.cb_format, 2, 1, 1, 3)
        footer.addWidget(out)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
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
        years = self.cb_preset.currentData()
        if not years:
            return
        last = QDate.currentDate().year() - 1       # dernière année civile complète
        self.sp_start_year.setValue(last - years + 1)
        self.cb_start_month.setCurrentIndex(0)
        self.sp_end_year.setValue(last)
        self.cb_end_month.setCurrentIndex(11)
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
        source = s.value("source", DEFAULT_SOURCE)
        index = self.cb_source.findData(source)
        if index >= 0 and index != self.cb_source.currentIndex():
            self.cb_source.setCurrentIndex(index)      # déclenche _on_source_changed
        saved = s.value(f"variables_{self._source}", None)
        if saved:
            wanted = set(str(saved).split(","))
            for code, cb in self.param_checks.items():
                cb.setChecked(code in wanted)
        for key, widget in (("mensuel", self.chk_monthly), ("cellules", self.chk_cells),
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
        s.setValue("format", self.cb_format.currentData())
        s.setValue("mensuel", self.chk_monthly.isChecked())
        s.setValue("cellules", self.chk_cells.isChecked())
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
        self.param_scroll.setMinimumWidth(longest + margins.left() + margins.right() + bar + 8)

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
        self._remove_preview()
        layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=id:string", tr("preview"), "memory")
        features = []
        for i, (lon, lat) in enumerate(cells, start=1):
            feature = QgsFeature(layer.fields())
            feature.setAttributes([f"C{i:02d}"])
            feature.setGeometry(QgsGeometry.fromRect(QgsRectangle(*core.cell_rect(lon, lat, *self._steps()))))
            features.append(feature)
        layer.dataProvider().addFeatures(features)
        layer.updateExtents()
        symbol = QgsFillSymbol.createSimple(
            {"color": "252,61,33,45", "outline_color": "252,61,33", "outline_width": "0.7"}
        )
        # Rendu remplacé en entier (jamais modifié en place) : évite les objets Qt périmés.
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        QgsProject.instance().addMapLayer(layer, False)
        QgsProject.instance().layerTreeRoot().insertLayer(0, layer)  # au-dessus de tout
        self._preview_id = layer.id()
        if not zoom:
            return

        # Zoom : l'emprise en degrés est reprojetée dans le système de la carte.
        rect = QgsRectangle(bbox[0], bbox[1], bbox[2], bbox[3])
        rect.combineExtentWith(layer.extent())
        margin = max(rect.width(), rect.height()) * 0.25
        rect.grow(margin if margin > 0 else 0.5)
        canvas = self.iface.mapCanvas()
        transform = QgsCoordinateTransform(
            WGS84, canvas.mapSettings().destinationCrs(),
            QgsProject.instance().transformContext(),
        )
        canvas.setExtent(transform.transformBoundingBox(rect))
        canvas.refresh()

    def _remove_preview(self, *_):
        if self._preview_id and QgsProject.instance().mapLayer(self._preview_id):
            QgsProject.instance().removeMapLayer(self._preview_id)
        self._preview_id = None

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
            # Recalcul à partir de la source choisie ; le téléchargement ne touche jamais à la carte.
            cells, _bbox = self._compute_cells()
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
        self._set_running(True)

        self._worker = Telechargeur(source, cells, self._done, params, start_s, end_s, step, self)
        self._worker.message.connect(self._log)
        self._worker.avancement.connect(self.progress.setValue)
        self._worker.finished.connect(self._on_worker_done)
        self._worker.start()

    def _on_worker_done(self):
        worker = self._worker
        self._set_running(False)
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
        records = []
        for i in sorted(self._done):
            lon, lat = job["cells"][i - 1]
            for r in self._done[i]:
                row = dict(r)
                row.update({"id": f"C{i:02d}", "lon": lon, "lat": lat})
                records.append(row)
        if len(self._done) == len(job["cells"]):
            self._job_key, self._done = None, {}   # téléchargement complet : rien à reprendre

        # Un seul fichier pour toute la période et toutes les cellules, dans un seul dossier.
        step = job["step"]
        core.set_format(self.cb_format.currentData())
        tag = f"{start_s}_{end_s}"
        prefix = spec["fichier"]
        title = tr("layer_" + step)
        kinds = [step]
        if step == "quotidien" and self.chk_monthly.isChecked():
            kinds.append("mensuel")
        if self.chk_cells.isChecked():
            kinds.append("cellules")
        # Noms de fichiers et de colonnes identiques dans les deux langues (chaînes de traitement stables).
        names = {kind: f"{prefix}_{kind}_{tag}.csv" for kind in kinds}
        existing = [n for n in names.values() if os.path.exists(os.path.join(folder, n))]
        replace = True
        if existing:
            box = QMessageBox(self)
            box.setWindowTitle("NP Downloader")
            box.setText(tr("exists", files="\n".join(existing)))
            b_replace = box.addButton(tr("replace"), QMessageBox.AcceptRole)
            b_keep = box.addButton(tr("keep"), QMessageBox.ActionRole)
            box.addButton(tr("cancel"), QMessageBox.RejectRole)
            box.exec_()
            if box.clickedButton() is b_keep:
                replace = False
            elif box.clickedButton() is not b_replace:
                self._log(tr("write_cancelled"))
                return

        def target_path(kind):
            name = names[kind]
            if replace:
                path = os.path.join(folder, name)
                self._release_layers(path)
                return path
            return self._free_path(folder, name)

        try:
            to_load = []
            main_path = target_path(step)
            if step == "quotidien":
                core.write_daily_csv(main_path, records, params)
            else:
                core.write_series_csv(main_path, records, params, "mois" if step == "mensuel" else "annee")
                if any(p in core.MOYENNE_JOURNALIERE or p == "precipitation_sum" for p in params):
                    self._log(tr("rain_month" if step == "mensuel" else "rain_year"))
            self._log(tr("written", path=main_path))
            to_load.append((main_path, title))

            if step == "quotidien" and self.chk_monthly.isChecked():
                monthly_path = target_path("mensuel")
                core.write_monthly_csv(monthly_path, core.monthly_summary(records, params), params)
                self._log(tr("written", path=monthly_path))
                to_load.append((monthly_path, tr("layer_mensuel")))

            if self.chk_cells.isChecked():
                cells_path = target_path("cellules")
                if step == "quotidien":
                    summary = core.cell_summary(records, params, spec["lat_step"], spec["lon_step"])
                    core.write_cells_csv(cells_path, summary, params)
                else:
                    summary = core.cell_summary_series(records, params, spec["lat_step"], spec["lon_step"], step)
                    core.write_cells_csv(cells_path, summary, params, "nb_mois" if step == "mensuel" else "nb_annees_donnees")
                self._log(tr("written", path=cells_path))
                to_load.append((cells_path, tr("layer_cells")))
                if any(p in core.SOMME_MENSUELLE for p in params) and not any(r["nb_annees"] for r in summary):
                    self._log(tr("no_full_year"))
        except OSError as exc:
            QMessageBox.critical(
                self, "NP Downloader",
                tr("write_error", error=exc),
            )
            return

        if self.chk_load.isChecked():
            for path, name in to_load:
                # La couche des cellules est reconnue à son fichier, pas à son nom traduit.
                self._load_csv(path, name, polygons=name == tr("layer_cells"))

        message = tr("saved", n=len(records), folder=folder)
        if failures:
            message += tr("failed_cells", cells=", ".join(failures))
        if self._cancel:
            message += tr("stopped")
        self.iface.messageBar().pushSuccess("NP Downloader", message)

    @staticmethod
    def _release_layers(path):
        """Retire du projet les couches qui lisent ce fichier, avant de le remplacer."""
        target = os.path.normcase(os.path.normpath(path))
        for layer in list(QgsProject.instance().mapLayers().values()):
            source = layer.source().split("?")[0]
            local = QUrl(source).toLocalFile() if source.startswith("file:") else source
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

    def _load_csv(self, path, name, polygons=False):
        sep, dec = core.csv_options()
        geom = "&wktField=wkt" if polygons else "&xField=lon&yField=lat"
        enc = lambda c: QUrl.toPercentEncoding(c).data().decode()
        # Deux écritures de l'URI : en clair, puis avec les séparateurs encodés.
        queries = [f"?type=csv&delimiter={sep}&decimalPoint={dec}", f"?type=csv&delimiter={enc(sep)}&decimalPoint={enc(dec)}"]
        layer = None
        for query in queries:
            uri = QUrl.fromLocalFile(path).toString() + query + geom + "&crs=EPSG:4326&detectTypes=yes"
            layer = QgsVectorLayer(uri, name, "delimitedtext")
            if layer.isValid():
                QgsProject.instance().addMapLayer(layer)
                return
        detail = ""
        try:
            detail = " " + layer.error().summary()
        except Exception:
            pass
        self._log(tr("load_failed", path=path, detail=detail))

    def closeEvent(self, event):
        if self._running:
            event.ignore()
            self._log(tr("running"))
            return
        self._remove_preview()
        super().closeEvent(event)
