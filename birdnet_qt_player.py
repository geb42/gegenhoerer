import sys
import os
import queue
import re
import html
import io
import json
import math
import shutil
import stat
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from collections import namedtuple
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

try:
    import soundfile
except (ImportError, OSError):  # OSError: Paket da, libsndfile fehlt
    soundfile = None

from PyQt5.QtCore import (
    Qt,
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QMimeData,
    QModelIndex,
    QIODevice,
    QObject,
    QSettings,
    QSortFilterProxyModel,
    QStandardPaths,
    QThread,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor, QDesktopServices, QFont, QFontMetrics, QKeySequence, QPainter, QPen, QPixmap,
)
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QSpinBox,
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
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QButtonGroup,
    QShortcut,
    QSplitter,
    QToolButton,
    QStyledItemDelegate,
    QTableView,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

IS_MACOS = sys.platform == "darwin"
IS_WINDOWS = sys.platform.startswith("win")

# Wiedergabe über QtMultimedia (auf allen Systemen). Fehlt es, startet der
# Player trotzdem – nur ohne Ton.
try:
    from PyQt5.QtMultimedia import QAudio, QAudioDeviceInfo, QAudioFormat, QAudioOutput
    QT_MULTIMEDIA_ERROR = ""
except ImportError as e:
    QAudio = QAudioDeviceInfo = QAudioFormat = QAudioOutput = None
    QT_MULTIMEDIA_ERROR = str(e)

# Unter Windows für curl/ffmpeg kein Konsolenfenster aufblenden
SUBPROCESS_OPTIONS = (
    {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if IS_WINDOWS else {}
)

# Verweis auf den 🔑-Knopf in Texten im Spektrogramm: Die Schriften von
# matplotlib unter Linux/Windows enthalten das Emoji nicht.
KEY_BUTTON_REFERENCE = "„🔑“" if IS_MACOS else "den Schlüssel-Knopf"

if IS_MACOS:
    FILE_MANAGER_NAME = "Finder"
elif IS_WINDOWS:
    FILE_MANAGER_NAME = "Explorer"
else:
    FILE_MANAGER_NAME = "Dateimanager"

# Bunte Symbole (📍, 📋, …) brauchen eine Emoji-Schrift. macOS und Windows
# bringen eine mit, unter Linux fehlt sie manchmal (Paket fonts-noto-color-emoji);
# dann erscheinen Kästchen, deshalb lassen die Beschriftungen sie dort weg.
EMOJI_FONT_HINTS = ("emoji", "symbola", "twemoji", "joypixels")
_emoji_font_available = None


def emoji_font_available():

    global _emoji_font_available

    if _emoji_font_available is None:

        if IS_MACOS or IS_WINDOWS:
            _emoji_font_available = True
        elif QApplication.instance() is None:
            return True
        else:
            from PyQt5.QtGui import QFontDatabase
            families = [f.lower() for f in QFontDatabase().families()]
            _emoji_font_available = any(
                hint in family for family in families for hint in EMOJI_FONT_HINTS
            )

    return _emoji_font_available


def with_emoji(symbol, text):
    """„📍 Standort …“ – ohne Emoji-Schrift nur „Standort …“."""

    return f"{symbol} {text}" if emoji_font_available() else text


import matplotlib
matplotlib.use("Qt5Agg")

import matplotlib.dates as mdates
from matplotlib import ticker
from matplotlib.colors import LinearSegmentedColormap, ListedColormap, LogNorm
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.patches import Patch
from matplotlib.transforms import Affine2D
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

# Reihenfolge und Bezeichnung der Prüfstatus in den Dialogen (Diagramm, Export)
STATUS_LABELS = {
    STATUS_CONFIRMED: "bestätigt",
    STATUS_UNCERTAIN: "unsicher",
    STATUS_NONE: "ungeprüft",
    STATUS_REJECTED: "falsch",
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
#   R (über F): Referenzruf abspielen / stoppen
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

# Rückgängig / Wiederherstellen. Qt bindet bei QShortcut nur die erste
# Taste einer Standardkombination, deshalb werden alle üblichen einzeln
# eingetragen (auf dem Mac wird Ctrl zu ⌘).
UNDO_KEYS = [QKeySequence("Ctrl+Z")]
REDO_KEYS = [QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")]

# Beschriftung der Tastenkürzel im Tooltip, passend zum System
UNDO_KEYS_TEXT = "⌘Z" if IS_MACOS else "Strg+Z"
REDO_KEYS_TEXT = "⌘⇧Z" if IS_MACOS else "Strg+Y / Strg+Umschalt+Z"


def changes_text(count):
    return "1 Änderung" if count == 1 else f"{count} Änderungen"


# Prüfdatei neben der CSV: "<CSV-Name>.pruefung.csv"
REVIEW_FILE_SUFFIX = ".pruefung.csv"

# Über diese Spalten wird eine gespeicherte Prüfung ihrer Erkennung zugeordnet.
# "File" ist der Pfad genau so, wie er in der BirdNET-CSV steht – die
# Zuordnung bleibt also erhalten, wenn die WAV-Dateien verschoben werden.
REVIEW_KEY_COLUMNS = ["File", "Start (s)", "End (s)", "Scientific name"]
REVIEW_FILE_COLUMNS = REVIEW_KEY_COLUMNS + ["Common name", "Confidence"] + REVIEW_COLUMNS

# Mehrere CSVs: Name der CSV je Erkennung (Anzeige) und Nummer (intern)
SOURCE_COLUMN = "Quelle"
SOURCE_INDEX_COLUMN = "_Quelle"
# Recorder bzw. Standort (Ordnername über den Tagesordnern, z. B. MOTTE1)
RECORDER_COLUMN = "Recorder"

# Spaltenreihenfolge in der Tabelle; die Sonnen-Spalten werden in
# prepare_dataframe angehängt (siehe SUN_COLUMNS, nicht angezeigt)
DISPLAY_COLUMNS = [
    "Start (s)",
    "End (s)",
    "Scientific name",
    "Common name",
    "Confidence",
    "Sonne",
    REVIEW_COLUMN,
    CORRECTED_COLUMN,
    NOTE_COLUMN,
    "File",
    "File datetime",
    SOURCE_COLUMN,
    RECORDER_COLUMN,
]


class CsvSource:
    """Eine geöffnete CSV: Rohdaten, Prüf- und Standortdatei, Zeilenbereich."""

    def __init__(self, path, label="BirdNET"):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.label = label             # "BirdNET" oder "BTO"
        self.note = ""                 # Hinweis für die Statuszeile
        self.raw = pd.DataFrame()
        self.df = pd.DataFrame()
        self.keys = []
        self.review_path = None        # None: Prüfdatei unlesbar, nicht speichern
        self.unmatched = pd.DataFrame()
        self.matched = 0
        self.save_failed = False
        self.locations = {}
        self.location_ok = True        # False: Standortdatei unlesbar
        self.start = 0                 # Zeilen start … stop-1 in der Tabelle
        self.stop = 0

# Sekunden, die vor bzw. nach dem BirdNET-Segment mit abgespielt werden
# (Voreinstellung; in der Oberfläche einstellbar und gespeichert)
PRE_ROLL_SECONDS = 1.0
POST_ROLL_SECONDS = 0.0
ROLL_MAX_SECONDS = 10.0

# Rolle für typgerechtes Sortieren (Zahlen numerisch statt als Text)
SORT_ROLE = Qt.UserRole

# Play-/Stop-Buttons: Der Button des aktuellen Zustands wird über die
# dynamische Property "active" farbig hervorgehoben.
PLAY_TEXT_IDLE = "▶ Abspielen"
PLAY_TEXT_PLAYING = "▶ Spielt …"
PLAY_TEXT_LOOP = "▶ Spielt (Loop) …"
STOP_TEXT_IDLE = "■ Stop"
STOP_TEXT_STOPPED = "■ Gestoppt"

TRANSPORT_BUTTON_TEXTS = (
    PLAY_TEXT_IDLE, PLAY_TEXT_PLAYING, PLAY_TEXT_LOOP,
    STOP_TEXT_IDLE, STOP_TEXT_STOPPED,
)

TRANSPORT_BUTTON_STYLE = """
QPushButton {
    padding: 5px 14px;
    border: 1px solid palette(mid);
    border-radius: 6px;
    background-color: palette(button);
    color: palette(button-text);
}
QPushButton:hover {
    border-color: palette(dark);
}
QPushButton:pressed {
    background-color: palette(midlight);
}
QPushButton#playButton[active="true"] {
    background-color: #2e7d32;
    border-color: #1b5e20;
    color: white;
    font-weight: bold;
}
QPushButton#playButton[active="true"]:pressed {
    background-color: #1b5e20;
}
QPushButton#stopButton[active="true"] {
    background-color: #546e7a;
    border-color: #37474f;
    color: white;
    font-weight: bold;
}
QPushButton#stopButton[active="true"]:pressed {
    background-color: #37474f;
}
QPushButton#referenceButton[active="true"] {
    background-color: #c2185b;
    border-color: #880e4f;
    color: white;
    font-weight: bold;
}
QPushButton#referenceButton[active="true"]:pressed {
    background-color: #880e4f;
}
"""

REFERENCE_PLAY_TEXT_IDLE = "▶ Referenz (R)"
REFERENCE_PLAY_TEXT_PLAYING = "▶ Referenz spielt …"

# Spektrogramm: Sekunden Kontext links und rechts vom BirdNET-Segment
# (mindestens Vor- bzw. Nachlauf, damit die Abspiellinie immer im Bild ist)
SPECTROGRAM_CONTEXT_SECONDS = 1.0

# Auswahl für die obere Frequenzgrenze (0 = bis zur halben Abtastrate)
SPECTROGRAM_MAX_FREQUENCIES = [
    ("2 kHz", 2000),
    ("4 kHz", 4000),
    ("8 kHz", 8000),
    ("12 kHz", 12000),
    # Bereich, den BirdNET (48 kHz) auswertet; bei 96-kHz-Aufnahmen
    # (AudioMoth) zeigt „alles“ bis 48 kHz fast nur Rauschen
    ("24 kHz", 24000),
    ("alles", 0),
]
SPECTROGRAM_DEFAULT_MAX_FREQUENCY = 8000

# Rauschen ausgleichen: Rauschteppich je Frequenz abziehen (Standard: an).
# Gleichmäßiges Rauschen (Wind, Verkehr, Elektronik) wird dadurch überall
# gleich hell, auch wenn es im tiefen Bereich lauter ist als ein Eulenruf.
SPECTROGRAM_DEFAULT_DENOISE = True

# Kontrast: Spanne zwischen leisester und lautester Farbe in dB
SPECTROGRAM_MIN_RANGE_DB = 30.0
SPECTROGRAM_MAX_RANGE_DB = 80.0

# Leise = weiß, laut = dunkelblau (ein Farbton, hell -> dunkel; druckt gut)
SPECTROGRAM_CMAP = LinearSegmentedColormap.from_list(
    "birdnet_blue",
    ["#ffffff", "#cde2fb", "#86b6ef", "#3987e5", "#1c5cab", "#0d366b"],
)

# PNG-Export des Spektrogramms: feste Größe in Textbreite (A4), 300 dpi
EXPORT_SIZE_CM = (16.0, 8.0)

PLAYBACK_LINE_COLOR = "#eb6834"
TEXT_COLOR = "#0b0b0b"
TEXT_SECONDARY_COLOR = "#52514e"
AXIS_COLOR = "#c3c2b7"

# ------------------------------------------------------------
# Referenzruf von xeno-canto
# ------------------------------------------------------------

XENO_CANTO_API_URL = "https://xeno-canto.org/api/3/recordings"
XENO_CANTO_ACCOUNT_URL = "https://xeno-canto.org/account"
XENO_CANTO_USER_AGENT = "BirdNET-CSV-Player/1.0"

# Auswahl der Lautäußerung (Anzeige, xeno-canto-Suchbegriff für type:)
REFERENCE_TYPES = [
    ("alle Laute", ""),
    ("Ruf (call)", "call"),
    ("Gesang (song)", "song"),
]

# Länge des Referenzausschnitts in Sekunden (= BirdNET-Segmentlänge)
REFERENCE_EXCERPT_SECONDS = 3.0

# So viele Aufnahmen stehen pro Art zur Auswahl
REFERENCE_MAX_CANDIDATES = 10

# Von langen Aufnahmen wird nur der Anfang ausgewertet
REFERENCE_MAX_ANALYSIS_SECONDS = 120.0

# Suchergebnisse werden so lange zwischengespeichert, Audiodateien dauerhaft
REFERENCE_SEARCH_MAX_AGE_DAYS = 30

# Frequenzen unter dieser Grenze (Wind, Verkehr) zählen bei der Suche nach
# dem Ruf nicht mit
REFERENCE_MIN_FREQUENCY = 150.0

# Overlay: Himbeerrot – hebt sich vom blauen Spektrogramm und der orangen
# Abspiellinie ab
REFERENCE_COLOR = "#c2185b"

# Overlay-Kontur: halber Pegel des Rufs über dem Rauschteppich, mindestens
# REFERENCE_CONTOUR_MIN_DB (sonst würde in ruhigen Aufnahmen Rauschen umrandet)
REFERENCE_CONTOUR_LEVEL = 0.5
REFERENCE_CONTOUR_MIN_DB = 10.0

# Ab dieser Mausbewegung (Pixel) ist ein Klick ein Ziehen
DRAG_THRESHOLD_PIXELS = 4

REFERENCE_QUALITY_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}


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

    parts = split_path_parts(filename)
    match = AUDIOMOTH_REGEX.search(parts[-1] if parts else "")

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


# ============================================================
# BTO Acoustic Pipeline: Export in BirdNET-Spalten umrechnen
# ============================================================

# Spalten, an denen ein BTO-Export erkannt wird
BTO_REQUIRED_COLUMNS = [
    "ORIGINAL FILE NAME",
    "SCIENTIFIC NAME",
    "ENGLISH NAME",
    "SCORE",
    "ACTUAL DATE",
    "TIME",
]

# Die BTO Pipeline bewertet je nach Klassifikator 3- oder 4-Sekunden-Abschnitte.
# Die Länge wird aus den Abständen der Erkennungen zum Dateistart abgeleitet;
# ist sie daraus nicht eindeutig, gilt dieser Wert.
BTO_SEGMENT_CHOICES = (3.0, 4.0)
BTO_DEFAULT_SEGMENT_SECONDS = 4.0


# Deutsche Artnamen (wissenschaftlicher Name -> deutscher Name) für Exporte,
# die nur englische Namen enthalten. Liegt neben diesem Skript und lässt sich
# um weitere Arten ergänzen; Zeilen mit "#" sind Kommentare.
GERMAN_NAMES_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "artnamen_de.csv"
)

_german_names = None


def species_key(scientific_name):
    return " ".join(str(scientific_name).split()).casefold()


def german_names():
    """Tabelle der deutschen Artnamen (einmal gelesen; leer, falls sie fehlt)."""

    global _german_names

    if _german_names is None:
        try:
            table = pd.read_csv(
                GERMAN_NAMES_FILE,
                dtype=str,
                comment="#",
                skip_blank_lines=True,
                encoding="utf-8-sig",
            ).dropna()
            _german_names = {
                species_key(scientific): german.strip()
                for scientific, german in table.iloc[:, :2].itertuples(index=False)
            }
        except (OSError, ValueError, pd.errors.ParserError):
            _german_names = {}

    return _german_names


# Zeichensätze, in denen CSVs gelesen werden: UTF-8 (BirdNET, BTO, dieser
# Player) und Windows-1252 (Excel unter Windows speichert „CSV (Trennzeichen-
# getrennt)“ so). Latin-1 als Rückfall liest jede Datei.
CSV_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")

CSV_SEPARATORS = (",", ";", "\t")

_DECIMAL_COMMA_REGEX = re.compile(r"^\s*[+-]?\d+(,\d+)?\s*$")


def decode_csv_bytes(data):
    """Bytes -> (Text, Zeichensatz) nach CSV_ENCODINGS."""

    for encoding in CSV_ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    return data.decode("utf-8", "replace"), "utf-8"


def guess_csv_separator(text):
    """
    Trennzeichen aus der Kopfzeile: Komma (BirdNET), Semikolon (Excel mit
    deutschen Ländereinstellungen) oder Tabulator.
    """

    header = next((line for line in text.splitlines() if line.strip()), "")

    # Text in Anführungszeichen zählt nicht mit ("Start (s)" ist harmlos,
    # aber z. B. "Kohlmeise, Männchen" nicht)
    header = re.sub(r'"[^"]*"', "", header)

    counts = {sep: header.count(sep) for sep in CSV_SEPARATORS}
    best = max(CSV_SEPARATORS, key=lambda sep: counts[sep])

    return best if counts[best] else ","


def fix_decimal_commas(df):
    """
    Spalten mit Dezimalkomma („0,85“, wie Excel sie deutsch speichert) in
    Zahlen umwandeln. Nur Spalten, die vollständig aus solchen Zahlen
    bestehen, damit Text mit Kommas unverändert bleibt.
    """

    for column in df.columns:

        # object (pandas < 3) oder str (pandas 3)
        if (pd.api.types.is_numeric_dtype(df[column])
                or pd.api.types.is_datetime64_any_dtype(df[column])):
            continue

        values = df[column].dropna().astype(str)
        values = values[values.str.strip() != ""]

        if values.empty or not values.str.contains(",").any():
            continue

        if not values.map(lambda v: bool(_DECIMAL_COMMA_REGEX.match(v))).all():
            continue

        df[column] = pd.to_numeric(
            df[column].map(
                lambda v: str(v).strip().replace(",", ".") if isinstance(v, str) else v
            ),
            errors="coerce",
        )

    return df


def read_detection_csv(filename):
    """
    Ergebnis-CSV lesen, egal ob von BirdNET/BTO (UTF-8, Komma) oder nach
    dem Bearbeiten in Excel unter Windows oder macOS gespeichert
    (Windows-1252, Semikolon, Dezimalkomma).
    """

    with open(filename, "rb") as f:
        text, _encoding = decode_csv_bytes(f.read())

    separator = guess_csv_separator(text)
    df = pd.read_csv(io.StringIO(text), sep=separator)

    # Excel hängt gern leere Spalten („Unnamed: 7“) und Zeilen an
    df = df.loc[:, ~(df.columns.astype(str).str.startswith("Unnamed:") & df.isna().all())]
    df = df.dropna(how="all")
    df.columns = [str(c).strip() for c in df.columns]

    return fix_decimal_commas(df)


def is_bto_export(df):
    columns = {str(c).strip().upper() for c in df.columns}
    return all(c in columns for c in BTO_REQUIRED_COLUMNS)


def bto_segment_seconds(offsets):
    """Segmentlänge (3 oder 4 s), zu deren Raster alle Startzeiten passen."""

    offsets = [o for o in offsets if not math.isnan(o)]

    fitting = [
        length
        for length in BTO_SEGMENT_CHOICES
        if all(abs(o / length - round(o / length)) < 1e-6 for o in offsets)
    ]

    if len(fitting) == 1:
        return fitting[0]

    return BTO_DEFAULT_SEGMENT_SECONDS


def convert_bto_export(raw):
    """
    BTO-Export in die Spalten einer BirdNET-CSV umrechnen.

    Der BTO-Export nennt statt des Segments die Uhrzeit der Erkennung
    (ACTUAL DATE + TIME). Der Segmentbeginn ergibt sich als Abstand zur
    Startzeit im AudioMoth-Dateinamen. Die BTO-Spalten bleiben erhalten.
    Der deutsche Artname kommt aus artnamen_de.csv; fehlt die Art dort,
    bleibt der englische Name stehen.
    Rückgabe: (DataFrame, Segmentlänge, Anzahl Zeilen ohne Startzeit,
    Arten ohne deutschen Namen).
    """

    df = raw.copy()
    df.columns = [str(c).strip().upper() for c in df.columns]

    def text(column):
        return df[column].fillna("").astype(str).str.strip()

    detection_time = pd.to_datetime(
        text("ACTUAL DATE") + " " + text("TIME"),
        format="%d/%m/%Y %H:%M:%S",
        errors="coerce",
    )
    file_start = extract_audiomoth_datetimes(text("ORIGINAL FILE NAME"))

    offsets = (detection_time - file_start).dt.total_seconds()
    offsets = offsets.where(offsets >= 0)

    segment = bto_segment_seconds(offsets.tolist())
    without_start = int(offsets.isna().sum())

    # Ohne Dateistart (kein AudioMoth-Name) ab Dateibeginn abspielen
    start = offsets.fillna(0.0)

    # Deutscher Name, sonst englischer Name
    names = german_names()
    scientific = text("SCIENTIFIC NAME")
    german = scientific.map(lambda name: names.get(species_key(name), ""))
    english = text("ENGLISH NAME")
    common = german.where(german != "", english)

    untranslated = sorted(set(english[(german == "") & (english != "")]))

    result = pd.DataFrame(
        {
            "Start (s)": start,
            "End (s)": start + segment,
            "Scientific name": scientific,
            "Common name": common,
            "Confidence": pd.to_numeric(df["SCORE"], errors="coerce"),
            "File": df["ORIGINAL FILE NAME"],
        }
    )

    # Originalspalten (z. B. WARNINGS, CALL TYPE, Koordinaten) mitführen
    for column in raw.columns:
        if column not in result.columns:
            result[column] = raw[column].values

    return result, segment, without_start, untranslated


def is_missing(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


def read_wav_comment(filename):
    """
    Kommentar (ICMT) aus dem LIST/INFO-Chunk einer WAV-Datei, bei AudioMoth z. B.
    "Recorded at 19:01:00 27/02/2026 (UTC+1) by AudioMoth 24E1440163FA459B …".
    Leerer Text, wenn es keinen gibt.
    """

    try:
        with open(filename, "rb") as f:

            header = f.read(12)

            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return ""

            while True:

                chunk = f.read(8)

                if len(chunk) < 8 or chunk[:4] == b"data":
                    return ""

                size = struct.unpack("<I", chunk[4:])[0]

                if chunk[:4] != b"LIST":
                    f.seek(size + (size & 1), 1)
                    continue

                body = f.read(size + (size & 1))
                pos = 4 if body[:4] == b"INFO" else len(body)

                while pos + 8 <= len(body):
                    sub_id = body[pos:pos + 4]
                    sub_size = struct.unpack("<I", body[pos + 4:pos + 8])[0]
                    if sub_id == b"ICMT":
                        text = body[pos + 8:pos + 8 + sub_size].split(b"\0")[0]
                        return text.decode("latin-1").strip()
                    pos += 8 + sub_size + (sub_size & 1)

    except (OSError, struct.error):
        return ""


AUDIOMOTH_TIMEZONE_REGEX = re.compile(r"\((UTC(?:[+-]\d{1,2}(?::\d{2})?)?)\)")


def audiomoth_timezone(filename):
    """Zeitzone der Uhrzeit im AudioMoth-Dateinamen ("UTC", "UTC+1" …) oder ""."""

    match = AUDIOMOTH_TIMEZONE_REGEX.search(read_wav_comment(filename))
    return match.group(1) if match else ""


DATE_FOLDER_REGEX = re.compile(r"^\d{8}$")


def recorder_name(path):
    """
    Ordnername des Rekorders bzw. Standorts aus dem Pfad, Tagesordner werden
    übersprungen: …/MOTTE1/20260227/x.WAV -> "MOTTE1".
    """

    parts = split_path_parts(path)[:-1]

    while parts and DATE_FOLDER_REGEX.match(parts[-1]):
        parts.pop()

    return parts[-1] if parts else ""


# ============================================================
# Standort des Recorders, Sonnenauf- und -untergang
# ============================================================

# Standortdatei neben der CSV: "<CSV-Name>.standorte.json", je Recorder
# (Ordnername, z. B. MOTTE1) Breite, Länge und Zeitzone der Dateinamen:
# {"MOTTE1": {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"}}
LOCATION_FILE_SUFFIX = ".standorte.json"

# AudioMoth schreibt ohne Einstellung UTC in die Dateinamen
DEFAULT_FILE_TIMEZONE = "UTC"

# Spalten zur Sonne: Anzeige (näherer Bezug) und Werte in Minuten
SUN_COLUMN = "Sonne"
SUN_AFTER_SUNSET_COLUMN = "Min. nach SU"
SUN_BEFORE_SUNRISE_COLUMN = "Min. vor SA"
# Ortszeit (wie die Dateinamen) von Sonnenuntergang und -aufgang der Nacht
SUNSET_COLUMN = "Sonnenuntergang"
SUNRISE_COLUMN = "Sonnenaufgang"
SUN_COLUMNS = [
    SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN, SUNSET_COLUMN, SUNRISE_COLUMN,
]

# Sonnenmittelpunkt 50 Bogenminuten unter dem Horizont (Refraktion und
# Sonnenradius) – wie in Kalendern und Wetterdiensten
SUN_ALTITUDE = -0.833


def location_file_path(csv_path):
    return os.path.splitext(csv_path)[0] + LOCATION_FILE_SUFFIX


def read_location_file(path):
    """Standorte aus der Datei ({} wenn es keine gibt). Ungültige Einträge entfallen."""

    if not os.path.exists(path):
        return {}

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    locations = {}

    for recorder, entry in (data.items() if isinstance(data, dict) else ()):
        try:
            lat = float(entry["lat"])
            lon = float(entry["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        timezone = str(entry.get("timezone") or DEFAULT_FILE_TIMEZONE)
        locations[str(recorder)] = {"lat": lat, "lon": lon, "timezone": timezone}

    return locations


def write_location_file(path, locations):
    """Atomar schreiben; keine Standorte -> Datei entfernen."""

    if not locations:
        if os.path.exists(path):
            os.remove(path)
        return

    temporary = path + ".tmp"

    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(locations, f, ensure_ascii=False, indent=2, sort_keys=True)

    os.replace(temporary, path)


UTC_OFFSET_REGEX = re.compile(r"^\s*(?:UTC|GMT)?\s*(?:([+-−])\s*(\d{1,2})(?::?(\d{2}))?)?\s*$", re.I)


def parse_utc_offset(text):
    """„UTC“, „UTC+1“, „UTC+05:30“, „+2“ -> timedelta; None, wenn unlesbar."""

    match = UTC_OFFSET_REGEX.match(str(text or ""))

    if not match or not str(text).strip():
        return None

    sign, hours, minutes = match.groups()

    if sign is None:
        return timedelta(0)

    offset = timedelta(hours=int(hours), minutes=int(minutes or 0))

    if offset > timedelta(hours=14):
        return None

    return -offset if sign in "-−" else offset


def format_utc_offset(offset):
    """timedelta -> „UTC“, „UTC+1“, „UTC+5:30“."""

    minutes = int(round(offset.total_seconds() / 60))

    if minutes == 0:
        return "UTC"

    sign = "+" if minutes > 0 else "-"
    hours, rest = divmod(abs(minutes), 60)

    return f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")


_NUMBER = r"[+-]?\d{1,3}(?:[.,]\d+)?"
_DMS_REGEX = re.compile(
    r"(\d{1,3})\s*[°º]\s*(?:(\d{1,2}(?:[.,]\d+)?)\s*['′’]\s*)?"
    r"(?:(\d{1,2}(?:[.,]\d+)?)\s*(?:\"|″|''|”)\s*)?([NSEOW])",
    re.I,
)


def _float(text):
    return float(text.replace(",", "."))


def parse_coordinates(text):
    """
    Koordinaten aus Text oder Kartenlink -> (Breite, Länge) oder None.

    Versteht u. a. „48.137, 11.575“, „48,137 11,575“, „48,137; 11,575“,
    „48°08'13"N 11°34'30"E“ sowie Links von Google Maps („@48.137,11.575,15z“,
    „?q=48.137,11.575“) und OpenStreetMap („#map=15/48.137/11.575“,
    „mlat=…&mlon=…“).
    """

    text = str(text or "").strip()

    if not text:
        return None

    candidates = []

    # OpenStreetMap
    match = re.search(r"mlat=(" + _NUMBER + r").*?mlon=(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))
    match = re.search(r"map=\d+(?:\.\d+)?/(" + _NUMBER + ")/(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))

    # Google Maps
    match = re.search(r"@(" + _NUMBER + r"),(" + _NUMBER + r")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))
    match = re.search(r"[?&](?:q|query|ll|center)=(" + _NUMBER + r")(?:,|%2C)\s*(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))

    # Grad, Minuten, Sekunden mit Himmelsrichtung
    dms = _DMS_REGEX.findall(text)
    if len(dms) == 2:
        values = {}
        for degrees, minutes, seconds, direction in dms:
            value = int(degrees) + _float(minutes or "0") / 60 + _float(seconds or "0") / 3600
            direction = direction.upper()
            if direction in "SW":
                value = -value
            values["lat" if direction in "NS" else "lon"] = value
        if len(values) == 2:
            candidates.append((values["lat"], values["lon"]))

    # Zwei Dezimalzahlen: mit Punkt (Komma trennt), mit Komma (Leerzeichen
    # oder Semikolon trennt)
    if not candidates:
        match = re.fullmatch(
            r"\(?\s*([+-]?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*([+-]?\d{1,3}(?:\.\d+)?)\s*\)?", text
        )
        if not match:
            match = re.fullmatch(
                r"\s*([+-]?\d{1,3}(?:,\d+)?)\s*(?:;|\s)\s*([+-]?\d{1,3}(?:,\d+)?)\s*", text
            )
        if match:
            candidates.append((match.group(1), match.group(2)))

    for lat, lon in candidates:
        try:
            lat = _float(lat) if isinstance(lat, str) else float(lat)
            lon = _float(lon) if isinstance(lon, str) else float(lon)
        except ValueError:
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon

    return None


def format_coordinates(lat, lon):
    return f"{lat:.5f}, {lon:.5f}"


def _julian_day(day):
    """Julianisches Datum um 0 Uhr UTC des Tages."""
    return day.toordinal() + 1721424.5


def _sun_declination_equation_of_time(julian_day):
    """Deklination (Grad) und Zeitgleichung (Minuten) nach NOAA."""

    t = (julian_day - 2451545.0) / 36525.0

    mean_longitude = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)

    m = math.radians(mean_anomaly)
    center = (
        math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2 * m) * (0.019993 - 0.000101 * t)
        + math.sin(3 * m) * 0.000289
    )

    omega = math.radians(125.04 - 1934.136 * t)
    apparent_longitude = math.radians(mean_longitude + center - 0.00569 - 0.00478 * math.sin(omega))

    mean_obliquity = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    obliquity = math.radians(mean_obliquity + 0.00256 * math.cos(omega))

    declination = math.degrees(math.asin(math.sin(obliquity) * math.sin(apparent_longitude)))

    y = math.tan(obliquity / 2) ** 2
    l0 = math.radians(mean_longitude)
    equation_of_time = 4 * math.degrees(
        y * math.sin(2 * l0)
        - 2 * eccentricity * math.sin(m)
        + 4 * eccentricity * y * math.sin(m) * math.cos(2 * l0)
        - 0.5 * y * y * math.sin(4 * l0)
        - 1.25 * eccentricity * eccentricity * math.sin(2 * m)
    )

    return declination, equation_of_time


def _sun_event_minutes(day, lat, lon, rising):
    """Minuten nach 0 Uhr UTC für Aufgang/Untergang; None bei Polartag/-nacht."""

    minutes = 720.0

    for _ in range(3):
        declination, equation_of_time = _sun_declination_equation_of_time(
            _julian_day(day) + minutes / 1440
        )
        phi = math.radians(lat)
        delta = math.radians(declination)
        cos_hour_angle = (
            math.sin(math.radians(SUN_ALTITUDE)) - math.sin(phi) * math.sin(delta)
        ) / (math.cos(phi) * math.cos(delta))

        if not -1 <= cos_hour_angle <= 1:
            return None

        hour_angle = math.degrees(math.acos(cos_hour_angle))
        if rising:
            hour_angle = -hour_angle
        minutes = 720 - 4 * (lon - hour_angle) - equation_of_time

    return minutes


def sun_times_utc(day, lat, lon):
    """
    Sonnenaufgang und -untergang eines Kalendertags (datetime.date) in UTC
    als datetime ohne Zeitzone; None bei Polartag bzw. Polarnacht.
    Genauigkeit etwa eine Minute (NOAA-Verfahren).
    """

    midnight = datetime(day.year, day.month, day.day)
    result = []

    for rising in (True, False):
        minutes = _sun_event_minutes(day, lat, lon, rising)
        result.append(None if minutes is None else midnight + timedelta(minutes=minutes))

    return tuple(result)


def format_sun_offset(minutes, event):
    """(45, "SU") -> „SU +0:45“, (-80, "SA") -> „SA −1:20“."""

    total = int(round(minutes))
    sign = "+" if total >= 0 else "−"
    hours, rest = divmod(abs(total), 60)

    return f"{event} {sign}{hours}:{rest:02d}"


def sun_columns(times, recorders, locations):
    """
    Sonnenbezug je Erkennung.

    times: Rufzeit (Ortszeit der Dateinamen, ohne Zeitzone), recorders:
    Recorder je Zeile, locations: {Recorder: {"lat", "lon", "timezone"}}.
    Bezug ist die Nacht von 12 bis 12 Uhr: Sonnenuntergang am Abend,
    Sonnenaufgang am Morgen danach.

    Rückgabe: DataFrame mit SUN_COLUMN (Text, näherer Bezug),
    SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN (Minuten, positiv =
    nach Untergang bzw. vor Aufgang), SUNSET_COLUMN, SUNRISE_COLUMN.
    """

    count = len(times)
    text = [""] * count
    after_sunset = np.full(count, np.nan)
    before_sunrise = np.full(count, np.nan)
    sunsets = [pd.NaT] * count
    sunrises = [pd.NaT] * count

    times = pd.Series(pd.to_datetime(times, errors="coerce")).reset_index(drop=True)
    recorders = pd.Series(recorders).reset_index(drop=True)
    nights = (times - pd.Timedelta(hours=12)).dt.date

    cache = {}

    for i in range(count):

        time = times.iat[i]
        location = locations.get(recorders.iat[i])

        if pd.isna(time) or not location:
            continue

        offset = parse_utc_offset(location.get("timezone"))
        if offset is None:
            continue

        night = nights.iat[i]
        key = (location["lat"], location["lon"], offset, night)

        if key not in cache:
            _rise, sunset = sun_times_utc(night, location["lat"], location["lon"])
            sunrise, _set = sun_times_utc(night + timedelta(days=1), location["lat"], location["lon"])
            cache[key] = (
                None if sunset is None else pd.Timestamp(sunset + offset),
                None if sunrise is None else pd.Timestamp(sunrise + offset),
            )

        sunset, sunrise = cache[key]

        if sunset is not None:
            after_sunset[i] = (time - sunset).total_seconds() / 60
            sunsets[i] = sunset
        if sunrise is not None:
            before_sunrise[i] = (sunrise - time).total_seconds() / 60
            sunrises[i] = sunrise

        if sunset is not None and (
            sunrise is None or abs(after_sunset[i]) <= abs(before_sunrise[i])
        ):
            text[i] = format_sun_offset(after_sunset[i], "SU")
        elif sunrise is not None:
            text[i] = format_sun_offset(-before_sunrise[i], "SA")

    return pd.DataFrame({
        SUN_COLUMN: text,
        SUN_AFTER_SUNSET_COLUMN: np.round(after_sunset, 1),
        SUN_BEFORE_SUNRISE_COLUMN: np.round(before_sunrise, 1),
        SUNSET_COLUMN: pd.to_datetime(pd.Series(sunsets, dtype="object")),
        SUNRISE_COLUMN: pd.to_datetime(pd.Series(sunrises, dtype="object")),
    })


# Spalten der Prüfung der Erkennungen: "Prüfung" ist leer (= ungeprüft) oder
# "bestätigt" / "falsch" / "unsicher", dazu ggf. eine korrigierte Art.
# Fehlen die Spalten, gilt die Erkennung als ungeprüft.
REVIEW_STATUS_COLUMN = "Prüfung"
REVIEW_CORRECTED_COLUMN = "Korrigierte Art"


def review_status_text(row):
    """Prüfstatus einer Tabellenzeile als Text, z. B. "falsch, korrigiert: Waldohreule"."""

    def text(column):
        value = row.get(column, "")
        return "" if is_missing(value) else str(value).strip()

    status = text(REVIEW_STATUS_COLUMN) or "ungeprüft"
    corrected = text(REVIEW_CORRECTED_COLUMN)

    return f"{status}, korrigiert: {corrected}" if corrected else status


# ============================================================
# WAV-Dateien suchen / neu zuordnen
# ============================================================

def split_path_parts(path):
    """Pfad in Bestandteile zerlegen (macOS-, Linux- und Windows-Pfade)."""

    return [part for part in re.split(r"[\\/]+", str(path)) if part]


# Ordner, die Windows bzw. macOS selbst auf Speicherkarten anlegen
SYSTEM_DIRECTORIES = {"system volume information", "$recycle.bin", "found.000"}


def is_hidden_directory(parent, name):
    """
    Versteckter Ordner: Name mit Punkt (macOS, Linux), Windows-Attribut
    „versteckt“/„System“ oder ein bekannter Systemordner wie
    „System Volume Information“ auf der Speicherkarte.
    """

    if name.startswith(".") or name.lower() in SYSTEM_DIRECTORIES:
        return True

    if IS_WINDOWS:
        try:
            attributes = os.stat(os.path.join(parent, name)).st_file_attributes
        except (OSError, AttributeError):
            return False
        return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))

    return False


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
        subdirs[:] = [d for d in subdirs if not is_hidden_directory(directory, d)]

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


def build_review_table(df, files, unmatched=None):
    """
    Alle geprüften oder kommentierten Erkennungen als Tabelle für die Prüfdatei.

    files: Dateipfad je Zeile von df, so wie er in der zugehörigen CSV steht
    (beim Datensatz-Export also der neue, relative Pfad).
    """

    rows = df.loc[(df[REVIEW_COLUMNS] != "").any(axis=1)]
    positions = df.index.get_indexer(rows.index)

    table = pd.DataFrame({
        "File": [files[position] for position in positions],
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
# Auswahl nach Prüfung (Diagramm und Datensatz-Export)
# ============================================================

# Standard: alles außer „falsch“
DEFAULT_STATUSES = frozenset({STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE})


def statuses_to_text(statuses):
    """Prüfstatus für QSettings, z. B. "bestätigt,unsicher,ungeprüft"."""
    return ",".join(STATUS_LABELS[s] for s in STATUS_LABELS if s in statuses)


def statuses_from_text(text):
    """Gegenstück zu statuses_to_text; None, wenn nichts Gültiges drinsteht."""

    labels = {label: status for status, label in STATUS_LABELS.items()}
    parsed = {labels[t] for t in str(text or "").split(",") if t in labels}

    return parsed or None


def effective_detections(df, use_corrected):
    """
    Art und Prüfstatus, für die eine Erkennung zählt.

    Mit use_corrected zählt eine Erkennung mit korrigierter Art für die
    korrigierte Art; eine als „falsch“ markierte Erkennung mit korrigierter
    Art gilt dabei als bestätigt (die tatsächliche Art wurde ja bestimmt).

    Rückgabe: (Art, Prüfstatus) als Series.
    """

    species = df["Common name"].fillna("").astype(str)
    status = df[REVIEW_COLUMN]

    if use_corrected:
        corrected = df[CORRECTED_COLUMN]
        has_corrected = corrected != ""
        species = species.where(~has_corrected, corrected)
        status = status.where(
            ~(has_corrected & (status == STATUS_REJECTED)), STATUS_CONFIRMED
        )

    return species, status


def review_mask(df, status, statuses, min_confidence, max_confidence=1.0):
    """
    Erkennungen mit einem der gewählten Prüfstatus und einer Confidence von
    min_confidence bis max_confidence (Grenzen eingeschlossen). Der
    Confidence-Bereich gilt nicht für bestätigte Erkennungen.
    """

    confidence = df["Confidence"].fillna(0)
    confident = (confidence >= min_confidence) & (confidence <= max_confidence)

    return status.isin(statuses) & (confident | (status == STATUS_CONFIRMED))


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

        # Sonne: sortiert nach Minuten seit Sonnenuntergang, Tooltip mit
        # Untergang und Aufgang
        self._sun = self._headers.index(SUN_COLUMN) if SUN_COLUMN in self._headers else None
        self._sun_sort = (
            self._headers.index(SUN_AFTER_SUNSET_COLUMN)
            if SUN_AFTER_SUNSET_COLUMN in self._headers else None
        )
        self._sun_times = [
            self._headers.index(c) for c in (SUNSET_COLUMN, SUNRISE_COLUMN)
            if c in self._headers
        ]

        # Markierung „⚠ nicht auf der Artenliste“ (Plausibilität)
        self._flag_column = None
        self._flagged = frozenset()
        self._flag_tooltip = ""

    def set_flags(self, column, rows, tooltip=""):
        """Zeilen markieren, deren Art nicht auf der Artenliste steht."""

        self._flag_column = column
        self._flagged = frozenset(rows)
        self._flag_tooltip = tooltip

        if self._row_count and column is not None:
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

    def is_flagged(self, row):
        return row in self._flagged

    def flagged_count(self):
        return len(self._flagged)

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

        if column == self._flag_column and index.row() in self._flagged:
            if role == Qt.DisplayRole:
                return "⚠ " + ("" if is_missing(value) else str(value))
            if role == Qt.ForegroundRole:
                return QColor(PLAUSIBILITY_COLOR)
            if role == Qt.ToolTipRole:
                return self._flag_tooltip

        if role == Qt.DisplayRole:
            if column == self._status:
                return REVIEW_DISPLAY.get(value, value)
            return "" if is_missing(value) else str(value)

        if role == Qt.EditRole:
            return "" if is_missing(value) else str(value)

        if role == SORT_ROLE:
            if column == self._status:
                return REVIEW_SORT_ORDER.get(value, len(REVIEW_SORT_ORDER))
            if column == self._sun and self._sun_sort is not None:
                value = self._columns[self._sun_sort][index.row()]
            # None landet beim Sortieren immer am Ende
            return None if is_missing(value) else value

        if role == Qt.ForegroundRole and column == self._status:
            color = REVIEW_COLORS.get(value)
            return QColor(color) if color else None

        if role == Qt.ToolTipRole and column in self._editable and value:
            return str(value)

        if role == Qt.ToolTipRole and column == self._sun and value and len(self._sun_times) == 2:
            sunset, sunrise = (self._columns[c][index.row()] for c in self._sun_times)
            parts = []
            if not pd.isna(sunset):
                parts.append(f"Sonnenuntergang {sunset:%d.%m. %H:%M}")
            if not pd.isna(sunrise):
                parts.append(f"Sonnenaufgang {sunrise:%d.%m. %H:%M}")
            return "\n".join(parts) + "\n(Uhrzeit wie in den Dateinamen)"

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

    def set_values(self, changes):
        """
        Mehrere Werte auf einmal setzen, ohne valueChanged je Zelle
        (Sammelbewertung, Rückgängig). changes: [(Zeile, Spalte, Wert)].
        """

        columns = set()

        for row, column, value in changes:
            self._columns[column][row] = value
            columns.add(column)

        for column in columns:
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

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
            if section == self._sun:
                return (
                    "Zeit zum näheren Sonnenereignis der Nacht:\n"
                    "SU = Sonnenuntergang, SA = Sonnenaufgang (+ danach, − davor)"
                )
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
    ohne Groß-/Kleinschreibung), nach Prüfstatus und nach einem
    Confidence-Bereich (von … bis, jeweils einschließlich).

    Optional nur die besten N Erkennungen je Art (höchste Confidence) –
    unter den Zeilen, die die übrigen Filter durchlassen. Als Art zählt
    die korrigierte Art, falls eingetragen, sonst die BirdNET-Art.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self._species_text = ""
        self._species_columns = []
        self._review_status = None  # None = alle
        self._review_column = None
        self._flagged_only = False
        self._confidence_column = None
        self._confidence_range = (0.0, 1.0)
        self._top_n = 0             # 0 = alle
        self._top_rows = None       # Zwischenspeicher: Zeilen unter den besten N

    def set_columns(self, species_columns, review_column, confidence_column=None):
        self._species_columns = list(species_columns)
        self._review_column = review_column
        self._confidence_column = confidence_column
        self._refilter()

    def set_confidence_range(self, minimum, maximum):
        """Nur Erkennungen mit minimum <= Confidence <= maximum."""
        self._confidence_range = (float(minimum), float(maximum))
        self._refilter()

    def confidence_filter_active(self):
        return self._confidence_range != (0.0, 1.0)

    def set_species_text(self, text):
        self._species_text = text.strip().casefold()
        self._refilter()

    def set_review_status(self, status):
        self._review_status = status
        self._refilter()

    def set_flagged_only(self, flagged_only):
        """Nur Erkennungen von Arten, die nicht auf der Artenliste stehen."""
        self._flagged_only = bool(flagged_only)
        self._refilter()

    def set_top_n(self, count):
        """Nur die count besten Erkennungen je Art zeigen (0 = alle)."""
        self._top_n = max(0, int(count or 0))
        self._refilter()

    def top_n(self):
        return self._top_n

    def setSourceModel(self, model):
        old = self.sourceModel()

        if old is not None:
            try:
                old.dataChanged.disconnect(self._source_changed)
            except TypeError:
                pass

        self._top_rows = None
        super().setSourceModel(model)

        if model is not None:
            model.dataChanged.connect(self._source_changed)

    def _refilter(self):
        self._top_rows = None
        self.invalidateFilter()

    def _source_changed(self, *_args):
        """
        Prüfung oder korrigierte Art geändert: Die besten N können sich
        verschieben (andere Art, Prüffilter) – nur dann neu filtern.
        """

        if not self._top_n or self._top_rows is None:
            return

        top_rows = self._compute_top_rows()

        if top_rows != self._top_rows:
            self._top_rows = top_rows
            self.invalidateFilter()

    def species_of(self, source_row):
        """Art einer Zeile: korrigierte Art, sonst BirdNET-Art."""

        model = self.sourceModel()

        for column in reversed(self._species_columns):
            value = model.raw_value(source_row, column)
            if not is_missing(value) and str(value).strip():
                return str(value)

        return ""

    def confidence_of(self, source_row):
        if self._confidence_column is None:
            return 0.0

        value = self.sourceModel().raw_value(source_row, self._confidence_column)

        try:
            value = float(value)
        except (TypeError, ValueError):
            return float("-inf")

        return float("-inf") if np.isnan(value) else value

    def _compute_top_rows(self):
        model = self.sourceModel()
        best = {}

        for row in range(model.rowCount()):
            if self._base_accepts(row):
                best.setdefault(self.species_of(row), []).append(row)

        top_rows = set()

        for rows in best.values():
            # Bei gleicher Confidence gewinnt die frühere Zeile
            rows.sort(key=lambda row: (-self.confidence_of(row), row))
            top_rows.update(rows[: self._top_n])

        return frozenset(top_rows)

    def _base_accepts(self, source_row):
        model = self.sourceModel()

        if self._flagged_only and not model.is_flagged(source_row):
            return False

        if self._review_status is not None and self._review_column is not None:
            if model.raw_value(source_row, self._review_column) != self._review_status:
                return False

        if self._confidence_column is not None and self.confidence_filter_active():
            value = model.raw_value(source_row, self._confidence_column)
            minimum, maximum = self._confidence_range
            # Kleine Toleranz, damit z. B. 0,25 bei „ab 0,25“ sicher dabei ist
            if is_missing(value) or not (
                minimum - 1e-9 <= float(value) <= maximum + 1e-9
            ):
                return False

        if not self._species_text:
            return True

        for column in self._species_columns:
            value = model.raw_value(source_row, column)
            if not is_missing(value) and self._species_text in str(value).casefold():
                return True

        return False

    def filterAcceptsRow(self, source_row, source_parent):

        model = self.sourceModel()

        if model is None:
            return True

        if not self._top_n:
            return self._base_accepts(source_row)

        if self._top_rows is None:
            self._top_rows = self._compute_top_rows()

        return source_row in self._top_rows

    def lessThan(self, left, right):
        """
        Nach Art sortiert: innerhalb einer Art die beste Erkennung zuerst
        (auch bei absteigender Sortierung).
        """

        column = left.column()

        if self._species_columns and column == self._species_columns[0]:
            a = self.species_of(left.row()).casefold()
            b = self.species_of(right.row()).casefold()

            if a != b:
                return a < b

            ca, cb = self.confidence_of(left.row()), self.confidence_of(right.row())

            if ca != cb:
                higher_first = ca > cb
                return higher_first if self.sortOrder() == Qt.AscendingOrder else not higher_first

            return False

        return super().lessThan(left, right)


# ============================================================
# Confidence-Bereich (von … bis)
# ============================================================

class ConfidenceRangeWidget(QWidget):
    """
    Zwei Eingabefelder für einen Confidence-Bereich „von … bis …“.
    „von“ bleibt nie über „bis“: Wird eine Grenze über die andere hinaus
    verstellt, wird die andere mitgezogen.
    """

    rangeChanged = pyqtSignal(float, float)

    def __init__(self, minimum=0.0, maximum=1.0, label="Confidence von:",
                 tooltip="", keyboard_tracking=True, parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.min_spin = QDoubleSpinBox()
        self.max_spin = QDoubleSpinBox()

        for spin in (self.min_spin, self.max_spin):
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setDecimals(2)
            spin.setKeyboardTracking(keyboard_tracking)
            spin.setToolTip(
                tooltip or "Confidence-Bereich, Grenzen eingeschlossen\n"
                "(0,00 bis 1,00 = alle)"
            )

        self.set_range(minimum, maximum)

        self.min_spin.valueChanged.connect(lambda _v: self._changed(self.min_spin))
        self.max_spin.valueChanged.connect(lambda _v: self._changed(self.max_spin))

        if label:
            layout.addWidget(QLabel(label))
        layout.addWidget(self.min_spin)
        layout.addWidget(QLabel("bis:"))
        layout.addWidget(self.max_spin)

    def minimum(self):
        return self.min_spin.value()

    def maximum(self):
        return self.max_spin.value()

    def range(self):
        return self.minimum(), self.maximum()

    def set_range(self, minimum, maximum):
        minimum = min(max(float(minimum), 0.0), 1.0)
        maximum = min(max(float(maximum), minimum), 1.0)
        for spin, value in ((self.min_spin, minimum), (self.max_spin, maximum)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.rangeChanged.emit(*self.range())

    def _changed(self, edited):

        minimum, maximum = self.range()

        if minimum > maximum:
            # Die gerade nicht bearbeitete Grenze mitziehen
            other = self.min_spin if edited is self.max_spin else self.max_spin
            other.blockSignals(True)
            other.setValue(edited.value())
            other.blockSignals(False)

        self.rangeChanged.emit(*self.range())


# ============================================================
# Editor für „Korrigierte Art“
# ============================================================

class EditorDelegate(QStyledItemDelegate):
    """
    Zellen-Editor, in dem Enter die Eingabe bestätigt und die Leertaste ein
    Leerzeichen schreibt – statt das Fenster-Kürzel für die Wiedergabe
    auszulösen.
    """

    EDITOR_KEYS = (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape)

    def eventFilter(self, editor, event):

        if event.type() == QEvent.ShortcutOverride and event.key() in self.EDITOR_KEYS:
            event.accept()
            return True

        return super().eventFilter(editor, event)


class SpeciesDelegate(EditorDelegate):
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
    referenceKeyPressed = pyqtSignal()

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

        if key == Qt.Key_R:
            if not event.isAutoRepeat():
                self.referenceKeyPressed.emit()
            return

        super().keyPressEvent(event)


# ============================================================
# Dateimanager (Finder / Explorer / Linux-Dateimanager)
# ============================================================

def reveal_in_file_manager(filename):
    """Zeigt die Datei im Dateimanager und markiert sie, wenn möglich."""

    filename = os.path.abspath(filename)

    if IS_MACOS:
        subprocess.Popen(["open", "-R", filename])
        return

    if IS_WINDOWS:
        subprocess.Popen(["explorer", "/select," + os.path.normpath(filename)])
        return

    # Linux: freedesktop-Schnittstelle (Nautilus, Dolphin, Nemo, Thunar …),
    # sonst nur den Ordner öffnen
    try:
        from PyQt5.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

        interface = QDBusInterface(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            QDBusConnection.sessionBus(),
        )

        if interface.isValid():
            reply = interface.call(
                "ShowItems", [QUrl.fromLocalFile(filename).toString()], ""
            )
            if reply.type() != QDBusMessage.ErrorMessage:
                return
    except ImportError:
        pass

    open_folder(os.path.dirname(filename))


def open_folder(directory):
    """Öffnet einen Ordner im Dateimanager."""

    if not QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(directory))):
        raise OSError(f"Ordner konnte nicht geöffnet werden: {directory}")


# ============================================================
# Wiedergabe über QtMultimedia (macOS, Linux, Windows)
# ============================================================

class AudioError(Exception):
    """Datei kann nicht abgespielt werden (Meldung für die Statuszeile)."""


class WavStream(QIODevice):
    """
    Liefert einer QAudioOutput die PCM-Daten einer WAV-Datei ab einer
    Startposition – blockweise, auch stundenlange Aufnahmen werden also
    nicht ganz geladen. Gewandelt wird in 16 Bit und in die Kanalzahl und
    Abtastrate, die das Ausgabegerät annimmt (notfalls einfaches
    Umtasten, z. B. 96 kHz -> 48 kHz).
    """

    # höchstens so viele Frames je Lesevorgang
    CHUNK_FRAMES = 16384

    def __init__(self, filename, output_rate, output_channels, parent=None):

        super().__init__(parent)

        self.wav = wave.open(filename, "rb")
        self.rate = self.wav.getframerate()
        self.channels = self.wav.getnchannels()
        self.sample_width = self.wav.getsampwidth()
        self.total_frames = self.wav.getnframes()

        self.output_rate = int(output_rate)
        self.output_channels = int(output_channels)

        self.start_frame = 0
        self.output_frames = 0
        self.at_end = False

    def seek_seconds(self, seconds):
        """Nächster Lesevorgang beginnt bei seconds (Dateizeit)."""

        self.start_frame = min(max(0, int(round(seconds * self.rate))), self.total_frames)
        self.output_frames = 0
        self.at_end = self.start_frame >= self.total_frames

    def isSequential(self):
        return True

    def bytesAvailable(self):
        return (0 if self.at_end else self.CHUNK_FRAMES * 2) + super().bytesAvailable()

    def writeData(self, data):
        return -1

    def readData(self, max_size):

        bytes_per_frame = 2 * self.output_channels
        count = min(int(max_size) // bytes_per_frame, self.CHUNK_FRAMES)

        if count <= 0 or self.at_end:
            return b""

        try:
            frames = self._read_frames(count)
        except (OSError, EOFError, ValueError, wave.Error) as e:
            print("Audio error:", repr(e))
            frames = None

        if frames is None or not len(frames):
            self.at_end = True
            return b""

        self.output_frames += len(frames)

        pcm = np.clip(np.round(frames * 32767.0), -32768, 32767).astype("<i2")
        return pcm.tobytes()

    def _read_frames(self, count):

        if self.output_rate == self.rate:
            first = self.start_frame + self.output_frames
            last = min(first + count, self.total_frames)
            indices = None
        else:
            # Ausgabe-Frame k entspricht Datei-Frame k * rate / output_rate
            k = np.arange(self.output_frames, self.output_frames + count, dtype=np.int64)
            indices = self.start_frame + (k * self.rate) // self.output_rate
            indices = indices[indices < self.total_frames]
            if not len(indices):
                return None
            first, last = int(indices[0]), int(indices[-1]) + 1

        if first >= last:
            return None

        self.wav.setpos(first)
        frames = pcm_to_frames(
            self.wav.readframes(last - first), self.sample_width, self.channels
        )

        if indices is not None:
            frames = frames[np.minimum(indices - first, len(frames) - 1)]

        if frames.shape[1] != self.output_channels:
            mono = frames.mean(axis=1, keepdims=True)
            frames = np.repeat(mono, self.output_channels, axis=1)

        return frames

    def close(self):
        super().close()
        try:
            self.wav.close()
        except Exception:
            pass


def choose_audio_format(device, rate, channels):
    """16-Bit-PCM-Format, das das Gerät annimmt – möglichst mit rate/channels."""

    def make(sample_rate, channel_count):
        fmt = QAudioFormat()
        fmt.setCodec("audio/pcm")
        fmt.setSampleSize(16)
        fmt.setSampleType(QAudioFormat.SignedInt)
        fmt.setByteOrder(QAudioFormat.LittleEndian)
        fmt.setSampleRate(int(sample_rate))
        fmt.setChannelCount(int(channel_count))
        return fmt

    channels = 2 if channels >= 2 else 1
    nearest = device.nearestFormat(make(rate, channels))

    candidates = [(rate, channels), (rate, 3 - channels)]

    if nearest.sampleRate() > 0 and nearest.channelCount() > 0:
        candidates.append((nearest.sampleRate(), min(nearest.channelCount(), 2)))

    for fallback in (48000, 44100):
        candidates += [(fallback, channels), (fallback, 3 - channels)]

    for sample_rate, channel_count in candidates:
        fmt = make(sample_rate, channel_count)
        if device.isFormatSupported(fmt):
            return fmt

    return None


class PlaybackClock:
    """
    Gleichmäßige Abspielposition aus groben Messwerten.

    QAudioOutput meldet die Position nur in Sprüngen (je nach Treiber alle
    50 … 200 ms). Zwischen zwei Messungen läuft die Uhr mit der echten Zeit
    weiter und gleicht sich sanft an die Messung an. Sie läuft nie
    rückwärts; nur bei großen Abweichungen springt sie.
    """

    # so lange darf nach der letzten neuen Messung weitergerechnet werden
    # (danach hält die Uhr an, z. B. wenn die Ausgabe stockt)
    MAX_EXTRAPOLATION = 0.35

    # Anteil der Abweichung, der je Aufruf ausgeglichen wird
    CORRECTION = 0.15

    # größere Abweichungen werden sofort übernommen
    MAX_ERROR = 0.5

    def __init__(self, start=0.0):
        self.reset(start)

    def reset(self, start=0.0):
        self.start = float(start)
        self.value = float(start)
        self.time = None
        self.measured = None
        self.measured_time = None

    def update(self, measured, now):
        """Neuen Messwert (Sekunden) zur Zeit now (time.monotonic()) einrechnen."""

        measured = float(measured)

        if measured != self.measured:
            self.measured = measured
            self.measured_time = now

        # Bis die erste Bewegung gemessen ist (Puffer wird noch gefüllt),
        # bleibt die Uhr am Start stehen
        if measured <= self.start:
            self.value = max(self.value, measured)
            self.time = now
            return self.value

        estimate = measured + min(now - self.measured_time, self.MAX_EXTRAPOLATION)

        if self.time is None:
            predicted = estimate
        else:
            predicted = self.value + (now - self.time)
            error = estimate - predicted

            if abs(error) > self.MAX_ERROR:
                predicted = estimate
            else:
                predicted += error * self.CORRECTION

            # nicht über die Schätzung hinauslaufen (Ausgabe stockt)
            predicted = min(predicted, estimate)

        self.value = max(self.value, predicted)
        self.time = now

        return self.value


class QtAudioBackend:
    """Wiedergabe über QtMultimedia/QAudioOutput (macOS, Linux, Windows)."""

    def __init__(self, filename):

        if QAudioOutput is None:
            raise AudioError(
                "Keine Wiedergabe möglich: QtMultimedia fehlt"
                + (f" ({QT_MULTIMEDIA_ERROR})." if QT_MULTIMEDIA_ERROR else ".")
            )

        device = QAudioDeviceInfo.defaultOutputDevice()

        if device.isNull():
            raise AudioError("Keine Wiedergabe möglich: kein Audioausgabegerät gefunden.")

        try:
            with wave.open(filename, "rb") as wav:
                rate = wav.getframerate()
                channels = wav.getnchannels()
                frames = wav.getnframes()
        except (OSError, EOFError, wave.Error) as e:
            raise AudioError(f"WAV-Datei kann nicht gelesen werden ({e}).")

        fmt = choose_audio_format(device, rate, channels)

        if fmt is None:
            raise AudioError(
                f"Das Audiogerät „{device.deviceName()}“ unterstützt kein passendes Format."
            )

        self.duration = frames / rate if rate else 0.0
        self.bytes_per_second = fmt.sampleRate() * fmt.channelCount() * 2

        self.stream = WavStream(filename, fmt.sampleRate(), fmt.channelCount())
        self.stream.open(QIODevice.ReadOnly)

        self.output = QAudioOutput(device, fmt)

        self.offset = 0.0
        self.state = "stopped"
        self.clock = PlaybackClock()

    def measured_position(self):
        """Position laut QAudioOutput: verarbeitete Daten minus Pufferinhalt."""

        processed = self.output.processedUSecs() / 1e6
        buffered = max(0, self.output.bufferSize() - self.output.bytesFree())
        played = max(0.0, processed - buffered / self.bytes_per_second)

        return self.offset + played

    def position(self):

        if self.state == "stopped":
            return self.offset

        return self.clock.update(self.measured_position(), time.monotonic())

    def seek(self, seconds):
        """Neue Position; eine laufende Wiedergabe hält an (danach play())."""

        self.output.stop()
        self.state = "stopped"

        self.offset = min(max(0.0, float(seconds)), self.duration)
        self.stream.seek_seconds(self.offset)
        self.clock.reset(self.offset)

    def play(self):

        if self.state == "playing":
            return True

        self.clock.reset(self.offset)
        self.output.start(self.stream)

        if self.output.error() != QAudio.NoError or self.output.state() == QAudio.StoppedState:
            self.output.stop()
            self.state = "stopped"
            return False

        self.state = "playing"
        return True

    def is_playing(self):

        if self.state != "playing":
            return False

        state = self.output.state()

        if state == QAudio.StoppedState:
            return False

        # Dateiende erreicht und Puffer leer gespielt
        return not (state == QAudio.IdleState and self.stream.at_end)

    def pause(self):
        """Anhalten, Position bleibt erhalten (play() setzt dort fort)."""

        if self.state == "playing":
            self.seek(self.position())

    def stop(self):
        self.output.stop()
        self.state = "stopped"

    def close(self):
        self.stop()
        self.stream.close()


def create_audio_backend(filename):
    """Wiedergabe-Backend für eine Datei (in den Tests ersetzbar)."""

    return QtAudioBackend(filename)


# ============================================================
# AudioPlayer: Ausschnitt einer Datei abspielen
# ============================================================

class SegmentAudioPlayer(QObject):
    """
    Spielt einen Ausschnitt einer Audiodatei ab (Backend siehe
    create_audio_backend).

    Der Player wird pro Datei zwischengespeichert: Liegen mehrere
    Erkennungen in derselben WAV-Datei, wird sie nicht jedes Mal
    neu geladen.

    Das Signal stateChanged(bool) meldet, ob gerade abgespielt wird –
    auch wenn die Wiedergabe am Segmentende von selbst stoppt.
    errorOccurred(str) meldet, warum eine Wiedergabe nicht startet.
    """

    stateChanged = pyqtSignal(bool)

    # Abspielposition in Sekunden (Dateizeit), -1 wenn nichts läuft
    positionChanged = pyqtSignal(float)

    errorOccurred = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.player = None
        self.filename = None
        self.duration = 0.0

        self.start_offset = 0.0
        self.end_offset = 0.0
        self.loop = False

        self._playing = False

        # ~30 Bilder/s für die Abspiellinie im Spektrogramm
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.check_playback)

    def is_playing(self):
        return self._playing

    def _set_playing(self, playing):

        playing = bool(playing)

        if playing != self._playing:
            self._playing = playing
            self.stateChanged.emit(playing)

    def set_loop(self, loop):
        """Loop auch während einer laufenden Wiedergabe ein-/ausschalten."""
        self.loop = bool(loop)

    def _error(self, message):
        print("Audio error:", message)
        self.errorOccurred.emit(str(message))

    def _load(self, filename):
        """Lädt die Datei, falls sie nicht bereits geladen ist."""

        if self.player is not None and self.filename == filename:
            return True

        self.release()

        if not os.path.exists(filename):
            self._error(f"Audiodatei nicht gefunden: {filename}")
            return False

        try:
            player = create_audio_backend(filename)
        except AudioError as e:
            self._error(str(e))
            return False

        self.player = player
        self.filename = filename
        self.duration = float(player.duration or 0.0)

        return True

    def play_segment(self, filename, start, end, loop=False):

        # Ohne Signal anhalten: Beim Wechsel zur nächsten Zeile soll
        # die Anzeige nicht kurz auf „gestoppt“ springen.
        self._halt()
        playing = self._start_segment(filename, start, end, loop)
        self._set_playing(playing)

        if not playing:
            self.positionChanged.emit(-1.0)

    def _start_segment(self, filename, start, end, loop):
        """Startet die Wiedergabe; gibt True zurück, wenn sie läuft."""

        if not filename:
            return False

        try:

            if not self._load(filename):
                return False

            start = max(0.0, float(start))
            end = float(end)

            if self.duration > 0:
                start = min(start, self.duration)
                end = min(end, self.duration)

            if end <= start:
                self._error("Ungültiger Wiedergabebereich.")
                return False

            self.start_offset = start
            self.end_offset = end
            self.loop = bool(loop)

            self.player.seek(start)

            if not self.player.play():
                self._error("Wiedergabe konnte nicht gestartet werden.")
                return False

            self.timer.start()
            return True

        except Exception as e:
            self._error(repr(e))
            self.release()
            return False

    def check_playback(self):

        if self.player is None:
            self.timer.stop()
            return

        try:

            # Segmentende erreicht – oder der Player hat am Dateiende
            # selbst gestoppt (dann springt currentTime auf 0 zurück).
            position = float(self.player.position())
            finished = not self.player.is_playing() or position >= self.end_offset

            if not finished:
                self.positionChanged.emit(position)
                return

            if self.loop:
                self.player.seek(self.start_offset)
                self.player.play()
                self.positionChanged.emit(self.start_offset)
            else:
                self.stop()

        except Exception as e:
            print("Playback error:", repr(e))
            self.release()

    def _halt(self):
        """Hält den Player an, ohne den Zustand zu melden."""

        self.timer.stop()

        if self.player is not None:
            try:
                self.player.pause()
            except Exception:
                pass

    def stop(self):
        """Stoppt die Wiedergabe, behält die Datei aber geladen."""

        self._halt()
        self._set_playing(False)
        self.positionChanged.emit(-1.0)

    def release(self):
        """Stoppt die Wiedergabe und gibt den Player frei."""

        self.timer.stop()

        if self.player is not None:
            try:
                self.player.close()
            except Exception:
                pass

        self.player = None
        self.filename = None
        self.duration = 0.0

        self._set_playing(False)
        self.positionChanged.emit(-1.0)


# ============================================================
# Abbildungen als PNG speichern
# ============================================================

def save_figure_png(parent, figure, default_name, dialog_title, bbox_inches="tight"):
    """
    Fragt nach einem Dateinamen und speichert die Abbildung mit 300 dpi.
    bbox_inches=None behält die Abbildungsgröße exakt bei.
    """

    filename, _ = QFileDialog.getSaveFileName(
        parent, dialog_title, default_name, "PNG-Dateien (*.png)"
    )

    if not filename:
        return

    try:
        figure.savefig(filename, dpi=300, bbox_inches=bbox_inches)
    except Exception as e:
        QMessageBox.critical(
            parent,
            "Fehler",
            "Die Abbildung konnte nicht gespeichert werden:\n\n" + str(e),
        )
        return
    finally:
        # Bildschirmanzeige wieder in Bildschirmauflösung aufbauen
        figure.canvas.draw_idle()

    QMessageBox.information(
        parent, "Gespeichert", "Die Abbildung wurde gespeichert:\n\n" + filename
    )


# ============================================================
# Spektrogramm
# ============================================================

def pcm_to_frames(data, sample_width, channels):
    """PCM-Rohdaten aus dem wave-Modul -> Array [Frames × Kanäle] (float32, -1 … 1)."""

    if sample_width == 1:
        # 8 Bit ist vorzeichenlos
        samples = np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 128.0
        scale = 128.0
    elif sample_width == 2:
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
        scale = 32768.0
    elif sample_width == 3:
        raw = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        samples = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        samples = (samples - ((samples & 0x800000) << 1)).astype(np.float32)
        scale = 8388608.0
    elif sample_width == 4:
        samples = np.frombuffer(data, dtype="<i4").astype(np.float32)
        scale = 2147483648.0
    else:
        raise ValueError(f"{8 * sample_width}-Bit-Audio wird nicht unterstützt.")

    channels = max(1, int(channels))
    samples = samples[: len(samples) - len(samples) % channels]

    return samples.reshape(-1, channels) / scale


def pcm_to_float(data, sample_width, channels):
    """PCM-Rohdaten aus dem wave-Modul -> Mono-Array (float32, -1 … 1)."""

    frames = pcm_to_frames(data, sample_width, channels)

    return frames[:, 0] if frames.shape[1] == 1 else frames.mean(axis=1)


def read_wav_excerpt(filename, start, end):
    """
    Liest nur den Bereich start … end (Sekunden) aus einer PCM-WAV-Datei,
    auch bei stundenlangen Aufnahmen wird also nicht die ganze Datei geladen.

    Rückgabe: (samples, Abtastrate, tatsächlicher Start in s)
    """

    with wave.open(filename, "rb") as wav:

        rate = wav.getframerate()
        total = wav.getnframes()

        first = min(max(0, int(start * rate)), total)
        last = min(max(first, int(math.ceil(end * rate))), total)

        wav.setpos(first)
        data = wav.readframes(last - first)
        samples = pcm_to_float(data, wav.getsampwidth(), wav.getnchannels())

    return samples, rate, first / rate


def fft_size(rate):
    """FFT-Länge für ~20 ms Fenster als Zweierpotenz (48 kHz -> 1024 Punkte)."""

    nfft = 2 ** round(math.log2(max(rate * 0.02, 1.0)))
    return min(max(nfft, 256), 8192)


def compute_spectrogram(samples, rate, max_frequency=0):
    """
    Kurzzeit-Fourier-Transformation mit Hann-Fenster
    (Fenster laut fft_size, 75 % Überlappung).

    Rückgabe: (Pegel in dB [Frames × Frequenzen], Frame-Abstand in s,
    Frequenzen in Hz) oder None, wenn der Ausschnitt zu kurz ist.
    Frame i ist bei i * Frame-Abstand zentriert.
    """

    nfft = fft_size(rate)
    hop = nfft // 4

    if len(samples) <= nfft:
        return None

    # Ränder spiegeln, damit auch Anfang und Ende zentrierte Frames haben
    samples = np.pad(samples, nfft // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(samples, nfft)[::hop]

    spectrum = np.fft.rfft(frames * np.hanning(nfft).astype(np.float32), axis=1)
    freqs = np.fft.rfftfreq(nfft, 1.0 / rate)

    if max_frequency:
        keep = freqs <= max_frequency
        spectrum = spectrum[:, keep]
        freqs = freqs[keep]

    power = spectrum.real ** 2 + spectrum.imag ** 2

    return 10.0 * np.log10(power + 1e-12), hop / rate, freqs


def noise_floor(db):
    """Rauschteppich: Median des Pegels je Frequenz über die Zeit [1 × Frequenzen]."""
    return np.median(db, axis=0, keepdims=True)


def subtract_noise_floor(db, floor=None):
    """
    Pegel relativ zum Rauschteppich derselben Frequenz (Rauschen ausgleichen).
    Ein Ruf hebt sich dann von gleichmäßigem Rauschen ab, auch wenn dieses in
    seinem Frequenzbereich lauter ist als anderswo – z. B. ein Waldkauz bei
    0,8 kHz über Verkehrsrauschen unter 2 kHz.
    """
    return db - (noise_floor(db) if floor is None else floor)


def color_limits(db):
    """
    Farbskala am Rauschteppich verankert: Median = weiß, lautester Punkt =
    dunkelstes Blau. Die Spanne beträgt mindestens SPECTROGRAM_MIN_RANGE_DB,
    damit ein Ausschnitt ohne Ruf hell bleibt, statt das Rauschen auf die
    volle Farbskala zu strecken.
    """

    peak = float(db.max())
    vmin = max(float(np.median(db)), peak - SPECTROGRAM_MAX_RANGE_DB)
    vmax = max(peak, vmin + SPECTROGRAM_MIN_RANGE_DB)
    return vmin, vmax


def new_figure(**kwargs):
    """Figure mit constrained layout (ältere matplotlib-Versionen inklusive)."""

    try:
        return Figure(layout="constrained", **kwargs)
    except TypeError:
        return Figure(constrained_layout=True, **kwargs)


# Berechnetes Spektrogramm eines Ausschnitts (Zeiten in s, Frequenzen in Hz)
SpectrogramData = namedtuple(
    "SpectrogramData",
    "db frame_step freqs rate excerpt_start excerpt_end start end top denoised",
)


class GermanScalarFormatter(ticker.ScalarFormatter):
    """Achsenzahlen mit Dezimalkomma (3,5 statt 3.5)."""

    def __call__(self, x, pos=None):
        return super().__call__(x, pos).replace(".", ",")


def draw_spectrogram(ax, data, font_size=8):
    """Spektrogramm samt Markierung des BirdNET-Segments in ax zeichnen."""

    vmin, vmax = color_limits(data.db)
    bin_width = data.freqs[1] - data.freqs[0]

    ax.imshow(
        data.db.T,
        origin="lower",
        aspect="auto",
        cmap=SPECTROGRAM_CMAP,
        vmin=vmin,
        vmax=vmax,
        extent=(
            data.excerpt_start - data.frame_step / 2,
            data.excerpt_start + (len(data.db) - 0.5) * data.frame_step,
            (data.freqs[0] - bin_width / 2) / 1000,
            (data.freqs[-1] + bin_width / 2) / 1000,
        ),
    )

    ax.set_xlim(data.excerpt_start, data.excerpt_end)
    ax.set_ylim(0, data.top / 1000)

    # BirdNET-Segment: Kontext leicht abgedunkelt, Grenzen gestrichelt
    for x0, x1 in ((data.excerpt_start, data.start), (data.end, data.excerpt_end)):
        if x1 > x0:
            ax.axvspan(x0, x1, color=TEXT_COLOR, alpha=0.10, linewidth=0)

    for x in (data.start, data.end):
        if data.excerpt_start < x < data.excerpt_end:
            ax.axvline(x, color=TEXT_SECONDARY_COLOR, linewidth=1, linestyle=(0, (4, 3)))

    ax.set_xlabel("Sekunden in der WAV-Datei", fontsize=font_size, color=TEXT_SECONDARY_COLOR)
    ax.set_ylabel("kHz", fontsize=font_size, color=TEXT_SECONDARY_COLOR)
    ax.tick_params(labelsize=font_size, colors=TEXT_SECONDARY_COLOR)
    ax.xaxis.set_major_formatter(GermanScalarFormatter(useOffset=False))
    ax.yaxis.set_major_formatter(GermanScalarFormatter(useOffset=False))

    for spine in ax.spines.values():
        spine.set_color(AXIS_COLOR)


def de_number(value, digits=1):
    """Zahl mit deutschem Dezimalkomma, ohne überflüssige Nachkommastellen."""

    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def build_export_figure(data, header, footer_lines):
    """
    Abbildung für Berichte: feste Größe (EXPORT_SIZE_CM), Kopfzeile mit Art,
    Confidence, Prüfstatus und Rufzeit, Fußzeile mit Datei und Technik.

    header: {"species": …, "details": …, "time": …}
    """

    width, height = (size / 2.54 for size in EXPORT_SIZE_CM)
    figure = Figure(figsize=(width, height), dpi=300)

    # Ränder in Zoll: links Achsenbeschriftung, oben Kopf-, unten Fußzeile
    # (Achsenbeschriftung plus 0,17 Zoll je Fußzeile; drei Zeilen = 0,95 Zoll)
    margin = 0.08
    left, right, top = 0.45, 0.12, 0.52
    bottom = 0.44 + 0.17 * len(footer_lines)

    ax = figure.add_axes([
        left / width,
        bottom / height,
        1 - (left + right) / width,
        1 - (top + bottom) / height,
    ])
    draw_spectrogram(ax, data, font_size=7)

    def place(x, y_from_top, text, **kwargs):
        figure.text(x / width, 1 - y_from_top / height, text, va="top", **kwargs)

    place(margin, margin, header.get("species", ""),
          fontsize=9, fontweight="bold", color=TEXT_COLOR)
    place(width - margin, margin, header.get("time", ""),
          ha="right", fontsize=9, fontweight="bold", color=TEXT_COLOR)
    place(margin, margin + 0.18, header.get("details", ""),
          fontsize=7.5, color=TEXT_COLOR)

    figure.text(
        margin / width, margin / height, "\n".join(footer_lines),
        va="bottom", fontsize=6.5, linespacing=1.5, color=TEXT_SECONDARY_COLOR,
    )

    return figure


class SpectrogramWidget(QWidget):
    """
    Spektrogramm des aktuellen Ausschnitts: das BirdNET-Segment plus etwas
    Kontext davor und danach.

    Optional rechts daneben ein Referenzruf von xeno-canto im selben Maßstab
    (gleiche kHz- und Sekundenskala) und dessen Kontur als verschiebbares
    Overlay über dem Spektrogramm.

    Die Abspiellinien werden per Blitting gezeichnet (Hintergrund einmal
    zwischenspeichern, dann nur die Linien darüberlegen), damit nicht bei
    jedem Timer-Tick das ganze Bild neu gerendert werden muss.

    Maus: Klick sendet seekRequested bzw. referenceSeekRequested (Sekunde in
    der jeweiligen Datei); Ziehen verschiebt das Overlay bzw. den
    Referenzausschnitt.

    header_provider liefert beim PNG-Export die Kopfzeile
    ({"species", "details", "time"}); sie wird erst beim Speichern abgefragt,
    damit eine inzwischen gesetzte Prüfung mit drin steht.
    """

    seekRequested = pyqtSignal(float)
    referenceSeekRequested = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.filename = None
        self.view_start = 0.0
        self.view_end = 0.0
        # Kontext links/rechts vom Segment (wächst mit Vor-/Nachlauf)
        self.context_before = SPECTROGRAM_CONTEXT_SECONDS
        self.context_after = SPECTROGRAM_CONTEXT_SECONDS
        self.max_frequency = SPECTROGRAM_DEFAULT_MAX_FREQUENCY
        self.denoise = SPECTROGRAM_DEFAULT_DENOISE
        self.header_provider = None
        self.source_label = "BirdNET"   # bzw. "BTO" – für Beschriftungen
        self.data = None          # SpectrogramData des gezeichneten Ausschnitts

        # Referenzruf
        self.reference_enabled = False
        self.overlay_enabled = True
        self.reference = None           # ReferenceData oder None
        self.reference_message = ""     # Hinweis, solange keine Referenz da ist
        self.reference_view_start = 0.0
        self.overlay_offset = None      # Dateizeit des Referenzbeginns; None = automatisch
        self._overlay_shift = Affine2D()
        self._overlay_drawn = False

        self._request = None      # (Datei, Start, Ende, Titel, Artname)
        self._dirty = False       # Anfrage noch nicht gezeichnet
        self._background = None   # Bild ohne Abspiellinien
        self._press = None        # gedrückte Maustaste (Klick oder Ziehen)
        self.ax = None
        self.ax_reference = None
        self.position_line = None
        self.reference_line = None

        self.figure = new_figure(figsize=(8, 2.5))
        self.canvas = FigureCanvas(self.figure)

        # Fokus bleibt bei der Tabelle, damit die Pfeiltasten weiter funktionieren
        self.canvas.setFocusPolicy(Qt.NoFocus)
        self.canvas.setMinimumHeight(160)
        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)
        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self._update_tooltip()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas)

        # Beim schnellen Blättern mit den Pfeiltasten nur die letzte Zeile rechnen
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(60)
        self._render_timer.timeout.connect(self._render)

        self._render()

    # --------------------------------------------------------
    # Öffentliche Methoden
    # --------------------------------------------------------

    def show_segment(self, filename, start, end, title="", name=""):
        self._request = (filename, float(start), float(end), title, name)
        # Neues Segment: Overlay wieder automatisch ausrichten
        self.overlay_offset = None
        self._invalidate()

    def clear(self):
        self._request = None
        self._invalidate()

    def set_max_frequency(self, frequency):
        self.max_frequency = frequency or 0
        self._invalidate()

    def set_context(self, before, after):
        """Mindestkontext links/rechts vom Segment (Vor- und Nachlauf)."""
        before = max(SPECTROGRAM_CONTEXT_SECONDS, float(before))
        after = max(SPECTROGRAM_CONTEXT_SECONDS, float(after))
        if (before, after) != (self.context_before, self.context_after):
            self.context_before, self.context_after = before, after
            self._invalidate()

    def set_denoise(self, enabled):
        """Rauschteppich je Frequenz abziehen (Spektrogramm und Referenz)."""
        self.denoise = bool(enabled)
        self._invalidate()

    def set_reference_enabled(self, enabled):
        self.reference_enabled = bool(enabled)
        self._update_tooltip()
        self._invalidate()

    def set_overlay_enabled(self, enabled):
        self.overlay_enabled = bool(enabled)
        self._invalidate()

    def set_reference(self, reference, message=""):
        """Referenz (ReferenceData) anzeigen oder mit None einen Hinweis zeigen."""

        if reference is not None and (
            self.reference is None or self.reference.wav != reference.wav
        ):
            # Neue Aufnahme: an der lautesten Stelle beginnen
            self.reference_view_start = reference.best_start
            self.overlay_offset = None

        self.reference = reference
        self.reference_message = message
        self._invalidate()

    def reference_window_length(self):
        if self.reference is None:
            return REFERENCE_EXCERPT_SECONDS
        return min(REFERENCE_EXCERPT_SECONDS, self.reference.duration)

    def reference_window(self):
        """Gezeigter Referenzausschnitt (Start, Ende) in Sekunden der Aufnahme."""
        start = self.reference_view_start
        return start, start + self.reference_window_length()

    def is_ready(self):
        """Bild ist gezeichnet und passt zur letzten Anfrage."""
        return self.position_line is not None and not self._dirty

    def has_reference(self):
        """Referenz ist geladen und zu sehen."""
        return self.is_ready() and self.reference_line is not None

    def set_playback_position(self, seconds):
        """Abspiellinie setzen (Sekunden in der Datei) oder mit None ausblenden."""
        self._set_line(self.position_line, seconds, self.view_start, self.view_end)

    def set_reference_position(self, seconds):
        """Abspiellinie im Referenzfeld (Sekunden in der Referenzaufnahme)."""
        self._set_line(self.reference_line, seconds, *self.reference_window())

    # --------------------------------------------------------
    # Zeichnen
    # --------------------------------------------------------

    def _update_tooltip(self):

        text = "Klicken, um ab dieser Stelle abzuspielen"

        if self.reference_enabled:
            text += (
                "\nZiehen im Spektrogramm verschiebt das Referenz-Overlay,"
                "\nZiehen in der Referenz wählt einen anderen Ausschnitt."
            )

        self.canvas.setToolTip(text)

    def _set_line(self, line, seconds, low, high):

        if line is None or self._background is None or not self.isVisible():
            return

        visible = seconds is not None and low <= seconds <= high

        if not visible and not line.get_visible():
            return

        line.set_visible(visible)

        if visible:
            line.set_xdata([seconds, seconds])

        self._blit()

    def _animated_lines(self):
        return [line for line in (self.position_line, self.reference_line) if line is not None]

    def _blit(self):

        # Ganze Abbildung wiederherstellen: Das Linienende ragt um einen Pixel
        # über die Achsenfläche hinaus und hinterließe sonst eine Spur.
        self.canvas.restore_region(self._background)

        for line in self._animated_lines():
            if line.get_visible():
                line.axes.draw_artist(line)

        self.canvas.blit(self.figure.bbox)

    def _invalidate(self):

        # Alte Abspiellinien weg, bis das neue Bild steht
        self.set_playback_position(None)
        self.set_reference_position(None)
        self._background = None
        self._press = None
        self._dirty = True

        if self.isVisible():
            self._render_timer.start()

    def showEvent(self, event):
        super().showEvent(event)

        if self._dirty:
            self._render_timer.start()

    def _on_draw(self, _event):

        lines = self._animated_lines()

        if not lines:
            return

        self._background = self.canvas.copy_from_bbox(self.figure.bbox)

        for line in lines:
            if line.get_visible():
                line.axes.draw_artist(line)

    def _show_message(self, text, ax=None):
        ax = ax or self.ax
        ax.set_axis_off()
        ax.text(
            0.5, 0.5, text,
            ha="center", va="center", transform=ax.transAxes,
            color=TEXT_SECONDARY_COLOR, fontsize=10 if ax is self.ax else 9,
            wrap=True,
        )
        self.canvas.draw_idle()

    def _render(self):

        self._render_timer.stop()
        self._dirty = False
        self._background = None
        self._press = None
        self.position_line = None
        self.reference_line = None
        self.ax_reference = None
        self._overlay_drawn = False
        self.data = None

        self.figure.clear()
        self.ax = self.figure.add_subplot(111)

        if self._request is None:
            self.filename = None
            self._show_message("Zeile auswählen, um das Spektrogramm anzuzeigen.")
            return

        filename, start, end, title, _name = self._request
        self.filename = filename

        if not filename or not os.path.isfile(filename):
            self._show_message("WAV-Datei nicht gefunden – kein Spektrogramm.")
            return

        try:
            samples, rate, excerpt_start = read_wav_excerpt(
                filename,
                start - self.context_before,
                end + self.context_after,
            )
            result = compute_spectrogram(samples, rate, self.max_frequency)
        except wave.Error as e:
            # z. B. Float- oder komprimierte WAV-Dateien
            self._show_message(
                f"Spektrogramm nicht möglich ({e}).\n"
                "Unterstützt werden unkomprimierte PCM-WAV-Dateien wie die von AudioMoth."
            )
            return
        except (EOFError, OSError, ValueError) as e:
            self._show_message(f"Spektrogramm nicht möglich:\n{e}")
            return

        if result is None:
            self._show_message("Ausschnitt liegt außerhalb der WAV-Datei.")
            return

        db, frame_step, freqs = result

        if self.denoise:
            db = subtract_noise_floor(db)

        self.data = SpectrogramData(
            db=db,
            frame_step=frame_step,
            freqs=freqs,
            rate=rate,
            excerpt_start=excerpt_start,
            excerpt_end=excerpt_start + len(samples) / rate,
            start=start,
            end=end,
            top=min(self.max_frequency or rate / 2, rate / 2),
            denoised=self.denoise,
        )
        self.view_start, self.view_end = self.data.excerpt_start, self.data.excerpt_end

        if self.reference_enabled:
            # Breiten im Verhältnis der Dauer -> gleiche Sekunden pro Pixel
            self.figure.clear()
            self.ax, self.ax_reference = self.figure.subplots(
                1, 2,
                sharey=True,
                gridspec_kw={"width_ratios": [
                    self.view_end - self.view_start,
                    self.reference_window_length(),
                ]},
            )

        ax = self.ax
        draw_spectrogram(ax, self.data)

        heading = f"{self.source_label}-Segment {start:g}–{end:g} s"
        if title:
            heading = f"{title} · {heading}"

        ax.set_title(heading, loc="left", fontsize=9, color=TEXT_COLOR)

        self.position_line = ax.axvline(
            self.data.excerpt_start,
            color=PLAYBACK_LINE_COLOR,
            linewidth=2,
            solid_capstyle="butt",
            animated=True,
            visible=False,
        )

        if self.ax_reference is not None:
            self._draw_reference()

            if self.overlay_enabled and self.reference is not None:
                self._draw_overlay()

        self.canvas.draw_idle()

    def _reference_band(self):
        """Frequenzen der Referenz bis zur oberen Grenze des Spektrogramms."""
        return self.reference.freqs <= self.data.top

    def _draw_reference(self):

        ax = self.ax_reference
        reference = self.reference

        if reference is None:
            ax.set_axis_off()
            ax.text(
                0.5, 0.5, self.reference_message or "Keine Referenz.",
                ha="center", va="center", transform=ax.transAxes,
                color=TEXT_SECONDARY_COLOR, fontsize=9, wrap=True,
            )
            return

        band = self._reference_band()
        db = reference.db[:, band]
        freqs = reference.freqs[band]
        step = reference.frame_step

        if self.denoise:
            db = subtract_noise_floor(db, reference.floor[:, band])
        start, end = self.reference_window()

        # Farbskala am gezeigten Ausschnitt verankern (wie beim Spektrogramm)
        low, high = frame_range(step, start, end, len(db))
        vmin, vmax = color_limits(db[low:high] if high > low else db)
        bin_width = freqs[1] - freqs[0]

        ax.imshow(
            db.T,
            origin="lower",
            aspect="auto",
            cmap=SPECTROGRAM_CMAP,
            vmin=vmin,
            vmax=vmax,
            extent=(
                -step / 2,
                (len(db) - 0.5) * step,
                (freqs[0] - bin_width / 2) / 1000,
                (freqs[-1] + bin_width / 2) / 1000,
            ),
        )
        ax.set_xlim(start, end)

        candidate = reference.candidate
        details = [candidate.get("type"), candidate.get("cnt")]
        if candidate.get("q"):
            details.append(f"Qualität {candidate['q']}")

        ax.set_title(
            " · ".join([f"Referenz XC{candidate['id']}"] + [d for d in details if d]),
            loc="left", fontsize=9, color=REFERENCE_COLOR,
        )

        # Pflichtangaben der Lizenz direkt am Bild
        ax.set_xlabel(
            f"© {candidate.get('rec') or 'unbekannt'} · "
            f"{license_label(candidate.get('lic'))} · xeno-canto.org",
            fontsize=7, color=TEXT_SECONDARY_COLOR,
        )
        ax.tick_params(labelsize=8, colors=TEXT_SECONDARY_COLOR, labelleft=False)
        ax.xaxis.set_major_formatter(GermanScalarFormatter(useOffset=False))

        for spine in ax.spines.values():
            spine.set_color(REFERENCE_COLOR)

        self.reference_line = ax.axvline(
            start,
            color=PLAYBACK_LINE_COLOR,
            linewidth=2,
            solid_capstyle="butt",
            animated=True,
            visible=False,
        )

    def _draw_overlay(self):
        """Kontur der lauten Anteile des Referenzausschnitts über dem Spektrogramm."""

        reference = self.reference
        band = self._reference_band()
        start, end = self.reference_window()
        low, high = frame_range(reference.frame_step, start, end, len(reference.db))

        if high - low < 3 or band.sum() < 3:
            return

        values = reference.excess[low:high][:, band]
        level = max(
            REFERENCE_CONTOUR_MIN_DB,
            REFERENCE_CONTOUR_LEVEL * float(np.percentile(values, 99.9)),
        )

        if values.max() <= level:
            return

        if self.overlay_offset is None:
            self.overlay_offset = self._auto_overlay_offset(low, high)

        # Kontur in Referenzzeit (0 = Ausschnittbeginn) zeichnen und über eine
        # veränderliche Transformation verschieben -> Ziehen ohne Neuberechnung
        x = np.arange(low, high) * reference.frame_step - start
        y = reference.freqs[band] / 1000

        self._overlay_shift.clear().translate(self.overlay_offset, 0)
        transform = self._overlay_shift + self.ax.transData

        try:
            self.ax.contourf(
                x, y, values.T,
                levels=[level, values.max() + 1.0],
                colors=[REFERENCE_COLOR], alpha=0.16, transform=transform,
            )
            self.ax.contour(
                x, y, values.T,
                levels=[level],
                colors=[REFERENCE_COLOR], linewidths=1.2, transform=transform,
            )
        except (ValueError, TypeError):
            return

        self._overlay_drawn = True

    def _auto_overlay_offset(self, low, high):
        """
        Dateizeit, an der der Referenzausschnitt am besten zum Spektrogramm
        passt. Ohne Übereinstimmung beginnt er mit dem BirdNET-Segment.
        """

        data = self.data
        reference = self.reference

        band = data.freqs >= REFERENCE_MIN_FREQUENCY
        frames = max(1, int(round((high - low) * reference.frame_step / data.frame_step)))

        pattern = resample_to_grid(
            reference.excess[low:high], reference.frame_step, reference.freqs,
            data.frame_step, data.freqs, frames,
        )
        lag, score = best_alignment(noise_excess(data.db)[:, band], pattern[:, band])

        if score <= 0:
            return data.start

        first_frame_time = low * reference.frame_step - self.reference_view_start
        return data.excerpt_start + lag * data.frame_step - first_frame_time

    # --------------------------------------------------------
    # Maus: Klick = abspielen, Ziehen = verschieben
    # --------------------------------------------------------

    def _on_press(self, event):

        if event.button != 1 or not self.is_ready() or event.inaxes is None:
            return

        if event.inaxes is not self.ax and not (
            event.inaxes is self.ax_reference and self.reference_line is not None
        ):
            return

        self._press = {
            "axes": event.inaxes,
            "x": event.x,
            "xdata": event.xdata,
            "dragging": False,
            "offset": self.overlay_offset,
            "start": self.reference_view_start,
        }

    def _on_motion(self, event):

        press = self._press

        if press is None or event.x is None:
            return

        axes = press["axes"]
        dx = event.x - press["x"]

        if not press["dragging"]:

            if abs(dx) < DRAG_THRESHOLD_PIXELS:
                return

            # Ohne Overlay gibt es im Spektrogramm nichts zu verschieben
            if axes is self.ax and not self._overlay_drawn:
                return

            press["dragging"] = True

        low, high = axes.get_xlim()
        seconds_per_pixel = (high - low) / max(axes.bbox.width, 1.0)

        if axes is self.ax:
            self.overlay_offset = press["offset"] + dx * seconds_per_pixel
            self._overlay_shift.clear().translate(self.overlay_offset, 0)
        else:
            window = self.reference_window_length()
            start = press["start"] - dx * seconds_per_pixel
            start = min(max(start, 0.0), max(self.reference.duration - window, 0.0))
            self.reference_view_start = start
            axes.set_xlim(start, start + window)

        self.canvas.draw_idle()

    def _on_release(self, event):

        press = self._press
        self._press = None

        if press is None or event.button != 1:
            return

        if press["dragging"]:
            if press["axes"] is self.ax_reference:
                # Neuer Referenzausschnitt: Farbskala und Overlay neu berechnen
                self.overlay_offset = None
                self._invalidate()
            return

        if press["xdata"] is None or not self.is_ready():
            return

        if press["axes"] is self.ax:
            self.seekRequested.emit(float(press["xdata"]))
        elif press["axes"] is self.ax_reference:
            self.referenceSeekRequested.emit(float(press["xdata"]))

    def show_context_menu(self, position):

        menu = QMenu(self)
        save_action = menu.addAction("Als PNG speichern …")
        save_action.setEnabled(self.is_ready())

        align_action = open_action = None

        if self.reference_enabled:
            menu.addSeparator()
            align_action = menu.addAction("Overlay automatisch ausrichten")
            align_action.setEnabled(self._overlay_drawn)
            open_action = menu.addAction("Referenz auf xeno-canto öffnen")
            open_action.setEnabled(self.reference is not None)

        chosen = menu.exec_(self.canvas.mapToGlobal(position))

        if chosen is None:
            return

        if chosen == save_action:
            self.save_png()
        elif chosen == align_action:
            self.overlay_offset = None
            self._invalidate()
        elif chosen == open_action:
            QDesktopServices.openUrl(QUrl(self.reference.candidate["url"]))

    def export_footer(self):
        """Fußzeile: Datei, Gerät/Standort, Segment und Spektrogramm-Einstellungen."""

        data = self.data
        filename = self._request[0]
        nfft = fft_size(data.rate)

        source = f"Datei: {os.path.basename(filename)}"

        recorder = recorder_name(filename)
        if recorder:
            source += f" · Gerät/Standort: {recorder}"

        segment = (
            f"{self.source_label}-Segment {de_number(data.start)}–{de_number(data.end)} s "
            "zwischen den gestrichelten Linien, grau hinterlegt: Kontext"
        )

        technique = (
            f"Spektrogramm: Abtastrate {de_number(data.rate / 1000)} kHz, "
            f"FFT {nfft} Punkte ({de_number(1000 * nfft / data.rate, 0)} ms), "
            f"Hann-Fenster, 75 % Überlappung, "
            f"Frequenzauflösung {de_number(data.rate / nfft, 0)} Hz"
        )

        lines = [source, segment, technique]

        if data.denoised:
            lines.append(
                "Rauschen ausgeglichen: Pegel relativ zum Rauschteppich "
                "(Median je Frequenz im gezeigten Ausschnitt)"
            )

        return lines

    def save_png(self):
        """Bericht-Abbildung in fester Größe mit Kopf- und Fußzeile speichern."""

        filename, start, _end, _title, name = self._request
        stem = os.path.splitext(os.path.basename(filename))[0]
        label = safe_folder_name(name).replace(" ", "_") if name else "Spektrogramm"

        header = self.header_provider() if self.header_provider else {}
        figure = build_export_figure(self.data, header, self.export_footer())

        save_figure_png(
            self,
            figure,
            f"Spektrogramm_{label}_{stem}_{start:g}s.png",
            "Spektrogramm als PNG speichern",
            bbox_inches=None,
        )


# ============================================================
# Referenzruf von xeno-canto
# ============================================================

class ReferenceLoadError(Exception):
    """Fehler beim Laden einer Referenz – Text ist für die Anzeige gedacht."""


# BirdNET-Klassen ohne Tierart (in der CSV steht der Klassenname auch als
# „Scientific name“)
BIRDNET_NON_SPECIES = {
    "dog", "engine", "environmental", "fireworks", "gun", "human non-vocal",
    "human vocal", "human whistle", "noise", "power tools", "siren",
}


def reference_species(scientific_name):
    """
    "Strix aluco" -> ("Strix", "aluco"); None für BirdNET-Klassen ohne
    Artnamen (Engine, Siren, Human vocal, …).
    """

    if is_missing(scientific_name):
        return None

    if str(scientific_name).strip().lower() in BIRDNET_NON_SPECIES:
        return None

    parts = str(scientific_name).split()

    if len(parts) < 2 or not parts[0][:1].isupper() or not parts[1].islower():
        return None

    if not all(part.replace("-", "").isalpha() for part in parts[:2]):
        return None

    return parts[0], parts[1]


def reference_queries(genus, epithet, sound_type=""):
    """
    Suchanfragen für xeno-canto in absteigender Strenge: zuerst Qualität A
    aus Europa, dann jede Qualität aus Europa, dann weltweit.
    """

    base = f"gen:{genus} sp:{epithet}"

    if sound_type:
        base += f' type:"{sound_type}"'

    return [
        f"{base} q:A area:europe",
        f"{base} area:europe",
        f"{base} q:A",
        base,
    ]


def absolute_url(url):
    """xeno-canto liefert URLs teils ohne Protokoll ("//xeno-canto.org/…")."""

    url = str(url or "").strip()

    if url.startswith("//"):
        return "https:" + url

    return url


def parse_length(value):
    """Aufnahmedauer "1:02" / "1:02:03" / "42" -> Sekunden (0 wenn unbekannt)."""

    try:
        seconds = 0.0
        for part in str(value).strip().split(":"):
            seconds = seconds * 60 + float(part)
        return seconds
    except (TypeError, ValueError):
        return 0.0


def format_length(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def license_label(url):
    """
    "//creativecommons.org/licenses/by-nc-sa/4.0/" -> "CC BY-NC-SA 4.0"
    """

    url = str(url or "")

    match = re.search(r"licenses/([a-z\-]+)/([\d.]+)", url)
    if match:
        return f"CC {match.group(1).upper()} {match.group(2)}"

    match = re.search(r"publicdomain/zero/([\d.]+)", url)
    if match:
        return f"CC0 {match.group(1)}"

    return url or "Lizenz unbekannt"


def is_restricted_recording(recording):
    """Bei geschützten Arten gibt xeno-canto keine Audiodatei heraus."""

    redacted = (recording.get("_meta") or {}).get("redacted_fields") or {}
    file_url = recording.get("file")

    return "file" in redacted or not file_url or file_url == "restricted_species"


def reference_candidates(recordings):
    """
    Aufnahmen aus der xeno-canto-Antwort -> (Kandidaten, Anzahl gesperrter).

    Sortierung: Qualität, typische Laute vor untypischen (aberrant,
    Nachahmung), ohne Hintergrundarten zuerst, 5–90 s lang (schnell geladen,
    Ruf leicht zu finden), Deutschland zuerst, Länge.
    """

    candidates = []
    restricted = 0

    for recording in recordings or []:

        if not isinstance(recording, dict):
            continue

        number = str(recording.get("id", "")).strip()

        if not number.isdigit():
            continue

        if is_restricted_recording(recording):
            restricted += 1
            continue

        also = recording.get("also") or []
        if isinstance(also, str):
            also = [also]

        candidates.append({
            "id": number,
            "file": absolute_url(recording.get("file")),
            "file_name": str(recording.get("file-name") or ""),
            "url": absolute_url(recording.get("url") or f"//xeno-canto.org/{number}"),
            "gen": str(recording.get("gen") or ""),
            "sp": str(recording.get("sp") or ""),
            "en": str(recording.get("en") or ""),
            "rec": str(recording.get("rec") or ""),
            "cnt": str(recording.get("cnt") or ""),
            "loc": str(recording.get("loc") or ""),
            "type": str(recording.get("type") or ""),
            "q": str(recording.get("q") or ""),
            "length": parse_length(recording.get("length")),
            "lic": absolute_url(recording.get("lic")),
            "also": [str(name) for name in also if str(name).strip()],
        })

    def sort_key(candidate):
        length = candidate["length"]
        atypical = any(
            word in candidate["type"].lower()
            for word in ("aberrant", "imitation", "mimicry")
        )
        return (
            REFERENCE_QUALITY_ORDER.get(candidate["q"], 5),
            1 if atypical else 0,
            1 if candidate["also"] else 0,
            0 if 5 <= length <= 90 else 1,
            0 if candidate["cnt"] == "Germany" else 1,
            length,
        )

    candidates.sort(key=sort_key)

    return candidates, restricted


def candidate_label(candidate):
    """Eintrag in der Auswahlliste der Referenzaufnahmen."""

    parts = [f"XC{candidate['id']}"]

    for key in ("type", "cnt"):
        if candidate.get(key):
            parts.append(candidate[key])

    if candidate.get("q"):
        parts.append(f"Qualität {candidate['q']}")

    if candidate.get("length"):
        parts.append(format_length(candidate["length"]))

    return " · ".join(parts)


def candidate_attribution(candidate):
    """Pflichtangaben laut xeno-canto: Aufnehmer, Katalognummer, Lizenz."""

    return (
        f"XC{candidate['id']} · © {candidate.get('rec') or 'unbekannt'} · "
        f"{license_label(candidate.get('lic'))} · xeno-canto.org"
    )


def api_error_message(data):
    """Fehlermeldung aus einer xeno-canto-Antwort (beide bekannten Formen)."""

    if not isinstance(data, dict):
        return None

    error = data.get("error")

    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "unbekannter Fehler")

    if error:
        return str(data.get("message") or error)

    return None


def http_get(url, output_path=None, timeout=30):
    """
    GET-Anfrage -> (HTTP-Status, Inhalt). Mit output_path wird der Inhalt in
    die Datei geschrieben (Rückgabe dann b"").

    Bevorzugt curl (macOS, Windows 10+ und die meisten Linux-Systeme): Es
    nutzt die Zertifikate des Systems, die z. B. einer python.org-Installation
    unter macOS ohne „Install Certificates“ fehlen. Die URL
    (mit API-Schlüssel) geht über stdin, damit sie nicht in der Prozessliste
    auftaucht.
    """

    if any(ch in url for ch in '"\\\n\r'):
        raise ReferenceLoadError("Ungültige Adresse.")

    curl = shutil.which("curl")

    if curl:

        command = [
            curl, "--silent", "--show-error", "--location",
            "--max-time", str(timeout),
            "--user-agent", XENO_CANTO_USER_AGENT,
            "--config", "-",
            "--write-out", "\n%{http_code}",
        ]

        if output_path:
            command += ["--output", output_path]

        try:
            process = subprocess.run(
                command,
                input=f'url = "{url}"\n'.encode("utf-8"),
                capture_output=True,
                timeout=timeout + 15,
                **SUBPROCESS_OPTIONS,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise ReferenceLoadError(f"Keine Verbindung zu xeno-canto ({e}).")

        if process.returncode != 0:
            detail = process.stderr.decode("utf-8", "replace").strip()
            raise ReferenceLoadError(
                "Keine Verbindung zu xeno-canto"
                + (f":\n{detail}" if detail else f" (curl-Fehler {process.returncode}).")
            )

        body, _, code = process.stdout.rpartition(b"\n")

        try:
            return int(code), body
        except ValueError:
            return 0, process.stdout

    request = urllib.request.Request(url, headers={"User-Agent": XENO_CANTO_USER_AGENT})

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise ReferenceLoadError(f"Keine Verbindung zu xeno-canto ({e}).")

    if output_path:
        with open(output_path, "wb") as f:
            f.write(body)
        body = b""

    return status, body


def search_xeno_canto(api_key, genus, epithet, sound_type="", api_url=XENO_CANTO_API_URL):
    """
    Sucht Aufnahmen einer Art -> (Kandidaten, Anzahl gesperrter Aufnahmen).
    Die Anfragen werden gelockert, bis etwas gefunden wird.
    """

    restricted_total = 0

    for query in reference_queries(genus, epithet, sound_type):

        url = api_url + "?" + urllib.parse.urlencode(
            {"query": query, "key": api_key, "per_page": 100, "page": 1}
        )

        status, body = http_get(url)

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ReferenceLoadError(f"Unerwartete Antwort von xeno-canto (HTTP {status}).")

        message = api_error_message(data)

        if message or status >= 400:
            hint = ""
            if status in (401, 403) or "key" in str(message).lower():
                hint = "\nAPI-Schlüssel über den Schlüssel-Knopf prüfen."
            raise ReferenceLoadError(
                f"xeno-canto meldet: {message or f'HTTP {status}'}{hint}"
            )

        candidates, restricted = reference_candidates(data.get("recordings"))
        restricted_total += restricted

        if candidates:
            return candidates[:REFERENCE_MAX_CANDIDATES], restricted_total

    return [], restricted_total


def convert_with_soundfile(source, target):
    """
    Umwandlung in Python über libsndfile (Paket soundfile, ab libsndfile 1.1
    auch MP3). Kommt ohne externe Programme aus und wird von Installern
    (PyInstaller & Co.) samt Bibliothek mitgenommen.
    """

    with soundfile.SoundFile(source) as audio:
        with soundfile.SoundFile(
            target, "w", samplerate=audio.samplerate, channels=audio.channels,
            format="WAV", subtype="PCM_16",
        ) as wav:
            for block in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                # Selbst begrenzen, damit übersteuerte MP3s nicht umklappen.
                samples = np.clip(block * 32768.0, -32768, 32767).astype(np.int16)
                wav.write(samples)


def convert_with_program(source, target):
    """Rückfall: macOS afconvert, sonst ffmpeg aus dem PATH."""

    afconvert = shutil.which("afconvert")
    ffmpeg = shutil.which("ffmpeg")

    if afconvert:
        command = [afconvert, "-f", "WAVE", "-d", "LEI16", source, target]
    elif ffmpeg:
        command = [
            ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", source,
            "-acodec", "pcm_s16le", target,
        ]
    else:
        return None

    try:
        process = subprocess.run(
            command, capture_output=True, timeout=180, **SUBPROCESS_OPTIONS
        )
    except (OSError, subprocess.SubprocessError) as e:
        return f"Umwandlung der Referenz fehlgeschlagen ({e})."

    if process.returncode != 0 or not os.path.isfile(target):
        detail = process.stderr.decode("utf-8", "replace").strip()
        return "Umwandlung der Referenz fehlgeschlagen" + (f":\n{detail}" if detail else ".")

    return ""


def convert_to_wav(source, target):
    """
    Beliebiges Audioformat -> 16-Bit-PCM-WAV, damit Spektrogramm (wave-Modul)
    und Wiedergabe dieselbe Datei nutzen. Zuerst soundfile (libsndfile), für
    Formate, die libsndfile nicht kennt, afconvert (macOS) bzw. ffmpeg.
    """

    soundfile_error = None

    if soundfile is not None:
        try:
            convert_with_soundfile(source, target)
            return
        except Exception as e:  # libsndfile meldet unbekannte Formate uneinheitlich
            soundfile_error = e
            try:
                os.remove(target)
            except OSError:
                pass

    error = convert_with_program(source, target)

    if error == "":
        return

    if error is None:
        if soundfile is None:
            error = (
                "Die Referenz kann nicht umgewandelt werden "
                "(Paket soundfile bzw. afconvert/ffmpeg fehlt)."
            )
        else:
            error = (
                f"Die Referenz kann nicht umgewandelt werden ({soundfile_error}); "
                "afconvert/ffmpeg für andere Formate fehlt."
            )

    raise ReferenceLoadError(error)


def reference_cache_directory():
    """
    Zwischenspeicher für Referenzrufe:
    macOS ~/Library/Caches/birdnet_qt_player/xeno-canto,
    Linux ~/.cache/birdnet_qt_player/xeno-canto,
    Windows %LOCALAPPDATA%\\cache\\birdnet_qt_player\\xeno-canto.
    """

    base = QStandardPaths.writableLocation(QStandardPaths.GenericCacheLocation)

    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache")

    return os.path.join(base, "birdnet_qt_player", "xeno-canto")


ReferenceRequest = namedtuple("ReferenceRequest", "genus epithet sound_type index")


class ReferenceSignals(QObject):
    """Meldet das Ergebnis von fetch_reference aus dem Hintergrund-Thread."""

    done = pyqtSignal(object)


def cached_search(request, api_key, cache_directory, api_url=XENO_CANTO_API_URL):
    """
    Suchergebnisse einer Art (Kandidaten, Anzahl gesperrter, Hinweis) –
    zwischengespeichert für REFERENCE_SEARCH_MAX_AGE_DAYS Tage.
    """

    directory = os.path.join(cache_directory, "search")
    name = f"{request.genus}_{request.epithet}_{request.sound_type or 'alle'}.json"
    path = os.path.join(directory, name)

    cached = None

    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
    except (OSError, ValueError):
        pass

    if cached is not None:
        age = time.time() - float(cached.get("fetched", 0))
        if 0 <= age < REFERENCE_SEARCH_MAX_AGE_DAYS * 86400:
            return cached.get("candidates", []), cached.get("restricted", 0), None

    try:
        candidates, restricted = search_xeno_canto(
            api_key, request.genus, request.epithet, request.sound_type, api_url,
        )
    except ReferenceLoadError as e:
        # Offline oder Störung: ältere Suchergebnisse sind besser als nichts
        if cached is not None and cached.get("candidates"):
            return cached["candidates"], cached.get("restricted", 0), (
                f"ältere Suchergebnisse, xeno-canto nicht erreichbar ({e})"
            )
        raise

    os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"

    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(
            {"fetched": time.time(), "candidates": candidates, "restricted": restricted},
            f, ensure_ascii=False, indent=1,
        )

    os.replace(temporary, path)

    return candidates, restricted, None


def download_reference(candidate, cache_directory):
    """Aufnahme herunterladen und als WAV ablegen (dauerhaft zwischengespeichert)."""

    directory = os.path.join(cache_directory, "audio")
    target = os.path.join(directory, f"XC{candidate['id']}.wav")

    if os.path.isfile(target):
        return target

    os.makedirs(directory, exist_ok=True)

    extension = os.path.splitext(candidate.get("file_name") or "")[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", extension):
        extension = ".mp3"

    source = os.path.join(directory, f"XC{candidate['id']}.download{extension}")
    temporary = os.path.join(directory, f"XC{candidate['id']}.tmp.wav")

    try:
        status, _body = http_get(candidate["file"], output_path=source, timeout=180)

        if status >= 400 or not os.path.isfile(source) or os.path.getsize(source) == 0:
            raise ReferenceLoadError(
                f"Download von XC{candidate['id']} fehlgeschlagen (HTTP {status})."
            )

        convert_to_wav(source, temporary)
        os.replace(temporary, target)

    finally:
        for path in (source, temporary):
            try:
                os.remove(path)
            except OSError:
                pass

    return target


def fetch_reference(request, api_key, cache_directory, api_url=XENO_CANTO_API_URL):
    """
    Suche -> gewählte Aufnahme laden. Läuft im Hintergrund-Thread.

    Rückgabe: {request, candidates, restricted, candidate, wav, error, notice}
    """

    result = {
        "request": request,
        "candidates": [],
        "restricted": 0,
        "candidate": None,
        "wav": None,
        "error": None,
        "notice": None,
    }

    try:
        candidates, restricted, notice = cached_search(
            request, api_key, cache_directory, api_url
        )
        result.update(candidates=candidates, restricted=restricted, notice=notice)

        if candidates:
            index = min(max(request.index, 0), len(candidates) - 1)
            result["candidate"] = candidates[index]
            result["wav"] = download_reference(candidates[index], cache_directory)

    except ReferenceLoadError as e:
        result["error"] = str(e)
    except Exception as e:
        result["error"] = f"Referenz konnte nicht geladen werden ({e!r})."

    return result


# Ausgewertete Referenzaufnahme (Zeiten in s ab Aufnahmebeginn)
ReferenceData = namedtuple(
    "ReferenceData",
    "db floor excess frame_step freqs rate duration best_start candidate wav",
)


def box_smooth(values, frames=7, bins=3):
    """
    Gleitender Mittelwert über frames Zeitschritte (~35 ms) und bins
    Frequenzstufen – über kumulierte Summen, also auch für lange Aufnahmen
    schnell.
    """

    out = np.asarray(values, dtype=np.float64)

    for axis, size in ((0, frames), (1, bins)):

        if size <= 1 or out.shape[axis] < size:
            continue

        pad = [(0, 0), (0, 0)]
        pad[axis] = (size // 2, size - 1 - size // 2)
        padded = np.pad(out, pad, mode="edge")

        cumulative = np.cumsum(padded, axis=axis)
        zero = np.zeros_like(np.take(cumulative, [0], axis=axis))
        cumulative = np.concatenate([zero, cumulative], axis=axis)

        n = out.shape[axis]
        out = (
            np.take(cumulative, np.arange(size, size + n), axis=axis)
            - np.take(cumulative, np.arange(0, n), axis=axis)
        ) / size

    return out


def noise_excess(db, floor=None):
    """
    Pegel über dem Rauschteppich in dB, geglättet. Der Rauschteppich ist der
    Median je Frequenz – gleichmäßiges Rauschen (Wind, Verkehr) fällt so
    heraus, auch wenn es lauter ist als der Ruf.
    """

    excess = np.maximum(subtract_noise_floor(db, floor), 0.0)
    return box_smooth(excess)


def loudest_window(excess, frame_step, freqs, window_seconds):
    """
    Beginn (s) des Fensters mit der meisten Energie über dem Rauschteppich –
    dort liegt in der Regel der Ruf. Tiefe Frequenzen (Wind) zählen nicht mit.
    """

    frames = max(1, int(round(window_seconds / frame_step)))

    if len(excess) <= frames:
        return 0.0

    band = freqs >= REFERENCE_MIN_FREQUENCY
    energy = excess[:, band].sum(axis=1)

    cumulative = np.concatenate([[0.0], np.cumsum(energy)])
    sums = cumulative[frames:] - cumulative[:-frames]

    return float(np.argmax(sums)) * frame_step


def load_reference_data(wav, candidate):
    """Referenz-WAV lesen und Spektrogramm über alle Frequenzen berechnen."""

    samples, rate, _start = read_wav_excerpt(wav, 0.0, REFERENCE_MAX_ANALYSIS_SECONDS)
    result = compute_spectrogram(samples, rate)

    if result is None:
        raise ValueError("Die Referenzaufnahme ist zu kurz.")

    db, frame_step, freqs = result
    floor = noise_floor(db)
    excess = noise_excess(db, floor)
    duration = len(samples) / rate
    window = min(REFERENCE_EXCERPT_SECONDS, duration)

    return ReferenceData(
        db=db,
        floor=floor,
        excess=excess,
        frame_step=frame_step,
        freqs=freqs,
        rate=rate,
        duration=duration,
        best_start=loudest_window(excess, frame_step, freqs, window),
        candidate=candidate,
        wav=wav,
    )


def frame_range(frame_step, start, end, count):
    """Frame-Indizes, deren Mitte zwischen start und end (s) liegt."""

    first = int(math.ceil(start / frame_step - 1e-9))
    last = int(math.floor(end / frame_step + 1e-9))

    return max(0, first), min(count, last + 1)


def resample_to_grid(values, frame_step, freqs, target_step, target_freqs, frames):
    """
    values [Frames × Frequenzen] auf ein anderes Zeit-/Frequenzraster
    (nächster Nachbar) – z. B. Referenz mit 44,1 kHz auf eine 48-kHz-Aufnahme.
    Frequenzen über dem Bereich der Quelle werden 0.
    """

    times = np.arange(frames) * target_step
    t_index = np.clip(np.round(times / frame_step).astype(int), 0, len(values) - 1)

    bin_width = freqs[1] - freqs[0]
    f_index = np.clip(np.round(target_freqs / bin_width).astype(int), 0, len(freqs) - 1)

    out = values[t_index][:, f_index]
    out[:, target_freqs > freqs[-1] + bin_width / 2] = 0.0

    return out


def best_alignment(target, pattern):
    """
    Verschiebung (in Frames), bei der pattern am besten in target passt
    (Kreuzkorrelation über die Zeit, summiert über alle Frequenzen).
    Rückgabe: (Verschiebung, Güte) – Güte 0 heißt: keine Übereinstimmung.
    """

    n_target, n_pattern = len(target), len(pattern)

    if n_target == 0 or n_pattern == 0:
        return 0, 0.0

    if n_pattern > n_target:
        pattern = pattern[:n_target]
        n_pattern = n_target

    n = n_target + n_pattern
    spectrum = np.fft.rfft(target, n, axis=0) * np.conj(np.fft.rfft(pattern, n, axis=0))
    correlation = np.fft.irfft(spectrum.sum(axis=1), n)[: n_target - n_pattern + 1]

    lag = int(np.argmax(correlation))
    return lag, float(max(correlation[lag], 0.0))


# ============================================================
# Artenauswahl (Datensatz-Export)
# ============================================================

class SpeciesSelectionDialog(QDialog):

    def __init__(
        self,
        species,
        parent=None,
        title="Arten für Diagramm auswählen",
        prompt="Bitte wähle die Arten aus, die im Diagramm dargestellt werden:",
        ok_text="Diagramm erstellen",
        checked=None,
    ):
        super().__init__(parent)

        self.setWindowTitle(title)
        self.resize(420, 500)

        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(prompt))

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        for name in species:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            is_checked = checked is None or name in checked
            item.setCheckState(Qt.Checked if is_checked else Qt.Unchecked)
            self.list_widget.addItem(item)

        # Platz für zusätzliche Optionen in abgeleiteten Dialogen
        self.extra_layout = QVBoxLayout()
        layout.addLayout(self.extra_layout)

        select_all = QPushButton("Alle")
        select_none = QPushButton("Keine")
        cancel_button = QPushButton("Abbrechen")
        self.ok_button = QPushButton(ok_text)
        self.ok_button.setDefault(True)

        select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        cancel_button.clicked.connect(self.reject)
        self.ok_button.clicked.connect(self.accept)

        button_layout = QHBoxLayout()
        button_layout.addWidget(select_all)
        button_layout.addWidget(select_none)
        button_layout.addStretch()
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(self.ok_button)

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
# Datensatz-Export (WAV-Dateien kopieren)
# ============================================================

def safe_folder_name(name):
    """Macht aus einem Artnamen einen gültigen Ordnernamen."""

    name = re.sub(r'[\\/:*?"<>|]+', "_", str(name)).strip(" .")
    return name or "Unbekannt"


def best_per_species(mask, names, confidence, top_n):
    """
    Von den Erkennungen in mask je Art nur die top_n mit der höchsten
    Confidence behalten (0 = alle). Bei gleicher Confidence gewinnt die
    frühere Zeile – wie beim Filter „🏆 je Art“ in der Tabelle.
    """

    if not top_n:
        return mask

    selected = pd.DataFrame({
        "name": names[mask],
        "confidence": confidence[mask].fillna(-np.inf),
    })
    selected = selected.sort_values("confidence", ascending=False, kind="stable")
    keep = selected.groupby("name", sort=False).head(int(top_n)).index

    return mask & mask.index.isin(keep)


def export_selection(
    dataframe, species, min_confidence, statuses=None, use_corrected=False,
    max_confidence=1.0, top_n=0,
):
    """
    Erkennungen für den Datensatz-Export – nach denselben Regeln wie das
    Diagramm (siehe effective_detections und review_mask).

    statuses: Prüfstatus, die exportiert werden (None = alle).
    top_n: nur die besten N Erkennungen je Art (0 = alle).
    Rückgabe: (Maske, Art je Erkennung).
    """

    names, status = effective_detections(dataframe, use_corrected)

    if statuses is None:
        statuses = set(STATUS_LABELS)

    mask = (
        names.isin(species)
        & review_mask(dataframe, status, statuses, min_confidence, max_confidence)
        & (dataframe["File"].astype(str) != "")
    )

    mask = best_per_species(mask, names, dataframe["Confidence"], top_n)

    return mask, names


def build_export_plan(
    dataframe, species, min_confidence, per_species_folders,
    statuses=None, use_corrected=False, max_confidence=1.0, top_n=0,
):
    """
    Ermittelt, welche Erkennungen exportiert werden und wohin jede
    WAV-Datei kopiert wird. Unterordner pro Art richten sich nach der Art,
    für die die Erkennung zählt (mit use_corrected also der korrigierten).

    Rückgabe:
        rows    – Index der exportierten Zeilen (im DataFrame)
        copies  – Liste von (Quelle, relativer Zielpfad)
        targets – Series: Zeilenindex -> relativer Zielpfad
    """

    mask, names = export_selection(
        dataframe, species, min_confidence, statuses, use_corrected,
        max_confidence=max_confidence, top_n=top_n,
    )

    subset = pd.DataFrame({
        "File": dataframe.loc[mask, "File"],
        "Common name": names[mask],
    })

    copies = []
    used_names = set()
    target_of = {}

    for source, name in subset.drop_duplicates().itertuples(index=False):

        folder = safe_folder_name(name) if per_species_folders else ""
        key = (source, folder)

        if key in target_of:
            continue

        # Gleichnamige Dateien aus unterschiedlichen Ordnern nicht überschreiben.
        # Präfix statt Suffix, damit die AudioMoth-Zeit am Namensende
        # erhalten bleibt (…_JJJJMMTT_HHMMSS.WAV).
        filename = os.path.basename(source)
        candidate = os.path.join(folder, filename)

        if candidate.lower() in used_names:
            parent = safe_folder_name(os.path.basename(os.path.dirname(source)))
            prefix = parent + "_"
            counter = 2
            candidate = os.path.join(folder, prefix + filename)

            while candidate.lower() in used_names:
                candidate = os.path.join(folder, f"{prefix}{counter}_{filename}")
                counter += 1

        used_names.add(candidate.lower())
        target_of[key] = candidate
        copies.append((source, candidate))

    targets = pd.Series(
        [
            target_of[(f, safe_folder_name(n) if per_species_folders else "")]
            for f, n in subset.itertuples(index=False)
        ],
        index=subset.index,
        dtype=object,
    )

    return subset.index, copies, targets


def excerpt_file_name(species, rank, source, start, counter=1):
    """
    Name eines Ausschnitts: Art, Rang innerhalb der Art (01 = höchste
    Confidence) und – bei AudioMoth-Dateien – die Uhrzeit des
    Ausschnittbeginns im AudioMoth-Format, z. B.
    „Waldkauz_01_20260227_013012.wav“. So stimmen Rufzeit und Sonnenbezug,
    wenn der Export wieder geöffnet wird. Sonst Originalname und Beginn:
    „Waldkauz_01_aufnahme_12.0s.wav“.
    """

    species = safe_folder_name(species).replace(" ", "_")
    prefix = f"{species}_{rank:02d}" + (f"_{counter}" if counter > 1 else "")
    file_start = extract_audiomoth_datetime(source)

    if file_start is not None:
        begin = file_start + timedelta(seconds=start)
        return f"{prefix}_{begin:%Y%m%d_%H%M%S}.wav"

    stem = safe_folder_name(os.path.splitext(os.path.basename(source))[0])
    return f"{prefix}_{stem}_{start:.1f}s.wav"


def build_excerpt_plan(
    dataframe, species, min_confidence, per_species_folders,
    statuses=None, use_corrected=False, top_n=0, padding=1.0, max_confidence=1.0,
):
    """
    Wie build_export_plan, aber je Erkennung ein eigener WAV-Ausschnitt
    (Erkennung ± padding Sekunden) statt der ganzen Aufnahme – z. B. als
    Referenzaufnahmen für eine Rufdatenbank.

    Rückgabe:
        rows    – Index der exportierten Zeilen
        copies  – Liste von (Quelle, relativer Zielpfad, Start, Ende)
        targets – Series: Zeilenindex -> relativer Zielpfad
        starts  – Series: Zeilenindex -> Beginn des Ausschnitts im Original (s)
    """

    mask, names = export_selection(
        dataframe, species, min_confidence, statuses, use_corrected,
        max_confidence=max_confidence, top_n=top_n,
    )

    subset = pd.DataFrame({
        "File": dataframe.loc[mask, "File"],
        "name": names[mask],
        "start": dataframe.loc[mask, "Start (s)"].fillna(0.0),
        "end": dataframe.loc[mask, "End (s)"],
        "confidence": dataframe.loc[mask, "Confidence"].fillna(-np.inf),
    })

    # Je Art nach Confidence, die beste zuerst (Rang im Dateinamen)
    subset["key"] = subset["name"].map(german_sort_key)
    subset = subset.sort_values(
        ["key", "confidence"], ascending=[True, False], kind="stable"
    )

    copies = []
    used_names = set()
    targets = {}
    starts = {}
    ranks = {}

    for row, item in subset.iterrows():

        rank = ranks[item["name"]] = ranks.get(item["name"], 0) + 1
        start = max(0.0, float(item["start"]) - padding)

        # Bei AudioMoth-Namen auf volle Sekunden, damit die Uhrzeit im
        # Namen des Ausschnitts genau stimmt
        if extract_audiomoth_datetime(item["File"]) is not None:
            start = float(math.floor(start))
        end = float(item["end"]) if not pd.isna(item["end"]) else float(item["start"]) + 3.0
        end += padding

        folder = safe_folder_name(item["name"]) if per_species_folders else ""
        counter = 1
        candidate = os.path.join(
            folder, excerpt_file_name(item["name"], rank, item["File"], start)
        )

        while candidate.lower() in used_names:
            counter += 1
            candidate = os.path.join(
                folder, excerpt_file_name(item["name"], rank, item["File"], start, counter)
            )

        used_names.add(candidate.lower())
        copies.append((item["File"], candidate, start, end))
        targets[row] = candidate
        starts[row] = start

    index = subset.index
    return (
        index,
        copies,
        pd.Series([targets[r] for r in index], index=index, dtype=object),
        pd.Series([starts[r] for r in index], index=index, dtype=float),
    )


def write_wav_excerpt(source, target, start, end):
    """
    Bereich start … end (Sekunden) einer PCM-WAV-Datei als neue WAV-Datei
    schreiben – Abtastrate, Bittiefe und Kanäle bleiben wie im Original.
    """

    with wave.open(source, "rb") as wav:

        rate = wav.getframerate()
        total = wav.getnframes()

        first = min(max(0, int(round(start * rate))), total)
        last = min(max(first, int(math.ceil(end * rate))), total)

        if last <= first:
            raise ValueError("Ausschnitt liegt hinter dem Dateiende")

        wav.setpos(first)
        data = wav.readframes(last - first)

        params = (wav.getnchannels(), wav.getsampwidth(), rate)

    temporary = target + ".tmp"

    with wave.open(temporary, "wb") as out:
        out.setnchannels(params[0])
        out.setsampwidth(params[1])
        out.setframerate(params[2])
        out.writeframes(data)

    os.replace(temporary, target)


def write_export_csv(
    raw_df, df, rows, targets, csv_path, locations=None, excerpt_starts=None,
):
    """
    CSV der exportierten Erkennungen schreiben, Dateipfade relativ zum
    Zielordner. Die Prüfungen dieser Erkennungen kommen in eine eigene
    Prüfdatei daneben, zugeordnet über die neuen Pfade – so bleiben sie
    erhalten, wenn der exportierte Datensatz im Player geöffnet wird.

    Der Recorder steht als eigene Spalte in der CSV (die neuen Pfade haben
    keine Recorder-Ordner mehr); mit locations kommt eine Standortdatei
    für die exportierten Recorder dazu.

    Mit excerpt_starts (Ausschnitt-Export) zeigen Start/Ende auf den
    Ausschnitt; Originaldatei und -zeit, Rufzeit und Koordinaten kommen
    als eigene Spalten dazu (Angaben für eine Rufdatenbank).

    Rückgabe: Pfad der Prüfdatei oder None, wenn nichts geprüft war.
    """

    export_df = raw_df.loc[rows].copy()
    export_df["File"] = targets.loc[rows].values
    review_df = df.loc[rows]

    if excerpt_starts is not None:
        offset = excerpt_starts.loc[rows].to_numpy()
        review_df = review_df.copy()

        for column in ("Start (s)", "End (s)"):
            review_df[column] = (df.loc[rows, column].to_numpy() - offset).round(3)
            export_df[column] = review_df[column].values

        export_df["Originaldatei"] = df.loc[rows, "File"].values
        export_df["Original Start (s)"] = df.loc[rows, "Start (s)"].values
        export_df["Ausschnitt ab (s)"] = offset.round(3)

        if "File datetime" in df.columns:
            times = detection_times(df.loc[rows])
            export_df["Rufzeit"] = (
                times.dt.strftime("%Y-%m-%d %H:%M:%S").fillna("").values
            )

        for column in (CORRECTED_COLUMN, REVIEW_COLUMN, NOTE_COLUMN):
            export_df[column] = df.loc[rows, column].values

        if RECORDER_COLUMN in df.columns and locations:
            recorders = df.loc[rows, RECORDER_COLUMN]
            export_df["Breite"] = recorders.map(
                lambda r: locations.get(r, {}).get("lat", "")
            ).values
            export_df["Länge"] = recorders.map(
                lambda r: locations.get(r, {}).get("lon", "")
            ).values

    # Sonnenbezug (wenn ein Standort festgelegt ist): Text und Minuten
    if SUN_COLUMN in df.columns and (df.loc[rows, SUN_COLUMN] != "").any():
        export_df[SUN_COLUMN] = df.loc[rows, SUN_COLUMN].values
        for column in (SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN):
            export_df[column] = df.loc[rows, column].round().astype("Int64").values

    if RECORDER_COLUMN in df.columns and (df.loc[rows, RECORDER_COLUMN] != "").any():
        export_df[RECORDER_COLUMN] = df.loc[rows, RECORDER_COLUMN].values

        if locations:
            exported = set(df.loc[rows, RECORDER_COLUMN])
            write_location_file(
                location_file_path(csv_path),
                {r: v for r, v in locations.items() if r in exported},
            )

    export_df.to_csv(csv_path, index=False)

    table = build_review_table(review_df, list(targets.loc[rows]))

    if table.empty:
        return None

    review_path = review_file_path(csv_path)
    write_review_file(review_path, table)

    return review_path


class ExportDialog(SpeciesSelectionDialog):

    def __init__(
        self, dataframe, species, checked, parent=None,
        statuses=DEFAULT_STATUSES, use_corrected=True,
        top_n=0, excerpts=False, padding=1.0,
    ):
        super().__init__(
            species,
            parent,
            title="Datensatz exportieren",
            prompt="Arten auswählen, deren WAV-Dateien in einen neuen Ordner\n"
                   "kopiert werden (die Originale bleiben unverändert):",
            ok_text="Zielordner wählen …",
            checked=checked,
        )

        self.resize(460, 700)
        self.dataframe = dataframe

        # Prüfung – wie im Diagramm, Standard: alles außer „falsch“
        self.extra_layout.addWidget(QLabel("Prüfung:"))

        self.status_checkboxes = {}
        status_layout = QHBoxLayout()

        for status, label in STATUS_LABELS.items():
            checkbox = QCheckBox(REVIEW_DISPLAY.get(status, label))
            checkbox.setChecked(status in statuses)
            checkbox.toggled.connect(self.update_summary)
            self.status_checkboxes[status] = checkbox
            status_layout.addWidget(checkbox)

        status_layout.addStretch()
        self.extra_layout.addLayout(status_layout)

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setToolTip(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        )
        self.corrected_checkbox.setChecked(use_corrected)
        self.corrected_checkbox.toggled.connect(self.update_summary)
        self.extra_layout.addWidget(self.corrected_checkbox)

        confidence_layout = QHBoxLayout()

        self.confidence_range = ConfidenceRangeWidget(
            0.0, 1.0, tooltip="Gilt nicht für bestätigte Erkennungen.",
        )
        confidence_layout.addWidget(self.confidence_range)
        confidence_layout.addWidget(QLabel("(gilt nicht für bestätigte)"))
        confidence_layout.addStretch()
        self.extra_layout.addLayout(confidence_layout)

        # Nur die besten N je Art (wie „🏆 je Art“ in der Tabelle)
        top_layout = QHBoxLayout()
        top_layout.addWidget(QLabel(with_emoji("🏆", "Je Art:")))

        self.top_spin = QSpinBox()
        self.top_spin.setRange(0, 999)
        self.top_spin.setSpecialValueText("alle")
        self.top_spin.setValue(int(top_n or 0))
        self.top_spin.setToolTip(
            "Nur die Erkennungen mit der höchsten Confidence je Art exportieren\n"
            "(nach Prüfung und Mindest-Confidence) – z. B. die besten 3\n"
            "bestätigten Rufe je Art als Referenzen. 0 = alle."
        )
        self.top_spin.valueChanged.connect(self.update_summary)
        top_layout.addWidget(self.top_spin)
        top_layout.addWidget(QLabel("beste Erkennungen"))
        top_layout.addStretch()
        self.extra_layout.addLayout(top_layout)

        # Ausschnitte statt ganzer Aufnahmen
        excerpt_layout = QHBoxLayout()

        self.excerpt_checkbox = QCheckBox("Nur Ausschnitte als eigene WAVs, ±")
        self.excerpt_checkbox.setToolTip(
            "Je Erkennung eine kurze WAV-Datei (Erkennung plus Vor- und\n"
            "Nachlauf) statt der ganzen Aufnahme – etwa als Referenzrufe\n"
            "für eine Datenbank. Name: Art_Rang_Originaldatei_Beginn.wav,\n"
            "Rang 01 = höchste Confidence der Art. Die CSV nennt dazu\n"
            "Originaldatei, Rufzeit, Recorder und Koordinaten."
        )
        self.excerpt_checkbox.setChecked(bool(excerpts))
        self.excerpt_checkbox.toggled.connect(self.update_summary)
        excerpt_layout.addWidget(self.excerpt_checkbox)

        self.padding_spin = QDoubleSpinBox()
        self.padding_spin.setRange(0.0, 30.0)
        self.padding_spin.setSingleStep(0.5)
        self.padding_spin.setDecimals(1)
        self.padding_spin.setSuffix(" s")
        self.padding_spin.setValue(float(padding))
        self.padding_spin.setToolTip("Vor- und Nachlauf um die Erkennung")
        self.padding_spin.valueChanged.connect(self.update_summary)
        self.excerpt_checkbox.toggled.connect(self.padding_spin.setEnabled)
        self.padding_spin.setEnabled(bool(excerpts))
        excerpt_layout.addWidget(self.padding_spin)
        excerpt_layout.addStretch()
        self.extra_layout.addLayout(excerpt_layout)

        self.per_species_checkbox = QCheckBox("Unterordner pro Art anlegen")
        self.extra_layout.addWidget(self.per_species_checkbox)

        self.csv_checkbox = QCheckBox(
            "CSV der exportierten Erkennungen mit ablegen\n"
            "(lässt sich direkt wieder im Player öffnen,\n"
            "die Prüfungen kommen in eine Prüfdatei daneben)"
        )
        self.csv_checkbox.setChecked(True)
        self.extra_layout.addWidget(self.csv_checkbox)

        self.summary_label = QLabel()
        self.extra_layout.addWidget(self.summary_label)

        self.list_widget.itemChanged.connect(self.update_summary)
        self.confidence_range.rangeChanged.connect(self.update_summary)

        self.update_summary()

    def min_confidence(self):
        return self.confidence_range.minimum()

    def max_confidence(self):
        return self.confidence_range.maximum()

    def top_n(self):
        return self.top_spin.value()

    def excerpts(self):
        return self.excerpt_checkbox.isChecked()

    def padding(self):
        return self.padding_spin.value()

    def statuses(self):
        return {
            status for status, c in self.status_checkboxes.items() if c.isChecked()
        }

    def use_corrected(self):
        return self.corrected_checkbox.isChecked()

    def per_species_folders(self):
        return self.per_species_checkbox.isChecked()

    def write_csv(self):
        return self.csv_checkbox.isChecked()

    def update_summary(self, *_args):

        df = self.dataframe
        mask, _names = export_selection(
            df,
            self.selected_species(),
            self.min_confidence(),
            self.statuses(),
            self.use_corrected(),
            max_confidence=self.max_confidence(),
            top_n=self.top_n(),
        )

        subset = df.loc[mask, "File"]

        files = subset.unique()
        missing = sum(1 for f in files if not os.path.isfile(f))

        if self.excerpts():
            seconds = (
                (df.loc[mask, "End (s)"] - df.loc[mask, "Start (s)"]).fillna(3.0)
                + 2 * self.padding()
            ).sum()
            text = (
                f"{len(subset)} Ausschnitte aus {len(files)} Dateien "
                f"(zusammen etwa {de_number(seconds / 60, 1)} min)"
            )
        else:
            size = sum(os.path.getsize(f) for f in files if os.path.isfile(f))
            text = (
                f"{len(subset)} Erkennungen in {len(files)} Dateien "
                f"({format_size(size)})"
            )

        if missing:
            text += f"\n⚠ {missing} Dateien nicht gefunden"

        self.summary_label.setText(text)
        self.ok_button.setEnabled(len(files) > 0)


def format_size(num_bytes):

    size = float(num_bytes)

    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024

    return f"{size:.1f} TB"


class CopyWorker(QThread):
    """Kopiert die Dateien im Hintergrund, damit die Oberfläche reagiert."""

    progress = pyqtSignal(int, str)
    done = pyqtSignal(int, int, list)  # kopiert, übersprungen, Fehler

    def __init__(self, copies, target_directory, parent=None):
        super().__init__(parent)

        self.copies = copies
        self.target_directory = target_directory
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):

        copied = 0
        skipped = 0
        errors = []

        for i, item in enumerate(self.copies):

            source, relative_target = item[:2]
            excerpt = item[2:] if len(item) == 4 else None

            if self._cancelled:
                break

            self.progress.emit(i, os.path.basename(source))
            target = os.path.join(self.target_directory, relative_target)

            try:

                if not os.path.isfile(source):
                    raise FileNotFoundError("Datei nicht gefunden")

                # Ausschnitt (Quelle, Ziel, Start, Ende): nur diesen Bereich
                if excerpt is not None:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    write_wav_excerpt(source, target, *excerpt)
                    copied += 1
                    continue

                # Bereits vorhandene, identische Datei nicht erneut kopieren
                if (
                    os.path.isfile(target)
                    and os.path.getsize(target) == os.path.getsize(source)
                ):
                    skipped += 1
                    continue

                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(source, target)
                copied += 1

            except Exception as e:
                errors.append(f"{source}: {e}")

        self.progress.emit(len(self.copies), "")
        self.done.emit(copied, skipped, errors)



# ============================================================
# Diagramm: Einstellungen und Datenauswahl
# ============================================================

_GERMAN_SORT = str.maketrans({"ä": "a", "ö": "o", "ü": "u"})


def german_sort_key(text):
    """Alphabetisch mit Umlauten wie Grundbuchstaben (Ä wie A)."""
    return str(text).casefold().translate(_GERMAN_SORT)


CHART_COLUMNS = [
    "Common name",
    "Scientific name",
    "Confidence",
    "Start (s)",
    "File datetime",
    REVIEW_COLUMN,
    CORRECTED_COLUMN,
    SUNSET_COLUMN,
    SUNRISE_COLUMN,
]

# Nacht (Sonnenuntergang bis -aufgang) im Diagramm
NIGHT_SHADE_COLOR = "#dde5f0"
SUN_LINE_COLOR = "#c26a00"

# Bezugsdatum für die Darstellung „alle Nächte übereinander“
NIGHT_BASE = pd.Timestamp("2000-01-01")


class ChartSettings:
    """Einstellungen für das Diagramm; werden in QSettings gespeichert."""

    CHART_TYPES = {
        "timeline": "Rufzeiten je Art",
        "hours": "Heatmap Art × Stunde (alle Nächte zusammen)",
        "nights": "Nachweismatrix Art × Nacht",
    }

    TIME_AXES = {
        "datetime": "Datum und Uhrzeit",
        "night": "Uhrzeit – alle Nächte übereinander (12–12 Uhr)",
    }

    NAME_STYLES = {
        "common": "deutsch",
        "both": "deutsch und wissenschaftlich",
    }

    COLORS = {
        "status": "nach Prüfstatus",
        "confidence": "nach Confidence",
        "single": "einheitlich",
    }

    SORTS = {
        "alpha": "alphabetisch",
        "count": "nach Anzahl der Erkennungen",
        "time": "nach mittlerer Rufzeit in der Nacht",
    }

    # Auswahllisten: Attribut → erlaubte Werte
    CHOICES = {
        "chart_type": CHART_TYPES,
        "time_axis": TIME_AXES,
        "names": NAME_STYLES,
        "color_by": COLORS,
        "sort": SORTS,
    }

    def __init__(self):
        self.statuses = set(DEFAULT_STATUSES)
        self.use_corrected = True
        self.min_confidence = 0.0
        self.max_confidence = 1.0
        self.chart_type = "timeline"
        self.time_axis = "datetime"
        self.names = "common"
        self.color_by = "status"
        self.sort = "alpha"
        self.min_count = 1
        self.show_counts = False
        self.show_sun = True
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

        statuses = statuses_from_text(get("statuses", str))

        if statuses:
            settings.statuses = statuses

        for attribute, kind in (
            ("use_corrected", bool),
            ("min_confidence", float),
            ("max_confidence", float),
            ("min_count", int),
            ("show_counts", bool),
            ("show_sun", bool),
            ("title", str),
        ):
            value = get(attribute, kind)
            if value is not None:
                setattr(settings, attribute, value)

        for attribute, options in cls.CHOICES.items():
            value = get(attribute, str)
            if value in options:
                setattr(settings, attribute, value)

        settings.min_count = max(1, int(settings.min_count))

        excluded = get("excluded_species", str)
        if excluded:
            settings.excluded_species = set(excluded.split("\n"))

        return settings

    def save(self, qsettings):

        qsettings.setValue("chart/statuses", statuses_to_text(self.statuses))
        qsettings.setValue("chart/use_corrected", self.use_corrected)
        qsettings.setValue("chart/min_confidence", float(self.min_confidence))
        qsettings.setValue("chart/max_confidence", float(self.max_confidence))
        for attribute in self.CHOICES:
            qsettings.setValue("chart/" + attribute, getattr(self, attribute))
        qsettings.setValue("chart/min_count", int(self.min_count))
        qsettings.setValue("chart/show_counts", self.show_counts)
        qsettings.setValue("chart/show_sun", self.show_sun)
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
    - Der Confidence-Bereich (von … bis) gilt nicht für bestätigte Erkennungen.

    Rückgabe: DataFrame mit den Spalten "species", "time", "status",
    "confidence", "sunset" und "sunrise" (Sonnenuntergang und -aufgang der
    Nacht, NaT ohne Standort).
    """

    species, status = effective_detections(df, settings.use_corrected)
    times = detection_times(df)

    mask = (
        review_mask(
            df, status, settings.statuses,
            settings.min_confidence, settings.max_confidence,
        )
        & ~species.isin(settings.excluded_species)
        & (species != "")
        & times.notna()
    )

    def sun(column):
        if column in df.columns:
            return pd.to_datetime(df[column], errors="coerce")[mask]
        return pd.Series(pd.NaT, index=df.index)[mask]

    return pd.DataFrame({
        "species": species[mask],
        "time": times[mask],
        "status": status[mask],
        "confidence": df["Confidence"][mask].astype(float),
        "sunset": sun(SUNSET_COLUMN),
        "sunrise": sun(SUNRISE_COLUMN),
    })


def chart_species(data, sort="alpha", min_count=1):
    """
    Arten für das Diagramm in Darstellungsreihenfolge (von oben nach unten)
    und die Anzahl ihrer Erkennungen. Arten mit weniger als min_count
    Erkennungen fallen weg.
    """

    counts = data["species"].value_counts()
    counts = counts[counts >= max(1, int(min_count))]

    species = sorted(counts.index, key=german_sort_key)

    if sort == "count":
        species.sort(key=lambda name: -counts[name])   # stabil: sonst alphabetisch
    elif sort == "time":
        median = fold_to_night(data["time"]).groupby(data["species"]).median()
        species.sort(key=lambda name: median[name])

    return species, counts


def night_hours(times):
    """Stunde in der Nacht als Zahl: 12 bis 36 (12 Uhr bis 12 Uhr am Folgetag)."""

    return (fold_to_night(times) - NIGHT_BASE).dt.total_seconds() / 3600


def hour_matrix(data, species):
    """
    Erkennungen je Art (Zeilen, in der Reihenfolge von species) und Stunde
    (Spalten 12 … 35, über alle Nächte zusammengezählt). Die Spalten reichen
    lückenlos von der ersten bis zur letzten Stunde mit Erkennungen.
    """

    data = data[data["species"].isin(species)]
    hours = night_hours(data["time"]).astype(int)

    table = pd.crosstab(data["species"], hours)
    columns = range(int(hours.min()), int(hours.max()) + 1) if len(hours) else []

    return table.reindex(index=list(species), columns=columns, fill_value=0)


# Bester Prüfstatus einer Art in einer Nacht (Nachweismatrix)
STATUS_RANK = [STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE, STATUS_REJECTED]


def night_matrix(data, species, nights=None):
    """
    Nachweismatrix: Erkennungen je Art (Zeilen) und Nacht (Spalten, Datum des
    Abends) und der beste Prüfstatus jeder Zelle: bestätigt vor unsicher vor
    ungeprüft vor falsch. Leere Zellen (Anzahl 0) haben den Status ungeprüft.

    nights: alle Nächte, die als Spalte erscheinen sollen (auch ohne
    Nachweis der gezeigten Arten); Standard: die Nächte in data.

    Rückgabe: (Anzahl, Status) als DataFrames gleicher Form.
    """

    data = data[data["species"].isin(species)]
    night = night_of(data["time"])

    if nights is None:
        nights = night
    columns = sorted(pd.Series(nights).dropna().unique())

    counts = pd.crosstab(data["species"], night).reindex(
        index=list(species), columns=columns, fill_value=0
    )

    rank = data["status"].map({status: i for i, status in enumerate(STATUS_RANK)})
    best = rank.groupby([data["species"], night]).min().unstack()
    best = best.reindex(index=list(species), columns=columns)

    status = best.apply(
        lambda column: column.map(lambda r: STATUS_RANK[int(r)] if pd.notna(r) else STATUS_NONE)
    )

    return counts, status


def sun_range_text(event, times):
    """„SU 17:54“ bzw. „SU 17:41–18:05“ für mehrere Nächte."""

    # früheste/späteste Uhrzeit über die Nacht gerechnet (12–12 Uhr)
    folded = fold_to_night(times)
    earliest = times[folded == folded.min()].iloc[0].strftime("%H:%M")
    latest = times[folded == folded.max()].iloc[0].strftime("%H:%M")

    return f"{event} {earliest}" if earliest == latest else f"{event} {earliest}–{latest}"


def draw_sun(ax, data, night_mode):
    """
    Nacht (Sonnenuntergang bis -aufgang) blass hinterlegen, Untergang und
    Aufgang als gestrichelte Linien. Rückgabe: die gezeichneten Zeitpunkte
    (für die Achsengrenzen) oder eine leere Liste.
    """

    nights = data[["sunset", "sunrise"]].dropna().drop_duplicates()

    if nights.empty:
        return []

    line = dict(color=SUN_LINE_COLOR, linestyle="--", linewidth=1, alpha=0.8, zorder=1)
    label_transform = ax.get_xaxis_transform()

    if night_mode:
        sunsets = fold_to_night(nights["sunset"])
        sunrises = fold_to_night(nights["sunrise"])
        sunset = sunsets.min() + (sunsets.max() - sunsets.min()) / 2
        sunrise = sunrises.min() + (sunrises.max() - sunrises.min()) / 2

        ax.axvspan(sunset, sunrise, color=NIGHT_SHADE_COLOR, zorder=0, lw=0)

        for value, event, times in (
            (sunset, "SU", nights["sunset"]), (sunrise, "SA", nights["sunrise"]),
        ):
            ax.axvline(value, **line)
            ax.text(
                value, 1.0, sun_range_text(event, times) + " ",
                transform=label_transform, rotation=90, ha="right", va="top",
                fontsize=8, color=SUN_LINE_COLOR,
            )

        return [sunsets.min(), sunsets.max(), sunrises.min(), sunrises.max()]

    for sunset, sunrise in nights.itertuples(index=False):
        ax.axvspan(sunset, sunrise, color=NIGHT_SHADE_COLOR, zorder=0, lw=0)
        ax.axvline(sunset, **line)
        ax.axvline(sunrise, **line)

    return list(nights["sunset"]) + list(nights["sunrise"])


def detection_times(df):
    """Rufzeit: Dateistart (AudioMoth-Dateiname) + Start (s); NaT, wenn unbekannt."""

    return (
        pd.to_datetime(df["File datetime"], errors="coerce")
        + pd.to_timedelta(df["Start (s)"], unit="s")
    )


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
# Artenübersicht und Plausibilität (Artenliste)
# ============================================================

# Nachweisstatus einer Art – aus den Prüfungen ihrer Erkennungen
EVIDENCE_VERIFIED = "verifiziert"          # mindestens eine bestätigt
EVIDENCE_UNCERTAIN = "unsicher"            # keine bestätigt, mindestens eine unsicher
EVIDENCE_UNVERIFIED = "nicht verifiziert"  # nur ungeprüfte (und ggf. falsche)
EVIDENCE_REJECTED = "verworfen"            # alle als falsch markiert

EVIDENCE_ORDER = {
    EVIDENCE_VERIFIED: 0,
    EVIDENCE_UNCERTAIN: 1,
    EVIDENCE_UNVERIFIED: 2,
    EVIDENCE_REJECTED: 3,
}

EVIDENCE_COLORS = {
    EVIDENCE_VERIFIED: REVIEW_COLORS[STATUS_CONFIRMED],
    EVIDENCE_UNCERTAIN: REVIEW_COLORS[STATUS_UNCERTAIN],
    EVIDENCE_REJECTED: REVIEW_COLORS[STATUS_REJECTED],
}

# Hinweis für Arten, die nicht auf der Artenliste stehen
IMPLAUSIBLE_TEXT = "nicht auf Artenliste"
PLAUSIBILITY_COLOR = "#c26a00"

SUMMARY_COLUMNS = [
    "Art",
    "Wissenschaftlicher Name",
    "Nachweis",
    "Erkennungen",
    "bestätigt",
    "unsicher",
    "ungeprüft",
    "falsch",
    "Nächte",
    "Erster Nachweis",
    "Letzter Nachweis",
    "Max. Confidence",
    "Gerät/Standort",
    "Hinweis",
]

SUMMARY_TOOLTIPS = {
    "Nachweis": (
        "verifiziert: mindestens eine Erkennung bestätigt\n"
        "unsicher: keine bestätigt, mindestens eine unsicher\n"
        "nicht verifiziert: nur ungeprüfte Erkennungen\n"
        "verworfen: alle Erkennungen als falsch markiert"
    ),
    "Erkennungen": (
        "Gezählte Erkennungen: alles außer „falsch“, im eingestellten\n"
        "Confidence-Bereich (gilt nicht für bestätigte)."
    ),
    "bestätigt": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "unsicher": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "ungeprüft": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "falsch": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "Nächte": "Nächte (12 bis 12 Uhr) mit mindestens einer gezählten Erkennung",
    "Erster Nachweis": "Früheste gezählte Erkennung (Rufzeit)",
    "Letzter Nachweis": "Späteste gezählte Erkennung (Rufzeit)",
    "Max. Confidence": "Höchste BirdNET-Confidence der gezählten Erkennungen",
    "Gerät/Standort": "Ordnername über den Tagesordnern, z. B. MOTTE1",
    "Hinweis": "⚠ = Art steht nicht auf der Artenliste (Fehlbestimmung wahrscheinlich)",
}


def is_non_species(scientific_name):
    """BirdNET-Klasse ohne Tierart (Motor, Sirene, Hund, menschliche Stimme …)."""

    if is_missing(scientific_name):
        return False

    return str(scientific_name).strip().casefold() in BIRDNET_NON_SPECIES


def scientific_lookup(df):
    """
    Deutscher Name -> wissenschaftlicher Name: aus den BirdNET-Spalten der CSV,
    ergänzt um artnamen_de.csv (für korrigierte Arten, die BirdNET nie
    gemeldet hat, z. B. Waldohreule).
    """

    lookup = {}

    for scientific, german in german_names_with_scientific():
        lookup.setdefault(german, scientific)

    names = df.dropna(subset=["Common name", "Scientific name"])
    lookup.update(
        zip(names["Common name"].astype(str), names["Scientific name"].astype(str))
    )

    return lookup


def german_names_with_scientific():
    """(wissenschaftlicher Name, deutscher Name) aus artnamen_de.csv."""

    try:
        table = pd.read_csv(
            GERMAN_NAMES_FILE, dtype=str, comment="#", encoding="utf-8-sig"
        ).dropna()
    except (OSError, ValueError, pd.errors.ParserError):
        return []

    return [
        (" ".join(scientific.split()), german.strip())
        for scientific, german in table.iloc[:, :2].itertuples(index=False)
    ]


def night_of(times):
    """Datum des Abends, zu dem eine Rufzeit gehört (Nacht von 12 bis 12 Uhr)."""
    return (times - pd.Timedelta(hours=12)).dt.normalize()


def species_summary(
    df,
    use_corrected=True,
    min_confidence=0.0,
    hide_non_species=True,
    hide_rejected=False,
    allowed=None,
    max_confidence=1.0,
):
    """
    Artenübersicht: eine Zeile pro Art (bei use_corrected die korrigierte Art)
    mit Nachweisstatus, Anzahl Erkennungen je Prüfstatus, Nächten, erstem und
    letztem Nachweis, höchster Confidence und Gerät/Standort.

    Gezählt (Erkennungen, Nächte, Zeitraum, Confidence) wird nach denselben
    Regeln wie im Diagramm: alles außer „falsch“, Confidence von
    min_confidence bis max_confidence (gilt nicht für bestätigte).

    allowed: Schlüssel (species_key) der Artenliste; Arten, die nicht darauf
    stehen, bekommen den Hinweis IMPLAUSIBLE_TEXT. None = keine Prüfung.
    """

    species, status = effective_detections(df, use_corrected)

    scientific = df["Scientific name"].fillna("").astype(str)

    if use_corrected:
        lookup = scientific_lookup(df)
        corrected = df[CORRECTED_COLUMN]
        scientific = scientific.where(
            corrected == "", corrected.map(lambda name: lookup.get(name, ""))
        )

    times = detection_times(df)

    data = pd.DataFrame({
        "species": species,
        "scientific": scientific,
        "status": status,
        "counted": review_mask(
            df, status, DEFAULT_STATUSES, min_confidence, max_confidence
        ),
        "time": times,
        "night": night_of(times),
        "confidence": df["Confidence"],
        "recorder": df["File"].map(recorder_name),
    })

    data = data[data["species"] != ""]

    if hide_non_species:
        data = data[~data["scientific"].map(is_non_species)]

    rows = []

    for name, group in data.groupby("species", sort=False):

        counts = group["status"].value_counts()
        confirmed = int(counts.get(STATUS_CONFIRMED, 0))
        uncertain = int(counts.get(STATUS_UNCERTAIN, 0))
        unreviewed = int(counts.get(STATUS_NONE, 0))
        rejected = int(counts.get(STATUS_REJECTED, 0))

        if confirmed:
            evidence = EVIDENCE_VERIFIED
        elif uncertain:
            evidence = EVIDENCE_UNCERTAIN
        elif unreviewed:
            evidence = EVIDENCE_UNVERIFIED
        else:
            evidence = EVIDENCE_REJECTED

        if hide_rejected and evidence == EVIDENCE_REJECTED:
            continue

        names = group["scientific"][group["scientific"] != ""]
        scientific_name = names.mode().iloc[0] if not names.empty else ""

        counted = group[group["counted"]]

        implausible = (
            allowed is not None
            and scientific_name != ""
            and not is_non_species(scientific_name)
            and species_key(scientific_name) not in allowed
        )

        rows.append({
            "Art": name,
            "Wissenschaftlicher Name": scientific_name,
            "Nachweis": evidence,
            "Erkennungen": len(counted),
            "bestätigt": confirmed,
            "unsicher": uncertain,
            "ungeprüft": unreviewed,
            "falsch": rejected,
            "Nächte": int(counted["night"].dropna().nunique()),
            "Erster Nachweis": counted["time"].min(),
            "Letzter Nachweis": counted["time"].max(),
            "Max. Confidence": counted["confidence"].max(),
            "Gerät/Standort": ", ".join(sorted(set(counted["recorder"]) - {""})),
            "Hinweis": IMPLAUSIBLE_TEXT if implausible else "",
        })

    summary = pd.DataFrame(rows, columns=SUMMARY_COLUMNS)

    return summary.sort_values(
        "Art", key=lambda column: column.map(german_sort_key)
    ).reset_index(drop=True)


def format_summary_value(column, value):
    """Wert der Artenübersicht als Text (deutsches Datums- und Zahlenformat)."""

    if column in ("Erster Nachweis", "Letzter Nachweis"):
        return "" if pd.isna(value) else value.strftime("%d.%m.%Y %H:%M")

    if column == "Max. Confidence":
        return "" if pd.isna(value) else f"{float(value):.2f}".replace(".", ",")

    if is_missing(value):
        return ""

    return str(value)


def summary_as_text(summary):
    """Artenübersicht als Texttabelle (für CSV, Zwischenablage)."""

    return pd.DataFrame({
        column: [format_summary_value(column, v) for v in summary[column]]
        for column in summary.columns
    }, columns=list(summary.columns))


def write_summary_csv(summary, path):
    """CSV für Excel (deutsch): Semikolon, Dezimalkomma, UTF-8 mit BOM."""
    summary_as_text(summary).to_csv(path, sep=";", index=False, encoding="utf-8-sig")


def read_species_list(path):
    """
    Artenliste lesen -> Menge von species_key.

    Unterstützt: eine Art pro Zeile, BirdNET-Artenlisten
    ("Strix aluco_Waldkauz") und CSV-/Tabellendateien mit dem
    wissenschaftlichen Namen in der ersten Spalte (z. B. artnamen_de.csv).
    Kopfzeilen, Kommentare (#), BirdNET-Klassen ohne Tierart (Human vocal …)
    und Zeilen ohne wissenschaftlichen Namen werden übersprungen.
    """

    keys = set()

    with open(path, encoding="utf-8-sig", errors="replace") as f:

        for line in f:

            line = line.strip()

            if not line or line.startswith("#"):
                continue

            if "_" in line:
                name = line.split("_", 1)[0]
            else:
                name = re.split(r"[,;\t]", line, maxsplit=1)[0]

            name = " ".join(name.strip().strip('"').split())
            parts = name.split()

            if (
                len(parts) < 2
                or is_non_species(name)
                or name.casefold() in ("scientific name", "wissenschaftlicher name")
                or not parts[0][:1].isupper()
                or not parts[1].replace("-", "").isalpha()
                or not parts[1].islower()
            ):
                continue

            keys.add(species_key(name))

    return keys


def builtin_species_list():
    """Eingebaute Artenliste: alle Arten aus artnamen_de.csv."""
    return set(german_names())


def implausible_mask(scientific_names, allowed):
    """Erkennungen, deren Art nicht auf der Artenliste steht (ohne Nicht-Vogel-Klassen)."""

    if allowed is None:
        return pd.Series(False, index=scientific_names.index)

    names = scientific_names.fillna("").astype(str)

    return (
        (names != "")
        & ~names.map(is_non_species)
        & ~names.map(species_key).isin(allowed)
    )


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

        self.confidence_range = ConfidenceRangeWidget(
            settings.min_confidence, settings.max_confidence,
            tooltip="Gilt nicht für bestätigte Erkennungen.",
        )
        confidence_layout.addWidget(self.confidence_range)
        confidence_layout.addStretch()

        detections_layout.addLayout(confidence_layout)
        detections_layout.addWidget(self._hint(
            "Gilt nicht für bestätigte Erkennungen."
        ))

        right.addWidget(detections_box)

        # ---------------- Darstellung ----------------
        display_box = QGroupBox("Darstellung")
        display_layout = QFormLayout(display_box)

        self.chart_type_combo = self._combo(ChartSettings.CHART_TYPES, settings.chart_type)
        self.chart_type_combo.setToolTip(
            "Rufzeiten: jede Erkennung als Strich auf der Zeitachse.\n"
            "Heatmap: Erkennungen je Art und Stunde, alle Nächte zusammengezählt.\n"
            "Nachweismatrix: in welcher Nacht die Art nachgewiesen wurde,\n"
            "Farbe = bester Prüfstatus, Zahl = Erkennungen in der Nacht."
        )
        display_layout.addRow("Diagramm:", self.chart_type_combo)

        self.time_axis_combo = self._combo(ChartSettings.TIME_AXES, settings.time_axis)
        display_layout.addRow("Zeitachse:", self.time_axis_combo)

        self.color_combo = self._combo(ChartSettings.COLORS, settings.color_by)
        display_layout.addRow("Farbe:", self.color_combo)

        self.sort_combo = self._combo(ChartSettings.SORTS, settings.sort)
        display_layout.addRow("Arten sortieren:", self.sort_combo)

        self.names_combo = self._combo(ChartSettings.NAME_STYLES, settings.names)
        display_layout.addRow("Artnamen:", self.names_combo)

        self.min_count_spin = QSpinBox()
        self.min_count_spin.setRange(1, 100000)
        self.min_count_spin.setValue(settings.min_count)
        self.min_count_spin.setSuffix(" Erkennungen")
        self.min_count_spin.setSpecialValueText("alle Arten")
        self.min_count_spin.setToolTip(
            "Arten mit weniger Erkennungen werden ausgeblendet,\n"
            "z. B. um bei ungeprüften Daten Einzelmeldungen wegzulassen."
        )
        display_layout.addRow("Arten ab:", self.min_count_spin)

        self.counts_checkbox = QCheckBox("Anzahl der Erkennungen als Spalte rechts")
        self.counts_checkbox.setChecked(settings.show_counts)
        display_layout.addRow("", self.counts_checkbox)

        self.sun_checkbox = QCheckBox("Sonnenuntergang und -aufgang einzeichnen")
        self.sun_checkbox.setToolTip(
            "Nacht blau hinterlegt, Untergang (SU) und Aufgang (SA) gestrichelt.\n"
            f"Braucht den Standort der Recorder („{with_emoji('📍', 'Standort …')}“)."
        )
        self.sun_checkbox.setChecked(settings.show_sun)
        display_layout.addRow("", self.sun_checkbox)

        self.title_edit = QLineEdit(settings.title)
        self.title_edit.setPlaceholderText("ohne Titel")
        display_layout.addRow("Titel:", self.title_edit)

        right.addWidget(display_box)
        right.addStretch()

        self.chart_type_combo.currentIndexChanged.connect(self._update_display_options)
        self._update_display_options()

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

    def _update_display_options(self):
        # Zeitachse und Farbe gibt es nur bei den Rufzeiten
        timeline = self.chart_type_combo.currentData() == "timeline"
        self.time_axis_combo.setEnabled(timeline)
        self.color_combo.setEnabled(timeline)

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
        settings.min_confidence = round(self.confidence_range.minimum(), 2)
        settings.max_confidence = round(self.confidence_range.maximum(), 2)
        settings.chart_type = self.chart_type_combo.currentData()
        settings.time_axis = self.time_axis_combo.currentData()
        settings.color_by = self.color_combo.currentData()
        settings.sort = self.sort_combo.currentData()
        settings.min_count = self.min_count_spin.value()
        settings.names = self.names_combo.currentData()
        settings.show_counts = self.counts_checkbox.isChecked()
        settings.show_sun = self.sun_checkbox.isChecked()
        settings.title = self.title_edit.text().strip()

        return settings


# ============================================================
# Diagrammfenster
# ============================================================

# Farben nach Prüfstatus; Zeichenreihenfolge: ungeprüft zuunterst
CHART_STATUS_COLORS = {
    STATUS_CONFIRMED: REVIEW_COLORS[STATUS_CONFIRMED],
    STATUS_UNCERTAIN: REVIEW_COLORS[STATUS_UNCERTAIN],
    STATUS_NONE: "#8c96a3",
    STATUS_REJECTED: REVIEW_COLORS[STATUS_REJECTED],
}
CHART_STATUS_DRAW_ORDER = [STATUS_NONE, STATUS_REJECTED, STATUS_UNCERTAIN, STATUS_CONFIRMED]

SINGLE_COLOR = "#2b6cb0"
COUNT_BAR_COLOR = "#8fb3d9"
CONFIDENCE_CMAP = LinearSegmentedColormap.from_list(
    "confidence", ["#9ecae1", "#4a98c9", "#2171b5", "#08306b"]
)
HEAT_CMAP = LinearSegmentedColormap.from_list(
    "heat", ["#e3eef9", "#9cc3e4", "#3f84c4", "#174a8b", "#0b2350"]
)
HEAT_EMPTY_COLOR = "#f3f4f6"
HEAT_EDGE_COLOR = "white"
ROW_LINE_COLOR = "#e4e7eb"
# Linien zwischen den Artzeilen: vor den Daten, damit man jede Zeile bis zur
# Anzahlspalte rechts verfolgen kann
ROW_SEPARATOR_COLOR = "#aeb6c1"
GRID_COLOR = "#d5d9de"
MIDNIGHT_COLOR = "#8a939e"

# Höhe je Art und für Titel, Legende und Zeitachse (Zoll)
CHART_ROW_HEIGHT = 0.24
CHART_EXTRA_HEIGHT = 1.9
TIMELINE_MARKER_SIZE = 110

# Höchstbreite einer Nacht in der Nachweismatrix (Zoll)
NIGHT_CELL_MAX_WIDTH = 0.8

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def weekday_date(value, _pos=None):
    """Achsenbeschriftung „Sa 28.02.“ (unabhängig von der Systemsprache)."""

    day = mdates.num2date(value)
    return f"{WEEKDAYS[day.weekday()]} {day:%d.%m.}"


def format_time_axis(ax, night):
    """
    Zeitachse der Rufzeiten beschriften. Bis zwei Wochen: Mitternacht als
    kräftige Linie mit Wochentag und Datum, dazu Stundenstriche. Rückgabe:
    True, wenn die Beschriftung schräg gestellt werden soll.
    """

    low, high = ax.get_xlim()
    span = high - low  # in Tagen

    ax.grid(True, axis="x", which="major", color=GRID_COLOR, linewidth=0.8)
    ax.grid(True, axis="x", which="minor", color=ROW_LINE_COLOR, linewidth=0.5)

    if night:
        ax.xaxis.set_major_locator(
            mdates.HourLocator(byhour=range(0, 24, 2 if span > 0.5 else 1))
        )
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.xaxis.set_minor_locator(mdates.HourLocator())

        midnight = NIGHT_BASE + pd.Timedelta(days=1)
        if low < mdates.date2num(midnight) < high:
            ax.axvline(midnight, color=MIDNIGHT_COLOR, linewidth=1.2, zorder=1)

        return False

    if span <= 14:
        ax.xaxis.set_major_locator(mdates.DayLocator())
        ax.xaxis.set_major_formatter(ticker.FuncFormatter(weekday_date))
        ax.xaxis.set_minor_locator(
            mdates.HourLocator(byhour=range(0, 24, 3 if span <= 2 else 6))
        )
        ax.grid(True, axis="x", which="major", color=MIDNIGHT_COLOR, linewidth=1.2)

        if span <= 4:
            # Stunden direkt an der Achse, Datum darunter
            ax.xaxis.set_minor_formatter(mdates.DateFormatter("%H"))
            ax.tick_params(axis="x", which="minor", labelsize=7, labelcolor="#5f6b7a")
            ax.tick_params(axis="x", which="major", pad=13)

        return False

    locator = mdates.AutoDateLocator()
    ax.xaxis.set_major_locator(locator)
    # Deutsches Datumsformat; das Jahr steht in der Achsenbeschriftung
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(
        locator,
        formats=["%Y", "%m.%Y", "%d.%m.", "%H:%M", "%H:%M", "%S"],
        zero_formats=["", "%Y", "%d.%m.", "%d.%m.", "%H:%M", "%H:%M"],
        show_offset=False,
    ))

    return True


class ScrollingFigureCanvas(FigureCanvas):
    """Das Mausrad scrollt das Fenster (das Diagramm selbst zoomt nicht)."""

    def wheelEvent(self, event):
        event.ignore()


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

        self.figure = new_figure()
        self.canvas = ScrollingFigureCanvas(self.figure)
        self.chart_height = 0.0
        self.spare_axes = None

        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.setInterval(200)
        self.resize_timer.timeout.connect(self.create_chart)

        # Viele Arten: Das Diagramm wird höher, das Fenster scrollt
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(self.canvas)
        self.setCentralWidget(self.scroll_area)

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

        # auch für korrigierte Arten, die BirdNET nie gemeldet hat
        self.scientific_names = scientific_lookup(self.dataframe)

        self.create_chart()

    def _show_message(self, ax, text):
        ax.set_axis_off()
        ax.text(0.5, 0.5, text, ha="center", va="center", transform=ax.transAxes)
        self.canvas.draw()

    def species_label(self, name):

        label = name

        if self.settings.names == "both":
            scientific = self.scientific_names.get(name, "")
            if scientific and scientific != name:
                label += f" ({italic(scientific)})"

        return label

    def _fit_height(self, rows):
        """Höhe nach Artenzahl; bei vielen Arten scrollt das Fenster."""

        self.chart_height = rows * CHART_ROW_HEIGHT + CHART_EXTRA_HEIGHT
        ratio = getattr(self.canvas, "device_pixel_ratio", 1) or 1
        self.canvas.setMinimumHeight(int(self.chart_height * self.figure.dpi / ratio))

    def create_chart(self):

        self.figure.clear()
        settings = self.settings

        # Tatsächliche Rufzeit: Dateistart (AudioMoth-Dateiname) + Start (s)
        data = chart_detections(self.dataframe, settings)
        species, counts = chart_species(data, settings.sort, settings.min_count)

        if not species:
            self.canvas.setMinimumHeight(0)
            self._show_message(
                self.figure.add_subplot(111),
                "Keine Erkennungen für die gewählten Einstellungen."
                if data.empty else
                f"Keine Art mit mindestens {settings.min_count} Erkennungen.",
            )
            return

        hidden = data["species"].nunique() - len(species)
        # Nachweismatrix: alle Nächte mit Erkennungen als Spalten
        all_nights = night_of(data["time"])
        data = data[data["species"].isin(species)]

        self._fit_height(len(species))

        ax, ax_counts = self._make_axes(
            [self.species_label(name) for name in species], all_nights.nunique()
        )

        rows = pd.Series(range(len(species)), index=species)

        if settings.chart_type == "hours":
            self._draw_hours(ax, data, species)
        elif settings.chart_type == "nights":
            self._draw_nights(ax, data, species, all_nights)
        else:
            self._draw_timeline(ax, data, rows)

        # Arten von oben nach unten
        ax.set_yticks(range(len(species)))
        ax.set_yticklabels([self.species_label(name) for name in species])
        ax.set_ylim(len(species) - 0.5, -0.5)

        # Linien zwischen den Zeilen vor den Daten, über die volle Breite
        separators = [[(0, y), (1, y)] for y in np.arange(1, len(species)) - 0.5]

        for axes in (ax, ax_counts):
            if axes is not None:
                axes.tick_params(axis="y", which="both", length=0)
                axes.set_axisbelow(True)
                axes.add_collection(LineCollection(
                    separators, transform=axes.get_yaxis_transform(),
                    colors=ROW_SEPARATOR_COLOR, linewidths=0.7, zorder=2.5,
                ), autolim=False)

        if ax_counts is not None:
            self._draw_counts(ax_counts, data, species, counts)

        if hidden:
            ax.set_xlabel(
                ax.get_xlabel() + "\n"
                + (f"{hidden} Art" if hidden == 1 else f"{hidden} Arten")
                + f" mit weniger als {settings.min_count} Erkennungen ausgeblendet"
            )

        if settings.title:
            ax.set_title(settings.title, loc="left")

        self.canvas.draw()

    def _figure_width(self):
        """Breite, die das Diagramm bekommt (Zoll), auch vor dem ersten Anzeigen."""

        pixels = (
            self.scroll_area.viewport().width() if self.isVisible() else self.width() - 20
        )
        ratio = getattr(self.canvas, "device_pixel_ratio", 1) or 1
        return pixels * ratio / self.figure.dpi

    def _make_axes(self, labels, nights):
        """
        Diagrammachse und (optional) Anzahlspalte rechts. In der
        Nachweismatrix sind die Nächte höchstens NIGHT_CELL_MAX_WIDTH breit;
        die Anzahlspalte rückt dann direkt an die Matrix, rechts bleibt Platz.
        """

        settings = self.settings
        counts_width = 0.9 if settings.show_counts else 0.0
        widths = [10.0, 1.0] if settings.show_counts else [10.0]
        spacer = 0.0
        self.spare_axes = None

        if settings.chart_type == "nights":
            label_width = max(len(label) for label in labels) * 0.075 + 0.5
            free = self._figure_width() - label_width - counts_width - 0.4
            matrix = nights * NIGHT_CELL_MAX_WIDTH
            if free > matrix:
                spacer = free - matrix
                widths = [matrix] + ([counts_width] if settings.show_counts else [])

        if spacer:
            widths.append(spacer)

        if len(widths) == 1:
            return self.figure.add_subplot(111), None

        axes = list(self.figure.subplots(
            1, len(widths), sharey=True, gridspec_kw={"width_ratios": widths}
        ))

        # freier Platz rechts: Platz für die Legende
        self.spare_axes = axes.pop() if spacer else None
        if self.spare_axes is not None:
            self.spare_axes.set_axis_off()

        return axes[0], (axes[1] if settings.show_counts else None)

    def resizeEvent(self, event):
        super().resizeEvent(event)

        # Die Höchstbreite der Nächte hängt von der Fensterbreite ab
        timer = getattr(self, "resize_timer", None)
        if timer and self.settings.chart_type == "nights" and not self.dataframe.empty:
            timer.start()

    def _colorbar(self, mappable, axes, label):

        shrink = min(1.0, 3.5 / self.chart_height)
        colorbar = self.figure.colorbar(
            mappable, ax=[a for a in axes if a is not None],
            location="right", shrink=shrink, pad=0.01, aspect=20 * shrink,
        )
        colorbar.set_label(label)
        colorbar.ax.yaxis.set_major_formatter(
            ticker.FuncFormatter(lambda value, _pos: f"{value:g}".replace(".", ","))
        )
        return colorbar

    def _draw_timeline(self, ax, data, rows):
        """Jede Erkennung als senkrechter Strich in der Zeile ihrer Art."""

        settings = self.settings
        night = settings.time_axis == "night"

        times = fold_to_night(data["time"]) if night else data["time"]
        y = data["species"].map(rows)
        style = dict(marker="|", s=TIMELINE_MARKER_SIZE, linewidths=1.1, zorder=2)

        if settings.color_by == "status":
            handles = {}
            for status in CHART_STATUS_DRAW_ORDER:
                mask = data["status"] == status
                if mask.any():
                    handles[status] = ax.scatter(
                        times[mask], y[mask], color=CHART_STATUS_COLORS[status],
                        alpha=0.7, label=f"{STATUS_LABELS[status]} ({int(mask.sum())})",
                        **style,
                    )
            order = [handles[s] for s in STATUS_LABELS if s in handles]
            ax.legend(
                handles=order, loc="lower right", bbox_to_anchor=(1.0, 1.0),
                ncol=len(order), frameon=False, fontsize=8,
                handletextpad=0.2, columnspacing=1.2, borderaxespad=0.2,
            )
        elif settings.color_by == "confidence":
            confidence = data["confidence"]
            points = ax.scatter(
                times, y, c=confidence, cmap=CONFIDENCE_CMAP,
                vmin=max(0.0, min(settings.min_confidence, confidence.min())), vmax=1.0,
                alpha=0.85, **style,
            )
            self._colorbar(points, ax.figure.axes, "Confidence")
        else:
            ax.scatter(times, y, color=SINGLE_COLOR, alpha=0.6, **style)

        # Sonnenuntergang und -aufgang (wenn ein Standort festgelegt ist)
        sun_times = draw_sun(ax, data, night) if settings.show_sun else []

        if sun_times:
            values = list(times) + sun_times
            margin = pd.Timedelta(minutes=20)
            ax.set_xlim(min(values) - margin, max(values) + margin)

        rotate = format_time_axis(ax, night)

        if night:
            ax.set_xlabel(
                "Uhrzeit des Rufs (alle Nächte übereinander)"
                + (" · Nacht blau hinterlegt" if sun_times else "")
            )
        else:
            years = sorted(data["time"].dt.year.unique())
            year_text = (
                str(years[0]) if len(years) == 1 else f"{years[0]}–{years[-1]}"
            )
            ax.set_xlabel(
                f"Datum und Uhrzeit des Rufs ({year_text})"
                + (" · Nacht blau hinterlegt" if sun_times else "")
            )

        if rotate:
            for label in ax.get_xticklabels():
                label.set_rotation(45)
                label.set_horizontalalignment("right")

    def _draw_hours(self, ax, data, species):
        """Heatmap: Erkennungen je Art und Stunde, alle Nächte zusammen."""

        table = hour_matrix(data, species)
        first, last = table.columns[0], table.columns[-1] + 1

        nights = data[["sunset", "sunrise"]].dropna().drop_duplicates()
        show_sun = self.settings.show_sun and not nights.empty

        if show_sun:
            sunsets = night_hours(nights["sunset"])
            sunrises = night_hours(nights["sunrise"])
            first = min(first, math.floor(sunsets.min()))
            last = max(last, math.ceil(sunrises.max()))
            table = table.reindex(columns=range(first, last), fill_value=0)

        values = table.to_numpy(dtype=float)

        mesh = ax.pcolormesh(
            np.arange(first, last + 1), np.arange(len(species) + 1) - 0.5,
            np.ma.masked_equal(values, 0),
            cmap=HEAT_CMAP, norm=LogNorm(vmin=1, vmax=max(2.0, values.max())),
            edgecolors=HEAT_EDGE_COLOR, linewidth=0.8,
        )
        ax.set_facecolor(HEAT_EMPTY_COLOR)

        # Anzahl in der Zelle, auf dunklen Zellen weiß
        for (row, column), value in np.ndenumerate(values):
            if value:
                ax.text(
                    first + column + 0.5, row, f"{int(value)}",
                    ha="center", va="center", fontsize=7,
                    color="white" if mesh.norm(value) > 0.55 else "#1f2933",
                )

        if first < 24 < last:
            ax.axvline(24, color=MIDNIGHT_COLOR, linewidth=1.4, zorder=2)

        if show_sun:
            label_transform = ax.get_xaxis_transform()
            for event, hours, times in (
                ("SU", sunsets, nights["sunset"]), ("SA", sunrises, nights["sunrise"]),
            ):
                value = hours.min() + (hours.max() - hours.min()) / 2
                ax.axvline(
                    value, color=SUN_LINE_COLOR, linestyle="--", linewidth=1.2, zorder=3
                )
                ax.text(
                    value, 0.995, sun_range_text(event, times) + " ",
                    transform=label_transform, rotation=90, ha="right", va="top",
                    fontsize=8, color=SUN_LINE_COLOR, zorder=4,
                    bbox=dict(facecolor="white", edgecolor="none", alpha=0.8, pad=1),
                )

        ax.set_xlim(first, last)
        ax.set_xticks(np.arange(first, last) + 0.5)
        ax.set_xticklabels([f"{hour % 24:02d}" for hour in range(first, last)])
        ax.tick_params(axis="x", length=0)
        ax.grid(False, axis="x")
        ax.set_xlabel("Stunde (18 = 18:00–18:59 Uhr), alle Nächte zusammengezählt")

        self._colorbar(
            mesh, ax.figure.axes, "Erkennungen pro Stunde (logarithmisch)"
        )

    def _draw_nights(self, ax, data, species, all_nights):
        """Nachweismatrix: Nacht mit Nachweis gefüllt, Farbe = bester Prüfstatus."""

        counts, status = night_matrix(data, species, all_nights)
        self.night_counts = counts

        values = counts.to_numpy()
        codes = status.apply(lambda c: c.map(STATUS_RANK.index)).to_numpy(dtype=float)
        nights = list(counts.columns)

        mesh = ax.pcolormesh(
            np.arange(len(nights) + 1) - 0.5, np.arange(len(species) + 1) - 0.5,
            np.ma.masked_where(values == 0, codes),
            cmap=ListedColormap([CHART_STATUS_COLORS[s] for s in STATUS_RANK]),
            vmin=-0.5, vmax=len(STATUS_RANK) - 0.5,
            edgecolors=HEAT_EDGE_COLOR, linewidth=1.0,
        )
        ax.set_facecolor(HEAT_EMPTY_COLOR)

        if len(nights) <= 45:
            for (row, column), value in np.ndenumerate(values):
                if value:
                    ax.text(
                        column, row, f"{int(value)}", ha="center", va="center",
                        fontsize=7, color="white",
                    )

        # Legende nur mit den Status, die vorkommen
        shown = set(np.unique(codes[values > 0]).astype(int))
        handles = [
            Patch(
                color=CHART_STATUS_COLORS[STATUS_RANK[i]],
                label=STATUS_LABELS[STATUS_RANK[i]],
            )
            for i in sorted(shown)
        ]
        legend = dict(
            handles=handles, title="bester Prüfstatus der Nacht", title_fontsize=8,
            frameon=False, fontsize=8, handlelength=1.0,
        )

        if self.spare_axes is not None:
            # schmale Matrix: Legende rechts daneben, sonst stößt sie an den Titel
            self.spare_axes.legend(loc="upper left", borderaxespad=0.0, **legend)
        else:
            ax.legend(
                loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=len(handles),
                borderaxespad=0.2, **legend,
            )

        ax.set_xlim(-0.5, len(nights) - 0.5)
        ax.set_xticks(range(len(nights)))
        ax.set_xticklabels([weekday_date(mdates.date2num(n)) for n in nights])
        ax.tick_params(axis="x", length=0)
        ax.grid(False, axis="x")

        if len(nights) > 12:
            for label in ax.get_xticklabels():
                label.set_rotation(90)

        ax.set_xlabel(
            "Nacht (Datum des Abends, 12 bis 12 Uhr) · Zahl = Erkennungen in der Nacht"
        )

        return mesh

    def _draw_counts(self, ax, data, species, counts):
        """
        Schmale Balkenspalte rechts: Anzahl der Erkennungen je Art, in der
        Nachweismatrix die Zahl der Nächte mit Nachweis (Stetigkeit).
        """

        y = np.arange(len(species))

        if self.settings.chart_type == "nights":
            present = (self.night_counts > 0)
            totals = present.sum(axis=1).to_numpy()
            nights = present.shape[1]
            ax.barh(y, totals, height=0.7, color=COUNT_BAR_COLOR, linewidth=0)
            for row, total in enumerate(totals):
                ax.text(total, row, f" {total}/{nights}", va="center", ha="left", fontsize=7)
            ax.set_xlim(0, nights * 1.9)
            ax.set_xlabel("Nächte")
            self._finish_counts(ax)
            return

        totals = counts.reindex(species).to_numpy()

        if self.settings.chart_type == "timeline" and self.settings.color_by == "status":
            table = pd.crosstab(data["species"], data["status"]).reindex(
                index=species, fill_value=0
            )
            left = np.zeros(len(species))
            for status in STATUS_LABELS:
                if status in table.columns:
                    widths = table[status].to_numpy()
                    ax.barh(
                        y, widths, left=left, height=0.7,
                        color=CHART_STATUS_COLORS[status], linewidth=0,
                    )
                    left += widths
        else:
            ax.barh(y, totals, height=0.7, color=COUNT_BAR_COLOR, linewidth=0)

        for row, total in enumerate(totals):
            ax.text(total, row, f" {total}", va="center", ha="left", fontsize=7)

        ax.set_xlim(0, totals.max() * 1.7)
        ax.set_xlabel("Anzahl")
        self._finish_counts(ax)

    @staticmethod
    def _finish_counts(ax):
        ax.set_xticks([])
        ax.grid(False, axis="x")

        for side in ("top", "right", "bottom"):
            ax.spines[side].set_visible(False)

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

        save_figure_png(
            self,
            self.figure,
            "birdnet_rufaktivitaet.png",
            "Diagramm als PNG speichern",
        )



# ============================================================
# Artenliste (Plausibilität)
# ============================================================

PLAUSIBILITY_OFF = "off"
PLAUSIBILITY_BUILTIN = "builtin"
PLAUSIBILITY_FILES = "files"
PLAUSIBILITY_DEFAULT = PLAUSIBILITY_BUILTIN

BUILTIN_LIST_LABEL = "artnamen_de.csv, eingebaut"


def load_allowed_species(mode, files):
    """
    Artenliste nach Einstellung laden.

    Rückgabe: (Schlüsselmenge oder None = keine Prüfung, Bezeichnung, Fehler).
    Eine leere Liste schaltet die Prüfung ab – sonst wäre jede Art markiert.
    """

    if mode == PLAUSIBILITY_OFF:
        return None, "", []

    if mode == PLAUSIBILITY_BUILTIN:
        allowed = builtin_species_list()
        return (allowed or None), BUILTIN_LIST_LABEL, (
            [] if allowed else ["artnamen_de.csv fehlt oder ist leer."]
        )

    keys = set()
    errors = []

    for path in files:
        try:
            keys |= read_species_list(path)
        except OSError as e:
            errors.append(f"{os.path.basename(path)}: {e.strerror or e}")

    label = ", ".join(os.path.basename(path) for path in files)

    if not keys:
        if files and not errors:
            errors.append("In den gewählten Dateien wurden keine Arten gefunden.")
        return None, label, errors

    return keys, label, errors


class SpeciesListDialog(QDialog):
    """Auswahl der Artenliste für die Plausibilitätsprüfung."""

    def __init__(self, mode, files, preview=None, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Artenliste für die Plausibilitätsprüfung")
        self.resize(620, 480)
        self.preview = preview

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Erkennungen von Arten, die nicht auf der Artenliste stehen, werden "
            "in der Tabelle mit ⚠ markiert – meist Fehlbestimmungen, z. B. "
            "nordamerikanische Arten, wenn BirdNET ohne Ortsfilter lief."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.off_radio = QRadioButton("Keine Prüfung")
        self.builtin_radio = QRadioButton(
            f"Eingebaute Liste: artnamen_de.csv ({len(builtin_species_list())} Einträge – "
            "Vögel Europas, häufige Säugetiere, Amphibien, Heuschrecken)"
        )
        self.files_radio = QRadioButton("Eigene Artenliste(n):")

        self.group = QButtonGroup(self)
        for radio in (self.off_radio, self.builtin_radio, self.files_radio):
            self.group.addButton(radio)
            layout.addWidget(radio)

        self.file_list = QListWidget()
        for path in files:
            self.file_list.addItem(path)
        layout.addWidget(self.file_list)

        self.add_button = QPushButton("Hinzufügen …")
        self.remove_button = QPushButton("Entfernen")
        self.add_button.clicked.connect(self.add_files)
        self.remove_button.clicked.connect(self.remove_file)

        file_buttons = QHBoxLayout()
        file_buttons.addWidget(self.add_button)
        file_buttons.addWidget(self.remove_button)
        file_buttons.addStretch()
        layout.addLayout(file_buttons)

        hint = QLabel(
            "Eine passende Liste für Ort und Jahreszeit erzeugt BirdNET-Analyzer "
            "(Artenliste für Koordinaten und Kalenderwoche). Mehrere Dateien "
            "werden zusammengefasst, z. B. für mehrere Wochen.\n"
            "Format: eine Art pro Zeile – „Strix aluco_Waldkauz“ (BirdNET), nur "
            "der wissenschaftliche Name oder eine CSV mit dem wissenschaftlichen "
            "Namen in der ersten Spalte."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)

        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        {
            PLAUSIBILITY_OFF: self.off_radio,
            PLAUSIBILITY_FILES: self.files_radio,
        }.get(mode, self.builtin_radio).setChecked(True)

        self.group.buttonToggled.connect(lambda *_args: self.update_preview())
        self.update_preview()

    def mode(self):
        if self.off_radio.isChecked():
            return PLAUSIBILITY_OFF
        if self.files_radio.isChecked():
            return PLAUSIBILITY_FILES
        return PLAUSIBILITY_BUILTIN

    def files(self):
        return [self.file_list.item(i).text() for i in range(self.file_list.count())]

    def add_files(self):

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Artenliste wählen",
            os.path.dirname(self.files()[-1]) if self.files() else "",
            "Artenlisten (*.txt *.csv);;Alle Dateien (*)",
        )

        for path in paths:
            if path not in self.files():
                self.file_list.addItem(path)

        if paths:
            self.files_radio.setChecked(True)

        self.update_preview()

    def remove_file(self):

        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))

        self.update_preview()

    def update_preview(self):

        files_mode = self.files_radio.isChecked()
        self.file_list.setEnabled(files_mode)
        self.add_button.setEnabled(True)
        self.remove_button.setEnabled(files_mode)

        allowed, _label, errors = load_allowed_species(self.mode(), self.files())

        lines = list(errors)

        if self.mode() != PLAUSIBILITY_OFF and allowed:
            lines.insert(0, f"{len(allowed)} Arten auf der Liste.")

        if self.preview is not None:
            text = self.preview(allowed)
            if text:
                lines.append(text)

        self.preview_label.setText("\n".join(lines))


# ============================================================
# Artenübersicht
# ============================================================

SUMMARY_NUMBER_COLUMNS = {
    "Erkennungen", "bestätigt", "unsicher", "ungeprüft", "falsch", "Nächte",
    "Max. Confidence",
}


class SummaryModel(QAbstractTableModel):
    """Tabellenmodell der Artenübersicht (Werte aus species_summary)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary = pd.DataFrame(columns=SUMMARY_COLUMNS)
        self._text = self.summary

    def set_summary(self, summary):
        self.beginResetModel()
        self.summary = summary.reset_index(drop=True)
        self._text = summary_as_text(self.summary)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.summary)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(SUMMARY_COLUMNS)

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        row, column = index.row(), index.column()
        name = SUMMARY_COLUMNS[column]
        value = self.summary.iat[row, column]
        text = self._text.iat[row, column]

        if role == Qt.DisplayRole:
            if name == "Hinweis" and text:
                return "⚠ " + text
            return text

        if role == SORT_ROLE:
            if name == "Art":
                return german_sort_key(value)
            if name == "Nachweis":
                return EVIDENCE_ORDER.get(value, len(EVIDENCE_ORDER))
            if name in ("Erster Nachweis", "Letzter Nachweis"):
                return None if pd.isna(value) else float(value.timestamp())
            if name in SUMMARY_NUMBER_COLUMNS:
                return None if pd.isna(value) else float(value)
            return text.casefold()

        if role == Qt.ForegroundRole:
            if name == "Nachweis":
                color = EVIDENCE_COLORS.get(value)
                return QColor(color) if color else QColor(TEXT_SECONDARY_COLOR)
            if name == "Hinweis" and text:
                return QColor(PLAUSIBILITY_COLOR)

        if role == Qt.FontRole and name == "Wissenschaftlicher Name":
            font = QFont()
            font.setItalic(True)
            return font

        if role == Qt.TextAlignmentRole:
            if name in SUMMARY_NUMBER_COLUMNS:
                return Qt.AlignRight | Qt.AlignVCenter
            return Qt.AlignLeft | Qt.AlignVCenter

        if role == Qt.ToolTipRole and name == "Art":
            return "Doppelklick zeigt die Erkennungen dieser Art in der Tabelle"

        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if orientation != Qt.Horizontal:
            return str(section + 1) if role == Qt.DisplayRole else None

        if role == Qt.DisplayRole:
            return SUMMARY_COLUMNS[section]

        if role == Qt.ToolTipRole:
            return SUMMARY_TOOLTIPS.get(SUMMARY_COLUMNS[section])

        return None


class SpeciesSummaryWindow(QMainWindow):
    """
    Artenübersicht als eigenes Fenster: eine Zeile pro Art, für die
    Ergebnistabelle im Gutachten. Wird bei jeder Prüfung aktualisiert.
    """

    speciesActivated = pyqtSignal(str)

    def __init__(self, qsettings, parent=None):
        super().__init__(parent, Qt.Window)

        self.setWindowTitle("Artenübersicht")
        self.resize(1400, 650)

        self.qsettings = qsettings
        self.dataframe = None
        self.allowed = None
        self.list_label = ""
        self.csv_path = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # Optionen
        options = QHBoxLayout()

        def setting(key, default):
            return self.qsettings.value("summary/" + key, default, type=type(default))

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setToolTip(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        )
        self.corrected_checkbox.setChecked(setting("use_corrected", True))

        self.non_species_checkbox = QCheckBox("Nicht-Vogel-Klassen ausblenden")
        self.non_species_checkbox.setToolTip("Motor, Sirene, Hund, menschliche Stimme …")
        self.non_species_checkbox.setChecked(setting("hide_non_species", True))

        self.rejected_checkbox = QCheckBox("Verworfene Arten ausblenden")
        self.rejected_checkbox.setToolTip("Arten, deren Erkennungen alle als falsch markiert sind")
        self.rejected_checkbox.setChecked(setting("hide_rejected", False))

        self.confidence_range = ConfidenceRangeWidget(
            setting("min_confidence", 0.0), setting("max_confidence", 1.0),
            tooltip="Gilt nicht für bestätigte Erkennungen.",
        )

        for checkbox in (
            self.corrected_checkbox, self.non_species_checkbox, self.rejected_checkbox
        ):
            checkbox.toggled.connect(self.options_changed)
            options.addWidget(checkbox)

        options.addSpacing(12)
        options.addWidget(self.confidence_range)
        options.addStretch()
        self.confidence_range.rangeChanged.connect(self.options_changed)

        layout.addLayout(options)

        # Tabelle
        self.model = SummaryModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self.row_activated)
        self.table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        layout.addWidget(self.table)

        # Zusammenfassung und Export
        bottom = QHBoxLayout()

        self.info_label = QLabel("")
        bottom.addWidget(self.info_label, 1)

        copy_button = QPushButton("Kopieren")
        copy_button.setToolTip(
            "Tabelle in die Zwischenablage – lässt sich als Tabelle in Word\n"
            "oder Excel einfügen (Reihenfolge wie angezeigt)"
        )
        copy_button.clicked.connect(self.copy_to_clipboard)

        save_button = QPushButton("Als CSV speichern …")
        save_button.setToolTip("CSV für Excel: Semikolon, Dezimalkomma, UTF-8")
        save_button.clicked.connect(self.save_csv)

        bottom.addWidget(copy_button)
        bottom.addWidget(save_button)
        layout.addLayout(bottom)

    # --------------------------------------------------------

    def set_data(self, dataframe, allowed, list_label, csv_path):
        self.dataframe = dataframe
        self.allowed = allowed
        self.list_label = list_label
        self.csv_path = csv_path
        self.refresh()

    def options_changed(self, *_args):

        for key, value in (
            ("use_corrected", self.corrected_checkbox.isChecked()),
            ("hide_non_species", self.non_species_checkbox.isChecked()),
            ("hide_rejected", self.rejected_checkbox.isChecked()),
            ("min_confidence", round(self.confidence_range.minimum(), 2)),
            ("max_confidence", round(self.confidence_range.maximum(), 2)),
        ):
            self.qsettings.setValue("summary/" + key, value)

        self.refresh()

    def summary(self):

        if self.dataframe is None or self.dataframe.empty:
            return pd.DataFrame(columns=SUMMARY_COLUMNS)

        return species_summary(
            self.dataframe,
            use_corrected=self.corrected_checkbox.isChecked(),
            min_confidence=self.confidence_range.minimum(),
            max_confidence=self.confidence_range.maximum(),
            hide_non_species=self.non_species_checkbox.isChecked(),
            hide_rejected=self.rejected_checkbox.isChecked(),
            allowed=self.allowed,
        )

    def refresh(self):

        summary = self.summary()
        self.model.set_summary(summary)

        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(0, max(self.table.columnWidth(0), 160))

        counts = summary["Nachweis"].value_counts()
        parts = [f"{len(summary)} Arten"]
        parts += [
            f"{counts.get(evidence, 0)} {evidence}"
            for evidence in EVIDENCE_ORDER
        ]

        implausible = int((summary["Hinweis"] != "").sum())

        if self.allowed is not None:
            parts.append(f"⚠ {implausible} nicht auf der Artenliste ({self.list_label})")
        else:
            parts.append("keine Artenliste")

        self.info_label.setText(" · ".join(parts))

    def visible_summary(self):
        """Angezeigte Zeilen in der angezeigten Reihenfolge."""

        rows = [
            self.proxy.mapToSource(self.proxy.index(i, 0)).row()
            for i in range(self.proxy.rowCount())
        ]

        return self.model.summary.iloc[rows]

    def row_activated(self, index):
        row = self.proxy.mapToSource(index).row()
        self.speciesActivated.emit(str(self.model.summary.at[row, "Art"]))

    def copy_to_clipboard(self):

        text = summary_as_text(self.visible_summary())

        tsv = "\n".join(
            ["\t".join(text.columns)]
            + ["\t".join(row) for row in text.itertuples(index=False)]
        )

        cells = lambda values, tag: "".join(
            f"<{tag}>{html.escape(str(v))}</{tag}>" for v in values
        )
        table_html = (
            "<table border=\"1\" cellspacing=\"0\" cellpadding=\"3\">"
            f"<tr>{cells(text.columns, 'th')}</tr>"
            + "".join(f"<tr>{cells(row, 'td')}</tr>" for row in text.itertuples(index=False))
            + "</table>"
        )

        mime = QMimeData()
        mime.setText(tsv)
        mime.setHtml(table_html)
        QApplication.clipboard().setMimeData(mime)

        self.statusBar().showMessage(f"{len(text)} Arten in die Zwischenablage kopiert.", 4000)

    def save_csv(self):

        stem = (
            os.path.splitext(os.path.basename(self.csv_path))[0]
            if self.csv_path else "BirdNET"
        )
        directory = os.path.dirname(self.csv_path) if self.csv_path else ""

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Artenübersicht als CSV speichern",
            os.path.join(directory, f"Artenuebersicht_{safe_folder_name(stem)}.csv"),
            "CSV-Dateien (*.csv)",
        )

        if not filename:
            return

        try:
            write_summary_csv(self.visible_summary(), filename)
        except Exception as e:
            QMessageBox.critical(
                self, "Fehler",
                "Die Artenübersicht konnte nicht gespeichert werden:\n\n" + str(e),
            )
            return

        self.statusBar().showMessage("Gespeichert: " + filename, 6000)


# ============================================================
# Karte (OpenStreetMap) und Standortdialog
# ============================================================

OSM_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTRIBUTION = "© OpenStreetMap-Mitwirkende"
OSM_TILE_SIZE = 256
OSM_MIN_ZOOM = 2
OSM_MAX_ZOOM = 19
# Kacheln werden so lange zwischengespeichert (Nutzungsregeln von OSM)
OSM_TILE_MAX_AGE = 30 * 24 * 3600
# Höchstens zwei gleichzeitige Downloads (Nutzungsregeln von OSM)
OSM_DOWNLOAD_THREADS = 2

# Ansicht ohne gespeicherten Standort: Deutschland
DEFAULT_MAP_VIEW = (51.2, 10.4, 5)


def tile_cache_directory():
    """Zwischenspeicher der Kartenkacheln neben dem von xeno-canto."""
    return os.path.join(os.path.dirname(reference_cache_directory()), "osm-tiles")


def fetch_osm_tile(z, x, y, path):
    """Eine Kachel von OpenStreetMap laden. True, wenn sie gespeichert wurde."""

    temporary = path + ".tmp"

    try:
        status, _body = http_get(OSM_TILE_URL.format(z=z, x=x, y=y), temporary, timeout=15)
    except ReferenceLoadError:
        status = 0

    if status == 200 and os.path.exists(temporary) and os.path.getsize(temporary) > 0:
        os.replace(temporary, path)
        return True

    if os.path.exists(temporary):
        os.remove(temporary)

    return False


def world_pixel(lat, lon, zoom):
    """Breite/Länge -> Pixel der Weltkarte (Web-Mercator) bei zoom."""

    size = OSM_TILE_SIZE * 2 ** zoom
    lat = max(min(lat, 85.0511), -85.0511)
    x = (lon + 180) / 360 * size
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size

    return x, y


def world_coordinates(x, y, zoom):
    """Pixel der Weltkarte -> (Breite, Länge)."""

    size = OSM_TILE_SIZE * 2 ** zoom
    lon = x / size * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / size))))

    return lat, (lon + 180) % 360 - 180


class TileSignals(QObject):
    """Meldet eine fertig geladene (oder fehlgeschlagene) Kachel."""
    done = pyqtSignal(int, int, int, bool)


class TileMap(QWidget):
    """
    Einfache Karte aus OpenStreetMap-Kacheln: Ziehen verschiebt, Mausrad und
    +/− zoomen, ein Klick setzt den Standort (Signal clicked).
    """

    clicked = pyqtSignal(float, float)

    def __init__(self, cache_directory, fetcher=None, parent=None):
        super().__init__(parent)

        self.cache_directory = cache_directory
        self.fetcher = fetcher or fetch_osm_tile

        self.lat, self.lon, self.zoom = DEFAULT_MAP_VIEW
        self.marker = None          # (Breite, Länge) des gewählten Recorders
        self.others = []            # [(Breite, Länge, Name)] der übrigen Recorder

        self.tiles = {}             # (z, x, y) -> QPixmap
        self.failed = set()
        self.pending = set()
        self.queue = queue.LifoQueue()
        self.workers = []

        self.signals = TileSignals(self)
        self.signals.done.connect(self.tile_done)

        self.press_position = None
        self.press_center = None
        self.dragging = False

        self.setMinimumSize(420, 300)
        self.setMouseTracking(False)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)

        for text, step, tip in (("+", 1, "Vergrößern"), ("−", -1, "Verkleinern")):
            button = QToolButton(self)
            button.setText(text)
            button.setToolTip(tip)
            button.setFixedSize(26, 26)
            button.clicked.connect(lambda _checked=False, d=step: self.zoom_by(d))
            setattr(self, "zoom_in_button" if step > 0 else "zoom_out_button", button)

        self.zoom_in_button.move(8, 8)
        self.zoom_out_button.move(8, 38)

    # Ansicht

    def set_view(self, lat, lon, zoom=None):
        self.lat, self.lon = lat, lon
        if zoom is not None:
            self.zoom = max(OSM_MIN_ZOOM, min(OSM_MAX_ZOOM, int(zoom)))
        self.update()

    def set_marker(self, position):
        self.marker = position
        self.update()

    def set_others(self, others):
        self.others = list(others)
        self.update()

    def center_pixel(self):
        return world_pixel(self.lat, self.lon, self.zoom)

    def screen_to_coordinates(self, point):
        cx, cy = self.center_pixel()
        x = cx + point.x() - self.width() / 2
        y = cy + point.y() - self.height() / 2
        return world_coordinates(x, y, self.zoom)

    def coordinates_to_screen(self, lat, lon):
        cx, cy = self.center_pixel()
        x, y = world_pixel(lat, lon, self.zoom)
        return x - cx + self.width() / 2, y - cy + self.height() / 2

    def zoom_by(self, step, anchor=None):
        """Zoomen; anchor (Bildschirmpunkt) bleibt an Ort und Stelle."""

        zoom = max(OSM_MIN_ZOOM, min(OSM_MAX_ZOOM, self.zoom + step))

        if zoom == self.zoom:
            return

        if anchor is None:
            self.zoom = zoom
        else:
            lat, lon = self.screen_to_coordinates(anchor)
            self.zoom = zoom
            x, y = world_pixel(lat, lon, zoom)
            cx = x - (anchor.x() - self.width() / 2)
            cy = y - (anchor.y() - self.height() / 2)
            self.lat, self.lon = world_coordinates(cx, cy, zoom)

        self.update()

    # Kacheln

    def tile_path(self, z, x, y):
        return os.path.join(self.cache_directory, str(z), str(x), f"{y}.png")

    def tile(self, z, x, y):
        """Kachel aus Speicher/Zwischenspeicher oder None (dann wird geladen)."""

        key = (z, x, y)

        if key in self.tiles:
            return self.tiles[key]

        path = self.tile_path(z, x, y)

        if os.path.exists(path):
            pixmap = QPixmap(path)
            if not pixmap.isNull():
                self.tiles[key] = pixmap
                # Veraltet: anzeigen und im Hintergrund erneuern
                if time.time() - os.path.getmtime(path) > OSM_TILE_MAX_AGE:
                    self.request(key)
                return pixmap

        if key not in self.failed:
            self.request(key)

        return None

    def request(self, key):

        if key in self.pending:
            return

        self.pending.add(key)
        self.queue.put(key)

        while len(self.workers) < OSM_DOWNLOAD_THREADS:
            worker = threading.Thread(target=self.download_tiles, daemon=True)
            self.workers.append(worker)
            worker.start()

    def download_tiles(self):

        while True:
            z, x, y = self.queue.get()
            path = self.tile_path(z, x, y)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                ok = bool(self.fetcher(z, x, y, path))
            except Exception:
                ok = False
            try:
                self.signals.done.emit(z, x, y, ok)
            except RuntimeError:
                return   # Karte wurde geschlossen

    def tile_done(self, z, x, y, ok):

        key = (z, x, y)
        self.pending.discard(key)

        if ok:
            pixmap = QPixmap(self.tile_path(z, x, y))
            if not pixmap.isNull():
                self.tiles[key] = pixmap
                self.failed.discard(key)
                self.update()
                return

        if key not in self.tiles:
            self.failed.add(key)
            self.update()

    def visible_tiles(self):
        """[(z, x, y, Bildschirm-x, Bildschirm-y)] der sichtbaren Kacheln."""

        cx, cy = self.center_pixel()
        left = cx - self.width() / 2
        top = cy - self.height() / 2
        count = 2 ** self.zoom

        result = []
        first_x = int(math.floor(left / OSM_TILE_SIZE))
        last_x = int(math.floor((left + self.width()) / OSM_TILE_SIZE))
        first_y = max(0, int(math.floor(top / OSM_TILE_SIZE)))
        last_y = min(count - 1, int(math.floor((top + self.height()) / OSM_TILE_SIZE)))

        for ty in range(first_y, last_y + 1):
            for tx in range(first_x, last_x + 1):
                result.append((
                    self.zoom, tx % count, ty,
                    tx * OSM_TILE_SIZE - left, ty * OSM_TILE_SIZE - top,
                ))

        return result

    # Zeichnen

    def paintEvent(self, _event):

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#e8e6e1"))

        shown = 0
        missing = 0

        for z, x, y, sx, sy in self.visible_tiles():
            pixmap = self.tile(z, x, y)
            if pixmap is not None:
                painter.drawPixmap(int(round(sx)), int(round(sy)), pixmap)
                shown += 1
            elif (z, x, y) in self.failed:
                missing += 1

        painter.setRenderHint(QPainter.Antialiasing)

        # Übrige Recorder: graue Punkte mit Namen
        for lat, lon, name in self.others:
            x, y = self.coordinates_to_screen(lat, lon)
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(QColor("#555555"))
            painter.drawEllipse(int(x) - 5, int(y) - 5, 10, 10)
            painter.setPen(QColor("#333333"))
            painter.drawText(int(x) + 8, int(y) + 4, name)

        # Gewählter Recorder: rote Nadel
        if self.marker is not None:
            x, y = self.coordinates_to_screen(*self.marker)
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(QColor("#d62728"))
            painter.drawEllipse(int(x) - 7, int(y) - 7, 14, 14)
            painter.setBrush(QColor("white"))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(int(x) - 2, int(y) - 2, 4, 4)

        # Hinweis, wenn keine Kacheln geladen werden konnten
        if missing and not shown:
            painter.setPen(QColor("#444444"))
            painter.drawText(
                self.rect().adjusted(20, 20, -20, -20),
                Qt.AlignCenter | Qt.TextWordWrap,
                "Karte nicht erreichbar (keine Internetverbindung?).\n"
                "Koordinaten oben eingeben oder einen Link einfügen.",
            )

        # Namensnennung (Pflicht bei OpenStreetMap)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(OSM_ATTRIBUTION) + 8
        height = metrics.height() + 2
        box = self.rect().adjusted(self.width() - width, self.height() - height, 0, 0)
        painter.fillRect(box, QColor(255, 255, 255, 200))
        painter.setPen(QColor("#333333"))
        painter.drawText(box, Qt.AlignCenter, OSM_ATTRIBUTION)

        painter.end()

    # Maus

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press_position = event.pos()
            self.press_center = self.center_pixel()
            self.dragging = False

    def mouseMoveEvent(self, event):

        if self.press_position is None:
            return

        delta = event.pos() - self.press_position

        if not self.dragging and delta.manhattanLength() < DRAG_THRESHOLD_PIXELS:
            return

        self.dragging = True
        self.setCursor(Qt.ClosedHandCursor)
        cx, cy = self.press_center
        self.lat, self.lon = world_coordinates(cx - delta.x(), cy - delta.y(), self.zoom)
        self.update()

    def mouseReleaseEvent(self, event):

        if event.button() != Qt.LeftButton or self.press_position is None:
            return

        if not self.dragging:
            lat, lon = self.screen_to_coordinates(event.pos())
            self.set_marker((lat, lon))
            self.clicked.emit(lat, lon)

        self.press_position = None
        self.dragging = False
        self.setCursor(Qt.CrossCursor)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.zoom_by(1, event.pos())

    def wheelEvent(self, event):

        steps = event.angleDelta().y() / 120

        if abs(steps) < 0.5:   # Trackpad: kleine Schritte sammeln
            self._wheel = getattr(self, "_wheel", 0) + steps
            if abs(self._wheel) < 1:
                return
            steps, self._wheel = self._wheel, 0

        self.zoom_by(1 if steps > 0 else -1, event.pos())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_by(1)
        elif event.key() == Qt.Key_Minus:
            self.zoom_by(-1)
        else:
            super().keyPressEvent(event)


class LocationDialog(QDialog):
    """
    Standort je Recorder: Koordinaten eintippen bzw. Link einfügen oder in
    die Karte klicken, dazu die Zeitzone der Uhrzeit in den Dateinamen.
    """

    TIMEZONES = ["UTC", "UTC+1", "UTC+2", "UTC+3", "UTC-1", "UTC-2", "UTC-3",
                 "UTC-4", "UTC-5", "UTC-6", "UTC-7", "UTC-8", "UTC+4", "UTC+5",
                 "UTC+5:30", "UTC+8", "UTC+9", "UTC+10", "UTC+12"]

    def __init__(
        self, recorders, counts, locations, guess_timezone, cache_directory,
        current=None, parent=None, tile_fetcher=None, directory="",
    ):
        super().__init__(parent)

        self.setWindowTitle("Standort der Recorder")
        self.directory = directory   # Startordner für Speichern/Laden
        self.resize(900, 640)

        self.recorders = list(recorders)
        self.counts = counts
        self._locations = {r: dict(v) for r, v in locations.items()}
        self.guess_timezone = guess_timezone
        self._guessed = {}
        self.current = None
        self.updating = False

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Der Standort wird für Sonnenauf- und -untergang gebraucht. "
            "Koordinaten eintippen, einen Link von Google Maps oder OpenStreetMap "
            "einfügen oder in die Karte klicken."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        body = QHBoxLayout()
        layout.addLayout(body, 1)

        self.recorder_list = QListWidget()
        self.recorder_list.setMaximumWidth(260)
        body.addWidget(self.recorder_list)

        right = QVBoxLayout()
        body.addLayout(right, 1)

        form = QFormLayout()
        right.addLayout(form)

        self.coordinates_edit = QLineEdit()
        self.coordinates_edit.setPlaceholderText(
            "z. B. 48.13743, 11.57549 oder Link von Google Maps / OpenStreetMap"
        )
        self.coordinates_edit.setClearButtonEnabled(True)
        self.coordinates_edit.textEdited.connect(self.coordinates_edited)
        form.addRow("Koordinaten:", self.coordinates_edit)

        self.coordinates_hint = QLabel("")
        self.coordinates_hint.setStyleSheet("color: gray;")
        form.addRow("", self.coordinates_hint)

        self.timezone_combo = QComboBox()
        self.timezone_combo.setEditable(True)
        self.timezone_combo.addItems(self.TIMEZONES)
        self.timezone_combo.setToolTip(
            "Zeitzone der Uhrzeit in den WAV-Dateinamen. AudioMoth schreibt sie\n"
            "in den Kommentar der WAV-Datei und wird von dort übernommen;\n"
            "ohne Einstellung am Gerät ist es UTC."
        )
        self.timezone_combo.currentTextChanged.connect(self.timezone_changed)
        form.addRow("Zeitzone der Dateinamen:", self.timezone_combo)

        buttons_row = QHBoxLayout()
        self.copy_button = QPushButton("Für alle Recorder übernehmen")
        self.copy_button.setToolTip("Diesen Standort allen Recordern ohne Standort zuweisen")
        self.copy_button.clicked.connect(self.copy_to_all)
        self.remove_button = QPushButton("Standort entfernen")
        self.remove_button.clicked.connect(self.remove_location)
        self.osm_button = QPushButton("Im Browser zeigen")
        self.osm_button.setToolTip("Standort auf openstreetmap.org öffnen")
        self.osm_button.clicked.connect(self.open_in_browser)
        for button in (self.copy_button, self.remove_button, self.osm_button):
            button.setAutoDefault(False)
            buttons_row.addWidget(button)
        buttons_row.addStretch()
        right.addLayout(buttons_row)

        file_row = QHBoxLayout()
        self.save_file_button = QPushButton("Standorte speichern unter …")
        self.save_file_button.setToolTip(
            "Alle Standorte in eine eigene Datei schreiben, z. B. für ein Projekt –\n"
            "zum Wiederverwenden mit anderen CSVs („Standorte laden …“)"
        )
        self.save_file_button.clicked.connect(self.save_to_file)
        self.load_file_button = QPushButton("Standorte laden …")
        self.load_file_button.setToolTip(
            "Standorte aus einer gespeicherten Datei übernehmen (Zuordnung über\n"
            "den Recorder-Namen, z. B. MOTTE1)"
        )
        self.load_file_button.clicked.connect(self.load_from_file)
        for button in (self.save_file_button, self.load_file_button):
            button.setAutoDefault(False)
            file_row.addWidget(button)
        file_row.addStretch()
        right.addLayout(file_row)

        self.map = TileMap(cache_directory, fetcher=tile_fetcher)
        self.map.clicked.connect(self.map_clicked)
        right.addWidget(self.map, 1)

        hint = QLabel("Klick in die Karte setzt den Standort · Ziehen verschiebt · Mausrad / +/− zoomt")
        hint.setStyleSheet("color: gray;")
        right.addWidget(hint)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        for recorder in self.recorders:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, recorder)
            self.recorder_list.addItem(item)
        self.update_list_texts()

        self.recorder_list.currentRowChanged.connect(self.recorder_changed)

        start = self.recorders.index(current) if current in self.recorders else 0
        self.recorder_list.setCurrentRow(start)
        self.recorder_changed(start)

    def locations(self):
        return {r: v for r, v in self._locations.items()}

    def timezone_for(self, recorder):
        """Gespeicherte Zeitzone oder die aus der WAV-Datei gelesene."""

        if recorder in self._locations:
            return self._locations[recorder]["timezone"]

        if recorder not in self._guessed:
            self._guessed[recorder] = self.guess_timezone(recorder)

        return self._guessed[recorder]

    def update_list_texts(self):

        for i in range(self.recorder_list.count()):
            item = self.recorder_list.item(i)
            recorder = item.data(Qt.UserRole)
            count = self.counts.get(recorder, 0)
            location = self._locations.get(recorder)
            state = (
                with_emoji("📍", format_coordinates(location["lat"], location["lon"]))
                if location else "– kein Standort"
            )
            item.setText(f"{recorder or '(ohne Ordner)'}  ({count})\n{state}")

    def recorder_changed(self, row):

        if not 0 <= row < len(self.recorders):
            return

        self.current = self.recorders[row]
        location = self._locations.get(self.current)

        self.updating = True
        try:
            self.coordinates_edit.setText(
                format_coordinates(location["lat"], location["lon"]) if location else ""
            )
            self.timezone_combo.setCurrentText(self.timezone_for(self.current))
        finally:
            self.updating = False

        self.update_hint()
        self.update_map(center=True)

    def update_map(self, center=False):

        location = self._locations.get(self.current)
        self.map.set_marker((location["lat"], location["lon"]) if location else None)
        self.map.set_others(
            (v["lat"], v["lon"], r) for r, v in self._locations.items() if r != self.current
        )

        if not center:
            return

        if location:
            self.map.set_view(location["lat"], location["lon"], max(self.map.zoom, 14))
        elif self._locations:
            other = next(iter(self._locations.values()))
            self.map.set_view(other["lat"], other["lon"], max(self.map.zoom, 12))

    def update_hint(self, error=""):

        location = self._locations.get(self.current)

        if error:
            self.coordinates_hint.setStyleSheet(f"color: {REVIEW_COLORS[STATUS_REJECTED]};")
            self.coordinates_hint.setText(error)
        elif location:
            self.coordinates_hint.setStyleSheet("color: gray;")
            self.coordinates_hint.setText(
                f"Breite {location['lat']:.5f}°, Länge {location['lon']:.5f}°"
            )
        else:
            self.coordinates_hint.setStyleSheet("color: gray;")
            self.coordinates_hint.setText("Noch kein Standort für diesen Recorder.")

        self.remove_button.setEnabled(location is not None)
        self.copy_button.setEnabled(location is not None and len(self.recorders) > 1)
        self.osm_button.setEnabled(location is not None)

    def set_location(self, lat, lon):

        self._locations[self.current] = {
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "timezone": self.timezone_for(self.current),
        }
        self.update_list_texts()
        self.update_hint()
        self.update_map()

    def coordinates_edited(self, text):

        if not text.strip():
            self._locations.pop(self.current, None)
            self.update_list_texts()
            self.update_hint()
            self.update_map()
            return

        position = parse_coordinates(text)

        if position is None:
            self.update_hint("Koordinaten nicht erkannt – z. B. 48.13743, 11.57549")
            return

        self.set_location(*position)
        self.update_map(center=True)

    def map_clicked(self, lat, lon):

        self.set_location(lat, lon)

        self.updating = True
        try:
            self.coordinates_edit.setText(format_coordinates(lat, lon))
        finally:
            self.updating = False

    def timezone_changed(self, text):

        if self.updating or self.current is None:
            return

        if parse_utc_offset(text) is None:
            self.update_hint("Zeitzone nicht erkannt – z. B. UTC, UTC+1, UTC-5")
            return

        # Einheitliche Schreibweise
        text = format_utc_offset(parse_utc_offset(text))
        self._guessed[self.current] = text

        if self.current in self._locations:
            self._locations[self.current]["timezone"] = text

        self.update_hint()

    def copy_to_all(self):

        location = self._locations.get(self.current)

        if not location:
            return

        for recorder in self.recorders:
            if recorder not in self._locations:
                self._locations[recorder] = {
                    "lat": location["lat"],
                    "lon": location["lon"],
                    "timezone": self.timezone_for(recorder),
                }

        self.update_list_texts()
        self.update_map()

    def remove_location(self):

        self._locations.pop(self.current, None)

        self.updating = True
        try:
            self.coordinates_edit.clear()
        finally:
            self.updating = False

        self.update_list_texts()
        self.update_hint()
        self.update_map()

    def save_to_file(self):
        """Alle Standorte (auch die anderer Recorder) in eine Datei schreiben."""

        if not self._locations:
            QMessageBox.information(self, "Standorte speichern", "Noch kein Standort festgelegt.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Standorte speichern unter",
            os.path.join(self.directory, "Standorte.json"),
            "Standortdateien (*.json);;Alle Dateien (*)",
        )

        if not path:
            return

        if not os.path.splitext(path)[1]:
            path += ".json"

        try:
            write_location_file(path, self._locations)
        except OSError as e:
            QMessageBox.warning(
                self, "Standorte speichern",
                "Die Datei konnte nicht geschrieben werden:\n\n" + path + "\n\n" + str(e),
            )
            return

        self.directory = os.path.dirname(path)
        self.file_hint(f"{len(self._locations)} Standorte gespeichert: {os.path.basename(path)}")

    def load_from_file(self):
        """Standorte aus einer Datei übernehmen, zugeordnet über den Recorder."""

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Standorte laden",
            self.directory,
            "Standortdateien (*.json);;Alle Dateien (*)",
        )

        if not path:
            return

        try:
            stored = read_location_file(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(
                self, "Standorte laden",
                "Die Datei konnte nicht gelesen werden:\n\n" + path + "\n\n" + str(e),
            )
            return

        self.directory = os.path.dirname(path)

        if not stored:
            QMessageBox.information(
                self, "Standorte laden", "In der Datei steht kein gültiger Standort."
            )
            return

        matching = [r for r in self.recorders if r in stored]

        if not matching:
            names = ", ".join(sorted(stored))

            # Nur ein Standort in der Datei: auf Wunsch für alle Recorder
            if len(stored) == 1:
                answer = QMessageBox.question(
                    self, "Standorte laden",
                    f"Die Datei enthält nur den Standort von „{names}“, keiner der "
                    "geöffneten Recorder heißt so.\n\nDiesen Standort für alle "
                    "Recorder übernehmen?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
                )
                if answer != QMessageBox.Yes:
                    return
                location = next(iter(stored.values()))
                matching = list(self.recorders)
                stored = {r: dict(location) for r in matching}
            else:
                QMessageBox.information(
                    self, "Standorte laden",
                    "Keiner der geöffneten Recorder steht in der Datei.\n\n"
                    f"In der Datei: {names}\nGeöffnet: {', '.join(self.recorders)}",
                )
                return

        for recorder in matching:
            self._locations[recorder] = dict(stored[recorder])

        self.update_list_texts()
        self.recorder_changed(self.recorder_list.currentRow())

        missing = [r for r in self.recorders if r not in stored]
        text = f"{len(matching)} Standorte übernommen aus {os.path.basename(path)}"
        if missing:
            text += " · nicht in der Datei: " + ", ".join(missing)
        self.file_hint(text)

    def file_hint(self, text):
        self.coordinates_hint.setStyleSheet("color: gray;")
        self.coordinates_hint.setText(text)

    def open_in_browser(self):

        location = self._locations.get(self.current)

        if location:
            QDesktopServices.openUrl(QUrl(
                "https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}"
                "#map=16/{lat:.6f}/{lon:.6f}".format(**location)
            ))

    def accept(self):

        text = self.coordinates_edit.text()

        if text.strip() and parse_coordinates(text) is None:
            QMessageBox.warning(
                self, "Standort",
                "Die Koordinaten wurden nicht erkannt:\n\n" + text
                + "\n\nBeispiel: 48.13743, 11.57549",
            )
            return

        if parse_utc_offset(self.timezone_combo.currentText()) is None:
            QMessageBox.warning(
                self, "Standort",
                "Die Zeitzone wurde nicht erkannt. Beispiel: UTC, UTC+1, UTC-5",
            )
            return

        super().accept()


# ============================================================
# Hauptfenster
# ============================================================

class XenoCantoKeyDialog(QDialog):
    """Eingabe des kostenlosen xeno-canto-API-Schlüssels."""

    def __init__(self, key="", parent=None):
        super().__init__(parent)

        self.setWindowTitle("xeno-canto-API-Schlüssel")

        text = QLabel(
            "Für Referenzrufe braucht der Player einen kostenlosen API-Schlüssel "
            "von xeno-canto:<br><br>"
            f'1. Unter <a href="{XENO_CANTO_ACCOUNT_URL}">xeno-canto.org/account</a> '
            "ein Konto anlegen bzw. anmelden.<br>"
            "2. Die E-Mail-Adresse bestätigen.<br>"
            "3. Den Schlüssel von der Kontoseite hier einfügen.<br><br>"
            "Der Schlüssel wird nur in den Einstellungen dieses Programms gespeichert."
        )
        text.setTextFormat(Qt.RichText)
        text.setOpenExternalLinks(True)
        text.setWordWrap(True)

        self.edit = QLineEdit(key)
        self.edit.setPlaceholderText("API-Schlüssel")
        self.edit.setMinimumWidth(360)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.edit)
        layout.addWidget(buttons)

    def key(self):
        return self.edit.text().strip()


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


if __name__ == "__main__":
    main()
