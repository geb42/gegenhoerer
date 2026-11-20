"""Datensatz-Export aus dem Hauptfenster."""

import os
import shutil
from datetime import datetime

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QFileDialog, QMessageBox, QProgressDialog

from .constants import CORRECTED_COLUMN
from .export import (
    CopyWorker,
    ExportDialog,
    build_excerpt_plan,
    build_export_plan,
    format_size,
    write_export_csv,
)
from .helpers import german_sort_key, safe_folder_name
from .location import location_file_path
from .review import DEFAULT_STATUSES, statuses_from_text, statuses_to_text
from .system import FILE_MANAGER_NAME, open_folder


class ExportMixin:
    """
    Datensatz-Export aus dem Hauptfenster.

    Teil von BirdNETPlayer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    # --------------------------------------------------------
    # Datensatz exportieren
    # --------------------------------------------------------

    def export_dataset(self):

        if self.df.empty:
            QMessageBox.information(
                self, "Exportieren", "Bitte zuerst eine CSV-Datei öffnen."
            )
            return

        if self.copy_worker is not None:
            QMessageBox.information(
                self, "Exportieren", "Es läuft bereits ein Export."
            )
            return

        # BirdNET-Arten und korrigierte Arten
        species = sorted(
            (
                set(self.df["Common name"].dropna().astype(str))
                | set(self.df[CORRECTED_COLUMN])
            )
            - {""},
            key=german_sort_key,
        )

        # Arten, die zum aktuellen Filter passen, vorauswählen
        filter_text = self.filter_edit.text().strip().lower()
        checked = {s for s in species if filter_text and filter_text in s.lower()}

        dialog = ExportDialog(
            self.df,
            species,
            checked,
            self,
            statuses=statuses_from_text(
                self.settings.value("export/statuses", "", type=str)
            ) or DEFAULT_STATUSES,
            use_corrected=self.settings.value("export/use_corrected", True, type=bool),
            # „🏆 je Art“ aus der Tabelle übernehmen
            top_n=self.proxy_model.top_n(),
            excerpts=self.settings.value("export/excerpts", False, type=bool),
            padding=self.settings.value("export/padding", 1.0, type=float),
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        self.settings.setValue("export/statuses", statuses_to_text(dialog.statuses()))
        self.settings.setValue("export/use_corrected", dialog.use_corrected())
        self.settings.setValue("export/excerpts", dialog.excerpts())
        self.settings.setValue("export/padding", dialog.padding())

        selected_species = dialog.selected_species()
        per_species = dialog.per_species_folders()
        excerpt_starts = None

        if dialog.excerpts():
            rows, copies, targets, excerpt_starts = build_excerpt_plan(
                self.df,
                selected_species,
                dialog.min_confidence(),
                per_species,
                dialog.statuses(),
                dialog.use_corrected(),
                dialog.top_n(),
                dialog.padding(),
                max_confidence=dialog.max_confidence(),
            )
        else:
            rows, copies, targets = build_export_plan(
                self.df,
                selected_species,
                dialog.min_confidence(),
                per_species,
                dialog.statuses(),
                dialog.use_corrected(),
                max_confidence=dialog.max_confidence(),
                top_n=dialog.top_n(),
            )

        if not copies:
            QMessageBox.information(
                self, "Exportieren", "Keine passenden Dateien gefunden."
            )
            return

        target_directory = QFileDialog.getExistingDirectory(
            self,
            "Zielordner für den Export wählen",
            os.path.dirname(self.csv_path) if self.csv_path else "",
        )

        if not target_directory:
            return

        # Nicht in einen Ordner kopieren, aus dem die Originale stammen
        target_abs = os.path.abspath(target_directory)
        sources = {os.path.abspath(os.path.dirname(item[0])) for item in copies}

        if not per_species and excerpt_starts is None and target_abs in sources:
            QMessageBox.warning(
                self,
                "Exportieren",
                "Der Zielordner enthält bereits Originaldateien.\n"
                "Bitte einen neuen, leeren Ordner wählen.",
            )
            return

        # Speicherplatz prüfen
        needed = 0 if excerpt_starts is not None else sum(
            os.path.getsize(item[0]) for item in copies if os.path.isfile(item[0])
        )

        try:
            free = shutil.disk_usage(target_directory).free
        except OSError:
            free = None

        if free is not None and needed > free:
            QMessageBox.critical(
                self,
                "Zu wenig Speicherplatz",
                f"Benötigt: {format_size(needed)}\n"
                f"Frei: {format_size(free)}",
            )
            return

        # CSV schreiben (Pfade relativ zum Zielordner), Prüfungen daneben
        csv_written = review_written = None

        if dialog.write_csv():

            csv_name = self.export_csv_name(
                selected_species, "Referenzen" if excerpt_starts is not None else "Export"
            )
            csv_written = os.path.join(target_directory, csv_name)

            try:
                review_written = write_export_csv(
                    self.raw_df, self.df, rows, targets, csv_written, self.locations,
                    excerpt_starts,
                )
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Fehler",
                    "Die CSV-Datei konnte nicht geschrieben werden:\n\n" + str(e),
                )
                return

        self.start_copy(
            copies, target_directory, len(rows), csv_written, review_written
        )

    @staticmethod
    def export_csv_name(species, kind="Export"):

        if len(species) == 1:
            label = safe_folder_name(species[0]).replace(" ", "_")
        else:
            label = f"{len(species)}_Arten"

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"BirdNET_{kind}_{label}_{stamp}.csv"

    def start_copy(
        self, copies, target_directory, detection_count, csv_written,
        review_written=None,
    ):

        progress = QProgressDialog(
            "Dateien werden kopiert …", "Abbrechen", 0, len(copies), self
        )
        progress.setWindowTitle("Exportieren")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        worker = CopyWorker(copies, target_directory, self)
        self.copy_worker = worker

        def on_progress(i, name):
            progress.setValue(i)
            if name:
                progress.setLabelText(f"Kopiere {i + 1}/{len(copies)}:\n{name}")

        def on_done(copied, skipped, errors):

            cancelled = worker._cancelled
            worker.wait()
            progress.close()
            worker.deleteLater()
            self.copy_worker = None

            excerpts = bool(copies) and len(copies[0]) == 4
            lines = [
                f"{detection_count} Erkennungen, {len(copies)} "
                + ("Ausschnitte" if excerpts else "Dateien"),
                ("Geschrieben" if excerpts else "Kopiert") + f": {copied}",
            ]

            if skipped:
                lines.append(f"Bereits vorhanden: {skipped}")

            if csv_written:
                lines.append(f"CSV: {os.path.basename(csv_written)}")

            if review_written:
                lines.append(f"Prüfungen: {os.path.basename(review_written)}")

            if csv_written and os.path.exists(location_file_path(csv_written)):
                lines.append(
                    f"Standorte: {os.path.basename(location_file_path(csv_written))}"
                )

            lines.append("")
            lines.append("Zielordner:\n" + target_directory)

            if cancelled:
                lines.insert(0, "Export abgebrochen.\n")

            if errors:
                lines.append(f"\n{len(errors)} Fehler:")
                lines.extend(errors[:10])
                if len(errors) > 10:
                    lines.append("…")

            box = QMessageBox(self)
            box.setWindowTitle("Export")
            box.setIcon(QMessageBox.Warning if errors or cancelled else QMessageBox.Information)
            box.setText("\n".join(lines))
            finder_button = box.addButton(f"Im {FILE_MANAGER_NAME} zeigen", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec_()

            if box.clickedButton() == finder_button:
                try:
                    open_folder(target_directory)
                except Exception as e:
                    QMessageBox.warning(
                        self, f"{FILE_MANAGER_NAME} konnte nicht geöffnet werden", str(e)
                    )

            self.status_label.setText(
                f"Export: {copied} Dateien nach {target_directory} kopiert."
            )

        worker.progress.connect(on_progress)
        worker.done.connect(on_done)
        progress.canceled.connect(worker.cancel)

        worker.start()
