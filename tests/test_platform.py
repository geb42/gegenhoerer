# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Plattformunabhängige Teile: Wiedergabe-Datenstrom, Pfade, Backend-Auswahl."""

import wave

import numpy as np
import pytest

from conftest import patch_everywhere


def write_wav(path, samples, rate, channels=1):
    """Schreibt float-Samples (-1 … 1, Frames × Kanäle) als 16-Bit-WAV."""

    pcm = np.clip(np.round(np.asarray(samples) * 32767), -32768, 32767).astype("<i2")

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())


def read_stream(stream, max_size=1 << 20):
    data = b""
    while True:
        chunk = stream.readData(max_size)
        if not chunk:
            return np.frombuffer(data, dtype="<i2")
        data += chunk


def test_wav_stream_same_rate_from_position(bp, tmp_path):
    path = tmp_path / "rampe.wav"
    ramp = np.arange(1000) / 1000.0
    write_wav(path, ramp, 1000)

    stream = bp.WavStream(str(path), 1000, 1)
    stream.seek_seconds(0.25)
    pcm = read_stream(stream)
    stream.close()

    assert len(pcm) == 750
    assert pcm[0] == round(0.25 * 32767)
    assert stream.at_end


def test_wav_stream_resamples_and_converts_channels(bp, tmp_path):
    path = tmp_path / "stereo.wav"
    frames = np.stack([np.full(960, 0.5), np.full(960, -0.25)], axis=1)
    write_wav(path, frames.ravel(), 96000, channels=2)

    # 96 kHz stereo -> 48 kHz mono: halbe Länge, Mittelwert der Kanäle
    stream = bp.WavStream(str(path), 48000, 1)
    pcm = read_stream(stream, max_size=200)
    stream.close()

    assert len(pcm) == 480
    assert np.all(pcm == round(0.125 * 32767))

    # Mono -> Stereo: beide Kanäle gleich
    path = tmp_path / "mono.wav"
    write_wav(path, np.full(100, 0.5), 8000)
    stream = bp.WavStream(str(path), 8000, 2)
    pcm = read_stream(stream).reshape(-1, 2)
    stream.close()

    assert pcm.shape == (100, 2)
    assert np.all(pcm[:, 0] == pcm[:, 1])


def test_wav_stream_24_bit(bp, tmp_path):
    path = tmp_path / "24bit.wav"
    value = int(0.5 * 8388607)
    raw = value.to_bytes(3, "little", signed=True) * 10

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(3)
        wav.setframerate(48000)
        wav.writeframes(raw)

    stream = bp.WavStream(str(path), 48000, 1)
    pcm = read_stream(stream)
    stream.close()

    assert len(pcm) == 10
    assert abs(int(pcm[0]) - 16383) <= 1


def test_audio_error_without_device(bp, monkeypatch, tmp_path):
    """Ohne Audiogerät/QtMultimedia startet die Wiedergabe nicht, mit Meldung."""

    path = tmp_path / "stille.wav"
    write_wav(path, np.zeros(100), 8000)

    patch_everywhere(monkeypatch, "QAudioOutput", None)
    patch_everywhere(monkeypatch, "QT_MULTIMEDIA_ERROR", "libpulse fehlt")

    with pytest.raises(bp.AudioError, match="QtMultimedia"):
        bp.create_audio_backend(str(path))


def test_segment_player_reports_errors(bp, qapp, monkeypatch, tmp_path):
    path = tmp_path / "stille.wav"
    write_wav(path, np.zeros(100), 8000)

    def failing_backend(_filename):
        raise bp.AudioError("kein Audioausgabegerät")

    patch_everywhere(monkeypatch, "create_audio_backend", failing_backend)

    audio = bp.SegmentAudioPlayer()
    errors = []
    audio.errorOccurred.connect(errors.append)

    audio.play_segment(str(path), 0, 0.01)

    assert not audio.is_playing()
    assert errors == ["kein Audioausgabegerät"]


@pytest.mark.parametrize(
    "path",
    [
        r"D:\Eulen\MOTTE1\20260227\24E1440163FA459B_20260227_190100.WAV",
        "/Users/x/Eulen/MOTTE1/20260227/24E1440163FA459B_20260227_190100.WAV",
        "/home/x/Eulen/MOTTE1/20260227/24E1440163FA459B_20260227_190100.WAV",
    ],
)
def test_paths_of_all_platforms(bp, path):
    """CSV-Pfade von Windows, macOS und Linux werden auf jedem System verstanden."""

    assert bp.recorder_name(path) == "MOTTE1"
    assert bp.extract_audiomoth_datetime(path).strftime("%Y%m%d_%H%M%S") == "20260227_190100"


def test_playback_clock_runs_smoothly(bp):
    """Messwerte in 200-ms-Sprüngen -> Position in kleinen, gleichmäßigen Schritten."""

    clock = bp.PlaybackClock(10.0)
    values = []

    for tick in range(100):
        now = tick * 0.03
        measured = 10.0 + 0.2 * int(now / 0.2)  # springt alle 200 ms
        values.append(clock.update(measured, now))

    steps = np.diff(values)

    assert np.all(steps >= 0)
    assert steps.max() < 0.08
    assert abs(values[-1] - (10.0 + 99 * 0.03)) < 0.25


def test_playback_clock_waits_and_stops_with_output(bp):
    clock = bp.PlaybackClock(5.0)

    # Puffer wird noch gefüllt: Uhr bleibt am Start
    assert clock.update(5.0, 0.0) == 5.0
    assert clock.update(5.0, 0.5) == 5.0

    # Ausgabe stockt: höchstens MAX_EXTRAPOLATION über die letzte Messung
    clock.update(5.2, 0.6)
    for tick in range(1, 40):
        value = clock.update(5.2, 0.6 + tick * 0.03)

    assert value <= 5.2 + bp.PlaybackClock.MAX_EXTRAPOLATION + 1e-9


def test_playback_clock_ignores_buffer_refill_jumps(bp):
    """
    Messwert springt beim Nachfüllen eines großen Puffers um 0,34 s zurück
    -> die Linie läuft trotzdem gleichmäßig weiter, ohne anzuhalten.
    """

    clock = bp.PlaybackClock(0.0)
    values = []

    for tick in range(1, 200):
        now = tick * 0.03
        measured = now - 0.34 * ((now % 0.34) < 0.03)  # Rücksprung je Nachfüllen
        values.append(clock.update(measured, now))

    steps = np.diff(values[10:])

    assert np.all(steps > 0.015)
    assert steps.max() < 0.05
    assert abs(values[-1] - 199 * 0.03) < 0.15


def test_playback_clock_holds_while_output_not_running(bp):
    clock = bp.PlaybackClock(0.0)

    for tick in range(1, 20):
        value = clock.update(tick * 0.03, tick * 0.03)

    for tick in range(20, 40):
        assert clock.update(19 * 0.03, tick * 0.03, running=False) == value


class FakeOutput:
    def __init__(self, processed, buffer_size, free):
        self.values = (processed, buffer_size, free)

    def processedUSecs(self):
        return self.values[0]

    def bufferSize(self):
        return self.values[1]

    def bytesFree(self):
        return self.values[2]


@pytest.mark.parametrize("includes_buffer, expected", [(True, 1.0), (False, 3.0)])
def test_played_seconds_buffer_per_platform(bp, monkeypatch, includes_buffer, expected):
    """macOS zählt processedUSecs erst beim Abspielen: Puffer nicht abziehen."""

    from gegenhoerer import audio

    monkeypatch.setattr(audio, "PROCESSED_INCLUDES_BUFFER", includes_buffer)

    backend = audio.QtAudioBackend.__new__(audio.QtAudioBackend)
    backend.bytes_per_second = 1000
    backend.output = FakeOutput(3_000_000, 2500, 500)  # 2 s im Puffer

    assert backend.played_seconds() == pytest.approx(expected)


# Abhören: Verstärkung, Bandpass, Tempo im Datenstrom
# ------------------------------------------------------------

def spectrum_level(samples, frequency, rate):
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    freqs = np.fft.rfftfreq(len(samples), 1 / rate)
    return spectrum[np.argmin(np.abs(freqs - frequency))]


def two_tones(tmp_path, rate=48000, seconds=1.0):
    t = np.arange(int(rate * seconds)) / rate
    low = 0.3 * np.sin(2 * np.pi * 100 * t)
    high = 0.3 * np.sin(2 * np.pi * 2000 * t)
    path = tmp_path / "zwei_toene.wav"
    write_wav(path, low + high, rate)
    return path, high


def stream_with(bp, path, effects, rate=48000, start=0.0):
    stream = bp.WavStream(str(path), rate, 1)
    stream.set_effects(effects)
    stream.seek_seconds(start)
    pcm = read_stream(stream, max_size=8192) / 32767.0
    stream.close()
    return pcm


def test_wav_stream_highpass_keeps_timing(bp, tmp_path):
    path, high = two_tones(tmp_path)

    plain = stream_with(bp, path, bp.PlaybackEffects())
    filtered = stream_with(bp, path, bp.PlaybackEffects(low_hz=300))

    # 100 Hz weg, 2 kHz bleibt
    assert spectrum_level(filtered, 100, 48000) < 0.01 * spectrum_level(plain, 100, 48000)
    assert spectrum_level(filtered, 2000, 48000) > 0.8 * spectrum_level(plain, 2000, 48000)

    # Die Filterverzögerung ist ausgeglichen: zeitgleich mit dem Original
    window = slice(10000, 20000)
    assert np.corrcoef(filtered[window], high[window])[0, 1] > 0.99


def test_wav_stream_half_speed(bp, tmp_path):
    path, _high = two_tones(tmp_path)

    # Halbes Tempo: doppelt so lang, Tonhöhe halb (100 Hz -> 50 Hz)
    slow = stream_with(bp, path, bp.PlaybackEffects(speed=0.5))

    assert abs(len(slow) - 2 * 48000) <= 2
    assert spectrum_level(slow, 50, 48000) > 100 * spectrum_level(slow, 100, 48000)
    assert spectrum_level(slow, 1000, 48000) > 100 * spectrum_level(slow, 2000, 48000)

    # Ab einer Position: Dateizeit 0,5 s -> noch 1 s Wiedergabe
    rest = stream_with(bp, path, bp.PlaybackEffects(speed=0.5), start=0.5)
    assert abs(len(rest) - 48000) <= 2


def test_wav_stream_gain_is_limited(bp, tmp_path):
    path = tmp_path / "leise.wav"
    write_wav(path, np.full(1000, 0.01), 8000)

    louder = stream_with(bp, path, bp.PlaybackEffects(gain_db=20), rate=8000)
    assert louder[0] == pytest.approx(0.1, abs=0.001)

    path = tmp_path / "laut.wav"
    write_wav(path, np.full(1000, 0.5), 8000)

    # 0,5 · 2 = 1,0 läge an der Grenze: sanft auf 0,8 + 0,2 · tanh(1) begrenzt
    limited = stream_with(bp, path, bp.PlaybackEffects(gain_db=20 * np.log10(2)), rate=8000)
    assert limited.max() == pytest.approx(0.8 + 0.2 * np.tanh(1.0), abs=0.001)


def test_segment_player_passes_effects(bp, qapp, monkeypatch, tmp_path):
    from conftest import SilentAudioPlayer

    path = tmp_path / "stille.wav"
    write_wav(path, np.zeros(8000), 8000)
    patch_everywhere(monkeypatch, "create_audio_backend", SilentAudioPlayer)

    audio = bp.SegmentAudioPlayer()
    effects = bp.PlaybackEffects(gain_db=6, speed=0.5)
    audio.set_effects(effects)
    audio.play_segment(str(path), 0, 0.5)

    assert audio.player.effects == effects

    slower = bp.PlaybackEffects(speed=0.25)
    audio.set_effects(slower)
    assert audio.player.effects == slower
    audio.release()


# Loop ohne Lücke im Datenstrom
# ------------------------------------------------------------

def looped_stream(bp, path, seconds, rate=8000, start=0.25, end=0.75, seek=None, **effects):
    stream = bp.WavStream(str(path), rate, 1)
    stream.set_effects(bp.PlaybackEffects(**effects))
    assert stream.set_loop(start, end)
    stream.seek_seconds(start if seek is None else seek)
    data = b""
    while len(data) < 2 * rate * seconds:
        chunk = stream.readData(1000)
        # Im Loop ist jeder Lesevorgang voll, der Strom endet nie
        # (nur das Einschwingen des Filters kürzt den ersten)
        assert len(chunk) == 1000 or (not data and stream.filter is not None)
        data += chunk
    assert not stream.at_end
    stream.close()
    return np.frombuffer(data, dtype="<i2") / 32767.0


@pytest.mark.parametrize("file_rate, speed", [(8000, 1.0), (16000, 1.0), (8000, 0.5)])
def test_wav_stream_loops_without_gap(bp, tmp_path, file_rate, speed):
    path = tmp_path / "rampe.wav"
    write_wav(path, np.arange(file_rate) / file_rate, file_rate)

    pcm = looped_stream(bp, path, 3, seek=0.5, speed=speed)

    # Erster Durchgang ab 0,5 s, danach immer 0,25 … 0,75 s
    t = np.arange(len(pcm)) / 8000 * speed + 0.25
    expected = 0.25 + t % 0.5
    seam = np.minimum(t % 0.5, 0.5 - t % 0.5) < 0.006
    assert np.abs(pcm - expected)[~seam].max() < 0.002

    # An der Naht wird nur wenige Millisekunden ausgeblendet
    quiet = np.flatnonzero(pcm < 0.02)
    assert len(quiet) and np.all(seam[quiet])


def test_wav_stream_loop_with_filter(bp, tmp_path):
    path, _high = two_tones(tmp_path, rate=8000)

    pcm = looped_stream(bp, path, 3, low_hz=300)

    # Pegel bleibt über alle Durchgänge gleich, 2 kHz bleibt, 100 Hz ist weg
    blocks = pcm[800: 800 + 400 * 50].reshape(-1, 400)
    levels = np.sqrt((blocks ** 2).mean(axis=1))
    assert levels.min() > 0.8 * levels.max()


def test_wav_stream_short_range_is_not_looped(bp, tmp_path):
    path = tmp_path / "stille.wav"
    write_wav(path, np.zeros(8000), 8000)
    stream = bp.WavStream(str(path), 8000, 1)
    assert not stream.set_loop(0.5, 0.51)
    assert stream.loop is None
    stream.close()


class LoopOutput:
    """Audioausgabe, die nur Starts zählt."""

    def __init__(self):
        from PyQt5.QtMultimedia import QAudio
        self.audio = QAudio
        self.starts = 0
        self.seconds = 0.0

    def start(self, _stream):
        self.starts += 1
        self.seconds = 0.0

    def stop(self):
        pass

    def error(self):
        return self.audio.NoError

    def state(self):
        return self.audio.ActiveState


def test_backend_loop_position_and_toggle(bp, monkeypatch, tmp_path):
    from gegenhoerer import audio

    path = tmp_path / "stille.wav"
    write_wav(path, np.zeros(80000), 8000)

    backend = audio.QtAudioBackend.__new__(audio.QtAudioBackend)
    backend.stream = bp.WavStream(str(path), 8000, 1)
    backend.output = LoopOutput()
    backend.duration, backend.offset, backend.state = 10.0, 0.0, "stopped"
    backend.clock = bp.PlaybackClock()
    monkeypatch.setattr(backend, "played_seconds", lambda: backend.output.seconds)

    backend.set_loop((2.0, 5.0))
    backend.seek(4.0)
    backend.play()

    for played, expected in ((0.5, 4.5), (1.5, 2.5), (3.5, 4.5), (4.5, 2.5)):
        assert backend.file_position(played) == pytest.approx(expected)
    assert backend.output.starts == 1

    # Aus, bevor der Puffer die Naht erreicht: läuft ohne Neustart weiter
    backend.set_loop(None)
    assert backend.output.starts == 1

    # Wieder an, aber schon über das Ende hinaus gepuffert: neu ansetzen
    for _ in range(2):
        backend.stream.readData(20000)
    backend.set_loop((2.0, 5.0))
    assert backend.output.starts == 2
    assert backend.offset == pytest.approx(4.0)

    # Aus nach dem Umlauf: der gepufferte Anfang darf nicht mehr kommen
    backend.stream.readData(20000)
    assert backend.stream.wrapped
    backend.set_loop(None)
    assert backend.output.starts == 3
    backend.stream.close()
