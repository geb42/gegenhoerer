# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Standort der Recorder, Koordinaten, Sonnenauf- und -untergang."""

import json
import math
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode

import numpy as np
import pandas as pd

from .helpers import map_unique


# ============================================================
# Standort des Recorders, Sonnenauf- und -untergang
# ============================================================

# Standortdatei neben der CSV: "<CSV-Name>.standorte.json", je Recorder
# (Ordnername, z. B. MOTTE1) Breite, Länge und Zeitzone der Dateinamen:
# {"MOTTE1": {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"}}
# Für den xeno-canto-Export kommen auf Wunsch Land (englisch), Ortsname und
# Höhe in Metern dazu: "country": "Germany", "place": "Isarauen, Bayern",
# "elevation": 520.
LOCATION_FILE_SUFFIX = ".standorte.json"

# Zusätzliche Angaben je Standort (optional)
LOCATION_DETAIL_KEYS = ("country", "place", "elevation")

# Vorschläge für das Land – englisch, wie xeno-canto es erwartet
COUNTRY_SUGGESTIONS = [
    "Austria", "Belgium", "Bulgaria", "Croatia", "Czech Republic", "Denmark",
    "Estonia", "Finland", "France", "Germany", "Greece", "Hungary", "Iceland",
    "Ireland", "Italy", "Latvia", "Liechtenstein", "Lithuania", "Luxembourg",
    "Netherlands", "Norway", "Poland", "Portugal", "Romania", "Slovakia",
    "Slovenia", "Spain", "Sweden", "Switzerland", "United Kingdom",
]

# AudioMoth schreibt ohne Einstellung UTC in die Dateinamen
DEFAULT_FILE_TIMEZONE = "UTC"

# Spalten zur Sonne: Anzeige (näherer Bezug) und Werte in Minuten
SUN_COLUMN = "Sonne"
SUN_AFTER_SUNSET_COLUMN = "Min. nach SU"
SUN_BEFORE_SUNRISE_COLUMN = "Min. vor SA"
# Ortszeit (wie die Dateinamen) von Sonnenuntergang und -aufgang der Nacht
SUNSET_COLUMN = "Sonnenuntergang"
SUNRISE_COLUMN = "Sonnenaufgang"
SUN_COLUMNS = [
    SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN, SUNSET_COLUMN, SUNRISE_COLUMN,
]

# Sonnenmittelpunkt 50 Bogenminuten unter dem Horizont (Refraktion und
# Sonnenradius) – wie in Kalendern und Wetterdiensten
SUN_ALTITUDE = -0.833


def location_file_path(csv_path):
    return os.path.splitext(csv_path)[0] + LOCATION_FILE_SUFFIX


def read_location_file(path):
    """Standorte aus der Datei ({} wenn es keine gibt). Ungültige Einträge entfallen."""

    if not os.path.exists(path):
        return {}

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    locations = {}

    for recorder, entry in (data.items() if isinstance(data, dict) else ()):
        try:
            lat = float(entry["lat"])
            lon = float(entry["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        timezone = str(entry.get("timezone") or DEFAULT_FILE_TIMEZONE)
        location = {"lat": lat, "lon": lon, "timezone": timezone}
        location.update(location_details(entry))
        locations[str(recorder)] = location

    return locations


def location_details(entry):
    """Land, Ortsname und Höhe aus einem Standort (nur gültige, gesetzte Werte)."""

    details = {}

    for key in ("country", "place"):
        value = " ".join(str(entry.get(key) or "").split())
        if value:
            details[key] = value

    elevation = parse_elevation(entry.get("elevation"))
    if elevation is not None:
        details["elevation"] = elevation

    return details


def parse_elevation(value):
    """„520“, „520 m“, 519.6 -> 520; None, wenn leer oder unplausibel."""

    if value is None or isinstance(value, bool):
        return None

    text = re.sub(r"\s*m$", "", str(value).strip().lower()).replace(",", ".")

    try:
        elevation = int(round(float(text)))
    except ValueError:
        return None

    return elevation if -500 <= elevation <= 9000 else None


# ------------------------------------------------------------
# Land, Ort und Höhe aus dem Netz (nur auf Knopfdruck)
# ------------------------------------------------------------

# Ortsname und Land: Nominatim (OpenStreetMap), Höhe: Open-Meteo
# (Copernicus-Höhenmodell, 90 m Raster). Beide ohne Anmeldung.
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"

# Felder einer Nominatim-Adresse, aus denen der Ortsname entsteht (der
# kleinste vorhandene Ort, dazu das Bundesland)
_PLACE_KEYS = ("village", "hamlet", "town", "city", "municipality", "suburb", "county")


def reverse_geocode_url(lat, lon):
    return NOMINATIM_REVERSE_URL + "?" + urlencode({
        "lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "format": "jsonv2",
        "zoom": 14, "addressdetails": 1, "accept-language": "en",
    })


def elevation_url(lat, lon):
    return f"{ELEVATION_URL}?latitude={lat:.6f}&longitude={lon:.6f}"


def parse_reverse_geocode(data):
    """Nominatim-Antwort -> (Land englisch, Ortsname wie „Plasmolen, Limburg“)."""

    address = (data or {}).get("address") or {}
    country = str(address.get("country") or "").strip()
    place = next((str(address[k]).strip() for k in _PLACE_KEYS if address.get(k)), "")
    state = str(address.get("state") or "").strip()

    if place and state and state != place:
        place = f"{place}, {state}"

    return country, place or state


def parse_elevation_response(data):
    """Open-Meteo-Antwort {"elevation": [519.0]} -> 519 (None, wenn keine Höhe)."""

    values = (data or {}).get("elevation") or []
    return parse_elevation(values[0]) if values else None


def write_location_file(path, locations):
    """Atomar schreiben; keine Standorte -> Datei entfernen."""

    if not locations:
        if os.path.exists(path):
            os.remove(path)
        return

    temporary = path + ".tmp"

    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(locations, f, ensure_ascii=False, indent=2, sort_keys=True)

    os.replace(temporary, path)


UTC_OFFSET_REGEX = re.compile(r"^\s*(?:UTC|GMT)?\s*(?:([+-−])\s*(\d{1,2})(?::?(\d{2}))?)?\s*$", re.I)


def parse_utc_offset(text):
    """„UTC“, „UTC+1“, „UTC+05:30“, „+2“ -> timedelta; None, wenn unlesbar."""

    match = UTC_OFFSET_REGEX.match(str(text or ""))

    if not match or not str(text).strip():
        return None

    sign, hours, minutes = match.groups()

    if sign is None:
        return timedelta(0)

    offset = timedelta(hours=int(hours), minutes=int(minutes or 0))

    if offset > timedelta(hours=14):
        return None

    return -offset if sign in "-−" else offset


def format_utc_offset(offset):
    """timedelta -> „UTC“, „UTC+1“, „UTC+5:30“."""

    minutes = int(round(offset.total_seconds() / 60))

    if minutes == 0:
        return "UTC"

    sign = "+" if minutes > 0 else "-"
    hours, rest = divmod(abs(minutes), 60)

    return f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")


_NUMBER = r"[+-]?\d{1,3}(?:[.,]\d+)?"
_DMS_REGEX = re.compile(
    r"(\d{1,3})\s*[°º]\s*(?:(\d{1,2}(?:[.,]\d+)?)\s*['′’]\s*)?"
    r"(?:(\d{1,2}(?:[.,]\d+)?)\s*(?:\"|″|''|”)\s*)?([NSEOW])",
    re.I,
)


def _float(text):
    return float(text.replace(",", "."))


def parse_coordinates(text):
    """
    Koordinaten aus Text oder Kartenlink -> (Breite, Länge) oder None.

    Versteht u. a. „48.137, 11.575“, „48,137 11,575“, „48,137; 11,575“,
    „48°08'13"N 11°34'30"E“ sowie Links von Google Maps („@48.137,11.575,15z“,
    „?q=48.137,11.575“) und OpenStreetMap („#map=15/48.137/11.575“,
    „mlat=…&mlon=…“).
    """

    text = str(text or "").strip()

    if not text:
        return None

    candidates = []

    # OpenStreetMap
    match = re.search(r"mlat=(" + _NUMBER + r").*?mlon=(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))
    match = re.search(r"map=\d+(?:\.\d+)?/(" + _NUMBER + ")/(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))

    # Google Maps
    match = re.search(r"@(" + _NUMBER + r"),(" + _NUMBER + r")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))
    match = re.search(r"[?&](?:q|query|ll|center)=(" + _NUMBER + r")(?:,|%2C)\s*(" + _NUMBER + ")", text)
    if match:
        candidates.append((match.group(1), match.group(2)))

    # Grad, Minuten, Sekunden mit Himmelsrichtung
    dms = _DMS_REGEX.findall(text)
    if len(dms) == 2:
        values = {}
        for degrees, minutes, seconds, direction in dms:
            value = int(degrees) + _float(minutes or "0") / 60 + _float(seconds or "0") / 3600
            direction = direction.upper()
            if direction in "SW":
                value = -value
            values["lat" if direction in "NS" else "lon"] = value
        if len(values) == 2:
            candidates.append((values["lat"], values["lon"]))

    # Zwei Dezimalzahlen: mit Punkt (Komma trennt), mit Komma (Leerzeichen
    # oder Semikolon trennt)
    if not candidates:
        match = re.fullmatch(
            r"\(?\s*([+-]?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*([+-]?\d{1,3}(?:\.\d+)?)\s*\)?", text
        )
        if not match:
            match = re.fullmatch(
                r"\s*([+-]?\d{1,3}(?:,\d+)?)\s*(?:;|\s)\s*([+-]?\d{1,3}(?:,\d+)?)\s*", text
            )
        if match:
            candidates.append((match.group(1), match.group(2)))

    for lat, lon in candidates:
        try:
            lat = _float(lat) if isinstance(lat, str) else float(lat)
            lon = _float(lon) if isinstance(lon, str) else float(lon)
        except ValueError:
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon

    return None


def format_coordinates(lat, lon):
    return f"{lat:.5f}, {lon:.5f}"


def _julian_day(day):
    """Julianisches Datum um 0 Uhr UTC des Tages."""
    return day.toordinal() + 1721424.5


def _sun_declination_equation_of_time(julian_day):
    """Deklination (Grad) und Zeitgleichung (Minuten) nach NOAA."""

    t = (julian_day - 2451545.0) / 36525.0

    mean_longitude = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)

    m = math.radians(mean_anomaly)
    center = (
        math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2 * m) * (0.019993 - 0.000101 * t)
        + math.sin(3 * m) * 0.000289
    )

    omega = math.radians(125.04 - 1934.136 * t)
    apparent_longitude = math.radians(mean_longitude + center - 0.00569 - 0.00478 * math.sin(omega))

    mean_obliquity = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    obliquity = math.radians(mean_obliquity + 0.00256 * math.cos(omega))

    declination = math.degrees(math.asin(math.sin(obliquity) * math.sin(apparent_longitude)))

    y = math.tan(obliquity / 2) ** 2
    l0 = math.radians(mean_longitude)
    equation_of_time = 4 * math.degrees(
        y * math.sin(2 * l0)
        - 2 * eccentricity * math.sin(m)
        + 4 * eccentricity * y * math.sin(m) * math.cos(2 * l0)
        - 0.5 * y * y * math.sin(4 * l0)
        - 1.25 * eccentricity * eccentricity * math.sin(2 * m)
    )

    return declination, equation_of_time


def _sun_event_minutes(day, lat, lon, rising):
    """Minuten nach 0 Uhr UTC für Aufgang/Untergang; None bei Polartag/-nacht."""

    minutes = 720.0

    for _ in range(3):
        declination, equation_of_time = _sun_declination_equation_of_time(
            _julian_day(day) + minutes / 1440
        )
        phi = math.radians(lat)
        delta = math.radians(declination)
        cos_hour_angle = (
            math.sin(math.radians(SUN_ALTITUDE)) - math.sin(phi) * math.sin(delta)
        ) / (math.cos(phi) * math.cos(delta))

        if not -1 <= cos_hour_angle <= 1:
            return None

        hour_angle = math.degrees(math.acos(cos_hour_angle))
        if rising:
            hour_angle = -hour_angle
        minutes = 720 - 4 * (lon - hour_angle) - equation_of_time

    return minutes


def sun_times_utc(day, lat, lon):
    """
    Sonnenaufgang und -untergang eines Kalendertags (datetime.date) in UTC
    als datetime ohne Zeitzone; None bei Polartag bzw. Polarnacht.
    Genauigkeit etwa eine Minute (NOAA-Verfahren).
    """

    midnight = datetime(day.year, day.month, day.day)
    result = []

    for rising in (True, False):
        minutes = _sun_event_minutes(day, lat, lon, rising)
        result.append(None if minutes is None else midnight + timedelta(minutes=minutes))

    return tuple(result)


def format_sun_offset(minutes, event):
    """(45, "SU") -> „SU +0:45“, (-80, "SA") -> „SA −1:20“."""

    total = int(round(minutes))
    sign = "+" if total >= 0 else "−"
    hours, rest = divmod(abs(total), 60)

    return f"{event} {sign}{hours}:{rest:02d}"


def sun_columns(times, recorders, locations):
    """
    Sonnenbezug je Erkennung.

    times: Rufzeit (Ortszeit der Dateinamen, ohne Zeitzone), recorders:
    Recorder je Zeile, locations: {Recorder: {"lat", "lon", "timezone"}}.
    Bezug ist die Nacht von 12 bis 12 Uhr: Sonnenuntergang am Abend,
    Sonnenaufgang am Morgen danach.

    Rückgabe: DataFrame mit SUN_COLUMN (Text, näherer Bezug),
    SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN (Minuten, positiv =
    nach Untergang bzw. vor Aufgang), SUNSET_COLUMN, SUNRISE_COLUMN.
    """

    count = len(times)
    text = np.full(count, "", dtype=object)
    sunsets = np.full(count, pd.NaT, dtype=object)
    sunrises = np.full(count, pd.NaT, dtype=object)

    times = pd.Series(pd.to_datetime(times, errors="coerce")).reset_index(drop=True)
    recorders = pd.Series(recorders).reset_index(drop=True)

    # Recorder mit Standort und lesbarer Zeitzone
    usable = {}

    for recorder in pd.unique(recorders):
        location = locations.get(recorder)
        if not location:
            continue
        offset = parse_utc_offset(location.get("timezone"))
        if offset is not None:
            usable[recorder] = (location, offset)

    rows = np.flatnonzero(
        (recorders.isin(list(usable)) & times.notna()).to_numpy()
    ) if usable else np.zeros(0, dtype=np.int64)

    if len(rows):
        # Sonnenzeiten nur einmal je Recorder und Nacht berechnen
        nights = (times - pd.Timedelta(hours=12)).dt.normalize()
        pairs = pd.MultiIndex.from_arrays([
            recorders.to_numpy(dtype=object)[rows],
            nights.to_numpy()[rows],
        ])
        codes, uniques = pairs.factorize()

        cache = {}
        pair_sunsets = np.empty(len(uniques), dtype=object)
        pair_sunrises = np.empty(len(uniques), dtype=object)

        for position, (recorder, night) in enumerate(uniques):

            location, offset = usable[recorder]
            night = pd.Timestamp(night).date()
            key = (location["lat"], location["lon"], offset, night)

            if key not in cache:
                _rise, sunset = sun_times_utc(night, location["lat"], location["lon"])
                sunrise, _set = sun_times_utc(night + timedelta(days=1), location["lat"], location["lon"])
                cache[key] = (
                    pd.NaT if sunset is None else pd.Timestamp(sunset + offset),
                    pd.NaT if sunrise is None else pd.Timestamp(sunrise + offset),
                )

            pair_sunsets[position], pair_sunrises[position] = cache[key]

        sunsets[rows] = pair_sunsets[codes]
        sunrises[rows] = pair_sunrises[codes]

    sunsets = pd.to_datetime(pd.Series(sunsets, dtype="object"))
    sunrises = pd.to_datetime(pd.Series(sunrises, dtype="object"))

    after_sunset = ((times - sunsets).dt.total_seconds() / 60).to_numpy(dtype=float)
    before_sunrise = ((sunrises - times).dt.total_seconds() / 60).to_numpy(dtype=float)

    # Näherer Bezug: Sonnenuntergang, sonst Sonnenaufgang
    has_sunset = ~np.isnan(after_sunset)
    has_sunrise = ~np.isnan(before_sunrise)
    with np.errstate(invalid="ignore"):
        use_sunset = has_sunset & (
            ~has_sunrise | (np.abs(after_sunset) <= np.abs(before_sunrise))
        )
    use_sunrise = ~use_sunset & has_sunrise

    # Text je volle Minute nur einmal bilden
    for mask, minutes, event in (
        (use_sunset, after_sunset, "SU"),
        (use_sunrise, -before_sunrise, "SA"),
    ):
        if mask.any():
            text[mask] = map_unique(
                np.rint(minutes[mask]).astype(np.int64),
                lambda total, event=event: format_sun_offset(total, event),
            )

    return pd.DataFrame({
        SUN_COLUMN: text,
        SUN_AFTER_SUNSET_COLUMN: np.round(after_sunset, 1),
        SUN_BEFORE_SUNRISE_COLUMN: np.round(before_sunrise, 1),
        SUNSET_COLUMN: sunsets,
        SUNRISE_COLUMN: sunrises,
    })
