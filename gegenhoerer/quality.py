# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Gewichteter Störabstand dB(ISO/ITU) und Qualitätsvorschlag A–E für xeno-canto.

Verfahren nach der Beschreibung von Ulf Elman (xeno-canto, Artikel 275,
„Weighted SNR as a quantitative guide tool in rating perceived recording
sound quality A-E“), hier eigenständig umgesetzt (kein Code des
Audacity-Plugins wSNR):

- Signal: Spitzenwert der nach ISO 226 (Kurve gleicher Lautstärke, 80 phon)
  gewichteten Aufnahme, minus 3 dB als Näherung für den Effektivwert.
- Rauschen: Effektivwert des leisesten 0,5-s-Abschnitts der nach
  ITU-R 468 gewichteten Aufnahme.
- Störabstand = Signal − Rauschen; A ≥ 50, B 35–50, C 20–35, D 5–20, E < 5 dB.

Grenzen (laut Autor): Das Verfahren erkennt den Ziellaut nicht, es nimmt die
lauteste Stelle. Knackser, Sirenen oder andere Arten verfälschen den Wert,
unter etwa 20 dB ist er unsicher. Er ist nur ein Vorschlag für die
Qualitätsangabe beim Hochladen, kein Maß für die Bestimmungssicherheit.
"""

import math
import wave

import numpy as np

from .spectrogram import pcm_to_float

__all__ = [
    "WSNR_GRADE_LIMITS",
    "WeightedSnrError",
    "iso226_weighting_db",
    "itu468_weighting_db",
    "weighted_snr",
    "wav_weighted_snr",
    "quality_from_snr",
]

# Untergrenzen der Qualitätsstufen in dB(ISO/ITU), Stand Artikel 275
WSNR_GRADE_LIMITS = (("A", 50.0), ("B", 35.0), ("C", 20.0), ("D", 5.0))

WSNR_NOISE_WINDOW = 0.5   # s, leisester Abschnitt für das Rauschen
WSNR_PEAK_TO_RMS = 3.0    # dB, Spitzenwert -> Effektivwert
WSNR_PHON = 80.0

# ISO 226:2003, Tabelle 1: Frequenz, alpha_f, L_U, T_f
_ISO226_F = np.array([
    20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500,
    630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000,
    10000, 12500,
])
_ISO226_AF = np.array([
    0.532, 0.506, 0.480, 0.455, 0.432, 0.409, 0.387, 0.367, 0.349, 0.330,
    0.315, 0.301, 0.288, 0.276, 0.267, 0.259, 0.253, 0.250, 0.246, 0.244,
    0.243, 0.243, 0.243, 0.242, 0.242, 0.245, 0.254, 0.271, 0.301,
])
_ISO226_LU = np.array([
    -31.6, -27.2, -23.0, -19.1, -15.9, -13.0, -10.3, -8.1, -6.2, -4.5,
    -3.1, -2.0, -1.1, -0.4, 0.0, 0.3, 0.5, 0.0, -2.7, -4.1,
    -1.0, 1.7, 2.5, 1.2, -2.1, -7.1, -11.2, -10.7, -3.1,
])
_ISO226_TF = np.array([
    78.5, 68.7, 59.5, 51.1, 44.0, 37.5, 31.5, 26.5, 22.1, 17.9,
    14.4, 11.4, 8.6, 6.2, 4.4, 3.0, 2.2, 2.4, 3.5, 1.7,
    -1.3, -4.2, -6.0, -5.4, -1.5, 6.0, 12.6, 13.9, 12.3,
])


class WeightedSnrError(Exception):
    """Störabstand nicht berechenbar (zu kurz, stumm, Datei unlesbar)."""


def _iso226_table(phon):
    """Gewichtung in dB an den Tabellenfrequenzen, 0 dB bei 1 kHz."""
    af = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (
        0.4 * 10 ** ((_ISO226_TF + _ISO226_LU) / 10 - 9)
    ) ** _ISO226_AF
    level = 10 / _ISO226_AF * np.log10(af) - _ISO226_LU + 94
    return phon - level


def iso226_weighting_db(frequencies, phon=WSNR_PHON):
    """
    Gehörgewichtung nach ISO 226 (umgekehrte Kurve gleicher Lautstärke).

    Zwischen den Tabellenfrequenzen logarithmisch interpoliert, unter 20 Hz
    und über 12,5 kHz mit der Steigung des letzten Abschnitts fortgesetzt
    (die Norm endet dort; für Vogelstimmen spielt das kaum eine Rolle).
    """

    weights = _iso226_table(phon)
    log_table = np.log10(_ISO226_F)
    log_f = np.log10(np.clip(np.asarray(frequencies, dtype=float), 1.0, None))

    result = np.interp(log_f, log_table, weights)

    high = log_f > log_table[-1]
    slope = (weights[-1] - weights[-2]) / (log_table[-1] - log_table[-2])
    result[high] = weights[-1] + slope * (log_f[high] - log_table[-1])

    low = log_f < log_table[0]
    slope = (weights[1] - weights[0]) / (log_table[1] - log_table[0])
    result[low] = weights[0] + slope * (log_f[low] - log_table[0])

    return result


def itu468_weighting_db(frequencies):
    """Geräuschbewertung nach ITU-R BS.468-4 (+12,2 dB bei 6,3 kHz, 0 dB bei 1 kHz)."""

    f = np.asarray(frequencies, dtype=float)
    h1 = (
        -4.737338981378384e-24 * f ** 6
        + 2.043828333606125e-15 * f ** 4
        - 1.363894795463638e-07 * f ** 2
        + 1
    )
    h2 = (
        1.306612257412824e-19 * f ** 5
        - 2.118150887518656e-11 * f ** 3
        + 5.559488023498642e-04 * f
    )
    response = 1.246332637532143e-04 * f / np.sqrt(h1 ** 2 + h2 ** 2)

    with np.errstate(divide="ignore"):
        return 18.2 + 20 * np.log10(response)


def _apply_weighting(samples, rate, weighting):
    count = len(samples)
    spectrum = np.fft.rfft(samples)
    gain = 10 ** (weighting(np.fft.rfftfreq(count, 1.0 / rate)) / 20)
    gain[0] = 0.0
    return np.fft.irfft(spectrum * gain, count)


def weighted_snr(samples, rate, signal_range=None, noise_window=WSNR_NOISE_WINDOW):
    """
    Störabstand in dB(ISO/ITU) einer Aufnahme (Mono, float).

    signal_range: (Start, Ende) in Sekunden, in dem der Spitzenwert gesucht
    wird, z. B. das Segment einer Erkennung. Das Rauschen wird immer in der
    ganzen übergebenen Aufnahme gesucht – je länger, desto verlässlicher.
    """

    samples = np.asarray(samples, dtype=float)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)

    window = int(round(noise_window * rate))
    if window < 1 or len(samples) < window:
        raise WeightedSnrError(
            f"Aufnahme kürzer als {noise_window:g} s, Störabstand nicht berechenbar."
        )

    signal = _apply_weighting(samples, rate, iso226_weighting_db)
    noise = _apply_weighting(samples, rate, itu468_weighting_db)

    first, last = 0, len(samples)
    if signal_range is not None:
        first = min(max(0, int(signal_range[0] * rate)), len(samples))
        last = min(max(first, int(math.ceil(signal_range[1] * rate))), len(samples))
    if last <= first:
        raise WeightedSnrError("Signalbereich liegt außerhalb der Aufnahme.")

    peak = float(np.max(np.abs(signal[first:last])))

    # Gleitender Effektivwert, Schrittweite ¼ Fenster
    energy = np.concatenate([[0.0], np.cumsum(noise ** 2)])
    starts = np.arange(0, len(noise) - window + 1, max(1, window // 4))
    rms = np.sqrt(np.maximum(energy[starts + window] - energy[starts], 0.0) / window)
    # Digitale Stille (z. B. eingefügte Pausen, Ein-/Ausblenden auf 0)
    # zählt nicht als Rauschen.
    rms = rms[rms > 1e-9]

    if peak <= 0 or len(rms) == 0:
        raise WeightedSnrError("Aufnahme ist stumm, Störabstand nicht berechenbar.")

    return 20 * math.log10(peak) - WSNR_PEAK_TO_RMS - 20 * math.log10(float(rms.min()))


def wav_weighted_snr(filename, start=None, end=None):
    """
    Störabstand einer Erkennung in einer PCM-WAV-Datei: Spitzenwert im
    Bereich start … end, Rauschen aus der ganzen Datei.
    """

    try:
        with wave.open(filename, "rb") as wav:
            rate = wav.getframerate()
            data = wav.readframes(wav.getnframes())
            samples = pcm_to_float(data, wav.getsampwidth(), wav.getnchannels())
    except (OSError, EOFError, wave.Error) as e:
        raise WeightedSnrError(f"WAV-Datei nicht lesbar ({e}).") from e

    signal_range = None
    if start is not None and end is not None:
        signal_range = (start, end)

    return weighted_snr(samples, rate, signal_range)


def quality_from_snr(snr):
    """Vorgeschlagene xeno-canto-Qualität A–E zum Störabstand."""

    for grade, limit in WSNR_GRADE_LIMITS:
        if snr >= limit:
            return grade
    return "E"
