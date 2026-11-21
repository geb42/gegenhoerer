# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Prüfung der Erkennungen: Prüfdatei lesen/schreiben, Auswahl nach Prüfstatus."""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from .constants import (
    CORRECTED_COLUMN,
    NOTE_COLUMN,
    REVIEW_COLUMN,
    REVIEW_COLUMNS,
    REVIEW_FILE_COLUMNS,
    REVIEW_FILE_SUFFIX,
    REVIEW_KEY_COLUMNS,
    STATUS_CONFIRMED,
    STATUS_LABELS,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
)
from .csv_import import is_missing
from .helpers import map_unique


# Spalten der Prüfung der Erkennungen: "Prüfung" ist leer (= ungeprüft) oder
# "bestätigt" / "falsch" / "unsicher", dazu ggf. eine korrigierte Art.
# Fehlen die Spalten, gilt die Erkennung als ungeprüft.
REVIEW_STATUS_COLUMN = "Prüfung"
REVIEW_CORRECTED_COLUMN = "Korrigierte Art"


def review_status_text(row):
    """Prüfstatus einer Tabellenzeile als Text, z. B. "falsch, korrigiert: Waldohreule"."""

    def text(column):
        value = row.get(column, "")
        return "" if is_missing(value) else str(value).strip()

    status = text(REVIEW_STATUS_COLUMN) or "ungeprüft"
    corrected = text(REVIEW_CORRECTED_COLUMN)

    return f"{status}, korrigiert: {corrected}" if corrected else status


# ============================================================
# Prüfdatei lesen / schreiben
# ============================================================

def review_file_path(csv_path):
    return os.path.splitext(csv_path)[0] + REVIEW_FILE_SUFFIX


def _round_time(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(value) else round(value, 3)


def review_key(file, start, end, scientific_name):
    """Schlüssel einer Erkennung: Pfad wie in der CSV, Segment, Art."""

    return (
        "" if is_missing(file) else str(file),
        _round_time(start),
        _round_time(end),
        "" if is_missing(scientific_name) else str(scientific_name),
    )


def _key_text(value):
    return "" if is_missing(value) else str(value)


def review_keys_from_dataframe(df):
    """
    Schlüssel aller Zeilen einer BirdNET-CSV (vor dem Auflösen der Pfade),
    wie review_key – je Spalte aber nur einmal je verschiedenem Wert berechnet.
    """

    parts = [
        map_unique(df[column], function)
        for column, function in zip(
            REVIEW_KEY_COLUMNS, (_key_text, _round_time, _round_time, _key_text)
        )
    ]

    return list(zip(*parts))


def read_review_file(path):
    """Prüfdatei lesen. Alle Werte bleiben Text; fehlende Spalten werden ergänzt."""

    review = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")

    missing = [c for c in REVIEW_KEY_COLUMNS + [REVIEW_COLUMN] if c not in review.columns]

    if missing:
        raise ValueError("Folgende Spalten fehlen: " + ", ".join(missing))

    for column in REVIEW_FILE_COLUMNS:
        if column not in review.columns:
            review[column] = ""

    review = review[REVIEW_FILE_COLUMNS].copy()

    for column in REVIEW_COLUMNS:
        review[column] = review[column].str.strip()

    review[REVIEW_COLUMN] = review[REVIEW_COLUMN].str.lower()

    return review


def apply_reviews(df, keys, review):
    """
    Gespeicherte Prüfungen in df übernehmen.

    Rückgabe: (Anzahl übernommener Erkennungen, nicht zuordenbare Zeilen der Prüfdatei).
    Die nicht zuordenbaren Zeilen werden beim Speichern wieder mitgeschrieben,
    damit nichts verloren geht (z. B. nach einer neuen BirdNET-Analyse).
    """

    review_keys = review_keys_from_dataframe(review)

    # Zeile der Prüfdatei je Schlüssel (bei doppelten gilt die letzte)
    lookup = {key: position for position, key in enumerate(review_keys)}

    rows = []
    positions = []

    for row, key in enumerate(keys):
        position = lookup.get(key)
        if position is not None:
            rows.append(row)
            positions.append(position)

    if rows:
        for column in REVIEW_COLUMNS:
            df.loc[rows, column] = review[column].to_numpy(dtype=object)[positions]

    matched = len(rows)
    known = set(keys)
    unmatched = review[[key not in known for key in review_keys]]

    return matched, unmatched.reset_index(drop=True)


def build_review_table(df, files, unmatched=None):
    """
    Alle geprüften oder kommentierten Erkennungen als Tabelle für die Prüfdatei.

    files: Dateipfad je Zeile von df, so wie er in der zugehörigen CSV steht
    (beim Datensatz-Export also der neue, relative Pfad).
    """

    rows = df.loc[(df[REVIEW_COLUMNS] != "").any(axis=1)]
    positions = df.index.get_indexer(rows.index)

    table = pd.DataFrame({
        "File": [files[position] for position in positions],
        "Start (s)": rows["Start (s)"].to_numpy(),
        "End (s)": rows["End (s)"].to_numpy(),
        "Scientific name": rows["Scientific name"].to_numpy(),
        "Common name": rows["Common name"].to_numpy(),
        "Confidence": rows["Confidence"].to_numpy(),
        REVIEW_COLUMN: rows[REVIEW_COLUMN].to_numpy(),
        CORRECTED_COLUMN: rows[CORRECTED_COLUMN].to_numpy(),
        NOTE_COLUMN: rows[NOTE_COLUMN].to_numpy(),
    })

    if unmatched is not None and not unmatched.empty:
        table = pd.concat([table, unmatched[REVIEW_FILE_COLUMNS]], ignore_index=True)

    return table


def write_review_file(path, table):
    """Atomar schreiben: bei einem Fehler bleibt die alte Datei erhalten."""

    temporary = path + ".tmp"
    table.to_csv(temporary, index=False, encoding="utf-8-sig")
    os.replace(temporary, path)


# Spalten, die build_review_table außer den Prüfspalten braucht
REVIEW_TABLE_COLUMNS = ["Start (s)", "End (s)", "Scientific name", "Common name", "Confidence"]


def write_review_snapshot(path, columns, files, unmatched=None):
    """
    Prüfdatei aus einer Momentaufnahme schreiben (läuft im Hintergrund).

    columns: {Spalte: Array} mit REVIEW_TABLE_COLUMNS und REVIEW_COLUMNS,
    files: Dateipfad je Zeile wie in der CSV. Ist noch nichts geprüft und
    gibt es keine Prüfdatei, wird auch keine leere angelegt.
    Rückgabe: True, wenn geschrieben wurde.
    """

    table = build_review_table(pd.DataFrame(columns), files, unmatched)

    if table.empty and not os.path.exists(path):
        return False

    write_review_file(path, table)

    return True


class ReviewFileWriter:
    """
    Schreibt Prüfdateien in einem Hintergrund-Thread, einen Auftrag nach dem
    anderen (in der Reihenfolge, in der sie kommen). So wartet die
    Oberfläche nicht, wenn bei großen Datensätzen eine Prüfdatei mit
    Zehntausenden Zeilen geschrieben wird.

    Ein Auftrag bekommt eine Momentaufnahme der Daten; was danach geändert
    wird, landet im nächsten Auftrag.
    """

    def __init__(self):
        self._executor = None
        self._jobs = []   # [(Kennung, Future)]

    def submit(self, owner, path, columns, files, unmatched=None):
        """Prüfdatei schreiben lassen; owner kennzeichnet den Auftrag (z. B. CsvSource)."""

        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Pruefdatei")

        future = self._executor.submit(write_review_snapshot, path, columns, files, unmatched)
        self._jobs.append((owner, future))

    def pending(self):
        return bool(self._jobs)

    def finished(self, wait=False):
        """
        Erledigte Aufträge als [(Kennung, Fehler oder None)] in Auftrags-
        reihenfolge; mit wait vorher auf alle warten.
        """

        done = []

        while self._jobs and (wait or self._jobs[0][1].done()):
            owner, future = self._jobs.pop(0)
            try:
                future.result()
                error = None
            except Exception as e:  # noqa: BLE001 – wird gemeldet
                error = e
            done.append((owner, error))

        return done


# ============================================================
# Auswahl nach Prüfung (Diagramm und Datensatz-Export)
# ============================================================

# Standard: alles außer „falsch“
DEFAULT_STATUSES = frozenset({STATUS_CONFIRMED, STATUS_UNCERTAIN, STATUS_NONE})


def statuses_to_text(statuses):
    """Prüfstatus für QSettings, z. B. "bestätigt,unsicher,ungeprüft"."""
    return ",".join(STATUS_LABELS[s] for s in STATUS_LABELS if s in statuses)


def statuses_from_text(text):
    """Gegenstück zu statuses_to_text; None, wenn nichts Gültiges drinsteht."""

    labels = {label: status for status, label in STATUS_LABELS.items()}
    parsed = {labels[t] for t in str(text or "").split(",") if t in labels}

    return parsed or None


def effective_detections(df, use_corrected):
    """
    Art und Prüfstatus, für die eine Erkennung zählt.

    Mit use_corrected zählt eine Erkennung mit korrigierter Art für die
    korrigierte Art; eine als „falsch“ markierte Erkennung mit korrigierter
    Art gilt dabei als bestätigt (die tatsächliche Art wurde ja bestimmt).

    Rückgabe: (Art, Prüfstatus) als Series.
    """

    species = df["Common name"].fillna("").astype(str)
    status = df[REVIEW_COLUMN]

    if use_corrected:
        corrected = df[CORRECTED_COLUMN]
        has_corrected = corrected != ""
        species = species.where(~has_corrected, corrected)
        status = status.where(
            ~(has_corrected & (status == STATUS_REJECTED)), STATUS_CONFIRMED
        )

    return species, status


def review_mask(df, status, statuses, min_confidence, max_confidence=1.0):
    """
    Erkennungen mit einem der gewählten Prüfstatus und einer Confidence von
    min_confidence bis max_confidence (Grenzen eingeschlossen). Der
    Confidence-Bereich gilt nicht für bestätigte Erkennungen.
    """

    confidence = df["Confidence"].fillna(0)
    confident = (confidence >= min_confidence) & (confidence <= max_confidence)

    return status.isin(statuses) & (confident | (status == STATUS_CONFIRMED))


# ============================================================
# Fortschritt der Prüfung
# ============================================================

def german_count(value):
    """1830 -> „1 830“ (schmales Leerzeichen als Tausendertrenner)."""
    return f"{int(value):,}".replace(",", " ")


def review_percent(reviewed, total):
    """Ganzzahliger Anteil in Prozent; 100 % erst, wenn wirklich alles geprüft ist."""

    if not total:
        return 0

    percent = int(100 * reviewed / total)
    return 100 if reviewed >= total else min(percent, 99)


def review_progress(statuses, shown=None, species=None):
    """
    Text zum Stand der Prüfung.

    statuses: Prüfstatus aller Erkennungen; shown: Prüfstatus der gerade
    angezeigten (None oder alle angezeigt: kein Zusatz); species: Art, wenn
    nur eine Art angezeigt wird. Rückgabe (Text, Prozent gesamt).
    """

    statuses = pd.Series(statuses, dtype="object").fillna(STATUS_NONE)
    counts = statuses.value_counts()
    total = len(statuses)
    reviewed = int((statuses != STATUS_NONE).sum())
    percent = review_percent(reviewed, total)

    text = (
        f"Geprüft: {german_count(reviewed)} von {german_count(total)} ({percent} %)"
        f"   ✔ {german_count(counts.get(STATUS_CONFIRMED, 0))}"
        f"   ✘ {german_count(counts.get(STATUS_REJECTED, 0))}"
        f"   ? {german_count(counts.get(STATUS_UNCERTAIN, 0))}"
    )

    if shown is not None:
        shown = pd.Series(shown, dtype="object").fillna(STATUS_NONE)

        if len(shown) != total:
            shown_reviewed = int((shown != STATUS_NONE).sum())
            label = species if species else "angezeigt"
            text += (
                f"   · {label}: {german_count(shown_reviewed)} von "
                f"{german_count(len(shown))} geprüft"
            )

    return text, percent
