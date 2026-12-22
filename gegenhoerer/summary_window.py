# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Dialog Artenliste und Fenster Artenübersicht."""

import html
import os

import pandas as pd
from PyQt5.QtCore import (
    QAbstractTableModel,
    QMimeData,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .constants import SORT_ROLE
from .helpers import german_sort_key, safe_folder_name
from .spectrogram import TEXT_SECONDARY_COLOR
from .summary import (
    EVIDENCE_COLORS,
    EVIDENCE_ORDER,
    PLAUSIBILITY_COLOR,
    SUMMARY_COLUMNS,
    SUMMARY_TOOLTIPS,
    SpeciesSummaryCache,
    builtin_species_groups,
    builtin_species_list,
    is_groups_only,
    format_summary_value,
    read_species_groups,
    read_species_list,
    summary_as_text,
    write_summary_csv,
)
from .table import ConfidenceRangeWidget


# ============================================================
# Artenliste (Plausibilität)
# ============================================================

PLAUSIBILITY_OFF = "off"
PLAUSIBILITY_BUILTIN = "builtin"
PLAUSIBILITY_FILES = "files"
PLAUSIBILITY_DEFAULT = PLAUSIBILITY_BUILTIN

BUILTIN_LIST_LABEL = "artnamen_de.csv, eingebaut"


def load_allowed_species(mode, files):
    """
    Artenliste nach Einstellung laden.

    Rückgabe: (Schlüsselmenge oder None = keine Prüfung, Bezeichnung, Fehler).
    Eine leere Liste schaltet die Prüfung ab – sonst wäre jede Art markiert.
    """

    if mode == PLAUSIBILITY_OFF:
        return None, "", []

    if mode == PLAUSIBILITY_BUILTIN:
        allowed = builtin_species_list()
        return (allowed or None), BUILTIN_LIST_LABEL, (
            [] if allowed else ["artnamen_de.csv fehlt oder ist leer."]
        )

    keys = set()
    errors = []

    for path in files:
        try:
            keys |= read_species_list(path)
        except OSError as e:
            errors.append(f"{os.path.basename(path)}: {e.strerror or e}")

    label = ", ".join(os.path.basename(path) for path in files)

    if not keys:
        if files and not errors and not all(map(is_groups_only, files)):
            errors.append("In den gewählten Dateien wurden keine Arten gefunden.")
        return None, label, errors

    return keys, label, errors


BUILTIN_GROUPS_LABEL = "Vogelgruppen aus artnamen_de.csv"


def load_species_groups(mode, files):
    """
    Gruppen für das Diagramm „Aktivität je Gruppe und Art“.

    Rückgabe: ({species_key: [Gruppe, …]}, Bezeichnung). Gruppen aus den
    gewählten Artenlisten („# Gruppe: …“ oder Spalte „Gruppe“); haben sie
    keine, die Abschnitte von artnamen_de.csv (Vogelgruppen).
    """

    if mode == PLAUSIBILITY_FILES:
        groups = {}
        sources = []
        for path in files:
            try:
                found = read_species_groups(path)
            except OSError:
                continue
            if found:
                sources.append(os.path.basename(path))
            for key, names in found.items():
                target = groups.setdefault(key, [])
                target.extend(name for name in names if name not in target)
        if groups:
            return groups, ", ".join(sources)

    return builtin_species_groups(), BUILTIN_GROUPS_LABEL


class SpeciesListDialog(QDialog):
    """Auswahl der Artenliste für die Plausibilitätsprüfung."""

    def __init__(self, mode, files, preview=None, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Artenliste für die Plausibilitätsprüfung")
        self.resize(620, 480)
        self.preview = preview

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Erkennungen von Arten, die nicht auf der Artenliste stehen, werden "
            "in der Tabelle mit ⚠ markiert – meist Fehlbestimmungen, z. B. "
            "nordamerikanische Arten, wenn BirdNET ohne Ortsfilter lief."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.off_radio = QRadioButton("Keine Prüfung")
        self.builtin_radio = QRadioButton(
            f"Eingebaute Liste: artnamen_de.csv ({len(builtin_species_list())} Einträge – "
            "Vögel Europas, häufige Säugetiere, Amphibien, Heuschrecken)"
        )
        self.files_radio = QRadioButton("Eigene Artenliste(n):")

        self.group = QButtonGroup(self)
        for radio in (self.off_radio, self.builtin_radio, self.files_radio):
            self.group.addButton(radio)
            layout.addWidget(radio)

        self.file_list = QListWidget()
        for path in files:
            self.file_list.addItem(path)
        layout.addWidget(self.file_list)

        self.add_button = QPushButton("Hinzufügen …")
        self.remove_button = QPushButton("Entfernen")
        self.add_button.clicked.connect(self.add_files)
        self.remove_button.clicked.connect(self.remove_file)

        file_buttons = QHBoxLayout()
        file_buttons.addWidget(self.add_button)
        file_buttons.addWidget(self.remove_button)
        file_buttons.addStretch()
        layout.addLayout(file_buttons)

        hint = QLabel(
            "Eine passende Liste für Ort und Jahreszeit erzeugt BirdNET-Analyzer "
            "(Artenliste für Koordinaten und Kalenderwoche). Mehrere Dateien "
            "werden zusammengefasst, z. B. für mehrere Wochen.\n"
            "Format: eine Art pro Zeile – „Strix aluco_Waldkauz“ (BirdNET), nur "
            "der wissenschaftliche Name oder eine CSV mit dem wissenschaftlichen "
            "Namen in der ersten Spalte."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)

        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        {
            PLAUSIBILITY_OFF: self.off_radio,
            PLAUSIBILITY_FILES: self.files_radio,
        }.get(mode, self.builtin_radio).setChecked(True)

        self.group.buttonToggled.connect(lambda *_args: self.update_preview())
        self.update_preview()

    def mode(self):
        if self.off_radio.isChecked():
            return PLAUSIBILITY_OFF
        if self.files_radio.isChecked():
            return PLAUSIBILITY_FILES
        return PLAUSIBILITY_BUILTIN

    def files(self):
        return [self.file_list.item(i).text() for i in range(self.file_list.count())]

    def add_files(self):

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Artenliste wählen",
            os.path.dirname(self.files()[-1]) if self.files() else "",
            "Artenlisten (*.txt *.csv);;Alle Dateien (*)",
        )

        for path in paths:
            if path not in self.files():
                self.file_list.addItem(path)

        if paths:
            self.files_radio.setChecked(True)

        self.update_preview()

    def remove_file(self):

        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))

        self.update_preview()

    def update_preview(self):

        files_mode = self.files_radio.isChecked()
        self.file_list.setEnabled(files_mode)
        self.add_button.setEnabled(True)
        self.remove_button.setEnabled(files_mode)

        allowed, _label, errors = load_allowed_species(self.mode(), self.files())

        lines = list(errors)

        if self.mode() != PLAUSIBILITY_OFF and allowed:
            lines.insert(0, f"{len(allowed)} Arten auf der Liste.")

        if self.preview is not None:
            text = self.preview(allowed)
            if text:
                lines.append(text)

        self.preview_label.setText("\n".join(lines))


# ============================================================
# Artenübersicht
# ============================================================

SUMMARY_NUMBER_COLUMNS = {
    "Erkennungen", "bestätigt", "unsicher", "ungeprüft", "falsch", "Nächte",
    "Max. Confidence",
}


def same_value(a, b):
    """Gleicher Wert in der Artenübersicht (fehlende Werte wie NaN/NaT sind gleich)."""

    if a is b:
        return True

    try:
        if a == b:
            return True
    except (TypeError, ValueError):
        return False

    return bool(pd.isna(a) and pd.isna(b))


class SummaryModel(QAbstractTableModel):
    """Tabellenmodell der Artenübersicht (Werte aus species_summary)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary = pd.DataFrame(columns=SUMMARY_COLUMNS)
        self._values = [[] for _ in SUMMARY_COLUMNS]
        self._texts = [[] for _ in SUMMARY_COLUMNS]

    def set_summary(self, summary):
        """
        Neue Artenübersicht übernehmen.

        Bleiben die Arten dieselben – der Normalfall nach einer Prüfung –,
        werden nur die geänderten Zeilen neu formatiert und gemeldet; neue
        Arten werden eingefügt, weggefallene entfernt. Auswahl, Sortierung
        und Bildlauf im Fenster bleiben so erhalten.

        Rückgabe: Modellzeilen, die neu oder geändert sind; None, wenn das
        Modell ganz neu aufgebaut wurde.
        """

        summary = summary.reset_index(drop=True)
        # Spaltenweise als Listen: data() wird beim Zeichnen sehr oft gerufen
        values = [summary[column].tolist() for column in SUMMARY_COLUMNS]
        names, old = values[0], self._values[0]
        new_names, old_names = set(names), set(old)

        if (
            not old
            or len(new_names) != len(names)
            or len(old_names) != len(old)
            or [name for name in old if name in new_names]
            != [name for name in names if name in old_names]
        ):
            text = summary_as_text(summary)
            self.beginResetModel()
            self.summary = summary
            self._values = values
            self._texts = [text[column].tolist() for column in SUMMARY_COLUMNS]
            self.endResetModel()
            return None

        def texts(row):
            return [
                format_summary_value(column, values[number][row])
                for number, column in enumerate(SUMMARY_COLUMNS)
            ]

        # Weggefallene Arten entfernen (von hinten, damit die Zeilen stimmen)
        for row in reversed(range(len(old))):
            if old[row] not in new_names:
                self.beginRemoveRows(QModelIndex(), row, row)
                for column in range(len(SUMMARY_COLUMNS)):
                    del self._values[column][row]
                    del self._texts[column][row]
                self.endRemoveRows()

        # Übrig ist dieselbe Reihenfolge wie in summary: neue Arten an ihrer
        # Stelle einfügen, bei den übrigen geänderte Werte merken
        current = self._values[0]
        inserted, changed = [], []

        for row, name in enumerate(names):
            if row < len(current) and current[row] == name:
                if not all(
                    same_value(self._values[column][row], values[column][row])
                    for column in range(1, len(SUMMARY_COLUMNS))
                ):
                    changed.append(row)
                continue

            self.beginInsertRows(QModelIndex(), row, row)
            for column, text in enumerate(texts(row)):
                self._values[column].insert(row, values[column][row])
                self._texts[column].insert(row, text)
            self.endInsertRows()
            inserted.append(row)

        for row in changed:
            for column, text in enumerate(texts(row)):
                self._texts[column][row] = text

        self.summary = summary
        self._values = values

        last = len(SUMMARY_COLUMNS) - 1
        for row in changed:
            self.dataChanged.emit(self.index(row, 0), self.index(row, last))

        return sorted(inserted + changed)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._values[0])

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(SUMMARY_COLUMNS)

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        row, column = index.row(), index.column()
        name = SUMMARY_COLUMNS[column]
        value = self._values[column][row]
        text = self._texts[column][row]

        if role == Qt.DisplayRole:
            if name == "Hinweis" and text:
                return "⚠ " + text
            return text

        if role == SORT_ROLE:
            if name == "Art":
                return german_sort_key(value)
            if name == "Nachweis":
                return EVIDENCE_ORDER.get(value, len(EVIDENCE_ORDER))
            if name in ("Erster Nachweis", "Letzter Nachweis"):
                return None if pd.isna(value) else float(value.timestamp())
            if name in SUMMARY_NUMBER_COLUMNS:
                return None if pd.isna(value) else float(value)
            return text.casefold()

        if role == Qt.ForegroundRole:
            if name == "Nachweis":
                color = EVIDENCE_COLORS.get(value)
                return QColor(color) if color else QColor(TEXT_SECONDARY_COLOR)
            if name == "Hinweis" and text:
                return QColor(PLAUSIBILITY_COLOR)

        if role == Qt.FontRole and name == "Wissenschaftlicher Name":
            font = QFont()
            font.setItalic(True)
            return font

        if role == Qt.TextAlignmentRole:
            if name in SUMMARY_NUMBER_COLUMNS:
                return Qt.AlignRight | Qt.AlignVCenter
            return Qt.AlignLeft | Qt.AlignVCenter

        if role == Qt.ToolTipRole and name == "Art":
            return "Doppelklick zeigt die Erkennungen dieser Art in der Tabelle"

        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if orientation != Qt.Horizontal:
            return str(section + 1) if role == Qt.DisplayRole else None

        if role == Qt.DisplayRole:
            return SUMMARY_COLUMNS[section]

        if role == Qt.ToolTipRole:
            return SUMMARY_TOOLTIPS.get(SUMMARY_COLUMNS[section])

        return None


class SpeciesSummaryWindow(QMainWindow):
    """
    Artenübersicht als eigenes Fenster: eine Zeile pro Art, für die
    Ergebnistabelle im Gutachten. Wird bei jeder Prüfung aktualisiert.
    """

    speciesActivated = pyqtSignal(str)

    def __init__(self, qsettings, parent=None):
        super().__init__(parent, Qt.Window)

        self.setWindowTitle("Artenübersicht")
        self.resize(1400, 650)

        self.qsettings = qsettings
        self.dataframe = None
        self.summary_cache = None   # SpeciesSummaryCache für dataframe
        self.allowed = None
        self.list_label = ""
        self.csv_path = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # Optionen
        options = QHBoxLayout()

        def setting(key, default):
            return self.qsettings.value("summary/" + key, default, type=type(default))

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setToolTip(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        )
        self.corrected_checkbox.setChecked(setting("use_corrected", True))

        self.non_species_checkbox = QCheckBox("Nicht-Vogel-Klassen ausblenden")
        self.non_species_checkbox.setToolTip("Motor, Sirene, Hund, menschliche Stimme …")
        self.non_species_checkbox.setChecked(setting("hide_non_species", True))

        self.rejected_checkbox = QCheckBox("Verworfene Arten ausblenden")
        self.rejected_checkbox.setToolTip("Arten, deren Erkennungen alle als falsch markiert sind")
        self.rejected_checkbox.setChecked(setting("hide_rejected", False))

        self.confidence_range = ConfidenceRangeWidget(
            setting("min_confidence", 0.0), setting("max_confidence", 1.0),
            tooltip="Gilt nicht für bestätigte Erkennungen.",
        )

        for checkbox in (
            self.corrected_checkbox, self.non_species_checkbox, self.rejected_checkbox
        ):
            checkbox.toggled.connect(self.options_changed)
            options.addWidget(checkbox)

        options.addSpacing(12)
        options.addWidget(self.confidence_range)
        options.addStretch()
        self.confidence_range.rangeChanged.connect(self.options_changed)

        layout.addLayout(options)

        # Tabelle
        self.model = SummaryModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self.row_activated)
        self.table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        layout.addWidget(self.table)

        # Zusammenfassung und Export
        bottom = QHBoxLayout()

        self.info_label = QLabel("")
        bottom.addWidget(self.info_label, 1)

        copy_button = QPushButton("Kopieren")
        copy_button.setToolTip(
            "Tabelle in die Zwischenablage – lässt sich als Tabelle in Word\n"
            "oder Excel einfügen (Reihenfolge wie angezeigt)"
        )
        copy_button.clicked.connect(self.copy_to_clipboard)

        save_button = QPushButton("Als CSV speichern …")
        save_button.setToolTip("CSV für Excel: Semikolon, Dezimalkomma, UTF-8")
        save_button.clicked.connect(self.save_csv)

        bottom.addWidget(copy_button)
        bottom.addWidget(save_button)
        layout.addLayout(bottom)

    # --------------------------------------------------------

    def set_data(self, dataframe, allowed, list_label, csv_path):
        """
        Übersicht für dataframe zeigen. Ist es derselbe DataFrame wie zuletzt,
        werden nur die mit rows_changed gemeldeten Zeilen neu berechnet.
        """

        if dataframe is not self.dataframe:
            self.summary_cache = None

        self.dataframe = dataframe
        self.allowed = allowed
        self.list_label = list_label
        self.csv_path = csv_path
        self.refresh()

    def rows_changed(self, rows):
        """
        Prüfung oder korrigierte Art dieser Zeilen (Positionen im DataFrame)
        hat sich geändert; berechnet wird beim nächsten set_data/refresh.
        """

        if self.summary_cache is not None:
            self.summary_cache.rows_changed(rows)

    def invalidate(self):
        """Andere Spalten des DataFrames geändert (z. B. WAV-Pfade): alles neu berechnen."""
        self.summary_cache = None

    def options_changed(self, *_args):

        for key, value in (
            ("use_corrected", self.corrected_checkbox.isChecked()),
            ("hide_non_species", self.non_species_checkbox.isChecked()),
            ("hide_rejected", self.rejected_checkbox.isChecked()),
            ("min_confidence", round(self.confidence_range.minimum(), 2)),
            ("max_confidence", round(self.confidence_range.maximum(), 2)),
        ):
            self.qsettings.setValue("summary/" + key, value)

        self.refresh()

    def summary(self):

        if self.dataframe is None or self.dataframe.empty:
            return pd.DataFrame(columns=SUMMARY_COLUMNS)

        if self.summary_cache is None:
            self.summary_cache = SpeciesSummaryCache(self.dataframe)

        return self.summary_cache.summary(
            use_corrected=self.corrected_checkbox.isChecked(),
            min_confidence=self.confidence_range.minimum(),
            max_confidence=self.confidence_range.maximum(),
            hide_non_species=self.non_species_checkbox.isChecked(),
            hide_rejected=self.rejected_checkbox.isChecked(),
            allowed=self.allowed,
        )

    def refresh(self):

        summary = self.summary()
        changed = self.model.set_summary(summary)

        if changed is None:
            self.table.resizeColumnsToContents()
            self.table.setColumnWidth(0, max(self.table.columnWidth(0), 160))
        else:
            # Alle Zeilen neu zu vermessen kostet bei vielen Arten spürbar Zeit
            self.widen_columns(changed)

        counts = summary["Nachweis"].value_counts()
        parts = [f"{len(summary)} Arten"]
        parts += [
            f"{counts.get(evidence, 0)} {evidence}"
            for evidence in EVIDENCE_ORDER
        ]

        implausible = int((summary["Hinweis"] != "").sum())

        if self.allowed is not None:
            parts.append(f"⚠ {implausible} nicht auf der Artenliste ({self.list_label})")
        else:
            parts.append("keine Artenliste")

        self.info_label.setText(" · ".join(parts))

    def widen_columns(self, rows):
        """Spalten verbreitern, in die ein Wert der Modellzeilen rows nicht passt."""

        if not rows:
            return

        model, metrics = self.model, self.table.fontMetrics()
        # Wie QTableView.sizeHintForColumn: Breite laut Delegate, plus Gitterlinie
        grid = 1 if self.table.showGrid() else 0

        for column in range(model.columnCount()):
            # Nur die Zelle mit dem breitesten Text über den Delegate vermessen
            widest = max(rows, key=lambda row: metrics.horizontalAdvance(
                model.data(model.index(row, column)) or ""
            ))
            needed = self.table.sizeHintForIndex(
                self.proxy.mapFromSource(model.index(widest, column))
            ).width() + grid
            if needed > self.table.columnWidth(column):
                self.table.setColumnWidth(column, needed)

    def visible_summary(self):
        """Angezeigte Zeilen in der angezeigten Reihenfolge."""

        rows = [
            self.proxy.mapToSource(self.proxy.index(i, 0)).row()
            for i in range(self.proxy.rowCount())
        ]

        return self.model.summary.iloc[rows]

    def row_activated(self, index):
        row = self.proxy.mapToSource(index).row()
        self.speciesActivated.emit(str(self.model.summary.at[row, "Art"]))

    def copy_to_clipboard(self):

        text = summary_as_text(self.visible_summary())

        tsv = "\n".join(
            ["\t".join(text.columns)]
            + ["\t".join(row) for row in text.itertuples(index=False)]
        )

        cells = lambda values, tag: "".join(
            f"<{tag}>{html.escape(str(v))}</{tag}>" for v in values
        )
        table_html = (
            "<table border=\"1\" cellspacing=\"0\" cellpadding=\"3\">"
            f"<tr>{cells(text.columns, 'th')}</tr>"
            + "".join(f"<tr>{cells(row, 'td')}</tr>" for row in text.itertuples(index=False))
            + "</table>"
        )

        mime = QMimeData()
        mime.setText(tsv)
        mime.setHtml(table_html)
        QApplication.clipboard().setMimeData(mime)

        self.statusBar().showMessage(f"{len(text)} Arten in die Zwischenablage kopiert.", 4000)

    def save_csv(self):

        stem = (
            os.path.splitext(os.path.basename(self.csv_path))[0]
            if self.csv_path else "BirdNET"
        )
        directory = os.path.dirname(self.csv_path) if self.csv_path else ""

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Artenübersicht als CSV speichern",
            os.path.join(directory, f"Artenuebersicht_{safe_folder_name(stem)}.csv"),
            "CSV-Dateien (*.csv)",
        )

        if not filename:
            return

        try:
            write_summary_csv(self.visible_summary(), filename)
        except Exception as e:
            QMessageBox.critical(
                self, "Fehler",
                "Die Artenübersicht konnte nicht gespeichert werden:\n\n" + str(e),
            )
            return

        self.statusBar().showMessage("Gespeichert: " + filename, 6000)
