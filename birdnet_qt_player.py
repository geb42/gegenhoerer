import sys
import os
import re
import html
import subprocess
from datetime import datetime

import pandas as pd

from PyQt5.QtCore import (
    Qt,
    QAbstractTableModel,
    QModelIndex,
    QSettings,
    QSortFilterProxyModel,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
    QMenu,
)

from Foundation import NSURL
from AVFoundation import AVAudioPlayer

import matplotlib
matplotlib.use("Qt5Agg")

import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from matplotlib.backends.backend_qt5agg import (
    FigureCanvasQTAgg as FigureCanvas
)


# ============================================================
# AudioMoth-Zeit aus Dateinamen lesen
# ============================================================

def extract_audiomoth_datetime(filename):
    """
    Beispiel:

    24E1440163FA459B_20260302_052900.WAV

    -> 02.03.2026 05:29:00

    Die Zeit im AudioMoth-Dateinamen bezeichnet
    den Beginn der WAV-Datei.
    """

    if not filename:
        return None

    basename = os.path.basename(str(filename))

    pattern = r"_(\d{8})_(\d{6})\.wav$"

    match = re.search(
        pattern,
        basename,
        re.IGNORECASE
    )

    if not match:
        return None

    date_string = match.group(1)
    time_string = match.group(2)

    try:
        return datetime.strptime(
            date_string + time_string,
            "%Y%m%d%H%M%S"
        )

    except ValueError:
        return None


# ============================================================
# WAV-Dateien suchen / neu zuordnen
# ============================================================

def split_path_parts(path):
    """
    Zerlegt einen Pfad in seine Bestandteile.

    Funktioniert für macOS/Linux- und Windows-Pfade,
    unabhängig vom aktuellen Betriebssystem.
    """

    return [
        part
        for part in re.split(r"[\\/]+", str(path))
        if part
    ]


def build_wav_index(root, max_depth=None):
    """
    Durchsucht einen Ordner (rekursiv) nach WAV-Dateien.

    Rückgabe:
        { dateiname_klein: [voller_pfad, ...] }
    """

    index = {}

    if not root or not os.path.isdir(root):
        return index

    root = os.path.abspath(root)

    root_depth = root.rstrip(os.sep).count(os.sep)

    for directory, subdirs, files in os.walk(root):

        # Versteckte Ordner überspringen
        subdirs[:] = [
            d for d in subdirs
            if not d.startswith(".")
        ]

        if max_depth is not None:

            depth = (
                directory.rstrip(os.sep).count(os.sep)
                - root_depth
            )

            if depth >= max_depth:
                subdirs[:] = []

        for name in files:

            if name.lower().endswith(".wav"):

                index.setdefault(
                    name.lower(),
                    []
                ).append(
                    os.path.join(directory, name)
                )

    return index


def find_in_wav_index(original_path, index):
    """
    Sucht zu einem (nicht vorhandenen) Pfad die passende
    Datei im Index.

    Gibt es mehrere Dateien mit gleichem Namen, gewinnt
    die mit den meisten übereinstimmenden Ordnernamen
    am Pfadende (z. B. .../MOTTE1/20260227/xyz.WAV).
    """

    parts = split_path_parts(original_path)

    if not parts:
        return None

    candidates = index.get(parts[-1].lower())

    if not candidates:
        return None

    if len(candidates) == 1:
        return candidates[0]

    original_lower = [p.lower() for p in parts]

    def score(candidate):

        candidate_parts = [
            p.lower()
            for p in split_path_parts(candidate)
        ]

        count = 0

        for a, b in zip(
            reversed(original_lower),
            reversed(candidate_parts)
        ):

            if a != b:
                break

            count += 1

        return count

    return max(candidates, key=score)


def file_missing(path):

    return bool(path) and not os.path.exists(path)


# ============================================================
# Pandas Table Model
# ============================================================

class PandasModel(QAbstractTableModel):

    def __init__(self, dataframe):
        super().__init__()

        self._dataframe = dataframe

    def rowCount(self, parent=QModelIndex()):

        if parent.isValid():
            return 0

        return len(self._dataframe)

    def columnCount(self, parent=QModelIndex()):

        if parent.isValid():
            return 0

        return len(self._dataframe.columns)

    def data(
        self,
        index,
        role=Qt.DisplayRole
    ):

        if not index.isValid():
            return None

        if role == Qt.DisplayRole:

            value = self._dataframe.iloc[
                index.row(),
                index.column()
            ]

            if pd.isna(value):
                return ""

            return str(value)

        if role == Qt.TextAlignmentRole:

            return (
                Qt.AlignLeft |
                Qt.AlignVCenter
            )

        return None

    def headerData(
        self,
        section,
        orientation,
        role=Qt.DisplayRole
    ):

        if role != Qt.DisplayRole:
            return None

        if orientation == Qt.Horizontal:

            return str(
                self._dataframe.columns[section]
            )

        return str(section + 1)

    def sort(
        self,
        column,
        order
    ):

        if column < 0:
            return

        column_name = (
            self._dataframe.columns[column]
        )

        self.layoutAboutToBeChanged.emit()

        try:

            self._dataframe.sort_values(
                by=column_name,
                ascending=(
                    order == Qt.AscendingOrder
                ),
                inplace=True,
                kind="mergesort",
                na_position="last"
            )

            self._dataframe.reset_index(
                drop=True,
                inplace=True
            )

        except Exception as e:

            print(
                "Sortierfehler:",
                repr(e)
            )

        self.layoutChanged.emit()


# ============================================================
# Tabelle mit Pfeiltastensteuerung
# ============================================================

class BirdNETTableView(QTableView):

    rowActivated = pyqtSignal(int)

    def __init__(self, parent=None):

        super().__init__(parent)

        self.setSelectionBehavior(
            QTableView.SelectRows
        )

        self.setSelectionMode(
            QTableView.SingleSelection
        )

        self.setSortingEnabled(True)

        self.verticalHeader().setVisible(True)

        self.setAlternatingRowColors(True)

        self.setWordWrap(False)

        self.setTextElideMode(
            Qt.ElideMiddle
        )

    def keyPressEvent(self, event):

        if event.key() in (
            Qt.Key_Up,
            Qt.Key_Down
        ):

            current = self.currentIndex()

            if not current.isValid():

                super().keyPressEvent(event)

                return

            row_count = self.model().rowCount()

            if row_count == 0:
                return

            if event.key() == Qt.Key_Up:

                row = max(
                    0,
                    current.row() - 1
                )

            else:

                row = min(
                    row_count - 1,
                    current.row() + 1
                )

            index = self.model().index(
                row,
                0
            )

            self.setCurrentIndex(index)

            self.selectionModel().select(
                index,
                self.selectionModel().ClearAndSelect |
                self.selectionModel().Rows
            )

            self.scrollTo(
                index,
                QTableView.PositionAtCenter
            )

            self.rowActivated.emit(row)

            return

        if event.key() in (
            Qt.Key_Return,
            Qt.Key_Enter
        ):

            current = self.currentIndex()

            if current.isValid():

                self.rowActivated.emit(
                    current.row()
                )

            return

        super().keyPressEvent(event)


# ============================================================
# Native macOS AudioPlayer
# ============================================================

class NativeAudioPlayer:

    def __init__(self):

        self.player = None

        self.start_offset = 0.0

        self.end_offset = 0.0

        self.loop = False

        self.timer = QTimer()

        self.timer.setInterval(50)

        self.timer.timeout.connect(
            self.check_playback
        )

    def play_segment(
        self,
        filename,
        start,
        end,
        loop=False
    ):

        self.stop()

        if not filename:
            return

        if not os.path.exists(filename):

            print(
                "Audio file not found:",
                filename
            )

            return

        try:

            url = NSURL.fileURLWithPath_(
                filename
            )

            result = (
                AVAudioPlayer
                .alloc()
                .initWithContentsOfURL_error_(
                    url,
                    None
                )
            )

            # PyObjC liefert normalerweise:
            #
            # (player, error)
            #

            if isinstance(result, tuple):

                player = result[0]

                error = (
                    result[1]
                    if len(result) > 1
                    else None
                )

            else:

                player = result

                error = None

            if error is not None:

                print(
                    "Audio error:",
                    error
                )

                self.player = None

                return

            if player is None:

                print(
                    "Audio error: "
                    "AVAudioPlayer konnte nicht "
                    "erstellt werden."
                )

                self.player = None

                return

            self.player = player

            self.player.prepareToPlay()

            self.start_offset = max(
                0.0,
                float(start)
            )

            self.end_offset = float(end)

            self.loop = bool(loop)

            # ------------------------------------------------
            # WICHTIG:
            #
            # Bei PyObjC sind duration und currentTime
            # Methoden.
            #
            # Deshalb:
            #
            # duration()
            # currentTime()
            #
            # und nicht:
            #
            # duration
            # currentTime
            # ------------------------------------------------

            try:

                duration = float(
                    self.player.duration()
                )

            except Exception:

                duration = 0.0

            if duration > 0:

                self.end_offset = min(
                    self.end_offset,
                    duration
                )

                self.start_offset = min(
                    self.start_offset,
                    duration
                )

            if self.end_offset <= self.start_offset:

                print(
                    "Audio error: "
                    "Ungültiger Wiedergabebereich."
                )

                self.stop()

                return

            self.player.setCurrentTime_(
                self.start_offset
            )

            success = self.player.play()

            if success is False:

                print(
                    "Audio error: "
                    "AVAudioPlayer.play() "
                    "fehlgeschlagen."
                )

                self.stop()

                return

            self.timer.start()

        except Exception as e:

            print(
                "Audio error:",
                repr(e)
            )

            self.timer.stop()

            self.player = None

    def check_playback(self):

        if self.player is None:

            self.timer.stop()

            return

        try:

            current_time = float(
                self.player.currentTime()
            )

            if current_time >= self.end_offset:

                if self.loop:

                    self.player.setCurrentTime_(
                        self.start_offset
                    )

                    self.player.play()

                else:

                    self.stop()

        except Exception as e:

            print(
                "Playback error:",
                repr(e)
            )

            self.stop()

    def stop(self):

        self.timer.stop()

        if self.player is not None:

            try:

                self.player.stop()

            except Exception:

                pass

        self.player = None


# ============================================================
# Artenauswahl für Diagramm
# ============================================================

class SpeciesSelectionDialog(QDialog):

    def __init__(
        self,
        species,
        parent=None
    ):

        super().__init__(parent)

        self.setWindowTitle(
            "Arten für Diagramm auswählen"
        )

        self.resize(
            420,
            500
        )

        layout = QVBoxLayout(
            self
        )

        info = QLabel(
            "Bitte wähle die Arten aus, "
            "die im Diagramm dargestellt werden:"
        )

        layout.addWidget(info)

        self.list_widget = QListWidget()

        layout.addWidget(
            self.list_widget
        )

        for item_name in species:

            item = QListWidgetItem(
                item_name
            )

            item.setFlags(
                item.flags()
                | Qt.ItemIsUserCheckable
            )

            item.setCheckState(
                Qt.Checked
            )

            self.list_widget.addItem(
                item
            )

        button_layout = QHBoxLayout()

        select_all = QPushButton(
            "Alle"
        )

        select_none = QPushButton(
            "Keine"
        )

        cancel_button = QPushButton(
            "Abbrechen"
        )

        ok_button = QPushButton(
            "Diagramm erstellen"
        )

        select_all.clicked.connect(
            self.select_all
        )

        select_none.clicked.connect(
            self.select_none
        )

        cancel_button.clicked.connect(
            self.reject
        )

        ok_button.clicked.connect(
            self.accept
        )

        button_layout.addWidget(
            select_all
        )

        button_layout.addWidget(
            select_none
        )

        button_layout.addStretch()

        button_layout.addWidget(
            cancel_button
        )

        button_layout.addWidget(
            ok_button
        )

        layout.addLayout(
            button_layout
        )

    def select_all(self):

        for i in range(
            self.list_widget.count()
        ):

            self.list_widget.item(i).setCheckState(
                Qt.Checked
            )

    def select_none(self):

        for i in range(
            self.list_widget.count()
        ):

            self.list_widget.item(i).setCheckState(
                Qt.Unchecked
            )

    def selected_species(self):

        result = []

        for i in range(
            self.list_widget.count()
        ):

            item = self.list_widget.item(i)

            if item.checkState() == Qt.Checked:

                result.append(
                    item.text()
                )

        return result


# ============================================================
# Diagrammfenster
# ============================================================

class BirdNETChartWindow(QMainWindow):

    def __init__(
        self,
        dataframe,
        selected_species,
        parent=None
    ):

        super().__init__(
            parent,
            Qt.Window
        )

        self.setWindowTitle(
            "BirdNET – Rufaktivität"
        )

        self.resize(
            1200,
            750
        )

        self.dataframe = dataframe.copy()

        self.selected_species = (
            selected_species
        )

        self.figure = plt.Figure()

        self.canvas = FigureCanvas(
            self.figure
        )

        self.setCentralWidget(
            self.canvas
        )

        self.canvas.setContextMenuPolicy(
            Qt.CustomContextMenu
        )

        self.canvas.customContextMenuRequested.connect(
            self.show_context_menu
        )

        self.create_chart()

    def create_chart(self):

        self.figure.clear()

        ax = self.figure.add_subplot(
            111
        )

        df = self.dataframe.copy()

        if "Common name" not in df.columns:

            QMessageBox.warning(
                self,
                "Diagramm",
                "Die Spalte 'Common name' "
                "wurde nicht gefunden."
            )

            return

        df = df[
            df["Common name"].isin(
                self.selected_species
            )
        ].copy()

        if df.empty:

            ax.text(
                0.5,
                0.5,
                "Keine Daten für die "
                "ausgewählten Arten.",
                ha="center",
                va="center",
                transform=ax.transAxes
            )

            self.canvas.draw()

            return

        # ----------------------------------------------------
        # Tatsächliche Rufzeit berechnen
        #
        # AudioMoth-Dateiname:
        #     Beginn der WAV-Datei
        #
        # BirdNET:
        #     Start (s) innerhalb der WAV-Datei
        #
        # Daher:
        #
        # Rufzeit =
        # Dateistart + Start (s)
        # ----------------------------------------------------

        file_datetimes = []

        for value in df["File"]:

            dt = extract_audiomoth_datetime(
                value
            )

            file_datetimes.append(
                dt
            )

        df["_file_datetime"] = file_datetimes

        df["_detection_datetime"] = (
            pd.to_datetime(
                df["_file_datetime"],
                errors="coerce"
            )
            + pd.to_timedelta(
                pd.to_numeric(
                    df["Start (s)"],
                    errors="coerce"
                ),
                unit="s"
            )
        )

        df = df[
            df["_detection_datetime"].notna()
        ].copy()

        if df.empty:

            ax.text(
                0.5,
                0.5,
                "Keine gültigen Zeitangaben "
                "gefunden.",
                ha="center",
                va="center",
                transform=ax.transAxes
            )

            self.canvas.draw()

            return

        species = self.selected_species

        y_positions = {
            name: i
            for i, name in enumerate(species)
        }

        for name in species:

            species_df = df[
                df["Common name"] == name
            ]

            if species_df.empty:
                continue

            y = y_positions[name]

            ax.scatter(
                species_df["_detection_datetime"],
                [y] * len(species_df),
                s=28,
                alpha=0.75,
                label=name
            )

        ax.set_yticks(
            list(y_positions.values())
        )

        ax.set_yticklabels(
            species
        )

        ax.set_xlabel(
            "Datum und Uhrzeit des Rufs"
        )

        ax.set_ylabel(
            "Art"
        )

        ax.set_title(
            "BirdNET – Rufaktivität"
        )

        ax.grid(
            True,
            axis="x",
            alpha=0.3
        )

        # ----------------------------------------------------
        # X-Achse Datum/Uhrzeit
        # ----------------------------------------------------

        locator = mdates.AutoDateLocator()

        formatter = mdates.ConciseDateFormatter(
            locator
        )

        ax.xaxis.set_major_locator(
            locator
        )

        ax.xaxis.set_major_formatter(
            formatter
        )

        self.figure.autofmt_xdate(
            rotation=45
        )

        self.figure.tight_layout()

        self.canvas.draw()

    def show_context_menu(
        self,
        position
    ):

        menu = QMenu(
            self
        )

        save_action = menu.addAction(
            "Als PNG speichern …"
        )

        menu.addSeparator()

        close_action = menu.addAction(
            "Fenster schließen"
        )

        action = menu.exec_(
            self.canvas.mapToGlobal(
                position
            )
        )

        if action == save_action:

            self.save_png()

        elif action == close_action:

            self.close()

    def save_png(self):

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Diagramm als PNG speichern",
            "birdnet_rufaktivitaet.png",
            "PNG-Dateien (*.png)"
        )

        if not filename:
            return

        try:

            self.figure.savefig(
                filename,
                dpi=300,
                bbox_inches="tight"
            )

            QMessageBox.information(
                self,
                "Gespeichert",
                "Das Diagramm wurde gespeichert:\n\n"
                + filename
            )

        except Exception as e:

            QMessageBox.critical(
                self,
                "Fehler",
                "Das Diagramm konnte nicht "
                "gespeichert werden:\n\n"
                + str(e)
            )


# ============================================================
# Hauptfenster
# ============================================================

class BirdNETPlayer(QMainWindow):

    def __init__(self):

        super().__init__()

        self.setWindowTitle(
            "BirdNET CSV Player"
        )

        self.resize(
            1500,
            850
        )

        self.df = pd.DataFrame()

        self.csv_path = None

        self.current_file_path = None

        self.chart_window = None

        self.audio = NativeAudioPlayer()

        self.settings = QSettings(
            "birdnet_qt_player",
            "BirdNETPlayer"
        )

        self.init_ui()

    # --------------------------------------------------------
    # UI
    # --------------------------------------------------------

    def init_ui(self):

        central = QWidget()

        self.setCentralWidget(
            central
        )

        main_layout = QVBoxLayout(
            central
        )

        # ----------------------------------------------------
        # Obere Zeile
        # ----------------------------------------------------

        top_layout = QHBoxLayout()

        open_button = QPushButton(
            "CSV öffnen …"
        )

        open_button.clicked.connect(
            self.open_csv
        )

        top_layout.addWidget(
            open_button
        )

        wav_folder_button = QPushButton(
            "WAV-Ordner …"
        )

        wav_folder_button.setToolTip(
            "Ordner mit den WAV-Dateien wählen, "
            "falls diese nicht am Originalort liegen"
        )

        wav_folder_button.clicked.connect(
            self.choose_wav_folder
        )

        top_layout.addWidget(
            wav_folder_button
        )

        top_layout.addWidget(
            QLabel("Common name:")
        )

        self.filter_edit = QLineEdit()

        self.filter_edit.setPlaceholderText(
            "Art filtern …"
        )

        self.filter_edit.textChanged.connect(
            self.filter_changed
        )

        top_layout.addWidget(
            self.filter_edit
        )

        chart_button = QPushButton(
            "📊 Diagramm"
        )

        chart_button.clicked.connect(
            self.create_chart
        )

        top_layout.addWidget(
            chart_button
        )

        top_layout.addStretch()

        main_layout.addLayout(
            top_layout
        )

        # ----------------------------------------------------
        # Tabelle
        # ----------------------------------------------------

        self.table = BirdNETTableView()

        self.table.rowActivated.connect(
            self.play_proxy_row
        )

        self.table.clicked.connect(
            self.table_clicked
        )

        main_layout.addWidget(
            self.table
        )

        # ----------------------------------------------------
        # Audio-Steuerung
        # ----------------------------------------------------

        audio_layout = QHBoxLayout()

        play_button = QPushButton(
            "▶ Abspielen"
        )

        play_button.clicked.connect(
            self.play_current
        )

        stop_button = QPushButton(
            "■ Stop"
        )

        stop_button.clicked.connect(
            self.stop_audio
        )

        self.loop_checkbox = QCheckBox(
            "Playback Loop"
        )

        audio_layout.addWidget(
            play_button
        )

        audio_layout.addWidget(
            stop_button
        )

        audio_layout.addWidget(
            self.loop_checkbox
        )

        audio_layout.addStretch()

        main_layout.addLayout(
            audio_layout
        )

        # ----------------------------------------------------
        # Aktuelle Datei
        # ----------------------------------------------------

        file_title = QLabel(
            "Aktuelle WAV-Datei:"
        )

        main_layout.addWidget(
            file_title
        )

        self.current_file_label = QLabel(
            "—"
        )

        self.current_file_label.setTextInteractionFlags(
            Qt.TextBrowserInteraction
        )

        self.current_file_label.setOpenExternalLinks(
            False
        )

        self.current_file_label.linkActivated.connect(
            self.file_link_clicked
        )

        self.current_file_label.setToolTip(
            "Klicken, um die Datei im Finder anzuzeigen"
        )

        main_layout.addWidget(
            self.current_file_label
        )

        # ----------------------------------------------------
        # Status
        # ----------------------------------------------------

        self.status_label = QLabel(
            "Keine Datei geladen."
        )

        main_layout.addWidget(
            self.status_label
        )

    # --------------------------------------------------------
    # CSV öffnen
    # --------------------------------------------------------

    def open_csv(self):

        filename, _ = QFileDialog.getOpenFileName(
            self,
            "BirdNET CSV öffnen",
            "",
            "CSV-Dateien (*.csv);;Alle Dateien (*)"
        )

        if not filename:
            return

        try:

            df = pd.read_csv(
                filename
            )

        except Exception as e:

            QMessageBox.critical(
                self,
                "Fehler beim Öffnen",
                "Die CSV-Datei konnte nicht "
                "geöffnet werden:\n\n"
                + str(e)
            )

            return

        required_columns = [
            "Start (s)",
            "End (s)",
            "Scientific name",
            "Common name",
            "Confidence",
            "File"
        ]

        missing = [
            column
            for column in required_columns
            if column not in df.columns
        ]

        if missing:

            QMessageBox.critical(
                self,
                "Fehlende Spalten",
                "Folgende Spalten fehlen:\n\n"
                + "\n".join(missing)
            )

            return

        # ----------------------------------------------------
        # Relative Dateipfade auflösen
        # ----------------------------------------------------

        csv_directory = os.path.dirname(
            os.path.abspath(filename)
        )

        resolved_files = []

        for file_value in df["File"]:

            if pd.isna(file_value):

                resolved_files.append("")

                continue

            file_value = str(
                file_value
            )

            if os.path.isabs(file_value):

                resolved_files.append(
                    file_value
                )

            else:

                resolved_files.append(
                    os.path.normpath(
                        os.path.join(
                            csv_directory,
                            file_value
                        )
                    )
                )

        df["File"] = resolved_files

        # ----------------------------------------------------
        # Fehlende WAV-Dateien suchen
        # ----------------------------------------------------

        self.relocate_missing_wavs(
            df,
            csv_directory,
            ask=True
        )

        # ----------------------------------------------------
        # AudioMoth-Dateizeit
        # ----------------------------------------------------

        file_datetimes = []

        for file in df["File"]:

            dt = extract_audiomoth_datetime(
                file
            )

            if dt is not None:

                file_datetimes.append(
                    dt.strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                )

            else:

                file_datetimes.append(
                    ""
                )

        df["File datetime"] = (
            file_datetimes
        )

        # ----------------------------------------------------
        # Numerische Spalten absichern
        # ----------------------------------------------------

        df["Start (s)"] = pd.to_numeric(
            df["Start (s)"],
            errors="coerce"
        )

        df["End (s)"] = pd.to_numeric(
            df["End (s)"],
            errors="coerce"
        )

        df["Confidence"] = pd.to_numeric(
            df["Confidence"],
            errors="coerce"
        )

        # ----------------------------------------------------
        # Spaltenreihenfolge
        # ----------------------------------------------------

        columns = [
            "Start (s)",
            "End (s)",
            "Scientific name",
            "Common name",
            "Confidence",
            "File",
            "File datetime"
        ]

        df = df[
            [
                column
                for column in columns
                if column in df.columns
            ]
        ].copy()

        self.df = df

        self.csv_path = filename

        self.load_table()

        missing_count = self.count_missing_files(df)

        status = f"{len(df)} Erkennungen geladen."

        if missing_count:

            status += (
                f" {missing_count} Erkennungen ohne "
                "auffindbare WAV-Datei "
                "(„WAV-Ordner …“ wählen)."
            )

        self.status_label.setText(
            status
        )

    # --------------------------------------------------------
    # WAV-Dateien suchen / neu zuordnen
    # --------------------------------------------------------

    def count_missing_files(self, df):

        if df is None or df.empty or "File" not in df.columns:
            return 0

        return int(
            df["File"].map(file_missing).sum()
        )

    def apply_wav_index(self, df, index):
        """
        Ersetzt fehlende Pfade in df["File"] durch Treffer
        aus dem Index. Gibt die Anzahl der zugeordneten
        Erkennungen zurück.
        """

        if not index:
            return 0

        file_column = df.columns.get_loc("File")

        cache = {}

        found = 0

        for i, path in enumerate(df["File"]):

            if not file_missing(path):
                continue

            if path not in cache:

                cache[path] = find_in_wav_index(
                    path,
                    index
                )

            new_path = cache[path]

            if new_path:

                df.iat[i, file_column] = new_path

                found += 1

        return found

    def relocate_missing_wavs(
        self,
        df,
        csv_directory=None,
        ask=True
    ):
        """
        Prüft, ob die WAV-Dateien existieren. Fehlende
        Dateien werden zuerst automatisch (CSV-Ordner,
        zuletzt gewählter WAV-Ordner) gesucht. Danach wird
        optional nach dem Speicherort gefragt.
        """

        if df is None or df.empty:
            return

        if not self.count_missing_files(df):
            return

        # ----------------------------------------------------
        # Automatische Suche
        # ----------------------------------------------------

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:

            if csv_directory:

                self.apply_wav_index(
                    df,
                    build_wav_index(
                        csv_directory,
                        max_depth=3
                    )
                )

            last_folder = self.settings.value(
                "last_wav_folder",
                "",
                type=str
            )

            if (
                last_folder
                and self.count_missing_files(df)
            ):

                self.apply_wav_index(
                    df,
                    build_wav_index(last_folder)
                )

        finally:

            QApplication.restoreOverrideCursor()

        # ----------------------------------------------------
        # Nachfragen
        # ----------------------------------------------------

        while ask:

            missing = self.count_missing_files(df)

            if not missing:
                return

            unique_missing = df.loc[
                df["File"].map(file_missing),
                "File"
            ].nunique()

            answer = QMessageBox.question(
                self,
                "WAV-Dateien nicht gefunden",
                f"{unique_missing} WAV-Datei(en) "
                f"({missing} Erkennungen) wurden am "
                "angegebenen Speicherort nicht gefunden."
                "\n\nMöchtest du den Ordner wählen, in dem "
                "die WAV-Dateien liegen?\n\n"
                "Unterordner werden mit durchsucht.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes
            )

            if answer != QMessageBox.Yes:
                return

            if self.search_wav_folder(df, csv_directory) is None:
                return

    def search_wav_folder(self, df, start_directory=None):
        """
        Fragt nach einem Ordner und ordnet fehlende
        WAV-Dateien neu zu. Gibt die Anzahl der Treffer
        zurück oder None bei Abbruch.
        """

        start = self.settings.value(
            "last_wav_folder",
            "",
            type=str
        ) or start_directory or ""

        folder = QFileDialog.getExistingDirectory(
            self,
            "Ordner mit den WAV-Dateien wählen",
            start
        )

        if not folder:
            return None

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:

            found = self.apply_wav_index(
                df,
                build_wav_index(folder)
            )

        finally:

            QApplication.restoreOverrideCursor()

        if found:

            self.settings.setValue(
                "last_wav_folder",
                folder
            )

        else:

            QMessageBox.information(
                self,
                "Keine Treffer",
                "Im gewählten Ordner wurden keine "
                "passenden WAV-Dateien gefunden:\n\n"
                + folder
            )

        return found

    def choose_wav_folder(self):

        if self.df.empty:

            QMessageBox.information(
                self,
                "WAV-Ordner",
                "Bitte zuerst eine CSV-Datei öffnen."
            )

            return

        if not self.count_missing_files(self.df):

            QMessageBox.information(
                self,
                "WAV-Ordner",
                "Alle WAV-Dateien wurden bereits gefunden."
            )

            return

        csv_directory = (
            os.path.dirname(os.path.abspath(self.csv_path))
            if self.csv_path
            else None
        )

        found = self.search_wav_folder(
            self.df,
            csv_directory
        )

        if found is None:
            return

        self.refresh_file_column()

        missing = self.count_missing_files(self.df)

        self.status_label.setText(
            f"{found} Erkennungen neu zugeordnet. "
            f"Noch ohne WAV-Datei: {missing}."
        )

    def refresh_file_column(self):

        model = getattr(self, "table_model", None)

        if model is None or self.df.empty:
            return

        column = self.df.columns.get_loc("File")

        model.dataChanged.emit(
            model.index(0, column),
            model.index(model.rowCount() - 1, column)
        )

    # --------------------------------------------------------
    # Tabelle laden
    # --------------------------------------------------------

    def load_table(self):

        model = PandasModel(
            self.df
        )

        self.table_model = model

        self.proxy_model = (
            QSortFilterProxyModel(
                self
            )
        )

        self.proxy_model.setSourceModel(
            model
        )

        self.proxy_model.setFilterCaseSensitivity(
            Qt.CaseInsensitive
        )

        self.proxy_model.setFilterKeyColumn(
            self.df.columns.get_loc(
                "Common name"
            )
        )

        self.table.setModel(
            self.proxy_model
        )

        # Spaltenbreiten

        self.table.resizeColumnsToContents()

        # File-Spalte begrenzen

        try:

            file_column = self.df.columns.get_loc(
                "File"
            )

            self.table.setColumnWidth(
                file_column,
                450
            )

        except Exception:
            pass

        # Common name etwas breiter

        try:

            common_column = self.df.columns.get_loc(
                "Common name"
            )

            self.table.setColumnWidth(
                common_column,
                180
            )

        except Exception:
            pass

    # --------------------------------------------------------
    # Filter
    # --------------------------------------------------------

    def filter_changed(self, text):

        if not hasattr(
            self,
            "proxy_model"
        ):

            return

        self.proxy_model.setFilterFixedString(
            text
        )

    # --------------------------------------------------------
    # Tabellenklick
    # --------------------------------------------------------

    def table_clicked(
        self,
        index
    ):

        if not index.isValid():
            return

        self.play_proxy_row(
            index.row()
        )

    # --------------------------------------------------------
    # Proxy-Zeile abspielen
    # --------------------------------------------------------

    def play_proxy_row(
        self,
        proxy_row
    ):

        if not hasattr(
            self,
            "proxy_model"
        ):

            return

        proxy_index = (
            self.proxy_model.index(
                proxy_row,
                0
            )
        )

        if not proxy_index.isValid():
            return

        source_index = (
            self.proxy_model.mapToSource(
                proxy_index
            )
        )

        if not source_index.isValid():
            return

        self.play_dataframe_row(
            source_index.row()
        )

    # --------------------------------------------------------
    # Aktuelle Zeile
    # --------------------------------------------------------

    def play_current(self):

        current = self.table.currentIndex()

        if not current.isValid():

            QMessageBox.information(
                self,
                "Keine Auswahl",
                "Bitte zuerst eine Zeile auswählen."
            )

            return

        self.play_proxy_row(
            current.row()
        )

    # --------------------------------------------------------
    # DataFrame-Zeile abspielen
    # --------------------------------------------------------

    def play_dataframe_row(
        self,
        row
    ):

        if self.df.empty:
            return

        if row < 0 or row >= len(self.df):
            return

        data = self.df.iloc[row]

        filename = str(
            data["File"]
        )

        try:

            start = float(
                data["Start (s)"]
            )

            end = float(
                data["End (s)"]
            )

        except Exception:

            QMessageBox.warning(
                self,
                "Fehler",
                "Start- oder Endzeit "
                "ist ungültig."
            )

            return

        # ----------------------------------------------------
        # WAV-Datei fehlt -> nach Speicherort fragen
        # ----------------------------------------------------

        if file_missing(filename):

            answer = QMessageBox.question(
                self,
                "WAV-Datei nicht gefunden",
                "Die WAV-Datei wurde nicht gefunden:\n\n"
                + filename
                + "\n\nMöchtest du den Ordner wählen, "
                "in dem die WAV-Dateien liegen?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes
            )

            if answer == QMessageBox.Yes:

                self.choose_wav_folder()

                filename = str(
                    self.df.iloc[row]["File"]
                )

        # ----------------------------------------------------
        # Eine Sekunde vor dem BirdNET-Segment starten
        # ----------------------------------------------------

        playback_start = max(
            0.0,
            start - 1.0
        )

        # ----------------------------------------------------
        # Anzeige der Datei
        # ----------------------------------------------------

        self.current_file_path = (
            filename
        )

        safe_filename = html.escape(
            filename,
            quote=True
        )

        self.current_file_label.setText(
            '<a href="file">'
            + safe_filename
            + '</a>'
        )

        # ----------------------------------------------------
        # Art
        # ----------------------------------------------------

        species = str(
            data["Common name"]
        )

        scientific = str(
            data["Scientific name"]
        )

        confidence = data[
            "Confidence"
        ]

        # ----------------------------------------------------
        # AudioMoth-Dateistart
        # ----------------------------------------------------

        file_dt = extract_audiomoth_datetime(
            filename
        )

        if file_dt is not None:

            file_time_text = (
                file_dt.strftime(
                    "%d.%m.%Y %H:%M:%S"
                )
            )

        else:

            file_time_text = (
                "Zeit nicht aus "
                "Dateinamen lesbar"
            )

        # ----------------------------------------------------
        # Tatsächliche Rufzeit
        # ----------------------------------------------------

        if file_dt is not None:

            try:

                detection_dt = (
                    file_dt
                    + pd.to_timedelta(
                        start,
                        unit="s"
                    ).to_pytimedelta()
                )

                detection_time_text = (
                    detection_dt.strftime(
                        "%d.%m.%Y %H:%M:%S"
                    )
                    + f".{int(detection_dt.microsecond / 100000):01d}"
                )

            except Exception:

                detection_time_text = (
                    "nicht berechenbar"
                )

        else:

            detection_time_text = (
                "nicht berechenbar"
            )

        # ----------------------------------------------------
        # Status
        # ----------------------------------------------------

        self.status_label.setText(
            f"{species} "
            f"({scientific}) | "
            f"Confidence: {confidence} | "
            f"Datei: {file_time_text} | "
            f"Ruf: {detection_time_text}"
        )

        # ----------------------------------------------------
        # Audio
        # ----------------------------------------------------

        self.audio.play_segment(
            filename,
            playback_start,
            end,
            self.loop_checkbox.isChecked()
        )

    # --------------------------------------------------------
    # Audio stoppen
    # --------------------------------------------------------

    def stop_audio(self):

        self.audio.stop()

    # --------------------------------------------------------
    # Finder-Link
    # --------------------------------------------------------

    def file_link_clicked(
        self,
        link
    ):

        if not self.current_file_path:
            return

        self.open_file_in_finder(
            self.current_file_path
        )

    def open_file_in_finder(
        self,
        filename
    ):

        if not filename:
            return

        if not os.path.exists(filename):

            QMessageBox.warning(
                self,
                "Datei nicht gefunden",
                "Die Datei existiert nicht mehr:\n\n"
                + filename
            )

            return

        try:

            subprocess.Popen(
                [
                    "open",
                    "-R",
                    filename
                ]
            )

        except Exception as e:

            QMessageBox.warning(
                self,
                "Finder konnte nicht geöffnet werden",
                str(e)
            )

    # --------------------------------------------------------
    # Diagramm erstellen
    # --------------------------------------------------------

    def create_chart(self):

        if self.df.empty:

            QMessageBox.information(
                self,
                "Diagramm",
                "Bitte zuerst eine CSV-Datei öffnen."
            )

            return

        species = sorted(
            self.df[
                "Common name"
            ]
            .dropna()
            .astype(str)
            .unique()
            .tolist()
        )

        if not species:

            QMessageBox.information(
                self,
                "Diagramm",
                "Keine Arten gefunden."
            )

            return

        dialog = SpeciesSelectionDialog(
            species,
            self
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        selected_species = (
            dialog.selected_species()
        )

        if not selected_species:

            QMessageBox.information(
                self,
                "Diagramm",
                "Bitte mindestens eine Art auswählen."
            )

            return

        # ----------------------------------------------------
        # Vorhandenes Diagramm schließen
        # ----------------------------------------------------

        if self.chart_window is not None:

            try:

                self.chart_window.close()

            except Exception:
                pass

            self.chart_window = None

        # ----------------------------------------------------
        # Neues Diagramm
        # ----------------------------------------------------

        self.chart_window = (
            BirdNETChartWindow(
                self.df,
                selected_species,
                self
            )
        )

        self.chart_window.setAttribute(
            Qt.WA_DeleteOnClose,
            True
        )

        self.chart_window.destroyed.connect(
            self.chart_window_destroyed
        )

        self.chart_window.show()

        self.chart_window.raise_()

        self.chart_window.activateWindow()

    def chart_window_destroyed(
        self
    ):

        self.chart_window = None

    # --------------------------------------------------------
    # Beim Schließen Audio stoppen
    # --------------------------------------------------------

    def closeEvent(
        self,
        event
    ):

        self.audio.stop()

        if self.chart_window is not None:

            try:

                self.chart_window.close()

            except Exception:
                pass

        event.accept()


# ============================================================
# main
# ============================================================

def main():

    app = QApplication(
        sys.argv
    )

    window = BirdNETPlayer()

    window.show()

    sys.exit(
        app.exec_()
    )


if __name__ == "__main__":

    main()