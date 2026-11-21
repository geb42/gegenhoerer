# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""CSV-Dateien lesen: BirdNET, BTO Acoustic Pipeline, Excel-CSVs, AudioMoth-Zeiten."""

import io
import math
import os
import re
import struct
from datetime import datetime

import pandas as pd

from .helpers import map_unique
from .wav_files import split_path_parts


class CsvSource:
    """Eine geöffnete CSV: Rohdaten, Prüf- und Standortdatei, Zeilenbereich."""

    def __init__(self, path, label="BirdNET"):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.label = label             # "BirdNET" oder "BTO"
        self.note = ""                 # Hinweis für die Statuszeile
        self.raw = pd.DataFrame()
        self.df = pd.DataFrame()
        self.keys = []
        self.key_files = []            # Dateipfad je Zeile, wie er in der CSV steht
        self.review_path = None        # None: Prüfdatei unlesbar, nicht speichern
        self.unmatched = pd.DataFrame()
        self.matched = 0
        self.missing = 0               # Erkennungen ohne auffindbare WAV-Datei
        self.save_failed = False
        self.review_dirty = False      # geänderte Prüfungen noch nicht geschrieben
        self.review_columns = None     # feste Spalten für die Prüfdatei (Zwischenspeicher)
        self.locations = {}
        self.location_ok = True        # False: Standortdatei unlesbar
        self.start = 0                 # Zeilen start … stop-1 in der Tabelle
        self.stop = 0


# ============================================================
# AudioMoth-Zeit aus Dateinamen lesen
# ============================================================

# Beispiel: 24E1440163FA459B_20260302_052900.WAV -> 02.03.2026 05:29:00
# Die Zeit im AudioMoth-Dateinamen bezeichnet den Beginn der WAV-Datei.
AUDIOMOTH_PATTERN = r"_(\d{8})_(\d{6})\.wav$"
AUDIOMOTH_REGEX = re.compile(AUDIOMOTH_PATTERN, re.IGNORECASE)


def extract_audiomoth_datetime(filename):
    """Startzeit einer AudioMoth-WAV-Datei aus dem Dateinamen (oder None)."""

    if not filename:
        return None

    parts = split_path_parts(filename)
    match = AUDIOMOTH_REGEX.search(parts[-1] if parts else "")

    if not match:
        return None

    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def extract_audiomoth_datetimes(files):
    """Vektorisierte Variante für eine ganze Spalte -> datetime64-Series (NaT bei Fehlern)."""

    parts = files.astype(str).str.extract(AUDIOMOTH_REGEX)

    return pd.to_datetime(
        parts[0] + parts[1],
        format="%Y%m%d%H%M%S",
        errors="coerce",
    )


# ============================================================
# BTO Acoustic Pipeline: Export in BirdNET-Spalten umrechnen
# ============================================================

# Spalten, an denen ein BTO-Export erkannt wird
BTO_REQUIRED_COLUMNS = [
    "ORIGINAL FILE NAME",
    "SCIENTIFIC NAME",
    "ENGLISH NAME",
    "SCORE",
    "ACTUAL DATE",
    "TIME",
]

# Die BTO Pipeline bewertet je nach Klassifikator 3- oder 4-Sekunden-Abschnitte.
# Die Länge wird aus den Abständen der Erkennungen zum Dateistart abgeleitet;
# ist sie daraus nicht eindeutig, gilt dieser Wert.
BTO_SEGMENT_CHOICES = (3.0, 4.0)
BTO_DEFAULT_SEGMENT_SECONDS = 4.0


# Deutsche Artnamen (wissenschaftlicher Name -> deutscher Name) für Exporte,
# die nur englische Namen enthalten. Liegt neben diesem Skript und lässt sich
# um weitere Arten ergänzen; Zeilen mit "#" sind Kommentare.
GERMAN_NAMES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "artnamen_de.csv"
)

_german_names = None


def species_key(scientific_name):
    return " ".join(str(scientific_name).split()).casefold()


def german_names():
    """Tabelle der deutschen Artnamen (einmal gelesen; leer, falls sie fehlt)."""

    global _german_names

    if _german_names is None:
        try:
            table = pd.read_csv(
                GERMAN_NAMES_FILE,
                dtype=str,
                comment="#",
                skip_blank_lines=True,
                encoding="utf-8-sig",
            ).dropna()
            _german_names = {
                species_key(scientific): german.strip()
                for scientific, german in table.iloc[:, :2].itertuples(index=False)
            }
        except (OSError, ValueError, pd.errors.ParserError):
            _german_names = {}

    return _german_names


# Zeichensätze, in denen CSVs gelesen werden: UTF-8 (BirdNET, BTO, dieser
# Player) und Windows-1252 (Excel unter Windows speichert „CSV (Trennzeichen-
# getrennt)“ so). Latin-1 als Rückfall liest jede Datei.
CSV_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")

CSV_SEPARATORS = (",", ";", "\t")

_DECIMAL_COMMA_REGEX = re.compile(r"^\s*[+-]?\d+(,\d+)?\s*$")


def decode_csv_bytes(data):
    """Bytes -> (Text, Zeichensatz) nach CSV_ENCODINGS."""

    for encoding in CSV_ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    return data.decode("utf-8", "replace"), "utf-8"


def guess_csv_separator(text):
    """
    Trennzeichen aus der Kopfzeile: Komma (BirdNET), Semikolon (Excel mit
    deutschen Ländereinstellungen) oder Tabulator.
    """

    header = next((line for line in text.splitlines() if line.strip()), "")

    # Text in Anführungszeichen zählt nicht mit ("Start (s)" ist harmlos,
    # aber z. B. "Kohlmeise, Männchen" nicht)
    header = re.sub(r'"[^"]*"', "", header)

    counts = {sep: header.count(sep) for sep in CSV_SEPARATORS}
    best = max(CSV_SEPARATORS, key=lambda sep: counts[sep])

    return best if counts[best] else ","


def fix_decimal_commas(df):
    """
    Spalten mit Dezimalkomma („0,85“, wie Excel sie deutsch speichert) in
    Zahlen umwandeln. Nur Spalten, die vollständig aus solchen Zahlen
    bestehen, damit Text mit Kommas unverändert bleibt.
    """

    for column in df.columns:

        # object (pandas < 3) oder str (pandas 3)
        if (pd.api.types.is_numeric_dtype(df[column])
                or pd.api.types.is_datetime64_any_dtype(df[column])):
            continue

        # Nur die verschiedenen Werte prüfen (z. B. WAV-Pfade, Artnamen)
        values = pd.Series(pd.unique(df[column].dropna()), dtype=object).astype(str)
        values = values[values.str.strip() != ""]

        if values.empty or not values.str.contains(",").any():
            continue

        if not values.map(lambda v: bool(_DECIMAL_COMMA_REGEX.match(v))).all():
            continue

        df[column] = pd.to_numeric(
            pd.Series(
                map_unique(
                    df[column],
                    lambda v: str(v).strip().replace(",", ".") if isinstance(v, str) else v,
                ),
                index=df.index,
            ),
            errors="coerce",
        )

    return df


def read_detection_csv(filename):
    """
    Ergebnis-CSV lesen, egal ob von BirdNET/BTO (UTF-8, Komma) oder nach
    dem Bearbeiten in Excel unter Windows oder macOS gespeichert
    (Windows-1252, Semikolon, Dezimalkomma).
    """

    with open(filename, "rb") as f:
        text, _encoding = decode_csv_bytes(f.read())

    separator = guess_csv_separator(text)
    df = pd.read_csv(io.StringIO(text), sep=separator)

    # Excel hängt gern leere Spalten („Unnamed: 7“) und Zeilen an
    df = df.loc[:, ~(df.columns.astype(str).str.startswith("Unnamed:") & df.isna().all())]
    df = df.dropna(how="all")
    df.columns = [str(c).strip() for c in df.columns]

    return fix_decimal_commas(df)


def is_bto_export(df):
    columns = {str(c).strip().upper() for c in df.columns}
    return all(c in columns for c in BTO_REQUIRED_COLUMNS)


def bto_segment_seconds(offsets):
    """Segmentlänge (3 oder 4 s), zu deren Raster alle Startzeiten passen."""

    offsets = [o for o in offsets if not math.isnan(o)]

    fitting = [
        length
        for length in BTO_SEGMENT_CHOICES
        if all(abs(o / length - round(o / length)) < 1e-6 for o in offsets)
    ]

    if len(fitting) == 1:
        return fitting[0]

    return BTO_DEFAULT_SEGMENT_SECONDS


def convert_bto_export(raw):
    """
    BTO-Export in die Spalten einer BirdNET-CSV umrechnen.

    Der BTO-Export nennt statt des Segments die Uhrzeit der Erkennung
    (ACTUAL DATE + TIME). Der Segmentbeginn ergibt sich als Abstand zur
    Startzeit im AudioMoth-Dateinamen. Die BTO-Spalten bleiben erhalten.
    Der deutsche Artname kommt aus artnamen_de.csv; fehlt die Art dort,
    bleibt der englische Name stehen.
    Rückgabe: (DataFrame, Segmentlänge, Anzahl Zeilen ohne Startzeit,
    Arten ohne deutschen Namen).
    """

    df = raw.copy()
    df.columns = [str(c).strip().upper() for c in df.columns]

    def text(column):
        return df[column].fillna("").astype(str).str.strip()

    detection_time = pd.to_datetime(
        text("ACTUAL DATE") + " " + text("TIME"),
        format="%d/%m/%Y %H:%M:%S",
        errors="coerce",
    )
    file_start = extract_audiomoth_datetimes(text("ORIGINAL FILE NAME"))

    offsets = (detection_time - file_start).dt.total_seconds()
    offsets = offsets.where(offsets >= 0)

    segment = bto_segment_seconds(offsets.tolist())
    without_start = int(offsets.isna().sum())

    # Ohne Dateistart (kein AudioMoth-Name) ab Dateibeginn abspielen
    start = offsets.fillna(0.0)

    # Deutscher Name, sonst englischer Name
    names = german_names()
    scientific = text("SCIENTIFIC NAME")
    german = pd.Series(
        map_unique(scientific, lambda name: names.get(species_key(name), "")),
        index=scientific.index,
    )
    english = text("ENGLISH NAME")
    common = german.where(german != "", english)

    untranslated = sorted(set(english[(german == "") & (english != "")]))

    result = pd.DataFrame(
        {
            "Start (s)": start,
            "End (s)": start + segment,
            "Scientific name": scientific,
            "Common name": common,
            "Confidence": pd.to_numeric(df["SCORE"], errors="coerce"),
            "File": df["ORIGINAL FILE NAME"],
        }
    )

    # Originalspalten (z. B. WARNINGS, CALL TYPE, Koordinaten) mitführen
    for column in raw.columns:
        if column not in result.columns:
            result[column] = raw[column].values

    return result, segment, without_start, untranslated


# ============================================================
# Raven-Selection-Table (BirdNET-Analyzer, Ausgabe „table“)
# ============================================================

RAVEN_REQUIRED_COLUMNS = ["Begin Time (s)", "End Time (s)", "Confidence"]

# Diese Endungen hängt BirdNET-Analyzer an den Namen der Aufnahme
RAVEN_TABLE_SUFFIXES = (".birdnet.selection.table.txt", ".selection.table.txt")

# BirdNET-Klassen ohne Tierart: Kürzel („Species Code“) -> Klasse, wie sie
# in BirdNET-CSVs als „Scientific name“ steht
RAVEN_NON_SPECIES_CODES = {
    "engine": "Engine",
    "siren1": "Siren",
    "dogdog": "Dog",
    "humvoc": "Human vocal",
    "powtoo": "Power tools",
    "frwrks": "Fireworks",
}

# So viele BirdNET-CSVs im Ordner der Tabelle werden höchstens nach
# wissenschaftlichen Namen durchsucht (BirdNET-Analyzer schreibt oft beide)
RAVEN_NAME_SOURCES_MAX = 20


def is_raven_table(df):
    columns = {str(c).strip() for c in df.columns}
    return all(c in columns for c in RAVEN_REQUIRED_COLUMNS) and (
        "Common Name" in columns or "Species Code" in columns
    )


def raven_audio_name(table_path):
    """
    Aufnahme zu einer Tabelle je Datei, z. B.
    „…_190100.BirdNET.selection.table.txt“ -> „…_190100.wav“. Die Endung
    der Aufnahme fehlt im Namen; gesucht wird ohne Groß-/Kleinschreibung.
    """

    name = os.path.basename(table_path)

    for suffix in RAVEN_TABLE_SUFFIXES:
        if name.lower().endswith(suffix):
            return name[: -len(suffix)] + ".wav"

    return os.path.splitext(name)[0] + ".wav"


def scientific_names_by_common():
    """Deutscher Name -> wissenschaftlicher Name aus artnamen_de.csv (ohne Groß/klein)."""

    try:
        table = pd.read_csv(
            GERMAN_NAMES_FILE, dtype=str, comment="#", encoding="utf-8-sig"
        ).dropna()
    except (OSError, ValueError, pd.errors.ParserError):
        return {}

    return {
        german.strip().casefold(): " ".join(scientific.split())
        for scientific, german in table.iloc[:, :2].itertuples(index=False)
    }


def scientific_names_nearby(folder, exclude=()):
    """
    Common name -> Scientific name aus den BirdNET-CSVs im Ordner, z. B. der
    CombinedTable derselben Analyse. Unlesbare Dateien werden übersprungen.
    """

    names = {}
    excluded = {os.path.normcase(os.path.abspath(path)) for path in exclude}

    try:
        candidates = sorted(
            entry for entry in os.listdir(folder) if entry.lower().endswith(".csv")
        )
    except OSError:
        return names

    for entry in candidates[:RAVEN_NAME_SOURCES_MAX]:

        path = os.path.join(folder, entry)

        if os.path.normcase(os.path.abspath(path)) in excluded:
            continue

        try:
            df = read_detection_csv(path)
        except Exception:
            continue

        if "Common name" not in df.columns or "Scientific name" not in df.columns:
            continue

        pairs = df[["Common name", "Scientific name"]].dropna().drop_duplicates()

        for common, scientific in pairs.itertuples(index=False):
            names.setdefault(str(common).strip().casefold(), " ".join(str(scientific).split()))

    return names


def convert_raven_table(raw, table_path, known_names=None):
    """
    Raven-Selection-Table von BirdNET-Analyzer in die Spalten einer
    BirdNET-CSV umrechnen.

    - Kombinierte Tabelle: „Begin Time (s)“ läuft über alle Dateien,
      die Stelle in der Aufnahme steht in „File Offset (s)“, die Aufnahme
      in „Begin Path“. Tabelle je Datei: Begin Time ist die Stelle in der
      Aufnahme, deren Name kommt aus dem Namen der Tabelle.
    - Raven führt eine Auswahl ggf. je Ansicht (Spectrogram, Waveform)
      auf; jede Auswahl zählt einmal.
    - Der wissenschaftliche Name fehlt in der Tabelle. Er kommt aus
      known_names (Common name -> Scientific name, z. B. aus einer
      BirdNET-CSV im selben Ordner), aus artnamen_de.csv oder für Klassen
      ohne Tierart aus dem Kürzel. Sonst steht der Common Name dort.

    Die Raven-Spalten (Frequenzen, Kürzel, Selection …) bleiben erhalten.
    Rückgabe: (DataFrame, Common Names ohne wissenschaftlichen Namen).
    """

    df = raw.copy()
    df.columns = [str(c).strip() for c in df.columns]

    # Je Auswahl eine Zeile (bevorzugt die Spektrogramm-Ansicht)
    if "View" in df.columns:
        views = df["View"].fillna("").astype(str)
        spectrogram = views.str.lower().str.startswith("spectrogram")
        if spectrogram.any():
            df = df[spectrogram]
    if "Selection" in df.columns:
        df = df.drop_duplicates(subset=["Selection"])

    df = df.reset_index(drop=True)

    begin = pd.to_numeric(df["Begin Time (s)"], errors="coerce")
    end = pd.to_numeric(df["End Time (s)"], errors="coerce")

    if "File Offset (s)" in df.columns:
        start = pd.to_numeric(df["File Offset (s)"], errors="coerce")
    else:
        start = begin

    if "Begin Path" in df.columns:
        files = df["Begin Path"].fillna("").astype(str)
    elif "Begin File" in df.columns:
        files = df["Begin File"].fillna("").astype(str)
    else:
        files = pd.Series(raven_audio_name(table_path), index=df.index)

    def text(column):
        if column not in df.columns:
            return pd.Series("", index=df.index)
        return df[column].fillna("").astype(str).str.strip()

    common = text("Common Name")
    codes = text("Species Code")
    common = common.where(common != "", codes)

    lookup = dict(scientific_names_by_common())
    lookup.update({k.casefold(): v for k, v in (known_names or {}).items()})

    def scientific_of(name, code):
        key = name.casefold()
        if key in lookup:
            return lookup[key]
        if code.lower() in RAVEN_NON_SPECIES_CODES:
            return RAVEN_NON_SPECIES_CODES[code.lower()]
        return ""

    scientific = pd.Series(
        [scientific_of(name, code) for name, code in zip(common, codes)], index=df.index
    )
    unknown = scientific == ""
    unmapped = sorted(set(common[unknown]) - {""})

    result = pd.DataFrame(
        {
            "Start (s)": start,
            "End (s)": start + (end - begin),
            "Scientific name": scientific.where(~unknown, common),
            "Common name": common,
            "Confidence": pd.to_numeric(df["Confidence"], errors="coerce"),
            "File": files,
        }
    )

    # Raven-Spalten mitführen (Frequenzgrenzen, Kürzel, Selection …);
    # „Common Name“ steht schon als „Common name“ da
    taken = {column.casefold() for column in result.columns}
    for column in df.columns:
        if column.casefold() not in taken:
            result[column] = df[column].values

    return result, unmapped


def is_missing(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


def read_wav_comment(filename):
    """
    Kommentar (ICMT) aus dem LIST/INFO-Chunk einer WAV-Datei, bei AudioMoth z. B.
    "Recorded at 19:01:00 27/02/2026 (UTC+1) by AudioMoth 24E1440163FA459B …".
    Leerer Text, wenn es keinen gibt.
    """

    try:
        with open(filename, "rb") as f:

            header = f.read(12)

            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return ""

            while True:

                chunk = f.read(8)

                if len(chunk) < 8 or chunk[:4] == b"data":
                    return ""

                size = struct.unpack("<I", chunk[4:])[0]

                if chunk[:4] != b"LIST":
                    f.seek(size + (size & 1), 1)
                    continue

                body = f.read(size + (size & 1))
                pos = 4 if body[:4] == b"INFO" else len(body)

                while pos + 8 <= len(body):
                    sub_id = body[pos:pos + 4]
                    sub_size = struct.unpack("<I", body[pos + 4:pos + 8])[0]
                    if sub_id == b"ICMT":
                        text = body[pos + 8:pos + 8 + sub_size].split(b"\0")[0]
                        return text.decode("latin-1").strip()
                    pos += 8 + sub_size + (sub_size & 1)

    except (OSError, struct.error):
        return ""


AUDIOMOTH_TIMEZONE_REGEX = re.compile(r"\((UTC(?:[+-]\d{1,2}(?::\d{2})?)?)\)")


def audiomoth_timezone(filename):
    """Zeitzone der Uhrzeit im AudioMoth-Dateinamen ("UTC", "UTC+1" …) oder ""."""

    match = AUDIOMOTH_TIMEZONE_REGEX.search(read_wav_comment(filename))
    return match.group(1) if match else ""


DATE_FOLDER_REGEX = re.compile(r"^\d{8}$")


def recorder_name(path):
    """
    Ordnername des Rekorders bzw. Standorts aus dem Pfad, Tagesordner werden
    übersprungen: …/MOTTE1/20260227/x.WAV -> "MOTTE1".
    """

    parts = split_path_parts(path)[:-1]

    while parts and DATE_FOLDER_REGEX.match(parts[-1]):
        parts.pop()

    return parts[-1] if parts else ""


def _folder_of(path):
    """Ordner eines Pfads samt Trennzeichen ("…/MOTTE1/20260227/"), sonst ""."""

    text = str(path).rstrip("/\\")
    cut = max(text.rfind("/"), text.rfind("\\"))

    return text[:cut + 1]


def recorder_names(paths):
    """
    recorder_name für eine ganze Spalte – je Ordner nur einmal berechnet
    (in einem Ordner liegen meist Hunderte WAV-Dateien). Rückgabe: object-Array.
    """

    folders = map_unique(paths, _folder_of)

    return map_unique(folders, lambda folder: recorder_name(folder + "x"))
