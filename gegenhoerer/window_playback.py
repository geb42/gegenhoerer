# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Wiedergabe, Vor-/Nachlauf, Spektrogramm-Einstellungen, Datei anzeigen."""

import html
import os
from datetime import timedelta

import pandas as pd
from PyQt5.QtCore import QItemSelectionModel, Qt
from PyQt5.QtGui import QFont, QFontMetrics, QKeySequence
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSpinBox,
    QTableView,
)

from .audio import (
    FILTER_DEFAULT_LOW_HZ,
    FILTER_MAX_LOW_HZ,
    GAIN_MAX_DB,
    PLAYBACK_SPEEDS,
    PlaybackEffects,
)
from .constants import (
    PLAY_TEXT_IDLE,
    PLAY_TEXT_LOOP,
    PLAY_TEXT_PLAYING,
    POST_ROLL_SECONDS,
    PRE_ROLL_SECONDS,
    REFERENCE_PLAY_TEXT_IDLE,
    REFERENCE_PLAY_TEXT_PLAYING,
    ROLL_MAX_SECONDS,
    STOP_TEXT_IDLE,
    STOP_TEXT_STOPPED,
    TRANSPORT_BUTTON_STYLE,
    TRANSPORT_BUTTON_TEXTS,
)
from .csv_import import audiomoth_timezone, extract_audiomoth_datetime
from .flow_layout import flow_row, widget_group
from .location import SUN_COLUMN
from .review import review_status_text
from .spectrogram import (
    SPECTROGRAM_DEFAULT_DENOISE,
    SPECTROGRAM_DEFAULT_MAX_FREQUENCY,
    SPECTROGRAM_MAX_FREQUENCIES,
    de_number,
)
from .system import FILE_MANAGER_NAME, reveal_in_file_manager
from .wav_files import file_missing


class PlaybackMixin:
    """
    Wiedergabe, Vor-/Nachlauf, Spektrogramm-Einstellungen, Datei anzeigen.

    Teil von Gegenhoerer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    def build_audio_row(self, main_layout):
        """Zeile mit Abspielen/Stop, Vor-/Nachlauf und Spektrogramm-Einstellungen."""

        # Audio-Steuerung
        keys_hint = QLabel("A ← zurück   G → weiter   Leertaste ▶/■   R Referenz")
        keys_hint.setStyleSheet("color: gray;")
        keys_hint.setToolTip(
            "Linke Hand auf der Grundreihe:\n"
            "A  zurück · S  bestätigt · D  unsicher · F  falsch · G  weiter\n"
            "Leertaste oder Enter  abspielen/stoppen · ⌫  Prüfstatus entfernen\n"
            "R (über F)  Referenzruf abspielen/stoppen\n"
            "Pfeiltasten ↑ ↓ funktionieren weiterhin."
        )

        self.play_button = QPushButton()
        self.play_button.setObjectName("playButton")
        self.play_button.clicked.connect(self.play_current)

        self.stop_button = QPushButton()
        self.stop_button.setObjectName("stopButton")
        self.stop_button.clicked.connect(self.stop_all)

        # Breite fest an der längsten (fetten) Beschriftung ausrichten,
        # damit die Buttons beim Zustandswechsel nicht springen.
        bold_font = QFont(self.play_button.font())
        bold_font.setBold(True)
        metrics = QFontMetrics(bold_font)
        button_width = max(
            metrics.horizontalAdvance(text) for text in TRANSPORT_BUTTON_TEXTS
        ) + 40

        for button in (self.play_button, self.stop_button):
            button.setStyleSheet(TRANSPORT_BUTTON_STYLE)
            button.setMinimumWidth(button_width)

        # Leertaste / Enter: Wiedergabe der aktuellen Zeile starten bzw. stoppen.
        # Im Filterfeld bleibt die Leertaste normale Texteingabe; in den
        # Zellen-Editoren bestätigt Enter die Eingabe (siehe EditorDelegate).
        for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(self.toggle_playback)

        self.loop_checkbox = QCheckBox("Playback Loop")
        self.loop_checkbox.toggled.connect(self.loop_toggled)

        self.spectrogram_checkbox = QCheckBox("Spektrogramm")
        self.spectrogram_checkbox.toggled.connect(self.toggle_spectrogram)

        self.max_frequency_combo = QComboBox()
        self.max_frequency_combo.setToolTip("Obere Frequenzgrenze des Spektrogramms")
        for label, frequency in SPECTROGRAM_MAX_FREQUENCIES:
            self.max_frequency_combo.addItem(label, frequency)
        self.max_frequency_combo.currentIndexChanged.connect(self.max_frequency_changed)

        # Vor- und Nachlauf beim Abspielen einer Erkennung
        self.pre_roll_spin = self._roll_spin(
            "Sekunden, die vor dem erkannten Segment mit abgespielt werden"
        )
        self.post_roll_spin = self._roll_spin(
            "Sekunden, die nach dem erkannten Segment mit abgespielt werden"
        )

        self.denoise_checkbox = QCheckBox("Rauschen ausgleichen")
        self.denoise_checkbox.setToolTip(
            "Rauschteppich je Frequenz abziehen: Gleichmäßiges Rauschen (Wind,\n"
            "Verkehr) wird überall gleich hell, leise Rufe – z. B. Eulen im\n"
            "tiefen Bereich – heben sich deutlicher ab. Gilt auch für den\n"
            "PNG-Export und die Referenz."
        )

        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        for widget in (
            self.play_button,
            self.stop_button,
            self.loop_checkbox,
            self.spectrogram_checkbox,
            self.max_frequency_combo,
            self.denoise_checkbox,
        ):
            widget.setFocusPolicy(Qt.NoFocus)

        flow_row(
            main_layout,
            widget_group(self.play_button, self.stop_button, self.loop_checkbox),
            widget_group(
                QLabel("Vorlauf"), self.pre_roll_spin,
                QLabel("Nachlauf"), self.post_roll_spin,
            ),
            keys_hint,
            widget_group(
                self.spectrogram_checkbox, QLabel("bis"), self.max_frequency_combo,
                12, self.denoise_checkbox,
            ),
        )

    def build_listening_row(self, main_layout):
        """Zeile „Abhören“: Verstärkung, Bandpass und Tempo."""

        self.gain_spin = QSpinBox()
        self.gain_spin.setRange(0, GAIN_MAX_DB)
        self.gain_spin.setSingleStep(3)
        self.gain_spin.setPrefix("+")
        self.gain_spin.setSuffix(" dB")
        self.gain_spin.setToolTip(
            "Leise Rufe lauter abhören, z. B. weit entfernte Käuze.\n"
            "Laute Stellen werden sanft begrenzt statt zu übersteuern.\n"
            "Gilt auch für den Referenzruf; Spektrogramm und Export bleiben unverändert."
        )

        self.filter_checkbox = QCheckBox("Filter")
        self.filter_checkbox.setToolTip(
            "Beim Abhören nur den Frequenzbereich durchlassen, den das\n"
            "Spektrogramm zeigt: unten ab der eingestellten Grenze (gegen\n"
            "Wind und Verkehr), oben bis zur Grenze „bis …“ des Spektrogramms."
        )

        self.filter_low_spin = QSpinBox()
        self.filter_low_spin.setRange(0, FILTER_MAX_LOW_HZ)
        self.filter_low_spin.setSingleStep(50)
        self.filter_low_spin.setPrefix("ab ")
        self.filter_low_spin.setSuffix(" Hz")
        self.filter_low_spin.setToolTip(
            "Untere Grenze des Filters (Hochpass); 0 = nur obere Grenze.\n"
            "Für Eulen z. B. 300 Hz, der Waldkauz ruft um 0,8–1 kHz."
        )

        self.filter_high_label = QLabel("")
        self.filter_high_label.setStyleSheet("color: gray;")

        self.speed_combo = QComboBox()
        for label, speed in PLAYBACK_SPEEDS:
            self.speed_combo.addItem(label, speed)
        self.speed_combo.setToolTip(
            "Langsamer abspielen: schnelle Strophen und Triller werden\n"
            "leichter erkennbar. Die Tonhöhe sinkt mit (Zeitdehnung), bei\n"
            "96-kHz-Aufnahmen werden so auch Ultraschall-Anteile hörbar\n"
            "(¼×: 40 kHz → 10 kHz). Das Spektrogramm zeigt die Originalfrequenzen."
        )

        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        for widget in (self.filter_checkbox, self.speed_combo):
            widget.setFocusPolicy(Qt.NoFocus)
        for widget in (self.gain_spin, self.filter_low_spin):
            widget.setFocusPolicy(Qt.ClickFocus)

        flow_row(
            main_layout,
            widget_group(QLabel("Abhören:"), QLabel("Verstärkung"), self.gain_spin),
            widget_group(self.filter_checkbox, self.filter_low_spin, self.filter_high_label),
            widget_group(QLabel("Tempo"), self.speed_combo),
        )

    def playback_effects(self):
        """Einstellungen der Zeile „Abhören“ für die Wiedergabe."""

        filtered = self.filter_checkbox.isChecked()

        return PlaybackEffects(
            gain_db=float(self.gain_spin.value()),
            low_hz=float(self.filter_low_spin.value()) if filtered else 0.0,
            high_hz=float(self.max_frequency_combo.currentData() or 0) if filtered else 0.0,
            speed=float(self.speed_combo.currentData() or 1.0),
        )

    def effects_changed(self, _value=None):
        """Abhör-Einstellungen übernehmen (auch während der Wiedergabe) und speichern."""

        high = self.max_frequency_combo.currentData() or 0
        self.filter_high_label.setText(
            f"bis {high / 1000:g} kHz".replace(".", ",") if high else "bis Ende"
        )
        self.filter_low_spin.setEnabled(self.filter_checkbox.isChecked())
        self.filter_high_label.setEnabled(self.filter_checkbox.isChecked())

        effects = self.playback_effects()
        self.audio.set_effects(effects)
        self.reference_audio.set_effects(effects)

        self.settings.setValue("playback_gain_db", self.gain_spin.value())
        self.settings.setValue("playback_filter", self.filter_checkbox.isChecked())
        self.settings.setValue("playback_filter_low_hz", self.filter_low_spin.value())
        self.settings.setValue("playback_speed", self.speed_combo.currentData())

    def restore_listening_settings(self):
        """Gespeicherte Abhör-Einstellungen übernehmen."""

        self.gain_spin.setValue(self.settings.value("playback_gain_db", 0, type=int))
        self.filter_checkbox.setChecked(
            self.settings.value("playback_filter", False, type=bool)
        )
        self.filter_low_spin.setValue(
            self.settings.value("playback_filter_low_hz", FILTER_DEFAULT_LOW_HZ, type=int)
        )
        index = self.speed_combo.findData(
            self.settings.value("playback_speed", 1.0, type=float)
        )
        self.speed_combo.setCurrentIndex(max(index, 0))
        self._listening_ready = True
        self.effects_changed()

        self.gain_spin.valueChanged.connect(self.effects_changed)
        self.filter_checkbox.toggled.connect(self.effects_changed)
        self.filter_low_spin.valueChanged.connect(self.effects_changed)
        self.speed_combo.currentIndexChanged.connect(self.effects_changed)

    # --------------------------------------------------------
    # Wiedergabe
    # --------------------------------------------------------

    def play_proxy_row(self, proxy_row):

        proxy_index = self.proxy_model.index(proxy_row, 0)

        if not proxy_index.isValid():
            return

        source_index = self.proxy_model.mapToSource(proxy_index)

        if source_index.isValid():
            self.play_dataframe_row(source_index.row())

    def table_clicked(self, proxy_index):
        """
        Klick in eine Zeile spielt sie ab. Läuft sie schon, spielt sie
        ungestört weiter, egal in welche Spalte geklickt wird; neu starten
        geht über den Abspielen-Knopf. Läuft ihr Referenzruf, wechselt der
        Klick zur Erkennung – außer in einer bearbeitbaren Zelle (Korrigierte
        Art, Notiz): Dort gehört er zum Doppelklick, der den Editor öffnet.
        """

        row = self.proxy_model.mapToSource(proxy_index).row()

        if row == self.spectrogram_row and (
            self.audio.is_playing()
            or (self.reference_audio.is_playing() and proxy_index.flags() & Qt.ItemIsEditable)
        ):
            return

        self.play_proxy_row(proxy_index.row())

    def play_current(self):

        current = self.table.currentIndex()

        if not current.isValid():
            QMessageBox.information(
                self,
                "Keine Auswahl",
                "Bitte zuerst eine Zeile auswählen.",
            )
            return

        self.play_proxy_row(current.row())

    def toggle_playback(self):
        """Leertaste/Enter: laufende Wiedergabe stoppen, sonst aktuelle Zeile abspielen."""

        if self.audio.is_playing() or self.reference_audio.is_playing():
            self.stop_all()
            return

        current = self.table.currentIndex()

        if not current.isValid():

            # Noch keine Zeile gewählt -> mit der ersten sichtbaren beginnen
            if self.proxy_model.rowCount() == 0:
                return

            current = self.proxy_model.index(0, 0)
            self.table.selectionModel().setCurrentIndex(
                current,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
            )
            self.table.scrollTo(current, QTableView.PositionAtCenter)

        self.play_proxy_row(current.row())

    def play_dataframe_row(self, row):

        if not 0 <= row < len(self.df):
            return

        data = self.df.iloc[row]

        filename = str(data["File"])
        start = data["Start (s)"]
        end = data["End (s)"]

        if pd.isna(start) or pd.isna(end):
            QMessageBox.warning(self, "Fehler", "Start- oder Endzeit ist ungültig.")
            return

        start = float(start)
        end = float(end)

        # WAV-Datei fehlt -> nach dem Speicherort fragen
        if file_missing(filename):

            answer = QMessageBox.question(
                self,
                "WAV-Datei nicht gefunden",
                "Die WAV-Datei wurde nicht gefunden:\n\n" + filename
                + "\n\nMöchtest du den Ordner wählen, in dem die WAV-Dateien liegen?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )

            if answer == QMessageBox.Yes:
                self.choose_wav_folder()
                filename = str(self.df.at[row, "File"])

        # Anzeige der Datei
        self.current_file_path = filename
        self.current_file_label.setText(
            '<a href="file">' + html.escape(filename, quote=True) + "</a>"
        )

        # AudioMoth-Dateistart und tatsächliche Rufzeit
        file_dt = extract_audiomoth_datetime(filename)

        if file_dt is not None:
            file_time_text = file_dt.strftime("%d.%m.%Y %H:%M:%S")

            detection_dt = file_dt + timedelta(seconds=start)
            detection_time_text = (
                detection_dt.strftime("%d.%m.%Y %H:%M:%S")
                + f".{detection_dt.microsecond // 100000}"
            )
        else:
            file_time_text = "Zeit nicht aus Dateinamen lesbar"
            detection_time_text = "nicht berechenbar"

        confidence = data["Confidence"]
        confidence_text = "–" if pd.isna(confidence) else f"{confidence:g}"

        self.status_label.setText(
            f"{data['Common name']} ({data['Scientific name']}) | "
            f"Confidence: {confidence_text} | "
            f"Datei: {file_time_text} | "
            f"Ruf: {detection_time_text}"
            + (f" | {data[SUN_COLUMN]}" if data[SUN_COLUMN] else "")
        )

        self.spectrogram_row = row
        source = self.source_of_row(row)
        self.spectrogram.source_label = source.label if source else self.source_label
        self.spectrogram.show_segment(
            filename,
            start,
            end,
            title=f"{data['Common name']} ({data['Scientific name']}) · "
                  f"Confidence {confidence_text}",
            name=str(data["Common name"]),
        )
        self.request_reference()

        # Mit Vor- und Nachlauf um das BirdNET-Segment abspielen
        self.reference_audio.stop()
        self.audio.play_segment(
            filename,
            max(0.0, start - self.pre_roll_spin.value()),
            end + self.post_roll_spin.value(),
            self.loop_checkbox.isChecked(),
        )

    @staticmethod
    def _roll_spin(tooltip):
        spin = QDoubleSpinBox()
        spin.setRange(0.0, ROLL_MAX_SECONDS)
        spin.setSingleStep(0.5)
        spin.setDecimals(1)
        spin.setSuffix(" s")
        spin.setToolTip(tooltip)
        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        spin.setFocusPolicy(Qt.ClickFocus)
        return spin

    def roll_changed(self, _value=None):
        """Vor-/Nachlauf speichern und den Spektrogramm-Kontext anpassen."""

        pre = self.pre_roll_spin.value()
        post = self.post_roll_spin.value()
        self.settings.setValue("playback_pre_roll", pre)
        self.settings.setValue("playback_post_roll", post)
        self.spectrogram.set_context(pre, post)

    def loop_toggled(self, checked):

        self.audio.set_loop(checked)
        self.reference_audio.set_loop(checked)
        self.update_transport_buttons()

    def stop_all(self):
        """Erkennung und Referenz stoppen."""

        self.audio.stop()
        self.reference_audio.stop()

    def update_transport_buttons(self, _playing=None):
        """Hebt den Button des aktuellen Zustands (spielt / gestoppt) hervor."""

        playing = self.audio.is_playing()
        reference_playing = self.reference_audio.is_playing()
        stopped = not (playing or reference_playing)

        if playing:
            play_text = PLAY_TEXT_LOOP if self.audio.loop else PLAY_TEXT_PLAYING
        else:
            play_text = PLAY_TEXT_IDLE

        stop_text = STOP_TEXT_STOPPED if stopped else STOP_TEXT_IDLE

        self.play_button.setText(play_text)
        self.stop_button.setText(stop_text)

        shortcut_hint = "\nLeertaste oder Enter: Wiedergabe starten/stoppen"

        self.play_button.setToolTip(
            ("Wiedergabe läuft – klicken, um die ausgewählte Zeile neu abzuspielen"
             if playing else "Ausgewählte Zeile abspielen")
            + shortcut_hint
        )
        self.stop_button.setToolTip(
            ("Keine Wiedergabe aktiv" if stopped else "Wiedergabe stoppen")
            + shortcut_hint
        )

        self.reference_play_button.setText(
            REFERENCE_PLAY_TEXT_PLAYING if reference_playing else REFERENCE_PLAY_TEXT_IDLE
        )
        self.reference_play_button.setToolTip(
            "Referenzausschnitt abspielen bzw. stoppen (Taste R).\n"
            "Ein Klick in die Referenz spielt ab dieser Stelle."
        )

        for button, active in (
            (self.play_button, playing),
            (self.stop_button, stopped),
            (self.reference_play_button, reference_playing),
        ):
            button.setProperty("active", active)
            # Dynamische Property -> Stylesheet neu anwenden
            button.style().unpolish(button)
            button.style().polish(button)

    # --------------------------------------------------------
    # Spektrogramm
    # --------------------------------------------------------

    def update_playback_marker(self, seconds):
        """Abspielposition vom Player -> Linie im Spektrogramm."""

        if seconds < 0 or self.audio.filename != self.spectrogram.filename:
            self.spectrogram.set_playback_position(None)
        else:
            self.spectrogram.set_playback_position(seconds)

    def spectrogram_header(self):
        """Kopfzeile für den PNG-Export (Art, Confidence, Prüfstatus, Rufzeit)."""

        row = self.spectrogram_row

        if row is None or not 0 <= row < len(self.df):
            return {}

        data = self.df.iloc[row]
        filename = str(data["File"])
        start = float(data["Start (s)"])

        confidence = data["Confidence"]
        confidence_text = "–" if pd.isna(confidence) else de_number(confidence, 2)

        # Rufzeit = Dateistart (AudioMoth-Name) + Segmentbeginn
        file_dt = extract_audiomoth_datetime(filename)

        if file_dt is not None:
            detection_dt = file_dt + timedelta(seconds=start)
            time_text = detection_dt.strftime("%d.%m.%Y, %H:%M:%S Uhr")
            timezone = audiomoth_timezone(filename)
            if timezone:
                time_text += f" ({timezone})"
            if data[SUN_COLUMN]:
                time_text += f" · {data[SUN_COLUMN]}"
        else:
            time_text = "Zeitpunkt nicht aus Dateinamen lesbar"

        return {
            "species": f"{data['Common name']} ({data['Scientific name']})",
            "details": f"{self.score_label(row)} {confidence_text} · "
                       f"Prüfung: {review_status_text(data)}",
            "time": time_text,
        }

    def play_from_position(self, seconds):
        """Klick ins Spektrogramm: ab dort bis zum Ende des Ausschnitts abspielen."""

        filename = self.spectrogram.filename

        if not filename or file_missing(filename):
            return

        self.reference_audio.stop()
        self.audio.play_segment(
            filename,
            seconds,
            self.spectrogram.view_end,
            self.loop_checkbox.isChecked(),
        )

    def toggle_spectrogram(self, visible):

        self.spectrogram.setVisible(visible)
        self.max_frequency_combo.setEnabled(visible)
        self.denoise_checkbox.setEnabled(visible)
        self.settings.setValue("spectrogram_visible", visible)

    def denoise_toggled(self, checked):
        self.spectrogram.set_denoise(checked)
        self.settings.setValue("spectrogram_denoise", checked)

    def max_frequency_changed(self, _index=None):

        frequency = self.max_frequency_combo.currentData()
        self.spectrogram.set_max_frequency(frequency)
        self.settings.setValue("spectrogram_max_frequency", frequency)

        # Die obere Grenze des Filters ist die des Spektrogramms
        if getattr(self, "_listening_ready", False):
            self.effects_changed()

    # --------------------------------------------------------
    # Link zur Datei (Finder / Explorer / Dateimanager)
    # --------------------------------------------------------

    def show_audio_error(self, message):
        self.status_label.setText(f"Wiedergabe: {message}")

    def file_link_clicked(self, _link):

        if self.current_file_path:
            self.open_file_in_file_manager(self.current_file_path)

    def open_file_in_file_manager(self, filename):

        if not filename:
            return

        if not os.path.exists(filename):
            QMessageBox.warning(
                self,
                "Datei nicht gefunden",
                "Die Datei existiert nicht mehr:\n\n" + filename,
            )
            return

        try:
            reveal_in_file_manager(filename)
        except Exception as e:
            QMessageBox.warning(
                self, f"{FILE_MANAGER_NAME} konnte nicht geöffnet werden", str(e)
            )

    def restore_playback_settings(self):
        """Gespeicherten Vor-/Nachlauf und die Spektrogramm-Einstellungen übernehmen."""

        # Gespeicherter Vor- und Nachlauf
        self.pre_roll_spin.setValue(
            self.settings.value("playback_pre_roll", PRE_ROLL_SECONDS, type=float)
        )
        self.post_roll_spin.setValue(
            self.settings.value("playback_post_roll", POST_ROLL_SECONDS, type=float)
        )
        self.roll_changed()
        self.pre_roll_spin.valueChanged.connect(self.roll_changed)
        self.post_roll_spin.valueChanged.connect(self.roll_changed)

        # Gespeicherte Spektrogramm-Einstellungen
        index = self.max_frequency_combo.findData(
            self.settings.value(
                "spectrogram_max_frequency", SPECTROGRAM_DEFAULT_MAX_FREQUENCY, type=int
            )
        )
        self.max_frequency_combo.setCurrentIndex(max(index, 0))
        self.max_frequency_changed()

        denoise = self.settings.value(
            "spectrogram_denoise", SPECTROGRAM_DEFAULT_DENOISE, type=bool
        )
        self.denoise_checkbox.setChecked(denoise)
        self.spectrogram.set_denoise(denoise)
        self.denoise_checkbox.toggled.connect(self.denoise_toggled)

        visible = self.settings.value("spectrogram_visible", True, type=bool)
        self.spectrogram_checkbox.setChecked(visible)
        self.toggle_spectrogram(visible)
