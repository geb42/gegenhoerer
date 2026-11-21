# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
xeno-canto-Batch: geprüfte Erkennungen als Ausschnitte mit Metadaten nach
der Batch-Vorlage von xeno-canto (Version 2, überarbeitet 2024).

xeno-canto nimmt Batches nicht über die Website an: Die CSV geht per Mail an
contact@xeno-canto.org, das ZIP mit den Aufnahmen über einen Dienst zum
Teilen von Dateien. Die Admins prüfen die Metadaten und melden sich bei
Fehlern. Für den ersten Batch empfehlen sie höchstens etwa 100 Aufnahmen.
"""

import json
import math
import os
import urllib.parse
from collections import namedtuple
from datetime import datetime, timedelta

import pandas as pd
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from .constants import NOTE_COLUMN, RECORDER_COLUMN, STATUS_CONFIRMED
from .csv_import import extract_audiomoth_datetime, german_names
from .export import excerpt_file_name, export_selection
from .helpers import german_sort_key
from .location import DEFAULT_FILE_TIMEZONE, parse_utc_offset
from .reference import (
    XENO_CANTO_API_URL,
    ReferenceLoadError,
    api_error_message,
    http_get,
    reference_species,
)
from .review import effective_detections


# ------------------------------------------------------------
# Vorlage von xeno-canto
# ------------------------------------------------------------

XC_CONTACT_ADDRESS = "contact@xeno-canto.org"
XC_BATCH_ARTICLE_URL = "https://xeno-canto.org/article/297"

# Spalten der Vorlage, Reihenfolge wie dort (A … AC)
XC_COLUMNS = [
    "filename", "latitude", "longitude", "country", "location name", "elevation",
    "recording date", "time of day", "license", "recordist name",
    "recording device", "microphone", "type", "automatic recording", "genus",
    "species", "subspecies", "sex(es)", "life stage(s)", "animal seen?",
    "sound type(s)", "recording method", "collection date", "playback used?",
    "temperature", "background species", "collection specimen reference",
    "remarks", "quality",
]

# Pflichtfelder laut Vorlage (collection date nur bei „in studio“)
XC_REQUIRED_COLUMNS = [
    "filename", "country", "location name", "elevation", "recording date",
    "time of day", "license", "recordist name", "type", "automatic recording",
    "genus", "species", "animal seen?", "recording method", "playback used?",
    "quality",
]

# Vorgegebene Werte (Blatt „predefined generic“)
XC_LICENSES = [
    "Creative Commons Attribution-NonCommercial-ShareAlike 4.0",
    "Creative Commons Attribution-NonCommercial-NoDerivs 4.0",
    "Creative Commons Attribution-ShareAlike 4.0",
    "Creative Commons Attribution-NonCommercial 4.0",
    "Creative Commons Attribution 4.0",
    "Creative Commons Public Domain Dedication 1.0",
]
XC_DEFAULT_LICENSE = XC_LICENSES[0]
XC_QUALITIES = ["A", "B", "C", "D", "E"]
# Automatische Aufnahmen werden leicht überschätzt (Kommentare zum Artikel),
# deshalb eher vorsichtig
XC_DEFAULT_QUALITY = "C"
XC_DEFAULT_DEVICE = "AudioMoth"

# Feste Angaben für Aufnahmen eines Recorders
XC_FIXED_VALUES = {
    "type": "single species",
    "automatic recording": "yes",
    "animal seen?": "no",
    "playback used?": "no",
    "recording method": "field recording",
}

# Vor- und Nachlauf um die Erkennung (s): xeno-canto bevorzugt längere
# Aufnahmen als die 3-s-Segmente von BirdNET
XC_DEFAULT_PADDING = 5.0

# Mehr Aufnahmen sollte der erste Batch nicht haben (Empfehlung xeno-canto)
XC_FIRST_BATCH_LIMIT = 100

# Unterordner für die Ausschnitte im Zielordner (das ZIP enthält sie ohne Ordner)
XC_AUDIO_FOLDER = "audio"

# Zeitzone der Uhrzeit in der CSV: (Anzeige, Abstand zu UTC in Stunden,
# EU-Sommerzeit). None = Uhrzeit wie in den Dateinamen.
XC_TIME_ZONES = [
    ("Mitteleuropa (MEZ/MESZ)", 1, True),
    ("Westeuropa (WEZ/WESZ)", 0, True),
    ("Osteuropa (OEZ/OESZ)", 2, True),
    ("UTC", 0, False),
    ("wie die Dateinamen", None, False),
]


# ------------------------------------------------------------
# Uhrzeit
# ------------------------------------------------------------

def _last_sunday(year, month):
    day = datetime(year, month + 1, 1) - timedelta(days=1) if month < 12 else datetime(year, 12, 31)
    return day - timedelta(days=(day.weekday() + 1) % 7)


def eu_summer_time(utc):
    """Gilt zur Zeit utc (ohne Zeitzone, UTC) die EU-Sommerzeit?"""

    begin = _last_sunday(utc.year, 3).replace(hour=1)
    end = _last_sunday(utc.year, 10).replace(hour=1)
    return begin <= utc < end


def to_local_time(time, file_timezone, zone):
    """
    Uhrzeit aus dem Dateinamen (in file_timezone, z. B. „UTC“ oder „UTC+1“)
    in die Zeitzone zone aus XC_TIME_ZONES umrechnen. None, wenn die
    Zeitzone der Dateinamen nicht lesbar ist.
    """

    _label, hours, summer_time = zone

    if hours is None:
        return time

    offset = parse_utc_offset(file_timezone or DEFAULT_FILE_TIMEZONE)
    if offset is None:
        return None

    utc = time - offset
    local = utc + timedelta(hours=hours)

    if summer_time and eu_summer_time(utc):
        local += timedelta(hours=1)

    return local


# ------------------------------------------------------------
# Wissenschaftliche Namen
# ------------------------------------------------------------

def scientific_name_lookup(df):
    """
    Artname -> wissenschaftlicher Name (Schlüssel casefold): aus den Paaren
    in der CSV (BirdNET: „Common name“ / „Scientific name“) und aus
    artnamen_de.csv. Damit bekommt auch eine korrigierte Art (deutscher
    Name) ihren wissenschaftlichen Namen.
    """

    lookup = {}

    for scientific, german in german_names().items():
        lookup.setdefault(german.casefold(), " ".join(
            part.capitalize() if i == 0 else part for i, part in enumerate(scientific.split())
        ))

    pairs = df[["Common name", "Scientific name"]].dropna().astype(str).drop_duplicates()
    for common, scientific in pairs.itertuples(index=False):
        lookup[common.strip().casefold()] = " ".join(scientific.split())

    return lookup


def scientific_name(name, lookup):
    """Artname oder wissenschaftlicher Name -> (Gattung, Art, Unterart) oder None."""

    name = " ".join(str(name or "").split())
    parts = name.split()

    if reference_species(name) is None:
        name = lookup.get(name.casefold(), "")
        parts = name.split()

    if reference_species(name) is None:
        return None

    subspecies = parts[2] if len(parts) > 2 and parts[2].isalpha() and parts[2].islower() else ""
    return parts[0], parts[1], subspecies


# ------------------------------------------------------------
# Ausschnitte
# ------------------------------------------------------------

# Ein Ausschnitt für xeno-canto: eine Art, eine oder mehrere Erkennungen
XcItem = namedtuple(
    "XcItem",
    "source target start end name taxon rows confidence background",
)


def merge_intervals(intervals, padding):
    """
    [(Start, Ende, Zeile, Confidence), …] einer Art in einer Datei ->
    zusammengefasste Bereiche (Start, Ende, [Zeilen], beste Confidence):
    Erkennungen, deren Ausschnitte (± padding) sich berühren, ergeben
    einen gemeinsamen Ausschnitt – statt vieler fast gleicher Aufnahmen
    von einem rufenden Vogel.
    """

    merged = []

    for start, end, row, confidence in sorted(intervals, key=lambda item: item[0]):

        begin = max(0.0, start - padding)
        finish = end + padding

        if merged and begin <= merged[-1][1]:
            last = merged[-1]
            last[1] = max(last[1], finish)
            last[2].append(row)
            last[3] = max(last[3], confidence)
        else:
            merged.append([begin, finish, [row], confidence])

    return [tuple(item) for item in merged]


def build_xc_plan(
    dataframe, species, use_corrected=True, padding=XC_DEFAULT_PADDING,
    top_n=0, min_confidence=0.0, max_confidence=1.0,
):
    """
    Ausschnitte für einen xeno-canto-Batch: nur bestätigte Erkennungen der
    gewählten Arten, überlappende Erkennungen derselben Art in derselben
    Datei zu einem Ausschnitt zusammengefasst.

    Rückgabe: (Liste von XcItem, Artnamen ohne wissenschaftlichen Namen).
    Dateiname je Ausschnitt: Gattung_Art_Rang_Beginn.wav, Rang 01 = beste
    Confidence der Art.
    """

    mask, names = export_selection(
        dataframe, species, min_confidence, {STATUS_CONFIRMED}, use_corrected,
        max_confidence=max_confidence, top_n=top_n,
    )

    lookup = scientific_name_lookup(dataframe)
    unknown = set()
    groups = {}

    for row in dataframe.index[mask]:

        name = names.at[row]
        taxon = scientific_name(
            dataframe.at[row, "Scientific name"]
            if name == str(dataframe.at[row, "Common name"]) else name,
            lookup,
        )

        if taxon is None:
            unknown.add(name)
            continue

        start = float(dataframe.at[row, "Start (s)"]) if not pd.isna(dataframe.at[row, "Start (s)"]) else 0.0
        end = dataframe.at[row, "End (s)"]
        end = float(end) if not pd.isna(end) else start + 3.0
        confidence = dataframe.at[row, "Confidence"]
        confidence = float(confidence) if not pd.isna(confidence) else 0.0

        key = (dataframe.at[row, "File"], taxon)
        groups.setdefault(key, (name, []))[1].append((start, end, row, confidence))

    excerpts = []

    for (source, taxon), (name, intervals) in groups.items():
        for begin, finish, rows, confidence in merge_intervals(intervals, padding):
            # Bei AudioMoth-Namen auf volle Sekunden (Uhrzeit im Namen stimmt)
            if extract_audiomoth_datetime(source) is not None:
                begin = float(math.floor(begin))
            excerpts.append((source, taxon, name, begin, finish, rows, confidence))

    # Je Art nach Confidence, die beste zuerst
    excerpts.sort(key=lambda e: (" ".join(e[1][:2]).casefold(), -e[6], e[0], e[3]))

    background = background_species(dataframe, use_corrected, lookup)
    items = []
    used_names = set()
    ranks = {}

    for source, taxon, name, begin, finish, rows, confidence in excerpts:

        binomial = f"{taxon[0]} {taxon[1]}"
        rank = ranks[binomial] = ranks.get(binomial, 0) + 1
        counter = 1
        target = excerpt_file_name(binomial, rank, source, begin)

        while target.lower() in used_names:
            counter += 1
            target = excerpt_file_name(binomial, rank, source, begin, counter)

        used_names.add(target.lower())

        others = sorted({
            other for start, end, other in background.get(source, ())
            if start < finish and end > begin and other != binomial
        })

        items.append(XcItem(
            source, target, begin, finish, name, taxon, rows, confidence, others,
        ))

    return items, sorted(unknown, key=german_sort_key)


def background_species(dataframe, use_corrected, lookup):
    """
    Bestätigte Erkennungen aller Arten je Datei:
    {Datei: [(Start, Ende, „Gattung Art“), …]} – für die Hintergrundarten.
    """

    names, status = effective_detections(dataframe, use_corrected)
    confirmed = (status == STATUS_CONFIRMED) & (dataframe["File"].astype(str) != "")
    result = {}

    for row in dataframe.index[confirmed]:

        name = names.at[row]
        taxon = scientific_name(
            dataframe.at[row, "Scientific name"]
            if name == str(dataframe.at[row, "Common name"]) else name,
            lookup,
        )
        start = dataframe.at[row, "Start (s)"]

        if taxon is None or pd.isna(start):
            continue

        end = dataframe.at[row, "End (s)"]
        end = float(end) if not pd.isna(end) else float(start) + 3.0
        result.setdefault(dataframe.at[row, "File"], []).append(
            (float(start), end, f"{taxon[0]} {taxon[1]}")
        )

    return result


# ------------------------------------------------------------
# Tabelle nach der Vorlage
# ------------------------------------------------------------

def default_metadata():
    return {
        "recordist": "",
        "license": XC_DEFAULT_LICENSE,
        "device": XC_DEFAULT_DEVICE,
        "microphone": "",
        "quality": XC_DEFAULT_QUALITY,
        "time_zone": XC_TIME_ZONES[0][0],
        "confidence_remark": True,
    }


def time_zone_by_label(label):
    return next((z for z in XC_TIME_ZONES if z[0] == label), XC_TIME_ZONES[0])


def de_count(count, singular, plural):
    return f"{count} {singular if count == 1 else plural}"


def build_xc_table(dataframe, items, locations, metadata):
    """
    Zeilen der xeno-canto-Vorlage für die Ausschnitte.

    locations: {Recorder: {"lat", "lon", "timezone", "country", "place",
    "elevation"}}, metadata: siehe default_metadata().
    Rückgabe: (DataFrame mit XC_COLUMNS, Liste der Probleme als Text).
    Fehlende Pflichtangaben bleiben leer und stehen in den Problemen – die
    Tabelle lässt sich dann noch in einer Tabellenkalkulation ergänzen.
    """

    zone = time_zone_by_label(metadata.get("time_zone"))
    rows = []
    problems = []
    no_location = set()
    missing_details = {}
    no_time = 0

    for item in items:

        first = item.rows[0]
        recorder = (
            str(dataframe.at[first, RECORDER_COLUMN])
            if RECORDER_COLUMN in dataframe.columns else ""
        )
        location = locations.get(recorder) if locations else None

        if location is None:
            no_location.add(recorder)
            location = {}

        for key, label in (("country", "Land"), ("place", "Ortsname"), ("elevation", "Höhe")):
            if location and location.get(key) in (None, ""):
                missing_details.setdefault(label, set()).add(recorder)

        file_start = extract_audiomoth_datetime(item.source)
        date_text, time_text = "", "??:??"

        if file_start is not None:
            local = to_local_time(
                file_start + timedelta(seconds=item.start),
                location.get("timezone", DEFAULT_FILE_TIMEZONE),
                zone,
            )
            if local is not None:
                date_text, time_text = f"{local:%Y-%m-%d}", f"{local:%H:%M}"

        if not date_text:
            no_time += 1

        remarks = []
        if metadata.get("confidence_remark", True):
            count = len(item.rows)
            remarks.append(
                f"Automatic recording, identified with BirdNET "
                f"(confidence {item.confidence:.2f}"
                + (f", {count} detections" if count > 1 else "")
                + "), verified by listening and spectrogram."
            )
        notes = [
            str(dataframe.at[r, NOTE_COLUMN]).strip()
            for r in item.rows
            if NOTE_COLUMN in dataframe.columns
            and not pd.isna(dataframe.at[r, NOTE_COLUMN])
            and str(dataframe.at[r, NOTE_COLUMN]).strip()
        ]
        remarks.extend(dict.fromkeys(notes))

        elevation = location.get("elevation")

        row = dict.fromkeys(XC_COLUMNS, "")
        row.update(XC_FIXED_VALUES)
        row.update({
            "filename": item.target,
            "latitude": f"{location['lat']:.5f}" if "lat" in location else "",
            "longitude": f"{location['lon']:.5f}" if "lon" in location else "",
            "country": location.get("country", ""),
            "location name": location.get("place", ""),
            "elevation": "" if elevation is None else str(elevation),
            "recording date": date_text,
            "time of day": time_text,
            "license": metadata.get("license", XC_DEFAULT_LICENSE),
            "recordist name": metadata.get("recordist", "").strip(),
            "recording device": metadata.get("device", "").strip(),
            "microphone": metadata.get("microphone", "").strip(),
            "genus": item.taxon[0],
            "species": item.taxon[1],
            "subspecies": item.taxon[2],
            "background species": ",".join(item.background),
            "remarks": " ".join(remarks),
            "quality": metadata.get("quality", XC_DEFAULT_QUALITY),
        })
        rows.append(row)

    table = pd.DataFrame(rows, columns=XC_COLUMNS)

    if not metadata.get("recordist", "").strip():
        problems.append("Aufnehmer (recordist name) fehlt.")

    if no_location:
        names = ", ".join(sorted(r or "(ohne Ordner)" for r in no_location))
        problems.append(
            f"Kein Standort für {names} – Koordinaten, Land, Ort und Höhe "
            "über „Standort …“ eintragen."
        )

    for label, recorders in missing_details.items():
        names = ", ".join(sorted(r or "(ohne Ordner)" for r in recorders))
        problems.append(f"{label} fehlt im Standort von {names}.")

    if no_time:
        problems.append(
            de_count(no_time, "Aufnahme", "Aufnahmen")
            + " ohne Datum und Uhrzeit (kein AudioMoth-Dateiname)."
        )

    if len(items) > XC_FIRST_BATCH_LIMIT:
        problems.append(
            f"{len(items)} Aufnahmen – für den ersten Batch empfiehlt xeno-canto "
            f"höchstens etwa {XC_FIRST_BATCH_LIMIT}."
        )

    return table, problems


def write_xc_csv(table, path):
    """CSV wie der Export der Vorlage: UTF-8, Komma, ohne Index."""

    temporary = path + ".tmp"
    table.to_csv(temporary, index=False, encoding="utf-8", lineterminator="\n")
    os.replace(temporary, path)


def xc_batch_file_stem(now=None):
    return f"xeno-canto_batch_{(now or datetime.now()):%Y%m%d_%H%M%S}"


# ------------------------------------------------------------
# Artnamen bei xeno-canto nachschlagen
# ------------------------------------------------------------

def xc_recording_count(api_key, genus, epithet, get=None, api_url=XENO_CANTO_API_URL):
    """
    Anzahl der Aufnahmen einer Art bei xeno-canto. 0 heißt meist: Der Name
    folgt nicht der Taxonomie von xeno-canto (z. B. andere Gattung).
    """

    url = api_url + "?" + urllib.parse.urlencode(
        {"query": f"gen:{genus} sp:{epithet}", "key": api_key, "per_page": 50, "page": 1}
    )
    status, body = (get or http_get)(url)

    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReferenceLoadError(f"Unerwartete Antwort von xeno-canto (HTTP {status}).")

    message = api_error_message(data)
    if message or status >= 400:
        raise ReferenceLoadError(f"xeno-canto meldet: {message or f'HTTP {status}'}")

    try:
        return int(data.get("numRecordings") or 0)
    except (TypeError, ValueError):
        return len(data.get("recordings") or [])


def check_xc_species(api_key, taxa, get=None, progress=None):
    """
    {(Gattung, Art): Anzahl der Aufnahmen bei xeno-canto} für die Arten
    eines Batches. progress(i, Name) wird vor jeder Anfrage aufgerufen.
    """

    counts = {}

    for i, (genus, epithet) in enumerate(taxa):
        if progress:
            progress(i, f"{genus} {epithet}")
        counts[(genus, epithet)] = xc_recording_count(api_key, genus, epithet, get=get)

    return counts


# ------------------------------------------------------------
# Dialog: Angaben für den Batch
# ------------------------------------------------------------

class XcBatchDialog(QDialog):
    """
    Angaben, die für alle Aufnahmen gleich sind (Aufnehmer, Lizenz, Gerät,
    Qualität, Zeitzone), dazu eine Vorschau und die Liste der Probleme.
    """

    def __init__(
        self, dataframe, items, unknown, locations, metadata, parent=None,
        api_key=None, edit_api_key=None,
    ):
        super().__init__(parent)

        self.setWindowTitle("xeno-canto-Batch")
        self.resize(620, 640)

        self.dataframe = dataframe
        self.items = items
        self.unknown = unknown
        self.locations = locations
        self.api_key = api_key or (lambda: "")
        self.edit_api_key = edit_api_key
        self.species_counts = None   # Ergebnis der Prüfung bei xeno-canto

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Die bestätigten Erkennungen werden als Ausschnitte mit einer CSV nach "
            "der Batch-Vorlage von xeno-canto abgelegt, dazu ein ZIP der "
            "Ausschnitte.<br>Hochladen geht nicht selbst: CSV per Mail an "
            f"{XC_CONTACT_ADDRESS}, das ZIP über einen Dienst zum Teilen von "
            f'Dateien (siehe <a href="{XC_BATCH_ARTICLE_URL}">Artikel bei xeno-canto</a>).'
        )
        intro.setTextFormat(Qt.RichText)
        intro.setOpenExternalLinks(True)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        layout.addLayout(form)

        self.recordist_edit = QLineEdit(metadata.get("recordist", ""))
        self.recordist_edit.setPlaceholderText("Name wie bei xeno-canto")
        form.addRow("Aufnehmer:", self.recordist_edit)

        self.license_combo = QComboBox()
        self.license_combo.addItems(XC_LICENSES)
        self.license_combo.setCurrentText(metadata.get("license", XC_DEFAULT_LICENSE))
        form.addRow("Lizenz:", self.license_combo)

        self.device_edit = QLineEdit(metadata.get("device", XC_DEFAULT_DEVICE))
        form.addRow("Gerät:", self.device_edit)

        self.microphone_edit = QLineEdit(metadata.get("microphone", ""))
        self.microphone_edit.setPlaceholderText("optional")
        form.addRow("Mikrofon:", self.microphone_edit)

        self.quality_combo = QComboBox()
        self.quality_combo.addItems(XC_QUALITIES)
        self.quality_combo.setCurrentText(metadata.get("quality", XC_DEFAULT_QUALITY))
        self.quality_combo.setToolTip(
            "Gilt für alle Aufnahmen. In der CSV (Spalte „quality“) je Aufnahme\n"
            "änderbar, z. B. mit Werten aus dem Werkzeug „wSNR batch“\n"
            "(xeno-canto-Artikel 275)."
        )
        form.addRow("Qualität:", self.quality_combo)

        self.zone_combo = QComboBox()
        self.zone_combo.addItems([z[0] for z in XC_TIME_ZONES])
        self.zone_combo.setCurrentText(metadata.get("time_zone", XC_TIME_ZONES[0][0]))
        self.zone_combo.setToolTip(
            "xeno-canto erwartet die Ortszeit. Die Uhrzeit aus den Dateinamen\n"
            "wird mit der Zeitzone aus „Standort …“ umgerechnet."
        )
        form.addRow("Uhrzeit in:", self.zone_combo)

        self.confidence_checkbox = QCheckBox(
            "BirdNET-Confidence in die Bemerkung (englisch)"
        )
        self.confidence_checkbox.setChecked(bool(metadata.get("confidence_remark", True)))
        form.addRow("", self.confidence_checkbox)

        check_row = QHBoxLayout()
        self.check_button = QPushButton("Artnamen bei xeno-canto prüfen")
        self.check_button.setAutoDefault(False)
        self.check_button.setToolTip(
            "Fragt je Art die Zahl der Aufnahmen bei xeno-canto ab. Keine\n"
            "Aufnahme heißt meist: BirdNET nutzt einen anderen Namen als\n"
            "xeno-canto. Braucht den API-Schlüssel."
        )
        self.check_button.clicked.connect(self.check_species)
        check_row.addWidget(self.check_button)
        check_row.addStretch()
        layout.addLayout(check_row)

        self.report = QTextEdit()
        self.report.setReadOnly(True)
        layout.addWidget(self.report, 1)

        box = QDialogButtonBox()
        box.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        self.ok_button = box.addButton("Zielordner wählen …", QDialogButtonBox.AcceptRole)
        self.ok_button.setDefault(True)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.recordist_edit.textChanged.connect(self.update_report)
        self.zone_combo.currentTextChanged.connect(self.update_report)

        self.update_report()

    def metadata(self):
        return {
            "recordist": self.recordist_edit.text().strip(),
            "license": self.license_combo.currentText(),
            "device": self.device_edit.text().strip(),
            "microphone": self.microphone_edit.text().strip(),
            "quality": self.quality_combo.currentText(),
            "time_zone": self.zone_combo.currentText(),
            "confidence_remark": self.confidence_checkbox.isChecked(),
        }

    def taxa(self):
        return sorted({item.taxon[:2] for item in self.items})

    def problems(self):
        _table, problems = build_xc_table(
            self.dataframe, self.items, self.locations, self.metadata()
        )

        if self.unknown:
            problems.append(
                "Ohne wissenschaftlichen Namen, nicht exportiert: "
                + ", ".join(self.unknown)
            )

        if self.species_counts is not None:
            missing = [f"{g} {s}" for (g, s), n in self.species_counts.items() if n == 0]
            if missing:
                problems.append(
                    "Bei xeno-canto ohne Aufnahme (Name prüfen, z. B. andere "
                    "Gattung): " + ", ".join(missing)
                )

        return problems

    def update_report(self, *_args):

        counts = {}
        for item in self.items:
            binomial = f"{item.taxon[0]} {item.taxon[1]}"
            counts[binomial] = counts.get(binomial, 0) + 1

        detections = sum(len(item.rows) for item in self.items)
        lines = [
            f"<b>{de_count(len(self.items), 'Aufnahme', 'Aufnahmen')}</b> aus "
            f"{de_count(detections, 'bestätigten Erkennung', 'bestätigten Erkennungen')}:",
            "<br>".join(
                f"&nbsp;&nbsp;<i>{name}</i> ({count})" for name, count in sorted(counts.items())
            ),
        ]

        if self.species_counts is not None:
            lines.append(
                "Bei xeno-canto: " + ", ".join(
                    f"<i>{g} {s}</i> {n}" for (g, s), n in sorted(self.species_counts.items())
                )
            )

        problems = self.problems()

        if problems:
            lines.append("<b>Zu prüfen:</b>")
            lines.append("<br>".join(f"⚠ {p}" for p in problems))
            lines.append(
                "Fehlende Angaben bleiben in der CSV leer und lassen sich dort "
                "noch ergänzen."
            )
        else:
            lines.append("Alle Pflichtangaben sind vorhanden.")

        self.report.setHtml("<p>" + "</p><p>".join(lines) + "</p>")
        self.ok_button.setEnabled(bool(self.items))

    def check_species(self):

        if not self.api_key() and not (self.edit_api_key and self.edit_api_key()):
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.species_counts = check_xc_species(
                self.api_key(), self.taxa(),
                progress=lambda *_args: QApplication.processEvents(),
            )
        except ReferenceLoadError as e:
            self.species_counts = None
            self.report.append(f"<p>⚠ {e}</p>")
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.update_report()
