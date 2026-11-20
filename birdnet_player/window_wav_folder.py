"""Fehlende WAV-Dateien suchen und den WAV-Ordner wählen."""

import os

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

from .wav_files import build_wav_index, file_missing, find_in_wav_index


class WavFolderMixin:
    """
    Fehlende WAV-Dateien suchen und den WAV-Ordner wählen.

    Teil von BirdNETPlayer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    # --------------------------------------------------------
    # WAV-Dateien suchen / neu zuordnen
    # --------------------------------------------------------

    @staticmethod
    def count_missing_files(df):

        if df.empty:
            return 0

        return int(df["File"].map(file_missing).sum())

    @staticmethod
    def apply_wav_index(df, index):
        """
        Ersetzt fehlende Pfade in df["File"] durch Treffer aus dem Index.
        Gibt die Anzahl der neu zugeordneten Erkennungen zurück.
        """

        if not index:
            return 0

        cache = {}

        def relocate(path):
            if not file_missing(path):
                return path
            if path not in cache:
                cache[path] = find_in_wav_index(path, index)
            return cache[path] or path

        old = df["File"]
        df["File"] = old.map(relocate)

        return int((df["File"] != old).sum())

    def last_wav_folder(self):
        return self.settings.value("last_wav_folder", "", type=str)

    def relocate_missing_wavs(self, df, csv_directory=None, ask=True):
        """
        Fehlende WAV-Dateien zuerst automatisch suchen (Ordner der CSV-Datei,
        zuletzt gewählter WAV-Ordner), danach optional nach dem Ordner fragen.
        """

        if not self.count_missing_files(df):
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:
            if csv_directory:
                self.apply_wav_index(df, build_wav_index(csv_directory, max_depth=3))

            last_folder = self.last_wav_folder()

            if last_folder and self.count_missing_files(df):
                self.apply_wav_index(df, build_wav_index(last_folder))
        finally:
            QApplication.restoreOverrideCursor()

        while ask:

            missing_mask = df["File"].map(file_missing)

            if not missing_mask.any():
                return

            answer = QMessageBox.question(
                self,
                "WAV-Dateien nicht gefunden",
                f"{df.loc[missing_mask, 'File'].nunique()} WAV-Datei(en) "
                f"({int(missing_mask.sum())} Erkennungen) wurden am angegebenen "
                "Speicherort nicht gefunden.\n\n"
                "Möchtest du den Ordner wählen, in dem die WAV-Dateien liegen?\n\n"
                "Unterordner werden mit durchsucht.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )

            if answer != QMessageBox.Yes:
                return

            if self.search_wav_folder(df, csv_directory) is None:
                return

    def search_wav_folder(self, df, start_directory=None):
        """
        Nach einem Ordner fragen und fehlende WAV-Dateien neu zuordnen.
        Gibt die Anzahl der Treffer zurück oder None bei Abbruch.
        """

        folder = QFileDialog.getExistingDirectory(
            self,
            "Ordner mit den WAV-Dateien wählen",
            self.last_wav_folder() or start_directory or "",
        )

        if not folder:
            return None

        QApplication.setOverrideCursor(Qt.WaitCursor)

        try:
            found = self.apply_wav_index(df, build_wav_index(folder))
        finally:
            QApplication.restoreOverrideCursor()

        if found:
            self.settings.setValue("last_wav_folder", folder)
        else:
            QMessageBox.information(
                self,
                "Keine Treffer",
                "Im gewählten Ordner wurden keine passenden WAV-Dateien "
                "gefunden:\n\n" + folder,
            )

        return found

    def choose_wav_folder(self):

        if self.df.empty:
            QMessageBox.information(
                self, "WAV-Ordner", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        if not self.count_missing_files(self.df):
            QMessageBox.information(
                self, "WAV-Ordner", "Alle WAV-Dateien wurden bereits gefunden."
            )
            return

        csv_directory = (
            os.path.dirname(os.path.abspath(self.csv_path)) if self.csv_path else None
        )

        found = self.search_wav_folder(self.df, csv_directory)

        if found is None:
            return

        # Tabelle aktualisieren, Sortierung und Filter bleiben erhalten
        model = self.proxy_model.sourceModel()

        if model is not None:
            model.set_column(self.df.columns.get_loc("File"), self.df["File"])

        # Ohne Ordner in der CSV (BTO) ergibt sich der Recorder erst jetzt
        self.update_recorders()
        self.update_sun_columns()

        self.status_label.setText(
            f"{found} Erkennungen neu zugeordnet. "
            f"Noch ohne WAV-Datei: {self.count_missing_files(self.df)}."
        )
