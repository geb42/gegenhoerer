# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Tabelle: Datenmodell, Filter, Editoren und Tabellenansicht."""

import numpy as np
import pandas as pd
from PyQt5.QtCore import (
    QAbstractProxyModel,
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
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


def object_array(values):
    """Spaltenwerte als object-Array mit Python-Werten (wie Series.tolist())."""

    if isinstance(values, (pd.Series, pd.Index)):
        values = values.tolist()
    elif isinstance(values, np.ndarray):
        values = pd.Series(values).tolist()
    else:
        values = list(values)

    array = np.empty(len(values), dtype=object)
    array[:] = values

    return array


def dense_ranks(keys):
    """
    Rang je Schlüssel (0, 1, 2 …), gleiche Schlüssel mit gleichem Rang.
    Verglichen wird wie in Python; bei nicht vergleichbaren Typen als Text.
    """

    positions = list(range(len(keys)))

    try:
        positions.sort(key=keys.__getitem__)
    except TypeError:
        positions.sort(key=lambda position: str(keys[position]))

    ranks = np.empty(len(keys), dtype=np.int64)
    rank = -1
    previous = None

    for position in positions:
        key = keys[position]
        if rank < 0 or key != previous:
            rank += 1
            previous = key
        ranks[position] = rank

    return ranks


# ============================================================
# Pandas Table Model
# ============================================================

class PandasModel(QAbstractTableModel):
    """
    Schlankes Tabellenmodell.

    Die Werte werden einmalig spaltenweise als numpy-Arrays (object)
    abgelegt, statt bei jedem Zeichnen einer Zelle DataFrame.iloc
    aufzurufen. Gefiltert und sortiert wird im DetectionFilterProxyModel,
    das dafür ganze Spalten auf einmal abfragt (values, numbers,
    factorized, sort_ranks). Abgeleitete Werte werden je Spalte bis zur
    nächsten Änderung zwischengespeichert.

    Nur die Prüfspalten sind änderbar; jede Änderung wird über
    valueChanged(row, column, value) gemeldet.
    """

    valueChanged = pyqtSignal(int, int, str)

    def __init__(self, dataframe, parent=None, editable_columns=(), status_column=None):
        super().__init__(parent)

        self._headers = [str(c) for c in dataframe.columns]
        self._columns = [
            object_array(dataframe.iloc[:, i]) for i in range(len(dataframe.columns))
        ]
        self._row_count = len(dataframe)

        # Änderungszähler je Spalte und Zwischenspeicher abgeleiteter Werte
        self._versions = [0] * len(self._columns)
        self._cache = {}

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
        self._flag_mask = np.zeros(self._row_count, dtype=bool)
        self._flag_tooltip = ""

    # --------------------------------------------------------
    # Ganze Spalten (für Filter und Sortierung)
    # --------------------------------------------------------

    def _changed(self, column):
        self._versions[column] += 1

    def cached(self, name, columns, compute):
        """compute() einmal je Stand der Spalten columns berechnen."""

        columns = tuple(columns)
        version = tuple(self._versions[c] for c in columns)
        key = (name, columns)
        hit = self._cache.get(key)

        if hit is not None and hit[0] == version:
            return hit[1]

        value = compute()
        self._cache[key] = (version, value)

        return value

    def values(self, column):
        """Alle Werte einer Spalte (object-Array, nicht verändern)."""
        return self._columns[column]

    def factorized(self, column):
        """(Code je Zeile, verschiedene Werte); fehlende Werte haben Code -1."""

        def compute():
            codes, uniques = pd.factorize(self._columns[column])
            return codes, uniques.tolist()

        return self.cached("factorized", (column,), compute)

    def numbers(self, column):
        """Spalte als Zahlen (float-Array), NaN für fehlende oder unlesbare Werte."""

        def compute():
            return pd.to_numeric(
                pd.Series(self._columns[column]), errors="coerce"
            ).to_numpy(dtype=float)

        return self.cached("numbers", (column,), compute)

    def sort_columns(self, column):
        """Spalten, von denen die Sortierung nach column abhängt."""

        if column == self._sun and self._sun_sort is not None:
            return (column, self._sun_sort)

        return (column,)

    def sort_ranks(self, column):
        """
        Rang je Zeile beim Sortieren nach column, in derselben Reihenfolge
        wie SORT_ROLE; -1 für fehlende Werte. Gleiche Werte, gleicher Rang.
        """

        source = column
        if column == self._sun and self._sun_sort is not None:
            source = self._sun_sort

        def compute():
            codes, uniques = self.factorized(source)

            if column == self._status:
                # Fehlende Werte zählen hier wie ein unbekannter Prüfstatus
                unknown = len(REVIEW_SORT_ORDER)
                keys = [REVIEW_SORT_ORDER.get(v, unknown) for v in uniques] + [unknown]
                return dense_ranks(keys)[codes]

            ranks = np.full(len(codes), -1, dtype=np.int64)
            present = codes >= 0

            if uniques:
                ranks[present] = dense_ranks(uniques)[codes[present]]

            return ranks

        return self.cached(("sort", column), self.sort_columns(column), compute)

    # --------------------------------------------------------
    # Plausibilität
    # --------------------------------------------------------

    def set_flags(self, column, rows, tooltip=""):
        """Zeilen markieren, deren Art nicht auf der Artenliste steht."""

        rows = np.asarray(list(rows), dtype=np.int64)

        self._flag_column = column
        self._flagged = frozenset(rows.tolist())
        self._flag_mask = np.zeros(self._row_count, dtype=bool)
        self._flag_mask[rows] = True
        self._flag_tooltip = tooltip

        if self._row_count and column is not None:
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

    def is_flagged(self, row):
        return row in self._flagged

    def flagged_count(self):
        return len(self._flagged)

    def flagged_mask(self):
        """Markierte Zeilen als bool-Array (nicht verändern)."""
        return self._flag_mask

    def flag_column(self):
        return self._flag_column

    # --------------------------------------------------------
    # Qt-Modell
    # --------------------------------------------------------

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._row_count

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._columns)

    def raw_value(self, row, column):
        return self._columns[column][row]

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid():
            return None

        return self.cell_data(index.row(), index.column(), role)

    def cell_data(self, row, column, role=Qt.DisplayRole):
        """Wie data(), aber ohne QModelIndex (schneller für den Proxy)."""

        value = self._columns[column][row]

        if column == self._flag_column and row in self._flagged:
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
                value = self._columns[self._sun_sort][row]
            # None landet beim Sortieren immer am Ende
            return None if is_missing(value) else value

        if role == Qt.ForegroundRole and column == self._status:
            color = REVIEW_COLORS.get(value)
            return QColor(color) if color else None

        if role == Qt.ToolTipRole and column in self._editable and value:
            return str(value)

        if role == Qt.ToolTipRole and column == self._sun and value and len(self._sun_times) == 2:
            sunset, sunrise = (self._columns[c][row] for c in self._sun_times)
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
        self._changed(column)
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

        for column in sorted(columns):
            self._changed(column)
            self.dataChanged.emit(
                self.index(0, column), self.index(self._row_count - 1, column)
            )

    def set_column(self, column, values):
        """Werte einer Spalte ersetzen (z. B. neu zugeordnete WAV-Pfade)."""

        self._columns[column] = object_array(values)
        self._changed(column)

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

class DetectionFilterProxyModel(QAbstractProxyModel):
    """
    Zeigt die Zeilen eines PandasModel gefiltert und sortiert.

    Filtert nach Artname (BirdNET-Art oder korrigierte Art, Teilstring,
    ohne Groß-/Kleinschreibung), nach Prüfstatus und nach einem
    Confidence-Bereich (von … bis, jeweils einschließlich).

    Optional nur die besten N Erkennungen je Art (höchste Confidence) –
    unter den Zeilen, die die übrigen Filter durchlassen. Als Art zählt
    die korrigierte Art, falls eingetragen, sonst die BirdNET-Art.

    Anders als QSortFilterProxyModel wird nicht Zeile für Zeile in Python
    geprüft und verglichen: Filtermaske und Sortierreihenfolge werden mit
    numpy für alle Zeilen auf einmal berechnet. So bleiben auch
    Hunderttausende Erkennungen beim Filtern und Sortieren flüssig.
    Ändert sich ein Wert (Prüfung, korrigierte Art), werden Filter und
    Sortierung nur neu berechnet, wenn sie von dieser Spalte abhängen.
    Auswahl und aktuelle Zeile bleiben dabei erhalten, solange die Zeile
    sichtbar bleibt.

    Fehlende Werte stehen beim Sortieren immer am Ende, gleiche Werte in
    der Reihenfolge der CSV.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self._model = None
        self._column_count = 0

        self._species_text = ""
        self._species_columns = []
        self._review_status = None  # None = alle
        self._review_column = None
        self._flagged_only = False
        self._confidence_column = None
        self._confidence_range = (0.0, 1.0)
        self._top_n = 0             # 0 = alle
        self._row_mask = None       # Recorder/Nacht/Zeit: erlaubte Zeilen (bool)

        self._sort_column = -1
        self._sort_order = Qt.AscendingOrder

        # Quellzeilen in Sortierreihenfolge (None = Reihenfolge der CSV) und
        # angezeigte Quellzeilen (None = alle)
        self._order = None
        self._mask = None
        # Proxy-Zeile -> Quellzeile und Quellzeile -> Proxy-Zeile (-1 = ausgeblendet)
        self._rows = np.zeros(0, dtype=np.int64)
        self._positions = np.zeros(0, dtype=np.int64)

    # --------------------------------------------------------
    # Einstellungen
    # --------------------------------------------------------

    def set_columns(self, species_columns, review_column, confidence_column=None):
        self._species_columns = list(species_columns)
        self._review_column = review_column
        self._confidence_column = confidence_column
        self._update(mask=True, order=True)

    def set_confidence_range(self, minimum, maximum):
        """Nur Erkennungen mit minimum <= Confidence <= maximum."""
        self._confidence_range = (float(minimum), float(maximum))
        self._update(mask=True)

    def confidence_filter_active(self):
        return self._confidence_range != (0.0, 1.0)

    def set_species_text(self, text):
        self._species_text = text.strip().casefold()
        self._update(mask=True)

    def set_review_status(self, status):
        self._review_status = status
        self._update(mask=True)

    def set_flagged_only(self, flagged_only):
        """Nur Erkennungen von Arten, die nicht auf der Artenliste stehen."""
        self._flagged_only = bool(flagged_only)
        self._update(mask=True)

    def set_top_n(self, count):
        """Nur die count besten Erkennungen je Art zeigen (0 = alle)."""
        self._top_n = max(0, int(count or 0))
        self._update(mask=True)

    def top_n(self):
        return self._top_n

    def set_row_mask(self, mask):
        """
        Nur Zeilen, deren Eintrag in mask True ist (Recorder-, Nacht- und
        Zeitfilter, im Hauptfenster mit pandas berechnet); None = alle.
        """
        self._row_mask = None if mask is None else np.asarray(mask, dtype=bool)
        self._update(mask=True)

    def row_mask_active(self):
        return self._row_mask is not None

    def sort(self, column, order=Qt.AscendingOrder):
        """Nach column sortieren; -1 = Reihenfolge der CSV."""
        self._sort_column = column
        self._sort_order = order
        self._update(order=True)

    def sortColumn(self):
        return self._sort_column

    def sortOrder(self):
        return self._sort_order

    def source_rows(self):
        """Quellzeilen in der angezeigten Reihenfolge (numpy-Array)."""
        return self._rows.copy()

    def setSourceModel(self, model):

        self.beginResetModel()

        if self._model is not None:
            try:
                self._model.dataChanged.disconnect(self._source_data_changed)
            except (TypeError, RuntimeError):
                pass

        self._row_mask = None  # gehört zur alten Tabelle
        super().setSourceModel(model)
        self._model = model
        self._column_count = model.columnCount() if model is not None else 0

        if model is not None:
            model.dataChanged.connect(self._source_data_changed)

        self._order = self._compute_order()
        self._mask = self._compute_mask()
        self._rows, self._positions = self._mapping(self._order, self._mask)

        self.endResetModel()

    # --------------------------------------------------------
    # Filtermaske und Sortierreihenfolge
    # --------------------------------------------------------

    def _valid(self, column):
        return column is not None and 0 <= column < self._column_count

    def _row_count(self):
        return self._model.rowCount() if self._model is not None else 0

    def _species(self):
        """
        Art je Quellzeile (korrigierte Art, sonst BirdNET-Art, sonst "")
        als (Namen, Code je Zeile, verschiedene Namen).
        """

        model = self._model
        columns = [c for c in self._species_columns if self._valid(c)]

        def compute():
            names = np.full(model.rowCount(), "", dtype=object)

            # Spätere Spalten (korrigierte Art) haben Vorrang
            for column in columns:
                codes, uniques = model.factorized(column)
                texts = ["" if is_missing(u) else str(u) for u in uniques]
                usable = np.array([bool(t.strip()) for t in texts] + [False])
                lookup = np.empty(len(texts) + 1, dtype=object)
                lookup[:-1] = texts
                lookup[-1] = ""
                take = usable[codes]
                names[take] = lookup[codes[take]]

            codes, uniques = pd.factorize(names)
            return names, codes, uniques.tolist()

        return model.cached(("species", tuple(columns)), columns, compute)

    def _confidences(self):
        """Confidence je Quellzeile, -inf für fehlende Werte."""

        if not self._valid(self._confidence_column):
            return np.zeros(self._row_count())

        values = self._model.numbers(self._confidence_column)
        return np.where(np.isnan(values), -np.inf, values)

    def _compute_mask(self):
        """Angezeigte Quellzeilen als bool-Array, None = alle."""

        model = self._model

        if model is None:
            return None

        count = model.rowCount()
        mask = None

        def combine(part):
            nonlocal mask
            mask = part if mask is None else mask & part

        row_mask = self._row_mask
        if row_mask is not None:
            # Zeilen außerhalb der Maske (andere Länge) bleiben sichtbar
            part = np.ones(count, dtype=bool)
            shared = min(count, len(row_mask))
            part[:shared] = row_mask[:shared]
            combine(part)

        if self._flagged_only:
            combine(model.flagged_mask())

        if self._review_status is not None and self._valid(self._review_column):
            combine(model.values(self._review_column) == self._review_status)

        if self._valid(self._confidence_column) and self.confidence_filter_active():
            values = model.numbers(self._confidence_column)
            minimum, maximum = self._confidence_range
            # Kleine Toleranz, damit z. B. 0,25 bei „ab 0,25“ sicher dabei ist
            combine((values >= minimum - 1e-9) & (values <= maximum + 1e-9))

        if self._species_text:
            match = np.zeros(count, dtype=bool)
            for column in self._species_columns:
                if not self._valid(column):
                    continue
                codes, uniques = model.factorized(column)
                # Letzter Eintrag für fehlende Werte (Code -1)
                hits = np.array(
                    [self._species_text in str(u).casefold() for u in uniques] + [False]
                )
                match |= hits[codes]
            combine(match)

        if self._top_n:
            mask = self._top_mask(np.ones(count, dtype=bool) if mask is None else mask)

        return mask

    def _top_mask(self, base):
        """Unter den Zeilen von base je Art die _top_n mit der höchsten Confidence."""

        rows = np.flatnonzero(base)
        top = np.zeros(len(base), dtype=bool)

        if not len(rows):
            return top

        species = self._species()[1][rows]
        confidence = self._confidences()[rows]

        # Je Art die beste zuerst; bei gleicher Confidence die frühere Zeile
        order = np.lexsort((rows, -confidence, species))
        grouped = species[order]
        position = np.arange(len(order))
        starts = np.r_[True, grouped[1:] != grouped[:-1]]
        rank = position - np.maximum.accumulate(np.where(starts, position, 0))

        top[rows[order[rank < self._top_n]]] = True

        return top

    def _compute_order(self):
        """Quellzeilen in Sortierreihenfolge, None = Reihenfolge der CSV."""

        model = self._model
        column = self._sort_column

        if model is None or not self._valid(column):
            return None

        descending = self._sort_order == Qt.DescendingOrder
        rows = np.arange(model.rowCount())

        if self._species_columns and column == self._species_columns[0]:
            # Nach Art (korrigierte Art, sonst BirdNET-Art), innerhalb einer
            # Art die beste Erkennung zuerst – auch bei absteigender Sortierung
            _names, codes, uniques = self._species()
            key = dense_ranks([name.casefold() for name in uniques])[codes]
            if descending:
                key = -key
            return np.lexsort((rows, -self._confidences(), key))

        ranks = model.sort_ranks(column)
        key = -ranks if descending else ranks

        return np.lexsort((rows, key, ranks < 0))

    def _mapping(self, order, mask):
        count = self._row_count()

        if order is None:
            rows = np.arange(count) if mask is None else np.flatnonzero(mask)
        else:
            rows = order if mask is None else order[mask[order]]

        rows = rows.astype(np.int64, copy=False)
        positions = np.full(count, -1, dtype=np.int64)
        positions[rows] = np.arange(len(rows))

        return rows, positions

    def _update(self, mask=False, order=False):
        """
        Filter und/oder Sortierung neu berechnen. Hat sich die Anzeige
        geändert, wird sie neu aufgebaut (layoutChanged); Auswahl und
        aktuelle Zeile wandern mit. Rückgabe: True, wenn sich etwas geändert hat.
        """

        if self._model is None:
            return False

        if order:
            self._order = self._compute_order()
        if mask:
            self._mask = self._compute_mask()

        rows, positions = self._mapping(self._order, self._mask)

        if np.array_equal(rows, self._rows):
            return False

        self.layoutAboutToBeChanged.emit()

        old = self.persistentIndexList()
        new = []

        for index in old:
            row = index.row()
            position = (
                positions[self._rows[row]] if 0 <= row < len(self._rows) else -1
            )
            new.append(
                self.createIndex(int(position), index.column())
                if position >= 0 else QModelIndex()
            )

        self._rows, self._positions = rows, positions
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

        return True

    def _filter_columns(self):
        """Spalten, von denen die Filtermaske gerade abhängt."""

        columns = set()

        if self._species_text or self._top_n:
            columns.update(self._species_columns)
        if self._review_status is not None and self._review_column is not None:
            columns.add(self._review_column)
        if self._confidence_column is not None and (
            self.confidence_filter_active() or self._top_n
        ):
            columns.add(self._confidence_column)
        if self._flagged_only and self._model is not None:
            columns.add(self._model.flag_column())

        return columns

    def _sort_dependencies(self):
        """Spalten, von denen die Sortierung gerade abhängt."""

        column = self._sort_column

        if self._model is None or not self._valid(column):
            return set()

        if self._species_columns and column == self._species_columns[0]:
            return set(self._species_columns) | {self._confidence_column}

        return set(self._model.sort_columns(column))

    def _source_data_changed(self, top_left, bottom_right, roles=()):
        """Werte im Modell geändert: ggf. neu filtern/sortieren, sonst neu zeichnen."""

        if self._model is None:
            return

        columns = set(range(top_left.column(), bottom_right.column() + 1))
        mask = bool(columns & self._filter_columns())
        order = bool(columns & self._sort_dependencies())

        if (mask or order) and self._update(mask=mask, order=order):
            return   # Anzeige wurde ohnehin neu aufgebaut

        first, last = top_left.row(), bottom_right.row()
        roles = list(roles or [])

        if first == last:
            if not 0 <= first < len(self._positions):
                return
            position = int(self._positions[first])
            if position >= 0:
                self.dataChanged.emit(
                    self.index(position, top_left.column()),
                    self.index(position, bottom_right.column()),
                    roles,
                )
        elif len(self._rows):
            self.dataChanged.emit(
                self.index(0, top_left.column()),
                self.index(len(self._rows) - 1, bottom_right.column()),
                roles,
            )

    # --------------------------------------------------------
    # Qt-Proxy-Modell
    # --------------------------------------------------------

    def index(self, row, column, parent=QModelIndex()):

        if (
            parent.isValid()
            or not 0 <= row < len(self._rows)
            or not 0 <= column < self._column_count
        ):
            return QModelIndex()

        return self.createIndex(row, column)

    def parent(self, index=None):
        # Ohne Argument: QObject.parent()
        if index is None:
            return super().parent()
        return QModelIndex()

    def hasChildren(self, parent=QModelIndex()):
        return not parent.isValid() and len(self._rows) > 0 and self._column_count > 0

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._column_count

    def mapToSource(self, proxy_index):

        if not proxy_index.isValid() or self._model is None:
            return QModelIndex()

        row = proxy_index.row()

        if not 0 <= row < len(self._rows):
            return QModelIndex()

        return self._model.index(int(self._rows[row]), proxy_index.column())

    def mapFromSource(self, source_index):

        if not source_index.isValid() or self._model is None:
            return QModelIndex()

        row = source_index.row()

        if not 0 <= row < len(self._positions):
            return QModelIndex()

        position = int(self._positions[row])

        if position < 0:
            return QModelIndex()

        return self.createIndex(position, source_index.column())

    def data(self, index, role=Qt.DisplayRole):

        if not index.isValid() or self._model is None:
            return None

        row = index.row()

        if not 0 <= row < len(self._rows):
            return None

        return self._model.cell_data(int(self._rows[row]), index.column(), role)

    def flags(self, index):

        if not index.isValid() or self._model is None:
            return Qt.NoItemFlags

        return self._model.flags(self.mapToSource(index))

    def setData(self, index, value, role=Qt.EditRole):

        if not index.isValid() or self._model is None:
            return False

        return self._model.setData(self.mapToSource(index), value, role)

    def headerData(self, section, orientation, role=Qt.DisplayRole):

        if self._model is None:
            return None

        if orientation == Qt.Horizontal:
            return self._model.headerData(section, orientation, role)

        # Zeilennummer wie in der CSV
        if role == Qt.DisplayRole and 0 <= section < len(self._rows):
            return str(int(self._rows[section]) + 1)

        return None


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


class PopupKeyFilter(QObject):
    """
    Enter, Leertaste und Escape gehören in der aufgeklappten Auswahlliste
    der Liste, nicht dem Fenster-Kürzel für die Wiedergabe.
    """

    def eventFilter(self, _view, event):

        if (
            event.type() == QEvent.ShortcutOverride
            and event.key() in EditorDelegate.EDITOR_KEYS
        ):
            # Nur annehmen, nicht verschlucken: Qt übernimmt bei diesem
            # Ereignis den gewählten Eintrag und schließt die Liste.
            event.accept()

        return False


class SpeciesDelegate(EditorDelegate):
    """Auswahlliste mit den Arten der CSV; freie Eingabe ist möglich."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.species = []
        self.popup_key_filter = PopupKeyFilter(self)

    def createEditor(self, parent, option, index):

        editor = QComboBox(parent)
        editor.setEditable(True)
        editor.setInsertPolicy(QComboBox.NoInsert)
        editor.addItem("")
        editor.addItems(self.species)
        editor.view().installEventFilter(self.popup_key_filter)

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
