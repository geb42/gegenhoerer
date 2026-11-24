# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Aufnahmezeiten: wann die Recorder tatsächlich aufgenommen haben.

Eine BirdNET-CSV enthält nur Erkennungen. Wann aufgenommen wurde, steht in der
Dateiliste, die BirdNET neben die Ergebnisse schreibt
(„BirdNET_SelectionTable.list.txt“: alle analysierten WAV-Dateien, auch die
ohne Erkennung). Fehlt sie, zählen die WAV-Dateien in den Ordnern der
erkannten Dateien. Beginn jeder Datei aus dem AudioMoth-Dateinamen, die Länge
aus dem üblichen Abstand zur nächsten Datei.
"""

import glob
import os

import numpy as np
import pandas as pd

from .csv_import import extract_audiomoth_datetimes

# Kürzere Unterbrechungen zählen nicht als Lücke
MERGE_TOLERANCE = pd.Timedelta(minutes=1)

# Tagesbeginn der Achse „alle Nächte übereinander“, wenn nichts anderes passt
DEFAULT_DAY_START = 12


def file_list_paths(csv_path):
    """Dateilisten von BirdNET neben der CSV (bevorzugt <Name>.list.txt)."""

    directory = os.path.dirname(os.path.abspath(csv_path))
    own = os.path.splitext(os.path.abspath(csv_path))[0] + ".list.txt"

    if os.path.isfile(own):
        return [own]

    return sorted(glob.glob(os.path.join(glob.escape(directory), "*.list.txt")))


def read_file_list(path):
    """Zeilen einer Dateiliste (eine WAV-Datei je Zeile)."""

    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return [line.strip() for line in handle if line.strip()]
    except OSError:
        return []


def wav_files_next_to(files):
    """Alle WAV-Dateien in den Ordnern der angegebenen Dateien."""

    found = []

    for directory in sorted({os.path.dirname(str(f)) for f in files if f}):
        if os.path.isdir(directory):
            found.extend(
                os.path.join(directory, name)
                for name in os.listdir(directory)
                if name.lower().endswith(".wav")
            )

    return found


def recorded_files(csv_path, files):
    """
    WAV-Dateien, die ausgewertet wurden: aus der Dateiliste neben der CSV,
    sonst aus den Ordnern der erkannten Dateien. Rückgabe: (Dateien, Quelle)
    mit Quelle "list", "folder" oder "" (nichts gefunden).
    """

    listed = []
    for path in file_list_paths(csv_path):
        listed.extend(read_file_list(path))

    if listed:
        return listed, "list"

    found = wav_files_next_to(files)
    return (found, "folder") if found else ([], "")


def recording_periods(starts, min_lengths=None):
    """
    Aufnahmezeiträume aus den Startzeiten der Dateien eines Recorders.

    Länge einer Datei: der übliche Abstand zur nächsten Datei (Median), bei
    kürzerem Abstand bis zur nächsten Datei; mindestens min_lengths
    (Sekunden, z. B. Ende der letzten Erkennung je Startzeit).

    Rückgabe: DataFrame mit "start" und "end", sortiert und zusammengefasst.
    """

    starts = pd.Series(pd.to_datetime(pd.Series(starts), errors="coerce")).dropna()
    starts = starts.drop_duplicates().sort_values().reset_index(drop=True)

    if starts.empty:
        return pd.DataFrame({"start": pd.Series(dtype="datetime64[ns]"),
                             "end": pd.Series(dtype="datetime64[ns]")})

    steps = starts.diff().iloc[1:]
    typical = steps.median() if len(steps) else pd.Timedelta(0)

    following = starts.shift(-1) - starts
    lengths = following.where(following < typical, typical).fillna(typical)

    if min_lengths is not None and len(min_lengths):
        minimum = pd.Series(min_lengths).groupby(level=0).max()
        extra = pd.to_timedelta(
            starts.map(minimum).fillna(0).astype(float), unit="s"
        )
        lengths = lengths.where(lengths >= extra, extra)

    return merge_periods(pd.DataFrame({"start": starts, "end": starts + lengths}))


def merge_periods(periods, tolerance=MERGE_TOLERANCE):
    """Überlappende oder fast aneinander stoßende Zeiträume zusammenfassen."""

    periods = periods.dropna().sort_values("start")
    merged = []

    for start, end in periods[["start", "end"]].itertuples(index=False):
        if merged and start <= merged[-1][1] + tolerance:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    return pd.DataFrame(merged, columns=["start", "end"]).astype("datetime64[ns]")


def source_recording_periods(csv_path, df):
    """
    Aufnahmezeiträume einer CSV-Quelle (df: ihre Zeilen mit "File",
    "File datetime" und "End (s)"). Rückgabe: (Zeiträume, Quelle), siehe
    recorded_files; ohne Dateiliste und WAV-Ordner (None, "").
    """

    files, origin = recorded_files(csv_path, df["File"].unique())

    if not origin:
        return None, ""

    starts = extract_audiomoth_datetimes(pd.Series(files, dtype=object)).dropna()

    # Erkennungen reichen mindestens bis zu ihrem Ende in die Datei
    detected = pd.to_datetime(df["File datetime"], errors="coerce")
    ends = pd.to_numeric(df["End (s)"], errors="coerce")
    min_lengths = ends.groupby(detected).max()

    starts = pd.concat([starts, pd.Series(min_lengths.index)], ignore_index=True)
    periods = recording_periods(starts, min_lengths)

    return (periods if not periods.empty else None), origin


def periods_overlap(periods, start, end):
    """Wie viel der Zeit von start bis end aufgenommen wurde (Timedelta)."""

    if periods is None or periods.empty:
        return pd.Timedelta(0)

    first = periods["start"].where(periods["start"] > start, start)
    last = periods["end"].where(periods["end"] < end, end)
    overlap = (last - first)

    return overlap[overlap > pd.Timedelta(0)].sum()


def gaps_between(periods, start, end):
    """Zeiten ohne Aufnahme zwischen start und end als Liste (von, bis)."""

    gaps = []
    position = start

    if periods is not None:
        for first, last in periods[["start", "end"]].itertuples(index=False):
            if last <= position:
                continue
            if first >= end:
                break
            if first > position:
                gaps.append((position, first))
            position = max(position, last)

    if position < end:
        gaps.append((position, end))

    return gaps


def day_minutes_recorded(periods):
    """
    Für jede Minute des Tages (0 … 1439): an wie vielen Tagen in dieser
    Minute aufgenommen wurde.
    """

    minutes = np.zeros(1440, dtype=int)

    if periods is None:
        return minutes

    for start, end in periods[["start", "end"]].itertuples(index=False):
        first = int((start - start.normalize()).total_seconds() // 60)
        count = int(np.ceil((end - start).total_seconds() / 60))
        if count >= 1440:
            minutes += count // 1440
            count %= 1440
        index = (first + np.arange(count)) % 1440
        np.add.at(minutes, index, 1)

    return minutes


def day_start_hour(periods, min_gap_hours=2):
    """
    Volle Stunde, an der ein „Tag“ der Achse „alle Nächte übereinander“
    beginnt: mitten in der längsten täglichen Aufnahmepause. Nachtaufnahmen
    (z. B. 19:00–07:30) ergeben etwa 13 Uhr, Tagaufnahmen (05–21 Uhr) etwa
    1 Uhr. Ohne Pause von mindestens min_gap_hours: DEFAULT_DAY_START.
    """

    minutes = day_minutes_recorded(periods)

    if not minutes.any():
        return DEFAULT_DAY_START

    empty = minutes == 0

    if not empty.any():
        return DEFAULT_DAY_START

    # längste Folge leerer Minuten, über Mitternacht hinweg
    doubled = np.concatenate([empty, empty])
    best_length, best_start, run = 0, 0, 0

    for index, value in enumerate(doubled):
        run = run + 1 if value else 0
        if run > best_length:
            best_length, best_start = min(run, 1440), index - run + 1

    if best_length < min_gap_hours * 60:
        return DEFAULT_DAY_START

    middle = (best_start + best_length / 2) % 1440
    return int(round(middle / 60)) % 24
