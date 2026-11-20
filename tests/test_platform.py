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
