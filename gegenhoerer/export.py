# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Datensatz-Export: WAV-Dateien bzw. Ausschnitte kopieren, Export-CSV."""

import math
import os
import shutil
import wave
import zipfile
from datetime import timedelta

import numpy as np
import pandas as pd
from PyQt5.QtCore import QThread, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .constants import (
    CORRECTED_COLUMN,
    NOTE_COLUMN,
    RECORDER_COLUMN,
    REVIEW_COLUMN,
    REVIEW_DISPLAY,
    STATUS_CONFIRMED,
    STATUS_LABELS,
)
from .csv_import import extract_audiomoth_datetime
from .helpers import detection_times, german_sort_key, safe_folder_name
from .location import (
    SUN_AFTER_SUNSET_COLUMN,
    SUN_BEFORE_SUNRISE_COLUMN,
    SUN_COLUMN,
    location_file_path,
    write_location_file,
)
from .review import (
    DEFAULT_STATUSES,
    build_review_table,
    effective_detections,
    review_file_path,
    review_mask,
    write_review_file,
)
from .spectrogram import de_number
from .system import with_emoji
from .table import ConfidenceRangeWidget


# ============================================================
# Artenauswahl (Datensatz-Export)
# ============================================================

class SpeciesSelectionDialog(QDialog):

    def __init__(
        self,
        species,
        parent=None,
        title="Arten für Diagramm auswählen",
        prompt="Bitte wähle die Arten aus, die im Diagramm dargestellt werden:",
        ok_text="Diagramm erstellen",
        checked=None,
    ):
        super().__init__(parent)

        self.setWindowTitle(title)
        self.resize(420, 500)

        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(prompt))

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        for name in species:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            is_checked = checked is None or name in checked
            item.setCheckState(Qt.Checked if is_checked else Qt.Unchecked)
            self.list_widget.addItem(item)

        # Platz für zusätzliche Optionen in abgeleiteten Dialogen
        self.extra_layout = QVBoxLayout()
        layout.addLayout(self.extra_layout)

        select_all = QPushButton("Alle")
        select_none = QPushButton("Keine")
        cancel_button = QPushButton("Abbrechen")
        self.ok_button = QPushButton(ok_text)
        self.ok_button.setDefault(True)

        select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        select_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        cancel_button.clicked.connect(self.reject)
        self.ok_button.clicked.connect(self.accept)

        button_layout = QHBoxLayout()
        button_layout.addWidget(select_all)
        button_layout.addWidget(select_none)
        button_layout.addStretch()
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(self.ok_button)

        layout.addLayout(button_layout)

    def _items(self):
        return (self.list_widget.item(i) for i in range(self.list_widget.count()))

    def _set_all(self, state):
        for item in self._items():
            item.setCheckState(state)

    def selected_species(self):
        return [
            item.text()
            for item in self._items()
            if item.checkState() == Qt.Checked
        ]


# ============================================================
# Datensatz-Export (WAV-Dateien kopieren)
# ============================================================


def best_per_species(mask, names, confidence, top_n):
    """
    Von den Erkennungen in mask je Art nur die top_n mit der höchsten
    Confidence behalten (0 = alle). Bei gleicher Confidence gewinnt die
    frühere Zeile – wie beim Filter „🏆 je Art“ in der Tabelle.
    """

    if not top_n:
        return mask

    selected = pd.DataFrame({
        "name": names[mask],
        "confidence": confidence[mask].fillna(-np.inf),
    })
    selected = selected.sort_values("confidence", ascending=False, kind="stable")
    keep = selected.groupby("name", sort=False).head(int(top_n)).index

    return mask & mask.index.isin(keep)


def export_selection(
    dataframe, species, min_confidence, statuses=None, use_corrected=False,
    max_confidence=1.0, top_n=0,
):
    """
    Erkennungen für den Datensatz-Export – nach denselben Regeln wie das
    Diagramm (siehe effective_detections und review_mask).

    statuses: Prüfstatus, die exportiert werden (None = alle).
    top_n: nur die besten N Erkennungen je Art (0 = alle).
    Rückgabe: (Maske, Art je Erkennung).
    """

    names, status = effective_detections(dataframe, use_corrected)

    if statuses is None:
        statuses = set(STATUS_LABELS)

    mask = (
        names.isin(species)
        & review_mask(dataframe, status, statuses, min_confidence, max_confidence)
        & (dataframe["File"].astype(str) != "")
    )

    mask = best_per_species(mask, names, dataframe["Confidence"], top_n)

    return mask, names


def build_export_plan(
    dataframe, species, min_confidence, per_species_folders,
    statuses=None, use_corrected=False, max_confidence=1.0, top_n=0,
):
    """
    Ermittelt, welche Erkennungen exportiert werden und wohin jede
    WAV-Datei kopiert wird. Unterordner pro Art richten sich nach der Art,
    für die die Erkennung zählt (mit use_corrected also der korrigierten).

    Rückgabe:
        rows    – Index der exportierten Zeilen (im DataFrame)
        copies  – Liste von (Quelle, relativer Zielpfad)
        targets – Series: Zeilenindex -> relativer Zielpfad
    """

    mask, names = export_selection(
        dataframe, species, min_confidence, statuses, use_corrected,
        max_confidence=max_confidence, top_n=top_n,
    )

    subset = pd.DataFrame({
        "File": dataframe.loc[mask, "File"],
        "Common name": names[mask],
    })

    copies = []
    used_names = set()
    target_of = {}

    for source, name in subset.drop_duplicates().itertuples(index=False):

        folder = safe_folder_name(name) if per_species_folders else ""
        key = (source, folder)

        if key in target_of:
            continue

        # Gleichnamige Dateien aus unterschiedlichen Ordnern nicht überschreiben.
        # Präfix statt Suffix, damit die AudioMoth-Zeit am Namensende
        # erhalten bleibt (…_JJJJMMTT_HHMMSS.WAV).
        filename = os.path.basename(source)
        candidate = os.path.join(folder, filename)

        if candidate.lower() in used_names:
            parent = safe_folder_name(os.path.basename(os.path.dirname(source)))
            prefix = parent + "_"
            counter = 2
            candidate = os.path.join(folder, prefix + filename)

            while candidate.lower() in used_names:
                candidate = os.path.join(folder, f"{prefix}{counter}_{filename}")
                counter += 1

        used_names.add(candidate.lower())
        target_of[key] = candidate
        copies.append((source, candidate))

    targets = pd.Series(
        [
            target_of[(f, safe_folder_name(n) if per_species_folders else "")]
            for f, n in subset.itertuples(index=False)
        ],
        index=subset.index,
        dtype=object,
    )

    return subset.index, copies, targets


def excerpt_file_name(species, rank, source, start, counter=1):
    """
    Name eines Ausschnitts: Art, Rang innerhalb der Art (01 = höchste
    Confidence) und – bei AudioMoth-Dateien – die Uhrzeit des
    Ausschnittbeginns im AudioMoth-Format, z. B.
    „Waldkauz_01_20260227_013012.wav“. So stimmen Rufzeit und Sonnenbezug,
    wenn der Export wieder geöffnet wird. Sonst Originalname und Beginn:
    „Waldkauz_01_aufnahme_12.0s.wav“.
    """

    species = safe_folder_name(species).replace(" ", "_")
    prefix = f"{species}_{rank:02d}" + (f"_{counter}" if counter > 1 else "")
    file_start = extract_audiomoth_datetime(source)

    if file_start is not None:
        begin = file_start + timedelta(seconds=start)
        return f"{prefix}_{begin:%Y%m%d_%H%M%S}.wav"

    stem = safe_folder_name(os.path.splitext(os.path.basename(source))[0])
    return f"{prefix}_{stem}_{start:.1f}s.wav"


def build_excerpt_plan(
    dataframe, species, min_confidence, per_species_folders,
    statuses=None, use_corrected=False, top_n=0, padding=1.0, max_confidence=1.0,
):
    """
    Wie build_export_plan, aber je Erkennung ein eigener WAV-Ausschnitt
    (Erkennung ± padding Sekunden) statt der ganzen Aufnahme – z. B. als
    Referenzaufnahmen für eine Rufdatenbank.

    Rückgabe:
        rows    – Index der exportierten Zeilen
        copies  – Liste von (Quelle, relativer Zielpfad, Start, Ende)
        targets – Series: Zeilenindex -> relativer Zielpfad
        starts  – Series: Zeilenindex -> Beginn des Ausschnitts im Original (s)
    """

    mask, names = export_selection(
        dataframe, species, min_confidence, statuses, use_corrected,
        max_confidence=max_confidence, top_n=top_n,
    )

    subset = pd.DataFrame({
        "File": dataframe.loc[mask, "File"],
        "name": names[mask],
        "start": dataframe.loc[mask, "Start (s)"].fillna(0.0),
        "end": dataframe.loc[mask, "End (s)"],
        "confidence": dataframe.loc[mask, "Confidence"].fillna(-np.inf),
    })

    # Je Art nach Confidence, die beste zuerst (Rang im Dateinamen)
    subset["key"] = subset["name"].map(german_sort_key)
    subset = subset.sort_values(
        ["key", "confidence"], ascending=[True, False], kind="stable"
    )

    copies = []
    used_names = set()
    targets = {}
    starts = {}
    ranks = {}

    for row, item in subset.iterrows():

        rank = ranks[item["name"]] = ranks.get(item["name"], 0) + 1
        start = max(0.0, float(item["start"]) - padding)

        # Bei AudioMoth-Namen auf volle Sekunden, damit die Uhrzeit im
        # Namen des Ausschnitts genau stimmt
        if extract_audiomoth_datetime(item["File"]) is not None:
            start = float(math.floor(start))
        end = float(item["end"]) if not pd.isna(item["end"]) else float(item["start"]) + 3.0
        end += padding

        folder = safe_folder_name(item["name"]) if per_species_folders else ""
        counter = 1
        candidate = os.path.join(
            folder, excerpt_file_name(item["name"], rank, item["File"], start)
        )

        while candidate.lower() in used_names:
            counter += 1
            candidate = os.path.join(
                folder, excerpt_file_name(item["name"], rank, item["File"], start, counter)
            )

        used_names.add(candidate.lower())
        copies.append((item["File"], candidate, start, end))
        targets[row] = candidate
        starts[row] = start

    index = subset.index
    return (
        index,
        copies,
        pd.Series([targets[r] for r in index], index=index, dtype=object),
        pd.Series([starts[r] for r in index], index=index, dtype=float),
    )


def write_wav_excerpt(source, target, start, end):
    """
    Bereich start … end (Sekunden) einer PCM-WAV-Datei als neue WAV-Datei
    schreiben – Abtastrate, Bittiefe und Kanäle bleiben wie im Original.
    """

    with wave.open(source, "rb") as wav:

        rate = wav.getframerate()
        total = wav.getnframes()

        first = min(max(0, int(round(start * rate))), total)
        last = min(max(first, int(math.ceil(end * rate))), total)

        if last <= first:
            raise ValueError("Ausschnitt liegt hinter dem Dateiende")

        wav.setpos(first)
        data = wav.readframes(last - first)

        params = (wav.getnchannels(), wav.getsampwidth(), rate)

    temporary = target + ".tmp"

    with wave.open(temporary, "wb") as out:
        out.setnchannels(params[0])
        out.setsampwidth(params[1])
        out.setframerate(params[2])
        out.writeframes(data)

    os.replace(temporary, target)


def write_export_csv(
    raw_df, df, rows, targets, csv_path, locations=None, excerpt_starts=None,
):
    """
    CSV der exportierten Erkennungen schreiben, Dateipfade relativ zum
    Zielordner. Die Prüfungen dieser Erkennungen kommen in eine eigene
    Prüfdatei daneben, zugeordnet über die neuen Pfade – so bleiben sie
    erhalten, wenn der exportierte Datensatz im Gegenhörer geöffnet wird.

    Der Recorder steht als eigene Spalte in der CSV (die neuen Pfade haben
    keine Recorder-Ordner mehr); mit locations kommt eine Standortdatei
    für die exportierten Recorder dazu.

    Mit excerpt_starts (Ausschnitt-Export) zeigen Start/Ende auf den
    Ausschnitt; Originaldatei und -zeit, Rufzeit und Koordinaten kommen
    als eigene Spalten dazu (Angaben für eine Rufdatenbank).

    Rückgabe: Pfad der Prüfdatei oder None, wenn nichts geprüft war.
    """

    export_df = raw_df.loc[rows].copy()
    export_df["File"] = targets.loc[rows].values
    review_df = df.loc[rows]

    if excerpt_starts is not None:
        offset = excerpt_starts.loc[rows].to_numpy()
        review_df = review_df.copy()

        for column in ("Start (s)", "End (s)"):
            review_df[column] = (df.loc[rows, column].to_numpy() - offset).round(3)
            export_df[column] = review_df[column].values

        export_df["Originaldatei"] = df.loc[rows, "File"].values
        export_df["Original Start (s)"] = df.loc[rows, "Start (s)"].values
        export_df["Ausschnitt ab (s)"] = offset.round(3)

        if "File datetime" in df.columns:
            times = detection_times(df.loc[rows])
            export_df["Rufzeit"] = (
                times.dt.strftime("%Y-%m-%d %H:%M:%S").fillna("").values
            )

        for column in (CORRECTED_COLUMN, REVIEW_COLUMN, NOTE_COLUMN):
            export_df[column] = df.loc[rows, column].values

        if RECORDER_COLUMN in df.columns and locations:
            recorders = df.loc[rows, RECORDER_COLUMN]
            export_df["Breite"] = recorders.map(
                lambda r: locations.get(r, {}).get("lat", "")
            ).values
            export_df["Länge"] = recorders.map(
                lambda r: locations.get(r, {}).get("lon", "")
            ).values

    # Sonnenbezug (wenn ein Standort festgelegt ist): Text und Minuten
    if SUN_COLUMN in df.columns and (df.loc[rows, SUN_COLUMN] != "").any():
        export_df[SUN_COLUMN] = df.loc[rows, SUN_COLUMN].values
        for column in (SUN_AFTER_SUNSET_COLUMN, SUN_BEFORE_SUNRISE_COLUMN):
            export_df[column] = df.loc[rows, column].round().astype("Int64").values

    if RECORDER_COLUMN in df.columns and (df.loc[rows, RECORDER_COLUMN] != "").any():
        export_df[RECORDER_COLUMN] = df.loc[rows, RECORDER_COLUMN].values

        if locations:
            exported = set(df.loc[rows, RECORDER_COLUMN])
            write_location_file(
                location_file_path(csv_path),
                {r: v for r, v in locations.items() if r in exported},
            )

    export_df.to_csv(csv_path, index=False)

    table = build_review_table(review_df, list(targets.loc[rows]))

    if table.empty:
        return None

    review_path = review_file_path(csv_path)
    write_review_file(review_path, table)

    return review_path


class ExportDialog(SpeciesSelectionDialog):

    def __init__(
        self, dataframe, species, checked, parent=None,
        statuses=DEFAULT_STATUSES, use_corrected=True,
        top_n=0, excerpts=False, padding=1.0, xc_batch=False, xc_padding=5.0,
    ):
        super().__init__(
            species,
            parent,
            title="Datensatz exportieren",
            prompt="Arten auswählen, deren WAV-Dateien in einen neuen Ordner\n"
                   "kopiert werden (die Originale bleiben unverändert):",
            ok_text="Zielordner wählen …",
            checked=checked,
        )

        self.resize(460, 700)
        self.dataframe = dataframe

        # Prüfung – wie im Diagramm, Standard: alles außer „falsch“
        self.extra_layout.addWidget(QLabel("Prüfung:"))

        self.status_checkboxes = {}
        status_layout = QHBoxLayout()

        for status, label in STATUS_LABELS.items():
            checkbox = QCheckBox(REVIEW_DISPLAY.get(status, label))
            checkbox.setChecked(status in statuses)
            checkbox.toggled.connect(self.update_summary)
            self.status_checkboxes[status] = checkbox
            status_layout.addWidget(checkbox)

        status_layout.addStretch()
        self.extra_layout.addLayout(status_layout)

        self.corrected_checkbox = QCheckBox("Korrigierte Art übernehmen")
        self.corrected_checkbox.setToolTip(
            "Erkennungen mit korrigierter Art zählen für die korrigierte Art,\n"
            "„falsch“ mit korrigierter Art zählt dabei als bestätigt."
        )
        self.corrected_checkbox.setChecked(use_corrected)
        self.corrected_checkbox.toggled.connect(self.update_summary)
        self.extra_layout.addWidget(self.corrected_checkbox)

        confidence_layout = QHBoxLayout()

        self.confidence_range = ConfidenceRangeWidget(
            0.0, 1.0, tooltip="Gilt nicht für bestätigte Erkennungen.",
        )
        confidence_layout.addWidget(self.confidence_range)
        confidence_layout.addWidget(QLabel("(gilt nicht für bestätigte)"))
        confidence_layout.addStretch()
        self.extra_layout.addLayout(confidence_layout)

        # Nur die besten N je Art (wie „🏆 je Art“ in der Tabelle)
        top_layout = QHBoxLayout()
        top_layout.addWidget(QLabel(with_emoji("🏆", "Je Art:")))

        self.top_spin = QSpinBox()
        self.top_spin.setRange(0, 999)
        self.top_spin.setSpecialValueText("alle")
        self.top_spin.setValue(int(top_n or 0))
        self.top_spin.setToolTip(
            "Nur die Erkennungen mit der höchsten Confidence je Art exportieren\n"
            "(nach Prüfung und Mindest-Confidence) – z. B. die besten 3\n"
            "bestätigten Rufe je Art als Referenzen. 0 = alle."
        )
        self.top_spin.valueChanged.connect(self.update_summary)
        top_layout.addWidget(self.top_spin)
        top_layout.addWidget(QLabel("beste Erkennungen"))
        top_layout.addStretch()
        self.extra_layout.addLayout(top_layout)

        # Ausschnitte statt ganzer Aufnahmen
        excerpt_layout = QHBoxLayout()

        self.excerpt_checkbox = QCheckBox("Nur Ausschnitte als eigene WAVs, ±")
        self.excerpt_checkbox.setToolTip(
            "Je Erkennung eine kurze WAV-Datei (Erkennung plus Vor- und\n"
            "Nachlauf) statt der ganzen Aufnahme – etwa als Referenzrufe\n"
            "für eine Datenbank. Name: Art_Rang_Originaldatei_Beginn.wav,\n"
            "Rang 01 = höchste Confidence der Art. Die CSV nennt dazu\n"
            "Originaldatei, Rufzeit, Recorder und Koordinaten."
        )
        self.excerpt_checkbox.setChecked(bool(excerpts))
        self.excerpt_checkbox.toggled.connect(self.update_summary)
        excerpt_layout.addWidget(self.excerpt_checkbox)

        self.padding_spin = QDoubleSpinBox()
        self.padding_spin.setRange(0.0, 30.0)
        self.padding_spin.setSingleStep(0.5)
        self.padding_spin.setDecimals(1)
        self.padding_spin.setSuffix(" s")
        self.padding_spin.setValue(float(padding))
        self.padding_spin.setToolTip("Vor- und Nachlauf um die Erkennung")
        self.padding_spin.valueChanged.connect(self.update_summary)
        self.excerpt_checkbox.toggled.connect(self.padding_spin.setEnabled)
        self.padding_spin.setEnabled(bool(excerpts))
        excerpt_layout.addWidget(self.padding_spin)
        excerpt_layout.addStretch()
        self.extra_layout.addLayout(excerpt_layout)

        self.per_species_checkbox = QCheckBox("Unterordner pro Art anlegen")
        self.extra_layout.addWidget(self.per_species_checkbox)

        self.csv_checkbox = QCheckBox(
            "CSV der exportierten Erkennungen mit ablegen\n"
            "(lässt sich direkt wieder im Gegenhörer öffnen,\n"
            "die Prüfungen kommen in eine Prüfdatei daneben)"
        )
        self.csv_checkbox.setChecked(True)
        self.extra_layout.addWidget(self.csv_checkbox)

        # xeno-canto-Batch: nur bestätigte, Ausschnitte, CSV nach der Vorlage
        self.xc_checkbox = QCheckBox(
            "Als xeno-canto-Batch: nur bestätigte Erkennungen,\n"
            "Ausschnitte mit CSV nach der xeno-canto-Vorlage und ZIP"
        )
        self.xc_checkbox.setToolTip(
            "Überlappende Erkennungen derselben Art werden ein Ausschnitt.\n"
            "Land, Ortsname und Höhe kommen aus „Standort …“, Aufnehmer,\n"
            "Lizenz und Qualität werden im nächsten Schritt abgefragt."
        )
        self.extra_layout.addWidget(self.xc_checkbox)
        # Vor- und Nachlauf getrennt merken: für xeno-canto eher länger
        self._paddings = {False: float(padding), True: float(xc_padding)}
        self._saved_statuses = None
        self.xc_checkbox.setChecked(bool(xc_batch))
        self.xc_checkbox.toggled.connect(self.xc_toggled)

        self.summary_label = QLabel()
        self.extra_layout.addWidget(self.summary_label)

        self.list_widget.itemChanged.connect(self.update_summary)
        self.confidence_range.rangeChanged.connect(self.update_summary)

        self.xc_toggled(self.xc_batch(), swap_padding=False)

    def xc_toggled(self, checked, swap_padding=True):
        """Im xeno-canto-Modus gelten feste Einstellungen (nur bestätigte, Ausschnitte)."""

        if swap_padding:
            self._paddings[not checked] = self.padding_spin.value()
        self.padding_spin.blockSignals(True)
        self.padding_spin.setValue(self._paddings[checked])
        self.padding_spin.blockSignals(False)

        # Prüfstatus: im xeno-canto-Modus nur „bestätigt“ anzeigen, die
        # eigene Auswahl danach wiederherstellen
        if checked and self._saved_statuses is None:
            self._saved_statuses = self.statuses()
        for status, checkbox in self.status_checkboxes.items():
            checkbox.blockSignals(True)
            if checked:
                checkbox.setChecked(status == STATUS_CONFIRMED)
            elif self._saved_statuses is not None:
                checkbox.setChecked(status in self._saved_statuses)
            checkbox.blockSignals(False)
            checkbox.setEnabled(not checked)
        if not checked:
            self._saved_statuses = None
        for checkbox in (self.excerpt_checkbox, self.per_species_checkbox, self.csv_checkbox):
            checkbox.setEnabled(not checked)
        self.padding_spin.setEnabled(checked or self.excerpt_checkbox.isChecked())
        self.ok_button.setText("Weiter …" if checked else "Zielordner wählen …")

        self.update_summary()

    def xc_batch(self):
        return self.xc_checkbox.isChecked()

    def xc_padding(self):
        return self.padding_spin.value() if self.xc_batch() else self._paddings[True]

    def min_confidence(self):
        return self.confidence_range.minimum()

    def max_confidence(self):
        return self.confidence_range.maximum()

    def top_n(self):
        return self.top_spin.value()

    def excerpts(self):
        return self.excerpt_checkbox.isChecked()

    def padding(self):
        """Vor- und Nachlauf des normalen Ausschnitt-Exports."""
        return self._paddings[False] if self.xc_batch() else self.padding_spin.value()

    def statuses(self):
        """Exportierte Prüfstatus (Auswahl im Dialog, ohne xeno-canto-Modus)."""
        if self._saved_statuses is not None:
            return set(self._saved_statuses)
        return {
            status for status, c in self.status_checkboxes.items() if c.isChecked()
        }

    def use_corrected(self):
        return self.corrected_checkbox.isChecked()

    def per_species_folders(self):
        return self.per_species_checkbox.isChecked()

    def write_csv(self):
        return self.csv_checkbox.isChecked()

    def update_summary(self, *_args):

        if not hasattr(self, "xc_checkbox"):
            return   # Aufruf beim Aufbau des Dialogs

        if self.xc_batch():
            self.update_xc_summary()
            return

        df = self.dataframe
        mask, _names = export_selection(
            df,
            self.selected_species(),
            self.min_confidence(),
            self.statuses(),
            self.use_corrected(),
            max_confidence=self.max_confidence(),
            top_n=self.top_n(),
        )

        subset = df.loc[mask, "File"]

        files = subset.unique()
        missing = sum(1 for f in files if not os.path.isfile(f))

        if self.excerpts():
            seconds = (
                (df.loc[mask, "End (s)"] - df.loc[mask, "Start (s)"]).fillna(3.0)
                + 2 * self.padding()
            ).sum()
            text = (
                f"{len(subset)} Ausschnitte aus {len(files)} Dateien "
                f"(zusammen etwa {de_number(seconds / 60, 1)} min)"
            )
        else:
            size = sum(os.path.getsize(f) for f in files if os.path.isfile(f))
            text = (
                f"{len(subset)} Erkennungen in {len(files)} Dateien "
                f"({format_size(size)})"
            )

        if missing:
            text += f"\n⚠ {missing} Dateien nicht gefunden"

        self.summary_label.setText(text)
        self.ok_button.setEnabled(len(files) > 0)

    def update_xc_summary(self):

        from .xc_batch import build_xc_plan   # xc_batch importiert dieses Modul

        items, unknown = build_xc_plan(
            self.dataframe, self.selected_species(), self.use_corrected(),
            self.padding_spin.value(), self.top_n(),
            self.min_confidence(), self.max_confidence(),
        )
        detections = sum(len(item.rows) for item in items)
        seconds = sum(item.end - item.start for item in items)
        files = {item.source for item in items}
        missing = sum(1 for f in files if not os.path.isfile(f))

        text = (
            f"{len(items)} Ausschnitte aus {detections} bestätigten Erkennungen "
            f"(zusammen etwa {de_number(seconds / 60, 1)} min)"
        )
        if unknown:
            text += "\n⚠ ohne wissenschaftlichen Namen: " + ", ".join(unknown)
        if missing:
            text += f"\n⚠ {missing} Dateien nicht gefunden"

        self.summary_label.setText(text)
        self.ok_button.setEnabled(bool(items))


def write_flat_zip(directory, filenames, zip_path):
    """
    Dateien aus directory ohne Ordner in ein ZIP packen (unkomprimiert –
    WAV-Rauschen lässt sich kaum verkleinern). Rückgabe: Anzahl gepackt.
    """

    temporary = zip_path + ".tmp"
    packed = 0

    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name in filenames:
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                archive.write(path, arcname=os.path.basename(name))
                packed += 1

    os.replace(temporary, zip_path)
    return packed


def format_size(num_bytes):

    size = float(num_bytes)

    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024

    return f"{size:.1f} TB"


class CopyWorker(QThread):
    """Kopiert die Dateien im Hintergrund, damit die Oberfläche reagiert."""

    progress = pyqtSignal(int, str)
    done = pyqtSignal(int, int, list)  # kopiert, übersprungen, Fehler

    def __init__(self, copies, target_directory, parent=None, zip_path=None):
        super().__init__(parent)

        self.copies = copies
        self.target_directory = target_directory
        # Mit zip_path kommen die geschriebenen Dateien danach in ein ZIP
        self.zip_path = zip_path
        self.zipped = 0
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):

        copied = 0
        skipped = 0
        errors = []

        for i, item in enumerate(self.copies):

            source, relative_target = item[:2]
            excerpt = item[2:] if len(item) == 4 else None

            if self._cancelled:
                break

            self.progress.emit(i, os.path.basename(source))
            target = os.path.join(self.target_directory, relative_target)

            try:

                if not os.path.isfile(source):
                    raise FileNotFoundError("Datei nicht gefunden")

                # Ausschnitt (Quelle, Ziel, Start, Ende): nur diesen Bereich
                if excerpt is not None:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    write_wav_excerpt(source, target, *excerpt)
                    copied += 1
                    continue

                # Bereits vorhandene, identische Datei nicht erneut kopieren
                if (
                    os.path.isfile(target)
                    and os.path.getsize(target) == os.path.getsize(source)
                ):
                    skipped += 1
                    continue

                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(source, target)
                copied += 1

            except Exception as e:
                errors.append(f"{source}: {e}")

        if self.zip_path and not self._cancelled:
            self.progress.emit(len(self.copies), "ZIP: " + os.path.basename(self.zip_path))
            try:
                self.zipped = write_flat_zip(
                    self.target_directory, [item[1] for item in self.copies], self.zip_path
                )
            except Exception as e:
                errors.append(f"{self.zip_path}: {e}")

        self.progress.emit(len(self.copies), "")
        self.done.emit(copied, skipped, errors)
