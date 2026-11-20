"""Filterzeile des Hauptfensters: Recorder, Nacht und Zeitfenster."""

from PyQt5.QtCore import QTime, Qt
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSpinBox, QTimeEdit

from .filters import (
    SUN_TIME_FILTERS,
    TIME_FILTER_ALL,
    TIME_FILTER_CLOCK,
    TIME_FILTER_DEFAULTS,
    TIME_FILTERS,
    has_sun_times,
    night_choices,
    night_label,
    recorder_choices,
    row_filter_mask,
)
from .system import with_emoji


class FilterMixin:
    """
    Filterzeile des Hauptfensters: Recorder, Nacht und Zeitfenster.

    Teil von BirdNETPlayer (main_window.py); nutzt dessen Widgets und
    Methoden über self. Die erlaubten Zeilen werden mit pandas berechnet
    und dem Filtermodell der Tabelle als Maske übergeben.
    """

    def build_filter_row(self, main_layout):
        """Zeile unter der oberen Zeile: Recorder, Nacht, Zeitfenster."""

        layout = QHBoxLayout()

        self.recorder_label = QLabel("Recorder:")
        self.recorder_filter = QComboBox()
        self.recorder_filter.setToolTip("Nur Erkennungen dieses Recorders zeigen")

        self.night_filter = QComboBox()
        self.night_filter.setToolTip(
            "Nur Erkennungen dieser Nacht zeigen. Eine Nacht reicht von 12 bis\n"
            "12 Uhr und heißt nach dem Datum des Abends; die Zahl nennt die\n"
            "Erkennungen der Nacht."
        )

        self.time_filter = QComboBox()
        for label, mode in TIME_FILTERS:
            self.time_filter.addItem(label, mode)
        self.time_filter.setToolTip(
            "Nur Erkennungen in diesem Zeitfenster zeigen:\n"
            "• Nacht: zwischen Sonnenuntergang und Sonnenaufgang\n"
            "• um Sonnenuntergang/-aufgang: Minuten davor (−) bis danach (+)\n"
            "• Uhrzeit: von … bis, auch über Mitternacht (20:00 bis 06:00)\n"
            "Der Sonnenbezug braucht einen Standort („Standort …“)."
        )

        self.time_from_spin = self._minutes_spin("Beginn: Minuten relativ zum Sonnenereignis")
        self.time_to_spin = self._minutes_spin("Ende: Minuten relativ zum Sonnenereignis")
        self.time_from_edit = self._time_edit("Beginn (Uhrzeit der Dateinamen)")
        self.time_to_edit = self._time_edit("Ende, ausgeschlossen (Uhrzeit der Dateinamen)")

        self.time_hint = QLabel("")
        self.time_hint.setStyleSheet("color: #c26a00;")

        for widget in (self.recorder_filter, self.night_filter, self.time_filter):
            widget.setFocusPolicy(Qt.NoFocus)
            # Gefüllt wird erst nach dem Öffnen einer CSV: Breite mitwachsen lassen
            widget.setSizeAdjustPolicy(QComboBox.AdjustToContents)

        layout.addWidget(self.recorder_label)
        layout.addWidget(self.recorder_filter)
        layout.addSpacing(12)
        layout.addWidget(QLabel("Nacht:"))
        layout.addWidget(self.night_filter)
        layout.addSpacing(12)
        layout.addWidget(QLabel("Zeit:"))
        layout.addWidget(self.time_filter)
        layout.addWidget(self.time_from_spin)
        layout.addWidget(self.time_from_edit)
        self.time_to_label = QLabel("bis")
        layout.addWidget(self.time_to_label)
        layout.addWidget(self.time_to_spin)
        layout.addWidget(self.time_to_edit)
        layout.addWidget(self.time_hint)
        layout.addStretch()
        main_layout.addLayout(layout)

        self._time_values = dict(TIME_FILTER_DEFAULTS)
        self._time_mode = TIME_FILTER_ALL
        self._filters_ready = False

        self.update_filter_choices()

    @staticmethod
    def _minutes_spin(tooltip):
        spin = QSpinBox()
        spin.setRange(-720, 720)
        spin.setSingleStep(15)
        spin.setSuffix(" min")
        spin.setToolTip(tooltip + "\n(negativ = davor, positiv = danach)")
        spin.setKeyboardTracking(False)
        # Fokus bleibt in der Tabelle, damit die Tastenkürzel weiter greifen
        spin.setFocusPolicy(Qt.ClickFocus)
        return spin

    @staticmethod
    def _time_edit(tooltip):
        edit = QTimeEdit()
        edit.setDisplayFormat("HH:mm")
        edit.setToolTip(tooltip)
        edit.setKeyboardTracking(False)
        edit.setFocusPolicy(Qt.ClickFocus)
        return edit

    def restore_filter_settings(self):
        """Gespeichertes Zeitfenster übernehmen (Recorder und Nacht gelten je Datensatz)."""

        for mode, default in TIME_FILTER_DEFAULTS.items():
            text = self.settings.value(f"table_time_filter_{mode}", "", type=str)
            try:
                start, end = (int(value) for value in text.split(","))
                self._time_values[mode] = (start, end)
            except ValueError:
                self._time_values[mode] = default

        index = self.time_filter.findData(
            self.settings.value("table_time_filter", TIME_FILTER_ALL, type=str)
        )
        self.time_filter.setCurrentIndex(max(index, 0))
        self._time_mode = self.time_filter.currentData()
        self._show_time_values()

        self.recorder_filter.currentIndexChanged.connect(self.apply_row_filters)
        self.night_filter.currentIndexChanged.connect(self.apply_row_filters)
        self.time_filter.currentIndexChanged.connect(self.time_filter_changed)
        for widget in (self.time_from_spin, self.time_to_spin):
            widget.valueChanged.connect(self.time_values_changed)
        for widget in (self.time_from_edit, self.time_to_edit):
            widget.timeChanged.connect(self.time_values_changed)

        self._filters_ready = True
        self.apply_row_filters()

    # --------------------------------------------------------
    # Auswahl
    # --------------------------------------------------------

    def _refill(self, combo, choices, all_label):
        """Auswahlliste neu füllen, die bisherige Auswahl bleibt wenn möglich."""

        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(all_label, None)

        for value, label in choices:
            combo.addItem(label, value)

        index = combo.findData(current) if current is not None else 0
        combo.setCurrentIndex(max(index, 0))
        combo.blockSignals(False)

    def update_filter_choices(self):
        """Recorder und Nächte der geöffneten CSVs anbieten (nach Laden/Standort)."""

        recorders = recorder_choices(self.df)
        self._refill(
            self.recorder_filter,
            [(name, f"{name} ({count})") for name, count in recorders],
            "alle",
        )

        # Bei nur einem Recorder gibt es nichts zu wählen
        several = len(recorders) > 1
        if not several:
            self.recorder_filter.setCurrentIndex(0)
        self.recorder_label.setVisible(several)
        self.recorder_filter.setVisible(several)

        nights = night_choices(self.df)
        self._refill(
            self.night_filter,
            [(f"{day:%Y-%m-%d}", f"{night_label(day)} ({count})") for day, count in nights],
            "alle",
        )
        self.night_filter.setEnabled(bool(nights))

        self.apply_row_filters()

    def time_filter_changed(self, _index=None):
        """Andere Art des Zeitfensters: deren zuletzt benutzte Werte zeigen."""

        self._time_mode = self.time_filter.currentData()
        self._show_time_values()
        self.apply_row_filters()

    def _show_time_values(self):

        mode = self._time_mode
        clock = mode == TIME_FILTER_CLOCK
        relative = mode in TIME_FILTER_DEFAULTS and not clock
        start, end = self._time_values.get(mode, (0, 0))

        widgets = (self.time_from_spin, self.time_to_spin, self.time_from_edit, self.time_to_edit)
        for widget in widgets:
            widget.blockSignals(True)

        if relative:
            self.time_from_spin.setValue(start)
            self.time_to_spin.setValue(end)
        elif clock:
            self.time_from_edit.setTime(QTime(start // 60, start % 60))
            self.time_to_edit.setTime(QTime(end // 60, end % 60))

        for widget in widgets:
            widget.blockSignals(False)

        self.time_from_spin.setVisible(relative)
        self.time_to_spin.setVisible(relative)
        self.time_from_edit.setVisible(clock)
        self.time_to_edit.setVisible(clock)
        self.time_to_label.setVisible(relative or clock)

    def current_time_values(self):
        """(von, bis) des Zeitfensters: Minuten relativ bzw. seit Mitternacht."""

        if self._time_mode == TIME_FILTER_CLOCK:
            start, end = self.time_from_edit.time(), self.time_to_edit.time()
            return (start.hour() * 60 + start.minute(), end.hour() * 60 + end.minute())

        if self._time_mode in TIME_FILTER_DEFAULTS:
            return (self.time_from_spin.value(), self.time_to_spin.value())

        return (None, None)

    def time_values_changed(self, _value=None):

        if self._time_mode in TIME_FILTER_DEFAULTS:
            self._time_values[self._time_mode] = self.current_time_values()

        self.apply_row_filters()

    # --------------------------------------------------------
    # Filtern
    # --------------------------------------------------------

    def apply_row_filters(self, _index=None):
        """Maske aus Recorder, Nacht und Zeitfenster berechnen und anwenden."""

        if not getattr(self, "_filters_ready", False):
            return

        mode = self._time_mode
        start, end = self.current_time_values()

        if self.df.empty or self.proxy_model.sourceModel() is None:
            mask = None
        else:
            mask = row_filter_mask(
                self.df,
                recorder=self.recorder_filter.currentData(),
                night=self.night_filter.currentData(),
                time_mode=mode,
                start=start,
                end=end,
            )

        self.proxy_model.set_row_mask(mask)

        if mode in SUN_TIME_FILTERS and not self.df.empty and not has_sun_times(self.df):
            self.time_hint.setText(with_emoji("📍", "Standort fehlt – kein Sonnenbezug"))
        else:
            self.time_hint.setText("")

        self.settings.setValue("table_time_filter", mode)
        for key, (first, last) in self._time_values.items():
            self.settings.setValue(f"table_time_filter_{key}", f"{first},{last}")

        self.update_review_summary()

