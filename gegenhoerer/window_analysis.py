# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Diagramm, Artenliste (Plausibilität) und Artenübersicht."""

import numpy as np
import pandas as pd
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QMessageBox

from .chart import (
    BirdNETChartWindow,
    ChartSettings,
    ChartSettingsDialog,
    species_on_list,
)
from .constants import CORRECTED_COLUMN
from .helpers import german_sort_key, map_unique
from .recordings import merge_periods, source_recording_periods
from .summary import implausible_mask, is_non_species, scientific_lookup
from .summary_window import (
    PLAUSIBILITY_DEFAULT,
    SpeciesListDialog,
    SpeciesSummaryWindow,
    load_allowed_species,
    load_species_groups,
)


class AnalysisMixin:
    """
    Diagramm, Artenliste (Plausibilität) und Artenübersicht.

    Teil von Gegenhoerer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    # --------------------------------------------------------
    # Diagramm erstellen
    # --------------------------------------------------------

    def open_chart_settings(self, dialog_parent=None):
        """Einstellungsdialog zeigen, danach Diagramm erstellen bzw. neu zeichnen."""

        if self.df.empty:
            QMessageBox.information(
                self, "Diagramm", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        species = sorted(
            (
                {str(name) for name in pd.unique(self.df["Common name"].dropna())}
                | set(pd.unique(self.df[CORRECTED_COLUMN]))
            )
            - {""},
            key=german_sort_key,
        )

        if not species:
            QMessageBox.information(self, "Diagramm", "Keine Arten gefunden.")
            return

        on_list = None
        if self.allowed_species is not None:
            on_list = species_on_list(
                species, scientific_lookup(self.df), self.allowed_species
            )

        dialog = ChartSettingsDialog(
            species,
            ChartSettings.load(self.settings),
            dialog_parent or self,
            "Übernehmen" if self.chart_window is not None else "Diagramm erstellen",
            on_list=on_list,
            list_label=self.species_list_label,
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        settings = dialog.chart_settings()
        settings.save(self.settings)

        self.show_chart(settings)

    def show_chart(self, settings=None, activate=True):
        """
        Diagramm mit den aktuellen Daten zeigen (vorhandenes Fenster wird neu
        gezeichnet); activate=False zeichnet nur neu, ohne es nach vorn zu holen.
        """

        if self.df.empty:
            return

        if settings is None:
            settings = ChartSettings.load(self.settings)

        window = self.chart_window

        if window is None:
            window = BirdNETChartWindow(self)
            window.setAttribute(Qt.WA_DeleteOnClose, True)
            window.destroyed.connect(self.chart_window_destroyed)
            window.settingsRequested.connect(
                lambda: self.open_chart_settings(self.chart_window)
            )
            window.refreshRequested.connect(lambda: self.show_chart())
            self.chart_window = window

        window.set_data(
            self.df, settings, self.allowed_species, self.species_list_label,
            periods=self.recording_periods(),
            groups=(self.species_groups, self.species_groups_label),
        )
        if activate:
            window.show()
            window.raise_()
            window.activateWindow()

    def recording_periods(self):
        """
        Aufnahmezeiträume aller geöffneten CSV-Dateien zusammen (aus der
        BirdNET-Dateiliste bzw. den WAV-Ordnern) oder None, wenn für keine
        Datei bekannt. Je Quelle nur einmal ermittelt.
        """

        found = []

        for source in getattr(self, "sources", []):
            if not hasattr(source, "recording_periods"):
                rows = self.df.iloc[source.start:source.stop]
                try:
                    source.recording_periods, _origin = source_recording_periods(
                        source.path, rows
                    )
                except (OSError, ValueError, KeyError):
                    source.recording_periods = None
            if source.recording_periods is not None:
                found.append(source.recording_periods)

        if not found:
            return None

        return merge_periods(pd.concat(found, ignore_index=True))

    def close_chart_window(self):

        if self.chart_window is not None:
            try:
                self.chart_window.close()
            except RuntimeError:
                # C++-Objekt wurde bereits gelöscht
                pass
            self.chart_window = None

    def chart_window_destroyed(self, _obj=None):
        self.chart_window = None

    # --------------------------------------------------------
    # Plausibilität (Artenliste)
    # --------------------------------------------------------

    def species_list_setting(self):
        mode = self.settings.value("plausibility/mode", PLAUSIBILITY_DEFAULT, type=str)
        files = [
            f for f in self.settings.value("plausibility/files", "", type=str).split("\n")
            if f
        ]
        return mode, files

    def load_species_list_setting(self):
        mode, files = self.species_list_setting()
        self.allowed_species, self.species_list_label, self.species_list_errors = (
            load_allowed_species(mode, files)
        )
        self.species_groups, self.species_groups_label = load_species_groups(mode, files)

    def implausible_rows(self, allowed=None):
        """Zeilen von self.df, deren Art nicht auf der Artenliste steht."""

        if self.df.empty:
            return pd.Series(dtype=bool)

        return implausible_mask(
            self.df["Scientific name"],
            self.allowed_species if allowed is None else allowed,
        )

    def apply_plausibility(self):
        """⚠-Markierung in der Tabelle und Zähler am Filter aktualisieren."""

        model = self.proxy_model.sourceModel()
        mask = self.implausible_rows()

        rows = [] if self.allowed_species is None else list(np.flatnonzero(mask.to_numpy()))

        if model is not None:
            model.set_flags(
                self.df.columns.get_loc("Common name"),
                rows,
                f"Nicht auf der Artenliste ({self.species_list_label}) – "
                "Fehlbestimmung wahrscheinlich, bitte prüfen.",
            )
            # Filter „nur unplausible“ neu anwenden
            self.proxy_model.set_flagged_only(self.flagged_checkbox.isChecked())

        if self.allowed_species is None and self.flagged_checkbox.isChecked():
            # Ohne Artenliste würde der Filter alles ausblenden
            self.flagged_checkbox.setChecked(False)

        self.flagged_checkbox.setEnabled(self.allowed_species is not None)
        self.flagged_checkbox.setText(
            f"⚠ nur unplausible ({len(rows)})" if self.allowed_species is not None
            else "⚠ nur unplausible"
        )
        self.flagged_checkbox.setToolTip(
            "Nur Erkennungen von Arten zeigen, die nicht auf der Artenliste stehen\n"
            f"({self.species_list_label})" if self.allowed_species is not None
            else "Keine Artenliste gewählt („Artenliste …“)"
        )

    def plausibility_note(self):
        """Hinweis für die Statuszeile, z. B. „⚠ 248 Erkennungen (90 Arten) …“."""

        if self.species_list_errors:
            return " Artenliste: " + "; ".join(self.species_list_errors)

        if self.allowed_species is None or self.df.empty:
            return ""

        mask = self.implausible_rows()

        if not mask.any():
            return ""

        species = self.df.loc[mask, "Scientific name"].nunique()

        return (
            f" ⚠ {int(mask.sum())} Erkennungen ({species} Arten) nicht auf der "
            f"Artenliste ({self.species_list_label})."
        )

    def species_list_preview(self, allowed):
        """Vorschau im Artenlisten-Dialog: Wie viel wäre in der CSV markiert?"""

        if self.df.empty:
            return "Keine CSV geöffnet."

        if allowed is None:
            return "Es wird nichts markiert."

        mask = self.implausible_rows(allowed)
        names = self.df["Scientific name"]
        total = names[~map_unique(names, is_non_species).astype(bool)]

        return (
            f"In der geöffneten CSV stehen {self.df.loc[mask, 'Scientific name'].nunique()} "
            f"von {total.nunique()} Arten nicht auf der Liste "
            f"({int(mask.sum())} Erkennungen)."
        )

    def choose_species_list(self):

        mode, files = self.species_list_setting()

        dialog = SpeciesListDialog(mode, files, self.species_list_preview, self)

        if dialog.exec_() != QDialog.Accepted:
            return

        self.settings.setValue("plausibility/mode", dialog.mode())
        self.settings.setValue("plausibility/files", "\n".join(dialog.files()))

        self.load_species_list_setting()
        self.apply_plausibility()

        note = self.plausibility_note().strip()
        self.status_label.setText(
            note or ("Keine Plausibilitätsprüfung." if self.allowed_species is None
                     else f"Artenliste: {self.species_list_label} – keine Auffälligkeiten.")
        )

        if self.summary_window is not None:
            self.refresh_summary()

        if self.chart_window is not None:
            # „Nur Arten der Artenliste“ folgt der neuen Liste
            try:
                self.show_chart(activate=False)
            except RuntimeError:
                self.chart_window = None

    # --------------------------------------------------------
    # Artenübersicht
    # --------------------------------------------------------

    def show_summary(self):

        if self.df.empty:
            QMessageBox.information(
                self, "Artenübersicht", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        window = self.summary_window

        if window is None:
            window = SpeciesSummaryWindow(self.settings, self)
            window.setAttribute(Qt.WA_DeleteOnClose, True)
            window.destroyed.connect(self.summary_window_destroyed)
            window.speciesActivated.connect(self.show_species)
            self.summary_window = window

        self.refresh_summary()
        window.show()
        window.raise_()
        window.activateWindow()

    def refresh_summary(self, recompute=False):
        """
        Geöffnete Artenübersicht aktualisieren. Nach Prüfungen rechnet sie
        nur die gemeldeten Arten neu (summary_rows_changed); recompute=True
        nach Änderungen an anderen Spalten (z. B. WAV-Pfade): alles neu.
        """

        self.summary_timer.stop()

        if self.summary_window is None:
            return

        try:
            if recompute:
                self.summary_window.invalidate()
            self.summary_window.set_data(
                self.df, self.allowed_species, self.species_list_label, self.csv_path
            )
        except RuntimeError:
            # C++-Objekt wurde bereits gelöscht
            self.summary_window = None

    def summary_rows_changed(self, rows):
        """
        Prüfung oder korrigierte Art dieser Zeilen hat sich geändert: die
        geöffnete Artenübersicht rechnet deren Arten neu – kurz verzögert,
        damit schnell aufeinander folgende Tasten nur einmal rechnen.
        """

        if self.summary_window is None or not len(rows):
            return

        try:
            self.summary_window.rows_changed(rows)
        except RuntimeError:
            self.summary_window = None
            return

        self.summary_timer.start()

    def summary_window_destroyed(self, _obj=None):
        self.summary_window = None

    def close_summary_window(self):

        if self.summary_window is not None:
            try:
                self.summary_window.close()
            except RuntimeError:
                pass
            self.summary_window = None

    def show_species(self, species):
        """Doppelklick in der Artenübersicht: Erkennungen dieser Art zeigen."""

        self.flagged_checkbox.setChecked(False)
        self.filter_edit.setText(species)

        if self.proxy_model.rowCount():
            self.table.select_row(0)

        self.raise_()
        self.activateWindow()
        self.table.setFocus()
