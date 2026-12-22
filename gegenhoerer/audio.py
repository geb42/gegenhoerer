# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Wiedergabe über QtMultimedia."""

import os
import sys
import time
import wave
from dataclasses import dataclass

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


# ============================================================
# Abhören: Verstärkung, Bandpass, Tempo
# ============================================================

# Verstärkung beim Abhören: höchstens so viele dB
GAIN_MAX_DB = 30

# Tempo beim Abhören (Anzeige, Faktor). Verlangsamt sinkt die Tonhöhe mit
# (Zeitdehnung): ¼× macht bei 96-kHz-Aufnahmen 40 kHz zu hörbaren 10 kHz.
PLAYBACK_SPEEDS = [
    ("1×", 1.0),
    ("½×", 0.5),
    ("¼×", 0.25),
    ("⅒×", 0.1),
]

# Bandpass: untere Grenze (Hochpass) als Voreinstellung, z. B. gegen
# Wind und Verkehr; die obere Grenze ist die des Spektrogramms
FILTER_DEFAULT_LOW_HZ = 300
FILTER_MAX_LOW_HZ = 10000

# Länge des FIR-Filters (Koeffizienten) höchstens; bestimmt die Steilheit
FILTER_MAX_TAPS = 8191

# Ab diesem Pegel (1.0 = Vollaussteuerung) wird sanft begrenzt
LIMIT_THRESHOLD = 0.8

# Puffer der Audioausgabe in Sekunden. QAudioOutput liest die Daten im
# Hauptthread nach; ist der Puffer klein (macOS: wenige 100 ms), reißt die
# Wiedergabe ab, solange der Hauptthread beschäftigt ist – etwa wenn nach dem
# Wechsel zur nächsten Datei das Spektrogramm berechnet und gezeichnet wird
# (hörbar als Stocken am Übergang vom Vorlauf ins erkannte Segment).
OUTPUT_BUFFER_SECONDS = 2.0

# Loop: An der Nahtstelle wird so lange aus- und wieder eingeblendet
# (gegen Knacken); kürzere Ausschnitte als LOOP_MIN_SECONDS wiederholt der
# Datenstrom nicht selbst
LOOP_FADE_SECONDS = 0.005
LOOP_MIN_SECONDS = 0.05

# Enthält QAudioOutput.processedUSecs() noch den Pufferinhalt? (siehe
# QtAudioBackend.played_seconds; macOS/CoreAudio zählt erst beim Abspielen)
PROCESSED_INCLUDES_BUFFER = sys.platform != "darwin"


@dataclass(frozen=True)
class PlaybackEffects:
    """Einstellungen fürs Abhören; Frequenzen beziehen sich auf die Aufnahme."""

    gain_db: float = 0.0
    low_hz: float = 0.0     # Hochpass, 0 = aus
    high_hz: float = 0.0    # Tiefpass, 0 = aus
    speed: float = 1.0      # 0,5 = halbes Tempo (Zeitdehnung)

    def filter_active(self):
        return self.low_hz > 0 or self.high_hz > 0

    def active(self):
        return self.gain_db != 0 or self.filter_active() or self.speed != 1.0

    def same_stream(self, other):
        """True, wenn sich nur die Verstärkung unterscheidet (kein Neustart nötig)."""
        return (self.low_hz, self.high_hz, self.speed) == (
            other.low_hz, other.high_hz, other.speed
        )


def bandpass_taps(low, high, rate):
    """
    Linearphasiges FIR-Filter (Blackman-Fenster) für den Bereich low … high
    Hz bei der Abtastrate rate. low = 0: nur Tiefpass, high = 0: nur Hochpass.
    Grenzen nahe oder über der halben Abtastrate entfallen. Rückgabe None,
    wenn nichts zu filtern ist.
    """

    nyquist = rate / 2.0
    low = float(low) if 0 < low < 0.9 * nyquist else 0.0
    high = float(high) if 0 < high < 0.9 * nyquist else 0.0

    if low and high and high <= low:
        return None

    if not low and not high:
        return None

    # Übergangsbreite: unten schmal (tiefe Rufe nah an der Grenze),
    # oben großzügig – dort bestimmt sie kaum, was zu hören ist
    widths = []
    if low:
        widths.append(max(0.5 * low, 20.0))
    if high:
        widths.append(max(0.1 * high, 100.0))

    count = min(int(np.ceil(5.5 * rate / min(widths))) | 1, FILTER_MAX_TAPS)
    n = np.arange(count) - (count - 1) / 2.0
    window = np.blackman(count)

    def lowpass(cutoff):
        taps = np.sinc(2.0 * cutoff / rate * n) * window
        return taps / taps.sum()

    if high:
        taps = lowpass(high)
    else:
        taps = np.zeros(count)
        taps[(count - 1) // 2] = 1.0

    if low:
        taps = taps - lowpass(low)

    return taps


def soft_limit(samples, threshold=LIMIT_THRESHOLD):
    """Pegel über threshold sanft auf höchstens 1,0 begrenzen (statt Knacken)."""

    magnitude = np.abs(samples)
    over = magnitude > threshold

    if not over.any():
        return samples

    headroom = 1.0 - threshold
    limited = samples.copy()
    limited[over] = np.sign(samples[over]) * (
        threshold + headroom * np.tanh((magnitude[over] - threshold) / headroom)
    )

    return limited


class StreamFilter:
    """
    FIR-Filter für einen Datenstrom in Blöcken (Overlap-Save per FFT): Der
    Zustand bleibt über die Blöcke erhalten, es gibt keine Sprünge an den
    Blockgrenzen. Die Verzögerung des Filters (halbe Länge) wird nach
    reset() verworfen, die Ausgabe bleibt also zeitgleich mit der Eingabe.
    """

    def __init__(self, taps, channels):
        self.taps = np.asarray(taps, dtype=np.float64)
        self.channels = int(channels)
        self.delay = (len(self.taps) - 1) // 2
        self.reset()

    def reset(self):
        self.history = np.zeros((len(self.taps) - 1, self.channels))
        self.skip = self.delay

    def process(self, frames):

        count = len(frames)

        if not count:
            return frames

        data = np.concatenate([self.history, frames], axis=0)
        size = 1 << int(np.ceil(np.log2(len(data))))
        spectrum = np.fft.rfft(self.taps, size)[:, None]
        filtered = np.fft.irfft(np.fft.rfft(data, size, axis=0) * spectrum, size, axis=0)

        out = filtered[len(self.taps) - 1: len(data)]
        self.history = data[len(data) - (len(self.taps) - 1):]

        if self.skip:
            dropped = min(self.skip, len(out))
            out = out[dropped:]
            self.skip -= dropped

        return out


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

        # Loop: Frames (erster, Ende), None = aus. wrapped: Seit dem letzten
        # seek_seconds() wurde schon mindestens einmal von vorn begonnen.
        self.loop = None
        self.wrapped = False

        self.effects = PlaybackEffects()
        self.filter = None

    def set_loop(self, start, end):
        """
        Bereich (Sekunden, Dateizeit) lückenlos wiederholen; gibt False
        zurück, wenn er dafür zu kurz ist.
        """

        first = min(max(0, int(round(start * self.rate))), self.total_frames)
        last = min(max(0, int(round(end * self.rate))), self.total_frames)
        self.loop = (first, last) if last - first >= LOOP_MIN_SECONDS * self.rate else None

        return self.loop is not None

    def clear_loop(self):
        self.loop = None

    def end_frame(self):
        """Hier endet der aktuelle Durchgang: Loop-Ende oder Dateiende."""
        return self.total_frames if self.loop is None else self.loop[1]

    def next_file_frame(self):
        """Datei-Frame, an dem der nächste Lesevorgang beginnt."""
        step = self.rate * self.effects.speed / self.output_rate
        return self.start_frame + self.output_frames * step

    def set_effects(self, effects):
        """
        Verstärkung, Bandpass und Tempo. Ändern sich Bandpass oder Tempo,
        danach seek_seconds() aufrufen (Filter und Lesezeiger beginnen neu).
        """

        self.effects = effects

        # Gefiltert wird nach dem Umtasten: Bei halbem Tempo liegen die
        # Frequenzen der Aufnahme halb so hoch, die Grenzen also auch.
        taps = bandpass_taps(
            effects.low_hz * effects.speed,
            effects.high_hz * effects.speed,
            self.output_rate,
        ) if effects.filter_active() else None

        self.filter = None if taps is None else StreamFilter(taps, self.output_channels)

    def seek_seconds(self, seconds):
        """Nächster Lesevorgang beginnt bei seconds (Dateizeit)."""

        self.start_frame = min(max(0, int(round(seconds * self.rate))), self.total_frames)
        self.output_frames = 0
        self.wrapped = False
        self.at_end = self.start_frame >= self.total_frames

        if self.filter is not None:
            self.filter.reset()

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

        while True:

            try:
                frames = self._read_looped(count)
            except (OSError, EOFError, ValueError, wave.Error) as e:
                print("Audio error:", repr(e))
                frames = None

            if frames is None or not len(frames):
                self.at_end = True
                return b""

            if self.filter is None:
                break

            # Die ersten Frames nach dem Start füllen nur das Filter
            frames = self.filter.process(frames)

            if len(frames):
                break

        if self.effects.gain_db:
            frames = frames * (10.0 ** (self.effects.gain_db / 20.0))

        if self.effects.gain_db or self.filter is not None:
            frames = soft_limit(frames)

        pcm = np.clip(np.round(frames * 32767.0), -32768, 32767).astype("<i2")
        return pcm.tobytes()

    def _read_looped(self, count):
        """
        Nächste count Frames; im Loop geht es am Ende des Bereichs ohne
        Lücke am Anfang weiter.
        """

        if self.loop is None:
            frames = self._read_frames(count)
            self.output_frames += 0 if frames is None else len(frames)
            return frames

        parts = []

        while count > 0:

            frames = self._read_frames(count)

            if frames is None or not len(frames):
                if self.output_frames == 0 and self.start_frame == self.loop[0]:
                    break  # nichts lesbar
                self.start_frame = self.loop[0]
                self.output_frames = 0
                self.wrapped = True
                continue

            parts.append(self._fade_seam(frames))
            self.output_frames += len(frames)
            count -= len(frames)

        return np.concatenate(parts, axis=0) if parts else None

    def _fade_seam(self, frames):
        """Vor dem Loop-Ende kurz aus-, nach dem Neubeginn kurz einblenden."""

        fade = max(1.0, LOOP_FADE_SECONDS * self.output_rate)
        step = self.rate * self.effects.speed / self.output_rate
        k = self.output_frames + np.arange(len(frames)) + 0.5

        gain = ((self.loop[1] - self.start_frame) / step - k) / fade
        if self.wrapped:
            gain = np.minimum(gain, k / fade)

        if gain.min() >= 1.0:
            return frames

        return frames * np.clip(gain, 0.0, 1.0)[:, None]

    def _read_frames(self, count):

        end = self.end_frame()

        if self.effects.speed != 1.0:
            return self._read_stretched(count, end)

        if self.output_rate == self.rate:
            first = self.start_frame + self.output_frames
            last = min(first + count, end)
            indices = None
        else:
            # Ausgabe-Frame k entspricht Datei-Frame k * rate / output_rate
            k = np.arange(self.output_frames, self.output_frames + count, dtype=np.int64)
            indices = self.start_frame + (k * self.rate) // self.output_rate
            indices = indices[indices < end]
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

        return self._match_channels(frames)

    def _read_stretched(self, count, end):
        """
        Langsamer abspielen: Ausgabe-Frame k liegt bei Datei-Frame
        k · rate · speed / output_rate, dazwischen linear interpoliert.
        """

        step = self.rate * self.effects.speed / self.output_rate
        k = np.arange(self.output_frames, self.output_frames + count, dtype=np.float64)
        positions = self.start_frame + k * step
        positions = positions[positions <= end - 1]

        if not len(positions):
            return None

        base = np.floor(positions).astype(np.int64)
        first = int(base[0])
        last = min(int(base[-1]) + 2, end)

        self.wav.setpos(first)
        block = pcm_to_frames(
            self.wav.readframes(last - first), self.sample_width, self.channels
        )

        if not len(block):
            return None

        lower = np.minimum(base - first, len(block) - 1)
        upper = np.minimum(lower + 1, len(block) - 1)
        fraction = (positions - base)[:, None]
        frames = block[lower] * (1.0 - fraction) + block[upper] * fraction

        return self._match_channels(frames)

    def _match_channels(self, frames):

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
    50 … 200 ms, mit großem Ausgabepuffer auch zurückspringend). Die Uhr
    läuft deshalb mit der echten Zeit weiter und gleicht sich nur sanft an
    die Messung an. Sie läuft nie rückwärts; nur bei großen Abweichungen
    springt sie. Sie hält an, solange die Ausgabe nicht läuft (running=False)
    oder lange keine Messung mehr weiterkam.
    """

    # so lange darf nach dem letzten Fortschritt der Messung weitergerechnet
    # werden (danach hält die Uhr an, z. B. wenn die Ausgabe stockt)
    MAX_EXTRAPOLATION = 0.5

    # Anteil der Abweichung, der je Aufruf ausgeglichen wird
    CORRECTION = 0.05

    # größere Abweichungen werden sofort übernommen
    MAX_ERROR = 0.5

    def __init__(self, start=0.0):
        self.reset(start)

    def reset(self, start=0.0):
        self.start = float(start)
        self.value = float(start)
        self.time = None
        self.peak = None
        self.peak_time = None

    def update(self, measured, now, running=True):
        """Neuen Messwert (Sekunden) zur Zeit now (time.monotonic()) einrechnen."""

        measured = float(measured)

        # Fortschritt zählt nur, wenn die Messung ihr bisheriges Maximum
        # übertrifft: Ein Rücksprung (Puffer nachgefüllt) ist kein Stocken.
        if self.peak is None or measured > self.peak:
            self.peak = measured
            self.peak_time = now

        # Bis die erste Bewegung gemessen ist (Puffer wird noch gefüllt),
        # bleibt die Uhr am Start stehen
        if self.peak <= self.start:
            self.time = now
            return self.value

        # Messung plus die Zeit seit ihrem letzten Fortschritt; mehr als
        # MAX_EXTRAPOLATION darüber hinaus läuft die Uhr nicht
        estimate = self.peak + min(now - self.peak_time, self.MAX_EXTRAPOLATION)

        if self.time is None:
            predicted = estimate
        elif not running:
            predicted = self.value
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
        self.output.setBufferSize(int(OUTPUT_BUFFER_SECONDS * self.bytes_per_second))

        self.offset = 0.0
        self.state = "stopped"
        # Die Uhr zählt Sekunden Wiedergabe seit dem Start; in Dateizeit
        # umgerechnet wird mit dem Tempo (halbes Tempo: halb so schnell)
        self.clock = PlaybackClock()

    @property
    def speed(self):
        return self.stream.effects.speed

    def played_seconds(self):
        """
        Gespielte Sekunden laut QAudioOutput.

        Unter Windows und Linux zählt processedUSecs() die an den Treiber
        übergebenen Daten; was davon noch im Puffer liegt, ist nicht gespielt.
        Unter macOS zählt es die schon an das Gerät gelieferten Frames – der
        Puffer liegt davor und darf nicht abgezogen werden (sonst läuft die
        Linie bei großem Puffer bis zu OUTPUT_BUFFER_SECONDS hinterher und
        springt bei jedem Nachfüllen zurück).
        """

        processed = self.output.processedUSecs() / 1e6

        if PROCESSED_INCLUDES_BUFFER:
            buffered = max(0, self.output.bufferSize() - self.output.bytesFree())
            processed -= buffered / self.bytes_per_second

        return max(0.0, processed)

    def measured_position(self):
        """Position (Dateizeit) laut QAudioOutput, ohne Glättung."""

        return self.file_position(self.played_seconds())

    def file_position(self, played):
        """Position in der Datei nach played Sekunden Wiedergabe (auch im Loop)."""

        position = self.offset + played * self.speed

        if self.stream.loop is not None:
            start, end = (frame / self.stream.rate for frame in self.stream.loop)
            if position >= end:
                position = start + (position - end) % (end - start)

        return min(position, self.duration)

    def set_loop(self, segment):
        """
        Bereich (Start, Ende) in Sekunden lückenlos wiederholen, None = aus.
        Während der Wiedergabe möglich; liegen schon Daten von hinter dem
        Bereichsende im Puffer, setzt sie an derselben Stelle neu an.
        """

        position = self.position()

        if segment is None:
            restart = self.stream.wrapped
            self.stream.clear_loop()
        else:
            self.stream.set_loop(*segment)
            restart = (
                self.stream.wrapped
                or self.stream.at_end
                or self.stream.next_file_frame() > self.stream.end_frame()
            )

        if restart and self.state == "playing":
            self.seek(position)
            self.play()

    def position(self):

        if self.state == "stopped":
            return self.offset

        running = self.output.state() == QAudio.ActiveState
        played = self.clock.update(self.played_seconds(), time.monotonic(), running)
        return self.file_position(played)

    def seek(self, seconds):
        """Neue Position; eine laufende Wiedergabe hält an (danach play())."""

        self.output.stop()
        self.state = "stopped"

        self.offset = min(max(0.0, float(seconds)), self.duration)
        self.stream.seek_seconds(self.offset)
        self.clock.reset(0.0)

    def set_effects(self, effects):
        """
        Verstärkung, Bandpass, Tempo. Nur die Verstärkung wirkt sofort;
        sonst setzt eine laufende Wiedergabe an derselben Stelle neu an.
        """

        if effects.same_stream(self.stream.effects):
            self.stream.effects = effects
            return

        playing = self.state == "playing"
        position = self.position()

        self.output.stop()
        self.state = "stopped"
        self.stream.set_effects(effects)
        self.seek(position)

        if playing:
            self.play()

    def play(self):

        if self.state == "playing":
            return True

        self.clock.reset(0.0)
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
        self.effects = PlaybackEffects()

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

        if self.player is None or not self._playing:
            return

        try:
            self.player.set_loop(self._loop_segment())
        except Exception as e:
            self._error(repr(e))
            self.release()

    def _loop_segment(self):
        return (self.start_offset, self.end_offset) if self.loop else None

    def set_effects(self, effects):
        """Verstärkung, Bandpass und Tempo – auch während der Wiedergabe."""

        self.effects = effects

        if self.player is None:
            return

        try:
            self.player.set_effects(effects)
        except Exception as e:
            self._error(repr(e))
            self.release()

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

        player.set_effects(self.effects)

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

            self.player.set_loop(self._loop_segment())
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
                # Normalerweise wiederholt das Backend selbst ohne Lücke;
                # hierher kommt nur ein dafür zu kurzer Ausschnitt.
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
