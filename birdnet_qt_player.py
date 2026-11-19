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
    QSettings,
    QSortFilterProxyModel,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyledItemDelegate,
    QTableView,
    QToolBar,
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

# ------------------------------------------------------------
# Prüfung der Erkennungen
# ------------------------------------------------------------

REVIEW_COLUMN = "Prüfung"
CORRECTED_COLUMN = "Korrigierte Art"
NOTE_COLUMN = "Notiz"
REVIEW_COLUMNS = [REVIEW_COLUMN, CORRECTED_COLUMN, NOTE_COLUMN]

STATUS_NONE = ""  # ungeprüft
STATUS_CONFIRMED = "bestätigt"
STATUS_REJECTED = "falsch"
STATUS_UNCERTAIN = "unsicher"

REVIEW_DISPLAY = {
    STATUS_CONFIRMED: "✔ bestätigt",
    STATUS_REJECTED: "✘ falsch",
    STATUS_UNCERTAIN: "? unsicher",
}

# Mitteltöne, auf hellem und dunklem Hintergrund lesbar
REVIEW_COLORS = {
    STATUS_CONFIRMED: "#2e9d48",
    STATUS_REJECTED: "#d64541",
    STATUS_UNCERTAIN: "#e69500",
}

# Sortierung: ungeprüft – bestätigt – unsicher – falsch
REVIEW_SORT_ORDER = {
    STATUS_NONE: 0,
    STATUS_CONFIRMED: 1,
    STATUS_UNCERTAIN: 2,
    STATUS_REJECTED: 3,
}

# Tastenkürzel in der Tabelle – linke Hand auf der Grundreihe, Daumen auf
# der Leertaste (auf QWERTZ und QWERTY gleich):
#
#   A          S          D          F          G
#   ← zurück   ✔ sicher   ? unsicher ✘ falsch   → weiter
#
#   Leertaste: abspielen / stoppen
REVIEW_KEYS = {
    Qt.Key_S: STATUS_CONFIRMED,
    Qt.Key_D: STATUS_UNCERTAIN,
    Qt.Key_F: STATUS_REJECTED,
    Qt.Key_Backspace: STATUS_NONE,
    Qt.Key_Delete: STATUS_NONE,
}

NAVIGATION_KEYS = {
    Qt.Key_Up: -1,
    Qt.Key_A: -1,
    Qt.Key_Down: 1,
    Qt.Key_G: 1,
}

# Prüfdatei neben der CSV: "<CSV-Name>.pruefung.csv"
REVIEW_FILE_SUFFIX = ".pruefung.csv"

# Über diese Spalten wird eine gespeicherte Prüfung ihrer Erkennung zugeordnet.
# "File" ist der Pfad genau so, wie er in der BirdNET-CSV steht – die
# Zuordnung bleibt also erhalten, wenn die WAV-Dateien verschoben werden.
REVIEW_KEY_COLUMNS = ["File", "Start (s)", "End (s)", "Scientific name"]
REVIEW_FILE_COLUMNS = REVIEW_KEY_COLUMNS + ["Common name", "Confidence"] + REVIEW_COLUMNS

# Spaltenreihenfolge in der Tabelle
DISPLAY_COLUMNS = [
    "Start (s)",
    "End (s)",
    "Scientific name",
    "Common name",
    "Confidence",
    REVIEW_COLUMN,
    CORRECTED_COLUMN,
    NOTE_COLUMN,
    "File",
    "File datetime",
]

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
# WAV-Dateien suchen / neu zuordnen
# ============================================================

def split_path_parts(path):
    """Pfad in Bestandteile zerlegen (macOS-, Linux- und Windows-Pfade)."""

    return [part for part in re.split(r"[\\/]+", str(path)) if part]


def file_missing(path):
    return bool(path) and not os.path.exists(path)


def build_wav_index(root, max_depth=None):
    """
    Durchsucht einen Ordner rekursiv nach WAV-Dateien.

    Rückgabe: {dateiname_klein: [voller_pfad, ...]}
    """

    index = {}

    if not root or not os.path.isdir(root):
        return index

    root = os.path.abspath(root)
    root_depth = root.rstrip(os.sep).count(os.sep)

    for directory, subdirs, files in os.walk(root):

        # Versteckte Ordner überspringen
        subdirs[:] = [d for d in subdirs if not d.startswith(".")]

        if max_depth is not None:
            if directory.rstrip(os.sep).count(os.sep) - root_depth >= max_depth:
                subdirs[:] = []

        for name in files:
            if name.lower().endswith(".wav"):
                index.setdefault(name.lower(), []).append(os.path.join(directory, name))

    return index


def find_in_wav_index(original_path, index):
    """
    Passende Datei im Index zu einem nicht vorhandenen Pfad finden.

    Gibt es mehrere Dateien mit gleichem Namen, gewinnt die mit den meisten
    übereinstimmenden Ordnernamen am Pfadende (z. B. .../MOTTE1/20260227/x.WAV).
    """

    parts = [p.lower() for p in split_path_parts(original_path)]

    if not parts:
        return None

    candidates = index.get(parts[-1])

    if not candidates:
        return None

    if len(candidates) == 1:
        return candidates[0]

    def score(candidate):
        count = 0
        for a, b in zip(reversed(parts), reversed(split_path_parts(candidate))):
            if a != b.lower():
                break
            count += 1
        return count

    return max(candidates, key=score)


# ============================================================
# Prüfdatei lesen / schreiben
# ============================================================

def review_file_path(csv_path):
    return os.path.splitext(csv_path)[0] + REVIEW_FILE_SUFFIX


def _round_time(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(value) else round(value, 3)


def review_key(file, start, end, scientific_name):
    """Schlüssel einer Erkennung: Pfad wie in der CSV, Segment, Art."""

    return (
        "" if is_missing(file) else str(file),
        _round_time(start),
        _round_time(end),
        "" if is_missing(scientific_name) else str(scientific_name),
    )


def review_keys_from_dataframe(df):
    """Schlüssel aller Zeilen einer BirdNET-CSV (vor dem Auflösen der Pfade)."""

    return [
        review_key(*values)
        for values in zip(*(df[column] for column in REVIEW_KEY_COLUMNS))
    ]


def read_review_file(path):
    """Prüfdatei lesen. Alle Werte bleiben Text; fehlende Spalten werden ergänzt."""

    review = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")

    missing = [c for c in REVIEW_KEY_COLUMNS + [REVIEW_COLUMN] if c not in review.columns]

    if missing:
        raise ValueError("Folgende Spalten fehlen: " + ", ".join(missing))

    for column in REVIEW_FILE_COLUMNS:
        if column not in review.columns:
            review[column] = ""

    review = review[REVIEW_FILE_COLUMNS].copy()

    for column in REVIEW_COLUMNS:
        review[column] = review[column].str.strip()

    review[REVIEW_COLUMN] = review[REVIEW_COLUMN].str.lower()

    return review


def apply_reviews(df, keys, review):
    """
    Gespeicherte Prüfungen in df übernehmen.

    Rückgabe: (Anzahl übernommener Erkennungen, nicht zuordenbare Zeilen der Prüfdatei).
    Die nicht zuordenbaren Zeilen werden beim Speichern wieder mitgeschrieben,
    damit nichts verloren geht (z. B. nach einer neuen BirdNET-Analyse).
    """

    review_keys = review_keys_from_dataframe(review)
    lookup = dict(zip(review_keys, zip(*(review[c] for c in REVIEW_COLUMNS))))

    matched = 0

    for row, key in enumerate(keys):

        values = lookup.get(key)

        if values is None:
            continue

        for column, value in zip(REVIEW_COLUMNS, values):
            df.at[row, column] = value

        matched += 1

    known = set(keys)
    unmatched = review[[key not in known for key in review_keys]]

    return matched, unmatched.reset_index(drop=True)


def build_review_table(df, keys, unmatched):
    """Alle geprüften oder kommentierten Erkennungen als Tabelle für die Prüfdatei."""

    rows = df.loc[(df[REVIEW_COLUMNS] != "").any(axis=1)]

    table = pd.DataFrame({
        "File": [keys[row][0] for row in rows.index],
        "Start (s)": rows["Start (s)"].to_numpy(),
        "End (s)": rows["End (s)"].to_numpy(),
        "Scientific name": rows["Scientific name"].to_numpy(),
        "Common name": rows["Common name"].to_numpy(),
        "Confidence": rows["Confidence"].to_numpy(),
        REVIEW_COLUMN: rows[REVIEW_COLUMN].to_numpy(),
        CORRECTED_COLUMN: rows[CORRECTED_COLUMN].to_numpy(),
        NOTE_COLUMN: rows[NOTE_COLUMN].to_numpy(),
    })

    if unmatched is not None and not unmatched.empty:
        table = pd.concat([table, unmatched[REVIEW_FILE_COLUMNS]], ignore_index=True)

    return table


def write_review_file(path, table):
    """Atomar schreiben: bei einem Fehler bleibt die alte Datei erhalten."""

    temporary = path + ".tmp"
    table.to_csv(temporary, index=False, encoding="utf-8-sig")
    os.replace(temporary, path)


# ============================================================
# Pandas Table Model
# ============================================================

class PandasModel(QAbstractTableModel):
    """
    Schlankes Tabellenmodell.

    Die Werte werden einmalig spaltenweise als Python-Listen abgelegt,
    statt bei jedem Zeichnen einer Zelle DataFrame.iloc aufzurufen.
    Sortiert wird über den QSortFilterProxyModel mit SORT_ROLE.

    Nur die Prüfspalten sind änderbar; jede Änderung wird über
    valueChanged(row, column, value) gemeldet.
    """

    valueChanged = pyqtSignal(int, int, str)

    def __init__(self, dataframe, parent=None, editable_columns=(), status_column=None):
        super().__init__(parent)

        self._headers = [str(c) for c in dataframe.columns]
        self._columns = [dataframe[c].tolist() for c in dataframe.columns]
        self._row_count = len(dataframe)

        # Per Doppelklick bearbeitbar
        self._editable = {
            self._headers.index(c) for c in editable_columns if c in self._headers
        }

        # Prüfstatus: wird über Tasten/Buttons gesetzt, nicht im Editor
        self._status = (
            self._headers.index(status_column)
            if status_column in self._headers
            else None
        )

        self._writable = set(self._editable)

        if self._status is not None:
            self._writable.add(self._status)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._row_count

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._columns)

    def raw_value(self, row, column):
        return self._columns[column][row]

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        column = index.column()
        value = self._columns[column][index.row()]

        if role == Qt.DisplayRole:
            if column == self._status:
                return REVIEW_DISPLAY.get(value, value)
            return "" if is_missing(value) else str(value)

        if role == Qt.EditRole:
            return "" if is_missing(value) else str(value)

        if role == SORT_ROLE:
            if column == self._status:
                return REVIEW_SORT_ORDER.get(value, len(REVIEW_SORT_ORDER))
            # None landet beim Sortieren immer am Ende
            return None if is_missing(value) else value

        if role == Qt.ForegroundRole and column == self._status:
            color = REVIEW_COLORS.get(value)
            return QColor(color) if color else None

        if role == Qt.ToolTipRole and column in self._editable and value:
            return str(value)

        if role == Qt.TextAlignmentRole:
            return Qt.AlignLeft | Qt.AlignVCenter

        return None

    def flags(self, index):

        flags = super().flags(index)

        if index.isValid() and index.column() in self._editable:
            flags |= Qt.ItemIsEditable

        return flags

    def setData(self, index, value, role=Qt.EditRole):

        if (
            role != Qt.EditRole
            or not index.isValid()
            or index.column() not in self._writable
        ):
            return False

        row, column = index.row(), index.column()
        value = "" if value is None else str(value).strip()

        if self._columns[column][row] == value:
            return True

        self._columns[column][row] = value
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        self.valueChanged.emit(row, column, value)

        return True

    def set_column(self, column, values):
        """Werte einer Spalte ersetzen (z. B. neu zugeordnete WAV-Pfade)."""

        self._columns[column] = list(values)

        if self._row_count:
            self.dataChanged.emit(
                self.index(0, column),
                self.index(self._row_count - 1, column),
            )

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if orientation == Qt.Horizontal and role == Qt.ToolTipRole:
            if section == self._status:
                return "S = bestätigt, D = unsicher, F = falsch, ⌫ = zurücksetzen"
            if section in self._editable:
                return "Doppelklick zum Bearbeiten"
            return None

        if role != Qt.DisplayRole:
            return None

        if orientation == Qt.Horizontal:
            return self._headers[section]

        return str(section + 1)


# ============================================================
# Filter nach Art und Prüfstatus
# ============================================================

class DetectionFilterProxyModel(QSortFilterProxyModel):
    """
    Filtert nach Artname (BirdNET-Art oder korrigierte Art, Teilstring,
    ohne Groß-/Kleinschreibung) und nach Prüfstatus.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self._species_text = ""
        self._species_columns = []
        self._review_status = None  # None = alle
        self._review_column = None

    def set_columns(self, species_columns, review_column):
        self._species_columns = list(species_columns)
        self._review_column = review_column
        self.invalidateFilter()

    def set_species_text(self, text):
        self._species_text = text.strip().casefold()
        self.invalidateFilter()

    def set_review_status(self, status):
        self._review_status = status
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):

        model = self.sourceModel()

        if model is None:
            return True

        if self._review_status is not None and self._review_column is not None:
            if model.raw_value(source_row, self._review_column) != self._review_status:
                return False

        if not self._species_text:
            return True

        for column in self._species_columns:
            value = model.raw_value(source_row, column)
            if not is_missing(value) and self._species_text in str(value).casefold():
                return True

        return False


# ============================================================
# Editor für „Korrigierte Art“
# ============================================================

class SpeciesDelegate(QStyledItemDelegate):
    """Auswahlliste mit den Arten der CSV; freie Eingabe ist möglich."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.species = []

    def createEditor(self, parent, option, index):

        editor = QComboBox(parent)
        editor.setEditable(True)
        editor.setInsertPolicy(QComboBox.NoInsert)
        editor.addItem("")
        editor.addItems(self.species)

        return editor

    def setEditorData(self, editor, index):
        editor.setEditText(index.data(Qt.EditRole) or "")

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText(), Qt.EditRole)


# ============================================================
# Tabelle mit Pfeiltastensteuerung
# ============================================================

class BirdNETTableView(QTableView):

    rowActivated = pyqtSignal(int)
    reviewKeyPressed = pyqtSignal(str)
    playToggleRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setSelectionBehavior(QTableView.SelectRows)
        self.setSelectionMode(QTableView.SingleSelection)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(True)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)

        # Kein Bearbeiten beim Tippen – die Buchstaben sind Tastenkürzel
        self.setEditTriggers(QTableView.DoubleClicked | QTableView.EditKeyPressed)

    def select_row(self, row):

        index = self.model().index(row, 0)

        self.selectionModel().setCurrentIndex(
            index,
            QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
        )
        self.scrollTo(index, QTableView.PositionAtCenter)

    def keyboardSearch(self, search):
        # Abgeschaltet: Ein vertippter Buchstabe soll nicht in eine andere
        # Zeile springen, während die linke Hand auf den Tastenkürzeln liegt.
        pass

    def move_current(self, step):
        """Eine Zeile vor/zurück und abspielen."""

        model = self.model()

        if model is None or model.rowCount() == 0:
            return

        current = self.currentIndex()

        if current.isValid():
            row = min(max(current.row() + step, 0), model.rowCount() - 1)
            if row == current.row():
                return
        else:
            row = 0

        self.select_row(row)
        self.rowActivated.emit(row)

    def keyPressEvent(self, event):

        key = event.key()

        modifiers = event.modifiers() & (
            Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
        )

        if modifiers:
            super().keyPressEvent(event)
            return

        status = REVIEW_KEYS.get(key)

        if status is not None:
            self.reviewKeyPressed.emit(status)
            return

        step = NAVIGATION_KEYS.get(key)

        if step is not None:
            self.move_current(step)
            return

        if key == Qt.Key_Space:
            self.playToggleRequested.emit()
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

    def is_playing(self):
        # Der Timer läuft genau so lange, wie ein Segment abgespielt wird
        return self.timer.isActive()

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
# Diagramm: Einstellungen und Datenauswahl
# ============================================================

_GERMAN_SORT = str.maketrans({"ä": "a", "ö": "o", "ü": "u"})


def german_sort_key(text):
    """Alphabetisch mit Umlauten wie Grundbuchstaben (Ä wie A)."""
    return str(text).casefold().translate(_GERMAN_SORT)


# Reihenfolge und Bezeichnung der Prüfstatus im Dialog
STATUS_LABELS = {
    STATUS_CONFIRMED: "bestätigt",
    STATUS_UNCERTAIN: "unsicher",
    STATUS_NONE: "ungeprüft",
    STATUS_REJECTED: "falsch",
}

CHART_COLUMNS = [
    "Common name",
    "Scientific name",
    "Confidence",
    "Start (s)",
    "File datetime",
    REVIEW_COLUMN,
    CORRECTED_COLUMN,
]

# Bezugsdatum für die Darstellung „alle Nächte übereinander“
NIGHT_BASE = pd.Timestamp("2000-01-01")


class ChartSettings:
    """Einstellungen für das Diagramm; werden in QSettings gespeichert."""

    TIME_AXES = {
        "datetime": "Datum und Uhrzeit",
        "night": "Uhrzeit – alle Nächte übereinander (12–12 Uhr)",
    }

    NAME_STYLES = {
        "common": "deutsch",
        "both": "deutsch und wissenschaftlich",
    }

    def __init__(self):
        self.statuses = {STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE}
        self.use_corrected = True
        self.min_confidence = 0.0
        self.time_axis = "datetime"
        self.names = "common"
        self.show_counts = False
        self.title = "BirdNET – Rufaktivität"
        # Abgewählte Arten bleiben für alle CSV-Dateien abgewählt
        self.excluded_species = set()

    @classmethod
    def load(cls, qsettings):

        settings = cls()

        def get(key, kind):
            key = "chart/" + key
            if not qsettings.contains(key):
                return None
            try:
                return qsettings.value(key, type=kind)
            except TypeError:
                return None

        labels = {label: status for status, label in STATUS_LABELS.items()}
        statuses = get("statuses", str)

        if statuses is not None:
            parsed = {labels[t] for t in statuses.split(",") if t in labels}
            if parsed:
                settings.statuses = parsed

        for attribute, kind in (
            ("use_corrected", bool),
            ("min_confidence", float),
            ("show_counts", bool),
            ("title", str),
        ):
            value = get(attribute, kind)
            if value is not None:
                setattr(settings, attribute, value)

        time_axis = get("time_axis", str)
        if time_axis in cls.TIME_AXES:
            settings.time_axis = time_axis

        names = get("names", str)
        if names in cls.NAME_STYLES:
            settings.names = names

        excluded = get("excluded_species", str)
        if excluded:
            settings.excluded_species = set(excluded.split("\n"))

        return settings

    def save(self, qsettings):

        qsettings.setValue(
            "chart/statuses",
            ",".join(STATUS_LABELS[s] for s in STATUS_LABELS if s in self.statuses),
        )
        qsettings.setValue("chart/use_corrected", self.use_corrected)
        qsettings.setValue("chart/min_confidence", float(self.min_confidence))
        qsettings.setValue("chart/time_axis", self.time_axis)
        qsettings.setValue("chart/names", self.names)
        qsettings.setValue("chart/show_counts", self.show_counts)
        qsettings.setValue("chart/title", self.title)
        qsettings.setValue(
            "chart/excluded_species", "\n".join(sorted(self.excluded_species))
        )


def chart_detections(df, settings):
    """
    Erkennungen für das Diagramm nach den Einstellungen auswählen.

    - Korrigierte Art übernehmen: Die Erkennung zählt für die korrigierte Art;
      eine als „falsch“ markierte Erkennung mit korrigierter Art gilt dabei
      als bestätigt (die tatsächliche Art wurde ja bestimmt).
    - Die Mindest-Confidence gilt nicht für bestätigte Erkennungen.

    Rückgabe: DataFrame mit den Spalten "species" und "time".
    """

    species = df["Common name"].fillna("").astype(str)
    status = df[REVIEW_COLUMN]

    if settings.use_corrected:
        corrected = df[CORRECTED_COLUMN]
        has_corrected = corrected != ""
        species = species.where(~has_corrected, corrected)
        status = status.where(
            ~(has_corrected & (status == STATUS_REJECTED)), STATUS_CONFIRMED
        )

    times = (
        pd.to_datetime(df["File datetime"], errors="coerce")
        + pd.to_timedelta(df["Start (s)"], unit="s")
    )

    confident = df["Confidence"].fillna(0) >= settings.min_confidence

    mask = (
        status.isin(settings.statuses)
        & ~species.isin(settings.excluded_species)
        & (species != "")
        & (confident | (status == STATUS_CONFIRMED))
        & times.notna()
    )

    return pd.DataFrame({"species": species[mask], "time": times[mask]})


def fold_to_night(times):
    """Nur die Uhrzeit, Nacht durchgehend von 12 Uhr bis 12 Uhr."""

    seconds = (times - times.dt.normalize()).dt.total_seconds()
    seconds = seconds.where(seconds >= 12 * 3600, seconds + 24 * 3600)

    return NIGHT_BASE + pd.to_timedelta(seconds, unit="s")


def italic(text):
    """Kursiv über Mathtext (gleiche Schriftfamilie wie der übrige Text)."""

    if re.fullmatch(r"[A-Za-z][A-Za-z .]*", text):
        return r"$\mathit{" + text.replace(" ", r"\ ") + "}$"

    return text


# ============================================================
# Dialog: Diagramm-Einstellungen
# ============================================================

class ChartSettingsDialog(QDialog):

    def __init__(self, species, settings, parent=None, accept_text="Diagramm erstellen"):
        super().__init__(parent)

        self.setWindowTitle("Diagramm-Einstellungen")
        self.resize(760, 560)

        self.species = list(species)
        self.settings = settings

        layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        layout.addLayout(columns)

        # ---------------- Arten ----------------
        species_box = QGroupBox("Arten")
        species_layout = QVBoxLayout(species_box)

        self.species_search = QLineEdit()
        self.species_search.setPlaceholderText("Art suchen …")
        self.species_search.setClearButtonEnabled(True)
        self.species_search.textChanged.connect(self._filter_species)
        species_layout.addWidget(self.species_search)

        self.list_widget = QListWidget()
        species_layout.addWidget(self.list_widget)

        for name in self.species:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(
                Qt.Unchecked if name in settings.excluded_species else Qt.Checked
            )
            self.list_widget.addItem(item)

        select_all = QPushButton("Alle")
        select_none = QPushButton("Keine")
        select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))

        species_buttons = QHBoxLayout()
        species_buttons.addWidget(select_all)
        species_buttons.addWidget(select_none)
        species_buttons.addStretch()
        species_layout.addLayout(species_buttons)

        species_layout.addWidget(self._hint(
            "„Alle“ / „Keine“ gelten für die angezeigten Arten.\n"
            "Abgewählte Arten bleiben auch für andere CSV-Dateien abgewählt."
        ))

        columns.addWidget(species_box, 1)

        right = QVBoxLayout()
        columns.addLayout(right, 1)

        # ---------------- Erkennungen ----------------
        detections_box = QGroupBox("Erkennungen")
        detections_layout = QVBoxLayout(detections_box)

        detections_layout.addWidget(QLabel("Prüfung:"))

        self.status_checkboxes = {}
        status_layout = QHBoxLayout()

        for status, label in STATUS_LABELS.items():
            checkbox = QCheckBox(REVIEW_DISPLAY.get(status, label))
            checkbox.setChecked(status in settings.statuses)
            self.status_checkboxes[status] = checkbox
            status_layout.addWidget(checkbox)

        status_layout.addStretch()
        detections_layout.addLayout(status_layout)

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setChecked(settings.use_corrected)
        detections_layout.addWidget(self.corrected_checkbox)
        detections_layout.addWidget(self._hint(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        ))

        confidence_layout = QHBoxLayout()
        confidence_layout.addWidget(QLabel("Mindest-Confidence:"))

        self.confidence_spin = QDoubleSpinBox()
        self.confidence_spin.setRange(0.0, 1.0)
        self.confidence_spin.setSingleStep(0.05)
        self.confidence_spin.setDecimals(2)
        self.confidence_spin.setValue(settings.min_confidence)
        confidence_layout.addWidget(self.confidence_spin)
        confidence_layout.addStretch()

        detections_layout.addLayout(confidence_layout)
        detections_layout.addWidget(self._hint(
            "Gilt nicht für bestätigte Erkennungen."
        ))

        right.addWidget(detections_box)

        # ---------------- Darstellung ----------------
        display_box = QGroupBox("Darstellung")
        display_layout = QFormLayout(display_box)

        self.time_axis_combo = self._combo(ChartSettings.TIME_AXES, settings.time_axis)
        display_layout.addRow("Zeitachse:", self.time_axis_combo)

        self.names_combo = self._combo(ChartSettings.NAME_STYLES, settings.names)
        display_layout.addRow("Artnamen:", self.names_combo)

        self.counts_checkbox = QCheckBox("Anzahl der Erkennungen anzeigen")
        self.counts_checkbox.setChecked(settings.show_counts)
        display_layout.addRow("", self.counts_checkbox)

        self.title_edit = QLineEdit(settings.title)
        self.title_edit.setPlaceholderText("ohne Titel")
        display_layout.addRow("Titel:", self.title_edit)

        right.addWidget(display_box)
        right.addStretch()

        # ---------------- Buttons ----------------
        cancel_button = QPushButton("Abbrechen")
        ok_button = QPushButton(accept_text)
        ok_button.setDefault(True)
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(ok_button)
        layout.addLayout(button_layout)

    @staticmethod
    def _hint(text):
        label = QLabel(text)
        label.setStyleSheet("color: gray;")
        return label

    @staticmethod
    def _combo(options, current):
        combo = QComboBox()
        for key, label in options.items():
            combo.addItem(label, key)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        return combo

    def _items(self):
        return (self.list_widget.item(i) for i in range(self.list_widget.count()))

    def _set_all(self, state):
        for item in self._items():
            if not item.isHidden():
                item.setCheckState(state)

    def _filter_species(self, text):
        text = text.strip().casefold()
        for item in self._items():
            item.setHidden(bool(text) and text not in item.text().casefold())

    def accept(self):

        if all(item.checkState() != Qt.Checked for item in self._items()):
            QMessageBox.information(
                self, "Diagramm", "Bitte mindestens eine Art auswählen."
            )
            return

        if not any(c.isChecked() for c in self.status_checkboxes.values()):
            QMessageBox.information(
                self, "Diagramm", "Bitte mindestens einen Prüfstatus auswählen."
            )
            return

        super().accept()

    def chart_settings(self):

        settings = ChartSettings()

        unchecked = {
            item.text() for item in self._items() if item.checkState() != Qt.Checked
        }

        # Abwahlen von Arten, die in dieser CSV nicht vorkommen, bleiben erhalten
        settings.excluded_species = (
            self.settings.excluded_species - set(self.species)
        ) | unchecked

        settings.statuses = {
            status for status, c in self.status_checkboxes.items() if c.isChecked()
        }
        settings.use_corrected = self.corrected_checkbox.isChecked()
        settings.min_confidence = round(self.confidence_spin.value(), 2)
        settings.time_axis = self.time_axis_combo.currentData()
        settings.names = self.names_combo.currentData()
        settings.show_counts = self.counts_checkbox.isChecked()
        settings.title = self.title_edit.text().strip()

        return settings


# ============================================================
# Diagrammfenster
# ============================================================

class BirdNETChartWindow(QMainWindow):

    settingsRequested = pyqtSignal()
    refreshRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)

        self.setWindowTitle("BirdNET – Rufaktivität")
        self.resize(1200, 750)

        self.dataframe = pd.DataFrame(columns=CHART_COLUMNS)
        self.settings = ChartSettings()
        self.scientific_names = {}

        self.figure = Figure()
        self.canvas = FigureCanvas(self.figure)
        self.setCentralWidget(self.canvas)

        self.settings_action = QAction("Einstellungen …", self)
        self.settings_action.triggered.connect(self.settingsRequested.emit)

        self.refresh_action = QAction("Aktualisieren", self)
        self.refresh_action.setToolTip("Mit den aktuellen Prüfungen neu zeichnen")
        self.refresh_action.triggered.connect(self.refreshRequested.emit)

        self.save_action = QAction("Als PNG speichern …", self)
        self.save_action.triggered.connect(self.save_png)

        toolbar = QToolBar("Diagramm")
        toolbar.setMovable(False)
        toolbar.addAction(self.settings_action)
        toolbar.addAction(self.refresh_action)
        toolbar.addAction(self.save_action)
        self.addToolBar(toolbar)

        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)

    def set_data(self, dataframe, settings):

        self.dataframe = dataframe[CHART_COLUMNS].copy()
        self.settings = settings

        names = self.dataframe.dropna(subset=["Common name", "Scientific name"])
        self.scientific_names = dict(
            zip(names["Common name"].astype(str), names["Scientific name"].astype(str))
        )

        self.create_chart()

    def _show_message(self, ax, text):
        ax.set_axis_off()
        ax.text(0.5, 0.5, text, ha="center", va="center", transform=ax.transAxes)
        self.canvas.draw()

    def species_label(self, name, count):

        label = name

        if self.settings.names == "both":
            scientific = self.scientific_names.get(name, "")
            if scientific and scientific != name:
                label += f" ({italic(scientific)})"

        if self.settings.show_counts:
            label += f", n = {count}"

        return label

    def create_chart(self):

        self.figure.clear()
        ax = self.figure.add_subplot(111)

        settings = self.settings

        # Tatsächliche Rufzeit: Dateistart (AudioMoth-Dateiname) + Start (s)
        data = chart_detections(self.dataframe, settings)

        if data.empty:
            self._show_message(ax, "Keine Erkennungen für die gewählten Einstellungen.")
            return

        species = sorted(data["species"].unique(), key=german_sort_key)
        counts = data["species"].value_counts()

        times = data["time"]

        if settings.time_axis == "night":
            times = fold_to_night(times)

        groups = times.groupby(data["species"])

        for y, name in enumerate(species):
            values = groups.get_group(name)
            ax.scatter(values, [y] * len(values), s=28, alpha=0.75)

        ax.set_yticks(range(len(species)))
        ax.set_yticklabels([self.species_label(n, counts[n]) for n in species])

        # Alphabetisch von oben nach unten
        ax.set_ylim(len(species) - 0.5, -0.5)

        ax.set_ylabel("Art")
        ax.grid(True, axis="x", alpha=0.3)

        if settings.title:
            ax.set_title(settings.title)

        locator = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(locator)

        if settings.time_axis == "night":
            ax.set_xlabel("Uhrzeit des Rufs (alle Nächte übereinander)")
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        else:
            # Deutsches Datumsformat; das Jahr steht in der Achsenbeschriftung
            ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(
                locator,
                formats=["%Y", "%m.%Y", "%d.%m.", "%H:%M", "%H:%M", "%S"],
                zero_formats=["", "%Y", "%d.%m.", "%d.%m.", "%H:%M", "%H:%M"],
                show_offset=False,
            ))

            years = sorted(data["time"].dt.year.unique())
            year_text = (
                str(years[0]) if len(years) == 1 else f"{years[0]}–{years[-1]}"
            )
            ax.set_xlabel(f"Datum und Uhrzeit des Rufs ({year_text})")

        self.figure.autofmt_xdate(rotation=45)
        self.figure.tight_layout()
        self.canvas.draw()

    def show_context_menu(self, position):

        menu = QMenu(self)
        menu.addAction(self.settings_action)
        menu.addAction(self.refresh_action)
        menu.addSeparator()
        menu.addAction(self.save_action)
        menu.addSeparator()
        close_action = menu.addAction("Fenster schließen")

        if menu.exec_(self.canvas.mapToGlobal(position)) == close_action:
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

        # Prüfung: Schlüssel je Zeile, Prüfdatei, nicht zuordenbare Einträge
        self.review_keys = []
        self.review_path = None
        self.unmatched_reviews = None
        self.review_save_failed = False
        self.review_save_error_shown = False

        self.audio = NativeAudioPlayer()

        self.settings = QSettings("birdnet_qt_player", "BirdNETPlayer")

        self.proxy_model = DetectionFilterProxyModel(self)
        self.proxy_model.setSortRole(SORT_ROLE)

        self.species_delegate = SpeciesDelegate(self)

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

        wav_folder_button = QPushButton("WAV-Ordner …")
        wav_folder_button.setToolTip(
            "Ordner mit den WAV-Dateien wählen, falls diese nicht am Originalort liegen"
        )
        wav_folder_button.clicked.connect(self.choose_wav_folder)

        chart_button = QPushButton("📊 Diagramm")
        chart_button.clicked.connect(lambda: self.open_chart_settings())

        top_layout.addWidget(open_button)
        top_layout.addWidget(wav_folder_button)
        top_layout.addWidget(QLabel("Common name:"))
        top_layout.addWidget(self.filter_edit)
        top_layout.addWidget(QLabel("Prüfung:"))
        top_layout.addWidget(self.review_filter)
        top_layout.addWidget(chart_button)
        top_layout.addStretch()
        main_layout.addLayout(top_layout)

        # Tabelle
        self.table = BirdNETTableView()
        self.table.setModel(self.proxy_model)
        self.table.rowActivated.connect(self.play_proxy_row)
        self.table.reviewKeyPressed.connect(self.set_review_status)
        self.table.playToggleRequested.connect(self.toggle_playback)
        self.table.clicked.connect(lambda index: self.play_proxy_row(index.row()))
        main_layout.addWidget(self.table)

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

        keys_hint = QLabel("A ← zurück   G → weiter   Leertaste ▶/■")
        keys_hint.setStyleSheet("color: gray;")
        keys_hint.setToolTip(
            "Linke Hand auf der Grundreihe:\n"
            "A  zurück · S  bestätigt · D  unsicher · F  falsch · G  weiter\n"
            "Leertaste  abspielen/stoppen · ⌫  Prüfstatus entfernen\n"
            "Pfeiltasten ↑ ↓ und Enter funktionieren weiterhin."
        )
        review_layout.addStretch()

        self.review_summary_label = QLabel("")
        review_layout.addWidget(self.review_summary_label)

        main_layout.addLayout(review_layout)

        # Audio-Steuerung
        audio_layout = QHBoxLayout()

        play_button = QPushButton("▶ Abspielen")
        play_button.setToolTip("Leertaste: abspielen / stoppen")
        play_button.clicked.connect(self.play_current)

        stop_button = QPushButton("■ Stop")
        stop_button.setToolTip("Leertaste: abspielen / stoppen")
        stop_button.clicked.connect(self.audio.stop)

        self.loop_checkbox = QCheckBox("Playback Loop")

        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        for widget in (play_button, stop_button, self.loop_checkbox):
            widget.setFocusPolicy(Qt.NoFocus)

        audio_layout.addWidget(play_button)
        audio_layout.addWidget(stop_button)
        audio_layout.addWidget(self.loop_checkbox)
        audio_layout.addSpacing(16)
        audio_layout.addWidget(keys_hint)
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

        if filename:
            self.load_csv(filename)

    def load_csv(self, filename):

        # Versehentlich die Prüfdatei gewählt -> zugehörige BirdNET-CSV öffnen
        if filename.lower().endswith(REVIEW_FILE_SUFFIX):

            main_csv = filename[: -len(REVIEW_FILE_SUFFIX)] + ".csv"

            if not os.path.exists(main_csv):
                QMessageBox.information(
                    self,
                    "Prüfdatei gewählt",
                    "Diese Datei enthält nur die gespeicherten Prüfungen.\n\n"
                    "Bitte die zugehörige BirdNET-CSV öffnen.",
                )
                return

            filename = main_csv

        try:
            raw = pd.read_csv(filename)
        except Exception as e:
            QMessageBox.critical(
                self,
                "Fehler beim Öffnen",
                "Die CSV-Datei konnte nicht geöffnet werden:\n\n" + str(e),
            )
            return

        missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]

        if missing:
            QMessageBox.critical(
                self,
                "Fehlende Spalten",
                "Folgende Spalten fehlen:\n\n" + "\n".join(missing),
            )
            return

        # Schlüssel vor dem Auflösen/Umhängen der Pfade bilden
        keys = review_keys_from_dataframe(raw)
        df = self.prepare_dataframe(raw, filename)

        # Gespeicherte Prüfungen übernehmen
        review_path = review_file_path(filename)
        matched, unmatched, review_ok = self.load_reviews(df, keys, review_path)

        # Fehlende WAV-Dateien suchen bzw. nach dem Speicherort fragen
        self.relocate_missing_wavs(df, os.path.dirname(os.path.abspath(filename)))

        self.df = df
        self.csv_path = filename
        self.review_keys = keys
        self.review_path = review_path if review_ok else None
        self.unmatched_reviews = unmatched
        self.review_save_failed = False
        self.review_save_error_shown = False

        self.load_table()
        self.update_review_summary()

        # Erste Zeile wählen, damit sofort per Tastatur gearbeitet werden kann
        if self.proxy_model.rowCount():
            self.table.select_row(0)

        self.table.setFocus()

        status = f"{len(self.df)} Erkennungen geladen."

        if matched:
            status += f" {matched} Prüfungen übernommen."

        if len(unmatched):
            status += (
                f" {len(unmatched)} gespeicherte Prüfungen passen zu keiner Erkennung "
                "(bleiben in der Prüfdatei erhalten)."
            )

        missing = self.count_missing_files(self.df)

        if missing:
            status += (
                f" {missing} Erkennungen ohne auffindbare WAV-Datei "
                "(„WAV-Ordner …“ wählen)."
            )

        self.status_label.setText(status)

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

        return df[DISPLAY_COLUMNS].reset_index(drop=True)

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

    def save_reviews(self):

        if not self.review_path or self.df.empty:
            return

        table = build_review_table(self.df, self.review_keys, self.unmatched_reviews)

        # Noch nichts geprüft -> keine leere Datei anlegen
        if table.empty and not os.path.exists(self.review_path):
            return

        try:
            write_review_file(self.review_path, table)
        except Exception as e:
            self.review_save_failed = True

            if not self.review_save_error_shown:
                self.review_save_error_shown = True
                QMessageBox.warning(
                    self,
                    "Prüfung nicht gespeichert",
                    "Die Prüfungen konnten nicht gespeichert werden:\n\n"
                    + self.review_path + "\n\n" + str(e),
                )
            return

        self.review_save_failed = False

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

        if not self.review_path:
            text += "   ⚠ wird nicht gespeichert"
            tooltip = "Die Prüfdatei konnte nicht gelesen werden."
        elif self.review_save_failed:
            text += "   ⚠ Speichern fehlgeschlagen"
            tooltip = "Prüfdatei: " + self.review_path
        else:
            tooltip = "Gespeichert in: " + self.review_path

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

        self.df.iat[row, column] = value

        self.save_reviews()
        self.update_review_summary()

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

    def mark_rejected_if_unreviewed(self, model, row):

        # Inzwischen eine andere CSV geladen?
        if model is not self.proxy_model.sourceModel():
            return

        if self.df.at[row, REVIEW_COLUMN] == STATUS_NONE:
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

        # Sortierung zurücksetzen (ursprüngliche CSV-Reihenfolge)
        self.proxy_model.sort(-1)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)

        # Spaltenbreiten
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(self.df.columns.get_loc("File"), 450)
        self.table.setColumnWidth(self.df.columns.get_loc("Common name"), 180)
        self.table.setColumnWidth(self.df.columns.get_loc(REVIEW_COLUMN), 100)
        self.table.setColumnWidth(self.df.columns.get_loc(CORRECTED_COLUMN), 150)
        self.table.setColumnWidth(self.df.columns.get_loc(NOTE_COLUMN), 200)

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

    def toggle_playback(self):

        if self.audio.is_playing():
            self.audio.stop()
        else:
            self.play_current()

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
