# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Kleine Hilfsfunktionen: Ordnernamen, deutsche Sortierung, Rufzeiten, map_unique."""

import re

import numpy as np
import pandas as pd


def safe_folder_name(name):
    """Macht aus einem Artnamen einen gültigen Ordnernamen."""

    name = re.sub(r'[\\/:*?"<>|]+', "_", str(name)).strip(" .")
    return name or "Unbekannt"


_GERMAN_SORT = str.maketrans({"ä": "a", "ö": "o", "ü": "u"})


def german_sort_key(text):
    """Alphabetisch mit Umlauten wie Grundbuchstaben (Ä wie A)."""
    return str(text).casefold().translate(_GERMAN_SORT)


def detection_times(df):
    """Rufzeit: Dateistart (AudioMoth-Dateiname) + Start (s); NaT, wenn unbekannt."""

    return (
        pd.to_datetime(df["File datetime"], errors="coerce")
        + pd.to_timedelta(df["Start (s)"], unit="s")
    )


def map_unique(values, function):
    """
    function auf jeden Wert anwenden – aber nur einmal je verschiedenem Wert.

    Viel schneller als Series.map, wenn sich Werte oft wiederholen (z. B.
    WAV-Pfade, Artnamen: Hunderttausende Zeilen, aber nur einige tausend
    verschiedene Werte). Fehlende Werte (None, NaN …) werden einzeln
    übergeben, so wie sie in values stehen. Rückgabe: object-Array.
    """

    if not isinstance(values, (pd.Series, pd.Index, np.ndarray)):
        values = np.asarray(list(values), dtype=object)

    codes, uniques = pd.factorize(values)
    mapped = np.empty(len(uniques), dtype=object)

    for position, value in enumerate(uniques.tolist()):
        mapped[position] = function(value)

    result = np.empty(len(codes), dtype=object)
    present = codes >= 0
    result[present] = mapped[codes[present]]

    if not present.all():
        raw = np.asarray(values, dtype=object)
        for position in np.flatnonzero(~present):
            result[position] = function(raw[position])

    return result
