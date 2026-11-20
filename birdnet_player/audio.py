"""Wiedergabe über QtMultimedia."""

import os
import time
import wave

import numpy as np
from PyQt5.QtCore import QIODevice, QObject, QTimer, pyqtSignal

from .spectrogram import pcm_to_frames
from .system import (
    QAudio,
    QAudioDeviceInfo,
    QAudioFormat,
    QAudioOutput,
    QT_MULTIMEDIA_ERROR,
)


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
