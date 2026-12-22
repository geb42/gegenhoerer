# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Gemeinsame Vorbereitung der Tests.

- Die Tests laufen ohne Bildschirm (QT_QPA_PLATFORM=offscreen) unter
  macOS, Linux und Windows.
- Die Wiedergabe ist in den Oberflächen-Tests immer ein stiller
  Platzhalter (statt QtMultimedia) – es spielt also
  nichts ab, ein Audiogerät ist nicht nötig.
- Einstellungen und Zwischenspeicher landen in einem temporären Ordner,
  nicht in den echten Einstellungen des Gegenhörers.
- Die Beispiel-CSVs werden in einen temporären Ordner kopiert, ihre
  WAV-Pfade zeigen dabei auf einen nicht vorhandenen Ort. So findet der
  Player die WAV-Dateien immer in testdata/ – auch auf einem Rechner, auf
  dem die Originalaufnahmen unter den Pfaden aus der CSV liegen.
"""

import os
import shutil
import sys
import wave

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(REPO, "examples")
TESTDATA = os.path.join(REPO, "testdata")

sys.path.insert(0, REPO)


def pytest_sessionstart(session):
    """Die künstlichen Test-WAVs liegen nicht im Repository: fehlende erzeugen."""

    sys.path.insert(0, TESTDATA)
    import erzeuge_testdaten
    erzeuge_testdaten.ensure()

MOTTE1_CSV = os.path.join("Card 1", "Motte 1 BirdNET_CombinedTable.csv")
MOTTE2_CSV = os.path.join("Card 2", "Motte 2 BirdNET_CombinedTable.csv")


class SilentAudioPlayer:
    """
    Platzhalter für das Wiedergabe-Backend (create_audio_backend):
    merkt sich nur Position und Zustand, spielt nichts ab.
    """

    instances = []

    def __init__(self, path):
        self.path = path
        self.position_seconds = 0.0
        self.playing = False
        self.effects = None
        self.loop = None
        with wave.open(path, "rb") as wav:
            self.duration = wav.getnframes() / wav.getframerate()
        SilentAudioPlayer.instances.append(self)

    def position(self):
        return self.position_seconds

    def seek(self, seconds):
        self.position_seconds = float(seconds)

    def play(self):
        self.playing = True
        return True

    def is_playing(self):
        return self.playing

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False

    def close(self):
        self.playing = False

    def set_effects(self, effects):
        self.effects = effects

    def set_loop(self, segment):
        self.loop = segment


@pytest.fixture(scope="session")
def bp():
    """Das Paket gegenhoerer; alle öffentlichen Namen liegen direkt darin."""

    import gegenhoerer
    return gegenhoerer


def patch_everywhere(monkeypatch, name, value):
    """
    Ersetzt einen Namen in allen Modulen von gegenhoerer, die ihn kennen.

    Nach der Aufteilung in Module hat jedes Modul seine eigene Bindung
    (z. B. ``QSettings`` oder ``create_audio_backend``); ein Patch nur im
    Paket würde die Module nicht erreichen.
    """

    import gegenhoerer

    modules = [gegenhoerer] + [
        module for key, module in sorted(sys.modules.items())
        if key.startswith("gegenhoerer.")
    ]
    found = False

    for module in modules:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            found = True

    assert found, f"{name} gibt es in gegenhoerer nicht"


@pytest.fixture(scope="session")
def qapp(bp):
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def examples(tmp_path):
    """Kopie von examples/ mit WAV-Pfaden, die es nicht gibt (…/MOTTE1/…)."""

    import pandas as pd

    target = tmp_path / "examples"
    shutil.copytree(EXAMPLES, target)

    for relative in (MOTTE1_CSV, MOTTE2_CSV):
        path = target / relative
        df = pd.read_csv(path)
        df["File"] = df["File"].str.replace(
            r"^.*?[\\/](MOTTE\d)[\\/]", r"/nicht_vorhanden/\1/", regex=True
        )
        df.to_csv(path, index=False)

    return target


@pytest.fixture
def messages(bp, monkeypatch, tmp_path):
    """
    Dialoge ohne Benutzer: Rückfragen werden mit „Nein“ beantwortet,
    Hinweise nur gesammelt, „Speichern unter“ landet in tmp_path.
    """

    from PyQt5.QtWidgets import QMessageBox

    shown = []

    def question(_parent, title, text, *args, **kwargs):
        shown.append(("question", title, text))
        return QMessageBox.No

    def note(kind):
        def show(_parent, title, text, *args, **kwargs):
            shown.append((kind, title, text))
            return QMessageBox.Ok
        return staticmethod(show)

    monkeypatch.setattr(bp.QMessageBox, "question", staticmethod(question))
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(bp.QMessageBox, kind, note(kind))

    def save_file_name(_parent, _title, name, file_filter):
        return str(tmp_path / os.path.basename(name)), file_filter

    monkeypatch.setattr(bp.QFileDialog, "getSaveFileName", staticmethod(save_file_name))

    return shown


@pytest.fixture
def player(bp, qapp, monkeypatch, tmp_path, messages):
    """Hauptfenster mit eigenen Einstellungen, stiller Wiedergabe und testdata/."""

    from PyQt5.QtCore import QSettings

    settings_file = str(tmp_path / "einstellungen.ini")

    patch_everywhere(
        monkeypatch, "QSettings",
        lambda *args, **kwargs: QSettings(settings_file, QSettings.IniFormat),
    )
    patch_everywhere(monkeypatch, "create_audio_backend", SilentAudioPlayer)
    patch_everywhere(
        monkeypatch, "reference_cache_directory",
        lambda: str(tmp_path / "cache" / "xeno-canto"),
    )

    # Ein lokaler Entwicklungsschlüssel (.xeno-canto-key) gilt in Tests nicht
    patch_everywhere(monkeypatch, "development_api_key", lambda: "")

    window = bp.Gegenhoerer()
    window.settings.setValue("last_wav_folder", TESTDATA)
    window.resize(1400, 950)
    window.show()
    qapp.processEvents()

    yield window

    window.close()
    window.deleteLater()
    qapp.processEvents()
