# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Gemeinsame Konstanten: Spalten, Prüfstatus, Tasten, Wiedergabe-Knöpfe."""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeySequence

from .system import IS_MACOS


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
