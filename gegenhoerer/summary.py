# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Artenübersicht und Plausibilität (Artenliste): Berechnung."""

import re
from types import SimpleNamespace

import numpy as np
import pandas as pd

from .constants import (
    CORRECTED_COLUMN,
    REVIEW_COLORS,
    REVIEW_COLUMN,
    STATUS_LABELS,
    STATUS_CONFIRMED,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
)
from .csv_import import (
    GERMAN_NAMES_FILE,
    german_names,
    is_missing,
    recorder_names,
    species_key,
)
from .helpers import detection_times, german_sort_key, map_unique
from .reference import BIRDNET_NON_SPECIES
from .review import DEFAULT_STATUSES, effective_detections, review_mask


# ============================================================
# Artenübersicht und Plausibilität (Artenliste)
# ============================================================

# Nachweisstatus einer Art – aus den Prüfungen ihrer Erkennungen
EVIDENCE_VERIFIED = "verifiziert"          # mindestens eine bestätigt
EVIDENCE_UNCERTAIN = "unsicher"            # keine bestätigt, mindestens eine unsicher
EVIDENCE_UNVERIFIED = "nicht verifiziert"  # nur ungeprüfte (und ggf. falsche)
EVIDENCE_REJECTED = "verworfen"            # alle als falsch markiert

EVIDENCE_ORDER = {
    EVIDENCE_VERIFIED: 0,
    EVIDENCE_UNCERTAIN: 1,
    EVIDENCE_UNVERIFIED: 2,
    EVIDENCE_REJECTED: 3,
}

EVIDENCE_COLORS = {
    EVIDENCE_VERIFIED: REVIEW_COLORS[STATUS_CONFIRMED],
    EVIDENCE_UNCERTAIN: REVIEW_COLORS[STATUS_UNCERTAIN],
    EVIDENCE_REJECTED: REVIEW_COLORS[STATUS_REJECTED],
}

# Hinweis für Arten, die nicht auf der Artenliste stehen
IMPLAUSIBLE_TEXT = "nicht auf Artenliste"
PLAUSIBILITY_COLOR = "#c26a00"

SUMMARY_COLUMNS = [
    "Art",
    "Wissenschaftlicher Name",
    "Nachweis",
    "Erkennungen",
    "bestätigt",
    "unsicher",
    "ungeprüft",
    "falsch",
    "Nächte",
    "Erster Nachweis",
    "Letzter Nachweis",
    "Max. Confidence",
    "Gerät/Standort",
    "Hinweis",
]

# Prüfstatus in der Reihenfolge der Spalten der Artenübersicht
SUMMARY_STATUSES = (STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE, STATUS_REJECTED)


SUMMARY_TOOLTIPS = {
    "Nachweis": (
        "verifiziert: mindestens eine Erkennung bestätigt\n"
        "unsicher: keine bestätigt, mindestens eine unsicher\n"
        "nicht verifiziert: nur ungeprüfte Erkennungen\n"
        "verworfen: alle Erkennungen als falsch markiert"
    ),
    "Erkennungen": (
        "Gezählte Erkennungen: alles außer „falsch“, im eingestellten\n"
        "Confidence-Bereich (gilt nicht für bestätigte)."
    ),
    "bestätigt": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "unsicher": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "ungeprüft": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "falsch": "Alle Erkennungen der Art nach Prüfstatus (ohne Confidence-Bereich)",
    "Nächte": "Nächte (12 bis 12 Uhr) mit mindestens einer gezählten Erkennung",
    "Erster Nachweis": "Früheste gezählte Erkennung (Rufzeit)",
    "Letzter Nachweis": "Späteste gezählte Erkennung (Rufzeit)",
    "Max. Confidence": "Höchste BirdNET-Confidence der gezählten Erkennungen",
    "Gerät/Standort": "Ordnername über den Tagesordnern, z. B. MOTTE1",
    "Hinweis": "⚠ = Art steht nicht auf der Artenliste (Fehlbestimmung wahrscheinlich)",
}


def is_non_species(scientific_name):
    """BirdNET-Klasse ohne Tierart (Motor, Sirene, Hund, menschliche Stimme …)."""

    if is_missing(scientific_name):
        return False

    return str(scientific_name).strip().casefold() in BIRDNET_NON_SPECIES


def scientific_lookup(df):
    """
    Deutscher Name -> wissenschaftlicher Name: aus den BirdNET-Spalten der CSV,
    ergänzt um artnamen_de.csv (für korrigierte Arten, die BirdNET nie
    gemeldet hat, z. B. Waldohreule).
    """

    lookup = {}

    for scientific, german in german_names_with_scientific():
        lookup.setdefault(german, scientific)

    # Je deutschem Namen gilt (wie bei dict.update) das letzte Vorkommen
    names = (
        df.dropna(subset=["Common name", "Scientific name"])
        .drop_duplicates(subset=["Common name"], keep="last")
    )
    lookup.update(
        zip(names["Common name"].astype(str), names["Scientific name"].astype(str))
    )

    return lookup


def german_names_with_scientific():
    """(wissenschaftlicher Name, deutscher Name) aus artnamen_de.csv."""

    try:
        table = pd.read_csv(
            GERMAN_NAMES_FILE, dtype=str, comment="#", encoding="utf-8-sig"
        ).dropna()
    except (OSError, ValueError, pd.errors.ParserError):
        return []

    return [
        (" ".join(scientific.split()), german.strip())
        for scientific, german in table.iloc[:, :2].itertuples(index=False)
    ]


def night_of(times):
    """Datum des Abends, zu dem eine Rufzeit gehört (Nacht von 12 bis 12 Uhr)."""
    return (times - pd.Timedelta(hours=12)).dt.normalize()


def species_summary(
    df,
    use_corrected=True,
    min_confidence=0.0,
    hide_non_species=True,
    hide_rejected=False,
    allowed=None,
    max_confidence=1.0,
):
    """
    Artenübersicht: eine Zeile pro Art (bei use_corrected die korrigierte Art)
    mit Nachweisstatus, Anzahl Erkennungen je Prüfstatus, Nächten, erstem und
    letztem Nachweis, höchster Confidence und Gerät/Standort.

    Gezählt (Erkennungen, Nächte, Zeitraum, Confidence) wird nach denselben
    Regeln wie im Diagramm: alles außer „falsch“, Confidence von
    min_confidence bis max_confidence (gilt nicht für bestätigte).

    allowed: Schlüssel (species_key) der Artenliste; Arten, die nicht darauf
    stehen, bekommen den Hinweis IMPLAUSIBLE_TEXT. None = keine Prüfung.
    """

    species, status = effective_detections(df, use_corrected)

    scientific = df["Scientific name"].fillna("").astype(str)

    if use_corrected:
        lookup = scientific_lookup(df)
        corrected = df[CORRECTED_COLUMN]
        scientific = scientific.where(
            corrected == "",
            pd.Series(
                map_unique(corrected, lambda name: lookup.get(name, "")),
                index=corrected.index,
            ),
        )

    times = detection_times(df)

    data = pd.DataFrame({
        "species": species,
        "scientific": scientific,
        "status": status,
        "counted": review_mask(
            df, status, DEFAULT_STATUSES, min_confidence, max_confidence
        ),
        "time": times,
        "night": night_of(times),
        "confidence": df["Confidence"],
        "recorder": recorder_names(df["File"]),
    })

    data = data[data["species"] != ""]

    if hide_non_species:
        data = data[~map_unique(data["scientific"], is_non_species).astype(bool)]

    # Alles je Art auf einmal berechnen (groupby) statt Art für Art
    species_names = pd.unique(data["species"])   # Reihenfolge des ersten Auftretens

    status_counts = (
        data.groupby(["species", "status"]).size().unstack(fill_value=0)
        .reindex(index=species_names, columns=list(STATUS_LABELS), fill_value=0)
    )

    # Häufigster wissenschaftlicher Name (bei Gleichstand der alphabetisch erste)
    named = data[data["scientific"] != ""]
    named = (
        named.groupby(["species", "scientific"]).size().rename("count").reset_index()
        .sort_values(["species", "count", "scientific"], ascending=[True, False, True])
        .drop_duplicates("species")
    )
    scientific_names = dict(zip(named["species"], named["scientific"]))

    counted = data[data["counted"]]
    grouped = counted.groupby("species", sort=False)
    stats = pd.DataFrame({
        "count": grouped.size(),
        "nights": grouped["night"].nunique(),
        "first": grouped["time"].min(),
        "last": grouped["time"].max(),
        "confidence": grouped["confidence"].max(),
    })
    devices = (
        counted.loc[counted["recorder"] != "", ["species", "recorder"]]
        .drop_duplicates()
        .groupby("species")["recorder"]
        .agg(lambda names: ", ".join(sorted(set(names))))
    )

    rows = []

    for name in species_names:

        counts = status_counts.loc[name]

        if name in stats.index:
            row = stats.loc[name]
            count, nights = int(row["count"]), int(row["nights"])
            first, last, confidence = row["first"], row["last"], row["confidence"]
        else:
            count, nights, first, last, confidence = 0, 0, pd.NaT, pd.NaT, np.nan

        row = summary_row(
            name, scientific_names.get(name, ""),
            [int(counts[status]) for status in SUMMARY_STATUSES],
            count, nights, first, last, confidence, devices.get(name, ""),
            allowed,
        )

        if not (hide_rejected and row["Nachweis"] == EVIDENCE_REJECTED):
            rows.append(row)

    return summary_frame(rows)


def evidence_of(confirmed, uncertain, unreviewed):
    """Nachweisstatus einer Art aus der Zahl ihrer Erkennungen je Prüfstatus."""

    if confirmed:
        return EVIDENCE_VERIFIED
    if uncertain:
        return EVIDENCE_UNCERTAIN
    if unreviewed:
        return EVIDENCE_UNVERIFIED
    return EVIDENCE_REJECTED


def summary_row(name, scientific_name, counts, count, nights, first, last,
                confidence, devices, allowed):
    """
    Eine Zeile der Artenübersicht. counts: Erkennungen je Prüfstatus in der
    Reihenfolge von SUMMARY_STATUSES (bestätigt, unsicher, ungeprüft, falsch).
    """

    confirmed, uncertain, unreviewed, rejected = counts

    implausible = (
        allowed is not None
        and scientific_name != ""
        and not is_non_species(scientific_name)
        and species_key(scientific_name) not in allowed
    )

    return {
        "Art": name,
        "Wissenschaftlicher Name": scientific_name,
        "Nachweis": evidence_of(confirmed, uncertain, unreviewed),
        "Erkennungen": count,
        "bestätigt": confirmed,
        "unsicher": uncertain,
        "ungeprüft": unreviewed,
        "falsch": rejected,
        "Nächte": nights,
        "Erster Nachweis": first,
        "Letzter Nachweis": last,
        "Max. Confidence": confidence,
        "Gerät/Standort": devices,
        "Hinweis": IMPLAUSIBLE_TEXT if implausible else "",
    }


def summary_frame(rows):
    """Zeilen (in Reihenfolge des ersten Auftretens) -> Artenübersicht, nach Art sortiert."""

    summary = pd.DataFrame(rows, columns=SUMMARY_COLUMNS)

    return summary.sort_values(
        "Art", key=lambda column: column.map(german_sort_key)
    ).reset_index(drop=True)


# ============================================================
# Artenübersicht bei geöffnetem Fenster: nur Geändertes neu rechnen
# ============================================================

_STATUS_CODES = {status: code for code, status in enumerate(SUMMARY_STATUSES)}
_OTHER_STATUS = len(SUMMARY_STATUSES)   # unbekannter Prüfwert: weder gezählt noch Spalte
_CONFIRMED = _STATUS_CODES[STATUS_CONFIRMED]
_REJECTED = _STATUS_CODES[STATUS_REJECTED]
# Prüfstatus (Nummer), die als Erkennung zählen
_COUNTED = np.array([status in DEFAULT_STATUSES for status in SUMMARY_STATUSES] + [False])

_NO_TIME = np.iinfo(np.int64).min        # NaT als int64
_LATEST = np.iinfo(np.int64).max


def _factorize(values):
    """Nummer je Zeile und verschiedene Werte (fehlende Werte als eigener Wert)."""
    codes, uniques = pd.factorize(values, use_na_sentinel=False)
    return codes, list(uniques)


def _table(uniques, function, dtype=np.int64):
    """function für jeden verschiedenen Wert, als Array (Index = Nummer)."""
    return np.fromiter(map(function, uniques), dtype=dtype, count=len(uniques))


def _distinct_pairs(groups, values, group_count, value_count):
    """
    Verschiedene Paare (Gruppe, Wert) aus zwei Arrays nichtnegativer Nummern.
    Rückgabe: (Gruppe, Wert, Anzahl) je Paar, nach Gruppe und Wert sortiert.
    """

    if not len(groups):
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty, empty

    keys = groups.astype(np.int64) * value_count + values

    if group_count * value_count <= 1 << 20:
        counts = np.bincount(keys, minlength=group_count * value_count)
        keys = np.flatnonzero(counts)
        counts = counts[keys]
    else:
        keys, counts = np.unique(keys, return_counts=True)

    return keys // value_count, keys % value_count, counts


class _Vocabulary:
    """Verschiedene Texte und ihre Nummern; wächst, wenn neue dazukommen."""

    def __init__(self):
        self.names = []
        self._codes = {}

    def code(self, name):
        code = self._codes.get(name)
        if code is None:
            code = self._codes[name] = len(self.names)
            self.names.append(name)
        return code

    def codes(self, values):
        codes, uniques = _factorize(values)
        return _table(uniques, self.code)[codes]


class SpeciesSummaryCache:
    """
    Artenübersicht eines DataFrames, die nach einer Prüfung nur die
    betroffenen Arten neu berechnet – für das geöffnete Fenster, das nach
    jeder Taste aktualisiert wird. summary() liefert dasselbe wie
    species_summary.

    Was sich beim Prüfen nicht ändert (BirdNET-Art, wissenschaftlicher
    Name, Rufzeit, Nacht, Recorder, Confidence), wird einmal je DataFrame
    berechnet und als Nummer je Zeile gemerkt; die Werte jeder Art (Anzahl
    je Prüfstatus, Nächte, Zeitraum …) werden zwischengespeichert.

    rows_changed(rows) meldet Zeilen, deren Prüfung oder korrigierte Art
    sich geändert hat. Der nächste Aufruf von summary() rechnet nur die
    Arten neu, zu denen diese Zeilen vorher gehörten oder jetzt gehören –
    mit korrigierter Art also zwei; eine Art kann dabei neu entstehen oder
    wegfallen. Andere Optionen (korrigierte Art, Confidence-Bereich,
    Nicht-Vogel-Klassen) rechnen alle Arten neu, aber ohne die
    unveränderlichen Teile; Artenliste und „verworfene ausblenden“ ändern
    nur die Zusammenstellung.

    Ändern sich andere Spalten des DataFrames (z. B. WAV-Pfade), braucht
    es einen neuen Cache.
    """

    def __init__(self, df):
        self.df = df
        self._reset()

    def _reset(self):
        self._size = len(self.df)
        self._fixed = None      # unveränderliche Teile (beim ersten summary())
        self._lookup = None     # deutscher -> wissenschaftlicher Name
        self._non_species = np.zeros(0, dtype=bool)  # je wissenschaftlichem Namen
        self._options = None
        self._pending = []
        # Je Zeile für die aktuellen Optionen (Nummern, Masken), siehe _row_state
        self._confident = None
        self._species = self._status = self._scientific = None
        self._included = self._counted = None
        self._stats = {}        # Nummer der Art -> Werte der Art

    def rows_changed(self, rows):
        """Prüfung oder korrigierte Art dieser Zeilen (Positionen) hat sich geändert."""

        rows = np.asarray(rows, dtype=np.int64).ravel()

        if len(rows):
            self._pending.append(rows)

    def summary(
        self,
        use_corrected=True,
        min_confidence=0.0,
        hide_non_species=True,
        hide_rejected=False,
        allowed=None,
        max_confidence=1.0,
    ):
        """Artenübersicht wie species_summary (dieselben Optionen)."""

        if len(self.df) != self._size:
            self._reset()   # Zeilen dazu oder weg: alles neu

        if self._fixed is None:
            self._fixed = self._fixed_parts()

        options = (
            bool(use_corrected), float(min_confidence), float(max_confidence),
            bool(hide_non_species),
        )

        if options != self._options:
            self._options = options
            self._pending = []
            self._rebuild()
        elif self._pending:
            self._update()

        return self._frame(hide_rejected, allowed)

    # --------------------------------------------------------

    def _fixed_parts(self):
        """Was sich beim Prüfen nicht ändert, als Nummern und Werte je Zeile."""

        df = self.df
        fixed = SimpleNamespace()

        fixed.species = _Vocabulary()
        fixed.scientific = _Vocabulary()
        fixed.no_species = fixed.species.code("")
        fixed.no_scientific = fixed.scientific.code("")

        fixed.base_species = fixed.species.codes(df["Common name"].fillna("").astype(str))
        fixed.base_scientific = fixed.scientific.codes(
            df["Scientific name"].fillna("").astype(str)
        )

        times = detection_times(df)
        fixed.time_unit = np.datetime_data(times.dtype)[0]
        fixed.times = times.to_numpy().view(np.int64)
        fixed.night, nights = pd.factorize(night_of(times))   # NaT -> -1
        fixed.night_count = len(nights)

        fixed.recorder, recorders = pd.factorize(recorder_names(df["File"]))
        fixed.recorders = [str(name) for name in recorders]
        fixed.named_recorder = np.array([name != "" for name in fixed.recorders] + [False])

        confidence = df["Confidence"]
        fixed.integer_confidence = pd.api.types.is_integer_dtype(confidence.dtype)
        fixed.confidence = confidence.to_numpy(dtype=float, na_value=np.nan)

        return fixed

    def _rebuild(self):
        """Alle Zeilen und Arten neu (neue Optionen)."""

        _use_corrected, minimum, maximum, _hide = self._options
        confidence = self._fixed.confidence
        filled = np.where(np.isnan(confidence), 0.0, confidence)
        self._confident = (filled >= minimum) & (filled <= maximum)

        (
            self._species, self._status, self._scientific,
            self._included, self._counted,
        ) = self._row_state(
            np.arange(self._size), self.df[REVIEW_COLUMN], self.df[CORRECTED_COLUMN]
        )

        self._stats = self._species_stats(np.flatnonzero(self._included))

    def _update(self):
        """Nur die Arten der gemeldeten Zeilen neu (vorher und jetzt)."""

        rows = np.unique(np.concatenate(self._pending))
        rows = rows[(rows >= 0) & (rows < self._size)]
        self._pending = []

        if not len(rows):
            return

        before = self._species[rows]
        state = self._row_state(
            rows,
            self.df[REVIEW_COLUMN].iloc[rows],
            self.df[CORRECTED_COLUMN].iloc[rows],
        )

        for array, values in zip(
            (self._species, self._status, self._scientific, self._included, self._counted),
            state,
        ):
            array[rows] = values

        affected = np.union1d(before, state[0])

        for code in affected.tolist():
            self._stats.pop(code, None)

        self._stats.update(self._species_stats(
            np.flatnonzero(self._included & np.isin(self._species, affected))
        ))

    def _row_state(self, rows, statuses, corrected):
        """
        Art, Prüfstatus, wissenschaftlicher Name (Nummern), angezeigt und
        gezählt für die Zeilen rows – nach denselben Regeln wie
        effective_detections, review_mask und species_summary.
        """

        fixed = self._fixed
        use_corrected, _minimum, _maximum, hide_non_species = self._options

        codes, uniques = _factorize(statuses)
        status = _table(
            uniques, lambda value: _STATUS_CODES.get(value, _OTHER_STATUS), np.int8
        )[codes]

        species = fixed.base_species[rows]
        scientific = fixed.base_scientific[rows]

        if use_corrected:
            codes, uniques = _factorize(corrected)
            has = _table(uniques, lambda name: name != "", bool)[codes]

            if has.any():
                lookup = self._scientific_lookup()
                species = np.where(has, _table(uniques, fixed.species.code)[codes], species)
                scientific = np.where(has, _table(
                    uniques, lambda name: fixed.scientific.code(lookup.get(name, ""))
                )[codes], scientific)
                status = np.where(has & (status == _REJECTED), _CONFIRMED, status)
                status = status.astype(np.int8)

        included = species != fixed.no_species

        if hide_non_species:
            included &= ~self._non_species_table()[scientific]

        counted = _COUNTED[status] & (self._confident[rows] | (status == _CONFIRMED))

        return species, status, scientific, included, counted

    def _scientific_lookup(self):
        if self._lookup is None:
            self._lookup = scientific_lookup(self.df)
        return self._lookup

    def _non_species_table(self):
        """Nicht-Vogel-Klasse je wissenschaftlichem Namen (Nummer)."""

        names = self._fixed.scientific.names
        known = len(self._non_species)

        if known < len(names):
            self._non_species = np.concatenate([
                self._non_species,
                np.array([is_non_species(name) for name in names[known:]], dtype=bool),
            ])

        return self._non_species

    def _species_stats(self, rows):
        """
        Werte je Art für die (angezeigten) Zeilen rows, aufsteigend sortiert.
        Rückgabe: {Nummer der Art: (erste Zeile, Anzahl je Prüfstatus,
        wissenschaftlicher Name, Erkennungen, Nächte, erster und letzter
        Nachweis, höchste Confidence, Gerät/Standort)}.
        """

        if not len(rows):
            return {}

        fixed = self._fixed
        species = self._species[rows]

        # Arten der Zeilen -> Gruppen 0 … count-1
        present = np.flatnonzero(np.bincount(species, minlength=len(fixed.species.names)))
        count = len(present)
        group_of = np.full(len(fixed.species.names), -1, dtype=np.int64)
        group_of[present] = np.arange(count)
        groups = group_of[species]

        first_rows = np.full(count, _LATEST, dtype=np.int64)
        np.minimum.at(first_rows, groups, rows)

        status_counts = np.bincount(
            groups * (_OTHER_STATUS + 1) + self._status[rows],
            minlength=count * (_OTHER_STATUS + 1),
        ).reshape(count, _OTHER_STATUS + 1)

        # Häufigster wissenschaftlicher Name (bei Gleichstand der alphabetisch erste)
        scientific = self._scientific[rows]
        named = scientific != fixed.no_scientific
        names = fixed.scientific.names
        best = {}
        for group, _count, name in sorted(
            (group, -n, names[code])
            for group, code, n in zip(*(
                part.tolist() for part in _distinct_pairs(
                    groups[named], scientific[named], count, len(names)
                )
            ))
        ):
            best.setdefault(group, name)

        # Gezählte Erkennungen
        counted = self._counted[rows]
        counted_groups = groups[counted]
        counted_rows = rows[counted]

        detections = np.bincount(counted_groups, minlength=count)

        night = fixed.night[counted_rows]
        known = night >= 0
        night_groups, _, _ = _distinct_pairs(
            counted_groups[known], night[known], count, fixed.night_count
        )
        nights = np.bincount(night_groups, minlength=count)

        times = fixed.times[counted_rows]
        known = times != _NO_TIME
        earliest = np.full(count, _LATEST, dtype=np.int64)
        latest = np.full(count, _NO_TIME, dtype=np.int64)
        np.minimum.at(earliest, counted_groups[known], times[known])
        np.maximum.at(latest, counted_groups[known], times[known])
        timed = np.bincount(counted_groups[known], minlength=count) > 0

        confidence = np.full(count, np.nan)
        np.fmax.at(confidence, counted_groups, fixed.confidence[counted_rows])

        recorder = fixed.recorder[counted_rows]
        known = fixed.named_recorder[recorder]
        devices = {}
        for group, code, _n in zip(*(
            part.tolist() for part in _distinct_pairs(
                counted_groups[known], recorder[known], count, len(fixed.recorders)
            )
        )):
            devices.setdefault(group, set()).add(fixed.recorders[code])

        def timestamp(value):
            return pd.Timestamp(np.datetime64(int(value), fixed.time_unit))

        def highest(value):
            if np.isnan(value):
                return np.nan
            return int(value) if fixed.integer_confidence else float(value)

        stats = {}

        for group, code in enumerate(present.tolist()):
            stats[code] = (
                int(first_rows[group]),
                [int(n) for n in status_counts[group, :_OTHER_STATUS]],
                best.get(group, ""),
                int(detections[group]),
                int(nights[group]),
                timestamp(earliest[group]) if timed[group] else pd.NaT,
                timestamp(latest[group]) if timed[group] else pd.NaT,
                highest(confidence[group]),
                ", ".join(sorted(devices.get(group, ()))),
            )

        return stats

    def _frame(self, hide_rejected, allowed):
        """Artenübersicht aus den Werten je Art (Reihenfolge wie species_summary)."""

        names = self._fixed.species.names
        rows = []

        for code, stats in sorted(self._stats.items(), key=lambda item: item[1][0]):
            _first_row, counts, scientific, *values = stats
            row = summary_row(names[code], scientific, counts, *values, allowed)
            if not (hide_rejected and row["Nachweis"] == EVIDENCE_REJECTED):
                rows.append(row)

        return summary_frame(rows)


def format_summary_value(column, value):
    """Wert der Artenübersicht als Text (deutsches Datums- und Zahlenformat)."""

    if column in ("Erster Nachweis", "Letzter Nachweis"):
        return "" if pd.isna(value) else value.strftime("%d.%m.%Y %H:%M")

    if column == "Max. Confidence":
        return "" if pd.isna(value) else f"{float(value):.2f}".replace(".", ",")

    if is_missing(value):
        return ""

    return str(value)


def summary_as_text(summary):
    """Artenübersicht als Texttabelle (für CSV, Zwischenablage)."""

    return pd.DataFrame({
        column: [format_summary_value(column, v) for v in summary[column]]
        for column in summary.columns
    }, columns=list(summary.columns))


def write_summary_csv(summary, path):
    """CSV für Excel (deutsch): Semikolon, Dezimalkomma, UTF-8 mit BOM."""
    summary_as_text(summary).to_csv(path, sep=";", index=False, encoding="utf-8-sig")


def _species_name(line):
    """
    Wissenschaftlicher Name aus einer Zeile einer Artenliste oder None.

    BirdNET-Artenlisten ("Strix aluco_Waldkauz") und Tabellen mit dem
    wissenschaftlichen Namen in der ersten Spalte; Kopfzeilen, BirdNET-Klassen
    ohne Tierart (Human vocal …) und Zeilen ohne wissenschaftlichen Namen
    ergeben None.
    """

    if "_" in line:
        name = line.split("_", 1)[0]
    else:
        name = re.split(r"[,;\t]", line, maxsplit=1)[0]

    name = " ".join(name.strip().strip('"').split())
    parts = name.split()

    if (
        len(parts) < 2
        or is_non_species(name)
        or name.casefold() in ("scientific name", "wissenschaftlicher name")
        or not parts[0][:1].isupper()
        or not parts[1].replace("-", "").isalpha()
        or not parts[1].islower()
    ):
        return None

    return name


def read_species_list(path):
    """
    Artenliste lesen -> Menge von species_key.

    Unterstützt: eine Art pro Zeile, BirdNET-Artenlisten
    ("Strix aluco_Waldkauz") und CSV-/Tabellendateien mit dem
    wissenschaftlichen Namen in der ersten Spalte (z. B. artnamen_de.csv).
    Kopfzeilen, Kommentare (#), BirdNET-Klassen ohne Tierart (Human vocal …)
    und Zeilen ohne wissenschaftlichen Namen werden übersprungen. Eine
    Gruppenliste (Zeile "# Nur Gruppen", z. B. Rote Liste) liefert nur Gruppen
    für das Diagramm und keine Arten für die Plausibilität.
    """

    keys = set()

    with open(path, encoding="utf-8-sig", errors="replace") as f:

        for line in f:

            line = line.strip()

            if GROUPS_ONLY.match(line):
                return set()

            if not line or line.startswith("#"):
                continue

            name = _species_name(line)
            if name:
                keys.add(species_key(name))

    return keys


# Gruppenliste: nur Gruppen fürs Diagramm, keine Arten für die Plausibilität
GROUPS_ONLY = re.compile(r"#\s*nur\s+gruppen\s*$", re.IGNORECASE)
# Überschrift einer Gruppe in einer Artenliste: "# Gruppe: Gebäudebrüter"
GROUP_HEADING = re.compile(r"#\s*gruppe\s*:\s*(.+)", re.IGNORECASE)
# Spalte mit Gruppen in einer Tabelle; mehrere Gruppen mit | getrennt
GROUP_COLUMN = "gruppe"
GROUP_SEPARATOR = "|"


def read_species_groups(path, plain_headings=False):
    """
    Gruppen einer Artenliste lesen -> {species_key: [Gruppe, …]}.

    Eine Art gehört zur Gruppe der letzten Überschrift "# Gruppe: …" über
    ihr und zu den Gruppen in einer Spalte „Gruppe“ (Kopfzeile nötig, mehrere
    Gruppen mit | getrennt). Eine Art kann in mehreren Gruppen stehen, auch
    mehrfach in der Datei. plain_headings: jede Kommentarzeile gilt als
    Überschrift (artnamen_de.csv: „# Eulen und Nachtschwalben“).
    """

    groups = {}
    heading = None
    column = None
    delimiter = None

    def add(key, group):
        group = " ".join(group.split())
        if group and group not in groups.setdefault(key, []):
            groups[key].append(group)

    with open(path, encoding="utf-8-sig", errors="replace") as f:

        for line in f:

            line = line.strip()

            if not line:
                continue

            if line.startswith("#"):
                match = GROUP_HEADING.match(line)
                if match:
                    heading = match.group(1).strip()
                elif plain_headings:
                    heading = line.lstrip("#").strip()
                continue

            name = _species_name(line)

            if name is None:
                # Kopfzeile einer Tabelle: Spalte „Gruppe“ suchen
                for sep in ("\t", ";", ","):
                    cells = [c.strip().strip('"').casefold() for c in line.split(sep)]
                    if GROUP_COLUMN in cells:
                        column, delimiter = cells.index(GROUP_COLUMN), sep
                        break
                continue

            key = species_key(name)

            if heading:
                add(key, heading)

            if column is not None:
                cells = line.split(delimiter)
                if column < len(cells):
                    for group in cells[column].strip().strip('"').split(GROUP_SEPARATOR):
                        add(key, group)

    return groups


def builtin_species_groups():
    """Eingebaute Gruppen: Abschnitte von artnamen_de.csv (Taxonomie)."""

    try:
        return read_species_groups(GERMAN_NAMES_FILE, plain_headings=True)
    except OSError:
        return {}


def is_groups_only(path):
    """Gruppenliste ("# Nur Gruppen"): liefert keine Arten für die Plausibilität."""

    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return any(GROUPS_ONLY.match(line.strip()) for line in f)
    except OSError:
        return False


def builtin_species_list():
    """Eingebaute Artenliste: alle Arten aus artnamen_de.csv."""
    return set(german_names())


def implausible_mask(scientific_names, allowed):
    """Erkennungen, deren Art nicht auf der Artenliste steht (ohne Nicht-Vogel-Klassen)."""

    if allowed is None:
        return pd.Series(False, index=scientific_names.index)

    def implausible(value):
        name = "" if pd.isna(value) else str(value)
        return name != "" and not is_non_species(name) and species_key(name) not in allowed

    # Je Art nur einmal prüfen
    return pd.Series(
        map_unique(scientific_names, implausible).astype(bool),
        index=scientific_names.index,
    )
