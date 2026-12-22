# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Betriebssystem: Plattform, Programmsymbol, Emoji-Schrift, Dateimanager."""

import os
import subprocess
import sys

from PyQt5.QtCore import QUrl
from PyQt5.QtGui import QDesktopServices, QIcon
from PyQt5.QtWidgets import QApplication


IS_MACOS = sys.platform == "darwin"
IS_WINDOWS = sys.platform.startswith("win")

# Wiedergabe über QtMultimedia (auf allen Systemen). Fehlt es, startet der
# Gegenhörer trotzdem – nur ohne Ton.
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

# Programmsymbol: Die ICO-Datei enthält bis 64 Pixel nur Kopf und Brust, darüber
# den ganzen Vogel; die PNG-Datei zeigt ihn in voller Auflösung.
ICON_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icon"
)
ICON_ICO = os.path.join(ICON_DIR, "gegenhoerer.ico")
ICON_PNG = os.path.join(ICON_DIR, "gegenhoerer.png")


def app_icon():
    """Symbol für Fenster, Taskleiste und Dock (braucht eine QApplication)."""

    icon = QIcon(ICON_ICO)
    icon.addFile(ICON_PNG)
    return icon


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
