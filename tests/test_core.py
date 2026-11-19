"""Tests der Funktionen ohne Oberfläche: Zuordnung, Prüfdatei, Export, Spektrogramm."""

import glob
import os
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from conftest import TESTDATA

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
