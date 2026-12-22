# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Diagramm: Datenauswahl, Einstellungen und Diagrammfenster."""

import math
import os
import re

import numpy as np
import pandas as pd
import matplotlib.dates as mdates
from matplotlib import ticker
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, ListedColormap, LogNorm
from matplotlib.patches import Patch, Rectangle
from PyQt5.QtCore import QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAction,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolBar,
    QVBoxLayout,
)

from .constants import (
    CORRECTED_COLUMN,
    REVIEW_COLORS,
    REVIEW_COLUMN,
    REVIEW_DISPLAY,
    STATUS_CONFIRMED,
    STATUS_LABELS,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
)
from .helpers import detection_times, german_sort_key
from .location import SUNRISE_COLUMN, SUNSET_COLUMN
from .review import (
    DEFAULT_STATUSES,
    effective_detections,
    review_mask,
    statuses_from_text,
    statuses_to_text,
)
from .spectrogram import new_figure, save_figure_png
from .csv_import import species_key
from .recordings import (
    DEFAULT_DAY_START,
    day_minutes_recorded,
    day_start_hour,
    gaps_between,
)
from .summary import is_non_species, scientific_lookup, species_key
from .system import with_emoji
from .table import ConfidenceRangeWidget


# ============================================================
# Diagramm: Einstellungen und Datenauswahl
# ============================================================


CHART_COLUMNS = [
    "Common name",
    "Scientific name",
    "Confidence",
    "Start (s)",
    "File datetime",
    REVIEW_COLUMN,
    CORRECTED_COLUMN,
    SUNSET_COLUMN,
    SUNRISE_COLUMN,
    "File",
]

# Nacht (Sonnenuntergang bis -aufgang) im Diagramm
NIGHT_SHADE_COLOR = "#dde5f0"
SUN_LINE_COLOR = "#c26a00"

# Bezugsdatum für die Darstellung „alle Nächte übereinander“
NIGHT_BASE = pd.Timestamp("2000-01-01")


class ChartSettings:
    """Einstellungen für das Diagramm; werden in QSettings gespeichert."""

    CHART_TYPES = {
        "timeline": "Rufzeiten je Art",
        "hours": "Heatmap Art × Stunde (alle Nächte zusammen)",
        "nights": "Nachweismatrix Art × Nacht",
        "groups": "Aktivität je Gruppe und Art (Minuten)",
    }

    TIME_AXES = {
        "datetime": "Datum und Uhrzeit",
        "night": "Uhrzeit – alle Nächte bzw. Tage übereinander",
    }

    NAME_STYLES = {
        "common": "deutsch",
        "both": "deutsch und wissenschaftlich",
    }

    COLORS = {
        "status": "nach Prüfstatus",
        "confidence": "nach Confidence",
        "single": "einheitlich",
    }

    SORTS = {
        "alpha": "alphabetisch",
        "count": "nach Anzahl der Erkennungen",
        "time": "nach mittlerer Rufzeit in der Nacht",
    }

    # Auswahllisten: Attribut → erlaubte Werte
    CHOICES = {
        "chart_type": CHART_TYPES,
        "time_axis": TIME_AXES,
        "names": NAME_STYLES,
        "color_by": COLORS,
        "sort": SORTS,
    }

    def __init__(self):
        self.statuses = set(DEFAULT_STATUSES)
        self.use_corrected = True
        self.min_confidence = 0.0
        self.max_confidence = 1.0
        self.chart_type = "timeline"
        self.time_axis = "datetime"
        self.names = "common"
        self.color_by = "status"
        self.sort = "alpha"
        self.min_count = 1
        self.show_counts = False
        self.show_sun = True
        # Diagramm „Gruppe und Art“: Arten ohne Gruppe weglassen
        self.hide_ungrouped = False
        self.title = "BirdNET – Rufaktivität"
        # Abgewählte Arten bleiben für alle CSV-Dateien abgewählt
        self.excluded_species = set()
        # Nur Arten, die auf der Artenliste (Plausibilität) stehen
        self.only_species_list = False

    @classmethod
    def load(cls, qsettings):

        settings = cls()

        def get(key, kind):
            key = "chart/" + key
            if not qsettings.contains(key):
                return None
            try:
                return qsettings.value(key, type=kind)
            except TypeError:
                return None

        statuses = statuses_from_text(get("statuses", str))

        if statuses:
            settings.statuses = statuses

        for attribute, kind in (
            ("use_corrected", bool),
            ("min_confidence", float),
            ("max_confidence", float),
            ("min_count", int),
            ("show_counts", bool),
            ("show_sun", bool),
            ("hide_ungrouped", bool),
            ("only_species_list", bool),
            ("title", str),
        ):
            value = get(attribute, kind)
            if value is not None:
                setattr(settings, attribute, value)

        for attribute, options in cls.CHOICES.items():
            value = get(attribute, str)
            if value in options:
                setattr(settings, attribute, value)

        settings.min_count = max(1, int(settings.min_count))

        excluded = get("excluded_species", str)
        if excluded:
            settings.excluded_species = set(excluded.split("\n"))

        return settings

    def save(self, qsettings):

        qsettings.setValue("chart/statuses", statuses_to_text(self.statuses))
        qsettings.setValue("chart/use_corrected", self.use_corrected)
        qsettings.setValue("chart/min_confidence", float(self.min_confidence))
        qsettings.setValue("chart/max_confidence", float(self.max_confidence))
        for attribute in self.CHOICES:
            qsettings.setValue("chart/" + attribute, getattr(self, attribute))
        qsettings.setValue("chart/min_count", int(self.min_count))
        qsettings.setValue("chart/show_counts", self.show_counts)
        qsettings.setValue("chart/show_sun", self.show_sun)
        qsettings.setValue("chart/hide_ungrouped", self.hide_ungrouped)
        qsettings.setValue("chart/only_species_list", self.only_species_list)
        qsettings.setValue("chart/title", self.title)
        qsettings.setValue(
            "chart/excluded_species", "\n".join(sorted(self.excluded_species))
        )


def species_on_list(names, lookup, allowed):
    """
    Deutsche Artnamen aus names, deren Art auf der Artenliste steht.

    lookup: deutscher -> wissenschaftlicher Name (scientific_lookup),
    allowed: Menge der species_key-Schlüssel der Artenliste. Arten ohne
    wissenschaftlichen Namen und Nicht-Vogel-Klassen stehen nicht darauf.
    """

    result = set()

    for name in names:
        scientific = lookup.get(name)
        if (
            scientific
            and not is_non_species(scientific)
            and species_key(scientific) in allowed
        ):
            result.add(name)

    return result


def chart_detections(df, settings, allowed=None):
    """
    Erkennungen für das Diagramm nach den Einstellungen auswählen.

    - Korrigierte Art übernehmen: Die Erkennung zählt für die korrigierte Art;
      eine als „falsch“ markierte Erkennung mit korrigierter Art gilt dabei
      als bestätigt (die tatsächliche Art wurde ja bestimmt).
    - Der Confidence-Bereich (von … bis) gilt nicht für bestätigte Erkennungen.
    - Mit settings.only_species_list und einer Artenliste (allowed, Menge der
      species_key-Schlüssel) nur Arten, die auf der Liste stehen.

    Rückgabe: DataFrame mit den Spalten "species", "time", "status",
    "confidence", "sunset" und "sunrise" (Sonnenuntergang und -aufgang der
    Nacht, NaT ohne Standort).
    """

    species, status = effective_detections(df, settings.use_corrected)
    times = detection_times(df)

    mask = (
        review_mask(
            df, status, settings.statuses,
            settings.min_confidence, settings.max_confidence,
        )
        & ~species.isin(settings.excluded_species)
        & (species != "")
        & times.notna()
    )

    if settings.only_species_list and allowed is not None:
        on_list = species_on_list(
            pd.unique(species[mask]), scientific_lookup(df), allowed
        )
        mask &= species.isin(on_list)

    def sun(column):
        if column in df.columns:
            return pd.to_datetime(df[column], errors="coerce")[mask]
        return pd.Series(pd.NaT, index=df.index)[mask]

    return pd.DataFrame({
        "species": species[mask],
        "time": times[mask],
        "status": status[mask],
        "confidence": df["Confidence"][mask].astype(float),
        "sunset": sun(SUNSET_COLUMN),
        "sunrise": sun(SUNRISE_COLUMN),
        "file": (
            df["File"][mask].astype(str) if "File" in df.columns
            else pd.Series("", index=df.index)[mask]
        ),
    })


def chart_species(data, sort="alpha", min_count=1, start_hour=DEFAULT_DAY_START):
    """
    Arten für das Diagramm in Darstellungsreihenfolge (von oben nach unten)
    und die Anzahl ihrer Erkennungen. Arten mit weniger als min_count
    Erkennungen fallen weg. start_hour: Beginn des „Tages“ für die
    Sortierung nach Rufzeit (siehe fold_to_night).
    """

    counts = data["species"].value_counts()
    counts = counts[counts >= max(1, int(min_count))]

    species = sorted(counts.index, key=german_sort_key)

    if sort == "count":
        species.sort(key=lambda name: -counts[name])   # stabil: sonst alphabetisch
    elif sort == "time":
        median = fold_to_night(data["time"], start_hour).groupby(data["species"]).median()
        species.sort(key=lambda name: median[name])

    return species, counts


# Diagramm „Aktivität je Gruppe und Art“: Balkenteile nach bestem Prüfstatus
# der Minute, von links nach rechts
GROUP_STATUSES = (STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE)
NO_GROUP = "ohne Gruppe"


def activity_minutes(data):
    """
    Minuten mit Rufaktivität je Art, aufgeteilt nach dem besten Prüfstatus
    der Minute (bestätigt vor unsicher vor ungeprüft). Als falsch markierte
    Erkennungen zählen nicht.

    Eine Minute ist eine Kalenderminute an einem Recorder: Erkennungen aus
    verschiedenen Ordnern (Recordern, Speicherkarten) zur selben Zeit zählen
    getrennt, wie verschiedene Standorte.

    Rückgabe: DataFrame mit den Spalten "species", "minute" (Schlüssel) und
    "status", eine Zeile je Art und Minute.
    """

    data = data[data["status"].isin(GROUP_STATUSES)]

    if data.empty:
        return pd.DataFrame(columns=["species", "minute", "status"])

    folder = data["file"].map(
        lambda path: os.path.dirname(path.replace("\\", "/"))
    )
    rank = data["status"].map({s: i for i, s in enumerate(GROUP_STATUSES)})
    minutes = pd.DataFrame({
        "species": data["species"],
        "minute": folder + "|" + data["time"].dt.floor("min").astype(str),
        "rank": rank,
    })
    best = minutes.groupby(["species", "minute"], sort=False)["rank"].min().reset_index()
    best["status"] = best["rank"].map(dict(enumerate(GROUP_STATUSES)))
    return best[["species", "minute", "status"]]


def status_minutes(minutes):
    """Anzahl der Minuten je Prüfstatus (bester Status jeder Minute)."""

    if minutes.empty:
        return {status: 0 for status in GROUP_STATUSES}

    rank = minutes["status"].map({s: i for i, s in enumerate(GROUP_STATUSES)})
    best = rank.groupby(minutes["minute"]).min()
    return {
        status: int((best == i).sum()) for i, status in enumerate(GROUP_STATUSES)
    }


def group_activity(
    minutes, species, groups, lookup, by_minutes=True, hide_ungrouped=False,
):
    """
    Gruppen mit ihren Arten für das Diagramm.

    minutes: activity_minutes(), species: Arten in Darstellungsreihenfolge,
    groups: {species_key: [Gruppe, …]}, lookup: deutscher -> wissenschaftlicher
    Name. Eine Art kann in mehreren Gruppen stehen; Arten ohne Gruppe kommen
    in „ohne Gruppe“.

    Rückgabe: (Summe aller Minuten je Status, [(Gruppe, Minuten je Status,
    [(Art, Minuten je Status), …]), …]); Gruppen nach Minuten absteigend
    (by_minutes) oder in der Reihenfolge der Artenliste, „ohne Gruppe“
    zuletzt. hide_ungrouped: Arten ohne Gruppe fallen weg, auch aus der
    Summe aller Minuten.
    """

    minutes = minutes[minutes["species"].isin(species)]
    by_species = {name: part for name, part in minutes.groupby("species", sort=False)}
    members = {}

    for name in species:
        if name not in by_species:
            continue
        scientific = lookup.get(name, name)
        for group in groups.get(species_key(scientific), []) or [NO_GROUP]:
            members.setdefault(group, []).append(name)

    if hide_ungrouped:
        ungrouped = set(members.pop(NO_GROUP, []))
        minutes = minutes[~minutes["species"].isin(ungrouped)]

    result = []

    for group, names in members.items():
        part = pd.concat([by_species[name] for name in names])
        result.append((
            group,
            status_minutes(part),
            [(name, status_minutes(by_species[name])) for name in names],
        ))

    if by_minutes:
        result.sort(key=lambda item: (item[0] == NO_GROUP, -sum(item[1].values()),
                                      german_sort_key(item[0])))
    else:
        # Reihenfolge, in der die Gruppen in der Artenliste vorkommen
        order = {}
        for names in groups.values():
            for group in names:
                order.setdefault(group, len(order))
        result.sort(key=lambda item: (item[0] == NO_GROUP, order.get(item[0], len(order))))
    return status_minutes(minutes), result


def night_hours(times, start_hour=DEFAULT_DAY_START):
    """
    Stunde im „Tag“ der Achse als Zahl: start_hour bis start_hour + 24
    (Standard 12 bis 36: 12 Uhr bis 12 Uhr am Folgetag).
    """

    return (fold_to_night(times, start_hour) - NIGHT_BASE).dt.total_seconds() / 3600


def period_of(times, start_hour=DEFAULT_DAY_START):
    """
    Datum der Nacht bzw. des Tages, zu dem eine Zeit gehört: Ein Abschnitt
    beginnt um start_hour (Standard 12 Uhr: Datum des Abends).
    """

    return (times - pd.Timedelta(hours=start_hour)).dt.normalize()


def period_words(start_hour):
    """
    („Nacht“, „Nächte“), wenn ein Abschnitt Mitternacht enthält und der
    Tagesbeginn am Tag liegt (Nachtaufnahmen), sonst („Tag“, „Tage“).
    """

    return ("Nacht", "Nächte") if 6 <= start_hour <= 18 else ("Tag", "Tage")


def hour_matrix(data, species, start_hour=DEFAULT_DAY_START):
    """
    Erkennungen je Art (Zeilen, in der Reihenfolge von species) und Stunde
    (Spalten start_hour … start_hour + 23, über alle Nächte zusammengezählt).
    Die Spalten reichen lückenlos von der ersten bis zur letzten Stunde mit
    Erkennungen.
    """

    data = data[data["species"].isin(species)]
    hours = night_hours(data["time"], start_hour).astype(int)

    table = pd.crosstab(data["species"], hours)
    columns = range(int(hours.min()), int(hours.max()) + 1) if len(hours) else []

    return table.reindex(index=list(species), columns=columns, fill_value=0)


# Bester Prüfstatus einer Art in einer Nacht (Nachweismatrix)
STATUS_RANK = [STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE, STATUS_REJECTED]


def night_matrix(data, species, nights=None, start_hour=DEFAULT_DAY_START):
    """
    Nachweismatrix: Erkennungen je Art (Zeilen) und Nacht (Spalten, Datum des
    Abends) und der beste Prüfstatus jeder Zelle: bestätigt vor unsicher vor
    ungeprüft vor falsch. Leere Zellen (Anzahl 0) haben den Status ungeprüft.

    nights: alle Nächte, die als Spalte erscheinen sollen (auch ohne
    Nachweis der gezeigten Arten); Standard: die Nächte in data.
    start_hour: Beginn einer Nacht (siehe period_of).

    Rückgabe: (Anzahl, Status) als DataFrames gleicher Form.
    """

    data = data[data["species"].isin(species)]
    night = period_of(data["time"], start_hour)

    if nights is None:
        nights = night
    columns = sorted(pd.Series(nights).dropna().unique())

    counts = pd.crosstab(data["species"], night).reindex(
        index=list(species), columns=columns, fill_value=0
    )

    rank = data["status"].map({status: i for i, status in enumerate(STATUS_RANK)})
    best = rank.groupby([data["species"], night]).min().unstack()
    best = best.reindex(index=list(species), columns=columns)

    status = best.apply(
        lambda column: column.map(lambda r: STATUS_RANK[int(r)] if pd.notna(r) else STATUS_NONE)
    )

    return counts, status


# Längere Lücken ohne Aufnahme werden in der Nachweismatrix zu einer Spalte
MAX_GAP_COLUMNS = 3


def night_columns(nights, max_gap=MAX_GAP_COLUMNS):
    """
    Spalten der Nachweismatrix mit Lücken: Nächte mit Aufnahme als Timestamp,
    Nächte ohne Aufnahme als Paar (erste fehlende Nacht, Anzahl Nächte).
    Lücken bis max_gap Nächte bekommen je Nacht eine Spalte, längere eine
    einzige Spalte.
    """

    nights = sorted(pd.Series(nights).dropna().unique())
    columns = []

    for previous, night in zip([None] + nights[:-1], nights):
        if previous is not None:
            missing = (night - previous).days - 1
            if missing > max_gap:
                columns.append((previous + pd.Timedelta(days=1), missing))
            else:
                columns.extend(
                    (previous + pd.Timedelta(days=day), 1) for day in range(1, missing + 1)
                )
        columns.append(night)

    return columns


def sun_range_text(event, times, start_hour=DEFAULT_DAY_START):
    """„SU 17:54“ bzw. „SU 17:41–18:05“ für mehrere Nächte."""

    # früheste/späteste Uhrzeit über die Nacht gerechnet (ab start_hour)
    folded = fold_to_night(times, start_hour)
    earliest = times[folded == folded.min()].iloc[0].strftime("%H:%M")
    latest = times[folded == folded.max()].iloc[0].strftime("%H:%M")

    return f"{event} {earliest}" if earliest == latest else f"{event} {earliest}–{latest}"


def draw_sun(ax, data, night_mode, start_hour=DEFAULT_DAY_START):
    """
    Nacht (Sonnenuntergang bis -aufgang) blass hinterlegen, Untergang und
    Aufgang als gestrichelte Linien. Rückgabe: die gezeichneten Zeitpunkte
    (für die Achsengrenzen) oder eine leere Liste.
    """

    nights = data[["sunset", "sunrise"]].dropna().drop_duplicates()

    if nights.empty:
        return []

    line = dict(color=SUN_LINE_COLOR, linestyle="--", linewidth=1, alpha=0.8, zorder=1)
    label_transform = ax.get_xaxis_transform()

    if night_mode:
        sunsets = fold_to_night(nights["sunset"], start_hour)
        sunrises = fold_to_night(nights["sunrise"], start_hour)
        sunset = sunsets.min() + (sunsets.max() - sunsets.min()) / 2
        sunrise = sunrises.min() + (sunrises.max() - sunrises.min()) / 2

        if sunset < sunrise:
            ax.axvspan(sunset, sunrise, color=NIGHT_SHADE_COLOR, zorder=0, lw=0)
        else:
            # Tagesaufnahmen: Die Nacht liegt an beiden Rändern der Achse
            day_start = NIGHT_BASE + pd.Timedelta(hours=start_hour)
            ax.axvspan(day_start, sunrise, color=NIGHT_SHADE_COLOR, zorder=0, lw=0)
            ax.axvspan(
                sunset, day_start + pd.Timedelta(days=1),
                color=NIGHT_SHADE_COLOR, zorder=0, lw=0,
            )

        for value, event, times in (
            (sunset, "SU", nights["sunset"]), (sunrise, "SA", nights["sunrise"]),
        ):
            ax.axvline(value, **line)
            ax.text(
                value, 1.0, sun_range_text(event, times, start_hour) + " ",
                transform=label_transform, rotation=90, ha="right", va="top",
                fontsize=8, color=SUN_LINE_COLOR,
            )

        return [sunsets.min(), sunsets.max(), sunrises.min(), sunrises.max()]

    for sunset, sunrise in nights.itertuples(index=False):
        ax.axvspan(sunset, sunrise, color=NIGHT_SHADE_COLOR, zorder=0, lw=0)
        ax.axvline(sunset, **line)
        ax.axvline(sunrise, **line)

    return list(nights["sunset"]) + list(nights["sunrise"])


def fold_to_night(times, start_hour=DEFAULT_DAY_START):
    """
    Nur die Uhrzeit, durchgehend von start_hour bis start_hour am Folgetag
    (Standard: Nacht von 12 bis 12 Uhr; Tagesaufnahmen z. B. 1 bis 1 Uhr).
    """

    seconds = (times - times.dt.normalize()).dt.total_seconds()
    seconds = seconds.where(seconds >= start_hour * 3600, seconds + 24 * 3600)

    return NIGHT_BASE + pd.to_timedelta(seconds, unit="s")


def recorded_periods_dates(periods, start_hour=DEFAULT_DAY_START):
    """Nächte (bzw. Tage, siehe period_of), in denen aufgenommen wurde."""

    if periods is None or periods.empty:
        return pd.Series(dtype="datetime64[ns]")

    dates = []
    for start, end in periods[["start", "end"]].itertuples(index=False):
        first, last = period_of(pd.Series([start, end - pd.Timedelta(seconds=1)]), start_hour)
        dates.extend(pd.date_range(first, max(first, last), freq="D"))

    return pd.Series(dates, dtype="datetime64[ns]")


def day_gaps(periods, start_hour=DEFAULT_DAY_START):
    """
    Tageszeiten, zu denen an keinem Tag aufgenommen wurde, als Stunden der
    Achse (start_hour … start_hour + 24, siehe night_hours): Liste (von, bis)
    und der Bereich mit Aufnahmen (erste, letzte Stunde) oder None.
    """

    minutes = day_minutes_recorded(periods)

    if not minutes.any():
        return [], None

    order = (start_hour * 60 + np.arange(1440)) % 1440
    empty = minutes[order] == 0

    spans = []
    position = 0
    while position < 1440:
        if empty[position]:
            end = position
            while end < 1440 and empty[end]:
                end += 1
            spans.append((start_hour + position / 60, start_hour + end / 60))
            position = end
        else:
            position += 1

    recorded = np.flatnonzero(~empty)
    return spans, (start_hour + recorded[0] / 60, start_hour + (recorded[-1] + 1) / 60)


def detection_day_start(times):
    """
    Tagesbeginn ohne bekannte Aufnahmezeiten: mitten in der längsten
    täglichen Pause ohne Erkennung, wenn sie mindestens sechs Stunden lang
    ist, sonst 12 Uhr.
    """

    times = pd.Series(times).dropna()
    pseudo = pd.DataFrame({"start": times, "end": times + pd.Timedelta(minutes=1)})
    return day_start_hour(pseudo, min_gap_hours=6)


def italic(text):
    """Kursiv über Mathtext (gleiche Schriftfamilie wie der übrige Text)."""

    if re.fullmatch(r"[A-Za-z][A-Za-z .]*", text):
        return r"$\mathit{" + text.replace(" ", r"\ ") + "}$"

    return text


# ============================================================
# Dialog: Diagramm-Einstellungen
# ============================================================

class ChartSettingsDialog(QDialog):

    def __init__(
        self, species, settings, parent=None, accept_text="Diagramm erstellen",
        on_list=None, list_label="",
    ):
        """
        on_list: Arten aus species, die auf der Artenliste stehen
        (None = keine Artenliste gewählt), list_label: Name der Artenliste.
        """
        super().__init__(parent)

        self.setWindowTitle("Diagramm-Einstellungen")
        self.resize(760, 560)

        self.species = list(species)
        self.settings = settings
        self.on_list = None if on_list is None else set(on_list)

        layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        layout.addLayout(columns)

        # ---------------- Arten ----------------
        species_box = QGroupBox("Arten")
        species_layout = QVBoxLayout(species_box)

        self.species_search = QLineEdit()
        self.species_search.setPlaceholderText("Art suchen …")
        self.species_search.setClearButtonEnabled(True)
        self.species_search.textChanged.connect(self._filter_species)
        species_layout.addWidget(self.species_search)

        self.species_list_checkbox = QCheckBox("Nur Arten der Artenliste")
        if self.on_list is None:
            self.species_list_checkbox.setEnabled(False)
            self.species_list_checkbox.setToolTip(
                "Keine Artenliste gewählt („Artenliste …“ im Hauptfenster)."
            )
        else:
            self.species_list_checkbox.setText(
                f"Nur Arten der Artenliste ({len(self.on_list)} von {len(self.species)})"
            )
            self.species_list_checkbox.setToolTip(
                "Nur Arten ins Diagramm übernehmen, die auf der Artenliste stehen\n"
                f"({list_label or 'Artenliste'}); die übrigen werden ausgeblendet."
            )
            self.species_list_checkbox.setChecked(settings.only_species_list)
        self.species_list_checkbox.toggled.connect(self._update_species_visibility)
        species_layout.addWidget(self.species_list_checkbox)

        self.list_widget = QListWidget()
        species_layout.addWidget(self.list_widget)

        for name in self.species:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(
                Qt.Unchecked if name in settings.excluded_species else Qt.Checked
            )
            self.list_widget.addItem(item)

        self._update_species_visibility()

        select_all = QPushButton("Alle")
        select_none = QPushButton("Keine")
        select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))

        species_buttons = QHBoxLayout()
        species_buttons.addWidget(select_all)
        species_buttons.addWidget(select_none)
        species_buttons.addStretch()
        species_layout.addLayout(species_buttons)

        species_layout.addWidget(self._hint(
            "„Alle“ / „Keine“ gelten für die angezeigten Arten.\n"
            "Abgewählte Arten bleiben auch für andere CSV-Dateien abgewählt."
        ))

        columns.addWidget(species_box, 1)

        right = QVBoxLayout()
        columns.addLayout(right, 1)

        # ---------------- Erkennungen ----------------
        detections_box = QGroupBox("Erkennungen")
        detections_layout = QVBoxLayout(detections_box)

        detections_layout.addWidget(QLabel("Prüfung:"))

        self.status_checkboxes = {}
        status_layout = QHBoxLayout()

        for status, label in STATUS_LABELS.items():
            checkbox = QCheckBox(REVIEW_DISPLAY.get(status, label))
            checkbox.setChecked(status in settings.statuses)
            self.status_checkboxes[status] = checkbox
            status_layout.addWidget(checkbox)

        status_layout.addStretch()
        detections_layout.addLayout(status_layout)

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setChecked(settings.use_corrected)
        detections_layout.addWidget(self.corrected_checkbox)
        detections_layout.addWidget(self._hint(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        ))

        confidence_layout = QHBoxLayout()

        self.confidence_range = ConfidenceRangeWidget(
            settings.min_confidence, settings.max_confidence,
            tooltip="Gilt nicht für bestätigte Erkennungen.",
        )
        confidence_layout.addWidget(self.confidence_range)
        confidence_layout.addStretch()

        detections_layout.addLayout(confidence_layout)
        detections_layout.addWidget(self._hint(
            "Gilt nicht für bestätigte Erkennungen."
        ))

        right.addWidget(detections_box)

        # ---------------- Darstellung ----------------
        display_box = QGroupBox("Darstellung")
        display_layout = QFormLayout(display_box)

        self.chart_type_combo = self._combo(ChartSettings.CHART_TYPES, settings.chart_type)
        self.chart_type_combo.setToolTip(
            "Rufzeiten: jede Erkennung als Strich auf der Zeitachse.\n"
            "Heatmap: Erkennungen je Art und Stunde, alle Nächte zusammengezählt.\n"
            "Nachweismatrix: in welcher Nacht die Art nachgewiesen wurde,\n"
            "Farbe = bester Prüfstatus, Zahl = Erkennungen in der Nacht.\n"
            "Gruppe und Art: Minuten mit Rufaktivität je Gruppe und Art,\n"
            "Balkenteile nach Prüfstatus; Gruppen aus der Artenliste\n"
            "(„# Gruppe: …“ oder Spalte „Gruppe“), sonst Vogelgruppen."
        )
        display_layout.addRow("Diagramm:", self.chart_type_combo)

        self.time_axis_combo = self._combo(ChartSettings.TIME_AXES, settings.time_axis)
        display_layout.addRow("Zeitachse:", self.time_axis_combo)

        self.color_combo = self._combo(ChartSettings.COLORS, settings.color_by)
        display_layout.addRow("Farbe:", self.color_combo)

        self.sort_combo = self._combo(ChartSettings.SORTS, settings.sort)
        display_layout.addRow("Arten sortieren:", self.sort_combo)

        self.names_combo = self._combo(ChartSettings.NAME_STYLES, settings.names)
        display_layout.addRow("Artnamen:", self.names_combo)

        self.min_count_spin = QSpinBox()
        self.min_count_spin.setRange(1, 100000)
        self.min_count_spin.setValue(settings.min_count)
        self.min_count_spin.setSuffix(" Erkennungen")
        self.min_count_spin.setSpecialValueText("alle Arten")
        self.min_count_spin.setToolTip(
            "Arten mit weniger Erkennungen werden ausgeblendet,\n"
            "z. B. um bei ungeprüften Daten Einzelmeldungen wegzulassen."
        )
        display_layout.addRow("Arten ab:", self.min_count_spin)

        self.counts_checkbox = QCheckBox("Anzahl der Erkennungen als Spalte rechts")
        self.counts_checkbox.setChecked(settings.show_counts)
        display_layout.addRow("", self.counts_checkbox)

        self.sun_checkbox = QCheckBox("Sonnenuntergang und -aufgang einzeichnen")
        self.sun_checkbox.setToolTip(
            "Nacht blau hinterlegt, Untergang (SU) und Aufgang (SA) gestrichelt.\n"
            f"Braucht den Standort der Recorder („{with_emoji('📍', 'Standort …')}“)."
        )
        self.sun_checkbox.setChecked(settings.show_sun)
        display_layout.addRow("", self.sun_checkbox)

        self.ungrouped_checkbox = QCheckBox("Arten ohne Gruppe ausblenden")
        self.ungrouped_checkbox.setToolTip(
            "Nur im Diagramm „Gruppe und Art“: Arten, die in keiner Gruppe der\n"
            "Artenliste stehen, fallen weg, auch aus „Alle Arten“."
        )
        self.ungrouped_checkbox.setChecked(settings.hide_ungrouped)
        display_layout.addRow("", self.ungrouped_checkbox)

        self.title_edit = QLineEdit(settings.title)
        self.title_edit.setPlaceholderText("ohne Titel")
        display_layout.addRow("Titel:", self.title_edit)

        right.addWidget(display_box)
        right.addStretch()

        self.chart_type_combo.currentIndexChanged.connect(self._update_display_options)
        self._update_display_options()

        # ---------------- Buttons ----------------
        cancel_button = QPushButton("Abbrechen")
        ok_button = QPushButton(accept_text)
        ok_button.setDefault(True)
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(ok_button)
        layout.addLayout(button_layout)

    @staticmethod
    def _hint(text):
        label = QLabel(text)
        label.setStyleSheet("color: gray;")
        return label

    @staticmethod
    def _combo(options, current):
        combo = QComboBox()
        for key, label in options.items():
            combo.addItem(label, key)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        return combo

    def _items(self):
        return (self.list_widget.item(i) for i in range(self.list_widget.count()))

    def _set_all(self, state):
        for item in self._items():
            if not item.isHidden():
                item.setCheckState(state)

    def _list_only(self):
        return self.on_list is not None and self.species_list_checkbox.isChecked()

    def _filter_species(self, _text=None):
        self._update_species_visibility()

    def _update_species_visibility(self, _checked=None):
        text = self.species_search.text().strip().casefold()
        list_only = self._list_only()
        for item in self._items():
            item.setHidden(
                (bool(text) and text not in item.text().casefold())
                or (list_only and item.text() not in self.on_list)
            )

    def _update_display_options(self):
        # Zeitachse und Farbe gibt es nur bei den Rufzeiten
        chart_type = self.chart_type_combo.currentData()
        timeline = chart_type == "timeline"
        self.time_axis_combo.setEnabled(timeline)
        self.color_combo.setEnabled(timeline)
        # Gruppen: Zahlen stehen immer rechts, keine Zeitachse
        groups = chart_type == "groups"
        self.counts_checkbox.setEnabled(not groups)
        self.sun_checkbox.setEnabled(not groups)
        self.ungrouped_checkbox.setEnabled(groups)

    def accept(self):

        list_only = self._list_only()

        if all(
            item.checkState() != Qt.Checked
            or (list_only and item.text() not in self.on_list)
            for item in self._items()
        ):
            QMessageBox.information(
                self, "Diagramm", "Bitte mindestens eine Art auswählen."
            )
            return

        if not any(c.isChecked() for c in self.status_checkboxes.values()):
            QMessageBox.information(
                self, "Diagramm", "Bitte mindestens einen Prüfstatus auswählen."
            )
            return

        super().accept()

    def chart_settings(self):

        settings = ChartSettings()

        unchecked = {
            item.text() for item in self._items() if item.checkState() != Qt.Checked
        }

        # Abwahlen von Arten, die in dieser CSV nicht vorkommen, bleiben erhalten
        settings.excluded_species = (
            self.settings.excluded_species - set(self.species)
        ) | unchecked

        settings.statuses = {
            status for status, c in self.status_checkboxes.items() if c.isChecked()
        }
        settings.use_corrected = self.corrected_checkbox.isChecked()
        settings.min_confidence = round(self.confidence_range.minimum(), 2)
        settings.max_confidence = round(self.confidence_range.maximum(), 2)
        settings.chart_type = self.chart_type_combo.currentData()
        settings.time_axis = self.time_axis_combo.currentData()
        settings.color_by = self.color_combo.currentData()
        settings.sort = self.sort_combo.currentData()
        settings.min_count = self.min_count_spin.value()
        settings.names = self.names_combo.currentData()
        settings.show_counts = self.counts_checkbox.isChecked()
        settings.show_sun = self.sun_checkbox.isChecked()
        settings.hide_ungrouped = self.ungrouped_checkbox.isChecked()
        # ohne Artenliste bleibt die gespeicherte Wahl erhalten
        settings.only_species_list = (
            self.species_list_checkbox.isChecked() if self.on_list is not None
            else self.settings.only_species_list
        )
        settings.title = self.title_edit.text().strip()

        return settings


# ============================================================
# Diagrammfenster
# ============================================================

# Farben nach Prüfstatus; Zeichenreihenfolge: ungeprüft zuunterst
CHART_STATUS_COLORS = {
    STATUS_CONFIRMED: REVIEW_COLORS[STATUS_CONFIRMED],
    STATUS_UNCERTAIN: REVIEW_COLORS[STATUS_UNCERTAIN],
    STATUS_NONE: "#8c96a3",
    STATUS_REJECTED: REVIEW_COLORS[STATUS_REJECTED],
}
# Diagramm „Aktivität je Gruppe und Art“
GROUP_COLORS = [
    "#3e8e5a", "#6d4c9f", "#2f7fa3", "#b5476b", "#c0782b",
    "#2f5fb3", "#8a5a3c", "#4a7a7a", "#a33b3b", "#7a8a2e",
]
GROUP_NONE_COLOR = "#6b7280"
GROUP_TOTAL_COLOR = "#4a5568"
GROUP_LEGEND_COLOR = "#4a5568"
GROUP_UNCHECKED_COLOR = "#c3c8cf"
GROUP_TRACK_COLOR = "#eeece6"
GROUP_UNCERTAIN_ALPHA = 0.4
CHART_STATUS_DRAW_ORDER = [STATUS_NONE, STATUS_REJECTED, STATUS_UNCERTAIN, STATUS_CONFIRMED]

SINGLE_COLOR = "#2b6cb0"
COUNT_BAR_COLOR = "#8fb3d9"
CONFIDENCE_CMAP = LinearSegmentedColormap.from_list(
    "confidence", ["#9ecae1", "#4a98c9", "#2171b5", "#08306b"]
)
HEAT_CMAP = LinearSegmentedColormap.from_list(
    "heat", ["#e3eef9", "#9cc3e4", "#3f84c4", "#174a8b", "#0b2350"]
)
HEAT_EMPTY_COLOR = "#f3f4f6"
HEAT_EDGE_COLOR = "white"
ROW_LINE_COLOR = "#e4e7eb"
# Linien zwischen den Artzeilen: vor den Daten, damit man jede Zeile bis zur
# Anzahlspalte rechts verfolgen kann
ROW_SEPARATOR_COLOR = "#aeb6c1"
GRID_COLOR = "#d5d9de"
MIDNIGHT_COLOR = "#8a939e"

# Höhe je Art und für Titel, Legende und Zeitachse (Zoll)
CHART_ROW_HEIGHT = 0.24
CHART_EXTRA_HEIGHT = 1.9
TIMELINE_MARKER_SIZE = 110

# Höchstbreite einer Nacht in der Nachweismatrix (Zoll)
NIGHT_CELL_MAX_WIDTH = 0.8

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# Nächte ohne Aufnahme in der Nachweismatrix
# Zeiten ohne Aufnahme: schraffiert
GAP_FACE_COLOR = "white"
GAP_HATCH_COLOR = "#c3c9d1"
GAP_LABEL_COLOR = "#9aa3ad"
GAP_TEXT = "schraffiert = keine Aufnahme"


def draw_gap(ax, low, high):
    """Zeit ohne Aufnahme (von low bis high auf der x-Achse) schraffieren."""

    ax.axvspan(
        low, high, facecolor=GAP_FACE_COLOR, edgecolor=GAP_HATCH_COLOR,
        hatch="////", linewidth=0, zorder=0.6,
    )


def hours_to_axis(hours):
    """Stunde der Achse „alle Nächte übereinander“ als Zeitpunkt."""

    return NIGHT_BASE + pd.Timedelta(hours=hours)


def weekday_date(value, _pos=None):
    """Achsenbeschriftung „Sa 28.02.“ (unabhängig von der Systemsprache)."""

    day = mdates.num2date(value)
    return f"{WEEKDAYS[day.weekday()]} {day:%d.%m.}"


def night_column_label(column):
    """Beschriftung einer Spalte der Nachweismatrix (siehe night_columns)."""

    if isinstance(column, pd.Timestamp):
        return weekday_date(mdates.date2num(column))

    first, missing = column
    if missing == 1:
        return weekday_date(mdates.date2num(first))

    last = first + pd.Timedelta(days=missing - 1)
    return f"{first:%d.%m.}–{last:%d.%m.}"


def format_time_axis(ax, night):
    """
    Zeitachse der Rufzeiten beschriften. Bis zwei Wochen: Mitternacht als
    kräftige Linie mit Wochentag und Datum, dazu Stundenstriche. Rückgabe:
    True, wenn die Beschriftung schräg gestellt werden soll.
    """

    low, high = ax.get_xlim()
    span = high - low  # in Tagen

    ax.grid(True, axis="x", which="major", color=GRID_COLOR, linewidth=0.8)
    ax.grid(True, axis="x", which="minor", color=ROW_LINE_COLOR, linewidth=0.5)

    if night:
        ax.xaxis.set_major_locator(
            mdates.HourLocator(byhour=range(0, 24, 2 if span > 0.5 else 1))
        )
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.xaxis.set_minor_locator(mdates.HourLocator())

        midnight = NIGHT_BASE + pd.Timedelta(days=1)
        if low < mdates.date2num(midnight) < high:
            ax.axvline(midnight, color=MIDNIGHT_COLOR, linewidth=1.2, zorder=1)

        return False

    if span <= 14:
        ax.xaxis.set_major_locator(mdates.DayLocator())
        ax.xaxis.set_major_formatter(ticker.FuncFormatter(weekday_date))
        ax.xaxis.set_minor_locator(
            mdates.HourLocator(byhour=range(0, 24, 3 if span <= 2 else 6))
        )
        ax.grid(True, axis="x", which="major", color=MIDNIGHT_COLOR, linewidth=1.2)

        if span <= 4:
            # Stunden direkt an der Achse, Datum darunter
            ax.xaxis.set_minor_formatter(mdates.DateFormatter("%H"))
            ax.tick_params(axis="x", which="minor", labelsize=7, labelcolor="#5f6b7a")
            ax.tick_params(axis="x", which="major", pad=13)

        return False

    locator = mdates.AutoDateLocator()
    ax.xaxis.set_major_locator(locator)
    # Deutsches Datumsformat; das Jahr steht in der Achsenbeschriftung
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(
        locator,
        formats=["%Y", "%m.%Y", "%d.%m.", "%H:%M", "%H:%M", "%S"],
        zero_formats=["", "%Y", "%d.%m.", "%d.%m.", "%H:%M", "%H:%M"],
        show_offset=False,
    ))

    return True


class ScrollingFigureCanvas(FigureCanvas):
    """Das Mausrad scrollt das Fenster (das Diagramm selbst zoomt nicht)."""

    def wheelEvent(self, event):
        event.ignore()


class BirdNETChartWindow(QMainWindow):

    settingsRequested = pyqtSignal()
    refreshRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)

        self.setWindowTitle("BirdNET – Rufaktivität")
        self.resize(1200, 750)

        self.dataframe = pd.DataFrame(columns=CHART_COLUMNS)
        self.settings = ChartSettings()
        self.allowed = None
        self.list_label = ""
        self.groups, self.groups_label = {}, ""
        self.periods = None
        self.start_hour = DEFAULT_DAY_START
        self.scientific_names = {}

        self.figure = new_figure()
        self.canvas = ScrollingFigureCanvas(self.figure)
        self.chart_height = 0.0
        self.spare_axes = None

        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.setInterval(200)
        self.resize_timer.timeout.connect(self.create_chart)

        # Viele Arten: Das Diagramm wird höher, das Fenster scrollt
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(self.canvas)
        self.setCentralWidget(self.scroll_area)

        self.settings_action = QAction("Einstellungen …", self)
        self.settings_action.triggered.connect(self.settingsRequested.emit)

        self.refresh_action = QAction("Aktualisieren", self)
        self.refresh_action.setToolTip("Mit den aktuellen Prüfungen neu zeichnen")
        self.refresh_action.triggered.connect(self.refreshRequested.emit)

        self.save_action = QAction("Als PNG speichern …", self)
        self.save_action.triggered.connect(self.save_png)

        toolbar = QToolBar("Diagramm")
        toolbar.setMovable(False)
        toolbar.addAction(self.settings_action)
        toolbar.addAction(self.refresh_action)
        toolbar.addAction(self.save_action)
        self.addToolBar(toolbar)

        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.show_context_menu)

    def set_data(
        self, dataframe, settings, allowed=None, list_label="", periods=None,
        groups=None,
    ):
        """
        allowed: Artenliste (species_key-Schlüssel, None = keine),
        list_label: Name der Artenliste,
        groups: ({species_key: [Gruppe, …]}, Bezeichnung) für das Diagramm
        „Aktivität je Gruppe und Art“ oder None,
        periods: Aufnahmezeiträume (DataFrame "start", "end", siehe
        recordings) oder None, wenn sie unbekannt sind.
        """

        self.dataframe = dataframe[CHART_COLUMNS].copy()
        self.settings = settings
        self.allowed = allowed
        self.list_label = list_label
        self.groups, self.groups_label = groups or ({}, "")
        self.periods = periods if periods is not None and not periods.empty else None

        # auch für korrigierte Arten, die BirdNET nie gemeldet hat
        self.scientific_names = scientific_lookup(self.dataframe)

        self.create_chart()

    def _show_message(self, ax, text):
        ax.set_axis_off()
        ax.text(0.5, 0.5, text, ha="center", va="center", transform=ax.transAxes)
        self.canvas.draw()

    def species_label(self, name):

        label = name

        if self.settings.names == "both":
            scientific = self.scientific_names.get(name, "")
            if scientific and scientific != name:
                label += f" ({italic(scientific)})"

        return label

    def _fit_height(self, rows):
        """Höhe nach Artenzahl; bei vielen Arten scrollt das Fenster."""

        self.chart_height = rows * CHART_ROW_HEIGHT + CHART_EXTRA_HEIGHT
        ratio = getattr(self.canvas, "device_pixel_ratio", 1) or 1
        self.canvas.setMinimumHeight(int(self.chart_height * self.figure.dpi / ratio))

    def create_chart(self):

        self.figure.clear()
        settings = self.settings

        # Tatsächliche Rufzeit: Dateistart (AudioMoth-Dateiname) + Start (s)
        data = chart_detections(self.dataframe, settings, self.allowed)
        all_times = detection_times(self.dataframe).dropna()

        # Beginn eines „Tages“ der Achse: mitten in der täglichen
        # Aufnahmepause (Nachtaufnahmen etwa 13 Uhr, Tagaufnahmen etwa 1 Uhr)
        self.start_hour = (
            day_start_hour(self.periods) if self.periods is not None
            else detection_day_start(all_times)
        )
        species, counts = chart_species(
            data, settings.sort, settings.min_count, self.start_hour
        )

        if not species:
            self.canvas.setMinimumHeight(0)
            self._show_message(
                self.figure.add_subplot(111),
                "Keine Erkennungen für die gewählten Einstellungen."
                if data.empty else
                f"Keine Art mit mindestens {settings.min_count} Erkennungen.",
            )
            return

        hidden = data["species"].nunique() - len(species)
        # Nachweismatrix: alle Nächte mit Aufnahme bzw. mit Erkennungen (auch
        # ausgefilterten) als Spalten, Nächte ohne Aufnahme als Lücke dazwischen
        all_nights = pd.concat([
            period_of(all_times, self.start_hour),
            recorded_periods_dates(self.periods, self.start_hour),
        ])
        columns = night_columns(all_nights)
        data = data[data["species"].isin(species)]

        if settings.chart_type == "groups":
            ax = self._draw_groups(data, species)
            if ax is None:
                return
        else:
            ax = self._draw_species_chart(data, species, counts, columns)

        if hidden:
            ax.set_xlabel(
                ax.get_xlabel() + "\n"
                + (f"{hidden} Art" if hidden == 1 else f"{hidden} Arten")
                + f" mit weniger als {settings.min_count} Erkennungen ausgeblendet"
            )

        if settings.only_species_list and self.allowed is not None:
            ax.set_xlabel(
                ax.get_xlabel() + "\n"
                + f"nur Arten der Artenliste ({self.list_label or 'Artenliste'})"
            )

        if settings.title:
            ax.set_title(settings.title, loc="left")

        self.canvas.draw()

    def _draw_species_chart(self, data, species, counts, columns):
        """Rufzeiten, Heatmap und Nachweismatrix: eine Zeile je Art."""

        settings = self.settings
        self._fit_height(len(species))

        ax, ax_counts = self._make_axes(
            [self.species_label(name) for name in species], len(columns)
        )

        rows = pd.Series(range(len(species)), index=species)

        if settings.chart_type == "hours":
            self._draw_hours(ax, data, species)
        elif settings.chart_type == "nights":
            self._draw_nights(ax, data, species, columns)
        else:
            self._draw_timeline(ax, data, rows)

        # Arten von oben nach unten
        ax.set_yticks(range(len(species)))
        ax.set_yticklabels([self.species_label(name) for name in species])
        ax.set_ylim(len(species) - 0.5, -0.5)

        # Linien zwischen den Zeilen vor den Daten, über die volle Breite
        separators = [[(0, y), (1, y)] for y in np.arange(1, len(species)) - 0.5]

        for axes in (ax, ax_counts):
            if axes is not None:
                axes.tick_params(axis="y", which="both", length=0)
                axes.set_axisbelow(True)
                axes.add_collection(LineCollection(
                    separators, transform=axes.get_yaxis_transform(),
                    colors=ROW_SEPARATOR_COLOR, linewidths=0.7, zorder=2.5,
                ), autolim=False)

        if ax_counts is not None:
            self._draw_counts(ax_counts, data, species, counts)

        return ax

    def _figure_width(self):
        """Breite, die das Diagramm bekommt (Zoll), auch vor dem ersten Anzeigen."""

        pixels = (
            self.scroll_area.viewport().width() if self.isVisible() else self.width() - 20
        )
        ratio = getattr(self.canvas, "device_pixel_ratio", 1) or 1
        return pixels * ratio / self.figure.dpi

    def _make_axes(self, labels, nights):
        """
        Diagrammachse und (optional) Anzahlspalte rechts. In der
        Nachweismatrix sind die Nächte höchstens NIGHT_CELL_MAX_WIDTH breit;
        die Anzahlspalte rückt dann direkt an die Matrix, rechts bleibt Platz.
        """

        settings = self.settings
        counts_width = 0.9 if settings.show_counts else 0.0
        widths = [10.0, 1.0] if settings.show_counts else [10.0]
        spacer = 0.0
        self.spare_axes = None

        if settings.chart_type == "nights":
            label_width = max(len(label) for label in labels) * 0.075 + 0.5
            free = self._figure_width() - label_width - counts_width - 0.4
            matrix = nights * NIGHT_CELL_MAX_WIDTH
            if free > matrix:
                spacer = free - matrix
                widths = [matrix] + ([counts_width] if settings.show_counts else [])

        if spacer:
            widths.append(spacer)

        if len(widths) == 1:
            return self.figure.add_subplot(111), None

        axes = list(self.figure.subplots(
            1, len(widths), sharey=True, gridspec_kw={"width_ratios": widths}
        ))

        # freier Platz rechts: Platz für die Legende
        self.spare_axes = axes.pop() if spacer else None
        if self.spare_axes is not None:
            self.spare_axes.set_axis_off()

        return axes[0], (axes[1] if settings.show_counts else None)

    def resizeEvent(self, event):
        super().resizeEvent(event)

        # Die Höchstbreite der Nächte hängt von der Fensterbreite ab
        timer = getattr(self, "resize_timer", None)
        if timer and self.settings.chart_type == "nights" and not self.dataframe.empty:
            timer.start()

    def _colorbar(self, mappable, axes, label):

        shrink = min(1.0, 3.5 / self.chart_height)
        colorbar = self.figure.colorbar(
            mappable, ax=[a for a in axes if a is not None],
            location="right", shrink=shrink, pad=0.01, aspect=20 * shrink,
        )
        colorbar.set_label(label)
        colorbar.ax.yaxis.set_major_formatter(
            ticker.FuncFormatter(lambda value, _pos: f"{value:g}".replace(".", ","))
        )
        return colorbar

    def _draw_timeline(self, ax, data, rows):
        """Jede Erkennung als senkrechter Strich in der Zeile ihrer Art."""

        settings = self.settings
        night = settings.time_axis == "night"

        start_hour = self.start_hour
        times = fold_to_night(data["time"], start_hour) if night else data["time"]
        y = data["species"].map(rows)
        style = dict(marker="|", s=TIMELINE_MARKER_SIZE, linewidths=1.1, zorder=2)

        if settings.color_by == "status":
            handles = {}
            for status in CHART_STATUS_DRAW_ORDER:
                mask = data["status"] == status
                if mask.any():
                    handles[status] = ax.scatter(
                        times[mask], y[mask], color=CHART_STATUS_COLORS[status],
                        alpha=0.7, label=f"{STATUS_LABELS[status]} ({int(mask.sum())})",
                        **style,
                    )
            order = [handles[s] for s in STATUS_LABELS if s in handles]
            ax.legend(
                handles=order, loc="lower right", bbox_to_anchor=(1.0, 1.0),
                ncol=len(order), frameon=False, fontsize=8,
                handletextpad=0.2, columnspacing=1.2, borderaxespad=0.2,
            )
        elif settings.color_by == "confidence":
            confidence = data["confidence"]
            points = ax.scatter(
                times, y, c=confidence, cmap=CONFIDENCE_CMAP,
                vmin=max(0.0, min(settings.min_confidence, confidence.min())), vmax=1.0,
                alpha=0.85, **style,
            )
            self._colorbar(points, ax.figure.axes, "Confidence")
        else:
            ax.scatter(times, y, color=SINGLE_COLOR, alpha=0.6, **style)

        # Sonnenuntergang und -aufgang (wenn ein Standort festgelegt ist)
        sun_times = draw_sun(ax, data, night, start_hour) if settings.show_sun else []

        # Aufnahmezeiten: ganze Aufnahmezeit zeigen, Lücken schraffiert
        periods = self.periods
        recorded = []
        if periods is not None:
            if night:
                spans, recorded_range = day_gaps(periods, start_hour)
                recorded = [hours_to_axis(h) for h in recorded_range or []]
            else:
                recorded = [periods["start"].min(), periods["end"].max()]

        values = list(times) + sun_times + recorded
        margin = pd.Timedelta(minutes=20)
        low, high = min(values) - margin, max(values) + margin
        if night:
            # nicht über den „Tag“ der Achse hinaus
            low = max(low, hours_to_axis(start_hour))
            high = min(high, hours_to_axis(start_hour + 24))
        ax.set_xlim(low, high)

        gaps = []
        if periods is not None:
            if night:
                gaps = [(hours_to_axis(a), hours_to_axis(b)) for a, b in spans]
            else:
                gaps = gaps_between(periods, low, high)
            for first, last in gaps:
                draw_gap(ax, first, last)

        notes = (
            (" · Nacht blau hinterlegt" if sun_times else "")
            + (" · " + GAP_TEXT if gaps else "")
        )

        rotate = format_time_axis(ax, night)

        if night:
            ax.set_xlabel(
                f"Uhrzeit des Rufs (alle {period_words(start_hour)[1]} übereinander)"
                + notes
            )
        else:
            years = sorted(data["time"].dt.year.unique())
            year_text = (
                str(years[0]) if len(years) == 1 else f"{years[0]}–{years[-1]}"
            )
            ax.set_xlabel(f"Datum und Uhrzeit des Rufs ({year_text})" + notes)

        if rotate:
            for label in ax.get_xticklabels():
                label.set_rotation(45)
                label.set_horizontalalignment("right")

    def _draw_hours(self, ax, data, species):
        """Heatmap: Erkennungen je Art und Stunde, alle Nächte zusammen."""

        start_hour = self.start_hour
        table = hour_matrix(data, species, start_hour)
        first, last = table.columns[0], table.columns[-1] + 1

        # ganze Aufnahmezeit zeigen, Stunden ganz ohne Aufnahme schraffiert
        spans, recorded = day_gaps(self.periods, start_hour)
        if recorded:
            first = min(first, math.floor(recorded[0]))
            last = max(last, math.ceil(recorded[1]))
            table = table.reindex(columns=range(first, last), fill_value=0)

        nights = data[["sunset", "sunrise"]].dropna().drop_duplicates()
        show_sun = self.settings.show_sun and not nights.empty

        if show_sun:
            sunsets = night_hours(nights["sunset"], start_hour)
            sunrises = night_hours(nights["sunrise"], start_hour)
            first = min(first, math.floor(sunsets.min()))
            last = max(last, math.ceil(sunrises.max()))
            table = table.reindex(columns=range(first, last), fill_value=0)

        values = table.to_numpy(dtype=float)

        mesh = ax.pcolormesh(
            np.arange(first, last + 1), np.arange(len(species) + 1) - 0.5,
            np.ma.masked_equal(values, 0),
            cmap=HEAT_CMAP, norm=LogNorm(vmin=1, vmax=max(2.0, values.max())),
            edgecolors=HEAT_EDGE_COLOR, linewidth=0.8,
        )
        ax.set_facecolor(HEAT_EMPTY_COLOR)

        gap_hours = [
            hour for hour in range(first, last)
            if any(a <= hour and hour + 1 <= b for a, b in spans)
        ]
        for hour in gap_hours:
            draw_gap(ax, hour, hour + 1)

        # Anzahl in der Zelle, auf dunklen Zellen weiß
        for (row, column), value in np.ndenumerate(values):
            if value:
                ax.text(
                    first + column + 0.5, row, f"{int(value)}",
                    ha="center", va="center", fontsize=7,
                    color="white" if mesh.norm(value) > 0.55 else "#1f2933",
                )

        if first < 24 < last:
            ax.axvline(24, color=MIDNIGHT_COLOR, linewidth=1.4, zorder=2)

        if show_sun:
            label_transform = ax.get_xaxis_transform()
            for event, hours, times in (
                ("SU", sunsets, nights["sunset"]), ("SA", sunrises, nights["sunrise"]),
            ):
                value = hours.min() + (hours.max() - hours.min()) / 2
                ax.axvline(
                    value, color=SUN_LINE_COLOR, linestyle="--", linewidth=1.2, zorder=3
                )
                ax.text(
                    value, 0.995, sun_range_text(event, times, start_hour) + " ",
                    transform=label_transform, rotation=90, ha="right", va="top",
                    fontsize=8, color=SUN_LINE_COLOR, zorder=4,
                    bbox=dict(facecolor="white", edgecolor="none", alpha=0.8, pad=1),
                )

        ax.set_xlim(first, last)
        ax.set_xticks(np.arange(first, last) + 0.5)
        ax.set_xticklabels([f"{hour % 24:02d}" for hour in range(first, last)])
        ax.tick_params(axis="x", length=0)
        ax.grid(False, axis="x")
        ax.set_xlabel(
            "Stunde (18 = 18:00–18:59 Uhr), "
            f"alle {period_words(start_hour)[1]} zusammengezählt"
            + (" · " + GAP_TEXT if gap_hours else "")
        )

        self._colorbar(
            mesh, ax.figure.axes, "Erkennungen pro Stunde (logarithmisch)"
        )

    def _draw_nights(self, ax, data, species, columns):
        """
        Nachweismatrix: Nacht mit Nachweis gefüllt, Farbe = bester Prüfstatus.
        Nächte ohne Aufnahme (columns: siehe night_columns) bleiben als
        weiße Lücke frei.
        """

        nights = [c for c in columns if isinstance(c, pd.Timestamp)]
        counts, status = night_matrix(data, species, nights, self.start_hour)
        self.night_counts = counts

        # Matrix über alle Spalten; Lückenspalten bleiben leer
        positions = [i for i, c in enumerate(columns) if isinstance(c, pd.Timestamp)]
        gaps = [i for i, c in enumerate(columns) if not isinstance(c, pd.Timestamp)]
        values = np.zeros((len(species), len(columns)), dtype=int)
        codes = np.zeros((len(species), len(columns)))
        values[:, positions] = counts.to_numpy()
        codes[:, positions] = status.apply(
            lambda c: c.map(STATUS_RANK.index)
        ).to_numpy(dtype=float)

        mesh = ax.pcolormesh(
            np.arange(len(columns) + 1) - 0.5, np.arange(len(species) + 1) - 0.5,
            np.ma.masked_where(values == 0, codes),
            cmap=ListedColormap([CHART_STATUS_COLORS[s] for s in STATUS_RANK]),
            vmin=-0.5, vmax=len(STATUS_RANK) - 0.5,
            edgecolors=HEAT_EDGE_COLOR, linewidth=1.0,
        )
        ax.set_facecolor(HEAT_EMPTY_COLOR)

        for column in gaps:
            draw_gap(ax, column - 0.5, column + 0.5)

        if len(columns) <= 45:
            for (row, column), value in np.ndenumerate(values):
                if value:
                    ax.text(
                        column, row, f"{int(value)}", ha="center", va="center",
                        fontsize=7, color="white",
                    )

        # Legende nur mit den Status, die vorkommen
        shown = set(np.unique(codes[values > 0]).astype(int))
        handles = [
            Patch(
                color=CHART_STATUS_COLORS[STATUS_RANK[i]],
                label=STATUS_LABELS[STATUS_RANK[i]],
            )
            for i in sorted(shown)
        ]
        legend = dict(
            handles=handles, title="bester Prüfstatus " + (
                "der Nacht" if period_words(self.start_hour)[0] == "Nacht" else "des Tages"
            ),
            title_fontsize=8,
            frameon=False, fontsize=8, handlelength=1.0,
        )

        if self.spare_axes is not None:
            # schmale Matrix: Legende rechts daneben, sonst stößt sie an den Titel
            self.spare_axes.legend(loc="upper left", borderaxespad=0.0, **legend)
        else:
            ax.legend(
                loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=len(handles),
                borderaxespad=0.2, **legend,
            )

        ax.set_xlim(-0.5, len(columns) - 0.5)
        ax.set_xticks(range(len(columns)))
        ax.set_xticklabels([night_column_label(c) for c in columns])
        ax.tick_params(axis="x", length=0)
        ax.grid(False, axis="x")

        for column in gaps:
            ax.get_xticklabels()[column].set_color(GAP_LABEL_COLOR)

        if len(columns) > 12:
            for label in ax.get_xticklabels():
                label.set_rotation(90)

        word = period_words(self.start_hour)[0]
        ax.set_xlabel(
            f"{word} ("
            + ("Datum des Abends, " if word == "Nacht" else "")
            + f"{self.start_hour} bis {self.start_hour} Uhr) · "
            "Zahl = Erkennungen " + ("in der Nacht" if word == "Nacht" else "am Tag")
            + (" · " + GAP_TEXT if gaps else "")
        )

        return mesh

    def _draw_groups(self, data, species):
        """
        Aktivität je Gruppe und Art: eingerückte Liste (alle → Gruppe → Art)
        mit Balken auf gemeinsamem Maßstab, geteilt nach bestem Prüfstatus
        der Minute (bestätigt kräftig, unsicher blass, ungeprüft grau).
        Rückgabe: die Achse für Fußzeilen und Titel oder None.
        """

        minutes = activity_minutes(data)

        if minutes.empty:
            self.canvas.setMinimumHeight(0)
            self._show_message(
                self.figure.add_subplot(111),
                "Keine Erkennungen für die gewählten Einstellungen "
                "(als falsch markierte zählen hier nicht).",
            )
            return None

        if self.settings.sort == "count":
            # nach Minuten statt nach Erkennungen
            order = minutes["species"].value_counts()
            species = sorted(
                species, key=lambda name: (-order.get(name, 0), german_sort_key(name))
            )

        hide = self.settings.hide_ungrouped
        total, groups = group_activity(
            minutes, species, self.groups, self.scientific_names,
            by_minutes=self.settings.sort == "count", hide_ungrouped=hide,
        )

        if not groups:
            self.canvas.setMinimumHeight(0)
            self._show_message(
                self.figure.add_subplot(111),
                "Keine der gewählten Arten steht in einer Gruppe.",
            )
            return None
        scale = max(sum(total.values()), 1)

        # Zeilen: (Ebene, Beschriftung, Minuten je Status, Farbe)
        rows = [(0, "Alle Arten in Gruppen" if hide else "Alle Arten",
                 total, GROUP_TOTAL_COLOR)]
        starts = []
        for index, (group, counts, members) in enumerate(groups):
            color = (
                GROUP_NONE_COLOR if group == NO_GROUP
                else GROUP_COLORS[index % len(GROUP_COLORS)]
            )
            starts.append(len(rows))
            noun = "Art" if len(members) == 1 else "Arten"
            rows.append((1, f"{group}  ·  {len(members)} {noun}", counts, color))
            rows.extend(
                (2, self.species_label(name), member, color)
                for name, member in members
            )

        self._fit_height(len(rows) + 0.6 * len(groups))

        labels = [label for _level, label, _counts, _color in rows]
        label_width = max(len(re.sub(r"\$[^$]*\$", "xx", label)) for label in labels)
        label_width = label_width * 0.062 + 0.5
        bars_width = max(self._figure_width() - label_width - 1.0, label_width, 3.0)
        ax_labels, ax, ax_counts = self.figure.subplots(
            1, 3, sharey=True,
            gridspec_kw={"width_ratios": [label_width, bars_width, 0.6], "wspace": 0.0},
        )

        # Lücke vor jeder Gruppe: y-Positionen mit Abstand
        positions = []
        y = 0.0
        for index in range(len(rows)):
            if index in starts:
                y += 0.6
            positions.append(y)
            y += 1.0

        fonts = {0: 10, 1: 9, 2: 8.5}
        heights = {0: 0.62, 1: 0.55, 2: 0.42}

        for (level, label, counts, color), y in zip(rows, positions):
            weight = "bold" if level < 2 else "normal"
            ax_labels.text(
                0.02 + 0.06 * level, y, label, fontsize=fonts[level],
                weight=weight, va="center", ha="left",
                transform=ax_labels.get_yaxis_transform(),
            )
            height = heights[level]
            ax.add_patch(Rectangle(
                (0, y - height / 2), 1, height, facecolor=GROUP_TRACK_COLOR,
                edgecolor="none", transform=ax.get_yaxis_transform(), zorder=1,
            ))
            left = 0.0
            for status in GROUP_STATUSES:
                value = counts[status] / scale
                if not value:
                    continue
                if status == STATUS_NONE:
                    face, alpha = GROUP_UNCHECKED_COLOR, 1.0
                else:
                    face = color
                    alpha = 1.0 if status == STATUS_CONFIRMED else GROUP_UNCERTAIN_ALPHA
                ax.add_patch(Rectangle(
                    (left, y - height / 2), value, height, facecolor=face, alpha=alpha,
                    edgecolor="none", transform=ax.get_yaxis_transform(), zorder=2,
                ))
                left += value
            ax_counts.text(
                0.95, y, str(sum(counts.values())), fontsize=fonts[level],
                weight=weight, ha="right", va="center",
                color="#1f2328" if level == 0 else color,
                transform=ax_counts.get_yaxis_transform(),
            )

        # Trennlinien vor jeder Gruppe über die volle Breite
        for start in starts:
            y = positions[start] - 0.8
            for axes in (ax_labels, ax, ax_counts):
                axes.axhline(y, color=ROW_SEPARATOR_COLOR, linewidth=0.6, zorder=3)

        for axes in (ax_labels, ax, ax_counts):
            axes.set_xlim(0, 1)
            axes.set_axis_off()
        ax.set_ylim(positions[-1] + 0.7, -0.7)

        # Legende: Minuten je Status über alles
        handles = [
            Patch(facecolor=GROUP_LEGEND_COLOR, label=f"bestätigt ({total[STATUS_CONFIRMED]})"),
            Patch(facecolor=GROUP_LEGEND_COLOR, alpha=GROUP_UNCERTAIN_ALPHA,
                  label=f"unsicher ({total[STATUS_UNCERTAIN]})"),
            Patch(facecolor=GROUP_UNCHECKED_COLOR, label=f"ungeprüft ({total[STATUS_NONE]})"),
        ]
        legend = ax_counts.legend(
            handles=handles, loc="lower right", bbox_to_anchor=(1.0, 1.0),
            ncol=3, frameon=False, fontsize=8,
            handletextpad=0.4, columnspacing=1.2, borderaxespad=0.2,
        )
        # Die Legende ragt über die Balken nach links; sie soll die Spalten
        # im constrained layout nicht schmaler machen
        legend.set_in_layout(False)

        # Fußzeile über die Beschriftungsachse (set_axis_off blendet xlabel aus)
        ax_labels.set_axis_on()
        for spine in ax_labels.spines.values():
            spine.set_visible(False)
        ax_labels.set_xticks([])
        ax_labels.set_yticks([])
        ax_labels.set_xlabel(
            "Minuten mit Rufaktivität je Recorder; Balkenteil = bester Prüfstatus der "
            "Minute, alle Balken im selben Maßstab.\n"
            "Ruft eine Art in mehreren Gruppen oder rufen mehrere Arten in derselben "
            "Minute, zählt die Minute bei jeder.\n"
            f"Als falsch markierte Erkennungen zählen nicht. Gruppen: {self.groups_label or NO_GROUP}."
            + self._ungrouped_note(minutes, groups),
            fontsize=7.5, color="#6b7280", loc="left", multialignment="left",
        )
        return ax_labels

    def _ungrouped_note(self, minutes, groups):
        """Hinweis auf ausgeblendete Arten ohne Gruppe (oder leer)."""

        if not self.settings.hide_ungrouped:
            return ""
        shown = {name for _group, _counts, members in groups for name, _c in members}
        hidden = len(set(minutes["species"]) - shown)
        if not hidden:
            return ""
        noun = "Art" if hidden == 1 else "Arten"
        return f"\n{hidden} {noun} ohne Gruppe ausgeblendet"

    def _draw_counts(self, ax, data, species, counts):
        """
        Schmale Balkenspalte rechts: Anzahl der Erkennungen je Art, in der
        Nachweismatrix die Zahl der Nächte mit Nachweis (Stetigkeit).
        """

        y = np.arange(len(species))

        if self.settings.chart_type == "nights":
            present = (self.night_counts > 0)
            totals = present.sum(axis=1).to_numpy()
            nights = present.shape[1]
            ax.barh(y, totals, height=0.7, color=COUNT_BAR_COLOR, linewidth=0)
            for row, total in enumerate(totals):
                ax.text(total, row, f" {total}/{nights}", va="center", ha="left", fontsize=7)
            ax.set_xlim(0, nights * 1.9)
            ax.set_xlabel(period_words(self.start_hour)[1])
            self._finish_counts(ax)
            return

        totals = counts.reindex(species).to_numpy()

        if self.settings.chart_type == "timeline" and self.settings.color_by == "status":
            table = pd.crosstab(data["species"], data["status"]).reindex(
                index=species, fill_value=0
            )
            left = np.zeros(len(species))
            for status in STATUS_LABELS:
                if status in table.columns:
                    widths = table[status].to_numpy()
                    ax.barh(
                        y, widths, left=left, height=0.7,
                        color=CHART_STATUS_COLORS[status], linewidth=0,
                    )
                    left += widths
        else:
            ax.barh(y, totals, height=0.7, color=COUNT_BAR_COLOR, linewidth=0)

        for row, total in enumerate(totals):
            ax.text(total, row, f" {total}", va="center", ha="left", fontsize=7)

        ax.set_xlim(0, totals.max() * 1.7)
        ax.set_xlabel("Anzahl")
        self._finish_counts(ax)

    @staticmethod
    def _finish_counts(ax):
        ax.set_xticks([])
        ax.grid(False, axis="x")

        for side in ("top", "right", "bottom"):
            ax.spines[side].set_visible(False)

    def show_context_menu(self, position):

        menu = QMenu(self)
        menu.addAction(self.settings_action)
        menu.addAction(self.refresh_action)
        menu.addSeparator()
        menu.addAction(self.save_action)
        menu.addSeparator()
        close_action = menu.addAction("Fenster schließen")

        if menu.exec_(self.canvas.mapToGlobal(position)) == close_action:
            self.close()

    def save_png(self):

        save_figure_png(
            self,
            self.figure,
            "birdnet_rufaktivitaet.png",
            "Diagramm als PNG speichern",
        )
