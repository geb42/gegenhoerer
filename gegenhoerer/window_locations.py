# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Recorder, Standorte und Sonnenzeiten im Hauptfenster."""

import os

import numpy as np
import pandas as pd
from PyQt5.QtWidgets import QDialog, QMessageBox

from .constants import RECORDER_COLUMN
from .csv_import import audiomoth_timezone, recorder_names
from .helpers import detection_times, map_unique
from .location import (
    DEFAULT_FILE_TIMEZONE,
    SUN_COLUMN,
    SUN_COLUMNS,
    location_file_path,
    read_location_file,
    sun_columns,
    write_location_file,
)
from .location_dialog import LocationDialog
from .system import with_emoji
from .wav_files import file_missing


class LocationMixin:
    """
    Recorder, Standorte und Sonnenzeiten im Hauptfenster.

    Teil von Gegenhoerer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    # --------------------------------------------------------
    # Standort der Recorder, Sonnenauf- und -untergang
    # --------------------------------------------------------

    def update_recorders(self):
        """
        Recorder je Erkennung: Ordnername über den Tagesordnern aus dem Pfad
        in der CSV (bleibt beim Verschieben der WAVs gleich), sonst aus dem
        gefundenen Pfad, sonst der Name der CSV.
        """

        if self.df.empty:
            return

        recorders = np.full(len(self.df), "", dtype=object)

        def text(value):
            return "" if pd.isna(value) else str(value).strip()

        for source in self.sources:

            part = slice(source.start, source.stop)
            names = np.full(source.stop - source.start, "", dtype=object)

            # Exportierter Datensatz: Recorder steht als Spalte in der CSV
            if RECORDER_COLUMN in source.raw.columns:
                names = map_unique(source.raw[RECORDER_COLUMN], text)

            # Sonst Ordner im Pfad wie in der CSV, im gefundenen Pfad, Name der CSV
            # (nur für die Zeilen berechnet, die noch keinen Namen haben)
            for fallback in (
                lambda rows: recorder_names(np.asarray(source.key_files, dtype=object)[rows]),
                lambda rows: recorder_names(self.df["File"].iloc[part].to_numpy(dtype=object)[rows]),
                lambda rows: source.name,
            ):
                empty = np.flatnonzero(names == "")
                if not len(empty):
                    break
                names[empty] = fallback(empty)

            recorders[part] = names

        self.df[RECORDER_COLUMN] = recorders

        model = self.proxy_model.sourceModel()
        if model is not None and model.rowCount() == len(self.df):
            model.set_column(self.df.columns.get_loc(RECORDER_COLUMN), self.df[RECORDER_COLUMN])
            self.update_filter_choices()

    def recorder_names(self):
        """Recorder der geöffneten CSVs in Tabellenreihenfolge."""

        if self.df.empty:
            return []

        # pd.unique behält die Reihenfolge des ersten Auftretens
        return list(pd.unique(self.df[RECORDER_COLUMN]))

    def guess_file_timezone(self, recorder):
        """Zeitzone der Dateinamen aus dem WAV-Kommentar (AudioMoth), sonst UTC."""

        files = self.df.loc[self.df[RECORDER_COLUMN] == recorder, "File"]

        for filename in files.drop_duplicates().head(20):
            if not file_missing(filename):
                timezone = audiomoth_timezone(filename)
                if timezone:
                    return timezone

        return DEFAULT_FILE_TIMEZONE

    def update_sun_columns(self, refresh_model=True):
        """Sonnenbezug aller Erkennungen neu berechnen (nach Standortänderung)."""

        if self.df.empty:
            return

        sun = sun_columns(detection_times(self.df), self.df[RECORDER_COLUMN], self.locations)

        for column in [SUN_COLUMN] + SUN_COLUMNS:
            self.df[column] = sun[column].values

        model = self.proxy_model.sourceModel()

        if refresh_model and model is not None and model.rowCount() == len(self.df):
            for column in [SUN_COLUMN] + SUN_COLUMNS:
                model.set_column(self.df.columns.get_loc(column), self.df[column])
            self.update_column_visibility()
            self.apply_row_filters()

    def location_note(self):
        """Hinweis für die Statuszeile, wenn Standorte fehlen."""

        recorders = self.recorder_names()
        missing = [r for r in recorders if r not in self.locations]

        if not recorders or not missing:
            return ""

        if len(missing) == len(recorders):
            return f" Für Sonnenauf- und -untergang „{with_emoji('📍', 'Standort …')}“ festlegen."

        return " Ohne Standort: " + ", ".join(missing) + "."

    def save_locations(self):
        """Standorte in die Standortdatei jeder CSV schreiben (nur ihre Recorder)."""

        errors = []

        for source in self.sources:

            if not source.location_ok:
                continue

            recorders = set(self.df[RECORDER_COLUMN].iloc[source.start:source.stop])
            path = location_file_path(source.path)

            # Einträge für andere Recorder (z. B. aus früheren Analysen) behalten
            try:
                stored = read_location_file(path)
            except (OSError, ValueError):
                stored = {}

            for recorder in recorders:
                if recorder in self.locations:
                    stored[recorder] = self.locations[recorder]
                else:
                    stored.pop(recorder, None)

            try:
                write_location_file(path, stored)
            except OSError as e:
                errors.append(f"{path}\n{e}")

            source.locations = {r: stored[r] for r in recorders if r in stored}

        if errors:
            QMessageBox.warning(
                self, "Standort nicht gespeichert",
                "Die Standorte konnten nicht gespeichert werden:\n\n" + "\n\n".join(errors),
            )

    def edit_locations(self):
        """Dialog: Standort je Recorder per Koordinaten oder Klick in die Karte."""

        if self.df.empty:
            QMessageBox.information(
                self, "Standort", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        recorders = self.recorder_names()
        counts = self.df[RECORDER_COLUMN].value_counts()

        # Aktuelle Erkennung -> deren Recorder vorauswählen
        current = None
        index = self.table.currentIndex()
        if index.isValid():
            row = self.proxy_model.mapToSource(index).row()
            current = self.df.at[row, RECORDER_COLUMN]

        dialog = LocationDialog(
            recorders,
            {r: int(counts.get(r, 0)) for r in recorders},
            dict(self.locations),
            self.guess_file_timezone,
            self.tile_cache_directory,
            current=current,
            parent=self,
            tile_fetcher=self.tile_fetcher,
            directory=self.settings.value(
                "location_file_folder",
                os.path.dirname(self.csv_path) if self.csv_path else "",
                type=str,
            ),
        )

        accepted = dialog.exec_() == QDialog.Accepted

        if dialog.directory:
            self.settings.setValue("location_file_folder", dialog.directory)

        if not accepted:
            return

        self.locations = dialog.locations()
        self.save_locations()
        self.update_sun_columns()

        if self.chart_window is not None:
            self.show_chart()

        located = sum(1 for r in recorders if r in self.locations)
        self.status_label.setText(
            f"Standort gespeichert ({located} von {len(recorders)} Recordern)."
            + self.location_note()
        )
