# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Tests der Funktionen ohne Oberfläche: Zuordnung, Prüfdatei, Export, Spektrogramm."""

import glob
import os
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from conftest import REPO, TESTDATA, patch_everywhere

WALDKAUZ_WAV = os.path.join(
    TESTDATA, "MOTTE1", "20260227", "24E1440163FA459B_20260227_190100.WAV"
)


# ------------------------------------------------------------
# AudioMoth-Dateinamen und WAV-Zuordnung
# ------------------------------------------------------------

def test_audiomoth_datetime(bp):
    assert bp.extract_audiomoth_datetime(
        "/x/24E1440163FA459B_20260302_052900.WAV"
    ) == datetime(2026, 3, 2, 5, 29, 0)
    assert bp.extract_audiomoth_datetime("aufnahme.wav") is None


def test_wav_index_prefers_matching_folders(bp, tmp_path):
    name = "24E1440163FA459B_20260227_190100.WAV"

    for folder in ("MOTTE1/20260227", "MOTTE2/20260227", "anderes/20260227"):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        (directory / name).write_bytes(b"")

    index = bp.build_wav_index(str(tmp_path))
    found = bp.find_in_wav_index(f"/Users/x/Eulen/MOTTE2/20260227/{name}", index)

    assert found == str(tmp_path / "MOTTE2" / "20260227" / name)
    assert bp.find_in_wav_index("/x/gibt_es_nicht.WAV", index) is None


def test_wav_index_finds_all_testdata(bp):
    index = bp.build_wav_index(TESTDATA)
    assert sum(len(paths) for paths in index.values()) == len(
        glob.glob(os.path.join(TESTDATA, "*", "*", "*.WAV"))
    )


def test_recorder_name(bp):
    assert bp.recorder_name("/a/Eulen/MOTTE1/20260227/x.WAV") == "MOTTE1"
    assert bp.recorder_name("x.WAV") == ""


def test_audiomoth_timezone(bp):
    assert bp.audiomoth_timezone(WALDKAUZ_WAV) == "UTC+1"


# ------------------------------------------------------------
# Prüfdatei
# ------------------------------------------------------------

def detections(bp, rows):
    """Kleine Tabelle wie nach prepare_dataframe (Prüfspalten als Text)."""

    df = pd.DataFrame(rows, columns=[
        "Start (s)", "End (s)", "Scientific name", "Common name", "Confidence",
        bp.REVIEW_COLUMN, bp.CORRECTED_COLUMN, bp.NOTE_COLUMN, "File",
    ])
    df["File datetime"] = ""
    return df


@pytest.fixture
def sample(bp):
    return detections(bp, [
        (27.0, 30.0, "Strix aluco", "Waldkauz", 0.56, "falsch", "Waldohreule", "", "/a/MOTTE1/x1.WAV"),
        (12.0, 15.0, "Strix aluco", "Waldkauz", 0.10, "bestätigt", "", "leise", "/a/MOTTE1/x1.WAV"),
        (3.0, 6.0, "Strix aluco", "Waldkauz", 0.40, "", "", "", "/a/MOTTE1/x2.WAV"),
        (6.0, 9.0, "Turdus merula", "Amsel", 0.50, "", "", "", "/a/MOTTE1/x2.WAV"),
        (9.0, 12.0, "Engine", "Motor", 0.90, "falsch", "", "", "/a/MOTTE2/x3.WAV"),
    ])


def test_review_file_roundtrip(bp, sample, tmp_path):
    keys = bp.review_keys_from_dataframe(sample)
    unmatched = pd.DataFrame(
        [["/alt.WAV", "1.0", "4.0", "Bubo bubo", "Uhu", "0.5", "falsch", "", ""]],
        columns=bp.REVIEW_FILE_COLUMNS,
    )

    path = str(tmp_path / "x.pruefung.csv")
    bp.write_review_file(path, bp.build_review_table(sample, [k[0] for k in keys], unmatched))

    review = bp.read_review_file(path)
    assert len(review) == 3 + 1   # drei geprüfte/kommentierte Zeilen + eine ohne Treffer

    fresh = sample.copy()
    for column in bp.REVIEW_COLUMNS:
        fresh[column] = ""

    matched, rest = bp.apply_reviews(fresh, keys, review)

    assert matched == 3
    assert rest["File"].tolist() == ["/alt.WAV"]
    assert fresh[bp.REVIEW_COLUMNS].equals(sample[bp.REVIEW_COLUMNS])


# ------------------------------------------------------------
# Auswahl nach Prüfung (Diagramm und Export)
# ------------------------------------------------------------

def test_effective_detections(bp, sample):
    species, status = bp.effective_detections(sample, use_corrected=True)
    assert species.tolist() == ["Waldohreule", "Waldkauz", "Waldkauz", "Amsel", "Motor"]
    assert status.tolist() == ["bestätigt", "bestätigt", "", "", "falsch"]

    species, status = bp.effective_detections(sample, use_corrected=False)
    assert species.tolist()[0] == "Waldkauz"
    assert status.tolist()[0] == "falsch"


def test_review_mask_keeps_confirmed_below_min_confidence(bp, sample):
    _species, status = bp.effective_detections(sample, use_corrected=False)
    mask = bp.review_mask(sample, status, bp.DEFAULT_STATUSES, 0.3)

    # falsch raus, bestätigt trotz 0,10 drin, ungeprüft ab 0,3 drin
    assert mask.tolist() == [False, True, True, True, False]


def test_review_mask_confidence_range(bp, sample):
    _species, status = bp.effective_detections(sample, use_corrected=False)
    mask = bp.review_mask(sample, status, bp.DEFAULT_STATUSES, 0.3, 0.45)

    # nur ungeprüft 0,40 im Bereich; Amsel 0,50 darüber; bestätigt bleibt drin
    assert mask.tolist() == [False, True, True, False, False]

    # Grenzen eingeschlossen
    mask = bp.review_mask(sample, status, bp.DEFAULT_STATUSES, 0.4, 0.5)
    assert mask.tolist() == [False, True, True, True, False]


def test_export_plan_max_confidence(bp, sample):
    rows, _copies, _targets = bp.build_export_plan(
        sample, ["Waldkauz", "Amsel"], 0.0, False,
        statuses=bp.DEFAULT_STATUSES, max_confidence=0.45,
    )
    assert list(rows) == [1, 2]


def chart_data(rows):
    """Diagrammdaten wie aus chart_detections: (Art, Rufzeit)."""
    return pd.DataFrame({
        "species": [name for name, _ in rows],
        "time": pd.to_datetime([time for _, time in rows]),
    })


def test_chart_species_sort_and_min_count(bp):
    data = chart_data([
        ("Amsel", "2026-03-01 06:30"), ("Amsel", "2026-03-02 06:10"),
        ("Amsel", "2026-03-02 06:40"),
        ("Waldkauz", "2026-03-01 22:00"), ("Waldkauz", "2026-03-02 02:00"),
        ("Äskulapnatter", "2026-03-01 23:00"),
    ])

    species, counts = bp.chart_species(data)
    assert species == ["Amsel", "Äskulapnatter", "Waldkauz"]   # Ä wie A
    assert counts["Amsel"] == 3

    assert bp.chart_species(data, "count")[0] == ["Amsel", "Waldkauz", "Äskulapnatter"]

    # mittlere Rufzeit in der Nacht: 23:00, 00:00 (22 und 2 Uhr), 06:30
    assert bp.chart_species(data, "time")[0] == ["Äskulapnatter", "Waldkauz", "Amsel"]

    species, _counts = bp.chart_species(data, "alpha", min_count=2)
    assert species == ["Amsel", "Waldkauz"]


def test_hour_matrix_counts_per_night_hour(bp):
    data = chart_data([
        ("Waldkauz", "2026-03-01 22:10"), ("Waldkauz", "2026-03-02 22:50"),
        ("Waldkauz", "2026-03-02 01:05"), ("Amsel", "2026-03-02 06:30"),
    ])

    table = bp.hour_matrix(data, ["Waldkauz", "Amsel"])

    # Spalten lückenlos von 22 Uhr bis 6 Uhr (22 … 30 als Stunden der Nacht)
    assert list(table.columns) == list(range(22, 31))
    assert list(table.index) == ["Waldkauz", "Amsel"]
    assert table.at["Waldkauz", 22] == 2
    assert table.at["Waldkauz", 25] == 1
    assert table.at["Amsel", 30] == 1
    assert table.to_numpy().sum() == 4


def test_night_matrix_best_status(bp):
    data = chart_data([
        ("Waldkauz", "2026-03-01 22:10"), ("Waldkauz", "2026-03-02 03:00"),
        ("Waldkauz", "2026-03-02 23:00"), ("Amsel", "2026-03-03 06:30"),
    ])
    data["status"] = ["", "bestätigt", "unsicher", "falsch"]

    # Nacht vom 28.02. ohne gezeigte Art bleibt als leere Spalte stehen
    nights = pd.to_datetime(["2026-02-28", "2026-03-01", "2026-03-02"])
    counts, status = bp.night_matrix(data, ["Waldkauz", "Amsel"], nights)

    assert [n.strftime("%d.%m.") for n in counts.columns] == ["28.02.", "01.03.", "02.03."]
    assert counts.loc["Waldkauz"].tolist() == [0, 2, 1]
    assert counts.loc["Amsel"].tolist() == [0, 0, 1]
    assert status.loc["Waldkauz"].tolist()[1:] == ["bestätigt", "unsicher"]
    assert status.at["Amsel", counts.columns[2]] == "falsch"


def test_night_columns_gaps(bp):
    nights = pd.to_datetime([
        "2026-03-01", "2026-03-02", "2026-03-04", "2026-03-20", "2026-03-02",
    ])
    columns = bp.night_columns(nights, max_gap=3)

    # 03.03. fehlt (eine Spalte), 05.03.–19.03. fehlen (15 Nächte, eine Spalte)
    assert columns == [
        pd.Timestamp("2026-03-01"), pd.Timestamp("2026-03-02"),
        (pd.Timestamp("2026-03-03"), 1), pd.Timestamp("2026-03-04"),
        (pd.Timestamp("2026-03-05"), 15), pd.Timestamp("2026-03-20"),
    ]
    assert bp.night_column_label(columns[4]) == "05.03.–19.03."
    assert bp.night_columns([]) == []


def test_chart_settings_roundtrip(bp, tmp_path):
    from PyQt5.QtCore import QSettings

    qsettings = QSettings(str(tmp_path / "chart.ini"), QSettings.IniFormat)

    settings = bp.ChartSettings()
    settings.chart_type = "hours"
    settings.color_by = "confidence"
    settings.sort = "time"
    settings.min_count = 5
    settings.hide_ungrouped = True
    settings.save(qsettings)

    loaded = bp.ChartSettings.load(qsettings)
    assert (loaded.chart_type, loaded.color_by, loaded.sort, loaded.min_count) == (
        "hours", "confidence", "time", 5
    )
    assert loaded.hide_ungrouped is True

    # Unbekannte Werte fallen auf den Standard zurück
    qsettings.setValue("chart/chart_type", "torte")
    assert bp.ChartSettings.load(qsettings).chart_type == "timeline"


def test_export_plan_respects_review(bp, sample):
    rows, copies, targets = bp.build_export_plan(
        sample, ["Waldkauz"], 0.0, per_species_folders=True,
        statuses=bp.DEFAULT_STATUSES, use_corrected=False,
    )
    assert list(rows) == [1, 2]
    assert sorted(targets) == [os.path.join("Waldkauz", "x1.WAV"), os.path.join("Waldkauz", "x2.WAV")]

    # Korrigierte Art: zählt für die Waldohreule und landet in deren Ordner
    rows, copies, targets = bp.build_export_plan(
        sample, ["Waldohreule"], 0.0, per_species_folders=True,
        statuses=bp.DEFAULT_STATUSES, use_corrected=True,
    )
    assert list(rows) == [0]
    assert copies == [("/a/MOTTE1/x1.WAV", os.path.join("Waldohreule", "x1.WAV"))]

    # Ohne Prüfstatus-Auswahl wie bisher: alle Erkennungen der Art
    rows, _copies, _targets = bp.build_export_plan(sample, ["Waldkauz"], 0.0, False)
    assert list(rows) == [0, 1, 2]


def test_export_csv_keeps_reviews(bp, sample, tmp_path):
    rows, _copies, targets = bp.build_export_plan(
        sample, ["Waldkauz", "Waldohreule"], 0.0, per_species_folders=True,
        statuses=bp.DEFAULT_STATUSES, use_corrected=True,
    )

    csv_path = str(tmp_path / "export.csv")
    review_path = bp.write_export_csv(sample, sample, rows, targets, csv_path)

    assert review_path == bp.review_file_path(csv_path)

    exported = pd.read_csv(csv_path)
    assert exported["File"].tolist() == list(targets.loc[rows])

    # Beim Öffnen des Exports passen die Prüfungen über die neuen Pfade
    fresh = exported.copy()
    for column in bp.REVIEW_COLUMNS:
        fresh[column] = ""

    matched, unmatched = bp.apply_reviews(
        fresh, bp.review_keys_from_dataframe(exported), bp.read_review_file(review_path)
    )

    assert matched == 2   # „falsch“ mit Waldohreule und „bestätigt“ (ungeprüft: keine Zeile)
    assert unmatched.empty
    assert fresh[bp.REVIEW_COLUMN].tolist() == ["falsch", "bestätigt", ""]


def test_export_csv_without_reviews_writes_no_review_file(bp, sample, tmp_path):
    rows, _copies, targets = bp.build_export_plan(sample, ["Amsel"], 0.0, False)
    csv_path = str(tmp_path / "amsel.csv")

    assert bp.write_export_csv(sample, sample, rows, targets, csv_path) is None
    assert not os.path.exists(bp.review_file_path(csv_path))


def test_status_text_roundtrip(bp):
    text = bp.statuses_to_text(bp.DEFAULT_STATUSES)
    assert text == "bestätigt,unsicher,ungeprüft"
    assert bp.statuses_from_text(text) == set(bp.DEFAULT_STATUSES)
    assert bp.statuses_from_text("") is None


# ------------------------------------------------------------
# BTO Acoustic Pipeline
# ------------------------------------------------------------

def test_bto_segment_seconds(bp):
    assert bp.bto_segment_seconds([0.0, 3.0, 9.0]) == 3.0
    assert bp.bto_segment_seconds([0.0, 4.0, 8.0]) == 4.0
    assert bp.bto_segment_seconds([0.0, 12.0]) == bp.BTO_DEFAULT_SEGMENT_SECONDS


def test_bto_conversion(bp, examples):
    raw = pd.read_csv(glob.glob(str(examples / "BTO" / "*.csv"))[0])
    assert bp.is_bto_export(raw)

    df, segment, without_start, untranslated = bp.convert_bto_export(raw)

    assert segment == 4.0
    assert without_start == 0
    assert untranslated == []
    assert df["Common name"].tolist() == ["Schleiereule", "Schleiereule"]
    assert df["Start (s)"].tolist() == [40.0, 36.0]
    assert df["End (s)"].tolist() == [44.0, 40.0]


# ------------------------------------------------------------
# Spektrogramm
# ------------------------------------------------------------

def test_spectrogram_of_test_wav(bp):
    samples, rate, start = bp.read_wav_excerpt(WALDKAUZ_WAV, 26.0, 31.0)

    assert rate == 96000
    assert start == 26.0
    assert len(samples) == 5 * rate
    assert np.abs(samples).max() <= 1.0

    db, frame_step, freqs = bp.compute_spectrogram(samples, rate, 4000)

    assert freqs.max() <= 4000
    assert db.shape == (len(samples) // (bp.fft_size(rate) // 4) + 1, len(freqs))
    assert frame_step == bp.fft_size(rate) // 4 / rate


def test_subtract_noise_floor_reveals_quiet_call(bp):
    # Tiefe Frequenzen laut verrauscht (60 dB), darüber leise (20 dB);
    # ein Ruf liegt mit nur 6 dB über dem Rauschen im lauten Bereich.
    rng = np.random.default_rng(0)
    db = np.full((100, 20), 20.0)
    db[:, :10] = 60.0
    db += rng.normal(0, 0.5, db.shape)
    db[40:60, 5] += 6.0

    # Ohne Ausgleich ist der Ruf kaum vom Rauschen in seiner Umgebung zu
    # unterscheiden, mit Ausgleich ist er das Lauteste im Bild
    excess = bp.subtract_noise_floor(db)

    assert np.allclose(np.median(excess, axis=0), 0.0)
    assert np.unravel_index(np.argmax(excess), excess.shape)[1] == 5
    assert excess[40:60, 5].mean() > 5.0
    assert abs(excess[:, :10].mean()) < 1.0


# ------------------------------------------------------------
# Artenübersicht
# ------------------------------------------------------------

@pytest.fixture
def timed(sample):
    """sample mit Dateistart (wie aus AudioMoth-Dateinamen)."""

    df = sample.copy()
    df["File datetime"] = [
        "2026-02-27 19:01:00",   # x1: Waldkauz (falsch -> Waldohreule)
        "2026-02-27 19:01:00",   # x1: Waldkauz bestätigt, 19:01:12
        "2026-02-28 01:00:00",   # x2: Waldkauz ungeprüft, 01:00:03 – noch dieselbe Nacht
        "2026-02-28 01:00:00",   # x2: Amsel
        "2026-03-01 21:00:00",   # x3: Motor
    ]
    return df


def summary_row(summary, species):
    rows = summary[summary["Art"] == species]
    assert len(rows) == 1, species
    return rows.iloc[0]


def test_species_summary(bp, timed):
    allowed = {bp.species_key("Strix aluco"), bp.species_key("Turdus merula")}
    summary = bp.species_summary(timed, allowed=allowed)

    # Nicht-Vogel-Klassen (Motor) sind standardmäßig ausgeblendet
    assert summary["Art"].tolist() == ["Amsel", "Waldkauz", "Waldohreule"]

    waldkauz = summary_row(summary, "Waldkauz")
    assert waldkauz["Wissenschaftlicher Name"] == "Strix aluco"
    assert waldkauz["Nachweis"] == bp.EVIDENCE_VERIFIED
    assert (waldkauz["Erkennungen"], waldkauz["bestätigt"], waldkauz["ungeprüft"]) == (2, 1, 1)
    assert waldkauz["Nächte"] == 1
    assert waldkauz["Erster Nachweis"] == pd.Timestamp("2026-02-27 19:01:12")
    assert waldkauz["Letzter Nachweis"] == pd.Timestamp("2026-02-28 01:00:03")
    assert waldkauz["Max. Confidence"] == pytest.approx(0.40)
    assert waldkauz["Gerät/Standort"] == "MOTTE1"
    assert waldkauz["Hinweis"] == ""

    # „falsch“ mit korrigierter Art zählt als bestätigte Waldohreule;
    # der wissenschaftliche Name kommt aus artnamen_de.csv
    waldohreule = summary_row(summary, "Waldohreule")
    assert waldohreule["Wissenschaftlicher Name"] == "Asio otus"
    assert waldohreule["Nachweis"] == bp.EVIDENCE_VERIFIED
    assert waldohreule["Hinweis"] == bp.IMPLAUSIBLE_TEXT

    assert summary_row(summary, "Amsel")["Nachweis"] == bp.EVIDENCE_UNVERIFIED


def test_species_summary_options(bp, timed):
    # Ohne korrigierte Art: die falsche Erkennung bleibt beim Waldkauz
    summary = bp.species_summary(timed, use_corrected=False)
    waldkauz = summary_row(summary, "Waldkauz")
    assert (waldkauz["Erkennungen"], waldkauz["falsch"]) == (2, 1)
    assert "Waldohreule" not in summary["Art"].tolist()

    # Mindest-Confidence: bestätigte Erkennung (0,10) zählt trotzdem
    summary = bp.species_summary(timed, min_confidence=0.45)
    assert summary_row(summary, "Waldkauz")["Erkennungen"] == 1
    assert summary_row(summary, "Amsel")["Erkennungen"] == 1

    # Obergrenze: Amsel (0,50) fällt raus, bestätigter Waldkauz zählt weiter
    summary = bp.species_summary(timed, max_confidence=0.45)
    assert summary_row(summary, "Amsel")["Erkennungen"] == 0

    # Motor: nur „falsch“ -> verworfen, nie als unplausibel markiert
    summary = bp.species_summary(timed, hide_non_species=False, allowed=set())
    motor = summary_row(summary, "Motor")
    assert motor["Nachweis"] == bp.EVIDENCE_REJECTED
    assert motor["Erkennungen"] == 0
    assert pd.isna(motor["Erster Nachweis"])
    assert motor["Hinweis"] == ""

    summary = bp.species_summary(timed, hide_non_species=False, hide_rejected=True)
    assert "Motor" not in summary["Art"].tolist()

    # Ohne Artenliste kein Hinweis
    assert (bp.species_summary(timed)["Hinweis"] == "").all()


def test_summary_csv_for_excel(bp, timed, tmp_path):
    path = tmp_path / "arten.csv"
    bp.write_summary_csv(bp.species_summary(timed), str(path))

    text = path.read_text(encoding="utf-8-sig").splitlines()
    assert text[0].split(";") == bp.SUMMARY_COLUMNS

    waldkauz = next(line for line in text if line.startswith("Waldkauz;")).split(";")
    assert waldkauz[2] == "verifiziert"
    assert waldkauz[9:12] == ["27.02.2026 19:01", "28.02.2026 01:00", "0,40"]


# ------------------------------------------------------------
# Plausibilität (Artenliste)
# ------------------------------------------------------------

def test_read_species_list_formats(bp, tmp_path):
    birdnet = tmp_path / "birdnet.txt"
    birdnet.write_text(
        "Strix aluco_Waldkauz\nTurdus merula_Amsel\nEngine_Engine\nHuman vocal_Human vocal\n",
        encoding="utf-8",
    )
    plain = tmp_path / "eigene.txt"
    plain.write_text("# Eulen\nBubo bubo\n\n  Athene   noctua  \n", encoding="utf-8")
    table = tmp_path / "liste.csv"
    table.write_text(
        "Scientific name,Deutscher Name\nAsio otus,Waldohreule\nStart (s),End (s)\n",
        encoding="utf-8",
    )

    assert bp.read_species_list(str(birdnet)) == {"strix aluco", "turdus merula"}
    assert bp.read_species_list(str(plain)) == {"bubo bubo", "athene noctua"}
    assert bp.read_species_list(str(table)) == {"asio otus"}

    allowed, label, errors = bp.load_allowed_species(
        bp.PLAUSIBILITY_FILES, [str(birdnet), str(plain), str(tmp_path / "fehlt.txt")]
    )
    assert allowed == {"strix aluco", "turdus merula", "bubo bubo", "athene noctua"}
    assert label == "birdnet.txt, eigene.txt, fehlt.txt"
    assert len(errors) == 1 and errors[0].startswith("fehlt.txt")


def test_read_species_groups(bp, tmp_path):
    # Kommentare ohne „Gruppe:“ (Kopf einer BirdNET-Liste) sind keine Gruppen
    birdnet = tmp_path / "gruppen.txt"
    birdnet.write_text(
        "# Artenliste Raum München\nStrix aluco_Waldkauz\n"
        "# Gruppe: Gebäudebrüter\nPasser domesticus_Haussperling\nApus apus_Mauersegler\n"
        "# gruppe: Rote Liste\nPasser domesticus_Haussperling\n",
        encoding="utf-8",
    )
    assert bp.read_species_groups(str(birdnet)) == {
        "passer domesticus": ["Gebäudebrüter", "Rote Liste"],
        "apus apus": ["Gebäudebrüter"],
    }

    table = tmp_path / "gruppen.csv"
    table.write_text(
        "Wissenschaftlicher Name;Deutscher Name;Gruppe\n"
        "Passer domesticus;Haussperling;Gebäudebrüter | Rote Liste\n"
        "Turdus merula;Amsel;\n",
        encoding="utf-8",
    )
    assert bp.read_species_groups(str(table)) == {
        "passer domesticus": ["Gebäudebrüter", "Rote Liste"],
    }

    # Gruppen aus den Listen, sonst die Vogelgruppen aus artnamen_de.csv
    groups, label = bp.load_species_groups(bp.PLAUSIBILITY_FILES, [str(birdnet)])
    assert label == "gruppen.txt" and "apus apus" in groups
    groups, label = bp.load_species_groups(bp.PLAUSIBILITY_FILES, [str(tmp_path / "fehlt.txt")])
    assert groups["strix aluco"] == ["Eulen und Nachtschwalben"]
    assert label == bp.BUILTIN_GROUPS_LABEL
    assert bp.load_species_groups(bp.PLAUSIBILITY_OFF, [])[0]["turdus merula"] == ["Singvögel"]


def test_activity_minutes_and_groups(bp):
    data = pd.DataFrame({
        "species": ["Amsel", "Amsel", "Amsel", "Amsel", "Waldkauz", "Waldkauz", "Amsel"],
        "time": pd.to_datetime([
            "2026-03-01 06:30:05", "2026-03-01 06:30:40",   # eine Minute
            "2026-03-01 06:31:00", "2026-03-01 06:30:10",   # 06:30 an Recorder 2
            "2026-03-01 06:30:20", "2026-03-01 22:00:00",
            "2026-03-01 23:00:00",                          # falsch: zählt nicht
        ]),
        "status": [
            bp.STATUS_NONE, bp.STATUS_CONFIRMED, bp.STATUS_UNCERTAIN, bp.STATUS_NONE,
            bp.STATUS_UNCERTAIN, bp.STATUS_NONE, bp.STATUS_REJECTED,
        ],
        "file": ["/a/M1/x.WAV"] * 3 + ["C:\\b\\M2\\y.WAV"] + ["/a/M1/x.WAV"] * 3,
    })

    minutes = bp.activity_minutes(data)
    amsel = minutes[minutes["species"] == "Amsel"]
    assert len(amsel) == 3
    assert bp.status_minutes(amsel) == {
        bp.STATUS_CONFIRMED: 1, bp.STATUS_UNCERTAIN: 1, bp.STATUS_NONE: 1,
    }

    groups = {"turdus merula": ["Singvögel", "Gartenvögel"]}
    lookup = {"Amsel": "Turdus merula", "Waldkauz": "Strix aluco"}
    total, result = bp.group_activity(minutes, ["Amsel", "Waldkauz"], groups, lookup)

    # Amsel und Waldkauz in derselben Minute (M1, 06:30) zählen dort einmal
    assert sum(total.values()) == 4
    assert total[bp.STATUS_CONFIRMED] == 1
    assert [name for name, _counts, _members in result] == [
        "Gartenvögel", "Singvögel", bp.NO_GROUP,
    ]
    assert result[2][2][0][0] == "Waldkauz"
    assert sum(result[0][1].values()) == 3

    # Arten ohne Gruppe ausblenden: auch nicht in der Summe
    total, result = bp.group_activity(
        minutes, ["Amsel", "Waldkauz"], groups, lookup, hide_ungrouped=True
    )
    assert [name for name, _counts, _members in result] == ["Gartenvögel", "Singvögel"]
    assert sum(total.values()) == 3

    # sonst Reihenfolge der Artenliste
    _total, result = bp.group_activity(
        minutes, ["Amsel", "Waldkauz"], groups, lookup, by_minutes=False
    )
    assert [name for name, _counts, _members in result] == [
        "Singvögel", "Gartenvögel", bp.NO_GROUP,
    ]


def test_groups_only_list(bp, tmp_path):
    groups_only = tmp_path / "rote_liste.txt"
    groups_only.write_text(
        "# Nur Gruppen\n# Gruppe: RL 1\nGeronticus eremita_Waldrapp\n", encoding="utf-8"
    )
    local = tmp_path / "ort.txt"
    local.write_text("Strix aluco_Waldkauz\n", encoding="utf-8")

    # Gruppenlisten ändern die Plausibilität nicht
    assert bp.read_species_list(str(groups_only)) == set()
    allowed, _label, errors = bp.load_allowed_species(
        bp.PLAUSIBILITY_FILES, [str(local), str(groups_only)]
    )
    assert allowed == {"strix aluco"} and errors == []
    allowed, _label, errors = bp.load_allowed_species(
        bp.PLAUSIBILITY_FILES, [str(groups_only)]
    )
    assert allowed is None and errors == []

    groups, label = bp.load_species_groups(
        bp.PLAUSIBILITY_FILES, [str(local), str(groups_only)]
    )
    assert groups == {"geronticus eremita": ["RL 1"]}
    assert label == "rote_liste.txt"   # nur Dateien, die Gruppen liefern


def test_example_group_lists(bp):
    from conftest import EXAMPLES as folder
    gebaeude = bp.read_species_groups(os.path.join(folder, "Gruppe_Gebaeudebrueter.txt"))
    rote_liste = bp.read_species_groups(
        os.path.join(folder, "Gruppe_RoteListe_Bayern_Brutvoegel.txt")
    )
    assert gebaeude["apus apus"] == ["Gebäudebrüter, häufig"]
    assert rote_liste["passer domesticus"] == ["RL Bayern V – Vorwarnliste"]
    # BirdNET-Name neben dem Namen der Roten Liste
    assert "curruca nisoria" in rote_liste and "sylvia nisoria" in rote_liste

    deutschland = bp.read_species_groups(
        os.path.join(folder, "Gruppe_RoteListe_Deutschland_Brutvoegel.txt")
    )
    counts = {}
    for names in deutschland.values():
        for group in names:
            counts[group.split(" – ")[0]] = counts.get(group.split(" – ")[0], 0) + 1
    # je Kategorie mindestens so viele Namen wie Arten auf der DDA-Seite
    assert all(counts[f"RL Deutschland {code}"] >= n for code, n in
               (("0", 14), ("1", 33), ("2", 18), ("3", 24), ("V", 21), ("R", 23)))


def test_load_allowed_species_modes(bp, tmp_path):
    assert bp.load_allowed_species(bp.PLAUSIBILITY_OFF, [])[0] is None

    allowed, label, errors = bp.load_allowed_species(bp.PLAUSIBILITY_BUILTIN, [])
    assert "strix aluco" in allowed
    assert errors == []

    # Leere Liste schaltet die Prüfung ab, statt alles zu markieren
    empty = tmp_path / "leer.txt"
    empty.write_text("Start (s),End (s)\n", encoding="utf-8")
    allowed, _label, errors = bp.load_allowed_species(bp.PLAUSIBILITY_FILES, [str(empty)])
    assert allowed is None
    assert errors


def test_implausible_mask(bp):
    names = pd.Series(["Strix aluco", "Bubo virginianus", "Engine", "", None])

    assert bp.implausible_mask(names, {"strix aluco"}).tolist() == [False, True, False, False, False]
    assert not bp.implausible_mask(names, None).any()


def test_builtin_list_flags_exotic_species(bp, examples):
    raw = pd.read_csv(examples / "Card 1" / "Motte 1 BirdNET_CombinedTable.csv")
    flagged = set(raw.loc[
        bp.implausible_mask(raw["Scientific name"], bp.builtin_species_list()),
        "Scientific name",
    ])

    # Nordamerikanische und australische Arten: markiert
    assert {"Bubo virginianus", "Sitta canadensis", "Zoothera lunulata"} <= flagged
    # Heimische Arten und Nicht-Vogel-Klassen: nicht markiert
    assert not flagged & {"Strix aluco", "Turdus merula", "Bubo bubo", "Engine", "Siren"}


# ------------------------------------------------------------
# Standort, Sonnenauf- und -untergang
# ------------------------------------------------------------

def test_sun_times_london_midsummer(bp):
    from datetime import date

    # Greenwich, 21.6.2026: Aufgang 04:43, Untergang 21:21 BST (= UTC+1)
    sunrise, sunset = bp.sun_times_utc(date(2026, 6, 21), 51.4779, -0.0015)

    assert abs(sunrise - datetime(2026, 6, 21, 3, 43)).total_seconds() < 120
    assert abs(sunset - datetime(2026, 6, 21, 20, 21)).total_seconds() < 120


def test_sun_times_polar(bp):
    from datetime import date

    # Tromsø: Polarnacht im Dezember, Mitternachtssonne im Juni
    assert bp.sun_times_utc(date(2026, 12, 21), 69.65, 18.96) == (None, None)
    assert bp.sun_times_utc(date(2026, 6, 21), 69.65, 18.96) == (None, None)


@pytest.mark.parametrize("text, expected", [
    ("48.137, 11.575", (48.137, 11.575)),
    ("48.137,11.575", (48.137, 11.575)),
    ("48,137 11,575", (48.137, 11.575)),
    ("48,137; 11,575", (48.137, 11.575)),
    ("-33.9, 18.4", (-33.9, 18.4)),
    ("https://www.google.com/maps/@48.1372,11.5755,15z", (48.1372, 11.5755)),
    ("https://maps.google.com/?q=48.1,11.5", (48.1, 11.5)),
    ("https://www.openstreetmap.org/#map=15/48.137/11.575", (48.137, 11.575)),
    ("https://www.openstreetmap.org/?mlat=48.1&mlon=11.5#map=15/48/11", (48.1, 11.5)),
])
def test_parse_coordinates(bp, text, expected):
    assert bp.parse_coordinates(text) == pytest.approx(expected)


def test_parse_coordinates_dms_and_invalid(bp):
    lat, lon = bp.parse_coordinates("48°08'13\"N 11°34'30\"E")
    assert lat == pytest.approx(48.13694, abs=1e-4)
    assert lon == pytest.approx(11.575)

    for text in ("", "München", "95, 11", "48.1"):
        assert bp.parse_coordinates(text) is None


def test_utc_offset(bp):
    from datetime import timedelta

    assert bp.parse_utc_offset("UTC") == timedelta(0)
    assert bp.parse_utc_offset("UTC+1") == timedelta(hours=1)
    assert bp.parse_utc_offset("UTC-05:30") == -timedelta(hours=5, minutes=30)
    assert bp.parse_utc_offset("Sommerzeit") is None
    assert bp.format_utc_offset(timedelta(hours=5, minutes=30)) == "UTC+5:30"
    assert bp.format_utc_offset(-timedelta(hours=1)) == "UTC-1"


def test_sun_columns(bp):
    munich = {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"}
    times = pd.Series(pd.to_datetime([
        "2026-02-27 19:01:00",   # gut eine Stunde nach Sonnenuntergang
        "2026-02-28 05:30:00",   # vor Sonnenaufgang (gleiche Nacht)
        "2026-02-27 19:01:00",   # Recorder ohne Standort
        None,
    ]))
    sun = bp.sun_columns(times, ["M", "M", "X", "M"], {"M": munich})

    assert sun[bp.SUN_COLUMN].iloc[0].startswith("SU +1:")
    assert sun[bp.SUN_COLUMN].iloc[1].startswith("SA −1:")
    assert sun[bp.SUN_COLUMN].iloc[2] == ""
    assert sun[bp.SUN_COLUMN].iloc[3] == ""

    # Beide Werte beziehen sich auf dieselbe Nacht
    assert sun[bp.SUNSET_COLUMN].iloc[0] == sun[bp.SUNSET_COLUMN].iloc[1]
    assert 60 < sun[bp.SUN_AFTER_SUNSET_COLUMN].iloc[0] < 70
    assert 80 < sun[bp.SUN_BEFORE_SUNRISE_COLUMN].iloc[1] < 95
    assert np.isnan(sun[bp.SUN_AFTER_SUNSET_COLUMN].iloc[2])

    # Zeitzone der Dateinamen zählt: in UTC liegt derselbe Ruf eine Stunde später
    utc = bp.sun_columns(times[:1], ["M"], {"M": dict(munich, timezone="UTC")})
    assert utc[bp.SUN_AFTER_SUNSET_COLUMN].iloc[0] == pytest.approx(
        sun[bp.SUN_AFTER_SUNSET_COLUMN].iloc[0] + 60, abs=0.2
    )


def test_location_file_roundtrip(bp, tmp_path):
    path = str(tmp_path / "x.standorte.json")
    locations = {"MOTTE1": {"lat": 48.1, "lon": 11.5, "timezone": "UTC+1"}}

    bp.write_location_file(path, locations)
    assert bp.read_location_file(path) == locations

    # Ungültige Einträge werden übersprungen
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"A": {"lat": 200, "lon": 1}, "B": {"lat": 1}, "C": {"lat": 1, "lon": 2}}')
    assert bp.read_location_file(path) == {"C": {"lat": 1.0, "lon": 2.0, "timezone": "UTC"}}

    bp.write_location_file(path, {})
    assert not os.path.exists(path)


def test_map_projection_roundtrip(bp):
    for lat, lon, zoom in ((48.137, 11.575, 15), (-33.9, 18.4, 3), (0, 0, 2)):
        x, y = bp.world_pixel(lat, lon, zoom)
        assert bp.world_coordinates(x, y, zoom) == pytest.approx((lat, lon), abs=1e-9)


# ------------------------------------------------------------
# CSVs aus Excel (Windows/macOS): Semikolon, Windows-1252, Dezimalkomma
# ------------------------------------------------------------

EXCEL_ROWS = [
    ["Start (s)", "End (s)", "Scientific name", "Common name", "Confidence", "File"],
    ["27,0", "30,0", "Strix aluco", "Waldkauz", "0,5641", r"C:\Aufnahmen\MOTTE1\a.WAV"],
    ["3", "6", "Turdus merula", "Amsel", "0,9", r"C:\Aufnahmen\MOTTE1\b.WAV"],
    ["12,5", "15,5", "Cyanistes caeruleus", "Blaumeise, Männchen", "0,25", r"C:\Aufnahmen\Größe\c.WAV"],
]


def write_rows(path, rows, separator, encoding):
    def cell(value):
        return f'"{value}"' if separator in value else value

    text = "\r\n".join(separator.join(cell(v) for v in row) for row in rows) + "\r\n"
    path.write_bytes(text.encode(encoding))


@pytest.mark.parametrize("separator, encoding", [
    (";", "cp1252"),      # Excel unter Windows, deutsch
    (";", "utf-8-sig"),   # Excel „CSV UTF-8“
    ("\t", "utf-8"),
    (",", "utf-8"),
])
def test_excel_csv_variants(bp, tmp_path, separator, encoding):

    rows = EXCEL_ROWS
    if separator == ",":
        rows = [[v.replace(",", ".") if v[:1].isdigit() else v for v in row] for row in rows]

    path = tmp_path / "excel.csv"
    write_rows(path, rows, separator, encoding)

    df = bp.read_detection_csv(str(path))

    assert list(df.columns) == EXCEL_ROWS[0]
    assert df["Confidence"].tolist() == [0.5641, 0.9, 0.25]
    assert df["Start (s)"].tolist() == [27.0, 3.0, 12.5]
    assert df["Common name"].tolist() == ["Waldkauz", "Amsel", "Blaumeise, Männchen"]
    assert df["File"].iloc[2] == r"C:\Aufnahmen\Größe\c.WAV"


def test_excel_empty_columns_and_rows_are_dropped(bp, tmp_path):

    path = tmp_path / "excel.csv"
    rows = [row + [""] for row in EXCEL_ROWS] + [[""] * 7]
    write_rows(path, rows, ";", "cp1252")

    df = bp.read_detection_csv(str(path))

    assert list(df.columns) == EXCEL_ROWS[0]
    assert len(df) == 3


def test_text_with_commas_stays_text(bp):
    df = pd.DataFrame({"Notiz": ["1,5 m hoch", "2,0"], "Zahl": ["1,5", None]})
    df = bp.fix_decimal_commas(df)

    assert df["Notiz"].tolist() == ["1,5 m hoch", "2,0"]
    assert df["Zahl"].iloc[0] == 1.5 and pd.isna(df["Zahl"].iloc[1])


def test_birdnet_examples_read_unchanged(bp):
    path = glob.glob(os.path.join(os.path.dirname(TESTDATA), "examples", "Card 1", "*.csv"))[0]
    pd.testing.assert_frame_equal(bp.read_detection_csv(path), pd.read_csv(path))


def test_wav_index_skips_hidden_and_system_folders(bp, tmp_path):
    for folder in (".Trashes", "System Volume Information", "$RECYCLE.BIN", "MOTTE1"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.WAV").write_bytes(b"")

    index = bp.build_wav_index(str(tmp_path))

    assert index["a.wav"] == [str(tmp_path / "MOTTE1" / "a.WAV")]


def test_emoji_labels_without_emoji_font(bp, monkeypatch):
    monkeypatch.setattr(bp.system, "_emoji_font_available", False)
    assert bp.with_emoji("📍", "Standort …") == "Standort …"

    monkeypatch.setattr(bp.system, "_emoji_font_available", True)
    assert bp.with_emoji("📍", "Standort …") == "📍 Standort …"


# Umwandlung der xeno-canto-Referenzen in WAV
# ------------------------------------------------------------

def write_test_mp3(path, seconds=1.0, rate=44100):
    soundfile = pytest.importorskip("soundfile")
    if "MP3" not in soundfile.available_formats():
        pytest.skip("libsndfile ohne MP3-Unterstützung")
    t = np.arange(int(seconds * rate)) / rate
    # Absichtlich übersteuert: darf beim Umwandeln nicht umklappen.
    tone = 1.5 * np.sin(2 * np.pi * 440 * t)
    soundfile.write(str(path), np.clip(tone, -1, 1), rate, format="MP3")


def test_convert_mp3_to_wav_with_soundfile(bp, tmp_path, monkeypatch):
    import wave

    source = tmp_path / "XC1.mp3"
    target = tmp_path / "XC1.wav"
    write_test_mp3(source)
    # Kein externes Programm: muss allein über soundfile gehen.
    monkeypatch.setattr(bp.shutil, "which", lambda name: None)

    bp.convert_to_wav(str(source), str(target))

    with wave.open(str(target), "rb") as wav:
        assert wav.getsampwidth() == 2
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 44100
        assert wav.getnframes() > 0.9 * 44100
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)

    assert np.abs(samples.astype(np.int32)).max() > 20000


def test_convert_falls_back_to_program(bp, tmp_path, monkeypatch):
    source = tmp_path / "XC2.m4a"
    source.write_bytes(b"kein Audio")
    target = tmp_path / "XC2.wav"
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        target.write_bytes(b"RIFF")
        return bp.subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(bp.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "ffmpeg" else None)
    monkeypatch.setattr(bp.subprocess, "run", fake_run)

    bp.convert_to_wav(str(source), str(target))

    assert calls and calls[0][0] == "/usr/bin/ffmpeg"


def test_convert_without_any_decoder(bp, tmp_path, monkeypatch):
    source = tmp_path / "XC3.mp3"
    source.write_bytes(b"egal")
    patch_everywhere(monkeypatch, "soundfile", None)
    monkeypatch.setattr(bp.shutil, "which", lambda name: None)

    with pytest.raises(bp.ReferenceLoadError, match="soundfile"):
        bp.convert_to_wav(str(source), str(tmp_path / "XC3.wav"))


def test_export_best_per_species(bp, sample):
    # Je Art nur die beste: Waldkauz 0,56 (Zeile 0), Amsel, Motor
    mask, _names = bp.export_selection(sample, ["Waldkauz", "Amsel", "Motor"], 0.0, top_n=1)
    assert list(sample.index[mask]) == [0, 3, 4]

    # Nach Prüfung: ohne „falsch“ ist die beste Waldkauz-Erkennung 0,40 (Zeile 2)
    rows, _copies, _targets = bp.build_export_plan(
        sample, ["Waldkauz"], 0.0, False, bp.DEFAULT_STATUSES, False, top_n=1,
    )
    assert list(rows) == [2]


def test_excerpt_plan_and_csv(bp, sample, tmp_path):
    rows, copies, targets, starts = bp.build_excerpt_plan(
        sample, ["Waldkauz"], 0.0, True, bp.DEFAULT_STATUSES, False, top_n=2, padding=1.0,
    )

    # Beste zuerst: 0,40 (x2 ab 3 s), dann 0,10 (x1 ab 12 s, bestätigt)
    assert list(rows) == [2, 1]
    assert copies == [
        ("/a/MOTTE1/x2.WAV", os.path.join("Waldkauz", "Waldkauz_01_x2_2.0s.wav"), 2.0, 7.0),
        ("/a/MOTTE1/x1.WAV", os.path.join("Waldkauz", "Waldkauz_02_x1_11.0s.wav"), 11.0, 16.0),
    ]
    assert starts.tolist() == [2.0, 11.0]

    csv_path = str(tmp_path / "ref.csv")
    review_path = bp.write_export_csv(sample, sample, rows, targets, csv_path, excerpt_starts=starts)

    exported = pd.read_csv(csv_path)
    assert exported["Start (s)"].tolist() == [1.0, 1.0]
    assert exported["End (s)"].tolist() == [4.0, 4.0]
    assert exported["Original Start (s)"].tolist() == [3.0, 12.0]
    assert exported["Originaldatei"].tolist() == ["/a/MOTTE1/x2.WAV", "/a/MOTTE1/x1.WAV"]

    # Prüfung passt zum Ausschnitt
    fresh = exported.copy()
    for column in bp.REVIEW_COLUMNS:
        fresh[column] = ""
    matched, _unmatched = bp.apply_reviews(
        fresh, bp.review_keys_from_dataframe(exported), bp.read_review_file(review_path)
    )
    assert matched == 1
    assert fresh[bp.REVIEW_COLUMN].tolist() == ["", "bestätigt"]


def test_write_wav_excerpt(bp, tmp_path):
    import wave

    source = str(tmp_path / "src.wav")
    with wave.open(source, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(bytes(2 * 8000 * 10))

    target = str(tmp_path / "out.wav")
    bp.write_wav_excerpt(source, target, 2.0, 5.5)

    with wave.open(target, "rb") as wav:
        assert wav.getframerate() == 8000
        assert wav.getnframes() == int(3.5 * 8000)

    # Ende hinter dem Dateiende wird gekürzt
    bp.write_wav_excerpt(source, target, 9.0, 12.0)
    with wave.open(target, "rb") as wav:
        assert wav.getnframes() == 8000


def test_export_confidence_range_and_best_per_species(bp, sample):
    # Erst der Bereich (0,56 fällt heraus), dann die beste je Art: 0,40
    mask, _names = bp.export_selection(
        sample, ["Waldkauz"], 0.0, max_confidence=0.45, top_n=1,
    )
    assert list(sample.index[mask]) == [2]

    rows, _copies, _targets, _starts = bp.build_excerpt_plan(
        sample, ["Waldkauz"], 0.0, False, top_n=1, max_confidence=0.45,
    )
    assert list(rows) == [2]


# Filter nach Recorder, Nacht und Zeitfenster
# ------------------------------------------------------------

def filter_frame(bp):
    """Vier Erkennungen: zwei Recorder, zwei Nächte, Sonnenbezug teils bekannt."""

    return pd.DataFrame({
        "File datetime": pd.to_datetime([
            "2026-02-27 18:00", "2026-02-27 23:30", "2026-02-28 06:50", "2026-02-28 20:10",
        ]),
        "Start (s)": [0.0, 30.0, 0.0, 0.0],
        bp.RECORDER_COLUMN: ["MOTTE1", "MOTTE2", "MOTTE1", "MOTTE1"],
        bp.SUN_AFTER_SUNSET_COLUMN: [-20.0, 310.0, 1070.0, np.nan],
        bp.SUN_BEFORE_SUNRISE_COLUMN: [790.0, 460.0, 0.0, np.nan],
    })


def test_row_filter_recorder_and_night(bp):
    df = filter_frame(bp)

    assert bp.row_filter_mask(df) is None
    assert list(bp.row_filter_mask(df, recorder="MOTTE1")) == [True, False, True, True]

    # Nacht von 12 bis 12 Uhr: 06:50 am 28. gehört zur Nacht des 27.
    nights = bp.night_choices(df)
    assert nights == [(pd.Timestamp("2026-02-27"), 3), (pd.Timestamp("2026-02-28"), 1)]
    assert bp.night_label(nights[0][0]) == "Fr 27.02.2026"
    assert list(bp.row_filter_mask(df, night="2026-02-27")) == [True, True, True, False]
    assert list(bp.row_filter_mask(df, recorder="MOTTE1", night="2026-02-27")) == [
        True, False, True, False,
    ]

    assert bp.recorder_choices(df) == [("MOTTE1", 3), ("MOTTE2", 1)]


def test_time_filter_sun_and_clock(bp):
    df = filter_frame(bp)

    # Nacht: nach Untergang und vor Aufgang (Grenzen eingeschlossen)
    assert list(bp.time_mask(df, bp.TIME_FILTER_NIGHT)) == [False, True, True, False]

    # 30 min vor bis 2 h nach Sonnenuntergang
    assert list(bp.time_mask(df, bp.TIME_FILTER_SUNSET, -30, 120)) == [True, False, False, False]

    # um Sonnenaufgang: Minuten relativ, negativ = davor
    assert list(bp.time_mask(df, bp.TIME_FILTER_SUNRISE, -60, 30)) == [False, False, True, False]

    # Uhrzeit über Mitternacht: 20:00 bis 06:00 (Ende ausgeschlossen)
    clock = bp.time_mask(df, bp.TIME_FILTER_CLOCK, 20 * 60, 6 * 60)
    assert list(clock) == [False, True, False, True]
    assert list(bp.time_mask(df, bp.TIME_FILTER_CLOCK, 18 * 60, 19 * 60)) == [True, False, False, False]

    # Ohne Sonnenbezug (Standort fehlt) fällt die Erkennung heraus
    assert not bp.time_mask(df, bp.TIME_FILTER_NIGHT)[3]
    assert bp.has_sun_times(df)
    assert not bp.has_sun_times(df.assign(**{bp.SUN_AFTER_SUNSET_COLUMN: np.nan}))


# Fortschritt der Prüfung
# ------------------------------------------------------------

def test_review_progress_text(bp):
    statuses = [bp.STATUS_CONFIRMED, bp.STATUS_REJECTED, bp.STATUS_NONE, bp.STATUS_UNCERTAIN] * 500

    text, percent = bp.review_progress(statuses)
    assert percent == 75
    assert text.startswith("Geprüft: 1 500 von 2 000 (75 %)")
    assert "✔ 500" in text and "✘ 500" in text and "? 500" in text
    assert "angezeigt" not in text

    # Gefiltert: Stand der angezeigten, mit Art, wenn es nur eine ist
    text, _ = bp.review_progress(statuses, [bp.STATUS_CONFIRMED] * 7, "Waldkauz")
    assert text.endswith("· Waldkauz: 7 von 7 geprüft")

    text, _ = bp.review_progress(statuses, [bp.STATUS_NONE, bp.STATUS_CONFIRMED])
    assert text.endswith("· angezeigt: 1 von 2 geprüft")

    # 100 % erst, wenn wirklich alles geprüft ist
    assert bp.review_percent(1999, 2000) == 99
    assert bp.review_percent(2000, 2000) == 100
    assert bp.review_percent(0, 0) == 0


# Abhören: Filter und Begrenzer
# ------------------------------------------------------------

def test_bandpass_taps(bp):
    rate = 48000
    taps = bp.bandpass_taps(300, 4000, rate)
    response = np.abs(np.fft.rfft(taps, 1 << 16))
    freqs = np.fft.rfftfreq(1 << 16, 1 / rate)

    def gain(frequency):
        return response[np.argmin(np.abs(freqs - frequency))]

    assert len(taps) % 2 == 1
    assert gain(1000) == pytest.approx(1.0, abs=0.01)
    assert gain(50) < 0.01
    assert gain(8000) < 0.01

    # Nur Hochpass / nur Tiefpass; nichts zu filtern
    assert bp.bandpass_taps(300, 0, rate) is not None
    assert bp.bandpass_taps(0, 4000, rate) is not None
    assert bp.bandpass_taps(0, 0, rate) is None
    assert bp.bandpass_taps(0, 30000, rate) is None  # über der halben Abtastrate
    assert bp.bandpass_taps(5000, 4000, rate) is None


def test_soft_limit(bp):
    samples = np.array([0.1, -0.5, 0.8, 1.5, -3.0])
    limited = bp.soft_limit(samples)

    assert list(limited[:3]) == [0.1, -0.5, 0.8]
    assert 0.8 < limited[3] < 1.0
    assert -1.0 < limited[4] < limited[3] * -1 + 0.01
    assert np.all(np.abs(limited) <= 1.0)


def test_playback_effects_same_stream(bp):
    plain = bp.PlaybackEffects()

    assert not plain.active()
    assert bp.PlaybackEffects(gain_db=12).same_stream(plain)
    assert not bp.PlaybackEffects(speed=0.5).same_stream(plain)
    assert not bp.PlaybackEffects(low_hz=300).same_stream(plain)
    assert bp.PlaybackEffects(high_hz=4000).filter_active()


# ------------------------------------------------------------
# Störabstand dB(ISO/ITU), Qualitätsvorschlag A–E
# ------------------------------------------------------------

def test_wsnr_weighting_curves(bp):
    f = np.array([1000.0, 6300.0, 100.0])
    iso = bp.iso226_weighting_db(f)
    itu = bp.itu468_weighting_db(f)
    assert abs(iso[0]) < 0.1
    assert iso[2] < -8           # tiefe Töne hört man schwächer
    assert abs(itu[0]) < 0.1
    assert abs(itu[1] - 12.2) < 0.2


def test_wsnr_tone_in_noise(bp):
    rate = 48000
    rng = np.random.default_rng(1)
    t = np.arange(10 * rate) / rate
    noise = rng.normal(0, 1e-5, len(t))
    tone = np.where((t >= 4) & (t < 6), 0.5 * np.sin(2 * np.pi * 2000 * t), 0.0)

    loud = bp.weighted_snr(noise + tone, rate, (4, 6))
    quiet = bp.weighted_snr(noise + tone / 100, rate, (4, 6))

    # deutlich über dem Rauschen: 40 dB leiser -> 40 dB weniger
    assert abs((loud - quiet) - 40) < 1
    assert bp.quality_from_snr(loud) == "A"
    # Ohne Ton im Signalbereich: nur Rauschspitzen, deutlich schlechter
    assert bp.weighted_snr(noise + tone, rate, (0, 3)) < quiet


def test_wsnr_grades(bp):
    assert [bp.quality_from_snr(v) for v in (60, 50, 49.9, 35, 20, 5, 4.9, -8)] == [
        "A", "A", "B", "B", "C", "D", "E", "E",
    ]


def test_wsnr_errors(bp):
    with pytest.raises(bp.WeightedSnrError):
        bp.weighted_snr(np.zeros(48000), 48000)
    with pytest.raises(bp.WeightedSnrError):
        bp.weighted_snr(np.ones(100), 48000)
    with pytest.raises(bp.WeightedSnrError):
        bp.wav_weighted_snr("/gibt/es/nicht.wav")


@pytest.mark.skipif(not os.path.exists(WALDKAUZ_WAV), reason="testdata fehlt")
def test_wsnr_waldkauz_testdata(bp):
    snr = bp.wav_weighted_snr(WALDKAUZ_WAV, 27.0, 30.0)
    assert 15 < snr < 40
    assert bp.quality_from_snr(snr) == "C"


# ------------------------------------------------------------
# xeno-canto-Batch
# ------------------------------------------------------------

XC_FILE = "/a/MOTTE1/20260227/24E1440163FA459B_20260227_190100.WAV"
XC_SUMMER_FILE = "/a/MOTTE1/20260601/24E1440163FA459B_20260601_030000.WAV"


@pytest.fixture
def xc_sample(bp):
    df = detections(bp, [
        # Drei Waldkauz-Rufe hintereinander -> ein Ausschnitt, ein einzelner später
        (3.0, 6.0, "Strix aluco", "Waldkauz", 0.80, "bestätigt", "", "Männchen", XC_FILE),
        (6.0, 9.0, "Strix aluco", "Waldkauz", 0.95, "bestätigt", "", "", XC_FILE),
        (12.0, 15.0, "Strix aluco", "Waldkauz", 0.60, "bestätigt", "", "", XC_FILE),
        (45.0, 48.0, "Strix aluco", "Waldkauz", 0.70, "bestätigt", "", "", XC_FILE),
        # Ungeprüft -> nicht exportiert
        (30.0, 33.0, "Strix aluco", "Waldkauz", 0.99, "", "", "", XC_FILE),
        # Bestätigte Amsel im ersten Ausschnitt -> Hintergrundart
        (9.0, 12.0, "Turdus merula", "Amsel", 0.50, "bestätigt", "", "", XC_FILE),
        # Falsch mit korrigierter Art (deutscher Name) -> Asio otus
        (20.0, 23.0, "Strix aluco", "Waldkauz", 0.30, "falsch", "Waldohreule", "", XC_SUMMER_FILE),
        # BirdNET-Klasse ohne Art
        (1.0, 4.0, "Engine", "Motor", 0.90, "bestätigt", "", "", XC_FILE),
    ])
    df[bp.RECORDER_COLUMN] = "MOTTE1"
    return df


XC_LOCATIONS = {"MOTTE1": {
    "lat": 48.137, "lon": 11.575, "timezone": "UTC+1",
    "country": "Germany", "place": "Isarauen, Bayern", "elevation": 520,
}}


def test_location_details_roundtrip(bp, tmp_path):
    path = str(tmp_path / "x.standorte.json")
    bp.write_location_file(path, XC_LOCATIONS)
    assert bp.read_location_file(path) == XC_LOCATIONS

    assert bp.location_details({"country": " Germany ", "place": "", "elevation": "519,6 m"}) == {
        "country": "Germany", "elevation": 520,
    }
    assert bp.parse_elevation("hoch") is None


def test_place_lookup_responses(bp):
    data = {"address": {"village": "Plasmolen", "state": "Limburg", "country": "Netherlands"}}
    assert bp.parse_reverse_geocode(data) == ("Netherlands", "Plasmolen, Limburg")
    assert bp.parse_reverse_geocode({}) == ("", "")
    assert bp.parse_elevation_response({"elevation": [10.4]}) == 10
    assert bp.parse_elevation_response({"elevation": []}) is None

    calls = []

    def get(url, timeout=30, service=""):
        calls.append(service)
        if "nominatim" in url:
            return 200, b'{"address": {"town": "Freising", "state": "Bavaria", "country": "Germany"}}'
        return 200, b'{"elevation": [448.0]}'

    assert bp.fetch_place_details(48.4, 11.7, get=get) == {
        "country": "Germany", "place": "Freising, Bavaria", "elevation": 448,
    }
    assert calls == ["OpenStreetMap", "Open-Meteo"]


def test_merge_intervals(bp):
    merged = bp.merge_intervals(
        [(6.0, 9.0, "b", 0.9), (3.0, 6.0, "a", 0.8), (30.0, 33.0, "c", 0.5)], 2.0,
    )
    assert merged == [(1.0, 11.0, ["a", "b"], 0.9), (28.0, 35.0, ["c"], 0.5)]


def test_xc_plan(bp, xc_sample):
    items, unknown = bp.build_xc_plan(
        xc_sample, ["Waldkauz", "Waldohreule", "Amsel", "Motor"], padding=2.0,
    )

    assert unknown == ["Motor"]
    names = [(item.taxon[:2], item.target, item.start, item.end, list(item.rows)) for item in items]
    assert names == [
        (("Asio", "otus"), "Asio_otus_01_20260601_030018.wav", 18.0, 25.0, [6]),
        (("Strix", "aluco"), "Strix_aluco_01_20260227_190101.wav", 1.0, 17.0, [0, 1, 2]),
        (("Strix", "aluco"), "Strix_aluco_02_20260227_190143.wav", 43.0, 50.0, [3]),
        (("Turdus", "merula"), "Turdus_merula_01_20260227_190107.wav", 7.0, 14.0, [5]),
    ]
    assert items[1].confidence == 0.95
    assert items[1].background == ["Turdus merula"]
    assert items[3].background == ["Strix aluco"]
    assert items[2].background == []


def test_xc_table(bp, xc_sample):
    items, _unknown = bp.build_xc_plan(xc_sample, ["Waldkauz", "Waldohreule"], padding=2.0)
    metadata = dict(bp.default_metadata(), recordist="Erika Muster")

    table, problems = bp.build_xc_table(xc_sample, items, XC_LOCATIONS, metadata)

    assert list(table.columns) == bp.XC_COLUMNS
    assert problems == []

    owl, first, second = (table.iloc[i] for i in range(3))

    # Dateinamen in UTC+1, Ausgabe MEZ/MESZ: Winter gleich, Sommer +1 h
    assert (first["recording date"], first["time of day"]) == ("2026-02-27", "19:01")
    assert (owl["recording date"], owl["time of day"]) == ("2026-06-01", "04:00")

    assert first["filename"] == "Strix_aluco_01_20260227_190101.wav"
    assert (first["genus"], first["species"]) == ("Strix", "aluco")
    assert (first["latitude"], first["longitude"]) == ("48.13700", "11.57500")
    assert (first["country"], first["location name"], first["elevation"]) == (
        "Germany", "Isarauen, Bayern", "520",
    )
    assert first["automatic recording"] == "yes"
    assert first["animal seen?"] == "no"
    assert first["recording method"] == "field recording"
    assert first["quality"] == bp.XC_DEFAULT_QUALITY
    assert first["recordist name"] == "Erika Muster"
    assert first["background species"] == "Turdus merula"
    assert "confidence 0.95, 3 detections" in first["remarks"]
    assert first["remarks"].endswith("Männchen")
    assert "detections" not in second["remarks"]

    # Pflichtfelder: alle ausgefüllt
    for column in bp.XC_REQUIRED_COLUMNS:
        assert (table[column] != "").all(), column

    # Ohne Aufnehmer und Höhe, ohne Bemerkung, Uhrzeit wie Dateinamen
    no_elevation = {"MOTTE1": {k: v for k, v in XC_LOCATIONS["MOTTE1"].items() if k != "elevation"}}
    table, problems = bp.build_xc_table(
        xc_sample, items, no_elevation,
        dict(bp.default_metadata(), confidence_remark=False, time_zone="wie die Dateinamen"),
    )
    assert problems == [
        "Aufnehmer (recordist name) fehlt.",
        "Höhe fehlt im Standort von MOTTE1.",
    ]
    assert table.iloc[0]["time of day"] == "03:00"
    assert table.iloc[1]["remarks"] == "Männchen"

    _table, problems = bp.build_xc_table(xc_sample, items, {}, metadata)
    assert problems[0].startswith("Kein Standort für MOTTE1")


def test_xc_csv_and_zip(bp, tmp_path):
    table = pd.DataFrame([dict.fromkeys(bp.XC_COLUMNS, "x")], columns=bp.XC_COLUMNS)
    path = str(tmp_path / "batch.csv")
    bp.write_xc_csv(table, path)

    with open(path, encoding="utf-8") as f:
        assert f.readline().strip() == ",".join(bp.XC_COLUMNS)

    import zipfile

    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "a.wav").write_bytes(b"RIFF")
    zip_path = str(tmp_path / "batch.zip")
    assert bp.write_flat_zip(str(tmp_path), ["audio/a.wav", "audio/fehlt.wav"], zip_path) == 1
    assert zipfile.ZipFile(zip_path).namelist() == ["a.wav"]


def test_xc_species_check(bp):
    queries = []

    def get(url):
        queries.append(url)
        if "Asio" in url:
            return 200, b'{"numRecordings": "0", "recordings": []}'
        return 200, b'{"numRecordings": "1234", "recordings": []}'

    counts = bp.check_xc_species("KEY", [("Asio", "otus"), ("Strix", "aluco")], get=get)
    assert counts == {("Asio", "otus"): 0, ("Strix", "aluco"): 1234}
    assert "gen%3AAsio+sp%3Aotus" in queries[0]

    with pytest.raises(bp.ReferenceLoadError):
        bp.xc_recording_count(
            "KEY", "Strix", "aluco",
            get=lambda url: (401, b'{"error": "invalid key", "message": "invalid key"}'),
        )


# Raven-Selection-Table (BirdNET-Analyzer)
# ------------------------------------------------------------

def test_raven_combined_table_matches_birdnet_csv(bp):
    folder = os.path.join(os.path.dirname(TESTDATA), "examples", "Card 1")
    table = os.path.join(folder, "BirdNET_SelectionTable.txt")
    raw = bp.read_detection_csv(table)

    assert bp.is_raven_table(raw)
    assert not bp.is_bto_export(raw)

    nearby = bp.scientific_names_nearby(folder, exclude=[table])
    df, unmapped = bp.convert_raven_table(raw, table, nearby)
    combined = pd.read_csv(os.path.join(folder, "Motte 1 BirdNET_CombinedTable.csv"))

    # Mit der BirdNET-CSV daneben: dieselben Erkennungen
    columns = ["Start (s)", "End (s)", "Scientific name", "Common name", "Confidence"]
    assert unmapped == []
    pd.testing.assert_frame_equal(df[columns], combined[columns])
    assert list(df["File"].map(os.path.basename)) == list(combined["File"].map(os.path.basename))

    # Raven-Spalten bleiben, „Common Name“ nicht doppelt
    assert "Low Freq (Hz)" in df.columns and "Species Code" in df.columns
    assert "Common Name" not in df.columns

    # Ohne sie: deutsche Namen aus artnamen_de.csv, Geräusche über das Kürzel
    df, unmapped = bp.convert_raven_table(raw, table)
    waldkauz = df[df["Common name"] == "Waldkauz"]
    assert set(waldkauz["Scientific name"]) == {"Strix aluco"}
    assert set(df.loc[df["Common name"] == "Motor", "Scientific name"]) == {"Engine"}
    assert "Rotbrustkleiber" in unmapped
    assert set(df.loc[df["Common name"] == "Rotbrustkleiber", "Scientific name"]) == {"Rotbrustkleiber"}


def test_raven_table_per_file_with_views(bp):
    raw = pd.DataFrame({
        "Selection": [1, 1, 2],
        "View": ["Spectrogram 1", "Waveform 1", "Spectrogram 1"],
        "Channel": [1, 1, 1],
        "Begin Time (s)": [6.0, 6.0, 12.0],
        "End Time (s)": [9.0, 9.0, 15.0],
        "Low Freq (Hz)": [0, 0, 0],
        "High Freq (Hz)": [15000, 15000, 15000],
        "Common Name": ["Tawny Owl", "Tawny Owl", "Siren"],
        "Species Code": ["tawowl1", "tawowl1", "siren1"],
        "Confidence": [0.8, 0.8, 0.4],
    })

    table = "/irgendwo/20260227_190100.BirdNET.selection.table.txt"
    df, unmapped = bp.convert_raven_table(raw, table, {"Tawny Owl": "Strix aluco"})

    # Je Auswahl eine Zeile; Begin Time ist die Stelle in der Aufnahme
    assert list(df["Start (s)"]) == [6.0, 12.0]
    assert list(df["End (s)"]) == [9.0, 15.0]
    assert list(df["Scientific name"]) == ["Strix aluco", "Siren"]
    assert unmapped == []

    # Aufnahme aus dem Namen der Tabelle
    assert set(df["File"]) == {"20260227_190100.wav"}
    assert bp.raven_audio_name("x/abc.selection.table.txt") == "abc.wav"


def test_recording_periods_and_day_start(bp):
    from gegenhoerer import recordings

    # Nachtaufnahme 19:00–07:30 in Minutendateien, zwei Nächte
    starts = []
    for evening in ("2026-03-01", "2026-03-02"):
        first = pd.Timestamp(evening + " 19:00")
        starts += list(pd.date_range(first, first + pd.Timedelta("12h29min"), freq="1min"))

    periods = recordings.recording_periods(starts)
    assert len(periods) == 2
    assert periods.at[0, "end"] == pd.Timestamp("2026-03-02 07:30")
    assert recordings.day_start_hour(periods) == 13
    assert bp.period_words(13) == ("Nacht", "Nächte")

    gaps = recordings.gaps_between(
        periods, pd.Timestamp("2026-03-01 18:00"), pd.Timestamp("2026-03-03 08:00")
    )
    assert gaps[1] == (pd.Timestamp("2026-03-02 07:30"), pd.Timestamp("2026-03-02 19:00"))

    # Tagaufnahme 05–21 Uhr: Achse von 1 bis 1 Uhr, Abschnitte heißen „Tag“
    day = pd.DataFrame({
        "start": [pd.Timestamp("2026-06-01 05:00")],
        "end": [pd.Timestamp("2026-06-01 21:00")],
    })
    assert recordings.day_start_hour(day) == 1
    assert bp.period_words(1) == ("Tag", "Tage")
    spans, recorded = bp.day_gaps(day, 1)
    assert spans == [(1, 5), (21, 25)] and recorded == (5, 21)

    # Rund um die Uhr: wie bisher 12 Uhr
    full = pd.DataFrame({
        "start": [pd.Timestamp("2026-06-01")], "end": [pd.Timestamp("2026-06-03")],
    })
    assert recordings.day_start_hour(full) == 12

    # Tagesaufnahme um 10 Uhr gehört zum Tag, nicht zur Nacht davor
    times = pd.Series(pd.to_datetime(["2026-06-01 10:00", "2026-06-01 23:30"]))
    assert bp.period_of(times, 1).dt.day.tolist() == [1, 1]
    assert bp.fold_to_night(times, 1).dt.hour.tolist() == [10, 23]


def test_call_image_keeps_call_and_drops_noise():
    """Overlay: Ruf bleibt (nach Pegel abgestuft), Rauschen und Klicks fallen weg."""

    from gegenhoerer.reference import call_image

    freqs = np.arange(0, 8000, 50.0)
    rng = np.random.default_rng(0)
    excess = rng.normal(0, 3, (300, len(freqs)))

    # Fallender Ton 5 -> 3 kHz über 60 Frames
    tone = np.linspace(5000, 3000, 60)
    for i, f in enumerate(tone):
        excess[50 + i] += 30 * np.exp(-((freqs - f) / 60) ** 2)

    # Einzelne Rauschspitze (zu klein für einen Ruf)
    excess[250, 40:42] += 30

    alpha = call_image(excess, freqs)

    assert alpha.min() >= 0 and alpha.max() <= 1

    # Außerhalb des Tons nichts
    rows, cols = np.nonzero(alpha)
    assert rows.min() >= 46 and rows.max() <= 114

    # Auf dem Ton kräftig, daneben schwächer
    for i in range(5, 55, 10):
        on = int(np.argmin(np.abs(freqs - tone[i])))
        assert alpha[50 + i, on] > 0.5
        assert alpha[50 + i, on] > alpha[50 + i, on + 4]


# ------------------------------------------------------------
# Demo-Projekt (demo/)
# ------------------------------------------------------------

def load_demo_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "erzeuge_demo", os.path.join(REPO, "demo", "erzeuge_demo.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_csv_matches_script(monkeypatch, tmp_path):
    # Die CSV im Repository ist die, die das Skript aus examples/ erzeugt
    demo = load_demo_script()
    monkeypatch.chdir(REPO)
    chosen, det = demo.build()
    monkeypatch.setattr(demo, "DEMO", str(tmp_path))
    demo.write_tables(chosen, det)

    for name in (demo.CSV_NAME, demo.SOLUTION_NAME, demo.LIST_NAME):
        with open(os.path.join(REPO, "demo", name), encoding="utf-8") as stored:
            assert stored.read() == (tmp_path / name).read_text(encoding="utf-8"), name


def test_demo_reveals_no_location(bp):
    demo = load_demo_script()
    folder = os.path.join(REPO, "demo")
    table = pd.read_csv(os.path.join(folder, demo.CSV_NAME))

    # nur relative Pfade unter Demo-Namen, keine Gerätekennung
    assert table["File"].str.match(r"^DEMO\d/\d{8}/DEMO\d_\d{8}_\d{6}\.WAV$").all()
    assert not table["Scientific name"].isin(demo.EXCLUDED).any()
    assert not glob.glob(os.path.join(folder, "*" + bp.LOCATION_FILE_SUFFIX))

    with open(os.path.join(folder, demo.LIST_NAME), encoding="utf-8") as handle:
        assert all(line.startswith("DEMO") for line in handle)

    # jede Gruppe der Auswahl ist vertreten, Erkennungen liegen im Ausschnitt
    wanted = {name for _how, species in demo.SELECTION.values() for name in species}
    assert wanted <= set(table["Scientific name"])
    assert (table["Start (s)"] >= 0).all()


def test_demo_selection_kinds():
    # gut = sicherste Erkennung der Art, schwach = unsicherste, im Rauschen =
    # BirdNET meldet im selben oder angrenzenden Abschnitt Lärm
    demo = load_demo_script()
    chosen, det = demo.build()

    def rows(group, name):
        return chosen[(chosen["Gruppe"] == group) & (chosen["Scientific name"] == name)]

    blackbird = det[det["Scientific name"] == "Turdus merula"]["Confidence"]
    assert rows("Gut zu hören: häufige Arten", "Turdus merula")["Confidence"].item() == blackbird.max()

    weak = rows("Schwierig: schwache Erkennungen", "Tyto alba")["Confidence"].item()
    assert weak < 0.31

    for _, row in chosen[chosen["Gruppe"] == "Schwierig: im Rauschen"].iterrows():
        clip = chosen[chosen["File"] == row["File"]]
        noise = clip[clip["Scientific name"].isin(demo.NOISE)]
        assert ((noise["Start (s)"] <= row["End (s)"]) & (noise["End (s)"] >= row["Start (s)"])).any()

    # keine Erkennung doppelt
    assert not chosen.duplicated(["key", "Start (s)", "Scientific name"]).any()


def test_demo_clip_from_original(tmp_path, monkeypatch):
    # Ausschnitt einer „Originalaufnahme“ (testdata/): 48 kHz, Länge und
    # Kommentar ohne Gerätekennung
    import wave
    from gegenhoerer.csv_import import read_wav_comment

    demo = load_demo_script()
    monkeypatch.chdir(REPO)
    chosen, det = demo.build()
    monkeypatch.setattr(demo, "DEMO", str(tmp_path))

    key = "MOTTE2/20260227/243B1F0264879A49_20260227_213800.WAV"
    rows = chosen[chosen["key"] == key]
    assert len(rows) == 2                      # Uhu und Virginiauhu, ein Ausschnitt
    assert demo.write_clips(rows, det, TESTDATA) == (1, 0)

    path = tmp_path / "DEMO2" / "20260227" / "DEMO2_20260227_213800.WAV"
    with wave.open(str(path), "rb") as wav:
        assert wav.getframerate() == 48000
        assert wav.getnframes() == 9 * 48000

    comment = read_wav_comment(str(path))
    assert comment == "Recorded at 21:38:00 27/02/2026 (UTC+1) by AudioMoth DEMO2."


def test_demo_solution_matches_detections(bp):
    # Jede Zeile der Musterlösung gehört zu einer Erkennung der Demo
    demo = load_demo_script()
    csv = os.path.join(REPO, "demo", demo.SOLUTION_NAME)
    table = pd.read_csv(csv)
    review = bp.read_review_file(bp.review_file_path(csv))

    keys = bp.review_keys_from_dataframe(table)
    assert set(bp.review_keys_from_dataframe(review)) <= set(keys)
    assert set(review[bp.REVIEW_COLUMN]) == {"bestätigt", "falsch", "unsicher"}

    # die Demo-CSV ist nur zum Teil geprüft: dieselben Bewertungen, aber
    # nicht alle, und von jedem Prüfstatus etwas
    partial = bp.read_review_file(bp.review_file_path(os.path.join(REPO, "demo", demo.CSV_NAME)))
    assert 0.3 * len(review) < len(partial) < 0.7 * len(review)
    assert set(partial[bp.REVIEW_COLUMN]) == {"bestätigt", "falsch", "unsicher"}
    merged = partial.merge(review, how="left", indicator=True)
    assert (merged["_merge"] == "both").all()


def test_demo_solution_follows_clips(monkeypatch, tmp_path):
    # Wird neu geschnitten, wandern die Bewertungen mit (Recorder, Uhrzeit, Art)
    import shutil

    demo = load_demo_script()
    monkeypatch.chdir(REPO)
    chosen, det = demo.build()
    review_name = os.path.splitext(demo.SOLUTION_NAME)[0] + ".pruefung.csv"
    stored = os.path.join(REPO, "demo", review_name)
    shutil.copyfile(stored, tmp_path / review_name)
    monkeypatch.setattr(demo, "DEMO", str(tmp_path))

    # unverändert, wenn die Ausschnitte dieselben sind
    demo.write_tables(chosen, det)
    with open(stored, encoding="utf-8") as handle:
        assert handle.read() == (tmp_path / review_name).read_text(encoding="utf-8")

    # längere Ausschnitte: andere Dateinamen und Startzeiten, gleiche Bewertungen
    monkeypatch.setattr(demo, "PADDING", 5)
    chosen, det = demo.build()
    table = demo.write_tables(chosen, det)
    before, after = pd.read_csv(stored), pd.read_csv(tmp_path / review_name)
    assert len(after) == len(before)
    assert list(after["Prüfung"]) == list(before["Prüfung"])
    assert set(after["File"]) <= set(table["File"])
    assert set(after["File"]) != set(before["File"])
