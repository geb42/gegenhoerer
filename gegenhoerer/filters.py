# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Tabellenfilter nach Recorder, Nacht und Tageszeit (Sonnenbezug oder Uhrzeit)."""

import numpy as np
import pandas as pd

from .constants import RECORDER_COLUMN
from .helpers import detection_times
from .location import SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN
from .summary import night_of


# Zeitfilter: Art (gespeichert in den Einstellungen) und Anzeige
TIME_FILTER_ALL = ""
TIME_FILTER_NIGHT = "night"
TIME_FILTER_SUNSET = "sunset"
TIME_FILTER_SUNRISE = "sunrise"
TIME_FILTER_CLOCK = "clock"

TIME_FILTERS = [
    ("ganzer Tag", TIME_FILTER_ALL),
    ("Nacht (SU bis SA)", TIME_FILTER_NIGHT),
    ("um Sonnenuntergang", TIME_FILTER_SUNSET),
    ("um Sonnenaufgang", TIME_FILTER_SUNRISE),
    ("Uhrzeit", TIME_FILTER_CLOCK),
]

# Voreinstellungen von … bis: Minuten relativ zum Sonnenereignis
# (negativ = davor) bzw. Minuten seit Mitternacht
TIME_FILTER_DEFAULTS = {
    TIME_FILTER_SUNSET: (-30, 120),
    TIME_FILTER_SUNRISE: (-120, 30),
    TIME_FILTER_CLOCK: (20 * 60, 6 * 60),
}

# Filter mit Sonnenbezug brauchen einen Standort
SUN_TIME_FILTERS = (TIME_FILTER_NIGHT, TIME_FILTER_SUNSET, TIME_FILTER_SUNRISE)

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def detection_nights(df):
    """Nacht je Erkennung: Datum des Abends (Nacht von 12 bis 12 Uhr), sonst NaT."""

    if df.empty or "File datetime" not in df.columns:
        return pd.Series(pd.NaT, index=df.index)

    return night_of(detection_times(df))


def night_label(day):
    """„Fr 27.02.2026“ – Wochentag und Datum des Abends."""

    day = pd.Timestamp(day)
    return f"{WEEKDAYS[day.weekday()]} {day:%d.%m.%Y}"


def night_choices(df):
    """[(Nacht, Anzahl Erkennungen)] in zeitlicher Reihenfolge."""

    counts = detection_nights(df).dropna().value_counts().sort_index()
    return [(pd.Timestamp(day), int(count)) for day, count in counts.items()]


def recorder_choices(df):
    """[(Recorder, Anzahl Erkennungen)] in Tabellenreihenfolge."""

    if df.empty or RECORDER_COLUMN not in df.columns:
        return []

    names = df[RECORDER_COLUMN].fillna("").astype(str)
    counts = names.value_counts()
    return [(name, int(counts[name])) for name in dict.fromkeys(names) if name]


def has_sun_times(df):
    """True, wenn mindestens eine Erkennung einen Sonnenbezug hat (Standort gesetzt)."""

    return (
        not df.empty
        and SUN_AFTER_SUNSET_COLUMN in df.columns
        and df[SUN_AFTER_SUNSET_COLUMN].notna().any()
    )


def _minutes_column(df, column):
    if column not in df.columns:
        return pd.Series(np.nan, index=df.index)
    return pd.to_numeric(df[column], errors="coerce")


def time_mask(df, mode, start=None, end=None):
    """
    Erkennungen im Zeitfenster.

    - Nacht: zwischen Sonnenuntergang und Sonnenaufgang
    - um Sonnenuntergang / -aufgang: start … end Minuten relativ zum
      Ereignis (−30 … 120 = von 30 min davor bis 2 h danach)
    - Uhrzeit: start … end Minuten seit Mitternacht, Ende ausgeschlossen;
      start > end läuft über Mitternacht (20:00 bis 06:00)

    Erkennungen ohne Rufzeit bzw. ohne Sonnenbezug fallen heraus.
    """

    if mode == TIME_FILTER_ALL:
        return np.ones(len(df), dtype=bool)

    after_sunset = _minutes_column(df, SUN_AFTER_SUNSET_COLUMN)
    before_sunrise = _minutes_column(df, SUN_BEFORE_SUNRISE_COLUMN)

    if mode == TIME_FILTER_NIGHT:
        mask = (after_sunset >= 0) & (before_sunrise >= 0)

    elif mode == TIME_FILTER_SUNSET:
        mask = (after_sunset >= start) & (after_sunset <= end)

    elif mode == TIME_FILTER_SUNRISE:
        relative = -before_sunrise  # negativ = vor Sonnenaufgang
        mask = (relative >= start) & (relative <= end)

    elif mode == TIME_FILTER_CLOCK:
        times = detection_times(df)
        minutes = times.dt.hour * 60 + times.dt.minute + times.dt.second / 60

        if start == end:
            mask = minutes.notna()
        elif start < end:
            mask = (minutes >= start) & (minutes < end)
        else:
            mask = (minutes >= start) | (minutes < end)

    else:
        raise ValueError(f"Unbekannter Zeitfilter: {mode!r}")

    return mask.fillna(False).to_numpy(dtype=bool)


def row_filter_mask(df, recorder=None, night=None, time_mode=TIME_FILTER_ALL,
                    start=None, end=None):
    """
    Zeilen, die Recorder-, Nacht- und Zeitfilter durchlassen (bool-Array),
    oder None, wenn keiner der Filter aktiv ist.
    """

    if recorder is None and night is None and time_mode == TIME_FILTER_ALL:
        return None

    mask = np.ones(len(df), dtype=bool)

    if recorder is not None:
        mask &= (df[RECORDER_COLUMN].fillna("").astype(str) == recorder).to_numpy()

    if night is not None:
        mask &= (detection_nights(df) == pd.Timestamp(night)).to_numpy()

    if time_mode != TIME_FILTER_ALL:
        mask &= time_mask(df, time_mode, start, end)

    return mask
