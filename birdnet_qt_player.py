import sys
import os
import re
import html
import math
import subprocess
from datetime import datetime, timedelta

import pandas as pd

from PyQt5.QtCore import (
    Qt,
    QAbstractTableModel,
    QItemSelectionModel,
    QModelIndex,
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
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from Foundation import NSURL
from AVFoundation import AVAudioPlayer

import matplotlib
matplotlib.use("Qt5Agg")

import matplotlib.dates as mdates
from matplotlib.figure import Figure
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas


REQUIRED_COLUMNS = [
    "Start (s)",
    "End (s)",
    "Scientific name",
    "Common name",
    "Confidence",
    "File",
]

NUMERIC_COLUMNS = ["Start (s)", "End (s)", "Confidence"]

# Spaltenreihenfolge in der Tabelle
DISPLAY_COLUMNS = REQUIRED_COLUMNS + ["File datetime"]

# Sekunden, die vor dem BirdNET-Segment mit abgespielt werden
PRE_ROLL_SECONDS = 1.0

# Rolle für typgerechtes Sortieren (Zahlen numerisch statt als Text)
SORT_ROLE = Qt.UserRole


# ============================================================
# AudioMoth-Zeit aus Dateinamen lesen
# ============================================================

# Beispiel: 24E1440163FA459B_20260302_052900.WAV -> 02.03.2026 05:29:00
# Die Zeit im AudioMoth-Dateinamen bezeichnet den Beginn der WAV-Datei.
AUDIOMOTH_PATTERN = r"_(\d{8})_(\d{6})\.wav$"
AUDIOMOTH_REGEX = re.compile(AUDIOMOTH_PATTERN, re.IGNORECASE)


def extract_audiomoth_datetime(filename):
    """Startzeit einer AudioMoth-WAV-Datei aus dem Dateinamen (oder None)."""

    if not filename:
        return None

    match = AUDIOMOTH_REGEX.search(os.path.basename(str(filename)))

    if not match:
        return None

    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def extract_audiomoth_datetimes(files):
    """Vektorisierte Variante für eine ganze Spalte -> datetime64-Series (NaT bei Fehlern)."""

    parts = files.astype(str).str.extract(AUDIOMOTH_REGEX)

    return pd.to_datetime(
        parts[0] + parts[1],
        format="%Y%m%d%H%M%S",
        errors="coerce",
    )


def is_missing(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


# ============================================================
# Pandas Table Model
# ============================================================

class PandasModel(QAbstractTableModel):
    """
    Schlankes, schreibgeschütztes Modell.

    Die Werte werden einmalig spaltenweise als Python-Listen abgelegt,
    statt bei jedem Zeichnen einer Zelle DataFrame.iloc aufzurufen.
    Sortiert wird über den QSortFilterProxyModel mit SORT_ROLE.
    """

    def __init__(self, dataframe, parent=None):
        super().__init__(parent)

        self._headers = [str(c) for c in dataframe.columns]
        self._columns = [dataframe[c].tolist() for c in dataframe.columns]
        self._row_count = len(dataframe)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._row_count

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        if role == Qt.DisplayRole:
            value = self._columns[index.column()][index.row()]
            return "" if is_missing(value) else str(value)

        if role == SORT_ROLE:
            value = self._columns[index.column()][index.row()]
            # None landet beim Sortieren immer am Ende
            return None if is_missing(value) else value

        if role == Qt.TextAlignmentRole:
            return Qt.AlignLeft | Qt.AlignVCenter

        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if role != Qt.DisplayRole:
            return None

        if orientation == Qt.Horizontal:
            return self._headers[section]

        return str(section + 1)


# ============================================================
# Tabelle mit Pfeiltastensteuerung
# ============================================================

class BirdNETTableView(QTableView):

    rowActivated = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setSelectionBehavior(QTableView.SelectRows)
        self.setSelectionMode(QTableView.SingleSelection)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(True)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)

    def keyPressEvent(self, event):

        key = event.key()
        model = self.model()

        if key in (Qt.Key_Up, Qt.Key_Down):

            current = self.currentIndex()

            if model is None or not current.isValid():
                super().keyPressEvent(event)
                return

            row_count = model.rowCount()

            if row_count == 0:
                return

            step = -1 if key == Qt.Key_Up else 1
            row = min(max(current.row() + step, 0), row_count - 1)

            if row == current.row():
                return

            index = model.index(row, 0)

            self.selectionModel().setCurrentIndex(
                index,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
            )
            self.scrollTo(index, QTableView.PositionAtCenter)
            self.rowActivated.emit(row)
            return

        if key in (Qt.Key_Return, Qt.Key_Enter):

            current = self.currentIndex()

            if current.isValid():
                self.rowActivated.emit(current.row())

            return

        super().keyPressEvent(event)


# ============================================================
# Native macOS AudioPlayer
# ============================================================

class NativeAudioPlayer:
    """
    Spielt einen Ausschnitt einer Audiodatei mit AVAudioPlayer ab.

    Der Player wird pro Datei zwischengespeichert: Liegen mehrere
    Erkennungen in derselben WAV-Datei, wird sie nicht jedes Mal
    neu geladen.

    Hinweis: Bei PyObjC sind duration und currentTime Methoden,
    also duration() / currentTime() statt duration / currentTime.
    """

    def __init__(self):

        self.player = None
        self.filename = None
        self.duration = 0.0

        self.start_offset = 0.0
        self.end_offset = 0.0
        self.loop = False

        self.timer = QTimer()
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.check_playback)

    def _load(self, filename):
        """Lädt die Datei, falls sie nicht bereits geladen ist."""

        if self.player is not None and self.filename == filename:
            return True

        self.release()

        if not os.path.exists(filename):
            print("Audio file not found:", filename)
            return False

        url = NSURL.fileURLWithPath_(filename)
        result = AVAudioPlayer.alloc().initWithContentsOfURL_error_(url, None)

        # PyObjC liefert normalerweise (player, error)
        if isinstance(result, tuple):
            player = result[0]
            error = result[1] if len(result) > 1 else None
        else:
            player, error = result, None

        if error is not None or player is None:
            print("Audio error:", error or "AVAudioPlayer konnte nicht erstellt werden.")
            return False

        player.prepareToPlay()

        try:
            duration = float(player.duration())
        except Exception:
            duration = 0.0

        self.player = player
        self.filename = filename
        self.duration = duration

        return True

    def play_segment(self, filename, start, end, loop=False):

        self.stop()

        if not filename:
            return

        try:

            if not self._load(filename):
                return

            start = max(0.0, float(start))
            end = float(end)

            if self.duration > 0:
                start = min(start, self.duration)
                end = min(end, self.duration)

            if end <= start:
                print("Audio error: Ungültiger Wiedergabebereich.")
                return

            self.start_offset = start
            self.end_offset = end
            self.loop = bool(loop)

            self.player.setCurrentTime_(start)

            if self.player.play() is False:
                print("Audio error: AVAudioPlayer.play() fehlgeschlagen.")
                return

            self.timer.start()

        except Exception as e:
            print("Audio error:", repr(e))
            self.release()

    def check_playback(self):

        if self.player is None:
            self.timer.stop()
            return

        try:

            # Segmentende erreicht – oder der Player hat am Dateiende
            # selbst gestoppt (dann springt currentTime auf 0 zurück).
            finished = (
                not self.player.isPlaying()
                or float(self.player.currentTime()) >= self.end_offset
            )

            if not finished:
                return

            if self.loop:
                self.player.setCurrentTime_(self.start_offset)
                self.player.play()
            else:
                self.stop()

        except Exception as e:
            print("Playback error:", repr(e))
            self.release()

    def stop(self):
        """Stoppt die Wiedergabe, behält die Datei aber geladen."""

        self.timer.stop()

        if self.player is not None:
            try:
                self.player.pause()
            except Exception:
                pass

    def release(self):
        """Stoppt die Wiedergabe und gibt den Player frei."""

        self.timer.stop()

        if self.player is not None:
            try:
                self.player.stop()
            except Exception:
                pass

        self.player = None
        self.filename = None
        self.duration = 0.0


# ============================================================
# Artenauswahl für Diagramm
# ============================================================

class SpeciesSelectionDialog(QDialog):

    def __init__(self, species, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Arten für Diagramm auswählen")
        self.resize(420, 500)

        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(
            "Bitte wähle die Arten aus, die im Diagramm dargestellt werden:"
        ))

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        for name in species:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.list_widget.addItem(item)

        select_all = QPushButton("Alle")
        select_none = QPushButton("Keine")
        cancel_button = QPushButton("Abbrechen")
        ok_button = QPushButton("Diagramm erstellen")
        ok_button.setDefault(True)

        select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)

        button_layout = QHBoxLayout()
        button_layout.addWidget(select_all)
        button_layout.addWidget(select_none)
        button_layout.addStretch()
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(ok_button)

        layout.addLayout(button_layout)

    def _items(self):
        return (self.list_widget.item(i) for i in range(self.list_widget.count()))

    def _set_all(self, state):
        for item in self._items():
            item.setCheckState(state)

    def selected_species(self):
        return [
            item.text()
            for item in self._items()
            if item.checkState() == Qt.Checked
        ]


# ============================================================
# Diagrammfenster
# ============================================================

class BirdNETChartWindow(QMainWindow):

    def __init__(self, dataframe, selected_species, parent=None):
        super().__init__(parent, Qt.Window)

        self.setWindowTitle("BirdNET – Rufaktivität")
        self.resize(1200, 750)

        self.selected_species = list(selected_species)

        # Nur die benötigten Spalten und Zeilen übernehmen
        self.dataframe = dataframe.loc[
            dataframe["Common name"].isin(self.selected_species),
            ["Common name", "Start (s)", "File datetime"],
        ]

        self.figure = Figure()
        self.canvas = FigureCanvas(self.figure)
        self.setCentralWidget(self.canvas)

        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)

        self.create_chart()

    def _show_message(self, ax, text):
        ax.text(0.5, 0.5, text, ha="center", va="center", transform=ax.transAxes)
        self.canvas.draw()

    def create_chart(self):

        self.figure.clear()
        ax = self.figure.add_subplot(111)

        df = self.dataframe

        if df.empty:
            self._show_message(ax, "Keine Daten für die ausgewählten Arten.")
            return

        # ----------------------------------------------------
        # Tatsächliche Rufzeit:
        #     Dateistart (AudioMoth-Dateiname) + Start (s) (BirdNET)
        # ----------------------------------------------------

        detection_times = (
            pd.to_datetime(df["File datetime"], errors="coerce")
            + pd.to_timedelta(df["Start (s)"], unit="s")
        )

        valid = detection_times.notna()
        names = df.loc[valid, "Common name"]
        detection_times = detection_times[valid]

        if detection_times.empty:
            self._show_message(ax, "Keine gültigen Zeitangaben gefunden.")
            return

        species = self.selected_species
        groups = detection_times.groupby(names)

        for y, name in enumerate(species):

            if name not in groups.groups:
                continue

            times = groups.get_group(name)
            ax.scatter(times, [y] * len(times), s=28, alpha=0.75, label=name)

        ax.set_yticks(range(len(species)))
        ax.set_yticklabels(species)

        ax.set_xlabel("Datum und Uhrzeit des Rufs")
        ax.set_ylabel("Art")
        ax.set_title("BirdNET – Rufaktivität")
        ax.grid(True, axis="x", alpha=0.3)

        # X-Achse Datum/Uhrzeit
        locator = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))

        self.figure.autofmt_xdate(rotation=45)
        self.figure.tight_layout()
        self.canvas.draw()

    def show_context_menu(self, position):

        menu = QMenu(self)
        save_action = menu.addAction("Als PNG speichern …")
        menu.addSeparator()
        close_action = menu.addAction("Fenster schließen")

        action = menu.exec_(self.canvas.mapToGlobal(position))

        if action == save_action:
            self.save_png()
        elif action == close_action:
            self.close()

    def save_png(self):

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Diagramm als PNG speichern",
            "birdnet_rufaktivitaet.png",
            "PNG-Dateien (*.png)",
        )

        if not filename:
            return

        try:
            self.figure.savefig(filename, dpi=300, bbox_inches="tight")
        except Exception as e:
            QMessageBox.critical(
                self,
                "Fehler",
                "Das Diagramm konnte nicht gespeichert werden:\n\n" + str(e),
            )
            return

        QMessageBox.information(
            self,
            "Gespeichert",
            "Das Diagramm wurde gespeichert:\n\n" + filename,
        )


# ============================================================
# Hauptfenster
# ============================================================

class BirdNETPlayer(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("BirdNET CSV Player")
        self.resize(1500, 850)

        self.df = pd.DataFrame()
        self.csv_path = None
        self.current_file_path = None
        self.chart_window = None

        self.audio = NativeAudioPlayer()

        self.proxy_model = QSortFilterProxyModel(self)
        self.proxy_model.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy_model.setSortRole(SORT_ROLE)

        self.init_ui()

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
        open_button.clicked.connect(self.open_csv)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Art filtern …")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy_model.setFilterFixedString)

        chart_button = QPushButton("📊 Diagramm")
        chart_button.clicked.connect(self.create_chart)

        top_layout.addWidget(open_button)
        top_layout.addWidget(QLabel("Common name:"))
        top_layout.addWidget(self.filter_edit)
        top_layout.addWidget(chart_button)
        top_layout.addStretch()
        main_layout.addLayout(top_layout)

        # Tabelle
        self.table = BirdNETTableView()
        self.table.setModel(self.proxy_model)
        self.table.rowActivated.connect(self.play_proxy_row)
        self.table.clicked.connect(lambda index: self.play_proxy_row(index.row()))
        main_layout.addWidget(self.table)

        # Audio-Steuerung
        audio_layout = QHBoxLayout()

        play_button = QPushButton("▶ Abspielen")
        play_button.clicked.connect(self.play_current)

        stop_button = QPushButton("■ Stop")
        stop_button.clicked.connect(self.audio.stop)

        self.loop_checkbox = QCheckBox("Playback Loop")

        audio_layout.addWidget(play_button)
        audio_layout.addWidget(stop_button)
        audio_layout.addWidget(self.loop_checkbox)
        audio_layout.addStretch()
        main_layout.addLayout(audio_layout)

        # Aktuelle Datei
        main_layout.addWidget(QLabel("Aktuelle WAV-Datei:"))

        self.current_file_label = QLabel("—")
        self.current_file_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.current_file_label.setOpenExternalLinks(False)
        self.current_file_label.linkActivated.connect(self.file_link_clicked)
        self.current_file_label.setToolTip("Klicken, um die Datei im Finder anzuzeigen")
        main_layout.addWidget(self.current_file_label)

        # Status
        self.status_label = QLabel("Keine Datei geladen.")
        main_layout.addWidget(self.status_label)

    # --------------------------------------------------------
    # CSV öffnen
    # --------------------------------------------------------

    def open_csv(self):

        filename, _ = QFileDialog.getOpenFileName(
            self,
            "BirdNET CSV öffnen",
            "",
            "CSV-Dateien (*.csv);;Alle Dateien (*)",
        )

        if not filename:
            return

        try:
            df = pd.read_csv(filename)
        except Exception as e:
            QMessageBox.critical(
                self,
                "Fehler beim Öffnen",
                "Die CSV-Datei konnte nicht geöffnet werden:\n\n" + str(e),
            )
            return

        missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]

        if missing:
            QMessageBox.critical(
                self,
                "Fehlende Spalten",
                "Folgende Spalten fehlen:\n\n" + "\n".join(missing),
            )
            return

        self.df = self.prepare_dataframe(df, filename)
        self.csv_path = filename

        self.load_table()

        self.status_label.setText(f"{len(self.df)} Erkennungen geladen.")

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

        return df[DISPLAY_COLUMNS].reset_index(drop=True)

    # --------------------------------------------------------
    # Tabelle laden
    # --------------------------------------------------------

    def load_table(self):

        old_model = self.proxy_model.sourceModel()

        self.proxy_model.setSourceModel(PandasModel(self.df, self))
        self.proxy_model.setFilterKeyColumn(self.df.columns.get_loc("Common name"))

        if old_model is not None:
            old_model.deleteLater()

        # Sortierung zurücksetzen (ursprüngliche CSV-Reihenfolge)
        self.proxy_model.sort(-1)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)

        # Spaltenbreiten
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(self.df.columns.get_loc("File"), 450)
        self.table.setColumnWidth(self.df.columns.get_loc("Common name"), 180)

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
        )

        # Etwas vor dem BirdNET-Segment starten
        self.audio.play_segment(
            filename,
            max(0.0, start - PRE_ROLL_SECONDS),
            end,
            self.loop_checkbox.isChecked(),
        )

    # --------------------------------------------------------
    # Finder-Link
    # --------------------------------------------------------

    def file_link_clicked(self, _link):

        if self.current_file_path:
            self.open_file_in_finder(self.current_file_path)

    def open_file_in_finder(self, filename):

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
            subprocess.Popen(["open", "-R", filename])
        except Exception as e:
            QMessageBox.warning(self, "Finder konnte nicht geöffnet werden", str(e))

    # --------------------------------------------------------
    # Diagramm erstellen
    # --------------------------------------------------------

    def create_chart(self):

        if self.df.empty:
            QMessageBox.information(
                self, "Diagramm", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        species = sorted(self.df["Common name"].dropna().astype(str).unique())

        if not species:
            QMessageBox.information(self, "Diagramm", "Keine Arten gefunden.")
            return

        dialog = SpeciesSelectionDialog(species, self)

        if dialog.exec_() != QDialog.Accepted:
            return

        selected_species = dialog.selected_species()

        if not selected_species:
            QMessageBox.information(
                self, "Diagramm", "Bitte mindestens eine Art auswählen."
            )
            return

        # Vorhandenes Diagramm schließen
        self.close_chart_window()

        # Neues Diagramm
        self.chart_window = BirdNETChartWindow(self.df, selected_species, self)
        self.chart_window.setAttribute(Qt.WA_DeleteOnClose, True)
        self.chart_window.destroyed.connect(self.chart_window_destroyed)
        self.chart_window.show()
        self.chart_window.raise_()
        self.chart_window.activateWindow()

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
    # Beim Schließen Audio stoppen
    # --------------------------------------------------------

    def closeEvent(self, event):

        self.audio.release()
        self.close_chart_window()
        event.accept()


# ============================================================
# main
# ============================================================

def main():

    app = QApplication(sys.argv)
    window = BirdNETPlayer()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
