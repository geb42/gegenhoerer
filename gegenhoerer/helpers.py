"""Kleine Hilfsfunktionen: Ordnernamen, deutsche Sortierung, Rufzeiten."""

import re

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
