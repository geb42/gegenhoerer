"""
Gemeinsame Vorbereitung der Tests.

- Die Tests laufen ohne Bildschirm (QT_QPA_PLATFORM=offscreen) und auch
  ohne macOS: Fehlen die PyObjC-Module (Foundation, AVFoundation), werden
  Platzhalter eingesetzt.
- Die Wiedergabe ist in den Oberflächen-Tests immer ein stiller
  Platzhalter – auch auf dem Mac spielt also nichts ab.
- Einstellungen und Zwischenspeicher landen in einem temporären Ordner,
  nicht in den echten Einstellungen des Players.
- Die Beispiel-CSVs werden in einen temporären Ordner kopiert, ihre
  WAV-Pfade zeigen dabei auf einen nicht vorhandenen Ort. So findet der
  Player die WAV-Dateien immer in testdata/ – auch auf einem Rechner, auf
  dem die Originalaufnahmen unter den Pfaden aus der CSV liegen.
"""

import importlib
import os
import shutil
import sys
import types
import wave

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(REPO, "examples")
TESTDATA = os.path.join(REPO, "testdata")

sys.path.insert(0, REPO)

MOTTE1_CSV = os.path.join("Card 1", "Motte 1 BirdNET_CombinedTable.csv")
MOTTE2_CSV = os.path.join("Card 2", "Motte 2 BirdNET_CombinedTable.csv")


class FakeNSURL:
    @staticmethod
    def fileURLWithPath_(path):
        return path


class SilentAudioPlayer:
    """Platzhalter für AVAudioPlayer: merkt sich nur Position und Zustand."""

    instances = []

    @classmethod
    def alloc(cls):
        return cls()

    def initWithContentsOfURL_error_(self, path, _error):
        self.path = path
        self.position = 0.0
        self.playing = False
        with wave.open(path, "rb") as wav:
            self._duration = wav.getnframes() / wav.getframerate()
        SilentAudioPlayer.instances.append(self)
        return self, None

    def prepareToPlay(self):
        pass

    def duration(self):
        return self._duration

    def currentTime(self):
        return self.position

    def setCurrentTime_(self, seconds):
        self.position = float(seconds)

    def play(self):
        self.playing = True
        return True

    def isPlaying(self):
        return self.playing

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False


try:
    importlib.import_module("Foundation")
    importlib.import_module("AVFoundation")
except ImportError:
    for name, attribute, value in (
        ("Foundation", "NSURL", FakeNSURL),
        ("AVFoundation", "AVAudioPlayer", SilentAudioPlayer),
    ):
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        sys.modules[name] = module


@pytest.fixture(scope="session")
def bp():
    import birdnet_qt_player
    return birdnet_qt_player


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

    monkeypatch.setattr(
        bp, "QSettings", lambda *args, **kwargs: QSettings(settings_file, QSettings.IniFormat)
    )
    monkeypatch.setattr(bp, "AVAudioPlayer", SilentAudioPlayer)
    monkeypatch.setattr(bp, "NSURL", FakeNSURL)
    monkeypatch.setattr(
        bp, "reference_cache_directory", lambda: str(tmp_path / "cache" / "xeno-canto")
    )

    window = bp.BirdNETPlayer()
    window.settings.setValue("last_wav_folder", TESTDATA)
    window.resize(1400, 950)
    window.show()
    qapp.processEvents()

    yield window

    window.close()
    window.deleteLater()
    qapp.processEvents()
