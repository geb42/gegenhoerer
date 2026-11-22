"""Spektrogramm-Widget unter der Tabelle, mit Referenzruf daneben."""

import os
import wave

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib import patheffects
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgba
from matplotlib.transforms import Affine2D
from PyQt5.QtCore import QTimer, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QMenu, QVBoxLayout, QWidget

from .csv_import import recorder_name
from .helpers import safe_folder_name
from .reference import (
    DRAG_THRESHOLD_PIXELS,
    REFERENCE_COLOR,
    REFERENCE_EXCERPT_SECONDS,
    REFERENCE_MIN_FREQUENCY,
    REFERENCE_OVERLAY_ALPHA,
    best_alignment,
    box_smooth,
    call_traces,
    frame_range,
    license_label,
    noise_excess,
    resample_to_grid,
)
from .spectrogram import (
    GermanScalarFormatter,
    PLAYBACK_LINE_COLOR,
    SPECTROGRAM_CMAP,
    SPECTROGRAM_CONTEXT_SECONDS,
    SPECTROGRAM_DEFAULT_DENOISE,
    SPECTROGRAM_DEFAULT_MAX_FREQUENCY,
    SpectrogramData,
    TEXT_COLOR,
    TEXT_SECONDARY_COLOR,
    build_export_figure,
    color_limits,
    compute_spectrogram,
    de_number,
    draw_spectrogram,
    fft_size,
    new_figure,
    read_wav_excerpt,
    save_figure_png,
    subtract_noise_floor,
)


class SpectrogramWidget(QWidget):
    """
    Spektrogramm des aktuellen Ausschnitts: das BirdNET-Segment plus etwas
    Kontext davor und danach.

    Optional rechts daneben ein Referenzruf von xeno-canto im selben Maßstab
    (gleiche kHz- und Sekundenskala) und dessen Verlauf als verschiebbares
    Overlay über dem Spektrogramm.

    Die Abspiellinien werden per Blitting gezeichnet (Hintergrund einmal
    zwischenspeichern, dann nur die Linien darüberlegen), damit nicht bei
    jedem Timer-Tick das ganze Bild neu gerendert werden muss.

    Maus: Klick sendet seekRequested bzw. referenceSeekRequested (Sekunde in
    der jeweiligen Datei); Ziehen verschiebt das Overlay bzw. den
    Referenzausschnitt.

    header_provider liefert beim PNG-Export die Kopfzeile
    ({"species", "details", "time"}); sie wird erst beim Speichern abgefragt,
    damit eine inzwischen gesetzte Prüfung mit drin steht.
    """

    seekRequested = pyqtSignal(float)
    referenceSeekRequested = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.filename = None
        self.view_start = 0.0
        self.view_end = 0.0
        # Kontext links/rechts vom Segment (wächst mit Vor-/Nachlauf)
        self.context_before = SPECTROGRAM_CONTEXT_SECONDS
        self.context_after = SPECTROGRAM_CONTEXT_SECONDS
        self.max_frequency = SPECTROGRAM_DEFAULT_MAX_FREQUENCY
        self.denoise = SPECTROGRAM_DEFAULT_DENOISE
        self.header_provider = None
        self.source_label = "BirdNET"   # bzw. "BTO" – für Beschriftungen
        self.data = None          # SpectrogramData des gezeichneten Ausschnitts

        # Referenzruf
        self.reference_enabled = False
        self.overlay_enabled = True
        self.reference = None           # ReferenceData oder None
        self.reference_message = ""     # Hinweis, solange keine Referenz da ist
        self.reference_view_start = 0.0
        self.overlay_offset = None      # Dateizeit des Referenzbeginns; None = automatisch
        self._overlay_shift = Affine2D()
        self._overlay_drawn = False

        self._request = None      # (Datei, Start, Ende, Titel, Artname)
        self._dirty = False       # Anfrage noch nicht gezeichnet
        self._background = None   # Bild ohne Abspiellinien
        self._press = None        # gedrückte Maustaste (Klick oder Ziehen)
        self.ax = None
        self.ax_reference = None
        self.position_line = None
        self.reference_line = None

        self.figure = new_figure(figsize=(8, 2.5))
        self.canvas = FigureCanvas(self.figure)

        # Fokus bleibt bei der Tabelle, damit die Pfeiltasten weiter funktionieren
        self.canvas.setFocusPolicy(Qt.NoFocus)
        self.canvas.setMinimumHeight(160)
        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)
        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self._update_tooltip()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas)

        # Beim schnellen Blättern mit den Pfeiltasten nur die letzte Zeile rechnen
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(60)
        self._render_timer.timeout.connect(self._render)

        self._render()

    # --------------------------------------------------------
    # Öffentliche Methoden
    # --------------------------------------------------------

    def show_segment(self, filename, start, end, title="", name=""):
        self._request = (filename, float(start), float(end), title, name)
        # Neues Segment: Overlay wieder automatisch ausrichten
        self.overlay_offset = None
        self._invalidate()

    def clear(self):
        self._request = None
        self._invalidate()

    def set_max_frequency(self, frequency):
        self.max_frequency = frequency or 0
        self._invalidate()

    def set_context(self, before, after):
        """Mindestkontext links/rechts vom Segment (Vor- und Nachlauf)."""
        before = max(SPECTROGRAM_CONTEXT_SECONDS, float(before))
        after = max(SPECTROGRAM_CONTEXT_SECONDS, float(after))
        if (before, after) != (self.context_before, self.context_after):
            self.context_before, self.context_after = before, after
            self._invalidate()

    def set_denoise(self, enabled):
        """Rauschteppich je Frequenz abziehen (Spektrogramm und Referenz)."""
        self.denoise = bool(enabled)
        self._invalidate()

    def set_reference_enabled(self, enabled):
        self.reference_enabled = bool(enabled)
        self._update_tooltip()
        self._invalidate()

    def set_overlay_enabled(self, enabled):
        self.overlay_enabled = bool(enabled)
        self._invalidate()

    def set_reference(self, reference, message=""):
        """Referenz (ReferenceData) anzeigen oder mit None einen Hinweis zeigen."""

        if reference is not None and (
            self.reference is None or self.reference.wav != reference.wav
        ):
            # Neue Aufnahme: an der lautesten Stelle beginnen
            self.reference_view_start = reference.best_start
            self.overlay_offset = None

        self.reference = reference
        self.reference_message = message
        self._invalidate()

    def reference_window_length(self):
        if self.reference is None:
            return REFERENCE_EXCERPT_SECONDS
        return min(REFERENCE_EXCERPT_SECONDS, self.reference.duration)

    def reference_window(self):
        """Gezeigter Referenzausschnitt (Start, Ende) in Sekunden der Aufnahme."""
        start = self.reference_view_start
        return start, start + self.reference_window_length()

    def is_ready(self):
        """Bild ist gezeichnet und passt zur letzten Anfrage."""
        return self.position_line is not None and not self._dirty

    def has_reference(self):
        """Referenz ist geladen und zu sehen."""
        return self.is_ready() and self.reference_line is not None

    def set_playback_position(self, seconds):
        """Abspiellinie setzen (Sekunden in der Datei) oder mit None ausblenden."""
        self._set_line(self.position_line, seconds, self.view_start, self.view_end)

    def set_reference_position(self, seconds):
        """Abspiellinie im Referenzfeld (Sekunden in der Referenzaufnahme)."""
        self._set_line(self.reference_line, seconds, *self.reference_window())

    # --------------------------------------------------------
    # Zeichnen
    # --------------------------------------------------------

    def _update_tooltip(self):

        text = "Klicken, um ab dieser Stelle abzuspielen"

        if self.reference_enabled:
            text += (
                "\nZiehen im Spektrogramm verschiebt das Referenz-Overlay,"
                "\nZiehen in der Referenz wählt einen anderen Ausschnitt."
            )

        self.canvas.setToolTip(text)

    def _set_line(self, line, seconds, low, high):

        if line is None or self._background is None or not self.isVisible():
            return

        visible = seconds is not None and low <= seconds <= high

        if not visible and not line.get_visible():
            return

        line.set_visible(visible)

        if visible:
            line.set_xdata([seconds, seconds])

        self._blit()

    def _animated_lines(self):
        return [line for line in (self.position_line, self.reference_line) if line is not None]

    def _blit(self):

        # Ganze Abbildung wiederherstellen: Das Linienende ragt um einen Pixel
        # über die Achsenfläche hinaus und hinterließe sonst eine Spur.
        self.canvas.restore_region(self._background)

        for line in self._animated_lines():
            if line.get_visible():
                line.axes.draw_artist(line)

        self.canvas.blit(self.figure.bbox)

    def _invalidate(self):

        # Alte Abspiellinien weg, bis das neue Bild steht
        self.set_playback_position(None)
        self.set_reference_position(None)
        self._background = None
        self._press = None
        self._dirty = True

        if self.isVisible():
            self._render_timer.start()

    def showEvent(self, event):
        super().showEvent(event)

        if self._dirty:
            self._render_timer.start()

    def _on_draw(self, _event):

        lines = self._animated_lines()

        if not lines:
            return

        self._background = self.canvas.copy_from_bbox(self.figure.bbox)

        for line in lines:
            if line.get_visible():
                line.axes.draw_artist(line)

    def _show_message(self, text, ax=None):
        ax = ax or self.ax
        ax.set_axis_off()
        ax.text(
            0.5, 0.5, text,
            ha="center", va="center", transform=ax.transAxes,
            color=TEXT_SECONDARY_COLOR, fontsize=10 if ax is self.ax else 9,
            wrap=True,
        )
        self.canvas.draw_idle()

    def _render(self):

        self._render_timer.stop()
        self._dirty = False
        self._background = None
        self._press = None
        self.position_line = None
        self.reference_line = None
        self.ax_reference = None
        self._overlay_drawn = False
        self.data = None

        self.figure.clear()
        self.ax = self.figure.add_subplot(111)

        if self._request is None:
            self.filename = None
            self._show_message("Zeile auswählen, um das Spektrogramm anzuzeigen.")
            return

        filename, start, end, title, _name = self._request
        self.filename = filename

        if not filename or not os.path.isfile(filename):
            self._show_message("WAV-Datei nicht gefunden – kein Spektrogramm.")
            return

        try:
            samples, rate, excerpt_start = read_wav_excerpt(
                filename,
                start - self.context_before,
                end + self.context_after,
            )
            result = compute_spectrogram(samples, rate, self.max_frequency)
        except wave.Error as e:
            # z. B. Float- oder komprimierte WAV-Dateien
            self._show_message(
                f"Spektrogramm nicht möglich ({e}).\n"
                "Unterstützt werden unkomprimierte PCM-WAV-Dateien wie die von AudioMoth."
            )
            return
        except (EOFError, OSError, ValueError) as e:
            self._show_message(f"Spektrogramm nicht möglich:\n{e}")
            return

        if result is None:
            self._show_message("Ausschnitt liegt außerhalb der WAV-Datei.")
            return

        db, frame_step, freqs = result

        if self.denoise:
            db = subtract_noise_floor(db)

        self.data = SpectrogramData(
            db=db,
            frame_step=frame_step,
            freqs=freqs,
            rate=rate,
            excerpt_start=excerpt_start,
            excerpt_end=excerpt_start + len(samples) / rate,
            start=start,
            end=end,
            top=min(self.max_frequency or rate / 2, rate / 2),
            denoised=self.denoise,
        )
        self.view_start, self.view_end = self.data.excerpt_start, self.data.excerpt_end

        if self.reference_enabled:
            # Breiten im Verhältnis der Dauer -> gleiche Sekunden pro Pixel
            self.figure.clear()
            self.ax, self.ax_reference = self.figure.subplots(
                1, 2,
                sharey=True,
                gridspec_kw={"width_ratios": [
                    self.view_end - self.view_start,
                    self.reference_window_length(),
                ]},
            )

        ax = self.ax
        draw_spectrogram(ax, self.data)

        heading = f"{self.source_label}-Segment {start:g}–{end:g} s"
        if title:
            heading = f"{title} · {heading}"

        ax.set_title(heading, loc="left", fontsize=9, color=TEXT_COLOR)

        self.position_line = ax.axvline(
            self.data.excerpt_start,
            color=PLAYBACK_LINE_COLOR,
            linewidth=2,
            solid_capstyle="butt",
            animated=True,
            visible=False,
        )

        if self.ax_reference is not None:
            self._draw_reference()

            if self.overlay_enabled and self.reference is not None:
                self._draw_overlay()

        self.canvas.draw_idle()

    def _reference_band(self):
        """Frequenzen der Referenz bis zur oberen Grenze des Spektrogramms."""
        return self.reference.freqs <= self.data.top

    def _draw_reference(self):

        ax = self.ax_reference
        reference = self.reference

        if reference is None:
            ax.set_axis_off()
            ax.text(
                0.5, 0.5, self.reference_message or "Keine Referenz.",
                ha="center", va="center", transform=ax.transAxes,
                color=TEXT_SECONDARY_COLOR, fontsize=9, wrap=True,
            )
            return

        band = self._reference_band()
        db = reference.db[:, band]
        freqs = reference.freqs[band]
        step = reference.frame_step

        if self.denoise:
            db = subtract_noise_floor(db, reference.floor[:, band])
        start, end = self.reference_window()

        # Farbskala am gezeigten Ausschnitt verankern (wie beim Spektrogramm)
        low, high = frame_range(step, start, end, len(db))
        vmin, vmax = color_limits(db[low:high] if high > low else db)
        bin_width = freqs[1] - freqs[0]

        ax.imshow(
            db.T,
            origin="lower",
            aspect="auto",
            cmap=SPECTROGRAM_CMAP,
            vmin=vmin,
            vmax=vmax,
            extent=(
                -step / 2,
                (len(db) - 0.5) * step,
                (freqs[0] - bin_width / 2) / 1000,
                (freqs[-1] + bin_width / 2) / 1000,
            ),
        )
        ax.set_xlim(start, end)

        candidate = reference.candidate
        details = [candidate.get("type"), candidate.get("cnt")]
        if candidate.get("q"):
            details.append(f"Qualität {candidate['q']}")

        ax.set_title(
            " · ".join([f"Referenz XC{candidate['id']}"] + [d for d in details if d]),
            loc="left", fontsize=9, color=REFERENCE_COLOR,
        )

        # Pflichtangaben der Lizenz direkt am Bild
        ax.set_xlabel(
            f"© {candidate.get('rec') or 'unbekannt'} · "
            f"{license_label(candidate.get('lic'))} · xeno-canto.org",
            fontsize=7, color=TEXT_SECONDARY_COLOR,
        )
        ax.tick_params(labelsize=8, colors=TEXT_SECONDARY_COLOR, labelleft=False)
        ax.xaxis.set_major_formatter(GermanScalarFormatter(useOffset=False))

        for spine in ax.spines.values():
            spine.set_color(REFERENCE_COLOR)

        self.reference_line = ax.axvline(
            start,
            color=PLAYBACK_LINE_COLOR,
            linewidth=2,
            solid_capstyle="butt",
            animated=True,
            visible=False,
        )

    def _draw_overlay(self):
        """
        Vom Rauschen bereinigter Verlauf des Referenzrufs (Frequenz über die
        Zeit, Grundton und Obertöne) als Linien über dem Spektrogramm. Lautere
        Linien sind dicker gezeichnet.
        """

        reference = self.reference
        band = self._reference_band()
        start, end = self.reference_window()
        low, high = frame_range(reference.frame_step, start, end, len(reference.db))

        if high - low < 3 or band.sum() < 3:
            return

        # Über die Zeit nur wenig glätten, sonst verschmieren schnelle Rufe
        db = reference.db[low:high][:, band]
        excess = box_smooth(
            np.maximum(subtract_noise_floor(db, reference.floor[:, band]), 0.0),
            frames=3, bins=3,
        )
        traces = call_traces(excess, reference.frame_step, reference.freqs[band])

        if not traces:
            return

        if self.overlay_offset is None:
            self.overlay_offset = self._auto_overlay_offset(low, high)

        # Verlauf in Referenzzeit (0 = Ausschnittbeginn) zeichnen und über eine
        # veränderliche Transformation verschieben -> Ziehen ohne Neuberechnung
        self._overlay_shift.clear().translate(self.overlay_offset, 0)
        transform = self._overlay_shift + self.ax.transData

        # Jede Linie als ein durchgehender Pfad: Teilstücke würden sich an den
        # Enden überlappen und die Transparenz dort wieder aufheben
        segments, strengths = [], []
        for frames, freqs, levels in traces:
            x = (low + frames) * reference.frame_step - start
            segments.append(np.column_stack([x, freqs / 1000]))
            strengths.append(float(np.median(levels)))

        strengths = np.asarray(strengths)
        span = max(float(strengths.max() - strengths.min()), 1e-9)
        widths = 0.9 + 1.9 * (strengths - strengths.min()) / span

        lines = LineCollection(
            segments,
            colors=[to_rgba(REFERENCE_COLOR, REFERENCE_OVERLAY_ALPHA)],
            linewidths=widths,
            capstyle="round",
            joinstyle="round",
            transform=transform,
            zorder=3,
        )
        # Dezenter heller Rand: bleibt auch über dunkelblauen Rufen sichtbar,
        # verdeckt das Spektrogramm darunter aber kaum
        lines.set_path_effects([
            patheffects.Stroke(linewidth=3.2, foreground="white", alpha=0.35),
            patheffects.Normal(),
        ])
        self.ax.add_collection(lines, autolim=False)

        self._overlay_drawn = True

    def _auto_overlay_offset(self, low, high):
        """
        Dateizeit, an der der Referenzausschnitt am besten zum Spektrogramm
        passt. Ohne Übereinstimmung beginnt er mit dem BirdNET-Segment.
        """

        data = self.data
        reference = self.reference

        band = data.freqs >= REFERENCE_MIN_FREQUENCY
        frames = max(1, int(round((high - low) * reference.frame_step / data.frame_step)))

        pattern = resample_to_grid(
            reference.excess[low:high], reference.frame_step, reference.freqs,
            data.frame_step, data.freqs, frames,
        )
        lag, score = best_alignment(noise_excess(data.db)[:, band], pattern[:, band])

        if score <= 0:
            return data.start

        first_frame_time = low * reference.frame_step - self.reference_view_start
        return data.excerpt_start + lag * data.frame_step - first_frame_time

    # --------------------------------------------------------
    # Maus: Klick = abspielen, Ziehen = verschieben
    # --------------------------------------------------------

    def _on_press(self, event):

        if event.button != 1 or not self.is_ready() or event.inaxes is None:
            return

        if event.inaxes is not self.ax and not (
            event.inaxes is self.ax_reference and self.reference_line is not None
        ):
            return

        self._press = {
            "axes": event.inaxes,
            "x": event.x,
            "xdata": event.xdata,
            "dragging": False,
            "offset": self.overlay_offset,
            "start": self.reference_view_start,
        }

    def _on_motion(self, event):

        press = self._press

        if press is None or event.x is None:
            return

        axes = press["axes"]
        dx = event.x - press["x"]

        if not press["dragging"]:

            if abs(dx) < DRAG_THRESHOLD_PIXELS:
                return

            # Ohne Overlay gibt es im Spektrogramm nichts zu verschieben
            if axes is self.ax and not self._overlay_drawn:
                return

            press["dragging"] = True

        low, high = axes.get_xlim()
        seconds_per_pixel = (high - low) / max(axes.bbox.width, 1.0)

        if axes is self.ax:
            self.overlay_offset = press["offset"] + dx * seconds_per_pixel
            self._overlay_shift.clear().translate(self.overlay_offset, 0)
        else:
            window = self.reference_window_length()
            start = press["start"] - dx * seconds_per_pixel
            start = min(max(start, 0.0), max(self.reference.duration - window, 0.0))
            self.reference_view_start = start
            axes.set_xlim(start, start + window)

        self.canvas.draw_idle()

    def _on_release(self, event):

        press = self._press
        self._press = None

        if press is None or event.button != 1:
            return

        if press["dragging"]:
            if press["axes"] is self.ax_reference:
                # Neuer Referenzausschnitt: Farbskala und Overlay neu berechnen
                self.overlay_offset = None
                self._invalidate()
            return

        if press["xdata"] is None or not self.is_ready():
            return

        if press["axes"] is self.ax:
            self.seekRequested.emit(float(press["xdata"]))
        elif press["axes"] is self.ax_reference:
            self.referenceSeekRequested.emit(float(press["xdata"]))

    def show_context_menu(self, position):

        menu = QMenu(self)
        save_action = menu.addAction("Als PNG speichern …")
        save_action.setEnabled(self.is_ready())

        align_action = open_action = None

        if self.reference_enabled:
            menu.addSeparator()
            align_action = menu.addAction("Overlay automatisch ausrichten")
            align_action.setEnabled(self._overlay_drawn)
            open_action = menu.addAction("Referenz auf xeno-canto öffnen")
            open_action.setEnabled(self.reference is not None)

        chosen = menu.exec_(self.canvas.mapToGlobal(position))

        if chosen is None:
            return

        if chosen == save_action:
            self.save_png()
        elif chosen == align_action:
            self.overlay_offset = None
            self._invalidate()
        elif chosen == open_action:
            QDesktopServices.openUrl(QUrl(self.reference.candidate["url"]))

    def export_footer(self):
        """Fußzeile: Datei, Gerät/Standort, Segment und Spektrogramm-Einstellungen."""

        data = self.data
        filename = self._request[0]
        nfft = fft_size(data.rate)

        source = f"Datei: {os.path.basename(filename)}"

        recorder = recorder_name(filename)
        if recorder:
            source += f" · Gerät/Standort: {recorder}"

        segment = (
            f"{self.source_label}-Segment {de_number(data.start)}–{de_number(data.end)} s "
            "zwischen den gestrichelten Linien, grau hinterlegt: Kontext"
        )

        technique = (
            f"Spektrogramm: Abtastrate {de_number(data.rate / 1000)} kHz, "
            f"FFT {nfft} Punkte ({de_number(1000 * nfft / data.rate, 0)} ms), "
            f"Hann-Fenster, 75 % Überlappung, "
            f"Frequenzauflösung {de_number(data.rate / nfft, 0)} Hz"
        )

        lines = [source, segment, technique]

        if data.denoised:
            lines.append(
                "Rauschen ausgeglichen: Pegel relativ zum Rauschteppich "
                "(Median je Frequenz im gezeigten Ausschnitt)"
            )

        return lines

    def save_png(self):
        """Bericht-Abbildung in fester Größe mit Kopf- und Fußzeile speichern."""

        filename, start, _end, _title, name = self._request
        stem = os.path.splitext(os.path.basename(filename))[0]
        label = safe_folder_name(name).replace(" ", "_") if name else "Spektrogramm"

        header = self.header_provider() if self.header_provider else {}
        figure = build_export_figure(self.data, header, self.export_footer())

        save_figure_png(
            self,
            figure,
            f"Spektrogramm_{label}_{stem}_{start:g}s.png",
            "Spektrogramm als PNG speichern",
            bbox_inches=None,
        )
