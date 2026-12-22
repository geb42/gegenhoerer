# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Hauptfenster des Gegenhörers und Programmstart."""

import sys

import pandas as pd
from PyQt5.QtCore import QSettings, QTimer, QUrl, Qt
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .about import FOOTER_TEXT, AboutDialog
from .audio import SegmentAudioPlayer
from .flow_layout import flow_row, widget_group
from .constants import (
    STATUS_CONFIRMED,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
)
from .location_dialog import tile_cache_directory
from .reference import ReferenceSignals, XENO_CANTO_API_URL, reference_cache_directory
from .spectrogram_widget import SpectrogramWidget
from .system import FILE_MANAGER_NAME, IS_MACOS, app_icon, with_emoji
from .table import (
    BirdNETTableView,
    ConfidenceRangeWidget,
    DetectionFilterProxyModel,
    EditorDelegate,
    SpeciesDelegate,
)
from .window_sources import SourcesMixin
from .window_locations import LocationMixin
from .window_review import ReviewMixin
from .window_wav_folder import WavFolderMixin
from .window_playback import PlaybackMixin
from .window_reference import ReferenceMixin
from .window_analysis import AnalysisMixin
from .window_export import ExportMixin
from .window_filters import FilterMixin


# ============================================================
# Hauptfenster
# ============================================================

class Gegenhoerer(
    SourcesMixin,
    FilterMixin,
    LocationMixin,
    ReviewMixin,
    WavFolderMixin,
    PlaybackMixin,
    ReferenceMixin,
    AnalysisMixin,
    ExportMixin,
    QMainWindow,
):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Gegenhörer")
        self.resize(1500, 850)

        self.df = pd.DataFrame()
        self.raw_df = pd.DataFrame()
        self.csv_path = None
        self.copy_worker = None
        self.current_file_path = None
        self.chart_window = None
        self.spectrogram_row = None   # Zeile in self.df, die das Spektrogramm zeigt

        # Geöffnete CSV-Dateien (CsvSource) – je eine Prüf- und Standortdatei
        self.sources = []
        # Prüfung: Schlüssel je Zeile (alle CSVs hintereinander)
        self.review_keys = []
        self.review_save_error_shown = False
        # Standorte der Recorder: {Recorder: {"lat", "lon", "timezone"}}
        self.locations = {}
        self.tile_cache_directory = tile_cache_directory()
        self.tile_fetcher = None   # None: OpenStreetMap; Tests setzen eine Funktion

        self.audio = SegmentAudioPlayer(self)

        # Referenzruf (xeno-canto): eigener Player, damit die WAV-Datei der
        # Erkennung geladen bleibt
        self.reference_audio = SegmentAudioPlayer(self)
        self.reference_signals = ReferenceSignals(self)
        self.reference_signals.done.connect(self.reference_result)
        self.reference_busy = False
        self.reference_requested = None   # ReferenceRequest, die gezeigt werden soll
        self.reference_loaded = None      # ReferenceRequest, die gezeigt wird
        self.reference_choice = {}        # (Gattung, Art, Typ) -> gewählte Aufnahme
        self.reference_data_cache = {}    # WAV-Pfad -> ReferenceData
        self.reference_cache_directory = reference_cache_directory()
        self.reference_api_url = XENO_CANTO_API_URL

        self.settings = QSettings("gegenhoerer", "Gegenhoerer")

        self.proxy_model = DetectionFilterProxyModel(self)

        self.species_delegate = SpeciesDelegate(self)
        self.note_delegate = EditorDelegate(self)

        # Artenübersicht (eigenes Fenster) – nach Prüfungen kurz verzögert
        # neu berechnen, damit schnelles Durchklicken flüssig bleibt
        self.summary_window = None
        self.summary_timer = QTimer(self)
        self.summary_timer.setSingleShot(True)
        self.summary_timer.setInterval(250)
        self.summary_timer.timeout.connect(self.refresh_summary)

        # Prüfdateien: verzögert und im Hintergrund speichern (ReviewMixin)
        self.init_review_saving()

        # Quelle der geöffneten CSV ("BirdNET" oder "BTO") für Beschriftungen
        self.source_label = "BirdNET"

        # Rückgängig / Wiederherstellen: Listen von Gruppen
        # [(Zeile, Spalte, alt, neu), …]; eine Gruppe ist ein Bearbeitungsschritt
        self.undo_stack = []
        self.redo_stack = []
        # Nächste Änderung zur letzten Gruppe hinzufügen (automatisch „falsch“
        # nach Eintrag einer korrigierten Art)
        self.merge_next_undo = False
        self.undoing = False

        # Plausibilität: Artenliste (None = keine Prüfung)
        self.allowed_species = None
        self.species_list_label = ""
        self.species_list_errors = []
        self.load_species_list_setting()

        self.init_ui()

        self.audio.positionChanged.connect(self.update_playback_marker)
        self.reference_audio.positionChanged.connect(self.update_reference_marker)

    def init_ui(self):

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        self.build_top_row(main_layout)
        self.build_filter_row(main_layout)
        self.build_table_area(main_layout)
        self.build_review_row(main_layout)
        self.build_audio_row(main_layout)
        self.build_listening_row(main_layout)
        self.build_reference_row(main_layout)

        self.restore_playback_settings()
        self.restore_listening_settings()
        self.restore_filter_settings()
        self.restore_reference_settings()

        self.build_status_area(main_layout)

    def build_top_row(self, main_layout):
        """Obere Zeilen: Öffnen und Auswertung, darunter Art-/Prüffilter."""

        # Obere Zeile
        open_button = QPushButton("CSV öffnen …")
        open_button.setToolTip("Eine oder mehrere CSV-Dateien öffnen (Mehrfachauswahl)")
        open_button.clicked.connect(self.open_csv)

        add_button = QPushButton("+ CSV …")
        add_button.setToolTip(
            "Weitere CSV-Dateien hinzufügen, z. B. eines anderen Recorders.\n"
            "Prüfungen werden weiter je CSV in einer eigenen Datei gespeichert."
        )
        add_button.setFocusPolicy(Qt.NoFocus)
        add_button.clicked.connect(self.add_csv)

        location_button = QPushButton(with_emoji("📍", "Standort …"))
        location_button.setToolTip(
            "Standort je Recorder per Koordinaten oder Karte festlegen –\n"
            "für Sonnenauf- und -untergang in Tabelle und Diagramm"
        )
        location_button.setFocusPolicy(Qt.NoFocus)
        location_button.clicked.connect(self.edit_locations)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Art filtern …")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy_model.set_species_text)

        self.review_filter = QComboBox()
        for label, status in (
            ("Alle", None),
            ("Ungeprüft", STATUS_NONE),
            ("✔ Bestätigt", STATUS_CONFIRMED),
            ("✘ Falsch", STATUS_REJECTED),
            ("? Unsicher", STATUS_UNCERTAIN),
        ):
            self.review_filter.addItem(label, status)
        self.review_filter.currentIndexChanged.connect(
            lambda _index: self.proxy_model.set_review_status(
                self.review_filter.currentData()
            )
        )

        # Confidence-Bereich: nur Erkennungen von … bis anzeigen
        self.confidence_range = ConfidenceRangeWidget(
            tooltip=(
                "Nur Erkennungen mit einer Confidence in diesem Bereich anzeigen\n"
                "(Grenzen eingeschlossen; 0,00 bis 1,00 = alle)"
            ),
            keyboard_tracking=False,
        )
        self.confidence_min_spin = self.confidence_range.min_spin
        self.confidence_max_spin = self.confidence_range.max_spin
        self.confidence_range.rangeChanged.connect(self.proxy_model.set_confidence_range)
        self.top_filter = QComboBox()
        for label, count in (
            ("alle", 0),
            ("beste 1", 1),
            ("beste 3", 3),
            ("beste 5", 5),
            ("beste 10", 10),
        ):
            self.top_filter.addItem(label, count)
        self.top_filter.setFocusPolicy(Qt.NoFocus)
        self.top_filter.setToolTip(
            "Je Art nur die Erkennungen mit der höchsten Confidence zeigen –\n"
            "z. B. um gute Rufe als Referenz zu finden oder die sichersten\n"
            "Erkennungen einer Art zuerst anzuhören.\n"
            "Gilt für die angezeigten Erkennungen (Art- und Prüffilter);\n"
            "mit korrigierter Art zählt die korrigierte Art."
        )
        self.top_filter.currentIndexChanged.connect(self.top_filter_changed)

        wav_folder_button = QPushButton("WAV-Ordner …")
        wav_folder_button.setToolTip(
            "Ordner mit den WAV-Dateien wählen, falls diese nicht am Originalort liegen"
        )
        wav_folder_button.clicked.connect(self.choose_wav_folder)

        self.flagged_checkbox = QCheckBox("⚠ nur unplausible")
        self.flagged_checkbox.setFocusPolicy(Qt.NoFocus)
        self.flagged_checkbox.toggled.connect(self.proxy_model.set_flagged_only)

        species_list_button = QPushButton("Artenliste …")
        species_list_button.setToolTip(
            "Artenliste für die Plausibilitätsprüfung wählen: Erkennungen von\n"
            "Arten, die nicht darauf stehen, werden mit ⚠ markiert."
        )
        species_list_button.setFocusPolicy(Qt.NoFocus)
        species_list_button.clicked.connect(self.choose_species_list)

        summary_button = QPushButton(with_emoji("📋", "Artenübersicht"))
        summary_button.setToolTip(
            "Eine Zeile pro Art mit Nachweisstatus, Anzahl, Nächten, Zeitraum –\n"
            "zum Kopieren in die Ergebnistabelle oder als CSV"
        )
        summary_button.setFocusPolicy(Qt.NoFocus)
        summary_button.clicked.connect(self.show_summary)

        chart_button = QPushButton(with_emoji("📊", "Diagramm"))
        chart_button.clicked.connect(lambda: self.open_chart_settings())

        export_button = QPushButton(with_emoji("📁", "Exportieren …"))
        export_button.setToolTip(
            "WAV-Dateien ausgewählter Arten in einen neuen Ordner kopieren"
        )
        export_button.clicked.connect(self.export_dataset)

        # Zeile 1: Dateien und Einstellungen links, Auswertung rechts.
        # Die Zeilen brechen bei schmalem Fenster gruppenweise um.
        flow_row(
            main_layout,
            widget_group(open_button, add_button, wav_folder_button),
            widget_group(location_button, species_list_button),
            None,
            widget_group(summary_button, chart_button, export_button),
        )

        # Zeile 2: Filter nach Art, Prüfung und Confidence
        self.filter_edit.setMinimumWidth(160)
        flow_row(
            main_layout,
            widget_group(QLabel("Common name:"), self.filter_edit),
            widget_group(QLabel("Prüfung:"), self.review_filter),
            self.confidence_range,
            widget_group(QLabel(with_emoji("🏆", "je Art:")), self.top_filter),
            self.flagged_checkbox,
        )

    def build_table_area(self, main_layout):
        """Tabelle und darunter das Spektrogramm."""

        # Tabelle
        self.table = BirdNETTableView()
        self.table.setModel(self.proxy_model)
        self.table.rowActivated.connect(self.play_proxy_row)
        self.table.reviewKeyPressed.connect(self.set_review_status)
        self.table.referenceKeyPressed.connect(self.toggle_reference_playback)
        self.table.clicked.connect(self.table_clicked)

        # Spektrogramm unter der Tabelle, Höhe per Trennlinie verstellbar
        self.spectrogram = SpectrogramWidget()
        self.spectrogram.seekRequested.connect(self.play_from_position)
        self.spectrogram.referenceSeekRequested.connect(self.play_reference_from)
        self.spectrogram.header_provider = self.spectrogram_header

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(self.table)
        self.splitter.addWidget(self.spectrogram)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([520, 260])

        splitter_state = self.settings.value("splitter_state")
        if splitter_state is not None:
            self.splitter.restoreState(splitter_state)

        main_layout.addWidget(self.splitter)

    def build_status_area(self, main_layout):
        """Aktuelle WAV-Datei und Statuszeile."""

        # Aktuelle Datei
        file_row = QHBoxLayout()
        file_row.addWidget(QLabel("Aktuelle WAV-Datei:"))
        file_row.addStretch(1)

        # Rechts: von wem das Programm ist, „Über …“
        self.footer_label = QLabel(FOOTER_TEXT)
        self.footer_label.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self.footer_label.linkActivated.connect(self.footer_link_clicked)
        file_row.addWidget(self.footer_label)
        main_layout.addLayout(file_row)

        self.current_file_label = QLabel("—")
        self.current_file_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.current_file_label.setOpenExternalLinks(False)
        self.current_file_label.linkActivated.connect(self.file_link_clicked)
        self.current_file_label.setToolTip(f"Klicken, um die Datei im {FILE_MANAGER_NAME} anzuzeigen")
        main_layout.addWidget(self.current_file_label)

        # Status
        self.status_label = QLabel("Keine Datei geladen.")
        main_layout.addWidget(self.status_label)

    def footer_link_clicked(self, link):

        if link == "about":
            AboutDialog(self).exec_()
        else:
            QDesktopServices.openUrl(QUrl(link))

    # --------------------------------------------------------
    # Beim Schließen Prüfungen speichern, Audio stoppen
    # --------------------------------------------------------

    def closeEvent(self, event):

        # Noch nicht geschriebene Prüfungen speichern
        self.flush_reviews()

        if self.copy_worker is not None:
            self.copy_worker.cancel()
            self.copy_worker.wait()

        # Bei ausgeblendetem Spektrogramm wäre dessen Höhe 0
        if self.spectrogram.isVisible():
            self.settings.setValue("splitter_state", self.splitter.saveState())

        self.audio.release()
        self.reference_audio.release()
        self.close_chart_window()
        self.close_summary_window()
        event.accept()


# ============================================================
# main
# ============================================================

def main():

    # Windows/Linux: Skalierung bei hochauflösenden Bildschirmen (macOS macht
    # das selbst); muss vor dem Erzeugen der QApplication gesetzt werden
    if not IS_MACOS:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    window = Gegenhoerer()
    window.show()
    sys.exit(app.exec_())
