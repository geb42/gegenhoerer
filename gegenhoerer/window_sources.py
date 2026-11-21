# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""CSV-Dateien öffnen und laden, Tabelle füllen."""

import os

import numpy as np
import pandas as pd
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFileDialog, QMessageBox

from .constants import (
    CORRECTED_COLUMN,
    DISPLAY_COLUMNS,
    NOTE_COLUMN,
    NUMERIC_COLUMNS,
    RECORDER_COLUMN,
    REQUIRED_COLUMNS,
    REVIEW_COLUMN,
    REVIEW_COLUMNS,
    REVIEW_FILE_SUFFIX,
    SOURCE_COLUMN,
    SOURCE_INDEX_COLUMN,
)
from .csv_import import (
    CsvSource,
    convert_bto_export,
    convert_raven_table,
    extract_audiomoth_datetimes,
    is_bto_export,
    is_raven_table,
    read_detection_csv,
    scientific_names_nearby,
)
from .location import (
    LOCATION_FILE_SUFFIX,
    SUN_COLUMN,
    SUN_COLUMNS,
    location_file_path,
    read_location_file,
)
from .helpers import map_unique
from .review import review_file_path, review_keys_from_dataframe
from .spectrogram import de_number
from .table import PandasModel


class SourcesMixin:
    """
    CSV-Dateien öffnen und laden, Tabelle füllen.

    Teil von Gegenhoerer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    # --------------------------------------------------------
    # CSV öffnen
    # --------------------------------------------------------

    def open_csv(self):

        filenames, _ = QFileDialog.getOpenFileNames(
            self,
            "Ergebnisse öffnen (BirdNET-CSV, Raven-Selection-Table oder BTO, auch mehrere)",
            "",
            "Ergebnisdateien (*.csv *.txt);;Alle Dateien (*)",
        )

        if filenames:
            self.load_csvs(filenames)

    def add_csv(self):
        """Weitere CSV-Dateien zu den geöffneten hinzufügen."""

        if not self.sources:
            self.open_csv()
            return

        filenames, _ = QFileDialog.getOpenFileNames(
            self,
            "Ergebnisse hinzufügen (BirdNET-CSV, Raven-Selection-Table oder BTO)",
            os.path.dirname(self.csv_path) if self.csv_path else "",
            "Ergebnisdateien (*.csv *.txt);;Alle Dateien (*)",
        )

        if filenames:
            self.load_csvs(filenames, append=True)

    def load_csv(self, filename):
        self.load_csvs([filename])

    @staticmethod
    def main_csv_path(filename):
        """Versehentlich die Prüf- oder Standortdatei gewählt -> zugehörige CSV."""

        for suffix in (REVIEW_FILE_SUFFIX, LOCATION_FILE_SUFFIX):
            if filename.lower().endswith(suffix):
                return filename[: -len(suffix)] + ".csv"

        return filename

    def load_csvs(self, filenames, append=False):
        """
        Eine oder mehrere CSV-Dateien öffnen; mit append zu den geöffneten
        hinzufügen. Die Erkennungen landen in einer gemeinsamen Tabelle,
        Prüfungen und Standorte werden je CSV in eigenen Dateien gespeichert.
        """

        # Noch nicht geschriebene Prüfungen zuerst speichern – die geöffneten
        # CSVs werden gleich samt Prüfdatei neu eingelesen
        self.flush_reviews()

        known = [source.path for source in self.sources] if append else []
        known_keys = {os.path.normcase(os.path.abspath(path)) for path in known}

        new_files = []

        for filename in filenames:

            main_csv = self.main_csv_path(filename)

            if main_csv != filename and not os.path.exists(main_csv):
                QMessageBox.information(
                    self,
                    "Falsche Datei gewählt",
                    "Diese Datei enthält nur gespeicherte Prüfungen bzw. Standorte:\n\n"
                    + os.path.basename(filename)
                    + "\n\nBitte die zugehörige BirdNET-CSV öffnen.",
                )
                continue

            key = os.path.normcase(os.path.abspath(main_csv))

            if key not in known_keys:
                known_keys.add(key)
                new_files.append(main_csv)

        if not new_files:
            if append and filenames:
                self.status_label.setText("Die gewählten CSV-Dateien sind bereits geöffnet.")
            return

        # Bereits geöffnete CSVs neu einlesen (ihre Prüfungen sind gespeichert),
        # nur bei den neuen nach fehlenden WAV-Dateien fragen
        sources = []

        for filename in known + new_files:
            source = self.read_csv_source(filename, ask=filename in new_files)
            if source is not None:
                sources.append(source)

        if not sources:
            return

        if append and len(sources) == len(known):
            return   # keine der neuen Dateien ließ sich lesen

        position = 0
        for index, source in enumerate(sources):
            source.start = position
            position += len(source.df)
            source.stop = position
            source.df[SOURCE_INDEX_COLUMN] = index

        df = pd.concat([source.df for source in sources], ignore_index=True)

        self.sources = sources
        self.df = df
        self.raw_df = pd.concat(
            [source.raw for source in sources], ignore_index=True, sort=False
        )
        self.csv_path = sources[0].path
        self.review_keys = [key for source in sources for key in source.keys]

        labels = {source.label for source in sources}
        self.source_label = labels.pop() if len(labels) == 1 else "BirdNET/BTO"
        self.spectrogram.source_label = self.source_label

        self.undo_stack = []
        self.redo_stack = []
        self.merge_next_undo = False
        self.update_undo_button()

        # Standorte: bei gleichem Recorder in mehreren CSVs gilt die erste
        self.locations = {}
        for source in sources:
            for recorder, location in source.locations.items():
                self.locations.setdefault(recorder, location)

        self.update_recorders()
        self.update_sun_columns(refresh_model=False)

        self.load_table()
        self.update_review_summary()
        self.update_window_title()

        # Erste Zeile wählen, damit sofort per Tastatur gearbeitet werden kann
        if self.proxy_model.rowCount():
            self.table.select_row(0)

        self.table.setFocus()

        if len(sources) == 1:
            status = f"{len(self.df)} Erkennungen geladen.{sources[0].note}"
        else:
            status = (
                f"{len(self.df)} Erkennungen aus {len(sources)} CSV-Dateien geladen "
                "(Spalte „Quelle“)."
                + "".join(
                    f" {source.name}:{source.note}" for source in sources if source.note
                )
            )

        matched = sum(source.matched for source in sources)
        unmatched = sum(len(source.unmatched) for source in sources)

        if matched:
            status += f" {matched} Prüfungen übernommen."

        if unmatched:
            status += (
                f" {unmatched} gespeicherte Prüfungen passen zu keiner Erkennung "
                "(bleiben in der Prüfdatei erhalten)."
            )

        missing = sum(source.missing for source in sources)

        if missing:
            status += (
                f" {missing} Erkennungen ohne auffindbare WAV-Datei "
                "(„WAV-Ordner …“ wählen)."
            )

        status += self.location_note()
        status += self.plausibility_note()

        self.status_label.setText(status)

        if self.summary_window is not None:
            self.refresh_summary()

    def read_csv_source(self, filename, ask=True):
        """
        Eine CSV einlesen (BirdNET oder BTO), Prüfungen und Standorte dazu
        laden, fehlende WAV-Dateien suchen. None bei einem Fehler (mit Meldung).
        """

        try:
            raw = read_detection_csv(filename)
        except Exception as e:
            QMessageBox.critical(
                self,
                "Fehler beim Öffnen",
                "Die CSV-Datei konnte nicht geöffnet werden:\n\n"
                + filename + "\n\n" + str(e),
            )
            return None

        # Export der BTO Acoustic Pipeline -> BirdNET-Spalten
        note = ""
        label = "BirdNET"

        if all(c not in raw.columns for c in REQUIRED_COLUMNS) and is_bto_export(raw):

            raw, segment, without_start, untranslated = convert_bto_export(raw)
            label = "BTO"
            note = f" BTO-Export, Segmentlänge {de_number(segment)} s."

            if untranslated:
                note += (
                    " Ohne deutschen Namen (artnamen_de.csv): "
                    + ", ".join(untranslated) + "."
                )

            if without_start:
                note += (
                    f" {without_start} Erkennungen ohne Startzeit "
                    "(kein AudioMoth-Dateiname) – Wiedergabe ab Dateibeginn."
                )

        # Raven-Selection-Table (BirdNET-Analyzer) -> BirdNET-Spalten
        elif any(c not in raw.columns for c in REQUIRED_COLUMNS) and is_raven_table(raw):

            nearby = scientific_names_nearby(os.path.dirname(filename), exclude=[filename])
            raw, unmapped = convert_raven_table(raw, filename, nearby)
            # BirdNET-Ergebnisse: Beschriftungen wie bei der BirdNET-CSV
            note = " Raven-Selection-Table von BirdNET."

            if unmapped:
                shown = ", ".join(unmapped[:8]) + (" …" if len(unmapped) > 8 else "")
                note += (
                    f" Ohne wissenschaftlichen Namen ({len(unmapped)} Arten, "
                    f"keine Referenz von xeno-canto): {shown}. Abhilfe: die "
                    "BirdNET-CSV derselben Analyse in denselben Ordner legen "
                    "oder die Art in artnamen_de.csv ergänzen."
                )

        missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]

        if missing:
            QMessageBox.critical(
                self,
                "Fehlende Spalten",
                os.path.basename(filename) + ":\n\n"
                "Folgende Spalten fehlen:\n\n" + "\n".join(missing)
                + "\n\nUnterstützt werden BirdNET-CSV (CombinedTable), "
                "Raven-Selection-Tables von BirdNET-Analyzer und Exporte "
                "der BTO Acoustic Pipeline.",
            )
            return None

        source = CsvSource(filename, label)
        source.note = note

        # Schlüssel vor dem Auflösen/Umhängen der Pfade bilden
        source.keys = review_keys_from_dataframe(raw)
        source.key_files = [key[0] for key in source.keys]
        source.raw = raw.reset_index(drop=True)
        source.df = self.prepare_dataframe(raw, filename)
        source.df[SOURCE_COLUMN] = source.name

        # Gespeicherte Prüfungen übernehmen
        review_path = review_file_path(filename)
        source.matched, source.unmatched, review_ok = self.load_reviews(
            source.df, source.keys, review_path
        )
        source.review_path = review_path if review_ok else None

        # Gespeicherte Standorte der Recorder
        try:
            source.locations = read_location_file(location_file_path(filename))
        except (OSError, ValueError) as e:
            source.locations = {}
            source.location_ok = False
            QMessageBox.warning(
                self,
                "Standortdatei nicht lesbar",
                "Die gespeicherten Standorte konnten nicht gelesen werden:\n\n"
                + location_file_path(filename) + "\n\n" + str(e) + "\n\n"
                "Neue Standorte werden nicht in diese Datei gespeichert.",
            )

        # Fehlende WAV-Dateien suchen bzw. nach dem Speicherort fragen
        source.missing = self.relocate_missing_wavs(
            source.df, os.path.dirname(os.path.abspath(filename)), ask=ask
        )

        return source

    def update_window_title(self):

        names = [source.name for source in self.sources]

        if not names:
            self.setWindowTitle("Gegenhörer")
        elif len(names) == 1:
            self.setWindowTitle(f"Gegenhörer – {names[0]}")
        else:
            self.setWindowTitle(
                f"Gegenhörer – {names[0]} + {len(names) - 1} weitere"
            )

    def source_of_row(self, row):
        """CsvSource einer Zeile von self.df (oder None)."""

        for source in self.sources:
            if source.start <= row < source.stop:
                return source

        return None

    @staticmethod
    def prepare_dataframe(df, csv_filename):

        df = df[REQUIRED_COLUMNS].copy()

        # Relative Dateipfade relativ zur CSV-Datei auflösen
        csv_directory = os.path.dirname(os.path.abspath(csv_filename))

        def resolve(value):
            if pd.isna(value):
                return ""
            value = str(value)
            if os.path.isabs(value):
                return value
            return os.path.normpath(os.path.join(csv_directory, value))

        # Je WAV-Datei nur einmal (viele Erkennungen je Datei)
        df["File"] = map_unique(df["File"], resolve)

        # AudioMoth-Dateizeit (ISO-Format -> auch als Text korrekt sortierbar)
        codes, files = pd.factorize(df["File"])
        times = (
            extract_audiomoth_datetimes(pd.Series(files, dtype=object))
            .dt.strftime("%Y-%m-%d %H:%M:%S")
            .fillna("")
            .to_numpy(dtype=object)
        )
        df["File datetime"] = times[codes]

        # Numerische Spalten absichern
        for column in NUMERIC_COLUMNS:
            df[column] = pd.to_numeric(df[column], errors="coerce")

        # Prüfspalten (leer = ungeprüft)
        for column in REVIEW_COLUMNS:
            df[column] = ""

        # Werden nach dem Laden gefüllt (Quelle, Recorder, Sonne)
        df[SOURCE_COLUMN] = os.path.splitext(os.path.basename(csv_filename))[0]
        df[RECORDER_COLUMN] = ""
        df[SUN_COLUMN] = ""
        df[SOURCE_INDEX_COLUMN] = 0

        for column in SUN_COLUMNS:
            df[column] = np.nan if column.startswith("Min.") else pd.NaT

        return df[DISPLAY_COLUMNS + SUN_COLUMNS + [SOURCE_INDEX_COLUMN]].reset_index(drop=True)

    # --------------------------------------------------------
    # Tabelle laden
    # --------------------------------------------------------

    def load_table(self):

        old_model = self.proxy_model.sourceModel()

        model = PandasModel(
            self.df,
            self,
            editable_columns=[CORRECTED_COLUMN, NOTE_COLUMN],
            status_column=REVIEW_COLUMN,
        )
        model.valueChanged.connect(self.review_value_changed)

        # Erst die alte Tabelle lösen, Spalten und Sortierung (ursprüngliche
        # CSV-Reihenfolge) setzen – dann wird die neue nur einmal gefiltert
        self.proxy_model.setSourceModel(None)

        columns = self.df.columns
        self.proxy_model.set_columns(
            [columns.get_loc("Common name"), columns.get_loc(CORRECTED_COLUMN)],
            columns.get_loc(REVIEW_COLUMN),
            columns.get_loc("Confidence"),
        )
        self.proxy_model.sort(-1)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.proxy_model.setSourceModel(model)

        if old_model is not None:
            old_model.deleteLater()

        # Auswahlliste für „Korrigierte Art“
        self.species_delegate.species = sorted(
            (
                {str(name) for name in pd.unique(self.df["Common name"].dropna())}
                | set(pd.unique(self.df[CORRECTED_COLUMN]))
            )
            - {""}
        )
        self.table.setItemDelegateForColumn(
            columns.get_loc(CORRECTED_COLUMN), self.species_delegate
        )
        self.table.setItemDelegateForColumn(
            columns.get_loc(NOTE_COLUMN), self.note_delegate
        )

        self.spectrogram_row = None
        self.spectrogram.clear()

        # Bei „beste N je Art“ nach Art sortieren, beste zuerst
        if self.proxy_model.top_n():
            self.table.sortByColumn(columns.get_loc("Common name"), Qt.AscendingOrder)

        # Spaltenbreiten
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(self.df.columns.get_loc("File"), 450)
        self.table.setColumnWidth(self.df.columns.get_loc("Common name"), 180)
        self.table.setColumnWidth(self.df.columns.get_loc(REVIEW_COLUMN), 100)
        self.table.setColumnWidth(self.df.columns.get_loc(CORRECTED_COLUMN), 150)
        self.table.setColumnWidth(self.df.columns.get_loc(NOTE_COLUMN), 200)

        self.update_column_visibility()
        self.apply_plausibility()
        self.update_filter_choices()

    def top_filter_changed(self, _index=None):
        """Nur die besten N je Art: dann nach Art sortieren, beste zuerst."""

        count = self.top_filter.currentData() or 0
        self.proxy_model.set_top_n(count)

        if count and self.proxy_model.sourceModel() is not None and not self.df.empty:
            column = self.df.columns.get_loc("Common name")
            self.table.sortByColumn(column, Qt.AscendingOrder)

    def update_column_visibility(self):
        """Interne Spalten ausblenden, Quelle/Recorder/Sonne nur wenn sinnvoll."""

        if self.df.empty:
            return

        columns = self.df.columns

        for column in SUN_COLUMNS + [SOURCE_INDEX_COLUMN]:
            self.table.setColumnHidden(columns.get_loc(column), True)

        self.table.setColumnHidden(columns.get_loc(SOURCE_COLUMN), len(self.sources) < 2)
        self.table.setColumnHidden(
            columns.get_loc(RECORDER_COLUMN), self.df[RECORDER_COLUMN].nunique() < 2
        )
        self.table.setColumnHidden(
            columns.get_loc(SUN_COLUMN), not (self.df[SUN_COLUMN] != "").any()
        )
