"""Artenübersicht und Plausibilität (Artenliste): Berechnung."""

import re

import numpy as np
import pandas as pd

from .constants import (
    CORRECTED_COLUMN,
    REVIEW_COLORS,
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
        confirmed = int(counts[STATUS_CONFIRMED])
        uncertain = int(counts[STATUS_UNCERTAIN])
        unreviewed = int(counts[STATUS_NONE])
        rejected = int(counts[STATUS_REJECTED])

        if confirmed:
            evidence = EVIDENCE_VERIFIED
        elif uncertain:
            evidence = EVIDENCE_UNCERTAIN
        elif unreviewed:
            evidence = EVIDENCE_UNVERIFIED
        else:
            evidence = EVIDENCE_REJECTED

        if hide_rejected and evidence == EVIDENCE_REJECTED:
            continue

        scientific_name = scientific_names.get(name, "")

        implausible = (
            allowed is not None
            and scientific_name != ""
            and not is_non_species(scientific_name)
            and species_key(scientific_name) not in allowed
        )

        if name in stats.index:
            row = stats.loc[name]
            count, nights = int(row["count"]), int(row["nights"])
            first, last, confidence = row["first"], row["last"], row["confidence"]
        else:
            count, nights, first, last, confidence = 0, 0, pd.NaT, pd.NaT, np.nan

        rows.append({
            "Art": name,
            "Wissenschaftlicher Name": scientific_name,
            "Nachweis": evidence,
            "Erkennungen": count,
            "bestätigt": confirmed,
            "unsicher": uncertain,
            "ungeprüft": unreviewed,
            "falsch": rejected,
            "Nächte": nights,
            "Erster Nachweis": first,
            "Letzter Nachweis": last,
            "Max. Confidence": confidence,
            "Gerät/Standort": devices.get(name, ""),
            "Hinweis": IMPLAUSIBLE_TEXT if implausible else "",
        })

    summary = pd.DataFrame(rows, columns=SUMMARY_COLUMNS)

    return summary.sort_values(
        "Art", key=lambda column: column.map(german_sort_key)
    ).reset_index(drop=True)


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


def read_species_list(path):
    """
    Artenliste lesen -> Menge von species_key.

    Unterstützt: eine Art pro Zeile, BirdNET-Artenlisten
    ("Strix aluco_Waldkauz") und CSV-/Tabellendateien mit dem
    wissenschaftlichen Namen in der ersten Spalte (z. B. artnamen_de.csv).
    Kopfzeilen, Kommentare (#), BirdNET-Klassen ohne Tierart (Human vocal …)
    und Zeilen ohne wissenschaftlichen Namen werden übersprungen.
    """

    keys = set()

    with open(path, encoding="utf-8-sig", errors="replace") as f:

        for line in f:

            line = line.strip()

            if not line or line.startswith("#"):
                continue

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
                continue

            keys.add(species_key(name))

    return keys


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
