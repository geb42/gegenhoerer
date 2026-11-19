import sys
import os
import re
import html
import math
import shutil
import struct
import subprocess
import wave
from collections import namedtuple
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from PyQt5.QtCore import (
    Qt,
    QAbstractTableModel,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QSettings,
    QSortFilterProxyModel,
    QThread,
    QTimer,
    pyqtSignal,
)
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
    QListWidget,
    QListWidgetItem,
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

from Foundation import NSURL
from AVFoundation import AVAudioPlayer

import matplotlib
matplotlib.use("Qt5Agg")

import matplotlib.dates as mdates
from matplotlib import ticker
from matplotlib.colors import LinearSegmentedColormap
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
"""

# Spektrogramm: Sekunden Kontext links und rechts vom BirdNET-Segment
# (mindestens der Vorlauf, damit die Abspiellinie immer im Bild ist)
SPECTROGRAM_CONTEXT_SECONDS = max(PRE_ROLL_SECONDS, 1.0)

# Auswahl für die obere Frequenzgrenze (0 = bis zur halben Abtastrate)
SPECTROGRAM_MAX_FREQUENCIES = [
    ("2 kHz", 2000),
    ("4 kHz", 4000),
    ("8 kHz", 8000),
    ("12 kHz", 12000),
    ("alles", 0),
]
SPECTROGRAM_DEFAULT_MAX_FREQUENCY = 8000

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

    parts = split_path_parts(os.path.dirname(str(path)))

    while parts and DATE_FOLDER_REGEX.match(parts[-1]):
        parts.pop()

    return parts[-1] if parts else ""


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

    def set_column(self, column, values):
        """Werte einer Spalte ersetzen (z. B. neu zugeordnete WAV-Pfade)."""

        self._columns[column] = list(values)

        if self._row_count:
            self.dataChanged.emit(
                self.index(0, column),
                self.index(self._row_count - 1, column),
            )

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

        super().keyPressEvent(event)


# ============================================================
# Native macOS AudioPlayer
# ============================================================

class NativeAudioPlayer(QObject):
    """
    Spielt einen Ausschnitt einer Audiodatei mit AVAudioPlayer ab.

    Der Player wird pro Datei zwischengespeichert: Liegen mehrere
    Erkennungen in derselben WAV-Datei, wird sie nicht jedes Mal
    neu geladen.

    Das Signal stateChanged(bool) meldet, ob gerade abgespielt wird –
    auch wenn die Wiedergabe am Segmentende von selbst stoppt.

    Hinweis: Bei PyObjC sind duration und currentTime Methoden,
    also duration() / currentTime() statt duration / currentTime.
    """

    stateChanged = pyqtSignal(bool)

    # Abspielposition in Sekunden (Dateizeit), -1 wenn nichts läuft
    positionChanged = pyqtSignal(float)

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
                print("Audio error: Ungültiger Wiedergabebereich.")
                return False

            self.start_offset = start
            self.end_offset = end
            self.loop = bool(loop)

            self.player.setCurrentTime_(start)

            if self.player.play() is False:
                print("Audio error: AVAudioPlayer.play() fehlgeschlagen.")
                return False

            self.timer.start()
            return True

        except Exception as e:
            print("Audio error:", repr(e))
            self.release()
            return False

    def check_playback(self):

        if self.player is None:
            self.timer.stop()
            return

        try:

            # Segmentende erreicht – oder der Player hat am Dateiende
            # selbst gestoppt (dann springt currentTime auf 0 zurück).
            position = float(self.player.currentTime())
            finished = not self.player.isPlaying() or position >= self.end_offset

            if not finished:
                self.positionChanged.emit(position)
                return

            if self.loop:
                self.player.setCurrentTime_(self.start_offset)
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
                self.player.stop()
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

def pcm_to_float(data, sample_width, channels):
    """PCM-Rohdaten aus dem wave-Modul -> Mono-Array (float32, -1 … 1)."""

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

    if channels > 1:
        samples = samples[: len(samples) - len(samples) % channels]
        samples = samples.reshape(-1, channels).mean(axis=1)

    return samples / scale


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
    "db frame_step freqs rate excerpt_start excerpt_end start end top",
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
    margin = 0.08
    left, right, top, bottom = 0.45, 0.12, 0.52, 0.95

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

    Die Abspiellinie wird per Blitting gezeichnet (Hintergrund einmal
    zwischenspeichern, dann nur die Linie darüberlegen), damit nicht bei
    jedem Timer-Tick das ganze Bild neu gerendert werden muss.

    Ein Klick ins Bild sendet seekRequested(Sekunde in der Datei).

    header_provider liefert beim PNG-Export die Kopfzeile
    ({"species", "details", "time"}); sie wird erst beim Speichern abgefragt,
    damit eine inzwischen gesetzte Prüfung mit drin steht.
    """

    seekRequested = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.filename = None
        self.view_start = 0.0
        self.view_end = 0.0
        self.max_frequency = SPECTROGRAM_DEFAULT_MAX_FREQUENCY
        self.header_provider = None
        self.data = None          # SpectrogramData des gezeichneten Ausschnitts

        self._request = None      # (Datei, Start, Ende, Titel, Artname)
        self._dirty = False       # Anfrage noch nicht gezeichnet
        self._background = None   # Bild ohne Abspiellinie
        self.ax = None
        self.position_line = None

        self.figure = new_figure(figsize=(8, 2.5))
        self.canvas = FigureCanvas(self.figure)

        # Fokus bleibt bei der Tabelle, damit die Pfeiltasten weiter funktionieren
        self.canvas.setFocusPolicy(Qt.NoFocus)
        self.canvas.setMinimumHeight(160)
        self.canvas.setToolTip("Klicken, um ab dieser Stelle abzuspielen")
        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)
        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("button_press_event", self._on_click)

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
        self._invalidate()

    def clear(self):
        self._request = None
        self._invalidate()

    def set_max_frequency(self, frequency):
        self.max_frequency = frequency or 0
        self._invalidate()

    def is_ready(self):
        """Bild ist gezeichnet und passt zur letzten Anfrage."""
        return self.position_line is not None and not self._dirty

    def set_playback_position(self, seconds):
        """Abspiellinie setzen (Sekunden in der Datei) oder mit None ausblenden."""

        line = self.position_line

        if line is None or self._background is None or not self.isVisible():
            return

        visible = seconds is not None and self.view_start <= seconds <= self.view_end

        if not visible and not line.get_visible():
            return

        line.set_visible(visible)

        if visible:
            line.set_xdata([seconds, seconds])

        # Ganze Abbildung wiederherstellen: Das Linienende ragt um einen Pixel
        # über die Achsenfläche hinaus und hinterließe sonst eine Spur.
        self.canvas.restore_region(self._background)
        self.ax.draw_artist(line)
        self.canvas.blit(self.figure.bbox)

    # --------------------------------------------------------
    # Zeichnen
    # --------------------------------------------------------

    def _invalidate(self):

        # Alte Abspiellinie weg, bis das neue Bild steht
        self.set_playback_position(None)
        self._background = None
        self._dirty = True

        if self.isVisible():
            self._render_timer.start()

    def showEvent(self, event):
        super().showEvent(event)

        if self._dirty:
            self._render_timer.start()

    def _on_draw(self, _event):

        if self.position_line is None:
            return

        self._background = self.canvas.copy_from_bbox(self.figure.bbox)

        if self.position_line.get_visible():
            self.ax.draw_artist(self.position_line)

    def _show_message(self, text):
        self.ax.set_axis_off()
        self.ax.text(
            0.5, 0.5, text,
            ha="center", va="center", transform=self.ax.transAxes,
            color=TEXT_SECONDARY_COLOR, fontsize=10,
        )
        self.canvas.draw_idle()

    def _render(self):

        self._render_timer.stop()
        self._dirty = False
        self._background = None
        self.position_line = None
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
                start - SPECTROGRAM_CONTEXT_SECONDS,
                end + SPECTROGRAM_CONTEXT_SECONDS,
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
        )
        self.view_start, self.view_end = self.data.excerpt_start, self.data.excerpt_end

        ax = self.ax
        draw_spectrogram(ax, self.data)

        heading = f"BirdNET-Segment {start:g}–{end:g} s"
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

        self.canvas.draw_idle()

    # --------------------------------------------------------
    # Maus
    # --------------------------------------------------------

    def _on_click(self, event):

        if (
            event.button != 1
            or event.inaxes is not self.ax
            or event.xdata is None
            or not self.is_ready()
        ):
            return

        self.seekRequested.emit(float(event.xdata))

    def show_context_menu(self, position):

        menu = QMenu(self)
        save_action = menu.addAction("Als PNG speichern …")
        save_action.setEnabled(self.is_ready())

        if menu.exec_(self.canvas.mapToGlobal(position)) == save_action:
            self.save_png()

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
            f"BirdNET-Segment {de_number(data.start)}–{de_number(data.end)} s "
            "zwischen den gestrichelten Linien, grau hinterlegt: Kontext"
        )

        technique = (
            f"Spektrogramm: Abtastrate {de_number(data.rate / 1000)} kHz, "
            f"FFT {nfft} Punkte ({de_number(1000 * nfft / data.rate, 0)} ms), "
            f"Hann-Fenster, 75 % Überlappung, "
            f"Frequenzauflösung {de_number(data.rate / nfft, 0)} Hz"
        )

        return [source, segment, technique]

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
# Artenauswahl für Diagramm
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


def build_export_plan(dataframe, species, min_confidence, per_species_folders):
    """
    Ermittelt, welche Erkennungen exportiert werden und wohin jede
    WAV-Datei kopiert wird.

    Rückgabe:
        rows    – Index der exportierten Zeilen (im DataFrame)
        copies  – Liste von (Quelle, relativer Zielpfad)
        targets – Series: Zeilenindex -> relativer Zielpfad
    """

    mask = dataframe["Common name"].isin(species)

    if min_confidence > 0:
        mask &= dataframe["Confidence"].fillna(0) >= min_confidence

    mask &= dataframe["File"].astype(str) != ""

    subset = dataframe.loc[mask]

    copies = []
    used_names = set()
    target_of = {}

    for source, name in subset[["File", "Common name"]].drop_duplicates().itertuples(index=False):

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
            for f, n in subset[["File", "Common name"]].itertuples(index=False)
        ],
        index=subset.index,
        dtype=object,
    )

    return subset.index, copies, targets


class ExportDialog(SpeciesSelectionDialog):

    def __init__(self, dataframe, species, checked, parent=None):
        super().__init__(
            species,
            parent,
            title="Datensatz exportieren",
            prompt="Arten auswählen, deren WAV-Dateien in einen neuen Ordner\n"
                   "kopiert werden (die Originale bleiben unverändert):",
            ok_text="Zielordner wählen …",
            checked=checked,
        )

        self.resize(460, 620)
        self.dataframe = dataframe

        confidence_layout = QHBoxLayout()
        confidence_layout.addWidget(QLabel("Mindest-Confidence:"))

        self.confidence_spin = QDoubleSpinBox()
        self.confidence_spin.setRange(0.0, 1.0)
        self.confidence_spin.setSingleStep(0.05)
        self.confidence_spin.setDecimals(2)
        self.confidence_spin.setValue(0.0)
        confidence_layout.addWidget(self.confidence_spin)
        confidence_layout.addStretch()
        self.extra_layout.addLayout(confidence_layout)

        self.per_species_checkbox = QCheckBox("Unterordner pro Art anlegen")
        self.extra_layout.addWidget(self.per_species_checkbox)

        self.csv_checkbox = QCheckBox(
            "CSV der exportierten Erkennungen mit ablegen\n"
            "(lässt sich direkt wieder im Player öffnen)"
        )
        self.csv_checkbox.setChecked(True)
        self.extra_layout.addWidget(self.csv_checkbox)

        self.summary_label = QLabel()
        self.extra_layout.addWidget(self.summary_label)

        self.list_widget.itemChanged.connect(self.update_summary)
        self.confidence_spin.valueChanged.connect(self.update_summary)

        self.update_summary()

    def min_confidence(self):
        return self.confidence_spin.value()

    def per_species_folders(self):
        return self.per_species_checkbox.isChecked()

    def write_csv(self):
        return self.csv_checkbox.isChecked()

    def update_summary(self, *_args):

        df = self.dataframe
        mask = df["Common name"].isin(self.selected_species())

        if self.min_confidence() > 0:
            mask &= df["Confidence"].fillna(0) >= self.min_confidence()

        subset = df.loc[mask & (df["File"].astype(str) != ""), "File"]

        files = subset.unique()
        size = sum(os.path.getsize(f) for f in files if os.path.isfile(f))
        missing = sum(1 for f in files if not os.path.isfile(f))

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

        for i, (source, relative_target) in enumerate(self.copies):

            if self._cancelled:
                break

            self.progress.emit(i, os.path.basename(source))
            target = os.path.join(self.target_directory, relative_target)

            try:

                if not os.path.isfile(source):
                    raise FileNotFoundError("Datei nicht gefunden")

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

        save_figure_png(
            self,
            self.figure,
            "birdnet_rufaktivitaet.png",
            "Diagramm als PNG speichern",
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
        self.raw_df = pd.DataFrame()
        self.csv_path = None
        self.copy_worker = None
        self.current_file_path = None
        self.chart_window = None
        self.spectrogram_row = None   # Zeile in self.df, die das Spektrogramm zeigt

        self.audio = NativeAudioPlayer(self)

        self.settings = QSettings("birdnet_qt_player", "BirdNETPlayer")

        self.proxy_model = QSortFilterProxyModel(self)
        self.proxy_model.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy_model.setSortRole(SORT_ROLE)

        self.init_ui()

        self.audio.positionChanged.connect(self.update_playback_marker)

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

        wav_folder_button = QPushButton("WAV-Ordner …")
        wav_folder_button.setToolTip(
            "Ordner mit den WAV-Dateien wählen, falls diese nicht am Originalort liegen"
        )
        wav_folder_button.clicked.connect(self.choose_wav_folder)

        chart_button = QPushButton("📊 Diagramm")
        chart_button.clicked.connect(self.create_chart)

        export_button = QPushButton("📁 Exportieren …")
        export_button.setToolTip(
            "WAV-Dateien ausgewählter Arten in einen neuen Ordner kopieren"
        )
        export_button.clicked.connect(self.export_dataset)

        top_layout.addWidget(open_button)
        top_layout.addWidget(wav_folder_button)
        top_layout.addWidget(QLabel("Common name:"))
        top_layout.addWidget(self.filter_edit)
        top_layout.addWidget(chart_button)
        top_layout.addWidget(export_button)
        top_layout.addStretch()
        main_layout.addLayout(top_layout)

        # Tabelle
        self.table = BirdNETTableView()
        self.table.setModel(self.proxy_model)
        self.table.rowActivated.connect(self.play_proxy_row)
        self.table.clicked.connect(lambda index: self.play_proxy_row(index.row()))

        # Spektrogramm unter der Tabelle, Höhe per Trennlinie verstellbar
        self.spectrogram = SpectrogramWidget()
        self.spectrogram.seekRequested.connect(self.play_from_position)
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

        # Audio-Steuerung
        audio_layout = QHBoxLayout()

        self.play_button = QPushButton()
        self.play_button.setObjectName("playButton")
        self.play_button.clicked.connect(self.play_current)

        self.stop_button = QPushButton()
        self.stop_button.setObjectName("stopButton")
        self.stop_button.clicked.connect(self.audio.stop)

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
        # Im Filterfeld bleibt die Leertaste normale Texteingabe.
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

        audio_layout.addWidget(self.play_button)
        audio_layout.addWidget(self.stop_button)
        audio_layout.addWidget(self.loop_checkbox)
        audio_layout.addSpacing(20)
        audio_layout.addWidget(self.spectrogram_checkbox)
        audio_layout.addWidget(QLabel("bis"))
        audio_layout.addWidget(self.max_frequency_combo)
        audio_layout.addStretch()
        main_layout.addLayout(audio_layout)

        self.audio.stateChanged.connect(self.update_transport_buttons)
        self.update_transport_buttons(self.audio.is_playing())

        # Gespeicherte Spektrogramm-Einstellungen
        index = self.max_frequency_combo.findData(
            self.settings.value(
                "spectrogram_max_frequency", SPECTROGRAM_DEFAULT_MAX_FREQUENCY, type=int
            )
        )
        self.max_frequency_combo.setCurrentIndex(max(index, 0))
        self.max_frequency_changed()

        visible = self.settings.value("spectrogram_visible", True, type=bool)
        self.spectrogram_checkbox.setChecked(visible)
        self.toggle_spectrogram(visible)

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

        raw_df = df.reset_index(drop=True)
        df = self.prepare_dataframe(df, filename)

        # Fehlende WAV-Dateien suchen bzw. nach dem Speicherort fragen
        self.relocate_missing_wavs(df, os.path.dirname(os.path.abspath(filename)))

        self.df = df
        self.raw_df = raw_df
        self.csv_path = filename

        self.load_table()

        status = f"{len(self.df)} Erkennungen geladen."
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

        return df[DISPLAY_COLUMNS].reset_index(drop=True)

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

        self.proxy_model.setSourceModel(PandasModel(self.df, self))
        self.proxy_model.setFilterKeyColumn(self.df.columns.get_loc("Common name"))

        if old_model is not None:
            old_model.deleteLater()

        self.spectrogram_row = None
        self.spectrogram.clear()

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

    def toggle_playback(self):
        """Leertaste/Enter: laufende Wiedergabe stoppen, sonst aktuelle Zeile abspielen."""

        if self.audio.is_playing():
            self.audio.stop()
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
        )

        self.spectrogram_row = row
        self.spectrogram.show_segment(
            filename,
            start,
            end,
            title=f"{data['Common name']} ({data['Scientific name']}) · "
                  f"Confidence {confidence_text}",
            name=str(data["Common name"]),
        )

        # Etwas vor dem BirdNET-Segment starten
        self.audio.play_segment(
            filename,
            max(0.0, start - PRE_ROLL_SECONDS),
            end,
            self.loop_checkbox.isChecked(),
        )

    def loop_toggled(self, checked):

        self.audio.set_loop(checked)
        self.update_transport_buttons(self.audio.is_playing())

    def update_transport_buttons(self, playing):
        """Hebt den Button des aktuellen Zustands (spielt / gestoppt) hervor."""

        if playing:
            play_text = PLAY_TEXT_LOOP if self.audio.loop else PLAY_TEXT_PLAYING
            stop_text = STOP_TEXT_IDLE
        else:
            play_text = PLAY_TEXT_IDLE
            stop_text = STOP_TEXT_STOPPED

        self.play_button.setText(play_text)
        self.stop_button.setText(stop_text)

        shortcut_hint = "\nLeertaste oder Enter: Wiedergabe starten/stoppen"

        self.play_button.setToolTip(
            ("Wiedergabe läuft – klicken, um die ausgewählte Zeile neu abzuspielen"
             if playing else "Ausgewählte Zeile abspielen")
            + shortcut_hint
        )
        self.stop_button.setToolTip(
            ("Wiedergabe stoppen" if playing else "Keine Wiedergabe aktiv")
            + shortcut_hint
        )

        for button, active in (
            (self.play_button, playing),
            (self.stop_button, not playing),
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
        else:
            time_text = "Zeitpunkt nicht aus Dateinamen lesbar"

        return {
            "species": f"{data['Common name']} ({data['Scientific name']})",
            "details": f"BirdNET-Confidence {confidence_text} · "
                       f"Prüfung: {review_status_text(data)}",
            "time": time_text,
        }

    def play_from_position(self, seconds):
        """Klick ins Spektrogramm: ab dort bis zum Ende des Ausschnitts abspielen."""

        filename = self.spectrogram.filename

        if not filename or file_missing(filename):
            return

        self.audio.play_segment(
            filename,
            seconds,
            self.spectrogram.view_end,
            self.loop_checkbox.isChecked(),
        )

    def toggle_spectrogram(self, visible):

        self.spectrogram.setVisible(visible)
        self.max_frequency_combo.setEnabled(visible)
        self.settings.setValue("spectrogram_visible", visible)

    def max_frequency_changed(self, _index=None):

        frequency = self.max_frequency_combo.currentData()
        self.spectrogram.set_max_frequency(frequency)
        self.settings.setValue("spectrogram_max_frequency", frequency)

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

        species = sorted(self.df["Common name"].dropna().astype(str).unique())

        # Arten, die zum aktuellen Filter passen, vorauswählen
        filter_text = self.filter_edit.text().strip().lower()
        checked = {s for s in species if filter_text and filter_text in s.lower()}

        dialog = ExportDialog(self.df, species, checked, self)

        if dialog.exec_() != QDialog.Accepted:
            return

        selected_species = dialog.selected_species()
        per_species = dialog.per_species_folders()

        rows, copies, targets = build_export_plan(
            self.df, selected_species, dialog.min_confidence(), per_species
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
        sources = {os.path.abspath(os.path.dirname(src)) for src, _ in copies}

        if not per_species and target_abs in sources:
            QMessageBox.warning(
                self,
                "Exportieren",
                "Der Zielordner enthält bereits Originaldateien.\n"
                "Bitte einen neuen, leeren Ordner wählen.",
            )
            return

        # Speicherplatz prüfen
        needed = sum(
            os.path.getsize(src) for src, _ in copies if os.path.isfile(src)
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

        # CSV schreiben (Pfade relativ zum Zielordner)
        csv_written = None

        if dialog.write_csv():

            export_df = self.raw_df.loc[rows].copy()
            export_df["File"] = targets.loc[rows].values

            csv_name = self.export_csv_name(selected_species)
            csv_written = os.path.join(target_directory, csv_name)

            try:
                export_df.to_csv(csv_written, index=False)
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Fehler",
                    "Die CSV-Datei konnte nicht geschrieben werden:\n\n" + str(e),
                )
                return

        self.start_copy(copies, target_directory, len(rows), csv_written)

    @staticmethod
    def export_csv_name(species):

        if len(species) == 1:
            label = safe_folder_name(species[0]).replace(" ", "_")
        else:
            label = f"{len(species)}_Arten"

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"BirdNET_Export_{label}_{stamp}.csv"

    def start_copy(self, copies, target_directory, detection_count, csv_written):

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

            lines = [
                f"{detection_count} Erkennungen, {len(copies)} Dateien",
                f"Kopiert: {copied}",
            ]

            if skipped:
                lines.append(f"Bereits vorhanden: {skipped}")

            if csv_written:
                lines.append(f"CSV: {os.path.basename(csv_written)}")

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
            finder_button = box.addButton("Im Finder zeigen", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec_()

            if box.clickedButton() == finder_button:
                try:
                    subprocess.Popen(["open", target_directory])
                except Exception as e:
                    QMessageBox.warning(self, "Finder konnte nicht geöffnet werden", str(e))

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
