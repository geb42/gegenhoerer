"""Tabelle: Datenmodell, Filter, Editoren und Tabellenansicht."""

import numpy as np
import pandas as pd
from PyQt5.QtCore import (
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    pyqtSignal,
)
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QStyledItemDelegate,
    QTableView,
    QWidget,
)

from .constants import (
    NAVIGATION_KEYS,
    REVIEW_COLORS,
    REVIEW_DISPLAY,
    REVIEW_KEYS,
    REVIEW_SORT_ORDER,
    SORT_ROLE,
)
from .csv_import import is_missing
from .location import SUNRISE_COLUMN, SUNSET_COLUMN, SUN_AFTER_SUNSET_COLUMN, SUN_COLUMN
from .summary import PLAUSIBILITY_COLOR


# ============================================================
# Pandas Table Model
# ============================================================

class PandasModel(QAbstractTableModel):
    """
    Schlankes Tabellenmodell.

    Die Werte werden einmalig spaltenweise als Python-Listen abgelegt,
    statt bei jedem Zeichnen einer Zelle DataFrame.iloc aufzurufen.
    Sortiert wird über den QSortFilterProxyModel mit SORT_ROLE.

    Nur die Prüfspalten sind änderbar; jede Änderung wird über
    valueChanged(row, column, value) gemeldet.
    """

    valueChanged = pyqtSignal(int, int, str)

    def __init__(self, dataframe, parent=None, editable_columns=(), status_column=None):
        super().__init__(parent)

        self._headers = [str(c) for c in dataframe.columns]
        self._columns = [dataframe[c].tolist() for c in dataframe.columns]
        self._row_count = len(dataframe)

        # Per Doppelklick bearbeitbar
        self._editable = {
            self._headers.index(c) for c in editable_columns if c in self._headers
        }

        # Prüfstatus: wird über Tasten/Buttons gesetzt, nicht im Editor
        self._status = (
            self._headers.index(status_column)
            if status_column in self._headers
            else None
        )

        self._writable = set(self._editable)

        if self._status is not None:
            self._writable.add(self._status)

        # Sonne: sortiert nach Minuten seit Sonnenuntergang, Tooltip mit
        # Untergang und Aufgang
        self._sun = self._headers.index(SUN_COLUMN) if SUN_COLUMN in self._headers else None
        self._sun_sort = (
            self._headers.index(SUN_AFTER_SUNSET_COLUMN)
            if SUN_AFTER_SUNSET_COLUMN in self._headers else None
        )
        self._sun_times = [
            self._headers.index(c) for c in (SUNSET_COLUMN, SUNRISE_COLUMN)
            if c in self._headers
        ]

        # Markierung „⚠ nicht auf der Artenliste“ (Plausibilität)
        self._flag_column = None
        self._flagged = frozenset()
        self._flag_tooltip = ""

    def set_flags(self, column, rows, tooltip=""):
        """Zeilen markieren, deren Art nicht auf der Artenliste steht."""

        self._flag_column = column
        self._flagged = frozenset(rows)
        self._flag_tooltip = tooltip

        if self._row_count and column is not None:
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

    def is_flagged(self, row):
        return row in self._flagged

    def flagged_count(self):
        return len(self._flagged)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._row_count

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._columns)

    def raw_value(self, row, column):
        return self._columns[column][row]

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        column = index.column()
        value = self._columns[column][index.row()]

        if column == self._flag_column and index.row() in self._flagged:
            if role == Qt.DisplayRole:
                return "⚠ " + ("" if is_missing(value) else str(value))
            if role == Qt.ForegroundRole:
                return QColor(PLAUSIBILITY_COLOR)
            if role == Qt.ToolTipRole:
                return self._flag_tooltip

        if role == Qt.DisplayRole:
            if column == self._status:
                return REVIEW_DISPLAY.get(value, value)
            return "" if is_missing(value) else str(value)

        if role == Qt.EditRole:
            return "" if is_missing(value) else str(value)

        if role == SORT_ROLE:
            if column == self._status:
                return REVIEW_SORT_ORDER.get(value, len(REVIEW_SORT_ORDER))
            if column == self._sun and self._sun_sort is not None:
                value = self._columns[self._sun_sort][index.row()]
            # None landet beim Sortieren immer am Ende
            return None if is_missing(value) else value

        if role == Qt.ForegroundRole and column == self._status:
            color = REVIEW_COLORS.get(value)
            return QColor(color) if color else None

        if role == Qt.ToolTipRole and column in self._editable and value:
            return str(value)

        if role == Qt.ToolTipRole and column == self._sun and value and len(self._sun_times) == 2:
            sunset, sunrise = (self._columns[c][index.row()] for c in self._sun_times)
            parts = []
            if not pd.isna(sunset):
                parts.append(f"Sonnenuntergang {sunset:%d.%m. %H:%M}")
            if not pd.isna(sunrise):
                parts.append(f"Sonnenaufgang {sunrise:%d.%m. %H:%M}")
            return "\n".join(parts) + "\n(Uhrzeit wie in den Dateinamen)"

        if role == Qt.TextAlignmentRole:
            return Qt.AlignLeft | Qt.AlignVCenter

        return None

    def flags(self, index):

        flags = super().flags(index)

        if index.isValid() and index.column() in self._editable:
            flags |= Qt.ItemIsEditable

        return flags

    def setData(self, index, value, role=Qt.EditRole):

        if (
            role != Qt.EditRole
            or not index.isValid()
            or index.column() not in self._writable
        ):
            return False

        row, column = index.row(), index.column()
        value = "" if value is None else str(value).strip()

        if self._columns[column][row] == value:
            return True

        self._columns[column][row] = value
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        self.valueChanged.emit(row, column, value)

        return True

    def set_values(self, changes):
        """
        Mehrere Werte auf einmal setzen, ohne valueChanged je Zelle
        (Sammelbewertung, Rückgängig). changes: [(Zeile, Spalte, Wert)].
        """

        columns = set()

        for row, column, value in changes:
            self._columns[column][row] = value
            columns.add(column)

        for column in columns:
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

    def set_column(self, column, values):
        """Werte einer Spalte ersetzen (z. B. neu zugeordnete WAV-Pfade)."""

        self._columns[column] = list(values)

        if self._row_count:
            self.dataChanged.emit(
                self.index(0, column),
                self.index(self._row_count - 1, column),
            )

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if orientation == Qt.Horizontal and role == Qt.ToolTipRole:
            if section == self._sun:
                return (
                    "Zeit zum näheren Sonnenereignis der Nacht:\n"
                    "SU = Sonnenuntergang, SA = Sonnenaufgang (+ danach, − davor)"
                )
            if section == self._status:
                return "S = bestätigt, D = unsicher, F = falsch, ⌫ = zurücksetzen"
            if section in self._editable:
                return "Doppelklick zum Bearbeiten"
            return None

        if role != Qt.DisplayRole:
            return None

        if orientation == Qt.Horizontal:
            return self._headers[section]

        return str(section + 1)


# ============================================================
# Filter nach Art und Prüfstatus
# ============================================================

class DetectionFilterProxyModel(QSortFilterProxyModel):
    """
    Filtert nach Artname (BirdNET-Art oder korrigierte Art, Teilstring,
    ohne Groß-/Kleinschreibung), nach Prüfstatus und nach einem
    Confidence-Bereich (von … bis, jeweils einschließlich).

    Optional nur die besten N Erkennungen je Art (höchste Confidence) –
    unter den Zeilen, die die übrigen Filter durchlassen. Als Art zählt
    die korrigierte Art, falls eingetragen, sonst die BirdNET-Art.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self._species_text = ""
        self._species_columns = []
        self._review_status = None  # None = alle
        self._review_column = None
        self._flagged_only = False
        self._confidence_column = None
        self._confidence_range = (0.0, 1.0)
        self._top_n = 0             # 0 = alle
        self._top_rows = None       # Zwischenspeicher: Zeilen unter den besten N
        self._row_mask = None       # Recorder/Nacht/Zeit: erlaubte Zeilen (bool)

    def set_columns(self, species_columns, review_column, confidence_column=None):
        self._species_columns = list(species_columns)
        self._review_column = review_column
        self._confidence_column = confidence_column
        self._refilter()

    def set_confidence_range(self, minimum, maximum):
        """Nur Erkennungen mit minimum <= Confidence <= maximum."""
        self._confidence_range = (float(minimum), float(maximum))
        self._refilter()

    def confidence_filter_active(self):
        return self._confidence_range != (0.0, 1.0)

    def set_species_text(self, text):
        self._species_text = text.strip().casefold()
        self._refilter()

    def set_review_status(self, status):
        self._review_status = status
        self._refilter()

    def set_flagged_only(self, flagged_only):
        """Nur Erkennungen von Arten, die nicht auf der Artenliste stehen."""
        self._flagged_only = bool(flagged_only)
        self._refilter()

    def set_top_n(self, count):
        """Nur die count besten Erkennungen je Art zeigen (0 = alle)."""
        self._top_n = max(0, int(count or 0))
        self._refilter()

    def top_n(self):
        return self._top_n

    def set_row_mask(self, mask):
        """
        Nur Zeilen, deren Eintrag in mask True ist (Recorder-, Nacht- und
        Zeitfilter, im Hauptfenster mit pandas berechnet); None = alle.
        """
        self._row_mask = None if mask is None else np.asarray(mask, dtype=bool)
        self._refilter()

    def row_mask_active(self):
        return self._row_mask is not None

    def setSourceModel(self, model):
        old = self.sourceModel()

        if old is not None:
            try:
                old.dataChanged.disconnect(self._source_changed)
            except TypeError:
                pass

        self._top_rows = None
        self._row_mask = None  # gehört zur alten Tabelle
        super().setSourceModel(model)

        if model is not None:
            model.dataChanged.connect(self._source_changed)

    def _refilter(self):
        self._top_rows = None
        self.invalidateFilter()

    def _source_changed(self, *_args):
        """
        Prüfung oder korrigierte Art geändert: Die besten N können sich
        verschieben (andere Art, Prüffilter) – nur dann neu filtern.
        """

        if not self._top_n or self._top_rows is None:
            return

        top_rows = self._compute_top_rows()

        if top_rows != self._top_rows:
            self._top_rows = top_rows
            self.invalidateFilter()

    def species_of(self, source_row):
        """Art einer Zeile: korrigierte Art, sonst BirdNET-Art."""

        model = self.sourceModel()

        for column in reversed(self._species_columns):
            value = model.raw_value(source_row, column)
            if not is_missing(value) and str(value).strip():
                return str(value)

        return ""

    def confidence_of(self, source_row):
        if self._confidence_column is None:
            return 0.0

        value = self.sourceModel().raw_value(source_row, self._confidence_column)

        try:
            value = float(value)
        except (TypeError, ValueError):
            return float("-inf")

        return float("-inf") if np.isnan(value) else value

    def _compute_top_rows(self):
        model = self.sourceModel()
        best = {}

        for row in range(model.rowCount()):
            if self._base_accepts(row):
                best.setdefault(self.species_of(row), []).append(row)

        top_rows = set()

        for rows in best.values():
            # Bei gleicher Confidence gewinnt die frühere Zeile
            rows.sort(key=lambda row: (-self.confidence_of(row), row))
            top_rows.update(rows[: self._top_n])

        return frozenset(top_rows)

    def _base_accepts(self, source_row):
        model = self.sourceModel()

        mask = self._row_mask
        if mask is not None and source_row < len(mask) and not mask[source_row]:
            return False

        if self._flagged_only and not model.is_flagged(source_row):
            return False

        if self._review_status is not None and self._review_column is not None:
            if model.raw_value(source_row, self._review_column) != self._review_status:
                return False

        if self._confidence_column is not None and self.confidence_filter_active():
            value = model.raw_value(source_row, self._confidence_column)
            minimum, maximum = self._confidence_range
            # Kleine Toleranz, damit z. B. 0,25 bei „ab 0,25“ sicher dabei ist
            if is_missing(value) or not (
                minimum - 1e-9 <= float(value) <= maximum + 1e-9
            ):
                return False

        if not self._species_text:
            return True

        for column in self._species_columns:
            value = model.raw_value(source_row, column)
            if not is_missing(value) and self._species_text in str(value).casefold():
                return True

        return False

    def filterAcceptsRow(self, source_row, source_parent):

        model = self.sourceModel()

        if model is None:
            return True

        if not self._top_n:
            return self._base_accepts(source_row)

        if self._top_rows is None:
            self._top_rows = self._compute_top_rows()

        return source_row in self._top_rows

    def lessThan(self, left, right):
        """
        Nach Art sortiert: innerhalb einer Art die beste Erkennung zuerst
        (auch bei absteigender Sortierung).
        """

        column = left.column()

        if self._species_columns and column == self._species_columns[0]:
            a = self.species_of(left.row()).casefold()
            b = self.species_of(right.row()).casefold()

            if a != b:
                return a < b

            ca, cb = self.confidence_of(left.row()), self.confidence_of(right.row())

            if ca != cb:
                higher_first = ca > cb
                return higher_first if self.sortOrder() == Qt.AscendingOrder else not higher_first

            return False

        return super().lessThan(left, right)


# ============================================================
# Confidence-Bereich (von … bis)
# ============================================================

class ConfidenceRangeWidget(QWidget):
    """
    Zwei Eingabefelder für einen Confidence-Bereich „von … bis …“.
    „von“ bleibt nie über „bis“: Wird eine Grenze über die andere hinaus
    verstellt, wird die andere mitgezogen.
    """

    rangeChanged = pyqtSignal(float, float)

    def __init__(self, minimum=0.0, maximum=1.0, label="Confidence von:",
                 tooltip="", keyboard_tracking=True, parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.min_spin = QDoubleSpinBox()
        self.max_spin = QDoubleSpinBox()

        for spin in (self.min_spin, self.max_spin):
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setDecimals(2)
            spin.setKeyboardTracking(keyboard_tracking)
            spin.setToolTip(
                tooltip or "Confidence-Bereich, Grenzen eingeschlossen\n"
                "(0,00 bis 1,00 = alle)"
            )

        self.set_range(minimum, maximum)

        self.min_spin.valueChanged.connect(lambda _v: self._changed(self.min_spin))
        self.max_spin.valueChanged.connect(lambda _v: self._changed(self.max_spin))

        if label:
            layout.addWidget(QLabel(label))
        layout.addWidget(self.min_spin)
        layout.addWidget(QLabel("bis:"))
        layout.addWidget(self.max_spin)

    def minimum(self):
        return self.min_spin.value()

    def maximum(self):
        return self.max_spin.value()

    def range(self):
        return self.minimum(), self.maximum()

    def set_range(self, minimum, maximum):
        minimum = min(max(float(minimum), 0.0), 1.0)
        maximum = min(max(float(maximum), minimum), 1.0)
        for spin, value in ((self.min_spin, minimum), (self.max_spin, maximum)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.rangeChanged.emit(*self.range())

    def _changed(self, edited):

        minimum, maximum = self.range()

        if minimum > maximum:
            # Die gerade nicht bearbeitete Grenze mitziehen
            other = self.min_spin if edited is self.max_spin else self.max_spin
            other.blockSignals(True)
            other.setValue(edited.value())
            other.blockSignals(False)

        self.rangeChanged.emit(*self.range())


# ============================================================
# Editor für „Korrigierte Art“
# ============================================================

class EditorDelegate(QStyledItemDelegate):
    """
    Zellen-Editor, in dem Enter die Eingabe bestätigt und die Leertaste ein
    Leerzeichen schreibt – statt das Fenster-Kürzel für die Wiedergabe
    auszulösen.
    """

    EDITOR_KEYS = (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape)

    def eventFilter(self, editor, event):

        if event.type() == QEvent.ShortcutOverride and event.key() in self.EDITOR_KEYS:
            event.accept()
            return True

        return super().eventFilter(editor, event)


class SpeciesDelegate(EditorDelegate):
    """Auswahlliste mit den Arten der CSV; freie Eingabe ist möglich."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.species = []

    def createEditor(self, parent, option, index):

        editor = QComboBox(parent)
        editor.setEditable(True)
        editor.setInsertPolicy(QComboBox.NoInsert)
        editor.addItem("")
        editor.addItems(self.species)

        return editor

    def setEditorData(self, editor, index):
        editor.setEditText(index.data(Qt.EditRole) or "")

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText(), Qt.EditRole)


# ============================================================
# Tabelle mit Pfeiltastensteuerung
# ============================================================

class BirdNETTableView(QTableView):

    rowActivated = pyqtSignal(int)
    reviewKeyPressed = pyqtSignal(str)
    referenceKeyPressed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setSelectionBehavior(QTableView.SelectRows)
        self.setSelectionMode(QTableView.SingleSelection)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(True)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)

        # Kein Bearbeiten beim Tippen – die Buchstaben sind Tastenkürzel
        self.setEditTriggers(QTableView.DoubleClicked | QTableView.EditKeyPressed)

    def select_row(self, row):

        index = self.model().index(row, 0)

        self.selectionModel().setCurrentIndex(
            index,
            QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
        )
        self.scrollTo(index, QTableView.PositionAtCenter)

    def keyboardSearch(self, search):
        # Abgeschaltet: Ein vertippter Buchstabe soll nicht in eine andere
        # Zeile springen, während die linke Hand auf den Tastenkürzeln liegt.
        pass

    def move_current(self, step):
        """Eine Zeile vor/zurück und abspielen."""

        model = self.model()

        if model is None or model.rowCount() == 0:
            return

        current = self.currentIndex()

        if current.isValid():
            row = min(max(current.row() + step, 0), model.rowCount() - 1)
            if row == current.row():
                return
        else:
            row = 0

        self.select_row(row)
        self.rowActivated.emit(row)

    def keyPressEvent(self, event):

        key = event.key()

        modifiers = event.modifiers() & (
            Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
        )

        if modifiers:
            super().keyPressEvent(event)
            return

        status = REVIEW_KEYS.get(key)

        if status is not None:
            self.reviewKeyPressed.emit(status)
            return

        step = NAVIGATION_KEYS.get(key)

        if step is not None:
            self.move_current(step)
            return

        if key == Qt.Key_R:
            if not event.isAutoRepeat():
                self.referenceKeyPressed.emit()
            return

        super().keyPressEvent(event)
