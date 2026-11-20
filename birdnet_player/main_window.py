"""Hauptfenster des Players und Programmstart."""

import html
import os
import shutil
import sys
import threading
import wave
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from PyQt5.QtCore import QItemSelectionModel, QSettings, QTimer, Qt
from PyQt5.QtGui import QFont, QFontMetrics, QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QShortcut,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .audio import SegmentAudioPlayer
from .chart import BirdNETChartWindow, ChartSettings, ChartSettingsDialog
from .constants import (
    CORRECTED_COLUMN,
    DISPLAY_COLUMNS,
    NOTE_COLUMN,
    NUMERIC_COLUMNS,
    PLAY_TEXT_IDLE,
    PLAY_TEXT_LOOP,
    PLAY_TEXT_PLAYING,
    POST_ROLL_SECONDS,
    PRE_ROLL_SECONDS,
    RECORDER_COLUMN,
    REDO_KEYS,
    REDO_KEYS_TEXT,
    REFERENCE_PLAY_TEXT_IDLE,
    REFERENCE_PLAY_TEXT_PLAYING,
    REQUIRED_COLUMNS,
    REVIEW_COLUMN,
    REVIEW_COLUMNS,
    REVIEW_FILE_COLUMNS,
    REVIEW_FILE_SUFFIX,
    ROLL_MAX_SECONDS,
    SORT_ROLE,
    SOURCE_COLUMN,
    SOURCE_INDEX_COLUMN,
    STATUS_CONFIRMED,
    STATUS_LABELS,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
    STOP_TEXT_IDLE,
    STOP_TEXT_STOPPED,
    TRANSPORT_BUTTON_STYLE,
    TRANSPORT_BUTTON_TEXTS,
    UNDO_KEYS,
    UNDO_KEYS_TEXT,
    changes_text,
)
from .csv_import import (
    CsvSource,
    audiomoth_timezone,
    convert_bto_export,
    extract_audiomoth_datetime,
    extract_audiomoth_datetimes,
    is_bto_export,
    read_detection_csv,
    recorder_name,
)
from .export import (
    CopyWorker,
    ExportDialog,
    build_excerpt_plan,
    build_export_plan,
    format_size,
    write_export_csv,
)
from .helpers import detection_times, german_sort_key, safe_folder_name
from .location import (
    DEFAULT_FILE_TIMEZONE,
    LOCATION_FILE_SUFFIX,
    SUN_COLUMN,
    SUN_COLUMNS,
    location_file_path,
    read_location_file,
    sun_columns,
    write_location_file,
)
from .location_dialog import LocationDialog, tile_cache_directory
from .reference import (
    REFERENCE_TYPES,
    ReferenceRequest,
    ReferenceSignals,
    XENO_CANTO_API_URL,
    XenoCantoKeyDialog,
    candidate_attribution,
    candidate_label,
    fetch_reference,
    load_reference_data,
    reference_cache_directory,
    reference_species,
)
from .review import (
    DEFAULT_STATUSES,
    apply_reviews,
    build_review_table,
    read_review_file,
    review_file_path,
    review_keys_from_dataframe,
    review_status_text,
    statuses_from_text,
    statuses_to_text,
    write_review_file,
)
from .spectrogram import (
    SPECTROGRAM_DEFAULT_DENOISE,
    SPECTROGRAM_DEFAULT_MAX_FREQUENCY,
    SPECTROGRAM_MAX_FREQUENCIES,
    de_number,
)
from .spectrogram_widget import SpectrogramWidget
from .summary import implausible_mask, is_non_species
from .summary_window import (
    PLAUSIBILITY_DEFAULT,
    SpeciesListDialog,
    SpeciesSummaryWindow,
    load_allowed_species,
)
from .system import (
    FILE_MANAGER_NAME,
    IS_MACOS,
    KEY_BUTTON_REFERENCE,
    emoji_font_available,
    open_folder,
    reveal_in_file_manager,
    with_emoji,
)
from .table import (
    BirdNETTableView,
    ConfidenceRangeWidget,
    DetectionFilterProxyModel,
    EditorDelegate,
    PandasModel,
    SpeciesDelegate,
)
from .wav_files import build_wav_index, file_missing, find_in_wav_index


# ============================================================
# Hauptfenster
# ============================================================


class BirdNETPlayer(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("BirdNET CSV Player")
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

        self.settings = QSettings("birdnet_qt_player", "BirdNETPlayer")

        self.proxy_model = DetectionFilterProxyModel(self)
        self.proxy_model.setSortRole(SORT_ROLE)

        self.species_delegate = SpeciesDelegate(self)
        self.note_delegate = EditorDelegate(self)

        # Artenübersicht (eigenes Fenster) – nach Prüfungen kurz verzögert
        # neu berechnen, damit schnelles Durchklicken flüssig bleibt
        self.summary_window = None
        self.summary_timer = QTimer(self)
        self.summary_timer.setSingleShot(True)
        self.summary_timer.setInterval(250)
        self.summary_timer.timeout.connect(self.refresh_summary)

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

    # --------------------------------------------------------
    # UI
    # --------------------------------------------------------

    def init_ui(self):

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # Obere Zeile
        top_layout = QHBoxLayout()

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

        top_layout.addWidget(open_button)
        top_layout.addWidget(add_button)
        top_layout.addWidget(wav_folder_button)
        top_layout.addWidget(location_button)
        top_layout.addWidget(QLabel("Common name:"))
        top_layout.addWidget(self.filter_edit)
        top_layout.addWidget(QLabel("Prüfung:"))
        top_layout.addWidget(self.review_filter)
        top_layout.addWidget(self.confidence_range)
        top_layout.addWidget(QLabel(with_emoji("🏆", "je Art:")))
        top_layout.addWidget(self.top_filter)
        top_layout.addWidget(self.flagged_checkbox)
        top_layout.addWidget(species_list_button)
        top_layout.addWidget(summary_button)
        top_layout.addWidget(chart_button)
        top_layout.addWidget(export_button)
        top_layout.addStretch()
        main_layout.addLayout(top_layout)

        # Tabelle
        self.table = BirdNETTableView()
        self.table.setModel(self.proxy_model)
        self.table.rowActivated.connect(self.play_proxy_row)
        self.table.reviewKeyPressed.connect(self.set_review_status)
        self.table.referenceKeyPressed.connect(self.toggle_reference_playback)
        self.table.clicked.connect(lambda index: self.play_proxy_row(index.row()))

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

        # Prüfung – Buttons in derselben Reihenfolge wie die Tasten S, D, F
        review_layout = QHBoxLayout()
        review_layout.addWidget(QLabel("Prüfung:"))

        for label, status, tooltip in (
            (
                "✔ Bestätigt (S)",
                STATUS_CONFIRMED,
                "Die von BirdNET angegebene Art ist im Ausschnitt zu hören.",
            ),
            (
                "? Unsicher (D)",
                STATUS_UNCERTAIN,
                "Nicht eindeutig zuzuordnen.",
            ),
            (
                "✘ Falsch (F)",
                STATUS_REJECTED,
                "Die angegebene Art ist nicht zu hören (Fehlbestimmung).\n"
                "Die tatsächliche Art kann unter „Korrigierte Art“ eingetragen werden.",
            ),
            (
                "Zurücksetzen (⌫)",
                STATUS_NONE,
                "Prüfstatus entfernen. Korrigierte Art und Notiz bleiben erhalten.",
            ),
        ):
            button = QPushButton(label)
            button.setToolTip(tooltip)
            # Fokus bleibt in der Tabelle, damit Pfeiltasten weiter funktionieren
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(
                lambda _checked=False, s=status: self.set_review_status(s)
            )
            review_layout.addWidget(button)

        self.advance_checkbox = QCheckBox("Danach nächste Erkennung")
        self.advance_checkbox.setToolTip(
            "Nach dem Bewerten zur nächsten Zeile springen und sie abspielen"
        )
        self.advance_checkbox.setFocusPolicy(Qt.NoFocus)
        self.advance_checkbox.setChecked(
            self.settings.value("review_advance", True, type=bool)
        )
        self.advance_checkbox.toggled.connect(
            lambda checked: self.settings.setValue("review_advance", checked)
        )
        review_layout.addWidget(self.advance_checkbox)

        # Sammelbewertung: alle angezeigten ungeprüften Erkennungen
        self.bulk_button = QPushButton("Alle angezeigten ungeprüften …")
        self.bulk_button.setToolTip(
            "Alle ungeprüften Erkennungen, die gerade angezeigt werden (Filter),\n"
            "auf einmal bewerten – z. B. nach ein paar Stichproben alle\n"
            "Virginiauhus als falsch. Mit Rückfrage, lässt sich rückgängig machen."
        )
        self.bulk_button.setFocusPolicy(Qt.NoFocus)
        bulk_menu = QMenu(self.bulk_button)
        for label, status in (
            ("✘ als falsch markieren", STATUS_REJECTED),
            ("? als unsicher markieren", STATUS_UNCERTAIN),
            ("✔ als bestätigt markieren", STATUS_CONFIRMED),
        ):
            bulk_menu.addAction(label).triggered.connect(
                lambda _checked=False, s=status: self.bulk_review(s)
            )
        self.bulk_button.setMenu(bulk_menu)
        review_layout.addWidget(self.bulk_button)

        self.undo_button = QPushButton("↶ Rückgängig")
        self.undo_button.setFocusPolicy(Qt.NoFocus)
        self.undo_button.clicked.connect(self.undo_review)
        review_layout.addWidget(self.undo_button)

        self.redo_button = QPushButton("↷ Wiederherstellen")
        self.redo_button.setFocusPolicy(Qt.NoFocus)
        self.redo_button.clicked.connect(self.redo_review)
        review_layout.addWidget(self.redo_button)

        for keys, slot in (
            (UNDO_KEYS, self.undo_review),
            (REDO_KEYS, self.redo_review),
        ):
            for key in keys:
                shortcut = QShortcut(key, self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.activated.connect(slot)
        self.update_undo_button()

        keys_hint = QLabel("A ← zurück   G → weiter   Leertaste ▶/■   R Referenz")
        keys_hint.setStyleSheet("color: gray;")
        keys_hint.setToolTip(
            "Linke Hand auf der Grundreihe:\n"
            "A  zurück · S  bestätigt · D  unsicher · F  falsch · G  weiter\n"
            "Leertaste oder Enter  abspielen/stoppen · ⌫  Prüfstatus entfernen\n"
            "R (über F)  Referenzruf abspielen/stoppen\n"
            "Pfeiltasten ↑ ↓ funktionieren weiterhin."
        )
        review_layout.addStretch()

        self.review_summary_label = QLabel("")
        review_layout.addWidget(self.review_summary_label)

        main_layout.addLayout(review_layout)

        # Audio-Steuerung
        audio_layout = QHBoxLayout()

        self.play_button = QPushButton()
        self.play_button.setObjectName("playButton")
        self.play_button.clicked.connect(self.play_current)

        self.stop_button = QPushButton()
        self.stop_button.setObjectName("stopButton")
        self.stop_button.clicked.connect(self.stop_all)

        # Breite fest an der längsten (fetten) Beschriftung ausrichten,
        # damit die Buttons beim Zustandswechsel nicht springen.
        bold_font = QFont(self.play_button.font())
        bold_font.setBold(True)
        metrics = QFontMetrics(bold_font)
        button_width = max(
            metrics.horizontalAdvance(text) for text in TRANSPORT_BUTTON_TEXTS
        ) + 40

        for button in (self.play_button, self.stop_button):
            button.setStyleSheet(TRANSPORT_BUTTON_STYLE)
            button.setMinimumWidth(button_width)

        # Leertaste / Enter: Wiedergabe der aktuellen Zeile starten bzw. stoppen.
        # Im Filterfeld bleibt die Leertaste normale Texteingabe; in den
        # Zellen-Editoren bestätigt Enter die Eingabe (siehe EditorDelegate).
        for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(self.toggle_playback)

        self.loop_checkbox = QCheckBox("Playback Loop")
        self.loop_checkbox.toggled.connect(self.loop_toggled)

        self.spectrogram_checkbox = QCheckBox("Spektrogramm")
        self.spectrogram_checkbox.toggled.connect(self.toggle_spectrogram)

        self.max_frequency_combo = QComboBox()
        self.max_frequency_combo.setToolTip("Obere Frequenzgrenze des Spektrogramms")
        for label, frequency in SPECTROGRAM_MAX_FREQUENCIES:
            self.max_frequency_combo.addItem(label, frequency)
        self.max_frequency_combo.currentIndexChanged.connect(self.max_frequency_changed)

        # Vor- und Nachlauf beim Abspielen einer Erkennung
        self.pre_roll_spin = self._roll_spin(
            "Sekunden, die vor dem erkannten Segment mit abgespielt werden"
        )
        self.post_roll_spin = self._roll_spin(
            "Sekunden, die nach dem erkannten Segment mit abgespielt werden"
        )

        self.denoise_checkbox = QCheckBox("Rauschen ausgleichen")
        self.denoise_checkbox.setToolTip(
            "Rauschteppich je Frequenz abziehen: Gleichmäßiges Rauschen (Wind,\n"
            "Verkehr) wird überall gleich hell, leise Rufe – z. B. Eulen im\n"
            "tiefen Bereich – heben sich deutlicher ab. Gilt auch für den\n"
            "PNG-Export und die Referenz."
        )

        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        for widget in (
            self.play_button,
            self.stop_button,
            self.loop_checkbox,
            self.spectrogram_checkbox,
            self.max_frequency_combo,
            self.denoise_checkbox,
        ):
            widget.setFocusPolicy(Qt.NoFocus)

        audio_layout.addWidget(self.play_button)
        audio_layout.addWidget(self.stop_button)
        audio_layout.addWidget(self.loop_checkbox)
        audio_layout.addSpacing(12)
        audio_layout.addWidget(QLabel("Vorlauf"))
        audio_layout.addWidget(self.pre_roll_spin)
        audio_layout.addWidget(QLabel("Nachlauf"))
        audio_layout.addWidget(self.post_roll_spin)
        audio_layout.addSpacing(16)
        audio_layout.addWidget(keys_hint)
        audio_layout.addSpacing(20)
        audio_layout.addWidget(self.spectrogram_checkbox)
        audio_layout.addWidget(QLabel("bis"))
        audio_layout.addWidget(self.max_frequency_combo)
        audio_layout.addWidget(self.denoise_checkbox)
        audio_layout.addStretch()
        main_layout.addLayout(audio_layout)

        # Referenzruf von xeno-canto
        reference_layout = QHBoxLayout()

        self.reference_checkbox = QCheckBox("Referenzruf von xeno-canto")
        self.reference_checkbox.setToolTip(
            "Rechts neben dem Spektrogramm eine Referenzaufnahme der von BirdNET\n"
            "angegebenen Art zeigen – im selben Maßstab (kHz und Sekunden)."
        )

        self.reference_type_combo = QComboBox()
        self.reference_type_combo.setToolTip("Welche Lautäußerung als Referenz gesucht wird")
        for label, sound_type in REFERENCE_TYPES:
            self.reference_type_combo.addItem(label, sound_type)

        self.reference_candidate_combo = QComboBox()
        self.reference_candidate_combo.setToolTip(
            "Andere Aufnahme dieser Art wählen (beste Qualität zuerst)"
        )
        self.reference_candidate_combo.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.reference_candidate_combo.setMinimumContentsLength(34)

        self.overlay_checkbox = QCheckBox("Overlay")
        self.overlay_checkbox.setToolTip(
            "Kontur des Referenzrufs über dem Spektrogramm zeigen.\n"
            "Sie wird automatisch ausgerichtet und lässt sich mit der Maus\n"
            "waagerecht verschieben; die Frequenz bleibt fest."
        )

        self.reference_play_button = QPushButton()
        self.reference_play_button.setObjectName("referenceButton")
        self.reference_play_button.setStyleSheet(TRANSPORT_BUTTON_STYLE)
        self.reference_play_button.clicked.connect(self.toggle_reference_playback)
        self.reference_play_button.setMinimumWidth(max(
            metrics.horizontalAdvance(text)
            for text in (REFERENCE_PLAY_TEXT_IDLE, REFERENCE_PLAY_TEXT_PLAYING)
        ) + 40)

        key_button = QPushButton("🔑" if emoji_font_available() else "Schlüssel …")
        key_button.setToolTip("xeno-canto-API-Schlüssel eingeben")
        key_button.clicked.connect(lambda: self.edit_api_key())

        self.reference_info_label = QLabel("")
        self.reference_info_label.setTextFormat(Qt.RichText)
        self.reference_info_label.setOpenExternalLinks(True)
        self.reference_info_label.setStyleSheet("color: gray;")

        for widget in (
            self.reference_checkbox,
            self.reference_type_combo,
            self.reference_candidate_combo,
            self.overlay_checkbox,
            self.reference_play_button,
            key_button,
        ):
            widget.setFocusPolicy(Qt.NoFocus)

        reference_layout.addWidget(self.reference_checkbox)
        reference_layout.addWidget(self.reference_type_combo)
        reference_layout.addWidget(self.reference_candidate_combo)
        reference_layout.addWidget(self.overlay_checkbox)
        reference_layout.addWidget(self.reference_play_button)
        reference_layout.addWidget(key_button)
        reference_layout.addSpacing(8)
        reference_layout.addWidget(self.reference_info_label, 1)
        main_layout.addLayout(reference_layout)

        self.audio.stateChanged.connect(self.update_transport_buttons)
        self.reference_audio.stateChanged.connect(self.update_transport_buttons)
        self.audio.errorOccurred.connect(self.show_audio_error)
        self.reference_audio.errorOccurred.connect(self.show_audio_error)
        self.update_transport_buttons()

        # Gespeicherter Vor- und Nachlauf
        self.pre_roll_spin.setValue(
            self.settings.value("playback_pre_roll", PRE_ROLL_SECONDS, type=float)
        )
        self.post_roll_spin.setValue(
            self.settings.value("playback_post_roll", POST_ROLL_SECONDS, type=float)
        )
        self.roll_changed()
        self.pre_roll_spin.valueChanged.connect(self.roll_changed)
        self.post_roll_spin.valueChanged.connect(self.roll_changed)

        # Gespeicherte Spektrogramm-Einstellungen
        index = self.max_frequency_combo.findData(
            self.settings.value(
                "spectrogram_max_frequency", SPECTROGRAM_DEFAULT_MAX_FREQUENCY, type=int
            )
        )
        self.max_frequency_combo.setCurrentIndex(max(index, 0))
        self.max_frequency_changed()

        denoise = self.settings.value(
            "spectrogram_denoise", SPECTROGRAM_DEFAULT_DENOISE, type=bool
        )
        self.denoise_checkbox.setChecked(denoise)
        self.spectrogram.set_denoise(denoise)
        self.denoise_checkbox.toggled.connect(self.denoise_toggled)

        visible = self.settings.value("spectrogram_visible", True, type=bool)
        self.spectrogram_checkbox.setChecked(visible)
        self.toggle_spectrogram(visible)

        # Gespeicherte Referenz-Einstellungen (ohne beim Start nach dem
        # Schlüssel zu fragen)
        index = self.reference_type_combo.findData(
            self.settings.value("reference_type", "", type=str)
        )
        self.reference_type_combo.setCurrentIndex(max(index, 0))

        overlay = self.settings.value("reference_overlay", True, type=bool)
        self.overlay_checkbox.setChecked(overlay)
        self.spectrogram.set_overlay_enabled(overlay)

        enabled = self.settings.value("reference_enabled", False, type=bool)
        self.reference_checkbox.setChecked(enabled)
        self.reference_toggled(enabled, ask=False)

        self.reference_checkbox.toggled.connect(self.reference_toggled)
        self.reference_type_combo.currentIndexChanged.connect(self.reference_type_changed)
        self.reference_candidate_combo.activated.connect(self.reference_candidate_chosen)
        self.overlay_checkbox.toggled.connect(self.overlay_toggled)

        # Aktuelle Datei
        main_layout.addWidget(QLabel("Aktuelle WAV-Datei:"))

        self.current_file_label = QLabel("—")
        self.current_file_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.current_file_label.setOpenExternalLinks(False)
        self.current_file_label.linkActivated.connect(self.file_link_clicked)
        self.current_file_label.setToolTip(f"Klicken, um die Datei im {FILE_MANAGER_NAME} anzuzeigen")
        main_layout.addWidget(self.current_file_label)

        # Status
        self.status_label = QLabel("Keine Datei geladen.")
        main_layout.addWidget(self.status_label)

    # --------------------------------------------------------
    # CSV öffnen
    # --------------------------------------------------------

    def open_csv(self):

        filenames, _ = QFileDialog.getOpenFileNames(
            self,
            "CSV öffnen (BirdNET oder BTO Acoustic Pipeline, auch mehrere)",
            "",
            "CSV-Dateien (*.csv);;Alle Dateien (*)",
        )

        if filenames:
            self.load_csvs(filenames)

    def add_csv(self):
        """Weitere CSV-Dateien zu den geöffneten hinzufügen."""

        if not self.sources:
            self.open_csv()
            return

        filenames, _ = QFileDialog.getOpenFileNames(
            self,
            "CSV hinzufügen (BirdNET oder BTO Acoustic Pipeline)",
            os.path.dirname(self.csv_path) if self.csv_path else "",
            "CSV-Dateien (*.csv);;Alle Dateien (*)",
        )

        if filenames:
            self.load_csvs(filenames, append=True)

    def load_csv(self, filename):
        self.load_csvs([filename])

    @staticmethod
    def main_csv_path(filename):
        """Versehentlich die Prüf- oder Standortdatei gewählt -> zugehörige CSV."""

        for suffix in (REVIEW_FILE_SUFFIX, LOCATION_FILE_SUFFIX):
            if filename.lower().endswith(suffix):
                return filename[: -len(suffix)] + ".csv"

        return filename

    def load_csvs(self, filenames, append=False):
        """
        Eine oder mehrere CSV-Dateien öffnen; mit append zu den geöffneten
        hinzufügen. Die Erkennungen landen in einer gemeinsamen Tabelle,
        Prüfungen und Standorte werden je CSV in eigenen Dateien gespeichert.
        """

        known = [source.path for source in self.sources] if append else []
        known_keys = {os.path.normcase(os.path.abspath(path)) for path in known}

        new_files = []

        for filename in filenames:

            main_csv = self.main_csv_path(filename)

            if main_csv != filename and not os.path.exists(main_csv):
                QMessageBox.information(
                    self,
                    "Falsche Datei gewählt",
                    "Diese Datei enthält nur gespeicherte Prüfungen bzw. Standorte:\n\n"
                    + os.path.basename(filename)
                    + "\n\nBitte die zugehörige BirdNET-CSV öffnen.",
                )
                continue

            key = os.path.normcase(os.path.abspath(main_csv))

            if key not in known_keys:
                known_keys.add(key)
                new_files.append(main_csv)

        if not new_files:
            if append and filenames:
                self.status_label.setText("Die gewählten CSV-Dateien sind bereits geöffnet.")
            return

        # Bereits geöffnete CSVs neu einlesen (ihre Prüfungen sind gespeichert),
        # nur bei den neuen nach fehlenden WAV-Dateien fragen
        sources = []

        for filename in known + new_files:
            source = self.read_csv_source(filename, ask=filename in new_files)
            if source is not None:
                sources.append(source)

        if not sources:
            return

        if append and len(sources) == len(known):
            return   # keine der neuen Dateien ließ sich lesen

        position = 0
        for index, source in enumerate(sources):
            source.start = position
            position += len(source.df)
            source.stop = position
            source.df[SOURCE_INDEX_COLUMN] = index

        df = pd.concat([source.df for source in sources], ignore_index=True)

        self.sources = sources
        self.df = df
        self.raw_df = pd.concat(
            [source.raw for source in sources], ignore_index=True, sort=False
        )
        self.csv_path = sources[0].path
        self.review_keys = [key for source in sources for key in source.keys]

        labels = {source.label for source in sources}
        self.source_label = labels.pop() if len(labels) == 1 else "BirdNET/BTO"
        self.spectrogram.source_label = self.source_label

        self.undo_stack = []
        self.redo_stack = []
        self.merge_next_undo = False
        self.update_undo_button()

        # Standorte: bei gleichem Recorder in mehreren CSVs gilt die erste
        self.locations = {}
        for source in sources:
            for recorder, location in source.locations.items():
                self.locations.setdefault(recorder, location)

        self.update_recorders()
        self.update_sun_columns(refresh_model=False)

        self.load_table()
        self.update_review_summary()
        self.update_window_title()

        # Erste Zeile wählen, damit sofort per Tastatur gearbeitet werden kann
        if self.proxy_model.rowCount():
            self.table.select_row(0)

        self.table.setFocus()

        if len(sources) == 1:
            status = f"{len(self.df)} Erkennungen geladen.{sources[0].note}"
        else:
            status = (
                f"{len(self.df)} Erkennungen aus {len(sources)} CSV-Dateien geladen "
                "(Spalte „Quelle“)."
                + "".join(
                    f" {source.name}:{source.note}" for source in sources if source.note
                )
            )

        matched = sum(source.matched for source in sources)
        unmatched = sum(len(source.unmatched) for source in sources)

        if matched:
            status += f" {matched} Prüfungen übernommen."

        if unmatched:
            status += (
                f" {unmatched} gespeicherte Prüfungen passen zu keiner Erkennung "
                "(bleiben in der Prüfdatei erhalten)."
            )

        missing = self.count_missing_files(self.df)

        if missing:
            status += (
                f" {missing} Erkennungen ohne auffindbare WAV-Datei "
                "(„WAV-Ordner …“ wählen)."
            )

        status += self.location_note()
        status += self.plausibility_note()

        self.status_label.setText(status)

        if self.summary_window is not None:
            self.refresh_summary()

    def read_csv_source(self, filename, ask=True):
        """
        Eine CSV einlesen (BirdNET oder BTO), Prüfungen und Standorte dazu
        laden, fehlende WAV-Dateien suchen. None bei einem Fehler (mit Meldung).
        """

        try:
            raw = read_detection_csv(filename)
        except Exception as e:
            QMessageBox.critical(
                self,
                "Fehler beim Öffnen",
                "Die CSV-Datei konnte nicht geöffnet werden:\n\n"
                + filename + "\n\n" + str(e),
            )
            return None

        # Export der BTO Acoustic Pipeline -> BirdNET-Spalten
        note = ""
        label = "BirdNET"

        if all(c not in raw.columns for c in REQUIRED_COLUMNS) and is_bto_export(raw):

            raw, segment, without_start, untranslated = convert_bto_export(raw)
            label = "BTO"
            note = f" BTO-Export, Segmentlänge {de_number(segment)} s."

            if untranslated:
                note += (
                    " Ohne deutschen Namen (artnamen_de.csv): "
                    + ", ".join(untranslated) + "."
                )

            if without_start:
                note += (
                    f" {without_start} Erkennungen ohne Startzeit "
                    "(kein AudioMoth-Dateiname) – Wiedergabe ab Dateibeginn."
                )

        missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]

        if missing:
            QMessageBox.critical(
                self,
                "Fehlende Spalten",
                os.path.basename(filename) + ":\n\n"
                "Folgende Spalten fehlen:\n\n" + "\n".join(missing)
                + "\n\nUnterstützt werden BirdNET-CSV (CombinedTable) und "
                "Exporte der BTO Acoustic Pipeline.",
            )
            return None

        source = CsvSource(filename, label)
        source.note = note

        # Schlüssel vor dem Auflösen/Umhängen der Pfade bilden
        source.keys = review_keys_from_dataframe(raw)
        source.raw = raw.reset_index(drop=True)
        source.df = self.prepare_dataframe(raw, filename)
        source.df[SOURCE_COLUMN] = source.name

        # Gespeicherte Prüfungen übernehmen
        review_path = review_file_path(filename)
        source.matched, source.unmatched, review_ok = self.load_reviews(
            source.df, source.keys, review_path
        )
        source.review_path = review_path if review_ok else None

        # Gespeicherte Standorte der Recorder
        try:
            source.locations = read_location_file(location_file_path(filename))
        except (OSError, ValueError) as e:
            source.locations = {}
            source.location_ok = False
            QMessageBox.warning(
                self,
                "Standortdatei nicht lesbar",
                "Die gespeicherten Standorte konnten nicht gelesen werden:\n\n"
                + location_file_path(filename) + "\n\n" + str(e) + "\n\n"
                "Neue Standorte werden nicht in diese Datei gespeichert.",
            )

        # Fehlende WAV-Dateien suchen bzw. nach dem Speicherort fragen
        self.relocate_missing_wavs(
            source.df, os.path.dirname(os.path.abspath(filename)), ask=ask
        )

        return source

    def update_window_title(self):

        names = [source.name for source in self.sources]

        if not names:
            self.setWindowTitle("BirdNET CSV Player")
        elif len(names) == 1:
            self.setWindowTitle(f"BirdNET CSV Player – {names[0]}")
        else:
            self.setWindowTitle(
                f"BirdNET CSV Player – {names[0]} + {len(names) - 1} weitere"
            )

    def source_of_row(self, row):
        """CsvSource einer Zeile von self.df (oder None)."""

        for source in self.sources:
            if source.start <= row < source.stop:
                return source

        return None

    # --------------------------------------------------------
    # Standort der Recorder, Sonnenauf- und -untergang
    # --------------------------------------------------------

    def update_recorders(self):
        """
        Recorder je Erkennung: Ordnername über den Tagesordnern aus dem Pfad
        in der CSV (bleibt beim Verschieben der WAVs gleich), sonst aus dem
        gefundenen Pfad, sonst der Name der CSV.
        """

        if self.df.empty:
            return

        recorders = []

        for row, (key, path) in enumerate(zip(self.review_keys, self.df["File"])):

            source = self.source_of_row(row)
            name = ""

            # Exportierter Datensatz: Recorder steht als Spalte in der CSV
            if source is not None and RECORDER_COLUMN in source.raw.columns:
                value = source.raw[RECORDER_COLUMN].iat[row - source.start]
                name = "" if pd.isna(value) else str(value).strip()

            name = name or recorder_name(key[0]) or recorder_name(path)

            if not name:
                name = source.name if source else ""

            recorders.append(name)

        self.df[RECORDER_COLUMN] = recorders

        model = self.proxy_model.sourceModel()
        if model is not None and model.rowCount() == len(self.df):
            model.set_column(self.df.columns.get_loc(RECORDER_COLUMN), recorders)

    def recorder_names(self):
        """Recorder der geöffneten CSVs in Tabellenreihenfolge."""

        if self.df.empty:
            return []

        return list(dict.fromkeys(self.df[RECORDER_COLUMN]))

    def guess_file_timezone(self, recorder):
        """Zeitzone der Dateinamen aus dem WAV-Kommentar (AudioMoth), sonst UTC."""

        files = self.df.loc[self.df[RECORDER_COLUMN] == recorder, "File"]

        for filename in files.drop_duplicates().head(20):
            if not file_missing(filename):
                timezone = audiomoth_timezone(filename)
                if timezone:
                    return timezone

        return DEFAULT_FILE_TIMEZONE

    def update_sun_columns(self, refresh_model=True):
        """Sonnenbezug aller Erkennungen neu berechnen (nach Standortänderung)."""

        if self.df.empty:
            return

        sun = sun_columns(detection_times(self.df), self.df[RECORDER_COLUMN], self.locations)

        for column in [SUN_COLUMN] + SUN_COLUMNS:
            self.df[column] = sun[column].values

        model = self.proxy_model.sourceModel()

        if refresh_model and model is not None and model.rowCount() == len(self.df):
            for column in [SUN_COLUMN] + SUN_COLUMNS:
                model.set_column(self.df.columns.get_loc(column), self.df[column])
            self.update_column_visibility()

    def location_note(self):
        """Hinweis für die Statuszeile, wenn Standorte fehlen."""

        recorders = self.recorder_names()
        missing = [r for r in recorders if r not in self.locations]

        if not recorders or not missing:
            return ""

        if len(missing) == len(recorders):
            return f" Für Sonnenauf- und -untergang „{with_emoji('📍', 'Standort …')}“ festlegen."

        return " Ohne Standort: " + ", ".join(missing) + "."

    def save_locations(self):
        """Standorte in die Standortdatei jeder CSV schreiben (nur ihre Recorder)."""

        errors = []

        for source in self.sources:

            if not source.location_ok:
                continue

            recorders = set(self.df[RECORDER_COLUMN].iloc[source.start:source.stop])
            path = location_file_path(source.path)

            # Einträge für andere Recorder (z. B. aus früheren Analysen) behalten
            try:
                stored = read_location_file(path)
            except (OSError, ValueError):
                stored = {}

            for recorder in recorders:
                if recorder in self.locations:
                    stored[recorder] = self.locations[recorder]
                else:
                    stored.pop(recorder, None)

            try:
                write_location_file(path, stored)
            except OSError as e:
                errors.append(f"{path}\n{e}")

            source.locations = {r: stored[r] for r in recorders if r in stored}

        if errors:
            QMessageBox.warning(
                self, "Standort nicht gespeichert",
                "Die Standorte konnten nicht gespeichert werden:\n\n" + "\n\n".join(errors),
            )

    def edit_locations(self):
        """Dialog: Standort je Recorder per Koordinaten oder Klick in die Karte."""

        if self.df.empty:
            QMessageBox.information(
                self, "Standort", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        recorders = self.recorder_names()
        counts = self.df[RECORDER_COLUMN].value_counts()

        # Aktuelle Erkennung -> deren Recorder vorauswählen
        current = None
        index = self.table.currentIndex()
        if index.isValid():
            row = self.proxy_model.mapToSource(index).row()
            current = self.df.at[row, RECORDER_COLUMN]

        dialog = LocationDialog(
            recorders,
            {r: int(counts.get(r, 0)) for r in recorders},
            dict(self.locations),
            self.guess_file_timezone,
            self.tile_cache_directory,
            current=current,
            parent=self,
            tile_fetcher=self.tile_fetcher,
            directory=self.settings.value(
                "location_file_folder",
                os.path.dirname(self.csv_path) if self.csv_path else "",
                type=str,
            ),
        )

        accepted = dialog.exec_() == QDialog.Accepted

        if dialog.directory:
            self.settings.setValue("location_file_folder", dialog.directory)

        if not accepted:
            return

        self.locations = dialog.locations()
        self.save_locations()
        self.update_sun_columns()

        if self.chart_window is not None:
            self.show_chart()

        located = sum(1 for r in recorders if r in self.locations)
        self.status_label.setText(
            f"Standort gespeichert ({located} von {len(recorders)} Recordern)."
            + self.location_note()
        )

    @staticmethod
    def prepare_dataframe(df, csv_filename):

        df = df[REQUIRED_COLUMNS].copy()

        # Relative Dateipfade relativ zur CSV-Datei auflösen
        csv_directory = os.path.dirname(os.path.abspath(csv_filename))

        def resolve(value):
            if pd.isna(value):
                return ""
            value = str(value)
            if os.path.isabs(value):
                return value
            return os.path.normpath(os.path.join(csv_directory, value))

        df["File"] = df["File"].map(resolve)

        # AudioMoth-Dateizeit (ISO-Format -> auch als Text korrekt sortierbar)
        df["File datetime"] = (
            extract_audiomoth_datetimes(df["File"])
            .dt.strftime("%Y-%m-%d %H:%M:%S")
            .fillna("")
        )

        # Numerische Spalten absichern
        for column in NUMERIC_COLUMNS:
            df[column] = pd.to_numeric(df[column], errors="coerce")

        # Prüfspalten (leer = ungeprüft)
        for column in REVIEW_COLUMNS:
            df[column] = ""

        # Werden nach dem Laden gefüllt (Quelle, Recorder, Sonne)
        df[SOURCE_COLUMN] = os.path.splitext(os.path.basename(csv_filename))[0]
        df[RECORDER_COLUMN] = ""
        df[SUN_COLUMN] = ""
        df[SOURCE_INDEX_COLUMN] = 0

        for column in SUN_COLUMNS:
            df[column] = np.nan if column.startswith("Min.") else pd.NaT

        return df[DISPLAY_COLUMNS + SUN_COLUMNS + [SOURCE_INDEX_COLUMN]].reset_index(drop=True)

    # --------------------------------------------------------
    # Prüfung: laden / speichern
    # --------------------------------------------------------

    def load_reviews(self, df, keys, path):
        """
        Prüfungen aus der Prüfdatei übernehmen.
        Rückgabe: (Anzahl, nicht zuordenbare Zeilen, Speichern erlaubt).
        """

        empty = pd.DataFrame(columns=REVIEW_FILE_COLUMNS)

        if not os.path.exists(path):
            return 0, empty, True

        try:
            review = read_review_file(path)
        except Exception as e:
            QMessageBox.warning(
                self,
                "Prüfdatei nicht lesbar",
                "Die gespeicherten Prüfungen konnten nicht gelesen werden:\n\n"
                + path + "\n\n" + str(e) + "\n\n"
                "Neue Prüfungen werden nicht gespeichert, damit die Datei "
                "nicht überschrieben wird.",
            )
            return 0, empty, False

        matched, unmatched = apply_reviews(df, keys, review)

        return matched, unmatched, True

    def save_reviews(self, rows=None):
        """Prüfungen speichern – nur in die Prüfdateien der CSVs dieser Zeilen."""

        if self.df.empty:
            return

        if rows is None:
            sources = self.sources
        else:
            rows = set(rows)
            sources = [
                source for source in self.sources
                if any(source.start <= row < source.stop for row in rows)
            ]

        for source in sources:

            if not source.review_path:
                continue

            table = build_review_table(
                self.df.iloc[source.start:source.stop],
                [key[0] for key in source.keys],
                source.unmatched,
            )

            # Noch nichts geprüft -> keine leere Datei anlegen
            if table.empty and not os.path.exists(source.review_path):
                continue

            try:
                write_review_file(source.review_path, table)
            except Exception as e:
                source.save_failed = True

                if not self.review_save_error_shown:
                    self.review_save_error_shown = True
                    QMessageBox.warning(
                        self,
                        "Prüfung nicht gespeichert",
                        "Die Prüfungen konnten nicht gespeichert werden:\n\n"
                        + source.review_path + "\n\n" + str(e),
                    )
                continue

            source.save_failed = False

    @property
    def review_path(self):
        """Prüfdatei der ersten CSV (None, wenn sie nicht gespeichert wird)."""
        return self.sources[0].review_path if self.sources else None

    @property
    def review_save_failed(self):
        return any(source.save_failed for source in self.sources)

    def update_review_summary(self):

        if self.df.empty:
            self.review_summary_label.setText("")
            self.review_summary_label.setToolTip("")
            return

        status = self.df[REVIEW_COLUMN]
        counts = status.value_counts()

        text = (
            f"Geprüft: {int((status != STATUS_NONE).sum())} von {len(status)}"
            f"   ✔ {counts.get(STATUS_CONFIRMED, 0)}"
            f"   ✘ {counts.get(STATUS_REJECTED, 0)}"
            f"   ? {counts.get(STATUS_UNCERTAIN, 0)}"
        )

        unreadable = [source for source in self.sources if not source.review_path]
        failed = [source for source in self.sources if source.save_failed]
        paths = "\n".join(
            source.review_path for source in self.sources if source.review_path
        )

        if unreadable:
            text += "   ⚠ wird nicht gespeichert"
            tooltip = "Die Prüfdatei konnte nicht gelesen werden: " + ", ".join(
                source.name for source in unreadable
            )
        elif failed:
            text += "   ⚠ Speichern fehlgeschlagen"
            tooltip = "Prüfdatei: " + "\n".join(source.review_path for source in failed)
        else:
            tooltip = "Gespeichert in:\n" + paths

        self.review_summary_label.setText(text)
        self.review_summary_label.setToolTip(tooltip)

    # --------------------------------------------------------
    # Prüfung: bewerten
    # --------------------------------------------------------

    def set_review_status(self, status):
        """Prüfstatus der aktuellen Zeile setzen, danach ggf. weiter."""

        model = self.proxy_model.sourceModel()
        current = self.table.currentIndex()

        if model is None or not current.isValid():
            return

        current_row = current.row()
        source_row = self.proxy_model.mapToSource(current).row()

        # Nächste Zeile vor der Änderung merken: Filter oder Sortierung nach
        # Prüfung können die aktuelle Zeile danach verschieben oder ausblenden.
        next_source_row = None

        if status and self.advance_checkbox.isChecked():
            next_index = self.proxy_model.index(current_row + 1, 0)
            if next_index.isValid():
                next_source_row = self.proxy_model.mapToSource(next_index).row()

        model.setData(
            model.index(source_row, self.df.columns.get_loc(REVIEW_COLUMN)), status
        )

        target_row = source_row if next_source_row is None else next_source_row
        target = self.proxy_model.mapFromSource(model.index(target_row, 0))

        if target.isValid():
            self.table.select_row(target.row())
            if target_row != source_row:
                self.play_proxy_row(target.row())
        elif self.proxy_model.rowCount():
            # Zeile wurde ausgeblendet und es gibt keine nächste
            self.table.select_row(min(current_row, self.proxy_model.rowCount() - 1))

    def review_value_changed(self, row, column, value):
        """Änderung aus dem Tabellenmodell übernehmen und speichern."""

        old = self.df.iat[row, column]
        self.df.iat[row, column] = value

        if not self.undoing and old != value:
            self.push_undo([(row, column, old, value)])

        self.save_reviews([row])
        self.update_review_summary()

        if self.summary_window is not None:
            self.summary_timer.start()

        # Korrigierte Art eingetragen -> eine noch ungeprüfte Erkennung ist falsch.
        # Verzögert, damit der Editor erst sauber geschlossen wird.
        if (
            self.df.columns[column] == CORRECTED_COLUMN
            and value
            and value.casefold() != str(self.df.at[row, "Common name"]).casefold()
            and self.df.at[row, REVIEW_COLUMN] == STATUS_NONE
        ):
            model = self.proxy_model.sourceModel()
            QTimer.singleShot(0, lambda: self.mark_rejected_if_unreviewed(model, row))

    # --------------------------------------------------------
    # Sammelbewertung und Rückgängig
    # --------------------------------------------------------

    UNDO_LIMIT = 200

    def push_undo(self, group):
        """Neuen Bearbeitungsschritt merken; Wiederherstellen ist danach leer."""

        if self.merge_next_undo and self.undo_stack:
            self.undo_stack[-1] = self.undo_stack[-1] + group
        else:
            self.undo_stack.append(group)
            del self.undo_stack[: -self.UNDO_LIMIT]

        self.merge_next_undo = False
        self.redo_stack = []
        self.update_undo_button()

    def update_undo_button(self):

        if not hasattr(self, "undo_button"):
            return

        for button, stack, action, empty, keys in (
            (self.undo_button, self.undo_stack, "Letzte Bearbeitung zurücknehmen",
             "Nichts rückgängig zu machen", UNDO_KEYS_TEXT),
            (self.redo_button, self.redo_stack, "Zurückgenommene Bearbeitung wiederherstellen",
             "Nichts wiederherzustellen", REDO_KEYS_TEXT),
        ):
            button.setEnabled(bool(stack))
            if stack:
                button.setToolTip(f"{action} ({changes_text(len(stack[-1]))}) – {keys}")
            else:
                button.setToolTip(empty)

    def apply_review_changes(self, changes):
        """
        Mehrere Prüfwerte auf einmal setzen und einmal speichern.
        changes: [(Zeile, Spalte, Wert)]. Rückgabe: [(Zeile, Spalte, alt, neu)].
        """

        model = self.proxy_model.sourceModel()

        if model is None:
            return []

        applied = []

        for row, column, value in changes:
            old = self.df.iat[row, column]
            if old != value:
                self.df.iat[row, column] = value
                applied.append((row, column, old, value))

        if not applied:
            return []

        model.set_values([(row, column, new) for row, column, _old, new in applied])

        self.save_reviews([row for row, _column, _old, _new in applied])
        self.update_review_summary()

        if self.summary_window is not None:
            self.summary_timer.start()

        return applied

    def bulk_review(self, status):
        """Alle angezeigten ungeprüften Erkennungen mit status bewerten."""

        model = self.proxy_model.sourceModel()

        if model is None or self.df.empty:
            return

        column = self.df.columns.get_loc(REVIEW_COLUMN)
        rows = [
            self.proxy_model.mapToSource(self.proxy_model.index(i, 0)).row()
            for i in range(self.proxy_model.rowCount())
        ]
        rows = [row for row in rows if self.df.iat[row, column] == STATUS_NONE]

        if not rows:
            QMessageBox.information(
                self, "Sammelbewertung",
                "Unter den angezeigten Erkennungen ist keine ungeprüfte.",
            )
            return

        species = self.df.loc[rows, "Common name"].value_counts()
        lines = [f"{count} × {name}" for name, count in species.head(8).items()]
        if len(species) > 8:
            lines.append(f"… und {len(species) - 8} weitere Arten")

        answer = QMessageBox.question(
            self,
            "Sammelbewertung",
            f"{len(rows)} ungeprüfte Erkennungen als „{STATUS_LABELS[status]}“ "
            "markieren?\n\n" + "\n".join(lines)
            + "\n\nBereits geprüfte Erkennungen bleiben unverändert. "
            "„↶ Rückgängig“ nimmt die Sammelbewertung als Ganzes zurück.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            return

        applied = self.apply_review_changes([(row, column, status) for row in rows])

        if applied:
            self.push_undo(applied)
            self.status_label.setText(
                f"{len(applied)} Erkennungen als „{STATUS_LABELS[status]}“ markiert."
            )

    def undo_review(self):
        """Letzte Bearbeitung (Prüfung, Sammelbewertung, Art, Notiz) zurücknehmen."""

        if not self.undo_stack:
            return

        group = self.undo_stack.pop()
        self.redo_stack.append(group)

        changed = self.replay_undo_group(
            [(row, column, old) for row, column, old, _new in reversed(group)]
        )
        self.status_label.setText(f"Rückgängig: {changes_text(changed)} zurückgenommen.")

    def redo_review(self):
        """Zuletzt zurückgenommene Bearbeitung wiederherstellen."""

        if not self.redo_stack:
            return

        group = self.redo_stack.pop()
        self.undo_stack.append(group)

        changed = self.replay_undo_group(
            [(row, column, new) for row, column, _old, new in group]
        )
        self.status_label.setText(f"Wiederhergestellt: {changes_text(changed)}.")

    def replay_undo_group(self, changes):
        """Werte aus Rückgängig/Wiederherstellen setzen, zur Zeile springen."""

        # Ein offener Editor würde sonst beim Schließen den alten Text zurückschreiben
        self.table.setFocus()
        self.merge_next_undo = False

        self.undoing = True
        try:
            applied = self.apply_review_changes(changes)
        finally:
            self.undoing = False

        self.update_undo_button()

        # Zur (ersten) betroffenen Zeile springen, falls sie angezeigt wird
        model = self.proxy_model.sourceModel()
        if model is not None and changes:
            target = self.proxy_model.mapFromSource(model.index(changes[0][0], 0))
            if target.isValid():
                self.table.select_row(target.row())

        return len(applied)

    def score_label(self, row=None):
        """„BirdNET-Confidence“ bzw. „BTO-Score“ für Beschriftungen."""

        label = self.source_label

        if row is not None:
            source = self.source_of_row(row)
            if source is not None:
                label = source.label

        if label == "BTO":
            return "BTO-Score"
        if label == "BirdNET":
            return "BirdNET-Confidence"
        return "Confidence"

    def mark_rejected_if_unreviewed(self, model, row):

        # Inzwischen eine andere CSV geladen?
        if model is not self.proxy_model.sourceModel():
            return

        if self.df.at[row, REVIEW_COLUMN] == STATUS_NONE:
            # Gehört zur Eingabe der Art: ein Schritt für Rückgängig
            self.merge_next_undo = True
            model.setData(
                model.index(row, self.df.columns.get_loc(REVIEW_COLUMN)),
                STATUS_REJECTED,
            )

    # --------------------------------------------------------
    # WAV-Dateien suchen / neu zuordnen
    # --------------------------------------------------------

    @staticmethod
    def count_missing_files(df):

        if df.empty:
            return 0

        return int(df["File"].map(file_missing).sum())

    @staticmethod
    def apply_wav_index(df, index):
        """
        Ersetzt fehlende Pfade in df["File"] durch Treffer aus dem Index.
        Gibt die Anzahl der neu zugeordneten Erkennungen zurück.
        """

        if not index:
            return 0

        cache = {}

        def relocate(path):
            if not file_missing(path):
                return path
            if path not in cache:
                cache[path] = find_in_wav_index(path, index)
            return cache[path] or path

        old = df["File"]
        df["File"] = old.map(relocate)

        return int((df["File"] != old).sum())

    def last_wav_folder(self):
        return self.settings.value("last_wav_folder", "", type=str)

    def relocate_missing_wavs(self, df, csv_directory=None, ask=True):
        """
        Fehlende WAV-Dateien zuerst automatisch suchen (Ordner der CSV-Datei,
        zuletzt gewählter WAV-Ordner), danach optional nach dem Ordner fragen.
        """

        if not self.count_missing_files(df):
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:
            if csv_directory:
                self.apply_wav_index(df, build_wav_index(csv_directory, max_depth=3))

            last_folder = self.last_wav_folder()

            if last_folder and self.count_missing_files(df):
                self.apply_wav_index(df, build_wav_index(last_folder))
        finally:
            QApplication.restoreOverrideCursor()

        while ask:

            missing_mask = df["File"].map(file_missing)

            if not missing_mask.any():
                return

            answer = QMessageBox.question(
                self,
                "WAV-Dateien nicht gefunden",
                f"{df.loc[missing_mask, 'File'].nunique()} WAV-Datei(en) "
                f"({int(missing_mask.sum())} Erkennungen) wurden am angegebenen "
                "Speicherort nicht gefunden.\n\n"
                "Möchtest du den Ordner wählen, in dem die WAV-Dateien liegen?\n\n"
                "Unterordner werden mit durchsucht.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )

            if answer != QMessageBox.Yes:
                return

            if self.search_wav_folder(df, csv_directory) is None:
                return

    def search_wav_folder(self, df, start_directory=None):
        """
        Nach einem Ordner fragen und fehlende WAV-Dateien neu zuordnen.
        Gibt die Anzahl der Treffer zurück oder None bei Abbruch.
        """

        folder = QFileDialog.getExistingDirectory(
            self,
            "Ordner mit den WAV-Dateien wählen",
            self.last_wav_folder() or start_directory or "",
        )

        if not folder:
            return None

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:
            found = self.apply_wav_index(df, build_wav_index(folder))
        finally:
            QApplication.restoreOverrideCursor()

        if found:
            self.settings.setValue("last_wav_folder", folder)
        else:
            QMessageBox.information(
                self,
                "Keine Treffer",
                "Im gewählten Ordner wurden keine passenden WAV-Dateien "
                "gefunden:\n\n" + folder,
            )

        return found

    def choose_wav_folder(self):

        if self.df.empty:
            QMessageBox.information(
                self, "WAV-Ordner", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        if not self.count_missing_files(self.df):
            QMessageBox.information(
                self, "WAV-Ordner", "Alle WAV-Dateien wurden bereits gefunden."
            )
            return

        csv_directory = (
            os.path.dirname(os.path.abspath(self.csv_path)) if self.csv_path else None
        )

        found = self.search_wav_folder(self.df, csv_directory)

        if found is None:
            return

        # Tabelle aktualisieren, Sortierung und Filter bleiben erhalten
        model = self.proxy_model.sourceModel()

        if model is not None:
            model.set_column(self.df.columns.get_loc("File"), self.df["File"])

        # Ohne Ordner in der CSV (BTO) ergibt sich der Recorder erst jetzt
        self.update_recorders()
        self.update_sun_columns()

        self.status_label.setText(
            f"{found} Erkennungen neu zugeordnet. "
            f"Noch ohne WAV-Datei: {self.count_missing_files(self.df)}."
        )

    # --------------------------------------------------------
    # Tabelle laden
    # --------------------------------------------------------

    def load_table(self):

        old_model = self.proxy_model.sourceModel()

        model = PandasModel(
            self.df,
            self,
            editable_columns=[CORRECTED_COLUMN, NOTE_COLUMN],
            status_column=REVIEW_COLUMN,
        )
        model.valueChanged.connect(self.review_value_changed)

        columns = self.df.columns
        self.proxy_model.set_columns(
            [columns.get_loc("Common name"), columns.get_loc(CORRECTED_COLUMN)],
            columns.get_loc(REVIEW_COLUMN),
            columns.get_loc("Confidence"),
        )
        self.proxy_model.setSourceModel(model)

        if old_model is not None:
            old_model.deleteLater()

        # Auswahlliste für „Korrigierte Art“
        self.species_delegate.species = sorted(
            (
                set(self.df["Common name"].dropna().astype(str))
                | set(self.df[CORRECTED_COLUMN])
            )
            - {""}
        )
        self.table.setItemDelegateForColumn(
            columns.get_loc(CORRECTED_COLUMN), self.species_delegate
        )
        self.table.setItemDelegateForColumn(
            columns.get_loc(NOTE_COLUMN), self.note_delegate
        )

        self.spectrogram_row = None
        self.spectrogram.clear()

        # Sortierung zurücksetzen (ursprüngliche CSV-Reihenfolge)
        self.proxy_model.sort(-1)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)

        # Bei „beste N je Art“ nach Art sortieren, beste zuerst
        if self.proxy_model.top_n():
            self.table.sortByColumn(columns.get_loc("Common name"), Qt.AscendingOrder)

        # Spaltenbreiten
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(self.df.columns.get_loc("File"), 450)
        self.table.setColumnWidth(self.df.columns.get_loc("Common name"), 180)
        self.table.setColumnWidth(self.df.columns.get_loc(REVIEW_COLUMN), 100)
        self.table.setColumnWidth(self.df.columns.get_loc(CORRECTED_COLUMN), 150)
        self.table.setColumnWidth(self.df.columns.get_loc(NOTE_COLUMN), 200)

        self.update_column_visibility()
        self.apply_plausibility()

    def top_filter_changed(self, _index=None):
        """Nur die besten N je Art: dann nach Art sortieren, beste zuerst."""

        count = self.top_filter.currentData() or 0
        self.proxy_model.set_top_n(count)

        if count and self.proxy_model.sourceModel() is not None and not self.df.empty:
            column = self.df.columns.get_loc("Common name")
            self.table.sortByColumn(column, Qt.AscendingOrder)

    def update_column_visibility(self):
        """Interne Spalten ausblenden, Quelle/Recorder/Sonne nur wenn sinnvoll."""

        if self.df.empty:
            return

        columns = self.df.columns

        for column in SUN_COLUMNS + [SOURCE_INDEX_COLUMN]:
            self.table.setColumnHidden(columns.get_loc(column), True)

        self.table.setColumnHidden(columns.get_loc(SOURCE_COLUMN), len(self.sources) < 2)
        self.table.setColumnHidden(
            columns.get_loc(RECORDER_COLUMN), self.df[RECORDER_COLUMN].nunique() < 2
        )
        self.table.setColumnHidden(
            columns.get_loc(SUN_COLUMN), not (self.df[SUN_COLUMN] != "").any()
        )

    # --------------------------------------------------------
    # Wiedergabe
    # --------------------------------------------------------

    def play_proxy_row(self, proxy_row):

        proxy_index = self.proxy_model.index(proxy_row, 0)

        if not proxy_index.isValid():
            return

        source_index = self.proxy_model.mapToSource(proxy_index)

        if source_index.isValid():
            self.play_dataframe_row(source_index.row())

    def play_current(self):

        current = self.table.currentIndex()

        if not current.isValid():
            QMessageBox.information(
                self,
                "Keine Auswahl",
                "Bitte zuerst eine Zeile auswählen.",
            )
            return

        self.play_proxy_row(current.row())

    def toggle_playback(self):
        """Leertaste/Enter: laufende Wiedergabe stoppen, sonst aktuelle Zeile abspielen."""

        if self.audio.is_playing() or self.reference_audio.is_playing():
            self.stop_all()
            return

        current = self.table.currentIndex()

        if not current.isValid():

            # Noch keine Zeile gewählt -> mit der ersten sichtbaren beginnen
            if self.proxy_model.rowCount() == 0:
                return

            current = self.proxy_model.index(0, 0)
            self.table.selectionModel().setCurrentIndex(
                current,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
            )
            self.table.scrollTo(current, QTableView.PositionAtCenter)

        self.play_proxy_row(current.row())

    def play_dataframe_row(self, row):

        if not 0 <= row < len(self.df):
            return

        data = self.df.iloc[row]

        filename = str(data["File"])
        start = data["Start (s)"]
        end = data["End (s)"]

        if pd.isna(start) or pd.isna(end):
            QMessageBox.warning(self, "Fehler", "Start- oder Endzeit ist ungültig.")
            return

        start = float(start)
        end = float(end)

        # WAV-Datei fehlt -> nach dem Speicherort fragen
        if file_missing(filename):

            answer = QMessageBox.question(
                self,
                "WAV-Datei nicht gefunden",
                "Die WAV-Datei wurde nicht gefunden:\n\n" + filename
                + "\n\nMöchtest du den Ordner wählen, in dem die WAV-Dateien liegen?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )

            if answer == QMessageBox.Yes:
                self.choose_wav_folder()
                filename = str(self.df.at[row, "File"])

        # Anzeige der Datei
        self.current_file_path = filename
        self.current_file_label.setText(
            '<a href="file">' + html.escape(filename, quote=True) + "</a>"
        )

        # AudioMoth-Dateistart und tatsächliche Rufzeit
        file_dt = extract_audiomoth_datetime(filename)

        if file_dt is not None:
            file_time_text = file_dt.strftime("%d.%m.%Y %H:%M:%S")

            detection_dt = file_dt + timedelta(seconds=start)
            detection_time_text = (
                detection_dt.strftime("%d.%m.%Y %H:%M:%S")
                + f".{detection_dt.microsecond // 100000}"
            )
        else:
            file_time_text = "Zeit nicht aus Dateinamen lesbar"
            detection_time_text = "nicht berechenbar"

        confidence = data["Confidence"]
        confidence_text = "–" if pd.isna(confidence) else f"{confidence:g}"

        self.status_label.setText(
            f"{data['Common name']} ({data['Scientific name']}) | "
            f"Confidence: {confidence_text} | "
            f"Datei: {file_time_text} | "
            f"Ruf: {detection_time_text}"
            + (f" | {data[SUN_COLUMN]}" if data[SUN_COLUMN] else "")
        )

        self.spectrogram_row = row
        source = self.source_of_row(row)
        self.spectrogram.source_label = source.label if source else self.source_label
        self.spectrogram.show_segment(
            filename,
            start,
            end,
            title=f"{data['Common name']} ({data['Scientific name']}) · "
                  f"Confidence {confidence_text}",
            name=str(data["Common name"]),
        )
        self.request_reference()

        # Mit Vor- und Nachlauf um das BirdNET-Segment abspielen
        self.reference_audio.stop()
        self.audio.play_segment(
            filename,
            max(0.0, start - self.pre_roll_spin.value()),
            end + self.post_roll_spin.value(),
            self.loop_checkbox.isChecked(),
        )

    @staticmethod
    def _roll_spin(tooltip):
        spin = QDoubleSpinBox()
        spin.setRange(0.0, ROLL_MAX_SECONDS)
        spin.setSingleStep(0.5)
        spin.setDecimals(1)
        spin.setSuffix(" s")
        spin.setToolTip(tooltip)
        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        spin.setFocusPolicy(Qt.ClickFocus)
        return spin

    def roll_changed(self, _value=None):
        """Vor-/Nachlauf speichern und den Spektrogramm-Kontext anpassen."""

        pre = self.pre_roll_spin.value()
        post = self.post_roll_spin.value()
        self.settings.setValue("playback_pre_roll", pre)
        self.settings.setValue("playback_post_roll", post)
        self.spectrogram.set_context(pre, post)

    def loop_toggled(self, checked):

        self.audio.set_loop(checked)
        self.reference_audio.set_loop(checked)
        self.update_transport_buttons()

    def stop_all(self):
        """Erkennung und Referenz stoppen."""

        self.audio.stop()
        self.reference_audio.stop()

    def update_transport_buttons(self, _playing=None):
        """Hebt den Button des aktuellen Zustands (spielt / gestoppt) hervor."""

        playing = self.audio.is_playing()
        reference_playing = self.reference_audio.is_playing()
        stopped = not (playing or reference_playing)

        if playing:
            play_text = PLAY_TEXT_LOOP if self.audio.loop else PLAY_TEXT_PLAYING
        else:
            play_text = PLAY_TEXT_IDLE

        stop_text = STOP_TEXT_STOPPED if stopped else STOP_TEXT_IDLE

        self.play_button.setText(play_text)
        self.stop_button.setText(stop_text)

        shortcut_hint = "\nLeertaste oder Enter: Wiedergabe starten/stoppen"

        self.play_button.setToolTip(
            ("Wiedergabe läuft – klicken, um die ausgewählte Zeile neu abzuspielen"
             if playing else "Ausgewählte Zeile abspielen")
            + shortcut_hint
        )
        self.stop_button.setToolTip(
            ("Keine Wiedergabe aktiv" if stopped else "Wiedergabe stoppen")
            + shortcut_hint
        )

        self.reference_play_button.setText(
            REFERENCE_PLAY_TEXT_PLAYING if reference_playing else REFERENCE_PLAY_TEXT_IDLE
        )
        self.reference_play_button.setToolTip(
            "Referenzausschnitt abspielen bzw. stoppen (Taste R).\n"
            "Ein Klick in die Referenz spielt ab dieser Stelle."
        )

        for button, active in (
            (self.play_button, playing),
            (self.stop_button, stopped),
            (self.reference_play_button, reference_playing),
        ):
            button.setProperty("active", active)
            # Dynamische Property -> Stylesheet neu anwenden
            button.style().unpolish(button)
            button.style().polish(button)

    # --------------------------------------------------------
    # Spektrogramm
    # --------------------------------------------------------

    def update_playback_marker(self, seconds):
        """Abspielposition vom Player -> Linie im Spektrogramm."""

        if seconds < 0 or self.audio.filename != self.spectrogram.filename:
            self.spectrogram.set_playback_position(None)
        else:
            self.spectrogram.set_playback_position(seconds)

    def spectrogram_header(self):
        """Kopfzeile für den PNG-Export (Art, Confidence, Prüfstatus, Rufzeit)."""

        row = self.spectrogram_row

        if row is None or not 0 <= row < len(self.df):
            return {}

        data = self.df.iloc[row]
        filename = str(data["File"])
        start = float(data["Start (s)"])

        confidence = data["Confidence"]
        confidence_text = "–" if pd.isna(confidence) else de_number(confidence, 2)

        # Rufzeit = Dateistart (AudioMoth-Name) + Segmentbeginn
        file_dt = extract_audiomoth_datetime(filename)

        if file_dt is not None:
            detection_dt = file_dt + timedelta(seconds=start)
            time_text = detection_dt.strftime("%d.%m.%Y, %H:%M:%S Uhr")
            timezone = audiomoth_timezone(filename)
            if timezone:
                time_text += f" ({timezone})"
            if data[SUN_COLUMN]:
                time_text += f" · {data[SUN_COLUMN]}"
        else:
            time_text = "Zeitpunkt nicht aus Dateinamen lesbar"

        return {
            "species": f"{data['Common name']} ({data['Scientific name']})",
            "details": f"{self.score_label(row)} {confidence_text} · "
                       f"Prüfung: {review_status_text(data)}",
            "time": time_text,
        }

    def play_from_position(self, seconds):
        """Klick ins Spektrogramm: ab dort bis zum Ende des Ausschnitts abspielen."""

        filename = self.spectrogram.filename

        if not filename or file_missing(filename):
            return

        self.reference_audio.stop()
        self.audio.play_segment(
            filename,
            seconds,
            self.spectrogram.view_end,
            self.loop_checkbox.isChecked(),
        )

    def toggle_spectrogram(self, visible):

        self.spectrogram.setVisible(visible)
        self.max_frequency_combo.setEnabled(visible)
        self.denoise_checkbox.setEnabled(visible)
        self.settings.setValue("spectrogram_visible", visible)

    def denoise_toggled(self, checked):
        self.spectrogram.set_denoise(checked)
        self.settings.setValue("spectrogram_denoise", checked)

    def max_frequency_changed(self, _index=None):

        frequency = self.max_frequency_combo.currentData()
        self.spectrogram.set_max_frequency(frequency)
        self.settings.setValue("spectrogram_max_frequency", frequency)

    # --------------------------------------------------------
    # Referenzruf (xeno-canto)
    # --------------------------------------------------------

    def api_key(self):
        return str(self.settings.value("xeno_canto_api_key", "", type=str) or "").strip()

    def edit_api_key(self):
        """Schlüssel abfragen; True, wenn danach einer gespeichert ist."""

        dialog = XenoCantoKeyDialog(self.api_key(), self)

        if dialog.exec_() != QDialog.Accepted:
            return bool(self.api_key())

        self.settings.setValue("xeno_canto_api_key", dialog.key())

        # Mit neuem Schlüssel erneut suchen
        self.reference_requested = None
        self.reference_loaded = None
        self.request_reference()

        return bool(dialog.key())

    def reference_toggled(self, checked, ask=True):

        if checked and ask and not self.api_key() and not self.edit_api_key():
            self.reference_checkbox.blockSignals(True)
            self.reference_checkbox.setChecked(False)
            self.reference_checkbox.blockSignals(False)
            checked = False

        self.settings.setValue("reference_enabled", checked)

        for widget in (
            self.reference_type_combo,
            self.reference_candidate_combo,
            self.overlay_checkbox,
            self.reference_play_button,
        ):
            widget.setEnabled(checked)

        self.spectrogram.set_reference_enabled(checked)

        if checked:
            self.request_reference()
            return

        self.reference_audio.stop()
        self.reference_requested = None
        self.reference_loaded = None
        self.reference_candidate_combo.clear()
        self.reference_info_label.setText("")
        self.spectrogram.set_reference(None)

    def reference_type_changed(self, _index=None):
        self.settings.setValue("reference_type", self.reference_type_combo.currentData())
        self.request_reference()

    def reference_candidate_chosen(self, index):

        request = self.reference_requested

        if request is None or index < 0:
            return

        self.reference_choice[(request.genus, request.epithet, request.sound_type)] = index
        self.request_reference()

    def overlay_toggled(self, checked):
        self.settings.setValue("reference_overlay", checked)
        self.spectrogram.set_overlay_enabled(checked)

    def show_reference_message(self, text):
        """Statt einer Referenz einen Hinweis im Referenzfeld zeigen."""

        self.reference_loaded = None
        self.reference_audio.stop()
        self.reference_candidate_combo.clear()
        self.reference_info_label.setText("")
        self.spectrogram.set_reference(None, text)

    def request_reference(self):
        """Referenz für die Art der angezeigten Erkennung anfordern."""

        if not self.reference_checkbox.isChecked():
            return

        row = self.spectrogram_row

        if row is None or not 0 <= row < len(self.df):
            self.reference_requested = None
            self.show_reference_message("Zeile auswählen, um eine Referenz zu laden.")
            return

        data = self.df.iloc[row]
        species = reference_species(data["Scientific name"])

        if species is None:
            self.reference_requested = None
            self.show_reference_message(
                f"Für „{data['Common name']}“ gibt es keine Referenz (keine Tierart)."
            )
            return

        if not self.api_key():
            self.reference_requested = None
            self.show_reference_message(
                "Für Referenzrufe fehlt der xeno-canto-API-Schlüssel – über "
                f"{KEY_BUTTON_REFERENCE} eintragen."
            )
            return

        sound_type = self.reference_type_combo.currentData() or ""
        index = self.reference_choice.get((*species, sound_type), 0)
        request = ReferenceRequest(species[0], species[1], sound_type, index)

        # Lädt schon oder wird schon gezeigt (z. B. nächste Erkennung derselben Art)
        if request == self.reference_requested:
            return

        same_species = (
            self.reference_loaded is not None
            and self.reference_loaded[:3] == request[:3]
        )

        if same_species:
            # Andere Aufnahme derselben Art: alte bleibt sichtbar, bis die neue da ist
            self.reference_info_label.setText("Referenz wird geladen …")
        else:
            self.show_reference_message(
                f"Referenz für {species[0]} {species[1]} wird geladen …"
            )

        self.reference_requested = request
        self.start_reference_loading()

    def start_reference_loading(self):
        """Lädt die angeforderte Referenz im Hintergrund (immer nur eine zugleich)."""

        request = self.reference_requested

        if self.reference_busy or request is None:
            return

        self.reference_busy = True

        api_key = self.api_key()
        cache_directory = self.reference_cache_directory
        api_url = self.reference_api_url
        signals = self.reference_signals

        def work():
            result = fetch_reference(request, api_key, cache_directory, api_url)
            try:
                signals.done.emit(result)
            except RuntimeError:
                pass   # Fenster wurde inzwischen geschlossen

        # Daemon-Thread: ein laufender Download hält das Beenden nicht auf
        threading.Thread(target=work, daemon=True).start()

    def reference_result(self, result):

        self.reference_busy = False
        request = result["request"]

        if request == self.reference_requested:
            self.apply_reference_result(result)
        elif self.reference_requested is not None:
            # Inzwischen wurde eine andere Art angefordert
            self.start_reference_loading()

    def apply_reference_result(self, result):

        request = result["request"]
        candidates = result["candidates"]
        species = f"{request.genus} {request.epithet}"

        combo = self.reference_candidate_combo
        combo.clear()
        for candidate in candidates:
            combo.addItem(candidate_label(candidate))
        if candidates:
            combo.setCurrentIndex(min(request.index, len(candidates) - 1))

        if result["error"]:
            self.reference_loaded = None
            self.reference_audio.stop()
            self.reference_info_label.setText("")
            self.spectrogram.set_reference(None, result["error"])
            return

        if not candidates:
            if result["restricted"]:
                text = (
                    f"xeno-canto gibt für {species} keine Audiodateien heraus "
                    "(geschützte Art)."
                )
            else:
                kind = self.reference_type_combo.currentText() if request.sound_type else ""
                text = f"Keine Aufnahme von {species} bei xeno-canto gefunden"
                text += f" ({kind})." if kind else "."
            self.show_reference_message(text)
            return

        candidate = result["candidate"]
        wav = result["wav"]

        try:
            reference = self.reference_data_cache.get(wav)
            if reference is None:
                reference = load_reference_data(wav, candidate)
                if len(self.reference_data_cache) >= 20:
                    self.reference_data_cache.pop(next(iter(self.reference_data_cache)))
                self.reference_data_cache[wav] = reference
        except (wave.Error, EOFError, OSError, ValueError) as e:
            self.reference_loaded = None
            self.spectrogram.set_reference(
                None, f"Referenz XC{candidate['id']} nicht lesbar:\n{e}"
            )
            return

        if self.reference_audio.filename != wav:
            self.reference_audio.stop()

        self.reference_loaded = request
        self.spectrogram.set_reference(reference)

        info = (
            f'<a href="{html.escape(candidate["url"], quote=True)}">'
            f"{html.escape(candidate_attribution(candidate))}</a>"
        )
        if result["notice"]:
            info += " · " + html.escape(result["notice"])

        self.reference_info_label.setText(info)

    def toggle_reference_playback(self):
        """Taste R / Button: Referenzausschnitt abspielen bzw. stoppen."""

        if self.reference_audio.is_playing():
            self.reference_audio.stop()
            return

        self.play_reference_from(None)

    def play_reference_from(self, seconds):
        """Referenz ab seconds (None = Ausschnittbeginn) bis Ausschnittende abspielen."""

        reference = self.spectrogram.reference

        if not self.reference_checkbox.isChecked() or reference is None:
            return

        start, end = self.spectrogram.reference_window()

        if seconds is not None:
            start = min(max(float(seconds), start), end)

        self.audio.stop()
        self.reference_audio.play_segment(
            reference.wav, start, end, self.loop_checkbox.isChecked()
        )

    def update_reference_marker(self, seconds):
        """Abspielposition der Referenz -> Linie im Referenzfeld."""

        reference = self.spectrogram.reference

        if seconds < 0 or reference is None or self.reference_audio.filename != reference.wav:
            self.spectrogram.set_reference_position(None)
        else:
            self.spectrogram.set_reference_position(seconds)

    # --------------------------------------------------------
    # Link zur Datei (Finder / Explorer / Dateimanager)
    # --------------------------------------------------------

    def show_audio_error(self, message):
        self.status_label.setText(f"Wiedergabe: {message}")

    def file_link_clicked(self, _link):

        if self.current_file_path:
            self.open_file_in_file_manager(self.current_file_path)

    def open_file_in_file_manager(self, filename):

        if not filename:
            return

        if not os.path.exists(filename):
            QMessageBox.warning(
                self,
                "Datei nicht gefunden",
                "Die Datei existiert nicht mehr:\n\n" + filename,
            )
            return

        try:
            reveal_in_file_manager(filename)
        except Exception as e:
            QMessageBox.warning(
                self, f"{FILE_MANAGER_NAME} konnte nicht geöffnet werden", str(e)
            )

    # --------------------------------------------------------
    # Diagramm erstellen
    # --------------------------------------------------------

    def open_chart_settings(self, dialog_parent=None):
        """Einstellungsdialog zeigen, danach Diagramm erstellen bzw. neu zeichnen."""

        if self.df.empty:
            QMessageBox.information(
                self, "Diagramm", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        species = sorted(
            (
                set(self.df["Common name"].dropna().astype(str))
                | set(self.df[CORRECTED_COLUMN])
            )
            - {""},
            key=german_sort_key,
        )

        if not species:
            QMessageBox.information(self, "Diagramm", "Keine Arten gefunden.")
            return

        dialog = ChartSettingsDialog(
            species,
            ChartSettings.load(self.settings),
            dialog_parent or self,
            "Übernehmen" if self.chart_window is not None else "Diagramm erstellen",
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        settings = dialog.chart_settings()
        settings.save(self.settings)

        self.show_chart(settings)

    def show_chart(self, settings=None):
        """Diagramm mit den aktuellen Daten zeigen (vorhandenes Fenster wird neu gezeichnet)."""

        if self.df.empty:
            return

        if settings is None:
            settings = ChartSettings.load(self.settings)

        window = self.chart_window

        if window is None:
            window = BirdNETChartWindow(self)
            window.setAttribute(Qt.WA_DeleteOnClose, True)
            window.destroyed.connect(self.chart_window_destroyed)
            window.settingsRequested.connect(
                lambda: self.open_chart_settings(self.chart_window)
            )
            window.refreshRequested.connect(lambda: self.show_chart())
            self.chart_window = window

        window.set_data(self.df, settings)
        window.show()
        window.raise_()
        window.activateWindow()

    def close_chart_window(self):

        if self.chart_window is not None:
            try:
                self.chart_window.close()
            except RuntimeError:
                # C++-Objekt wurde bereits gelöscht
                pass
            self.chart_window = None

    def chart_window_destroyed(self, _obj=None):
        self.chart_window = None

    # --------------------------------------------------------
    # Plausibilität (Artenliste)
    # --------------------------------------------------------

    def species_list_setting(self):
        mode = self.settings.value("plausibility/mode", PLAUSIBILITY_DEFAULT, type=str)
        files = [
            f for f in self.settings.value("plausibility/files", "", type=str).split("\n")
            if f
        ]
        return mode, files

    def load_species_list_setting(self):
        mode, files = self.species_list_setting()
        self.allowed_species, self.species_list_label, self.species_list_errors = (
            load_allowed_species(mode, files)
        )

    def implausible_rows(self, allowed=None):
        """Zeilen von self.df, deren Art nicht auf der Artenliste steht."""

        if self.df.empty:
            return pd.Series(dtype=bool)

        return implausible_mask(
            self.df["Scientific name"],
            self.allowed_species if allowed is None else allowed,
        )

    def apply_plausibility(self):
        """⚠-Markierung in der Tabelle und Zähler am Filter aktualisieren."""

        model = self.proxy_model.sourceModel()
        mask = self.implausible_rows()

        rows = [] if self.allowed_species is None else list(np.flatnonzero(mask.to_numpy()))

        if model is not None:
            model.set_flags(
                self.df.columns.get_loc("Common name"),
                rows,
                f"Nicht auf der Artenliste ({self.species_list_label}) – "
                "Fehlbestimmung wahrscheinlich, bitte prüfen.",
            )
            # Filter „nur unplausible“ neu anwenden
            self.proxy_model.set_flagged_only(self.flagged_checkbox.isChecked())

        if self.allowed_species is None and self.flagged_checkbox.isChecked():
            # Ohne Artenliste würde der Filter alles ausblenden
            self.flagged_checkbox.setChecked(False)

        self.flagged_checkbox.setEnabled(self.allowed_species is not None)
        self.flagged_checkbox.setText(
            f"⚠ nur unplausible ({len(rows)})" if self.allowed_species is not None
            else "⚠ nur unplausible"
        )
        self.flagged_checkbox.setToolTip(
            "Nur Erkennungen von Arten zeigen, die nicht auf der Artenliste stehen\n"
            f"({self.species_list_label})" if self.allowed_species is not None
            else "Keine Artenliste gewählt („Artenliste …“)"
        )

    def plausibility_note(self):
        """Hinweis für die Statuszeile, z. B. „⚠ 248 Erkennungen (90 Arten) …“."""

        if self.species_list_errors:
            return " Artenliste: " + "; ".join(self.species_list_errors)

        if self.allowed_species is None or self.df.empty:
            return ""

        mask = self.implausible_rows()

        if not mask.any():
            return ""

        species = self.df.loc[mask, "Scientific name"].nunique()

        return (
            f" ⚠ {int(mask.sum())} Erkennungen ({species} Arten) nicht auf der "
            f"Artenliste ({self.species_list_label})."
        )

    def species_list_preview(self, allowed):
        """Vorschau im Artenlisten-Dialog: Wie viel wäre in der CSV markiert?"""

        if self.df.empty:
            return "Keine CSV geöffnet."

        if allowed is None:
            return "Es wird nichts markiert."

        mask = self.implausible_rows(allowed)
        total = self.df.loc[~self.df["Scientific name"].map(is_non_species), "Scientific name"]

        return (
            f"In der geöffneten CSV stehen {self.df.loc[mask, 'Scientific name'].nunique()} "
            f"von {total.nunique()} Arten nicht auf der Liste "
            f"({int(mask.sum())} Erkennungen)."
        )

    def choose_species_list(self):

        mode, files = self.species_list_setting()

        dialog = SpeciesListDialog(mode, files, self.species_list_preview, self)

        if dialog.exec_() != QDialog.Accepted:
            return

        self.settings.setValue("plausibility/mode", dialog.mode())
        self.settings.setValue("plausibility/files", "\n".join(dialog.files()))

        self.load_species_list_setting()
        self.apply_plausibility()

        note = self.plausibility_note().strip()
        self.status_label.setText(
            note or ("Keine Plausibilitätsprüfung." if self.allowed_species is None
                     else f"Artenliste: {self.species_list_label} – keine Auffälligkeiten.")
        )

        if self.summary_window is not None:
            self.refresh_summary()

    # --------------------------------------------------------
    # Artenübersicht
    # --------------------------------------------------------

    def show_summary(self):

        if self.df.empty:
            QMessageBox.information(
                self, "Artenübersicht", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        window = self.summary_window

        if window is None:
            window = SpeciesSummaryWindow(self.settings, self)
            window.setAttribute(Qt.WA_DeleteOnClose, True)
            window.destroyed.connect(self.summary_window_destroyed)
            window.speciesActivated.connect(self.show_species)
            self.summary_window = window

        self.refresh_summary()
        window.show()
        window.raise_()
        window.activateWindow()

    def refresh_summary(self):

        self.summary_timer.stop()

        if self.summary_window is None:
            return

        try:
            self.summary_window.set_data(
                self.df, self.allowed_species, self.species_list_label, self.csv_path
            )
        except RuntimeError:
            # C++-Objekt wurde bereits gelöscht
            self.summary_window = None

    def summary_window_destroyed(self, _obj=None):
        self.summary_window = None

    def close_summary_window(self):

        if self.summary_window is not None:
            try:
                self.summary_window.close()
            except RuntimeError:
                pass
            self.summary_window = None

    def show_species(self, species):
        """Doppelklick in der Artenübersicht: Erkennungen dieser Art zeigen."""

        self.flagged_checkbox.setChecked(False)
        self.filter_edit.setText(species)

        if self.proxy_model.rowCount():
            self.table.select_row(0)

        self.raise_()
        self.activateWindow()
        self.table.setFocus()

    # --------------------------------------------------------
    # Datensatz exportieren
    # --------------------------------------------------------

    def export_dataset(self):

        if self.df.empty:
            QMessageBox.information(
                self, "Exportieren", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        if self.copy_worker is not None:
            QMessageBox.information(
                self, "Exportieren", "Es läuft bereits ein Export."
            )
            return

        # BirdNET-Arten und korrigierte Arten
        species = sorted(
            (
                set(self.df["Common name"].dropna().astype(str))
                | set(self.df[CORRECTED_COLUMN])
            )
            - {""},
            key=german_sort_key,
        )

        # Arten, die zum aktuellen Filter passen, vorauswählen
        filter_text = self.filter_edit.text().strip().lower()
        checked = {s for s in species if filter_text and filter_text in s.lower()}

        dialog = ExportDialog(
            self.df,
            species,
            checked,
            self,
            statuses=statuses_from_text(
                self.settings.value("export/statuses", "", type=str)
            ) or DEFAULT_STATUSES,
            use_corrected=self.settings.value("export/use_corrected", True, type=bool),
            # „🏆 je Art“ aus der Tabelle übernehmen
            top_n=self.proxy_model.top_n(),
            excerpts=self.settings.value("export/excerpts", False, type=bool),
            padding=self.settings.value("export/padding", 1.0, type=float),
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        self.settings.setValue("export/statuses", statuses_to_text(dialog.statuses()))
        self.settings.setValue("export/use_corrected", dialog.use_corrected())
        self.settings.setValue("export/excerpts", dialog.excerpts())
        self.settings.setValue("export/padding", dialog.padding())

        selected_species = dialog.selected_species()
        per_species = dialog.per_species_folders()
        excerpt_starts = None

        if dialog.excerpts():
            rows, copies, targets, excerpt_starts = build_excerpt_plan(
                self.df,
                selected_species,
                dialog.min_confidence(),
                per_species,
                dialog.statuses(),
                dialog.use_corrected(),
                dialog.top_n(),
                dialog.padding(),
                max_confidence=dialog.max_confidence(),
            )
        else:
            rows, copies, targets = build_export_plan(
                self.df,
                selected_species,
                dialog.min_confidence(),
                per_species,
                dialog.statuses(),
                dialog.use_corrected(),
                max_confidence=dialog.max_confidence(),
                top_n=dialog.top_n(),
            )

        if not copies:
            QMessageBox.information(
                self, "Exportieren", "Keine passenden Dateien gefunden."
            )
            return

        target_directory = QFileDialog.getExistingDirectory(
            self,
            "Zielordner für den Export wählen",
            os.path.dirname(self.csv_path) if self.csv_path else "",
        )

        if not target_directory:
            return

        # Nicht in einen Ordner kopieren, aus dem die Originale stammen
        target_abs = os.path.abspath(target_directory)
        sources = {os.path.abspath(os.path.dirname(item[0])) for item in copies}

        if not per_species and excerpt_starts is None and target_abs in sources:
            QMessageBox.warning(
                self,
                "Exportieren",
                "Der Zielordner enthält bereits Originaldateien.\n"
                "Bitte einen neuen, leeren Ordner wählen.",
            )
            return

        # Speicherplatz prüfen
        needed = 0 if excerpt_starts is not None else sum(
            os.path.getsize(item[0]) for item in copies if os.path.isfile(item[0])
        )

        try:
            free = shutil.disk_usage(target_directory).free
        except OSError:
            free = None

        if free is not None and needed > free:
            QMessageBox.critical(
                self,
                "Zu wenig Speicherplatz",
                f"Benötigt: {format_size(needed)}\n"
                f"Frei: {format_size(free)}",
            )
            return

        # CSV schreiben (Pfade relativ zum Zielordner), Prüfungen daneben
        csv_written = review_written = None

        if dialog.write_csv():

            csv_name = self.export_csv_name(
                selected_species, "Referenzen" if excerpt_starts is not None else "Export"
            )
            csv_written = os.path.join(target_directory, csv_name)

            try:
                review_written = write_export_csv(
                    self.raw_df, self.df, rows, targets, csv_written, self.locations,
                    excerpt_starts,
                )
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Fehler",
                    "Die CSV-Datei konnte nicht geschrieben werden:\n\n" + str(e),
                )
                return

        self.start_copy(
            copies, target_directory, len(rows), csv_written, review_written
        )

    @staticmethod
    def export_csv_name(species, kind="Export"):

        if len(species) == 1:
            label = safe_folder_name(species[0]).replace(" ", "_")
        else:
            label = f"{len(species)}_Arten"

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"BirdNET_{kind}_{label}_{stamp}.csv"

    def start_copy(
        self, copies, target_directory, detection_count, csv_written,
        review_written=None,
    ):

        progress = QProgressDialog(
            "Dateien werden kopiert …", "Abbrechen", 0, len(copies), self
        )
        progress.setWindowTitle("Exportieren")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        worker = CopyWorker(copies, target_directory, self)
        self.copy_worker = worker

        def on_progress(i, name):
            progress.setValue(i)
            if name:
                progress.setLabelText(f"Kopiere {i + 1}/{len(copies)}:\n{name}")

        def on_done(copied, skipped, errors):

            cancelled = worker._cancelled
            worker.wait()
            progress.close()
            worker.deleteLater()
            self.copy_worker = None

            excerpts = bool(copies) and len(copies[0]) == 4
            lines = [
                f"{detection_count} Erkennungen, {len(copies)} "
                + ("Ausschnitte" if excerpts else "Dateien"),
                ("Geschrieben" if excerpts else "Kopiert") + f": {copied}",
            ]

            if skipped:
                lines.append(f"Bereits vorhanden: {skipped}")

            if csv_written:
                lines.append(f"CSV: {os.path.basename(csv_written)}")

            if review_written:
                lines.append(f"Prüfungen: {os.path.basename(review_written)}")

            if csv_written and os.path.exists(location_file_path(csv_written)):
                lines.append(
                    f"Standorte: {os.path.basename(location_file_path(csv_written))}"
                )

            lines.append("")
            lines.append("Zielordner:\n" + target_directory)

            if cancelled:
                lines.insert(0, "Export abgebrochen.\n")

            if errors:
                lines.append(f"\n{len(errors)} Fehler:")
                lines.extend(errors[:10])
                if len(errors) > 10:
                    lines.append("…")

            box = QMessageBox(self)
            box.setWindowTitle("Export")
            box.setIcon(QMessageBox.Warning if errors or cancelled else QMessageBox.Information)
            box.setText("\n".join(lines))
            finder_button = box.addButton(f"Im {FILE_MANAGER_NAME} zeigen", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec_()

            if box.clickedButton() == finder_button:
                try:
                    open_folder(target_directory)
                except Exception as e:
                    QMessageBox.warning(
                        self, f"{FILE_MANAGER_NAME} konnte nicht geöffnet werden", str(e)
                    )

            self.status_label.setText(
                f"Export: {copied} Dateien nach {target_directory} kopiert."
            )

        worker.progress.connect(on_progress)
        worker.done.connect(on_done)
        progress.canceled.connect(worker.cancel)

        worker.start()

    # --------------------------------------------------------
    # Beim Schließen Audio stoppen
    # --------------------------------------------------------

    def closeEvent(self, event):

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
    window = BirdNETPlayer()
    window.show()
    sys.exit(app.exec_())
