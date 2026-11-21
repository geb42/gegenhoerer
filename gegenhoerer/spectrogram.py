# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Spektrogramm: Berechnung, Darstellung und PNG-Export."""

import math
import wave
from collections import namedtuple

import numpy as np
from matplotlib import ticker
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from PyQt5.QtWidgets import QFileDialog, QMessageBox


# Spektrogramm: Sekunden Kontext links und rechts vom BirdNET-Segment
# (mindestens Vor- bzw. Nachlauf, damit die Abspiellinie immer im Bild ist)
SPECTROGRAM_CONTEXT_SECONDS = 1.0

# Auswahl für die obere Frequenzgrenze (0 = bis zur halben Abtastrate)
SPECTROGRAM_MAX_FREQUENCIES = [
    ("2 kHz", 2000),
    ("4 kHz", 4000),
    ("8 kHz", 8000),
    ("12 kHz", 12000),
    # Bereich, den BirdNET (48 kHz) auswertet; bei 96-kHz-Aufnahmen
    # (AudioMoth) zeigt „alles“ bis 48 kHz fast nur Rauschen
    ("24 kHz", 24000),
    ("alles", 0),
]
SPECTROGRAM_DEFAULT_MAX_FREQUENCY = 8000

# Rauschen ausgleichen: Rauschteppich je Frequenz abziehen (Standard: an).
# Gleichmäßiges Rauschen (Wind, Verkehr, Elektronik) wird dadurch überall
# gleich hell, auch wenn es im tiefen Bereich lauter ist als ein Eulenruf.
SPECTROGRAM_DEFAULT_DENOISE = True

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

def pcm_to_frames(data, sample_width, channels):
    """PCM-Rohdaten aus dem wave-Modul -> Array [Frames × Kanäle] (float32, -1 … 1)."""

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

    channels = max(1, int(channels))
    samples = samples[: len(samples) - len(samples) % channels]

    return samples.reshape(-1, channels) / scale


def pcm_to_float(data, sample_width, channels):
    """PCM-Rohdaten aus dem wave-Modul -> Mono-Array (float32, -1 … 1)."""

    frames = pcm_to_frames(data, sample_width, channels)

    return frames[:, 0] if frames.shape[1] == 1 else frames.mean(axis=1)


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


def noise_floor(db):
    """Rauschteppich: Median des Pegels je Frequenz über die Zeit [1 × Frequenzen]."""
    return np.median(db, axis=0, keepdims=True)


def subtract_noise_floor(db, floor=None):
    """
    Pegel relativ zum Rauschteppich derselben Frequenz (Rauschen ausgleichen).
    Ein Ruf hebt sich dann von gleichmäßigem Rauschen ab, auch wenn dieses in
    seinem Frequenzbereich lauter ist als anderswo – z. B. ein Waldkauz bei
    0,8 kHz über Verkehrsrauschen unter 2 kHz.
    """
    return db - (noise_floor(db) if floor is None else floor)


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
    "db frame_step freqs rate excerpt_start excerpt_end start end top denoised",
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
    # (Achsenbeschriftung plus 0,17 Zoll je Fußzeile; drei Zeilen = 0,95 Zoll)
    margin = 0.08
    left, right, top = 0.45, 0.12, 0.52
    bottom = 0.44 + 0.17 * len(footer_lines)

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
