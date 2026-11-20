"""Referenzruf von xeno-canto im Hauptfenster."""

import html
import threading
import wave

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
)

from .constants import (
    REFERENCE_PLAY_TEXT_IDLE,
    REFERENCE_PLAY_TEXT_PLAYING,
    TRANSPORT_BUTTON_STYLE,
)
from .reference import (
    REFERENCE_TYPES,
    ReferenceRequest,
    XenoCantoKeyDialog,
    candidate_attribution,
    candidate_label,
    fetch_reference,
    load_reference_data,
    reference_species,
)
from .system import KEY_BUTTON_REFERENCE, emoji_font_available


class ReferenceMixin:
    """
    Referenzruf von xeno-canto im Hauptfenster.

    Teil von BirdNETPlayer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    def build_reference_row(self, main_layout):
        """Zeile für den Referenzruf von xeno-canto."""

        # Referenzruf von xeno-canto
        # Breite des Abspielknopfs wie bei ▶/■: längste fette Beschriftung
        bold_font = QFont(self.play_button.font())
        bold_font.setBold(True)
        metrics = QFontMetrics(bold_font)

        reference_layout = QHBoxLayout()

        self.reference_checkbox = QCheckBox("Referenzruf von xeno-canto")
        self.reference_checkbox.setToolTip(
            "Rechts neben dem Spektrogramm eine Referenzaufnahme der von BirdNET\n"
            "angegebenen Art zeigen – im selben Maßstab (kHz und Sekunden)."
        )

        self.reference_type_combo = QComboBox()
        self.reference_type_combo.setToolTip("Welche Lautäußerung als Referenz gesucht wird")
        for label, sound_type in REFERENCE_TYPES:
            self.reference_type_combo.addItem(label, sound_type)

        self.reference_candidate_combo = QComboBox()
        self.reference_candidate_combo.setToolTip(
            "Andere Aufnahme dieser Art wählen (beste Qualität zuerst)"
        )
        self.reference_candidate_combo.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.reference_candidate_combo.setMinimumContentsLength(34)

        self.overlay_checkbox = QCheckBox("Overlay")
        self.overlay_checkbox.setToolTip(
            "Kontur des Referenzrufs über dem Spektrogramm zeigen.\n"
            "Sie wird automatisch ausgerichtet und lässt sich mit der Maus\n"
            "waagerecht verschieben; die Frequenz bleibt fest."
        )

        self.reference_play_button = QPushButton()
        self.reference_play_button.setObjectName("referenceButton")
        self.reference_play_button.setStyleSheet(TRANSPORT_BUTTON_STYLE)
        self.reference_play_button.clicked.connect(self.toggle_reference_playback)
        self.reference_play_button.setMinimumWidth(max(
            metrics.horizontalAdvance(text)
            for text in (REFERENCE_PLAY_TEXT_IDLE, REFERENCE_PLAY_TEXT_PLAYING)
        ) + 40)

        key_button = QPushButton("🔑" if emoji_font_available() else "Schlüssel …")
        key_button.setToolTip("xeno-canto-API-Schlüssel eingeben")
        key_button.clicked.connect(lambda: self.edit_api_key())

        self.reference_info_label = QLabel("")
        self.reference_info_label.setTextFormat(Qt.RichText)
        self.reference_info_label.setOpenExternalLinks(True)
        self.reference_info_label.setStyleSheet("color: gray;")

        for widget in (
            self.reference_checkbox,
            self.reference_type_combo,
            self.reference_candidate_combo,
            self.overlay_checkbox,
            self.reference_play_button,
            key_button,
        ):
            widget.setFocusPolicy(Qt.NoFocus)

        reference_layout.addWidget(self.reference_checkbox)
        reference_layout.addWidget(self.reference_type_combo)
        reference_layout.addWidget(self.reference_candidate_combo)
        reference_layout.addWidget(self.overlay_checkbox)
        reference_layout.addWidget(self.reference_play_button)
        reference_layout.addWidget(key_button)
        reference_layout.addSpacing(8)
        reference_layout.addWidget(self.reference_info_label, 1)
        main_layout.addLayout(reference_layout)

        self.audio.stateChanged.connect(self.update_transport_buttons)
        self.reference_audio.stateChanged.connect(self.update_transport_buttons)
        self.audio.errorOccurred.connect(self.show_audio_error)
        self.reference_audio.errorOccurred.connect(self.show_audio_error)
        self.update_transport_buttons()

    # --------------------------------------------------------
    # Referenzruf (xeno-canto)
    # --------------------------------------------------------

    def api_key(self):
        return str(self.settings.value("xeno_canto_api_key", "", type=str) or "").strip()

    def edit_api_key(self):
        """Schlüssel abfragen; True, wenn danach einer gespeichert ist."""

        dialog = XenoCantoKeyDialog(self.api_key(), self)

        if dialog.exec_() != QDialog.Accepted:
            return bool(self.api_key())

        self.settings.setValue("xeno_canto_api_key", dialog.key())

        # Mit neuem Schlüssel erneut suchen
        self.reference_requested = None
        self.reference_loaded = None
        self.request_reference()

        return bool(dialog.key())

    def reference_toggled(self, checked, ask=True):

        if checked and ask and not self.api_key() and not self.edit_api_key():
            self.reference_checkbox.blockSignals(True)
            self.reference_checkbox.setChecked(False)
            self.reference_checkbox.blockSignals(False)
            checked = False

        self.settings.setValue("reference_enabled", checked)

        for widget in (
            self.reference_type_combo,
            self.reference_candidate_combo,
            self.overlay_checkbox,
            self.reference_play_button,
        ):
            widget.setEnabled(checked)

        self.spectrogram.set_reference_enabled(checked)

        if checked:
            self.request_reference()
            return

        self.reference_audio.stop()
        self.reference_requested = None
        self.reference_loaded = None
        self.reference_candidate_combo.clear()
        self.reference_info_label.setText("")
        self.spectrogram.set_reference(None)

    def reference_type_changed(self, _index=None):
        self.settings.setValue("reference_type", self.reference_type_combo.currentData())
        self.request_reference()

    def reference_candidate_chosen(self, index):

        request = self.reference_requested

        if request is None or index < 0:
            return

        self.reference_choice[(request.genus, request.epithet, request.sound_type)] = index
        self.request_reference()

    def overlay_toggled(self, checked):
        self.settings.setValue("reference_overlay", checked)
        self.spectrogram.set_overlay_enabled(checked)

    def show_reference_message(self, text):
        """Statt einer Referenz einen Hinweis im Referenzfeld zeigen."""

        self.reference_loaded = None
        self.reference_audio.stop()
        self.reference_candidate_combo.clear()
        self.reference_info_label.setText("")
        self.spectrogram.set_reference(None, text)

    def request_reference(self):
        """Referenz für die Art der angezeigten Erkennung anfordern."""

        if not self.reference_checkbox.isChecked():
            return

        row = self.spectrogram_row

        if row is None or not 0 <= row < len(self.df):
            self.reference_requested = None
            self.show_reference_message("Zeile auswählen, um eine Referenz zu laden.")
            return

        data = self.df.iloc[row]
        species = reference_species(data["Scientific name"])

        if species is None:
            self.reference_requested = None
            self.show_reference_message(
                f"Für „{data['Common name']}“ gibt es keine Referenz (keine Tierart)."
            )
            return

        if not self.api_key():
            self.reference_requested = None
            self.show_reference_message(
                "Für Referenzrufe fehlt der xeno-canto-API-Schlüssel – über "
                f"{KEY_BUTTON_REFERENCE} eintragen."
            )
            return

        sound_type = self.reference_type_combo.currentData() or ""
        index = self.reference_choice.get((*species, sound_type), 0)
        request = ReferenceRequest(species[0], species[1], sound_type, index)

        # Lädt schon oder wird schon gezeigt (z. B. nächste Erkennung derselben Art)
        if request == self.reference_requested:
            return

        same_species = (
            self.reference_loaded is not None
            and self.reference_loaded[:3] == request[:3]
        )

        if same_species:
            # Andere Aufnahme derselben Art: alte bleibt sichtbar, bis die neue da ist
            self.reference_info_label.setText("Referenz wird geladen …")
        else:
            self.show_reference_message(
                f"Referenz für {species[0]} {species[1]} wird geladen …"
            )

        self.reference_requested = request
        self.start_reference_loading()

    def start_reference_loading(self):
        """Lädt die angeforderte Referenz im Hintergrund (immer nur eine zugleich)."""

        request = self.reference_requested

        if self.reference_busy or request is None:
            return

        self.reference_busy = True

        api_key = self.api_key()
        cache_directory = self.reference_cache_directory
        api_url = self.reference_api_url
        signals = self.reference_signals

        def work():
            result = fetch_reference(request, api_key, cache_directory, api_url)
            try:
                signals.done.emit(result)
            except RuntimeError:
                pass   # Fenster wurde inzwischen geschlossen

        # Daemon-Thread: ein laufender Download hält das Beenden nicht auf
        threading.Thread(target=work, daemon=True).start()

    def reference_result(self, result):

        self.reference_busy = False
        request = result["request"]

        if request == self.reference_requested:
            self.apply_reference_result(result)
        elif self.reference_requested is not None:
            # Inzwischen wurde eine andere Art angefordert
            self.start_reference_loading()

    def apply_reference_result(self, result):

        request = result["request"]
        candidates = result["candidates"]
        species = f"{request.genus} {request.epithet}"

        combo = self.reference_candidate_combo
        combo.clear()
        for candidate in candidates:
            combo.addItem(candidate_label(candidate))
        if candidates:
            combo.setCurrentIndex(min(request.index, len(candidates) - 1))

        if result["error"]:
            self.reference_loaded = None
            self.reference_audio.stop()
            self.reference_info_label.setText("")
            self.spectrogram.set_reference(None, result["error"])
            return

        if not candidates:
            if result["restricted"]:
                text = (
                    f"xeno-canto gibt für {species} keine Audiodateien heraus "
                    "(geschützte Art)."
                )
            else:
                kind = self.reference_type_combo.currentText() if request.sound_type else ""
                text = f"Keine Aufnahme von {species} bei xeno-canto gefunden"
                text += f" ({kind})." if kind else "."
            self.show_reference_message(text)
            return

        candidate = result["candidate"]
        wav = result["wav"]

        try:
            reference = self.reference_data_cache.get(wav)
            if reference is None:
                reference = load_reference_data(wav, candidate)
                if len(self.reference_data_cache) >= 20:
                    self.reference_data_cache.pop(next(iter(self.reference_data_cache)))
                self.reference_data_cache[wav] = reference
        except (wave.Error, EOFError, OSError, ValueError) as e:
            self.reference_loaded = None
            self.spectrogram.set_reference(
                None, f"Referenz XC{candidate['id']} nicht lesbar:\n{e}"
            )
            return

        if self.reference_audio.filename != wav:
            self.reference_audio.stop()

        self.reference_loaded = request
        self.spectrogram.set_reference(reference)

        info = (
            f'<a href="{html.escape(candidate["url"], quote=True)}">'
            f"{html.escape(candidate_attribution(candidate))}</a>"
        )
        if result["notice"]:
            info += " · " + html.escape(result["notice"])

        self.reference_info_label.setText(info)

    def toggle_reference_playback(self):
        """Taste R / Button: Referenzausschnitt abspielen bzw. stoppen."""

        if self.reference_audio.is_playing():
            self.reference_audio.stop()
            return

        self.play_reference_from(None)

    def play_reference_from(self, seconds):
        """Referenz ab seconds (None = Ausschnittbeginn) bis Ausschnittende abspielen."""

        reference = self.spectrogram.reference

        if not self.reference_checkbox.isChecked() or reference is None:
            return

        start, end = self.spectrogram.reference_window()

        if seconds is not None:
            start = min(max(float(seconds), start), end)

        self.audio.stop()
        self.reference_audio.play_segment(
            reference.wav, start, end, self.loop_checkbox.isChecked()
        )

    def update_reference_marker(self, seconds):
        """Abspielposition der Referenz -> Linie im Referenzfeld."""

        reference = self.spectrogram.reference

        if seconds < 0 or reference is None or self.reference_audio.filename != reference.wav:
            self.spectrogram.set_reference_position(None)
        else:
            self.spectrogram.set_reference_position(seconds)

    def restore_reference_settings(self):
        """Gespeicherte Referenz-Einstellungen übernehmen."""

        # Gespeicherte Referenz-Einstellungen (ohne beim Start nach dem
        # Schlüssel zu fragen)
        index = self.reference_type_combo.findData(
            self.settings.value("reference_type", "", type=str)
        )
        self.reference_type_combo.setCurrentIndex(max(index, 0))

        overlay = self.settings.value("reference_overlay", True, type=bool)
        self.overlay_checkbox.setChecked(overlay)
        self.spectrogram.set_overlay_enabled(overlay)

        enabled = self.settings.value("reference_enabled", False, type=bool)
        self.reference_checkbox.setChecked(enabled)
        self.reference_toggled(enabled, ask=False)

        self.reference_checkbox.toggled.connect(self.reference_toggled)
        self.reference_type_combo.currentIndexChanged.connect(self.reference_type_changed)
        self.reference_candidate_combo.activated.connect(self.reference_candidate_chosen)
        self.overlay_checkbox.toggled.connect(self.overlay_toggled)
