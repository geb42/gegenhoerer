# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Oberflächen-Tests mit den Beispiel-CSVs und den WAV-Dateien in testdata/:
Laden, WAV-Suche, Spektrogramm, Prüfung per Taste, PNG-Export,
Datensatz-Export und BTO-Import.
"""

import glob
import os
import time

import numpy as np
import pandas as pd
import pytest

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QDialog

from conftest import MOTTE1_CSV


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Zeitüberschreitung")
        QTest.qWait(20)


def load_motte1(player, examples):
    csv = str(examples / MOTTE1_CSV)
    player.load_csv(csv)
    return csv


def rows_with_wav(bp, player, species):
    mask = (player.df["Common name"] == species) & ~player.df["File"].map(bp.file_missing)
    return list(player.df.index[mask])


def show_row(player, row):
    """Zeile auswählen und abspielen, warten bis das Spektrogramm steht."""

    model = player.proxy_model.sourceModel()
    proxy_row = player.proxy_model.mapFromSource(model.index(row, 0)).row()

    player.table.select_row(proxy_row)
    player.play_proxy_row(proxy_row)
    wait_for_spectrogram(player)

    return proxy_row


def wait_for_spectrogram(player):
    """Bild berechnet und einmal gezeichnet (erst dann gibt es die Abspiellinie)."""
    spectrogram = player.spectrogram
    wait_until(lambda: spectrogram.is_ready() and spectrogram._background is not None)


def test_wav_search_uses_testdata(bp, player, examples, messages):
    load_motte1(player, examples)

    assert len(player.df) == 3733
    assert len(player.df) - player.count_missing_files(player.df) == 61

    # Für die übrigen Dateien wurde nach dem WAV-Ordner gefragt
    assert any(kind == "question" for kind, *_ in messages)


def test_spectrogram_and_playback(bp, player, examples):
    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    show_row(player, row)

    data = player.spectrogram.data
    assert data.rate == 96000
    assert data.top == 8000
    assert (data.start, data.end) == (27.0, 30.0)

    # Wiedergabe mit 1 s Vorlauf bis zum Segmentende
    assert player.audio.is_playing()
    assert (player.audio.start_offset, player.audio.end_offset) == (26.0, 30.0)

    # Abspiellinie folgt der Position
    player.audio.player.seek(28.5)
    player.audio.check_playback()
    assert player.spectrogram.position_line.get_visible()

    # Am Segmentende stoppt die Wiedergabe
    player.audio.player.seek(30.0)
    player.audio.check_playback()
    assert not player.audio.is_playing()

    # Klick ins Spektrogramm: ab dort bis zum Ende des Ausschnitts
    player.play_from_position(28.0)
    assert (player.audio.start_offset, player.audio.end_offset) == (28.0, data.excerpt_end)


def test_pre_and_post_roll(bp, player, examples):
    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]

    player.pre_roll_spin.setValue(2.0)
    player.post_roll_spin.setValue(1.5)
    show_row(player, row)

    # Wiedergabe von 2 s vor bis 1,5 s nach dem Segment (27–30 s)
    assert (player.audio.start_offset, player.audio.end_offset) == (25.0, 31.5)

    # Spektrogramm zeigt den ganzen abgespielten Bereich
    data = player.spectrogram.data
    assert data.excerpt_start <= 25.0 and data.excerpt_end >= 31.5

    # Werte werden gespeichert
    assert player.settings.value("playback_pre_roll", type=float) == 2.0
    assert player.settings.value("playback_post_roll", type=float) == 1.5


@pytest.mark.parametrize("frequency, expected_top", [(4000, 4000), (24000, 24000), (0, 48000)])
def test_max_frequency(bp, player, examples, frequency, expected_top):
    load_motte1(player, examples)
    show_row(player, rows_with_wav(bp, player, "Waldkauz")[0])

    combo = player.max_frequency_combo
    combo.setCurrentIndex(combo.findData(frequency))
    wait_for_spectrogram(player)

    assert player.spectrogram.data.top == expected_top


def test_denoise_toggle(bp, player, examples):
    load_motte1(player, examples)
    show_row(player, rows_with_wav(bp, player, "Waldkauz")[0])

    # Standard: Rauschen ausgeglichen, Median je Frequenz = 0
    assert player.denoise_checkbox.isChecked()
    data = player.spectrogram.data
    assert data.denoised
    assert np.allclose(np.median(data.db, axis=0), 0.0, atol=1e-4)
    assert player.spectrogram.export_footer()[-1].startswith("Rauschen ausgeglichen")

    player.denoise_checkbox.setChecked(False)
    wait_for_spectrogram(player)

    data = player.spectrogram.data
    assert not data.denoised
    assert not np.allclose(np.median(data.db, axis=0), 0.0, atol=1.0)
    assert len(player.spectrogram.export_footer()) == 3
    assert player.settings.value("spectrogram_denoise", type=bool) is False


def test_review_key_saves_and_reloads(bp, player, examples):
    csv = load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    proxy_row = show_row(player, row)

    player.table.setFocus()
    QTest.keyClick(player.table, Qt.Key_S)

    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED
    # Danach geht es mit der nächsten Erkennung weiter
    assert player.table.currentIndex().row() == proxy_row + 1

    # Gespeichert wird verzögert im Hintergrund – hier sofort
    player.flush_reviews()
    review = bp.read_review_file(bp.review_file_path(csv))
    assert review[bp.REVIEW_COLUMN].tolist() == [bp.STATUS_CONFIRMED]

    # Nach erneutem Öffnen ist die Prüfung wieder da
    player.load_csv(csv)
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED


def test_png_export(bp, player, examples, tmp_path):
    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    show_row(player, row)
    player.df.at[row, bp.REVIEW_COLUMN] = bp.STATUS_CONFIRMED

    header = player.spectrogram_header()
    assert header["species"] == "Waldkauz (Strix aluco)"
    assert header["time"] == "27.02.2026, 19:01:27 Uhr (UTC+1)"
    assert header["details"].endswith("Prüfung: bestätigt")

    player.spectrogram.save_png()

    files = glob.glob(str(tmp_path / "Spektrogramm_Waldkauz_*.png"))
    assert len(files) == 1

    # 16 × 8 cm bei 300 dpi
    image = QImage(files[0])
    assert abs(image.width() - 1890) <= 1
    assert abs(image.height() - 945) <= 1


def test_export_dataset_respects_review_and_keeps_reviews(bp, player, examples, tmp_path, monkeypatch):
    load_motte1(player, examples)
    confirmed, rejected, unreviewed = rows_with_wav(bp, player, "Waldkauz")[:3]

    player.df.at[confirmed, bp.REVIEW_COLUMN] = bp.STATUS_CONFIRMED
    player.df.at[rejected, bp.REVIEW_COLUMN] = bp.STATUS_REJECTED

    target = tmp_path / "export"
    target.mkdir()

    # Nur Waldkauz vorauswählen (über das Filterfeld), Dialoge ohne Benutzer
    player.filter_edit.setText("Waldkauz")
    monkeypatch.setattr(bp.ExportDialog, "exec_", lambda self: QDialog.Accepted)
    monkeypatch.setattr(
        bp.QFileDialog, "getExistingDirectory", staticmethod(lambda *args: str(target))
    )
    monkeypatch.setattr(bp.QMessageBox, "exec_", lambda self: 0)

    player.export_dataset()
    wait_until(lambda: player.copy_worker is None, timeout=30)

    csv_files = [
        f for f in glob.glob(str(target / "BirdNET_Export_Waldkauz_*.csv"))
        if not f.endswith(bp.REVIEW_FILE_SUFFIX)
    ]
    assert len(csv_files) == 1

    exported = pd.read_csv(csv_files[0])
    waldkauz = int((player.df["Common name"] == "Waldkauz").sum())

    # Standard: alles außer „falsch“
    assert len(exported) == waldkauz - 1
    assert set(exported["Common name"]) == {"Waldkauz"}

    rejected_file = os.path.basename(player.df.at[rejected, "File"])
    rejected_start = player.df.at[rejected, "Start (s)"]
    assert not ((exported["File"] == rejected_file) & (exported["Start (s)"] == rejected_start)).any()

    # Kopiert wurden die vorhandenen WAV-Dateien
    copied = {os.path.basename(f) for f in glob.glob(str(target / "*.WAV"))}
    assert os.path.basename(player.df.at[confirmed, "File"]) in copied
    assert os.path.basename(player.df.at[unreviewed, "File"]) in copied

    # Der exportierte Datensatz bringt seine Prüfungen mit
    review_path = bp.review_file_path(csv_files[0])
    assert os.path.exists(review_path)

    player.load_csv(csv_files[0])
    assert (player.df[bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED).sum() == 1
    assert (player.df[bp.REVIEW_COLUMN] == bp.STATUS_REJECTED).sum() == 0
    assert "1 Prüfungen übernommen" in player.status_label.text()


def test_bto_export_loads(bp, player, examples):
    player.load_csv(glob.glob(str(examples / "BTO" / "*.csv"))[0])

    assert player.df["Common name"].tolist() == ["Schleiereule", "Schleiereule"]
    assert player.df["Start (s)"].tolist() == [40.0, 36.0]
    assert "BTO-Export, Segmentlänge 4 s" in player.status_label.text()


def test_reference_without_api_key_shows_hint(bp, player, examples):
    load_motte1(player, examples)
    show_row(player, rows_with_wav(bp, player, "Waldkauz")[0])

    player.reference_checkbox.blockSignals(True)
    player.reference_checkbox.setChecked(True)
    player.reference_checkbox.blockSignals(False)
    player.reference_toggled(True, ask=False)

    assert "API-Schlüssel" in player.spectrogram.reference_message


def test_chart_ignores_rejected(bp, player, examples):
    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    player.df.at[row, bp.REVIEW_COLUMN] = bp.STATUS_REJECTED

    data = bp.chart_detections(player.df, bp.ChartSettings())
    waldkauz = int((player.df["Common name"] == "Waldkauz").sum())

    assert int((data["species"] == "Waldkauz").sum()) == waldkauz - 1

    player.show_chart(bp.ChartSettings())
    assert player.chart_window is not None
    player.close_chart_window()


def test_chart_groups(bp, player, examples):
    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    player.df.at[row, bp.REVIEW_COLUMN] = bp.STATUS_CONFIRMED

    settings = bp.ChartSettings()
    settings.chart_type = "groups"
    player.show_chart(settings)
    window = player.chart_window

    texts = [text.get_text() for ax in window.figure.axes for text in ax.texts]
    assert "Alle Arten" in texts
    assert any(text.startswith("Eulen und Nachtschwalben") for text in texts)
    legend = window.figure.axes[2].get_legend()
    assert "bestätigt (1)" in [text.get_text() for text in legend.get_texts()]

    settings.hide_ungrouped = True
    player.show_chart(settings)
    texts = [text.get_text() for ax in window.figure.axes for text in ax.texts]
    assert "Alle Arten in Gruppen" in texts
    assert not any(text.startswith(bp.NO_GROUP) for text in texts)
    player.close_chart_window()


# ------------------------------------------------------------
# Plausibilität und Artenübersicht
# ------------------------------------------------------------

def test_plausibility_flags_and_filter(bp, player, examples):
    load_motte1(player, examples)

    expected = bp.implausible_mask(player.df["Scientific name"], bp.builtin_species_list())
    model = player.proxy_model.sourceModel()
    column = player.df.columns.get_loc("Common name")

    assert model.flagged_count() == int(expected.sum()) > 0
    assert f"⚠ {int(expected.sum())} Erkennungen" in player.status_label.text()

    virginiauhu = int(player.df.index[player.df["Common name"] == "Virginiauhu"][0])
    waldkauz = int(player.df.index[player.df["Common name"] == "Waldkauz"][0])
    assert model.data(model.index(virginiauhu, column)) == "⚠ Virginiauhu"
    assert model.data(model.index(waldkauz, column)) == "Waldkauz"

    # Filter „nur unplausible“
    player.flagged_checkbox.setChecked(True)
    assert player.proxy_model.rowCount() == int(expected.sum())
    player.flagged_checkbox.setChecked(False)
    assert player.proxy_model.rowCount() == len(player.df)


def test_choose_species_list_file(bp, player, examples, tmp_path, monkeypatch):
    load_motte1(player, examples)

    species_list = tmp_path / "artenliste_kw09.txt"
    species_list.write_text("Strix aluco_Waldkauz\nTurdus merula_Amsel\n", encoding="utf-8")

    def accept(dialog):
        dialog.file_list.addItem(str(species_list))
        dialog.files_radio.setChecked(True)
        return QDialog.Accepted

    monkeypatch.setattr(bp.SpeciesListDialog, "exec_", accept)
    player.choose_species_list()

    assert player.settings.value("plausibility/mode") == bp.PLAUSIBILITY_FILES
    assert player.species_list_label == "artenliste_kw09.txt"

    # Alles außer Waldkauz, Amsel und Nicht-Vogel-Klassen ist jetzt markiert
    expected = ~player.df["Common name"].isin(["Waldkauz", "Amsel"]) & ~player.df[
        "Scientific name"].map(bp.is_non_species)
    assert player.proxy_model.sourceModel().flagged_count() == int(expected.sum())

    # Keine Prüfung: Markierung und Filter aus
    player.flagged_checkbox.setChecked(True)
    monkeypatch.setattr(
        bp.SpeciesListDialog, "exec_",
        lambda dialog: (dialog.off_radio.setChecked(True), QDialog.Accepted)[1],
    )
    player.choose_species_list()

    assert player.proxy_model.sourceModel().flagged_count() == 0
    assert not player.flagged_checkbox.isChecked()
    assert not player.flagged_checkbox.isEnabled()
    assert player.proxy_model.rowCount() == len(player.df)


def test_summary_window(bp, player, examples, tmp_path):
    load_motte1(player, examples)
    player.show_summary()

    window = player.summary_window
    assert window is not None

    def summary_rows():
        return window.model.summary.set_index("Art")

    assert len(summary_rows()) == len(
        bp.species_summary(player.df, allowed=player.allowed_species)
    )
    assert summary_rows().at["Waldkauz", "Nachweis"] == bp.EVIDENCE_UNVERIFIED
    assert summary_rows().at["Virginiauhu", "Hinweis"] == bp.IMPLAUSIBLE_TEXT
    assert "Motor" not in summary_rows().index

    # Prüfung im Hauptfenster -> Übersicht aktualisiert sich
    show_row(player, rows_with_wav(bp, player, "Waldkauz")[0])
    player.table.setFocus()
    QTest.keyClick(player.table, Qt.Key_S)
    wait_until(lambda: summary_rows().at["Waldkauz", "Nachweis"] == bp.EVIDENCE_VERIFIED)
    assert summary_rows().at["Waldkauz", "bestätigt"] == 1

    # Doppelklick auf eine Art filtert die Tabelle im Hauptfenster
    row = list(window.model.summary["Art"]).index("Waldkauz")
    window.row_activated(window.proxy.mapFromSource(window.model.index(row, 0)))
    assert player.filter_edit.text() == "Waldkauz"
    assert player.proxy_model.rowCount() == int((player.df["Common name"] == "Waldkauz").sum())

    # Kopieren (Tabulatoren, für Word/Excel) und CSV
    window.copy_to_clipboard()
    from PyQt5.QtWidgets import QApplication
    lines = QApplication.clipboard().text().splitlines()
    assert lines[0].split("\t") == bp.SUMMARY_COLUMNS
    assert len(lines) == len(summary_rows()) + 1

    window.save_csv()
    csv_files = glob.glob(str(tmp_path / "Artenuebersicht_*.csv"))
    assert len(csv_files) == 1
    assert open(csv_files[0], encoding="utf-8-sig").readline().startswith("Art;Wissenschaftlicher Name;")


# ------------------------------------------------------------
# Sammelbewertung und Rückgängig
# ------------------------------------------------------------

def test_bulk_review_and_undo(bp, player, examples, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    csv = load_motte1(player, examples)
    virginiauhu = list(player.df.index[player.df["Common name"] == "Virginiauhu"])
    first = virginiauhu[0]

    # Eine Stichprobe vorher als unsicher bewertet -> bleibt dabei erhalten
    model = player.proxy_model.sourceModel()
    player.table.select_row(player.proxy_model.mapFromSource(model.index(first, 0)).row())
    player.table.setFocus()
    QTest.keyClick(player.table, Qt.Key_D)
    assert player.df.at[first, bp.REVIEW_COLUMN] == bp.STATUS_UNCERTAIN

    player.filter_edit.setText("Virginiauhu")
    assert player.proxy_model.rowCount() == len(virginiauhu)

    asked = []
    monkeypatch.setattr(
        bp.QMessageBox, "question",
        staticmethod(lambda _p, _t, text, *a: (asked.append(text), QMessageBox.Yes)[1]),
    )
    player.bulk_review(bp.STATUS_REJECTED)

    assert f"{len(virginiauhu) - 1} ungeprüfte Erkennungen" in asked[0]
    statuses = player.df.loc[virginiauhu, bp.REVIEW_COLUMN]
    assert (statuses.iloc[1:] == bp.STATUS_REJECTED).all()
    assert statuses.iloc[0] == bp.STATUS_UNCERTAIN

    # Gespeichert: alle Virginiauhus in der Prüfdatei
    player.flush_reviews()
    review = bp.read_review_file(bp.review_file_path(csv))
    assert len(review) == len(virginiauhu)

    # Rückgängig nimmt die Sammelbewertung als Ganzes zurück …
    player.undo_review()
    statuses = player.df.loc[virginiauhu, bp.REVIEW_COLUMN]
    assert (statuses.iloc[1:] == bp.STATUS_NONE).all()
    assert statuses.iloc[0] == bp.STATUS_UNCERTAIN
    player.flush_reviews()
    assert len(bp.read_review_file(bp.review_file_path(csv))) == 1

    # … und danach die einzelne Bewertung per Taste
    player.undo_review()
    assert player.df.at[first, bp.REVIEW_COLUMN] == bp.STATUS_NONE
    assert not player.undo_button.isEnabled()


def test_bulk_review_asks_first(bp, player, examples, messages):
    load_motte1(player, examples)
    player.filter_edit.setText("Wolf")

    player.bulk_review(bp.STATUS_REJECTED)   # Rückfrage wird mit „Nein“ beantwortet

    assert messages[-1][0] == "question"
    assert (player.df[bp.REVIEW_COLUMN] == bp.STATUS_NONE).all()
    assert not player.undo_stack


def test_undo_shortcut_after_key_review(bp, player, examples):
    from PyQt5.QtGui import QKeySequence

    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    show_row(player, row)

    player.table.setFocus()
    QTest.keyClick(player.table, Qt.Key_F)
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED

    QTest.keySequence(player.table, QKeySequence(QKeySequence.Undo))
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_NONE

    # Die Auswahl springt zurück zur zurückgenommenen Erkennung
    current = player.proxy_model.mapToSource(player.table.currentIndex()).row()
    assert current == row


def test_redo_after_undo(bp, player, examples):
    from PyQt5.QtGui import QKeySequence

    csv = load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    show_row(player, row)
    assert not player.redo_button.isEnabled()

    player.table.setFocus()
    QTest.keyClick(player.table, Qt.Key_S)
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED

    QTest.keySequence(player.table, QKeySequence("Ctrl+Z"))
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_NONE
    assert player.redo_button.isEnabled()

    # Beide Tastenkombinationen stellen wieder her
    QTest.keySequence(player.table, QKeySequence("Ctrl+Shift+Z"))
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED
    assert not player.redo_button.isEnabled()

    player.undo_review()
    QTest.keySequence(player.table, QKeySequence("Ctrl+Y"))
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED

    # Gespeichert
    player.flush_reviews()
    review = bp.read_review_file(bp.review_file_path(csv))
    assert (review[bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED).any()

    # Eine neue Bearbeitung leert Wiederherstellen
    player.undo_review()
    QTest.keyClick(player.table, Qt.Key_D)
    assert not player.redo_stack
    assert not player.redo_button.isEnabled()


def test_corrected_species_is_one_undo_step(bp, player, examples):
    load_motte1(player, examples)
    model = player.proxy_model.sourceModel()
    row = 0
    column = player.df.columns.get_loc(bp.CORRECTED_COLUMN)

    model.setData(model.index(row, column), "Amsel")
    QTest.qWait(50)   # automatisches „falsch“ kommt verzögert
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED
    assert len(player.undo_stack) == 1

    player.undo_review()
    assert player.df.at[row, bp.CORRECTED_COLUMN] == ""
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_NONE

    player.redo_review()
    assert player.df.at[row, bp.CORRECTED_COLUMN] == "Amsel"
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED


def test_note_edit_undo(bp, player, examples):
    load_motte1(player, examples)
    model = player.proxy_model.sourceModel()
    column = player.df.columns.get_loc(bp.NOTE_COLUMN)

    model.setData(model.index(3, column), "Regen")
    player.undo_review()
    assert player.df.at[3, bp.NOTE_COLUMN] == ""
    player.redo_review()
    assert player.df.at[3, bp.NOTE_COLUMN] == "Regen"


def test_bto_labels_in_png_header(bp, player, examples):
    player.load_csv(glob.glob(str(examples / "BTO" / "*.csv"))[0])
    player.spectrogram_row = 0

    assert player.spectrogram_header()["details"].startswith("BTO-Score 0,91")
    assert player.spectrogram.source_label == "BTO"


# ------------------------------------------------------------
# Mehrere CSV-Dateien
# ------------------------------------------------------------

def load_both(player, examples):
    from conftest import MOTTE2_CSV

    first = str(examples / MOTTE1_CSV)
    second = str(examples / MOTTE2_CSV)
    player.load_csvs([first, second])
    return first, second


def test_multiple_csvs_in_one_table(bp, player, examples):
    first, second = load_both(player, examples)

    count1 = len(pd.read_csv(first))
    count2 = len(pd.read_csv(second))

    assert len(player.df) == count1 + count2
    assert len(player.sources) == 2
    assert "aus 2 CSV-Dateien" in player.status_label.text()

    # Spalten „Quelle“ und „Recorder“ werden gezeigt, interne nicht
    columns = player.df.columns
    assert not player.table.isColumnHidden(columns.get_loc(bp.SOURCE_COLUMN))
    assert not player.table.isColumnHidden(columns.get_loc(bp.RECORDER_COLUMN))
    assert player.table.isColumnHidden(columns.get_loc(bp.SOURCE_INDEX_COLUMN))
    assert set(player.df[bp.RECORDER_COLUMN]) == {"MOTTE1", "MOTTE2"}

    # Prüfung landet in der Prüfdatei der jeweiligen CSV
    model = player.proxy_model.sourceModel()
    column = columns.get_loc(bp.REVIEW_COLUMN)
    model.setData(model.index(0, column), bp.STATUS_CONFIRMED)
    model.setData(model.index(count1, column), bp.STATUS_REJECTED)

    player.flush_reviews()
    review1 = bp.read_review_file(bp.review_file_path(first))
    review2 = bp.read_review_file(bp.review_file_path(second))
    assert list(review1[bp.REVIEW_COLUMN]) == [bp.STATUS_CONFIRMED]
    assert list(review2[bp.REVIEW_COLUMN]) == [bp.STATUS_REJECTED]

    # Einzeln wieder geöffnet: Prüfungen sind da
    player.load_csv(second)
    assert len(player.df) == count2
    assert player.df.at[0, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED
    assert player.table.isColumnHidden(columns.get_loc(bp.SOURCE_COLUMN))


def test_add_csv_keeps_open_ones(bp, player, examples, monkeypatch):
    from conftest import MOTTE2_CSV

    load_motte1(player, examples)
    count1 = len(player.df)

    second = str(examples / MOTTE2_CSV)
    monkeypatch.setattr(
        bp.QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([second], ""))
    )
    player.add_csv()
    assert len(player.sources) == 2
    assert len(player.df) > count1

    # Dieselbe Datei noch einmal: nichts ändert sich
    player.add_csv()
    assert len(player.sources) == 2
    assert "bereits geöffnet" in player.status_label.text()


# ------------------------------------------------------------
# Standort und Sonne
# ------------------------------------------------------------

MUNICH = {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"}


def fake_tiles(calls):
    """Kachel-Lader ohne Internet: graues PNG."""

    from PyQt5.QtGui import QImage

    def fetch(z, x, y, path):
        calls.append((z, x, y))
        image = QImage(256, 256, QImage.Format_RGB32)
        image.fill(0x999999)
        return image.save(path, "PNG")

    return fetch


def test_location_dialog_click_and_text(bp, player, examples, monkeypatch, qapp):
    from PyQt5.QtCore import QPoint

    load_both(player, examples)
    calls = []
    player.tile_fetcher = fake_tiles(calls)

    captured = {}

    def run(dialog):
        captured["dialog"] = dialog
        dialog.show()
        qapp.processEvents()

        # Zeitzone aus dem WAV-Kommentar von AudioMoth
        assert dialog.timezone_combo.currentText() == "UTC+1"

        # Koordinaten als Text (Komma als Dezimalzeichen)
        dialog.coordinates_edit.setText("48,137; 11,575")
        dialog.coordinates_edit.textEdited.emit("48,137; 11,575")
        assert dialog.locations()[dialog.current]["lat"] == pytest.approx(48.137)

        # Für alle übernehmen, dann den zweiten Recorder per Klick in die Karte
        dialog.copy_to_all()
        dialog.recorder_list.setCurrentRow(1)
        QTest.mouseClick(dialog.map, Qt.LeftButton, pos=QPoint(200, 150))
        wait_until(lambda: calls)
        return QDialog.Accepted

    monkeypatch.setattr(bp.LocationDialog, "exec_", run)
    player.edit_locations()

    locations = player.locations
    assert set(locations) == {"MOTTE1", "MOTTE2"}
    assert locations["MOTTE1"]["lat"] == pytest.approx(48.137)
    assert locations["MOTTE2"] != locations["MOTTE1"]

    # Gespeichert je CSV, nur deren Recorder
    first, second = (source.path for source in player.sources)
    assert set(bp.read_location_file(bp.location_file_path(first))) == {"MOTTE1"}
    assert set(bp.read_location_file(bp.location_file_path(second))) == {"MOTTE2"}

    # Spalte „Sonne“ ist gefüllt und sichtbar
    assert (player.df[bp.SUN_COLUMN] != "").all()
    assert not player.table.isColumnHidden(player.df.columns.get_loc(bp.SUN_COLUMN))


def test_chart_settings_dialog_new_options(bp, qapp):
    settings = bp.ChartSettings()
    dialog = bp.ChartSettingsDialog(["Amsel", "Waldkauz"], settings)

    assert dialog.time_axis_combo.isEnabled()

    dialog.chart_type_combo.setCurrentIndex(dialog.chart_type_combo.findData("hours"))
    assert not dialog.time_axis_combo.isEnabled()
    assert not dialog.color_combo.isEnabled()

    dialog.sort_combo.setCurrentIndex(dialog.sort_combo.findData("count"))
    dialog.min_count_spin.setValue(3)

    result = dialog.chart_settings()
    assert (result.chart_type, result.sort, result.min_count) == ("hours", "count", 3)


def test_chart_only_species_list(bp, player, examples, monkeypatch):
    load_motte1(player, examples)
    allowed = {bp.species_key("Strix aluco"), bp.species_key("Turdus merula")}

    settings = bp.ChartSettings()
    # Ohne Artenliste wirkt die Einstellung nicht
    settings.only_species_list = True
    full = bp.chart_detections(player.df, settings)
    assert full["species"].nunique() > 2

    data = bp.chart_detections(player.df, settings, allowed)
    assert set(data["species"]) == {"Waldkauz", "Amsel"}
    assert len(data) == int(full["species"].isin(["Waldkauz", "Amsel"]).sum())

    settings.only_species_list = False
    assert len(bp.chart_detections(player.df, settings, allowed)) == len(full)

    # Dialog: Arten außerhalb der Liste ausgeblendet, Wahl wird übernommen
    species = ["Amsel", "Rotkehlchen", "Waldkauz"]
    dialog = bp.ChartSettingsDialog(
        species, settings, on_list={"Amsel", "Waldkauz"}, list_label="kw09.txt"
    )
    assert dialog.species_list_checkbox.isEnabled()
    assert not dialog.species_list_checkbox.isChecked()
    dialog.species_list_checkbox.setChecked(True)
    hidden = {item.text() for item in dialog._items() if item.isHidden()}
    assert hidden == {"Rotkehlchen"}
    assert dialog.chart_settings().only_species_list

    # Ohne Artenliste: Kästchen gesperrt, gespeicherte Wahl bleibt
    settings.only_species_list = True
    dialog = bp.ChartSettingsDialog(species, settings)
    assert not dialog.species_list_checkbox.isEnabled()
    assert not any(item.isHidden() for item in dialog._items())
    assert dialog.chart_settings().only_species_list

    # Diagrammfenster nutzt die Artenliste des Hauptfensters
    player.allowed_species = allowed
    player.species_list_label = "kw09.txt"
    player.show_chart(settings)
    ax = player.chart_window.figure.axes[0]
    labels = {label.get_text() for label in ax.get_yticklabels()}
    assert labels == {"Waldkauz", "Amsel"}
    assert "Artenliste (kw09.txt)" in ax.get_xlabel()


def test_chart_variants(bp, player, examples):
    load_motte1(player, examples)

    # Rufzeiten nach Prüfstatus mit Anzahlspalte, seltene Arten ausgeblendet
    settings = bp.ChartSettings()
    settings.min_count = 50
    settings.show_counts = True
    player.show_chart(settings)

    figure = player.chart_window.figure
    ax, ax_counts = figure.axes[:2]
    labels = [label.get_text() for label in ax.get_yticklabels()]
    assert labels[0] == "Amsel" and "Waldkauz" in labels
    assert ax.get_legend() is not None
    assert ax_counts.patches                     # Balken
    assert "ausgeblendet" in ax.get_xlabel()

    # Höhe wächst mit der Zahl der Arten
    few = player.chart_window.canvas.minimumHeight()
    settings.min_count = 5
    player.show_chart(settings)
    assert player.chart_window.canvas.minimumHeight() > few

    # Farbe nach Confidence: Farbskala als weitere Achse
    settings.color_by = "confidence"
    settings.show_counts = False
    player.show_chart(settings)
    assert len(player.chart_window.figure.axes) == 2

    # Heatmap Art × Stunde: Zahlen in den Zellen, Stunden an der Achse
    settings.chart_type = "hours"
    settings.sort = "time"
    player.show_chart(settings)
    ax = player.chart_window.figure.axes[0]
    assert ax.collections                        # pcolormesh
    total = sum(int(t.get_text()) for t in ax.texts if t.get_text().isdigit())
    data = bp.chart_detections(player.df, settings)
    species, counts = bp.chart_species(data, settings.sort, settings.min_count)
    assert total == counts[species].sum()
    assert all(len(t.get_text()) == 2 for t in ax.get_xticklabels())

    # Nachweismatrix: Spalte je Nacht, rechts die Nächte mit Nachweis
    settings.chart_type = "nights"
    settings.show_counts = True
    player.show_chart(settings)

    # breiteres Fenster: Matrix wird nach kurzer Pause neu aufgeteilt
    player.chart_window.resize(3000, 750)
    wait_until(lambda: player.chart_window.spare_axes is not None)

    ax, ax_counts = player.chart_window.figure.axes[:2]
    nights = bp.night_of(data["time"]).nunique()
    assert len(ax.get_xticklabels()) == nights
    # wenige Nächte: Zellen begrenzt, Legende im freien Platz rechts
    spare = player.chart_window.spare_axes
    assert spare is not None and spare.get_legend() is not None
    assert ax.get_position().width < 0.5
    assert any(t.get_text().endswith(f"/{nights}") for t in ax_counts.texts)

    # Keine Art erreicht die Mindestanzahl
    settings.min_count = 100000
    player.show_chart(settings)
    assert "Keine Art" in player.chart_window.figure.axes[0].texts[0].get_text()
    player.close_chart_window()


def test_sun_column_after_reload_and_in_chart_and_export(bp, player, examples):
    first = str(examples / MOTTE1_CSV)
    bp.write_location_file(bp.location_file_path(first), {"MOTTE1": MUNICH})

    player.load_csv(first)
    sun = player.df[bp.SUN_COLUMN]
    assert (sun != "").all()
    assert sun.str.match(r"^S[UA] [+−]\d+:\d\d$").all()

    # Sortierung nach Minuten seit Sonnenuntergang
    model = player.proxy_model.sourceModel()
    column = player.df.columns.get_loc(bp.SUN_COLUMN)
    row = int(player.df[bp.SUN_AFTER_SUNSET_COLUMN].idxmax())
    assert model.data(model.index(row, column), bp.SORT_ROLE) == player.df.at[
        row, bp.SUN_AFTER_SUNSET_COLUMN
    ]
    assert "Sonnenuntergang" in model.data(model.index(row, column), Qt.ToolTipRole)

    # Diagramm: Nacht hinterlegt, Linien und Beschriftung SU/SA
    for axis in ("datetime", "night"):
        settings = bp.ChartSettings()
        settings.time_axis = axis
        player.show_chart(settings)
        ax = player.chart_window.figure.axes[0]
        assert ax.patches, axis          # axvspan
        if axis == "night":
            texts = [t.get_text() for t in ax.texts]
            assert any(t.startswith("SU ") for t in texts)
            assert any(t.startswith("SA ") for t in texts)

    settings.chart_type = "hours"
    player.show_chart(settings)
    texts = [t.get_text() for t in player.chart_window.figure.axes[0].texts]
    assert any(t.startswith("SU ") for t in texts)
    assert any(t.startswith("SA ") for t in texts)

    settings.chart_type = "timeline"
    settings.show_sun = False
    player.show_chart(settings)
    # ohne Sonne keine Nacht-Hinterlegung, nur die Aufnahmelücken (schraffiert)
    assert all(patch.get_hatch() for patch in player.chart_window.figure.axes[0].patches)
    player.close_chart_window()

    # Export-CSV enthält Sonnenbezug in Minuten
    rows = player.df.index[:5]
    targets = pd.Series(["x.WAV"] * len(player.df), index=player.df.index)
    out = str(examples / "export.csv")
    bp.write_export_csv(player.raw_df, player.df, rows, targets, out)
    exported = pd.read_csv(out)
    assert {bp.SUN_COLUMN, bp.SUN_AFTER_SUNSET_COLUMN, bp.SUN_BEFORE_SUNRISE_COLUMN} <= set(exported.columns)


def test_without_location_no_sun(bp, player, examples):
    load_motte1(player, examples)

    assert (player.df[bp.SUN_COLUMN] == "").all()
    assert player.table.isColumnHidden(player.df.columns.get_loc(bp.SUN_COLUMN))
    assert "Standort" in player.status_label.text()

    player.show_chart(bp.ChartSettings())
    # keine Nacht-Hinterlegung, nur die Aufnahmelücken (schraffiert)
    assert all(patch.get_hatch() for patch in player.chart_window.figure.axes[0].patches)
    player.close_chart_window()


def test_recording_gaps_in_chart(bp, player, examples):
    # Motte 1 hat 19:00–07:30 aufgenommen (BirdNET_SelectionTable.list.txt)
    load_motte1(player, examples)

    periods = player.recording_periods()
    assert len(periods) == 4
    assert periods["start"].dt.strftime("%H:%M").tolist() == ["19:00"] * 4

    # Rufzeiten: Tage ohne Aufnahme schraffiert
    player.show_chart(bp.ChartSettings())
    window = player.chart_window
    assert window.start_hour == 13
    ax = window.figure.axes[0]
    # drei Tage zwischen den Nächten, dazu die Ränder vor und nach der Aufnahme
    assert len([p for p in ax.patches if p.get_hatch()]) == 5
    assert "keine Aufnahme" in ax.get_xlabel()

    # alle Nächte übereinander: Achse von 13 bis 13 Uhr, Tag schraffiert
    settings = bp.ChartSettings()
    settings.time_axis = "night"
    player.show_chart(settings)
    ax = player.chart_window.figure.axes[0]
    low, high = ax.get_xlim()
    import matplotlib.dates as mdates
    assert mdates.num2date(low).hour >= 13
    assert any(p.get_hatch() for p in ax.patches)

    # Heatmap: Spalten 19 … 07 Uhr
    settings.chart_type = "hours"
    player.show_chart(settings)
    labels = [t.get_text() for t in player.chart_window.figure.axes[0].get_xticklabels()]
    assert labels[0] == "19" and labels[-1] == "07"
    player.close_chart_window()


def test_tile_map_offline_hint(bp, qapp, tmp_path):
    from PyQt5.QtGui import QImage

    tile_map = bp.TileMap(str(tmp_path / "tiles"), fetcher=lambda *a: False)
    tile_map.resize(400, 300)
    tile_map.show()
    qapp.processEvents()

    wait_until(lambda: tile_map.failed and not tile_map.pending)
    image = QImage(tile_map.size(), QImage.Format_ARGB32)
    tile_map.render(image)   # zeichnet den Hinweis ohne Fehler
    tile_map.close()


def test_location_file_save_and_load(bp, player, examples, monkeypatch, tmp_path, messages):
    load_both(player, examples)
    player.tile_fetcher = fake_tiles([])
    project_file = str(tmp_path / "Projekt")   # ohne Endung -> .json

    def make_dialog(locations):
        return bp.LocationDialog(
            player.recorder_names(), {}, locations, player.guess_file_timezone,
            str(tmp_path / "tiles"), tile_fetcher=player.tile_fetcher,
        )

    # Speichern
    dialog = make_dialog({"MOTTE1": MUNICH, "MOTTE2": dict(MUNICH, lat=48.2)})
    monkeypatch.setattr(
        bp.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (project_file, ""))
    )
    dialog.save_to_file()
    assert bp.read_location_file(project_file + ".json")["MOTTE2"]["lat"] == 48.2

    # Laden in einen leeren Dialog: Zuordnung über den Recorder
    dialog = make_dialog({})
    monkeypatch.setattr(
        bp.QFileDialog, "getOpenFileName",
        staticmethod(lambda *a, **k: (project_file + ".json", "")),
    )
    dialog.load_from_file()
    assert set(dialog.locations()) == {"MOTTE1", "MOTTE2"}
    assert "2 Standorte übernommen" in dialog.coordinates_hint.text()

    # Datei mit einem fremden Recorder: nach Rückfrage für alle übernehmen
    other = str(tmp_path / "anders.json")
    bp.write_location_file(other, {"AM42": MUNICH})
    monkeypatch.setattr(
        bp.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (other, ""))
    )
    dialog = make_dialog({})
    dialog.load_from_file()            # Rückfrage: „Nein“ (Fixture messages)
    assert dialog.locations() == {}
    assert messages[-1][0] == "question"

    monkeypatch.setattr(
        bp.QMessageBox, "question", staticmethod(lambda *a, **k: bp.QMessageBox.Yes)
    )
    dialog.load_from_file()
    assert set(dialog.locations()) == {"MOTTE1", "MOTTE2"}


def test_export_keeps_recorder_and_locations(bp, player, examples, tmp_path):
    first = str(examples / MOTTE1_CSV)
    bp.write_location_file(bp.location_file_path(first), {"MOTTE1": MUNICH})
    player.load_csv(first)

    rows = player.df.index[:10]
    # Unterordner pro Art: Pfad ohne Recorder-Ordner
    targets = pd.Series(
        [os.path.join("Waldkauz", os.path.basename(f)) for f in player.df["File"]],
        index=player.df.index,
    )
    out = str(tmp_path / "export.csv")
    bp.write_export_csv(player.raw_df, player.df, rows, targets, out, player.locations)

    assert bp.read_location_file(bp.location_file_path(out)) == {"MOTTE1": MUNICH}
    assert set(pd.read_csv(out)[bp.RECORDER_COLUMN]) == {"MOTTE1"}

    # Wieder geöffnet: Recorder aus der Spalte, Sonne sofort da
    player.load_csv(out)
    assert set(player.df[bp.RECORDER_COLUMN]) == {"MOTTE1"}
    assert (player.df[bp.SUN_COLUMN] != "").all()


def test_excel_csv_from_windows_loads(bp, player, examples, tmp_path):
    """Beispiel-CSV, wie Excel (deutsch, Windows) sie speichert, findet ihre WAVs."""

    source = pd.read_csv(examples / MOTTE1_CSV)
    source["File"] = source["File"].str.replace("/", "\\", regex=False)
    path = tmp_path / "excel_motte1.csv"
    text = source.to_csv(sep=";", decimal=",", index=False, lineterminator="\r\n")
    path.write_bytes(text.encode("cp1252"))

    player.load_csv(str(path))

    assert len(player.df) == len(source)
    assert player.df["Confidence"].tolist() == pytest.approx(source["Confidence"].tolist())
    assert rows_with_wav(bp, player, "Waldkauz")


def test_confidence_range_filter(bp, player, examples):
    load_motte1(player, examples)
    confidence = player.df["Confidence"]

    def shown():
        return player.proxy_model.rowCount()

    assert shown() == len(player.df)

    player.confidence_min_spin.setValue(0.3)
    player.confidence_max_spin.setValue(0.5)
    expected = ((confidence >= 0.3 - 1e-9) & (confidence <= 0.5 + 1e-9)).sum()
    assert 0 < expected < len(player.df)
    assert shown() == expected

    # „von“ über „bis“ zieht „bis“ mit
    player.confidence_min_spin.setValue(0.7)
    assert player.confidence_max_spin.value() == pytest.approx(0.7)
    assert shown() == (abs(confidence - 0.7) <= 1e-9).sum()

    # Zurück auf den ganzen Bereich: wieder alle
    player.confidence_min_spin.setValue(0.0)
    player.confidence_max_spin.setValue(1.0)
    assert shown() == len(player.df)


def test_chart_confidence_range(bp, player, examples, tmp_path):
    from PyQt5.QtCore import QSettings

    load_motte1(player, examples)
    df = player.df

    settings = bp.ChartSettings()
    settings.min_confidence = 0.3
    settings.max_confidence = 0.5
    data = bp.chart_detections(df, settings)

    confidence = df["Confidence"].fillna(0)
    counted = (confidence >= 0.3) & (confidence <= 0.5) & (df["Common name"] != "")
    assert len(data) <= int(counted.sum())
    assert len(data) < len(bp.chart_detections(df, bp.ChartSettings()))

    # Obergrenze wird gespeichert und wieder geladen
    qsettings = QSettings(str(tmp_path / "chart.ini"), QSettings.IniFormat)
    settings.save(qsettings)
    loaded = bp.ChartSettings.load(qsettings)
    assert loaded.max_confidence == pytest.approx(0.5)


def test_confidence_range_in_dialogs(bp, player, examples):
    load_motte1(player, examples)

    settings = bp.ChartSettings()
    settings.min_confidence = 0.2
    settings.max_confidence = 0.6
    dialog = bp.ChartSettingsDialog(["Waldkauz", "Amsel"], settings, player)
    assert dialog.confidence_range.range() == pytest.approx((0.2, 0.6))
    dialog.confidence_range.max_spin.setValue(0.8)
    assert dialog.chart_settings().max_confidence == pytest.approx(0.8)

    # Artenübersicht: Obergrenze wirkt auf die Zählung
    player.show_summary()
    window = player.summary_window
    full = window.summary()["Erkennungen"].sum()
    window.confidence_range.set_range(0.0, 0.3)
    assert window.summary()["Erkennungen"].sum() < full
    window.confidence_range.set_range(0.0, 1.0)


def test_best_per_species_filter(bp, player, examples):
    load_motte1(player, examples)

    df = player.df
    proxy = player.proxy_model
    model = proxy.sourceModel()

    def visible_rows():
        return [proxy.mapToSource(proxy.index(r, 0)).row() for r in range(proxy.rowCount())]

    def expected(frame, n):
        best = frame.sort_values("Confidence", ascending=False, kind="stable")
        return set(best.groupby("Common name", sort=False).head(n).index)

    player.top_filter.setCurrentIndex(player.top_filter.findData(3))
    rows = visible_rows()
    assert set(rows) == expected(df, 3)

    # Nach Art sortiert, innerhalb der Art beste zuerst
    names = [df.at[r, "Common name"] for r in rows]
    assert names == sorted(names, key=str.casefold)
    for name in set(names):
        conf = [df.at[r, "Confidence"] for r in rows if df.at[r, "Common name"] == name]
        assert conf == sorted(conf, reverse=True)

    # Kombiniert mit dem Prüffilter: beste bestätigte je Art
    waldkauz = list(df.index[df["Common name"] == "Waldkauz"])
    best_waldkauz = max(waldkauz, key=lambda r: df.at[r, "Confidence"])
    player.table.select_row(proxy.mapFromSource(model.index(best_waldkauz, 0)).row())
    player.set_review_status(bp.STATUS_CONFIRMED)
    player.review_filter.setCurrentIndex(player.review_filter.findData(bp.STATUS_CONFIRMED))
    assert visible_rows() == [best_waldkauz]

    # Als falsch markiert: die nächstbeste rückt nach, wenn „alle“ gezeigt werden
    player.review_filter.setCurrentIndex(player.review_filter.findData(None))
    player.top_filter.setCurrentIndex(player.top_filter.findData(1))
    assert best_waldkauz in visible_rows()
    model.setData(model.index(best_waldkauz, df.columns.get_loc(bp.CORRECTED_COLUMN)), "Uhu")
    shown = visible_rows()
    assert best_waldkauz in shown  # jetzt beste Erkennung der Art „Uhu“
    rest = [r for r in waldkauz if r != best_waldkauz]
    if rest:
        assert max(rest, key=lambda r: df.at[r, "Confidence"]) in shown

    player.top_filter.setCurrentIndex(player.top_filter.findData(0))
    assert proxy.rowCount() == len(df)


def test_export_best_excerpts_as_references(bp, player, examples, tmp_path, monkeypatch):
    import wave

    load_motte1(player, examples)
    waldkauz = rows_with_wav(bp, player, "Waldkauz")
    best = max(waldkauz, key=lambda r: player.df.at[r, "Confidence"])
    player.df.at[best, bp.REVIEW_COLUMN] = bp.STATUS_CONFIRMED

    target = tmp_path / "ref"
    target.mkdir()

    player.filter_edit.setText("Waldkauz")
    player.top_filter.setCurrentIndex(player.top_filter.findData(1))

    def accept(dialog):
        assert dialog.top_n() == 1   # aus „🏆 je Art“ übernommen
        dialog.status_checkboxes[bp.STATUS_NONE].setChecked(False)
        dialog.status_checkboxes[bp.STATUS_UNCERTAIN].setChecked(False)
        dialog.excerpt_checkbox.setChecked(True)
        dialog.padding_spin.setValue(1.0)
        assert "1 Ausschnitte" in dialog.summary_label.text()
        return QDialog.Accepted

    monkeypatch.setattr(bp.ExportDialog, "exec_", accept)
    monkeypatch.setattr(
        bp.QFileDialog, "getExistingDirectory", staticmethod(lambda *args: str(target))
    )
    monkeypatch.setattr(bp.QMessageBox, "exec_", lambda self: 0)

    player.export_dataset()
    wait_until(lambda: player.copy_worker is None, timeout=30)

    wavs = glob.glob(str(target / "*.wav"))
    assert len(wavs) == 1
    assert os.path.basename(wavs[0]).startswith("Waldkauz_01_")

    length = player.df.at[best, "End (s)"] - player.df.at[best, "Start (s)"]
    with wave.open(wavs[0], "rb") as wav:
        assert abs(wav.getnframes() / wav.getframerate() - (length + 2.0)) < 0.01

    csv_files = [
        f for f in glob.glob(str(target / "BirdNET_Referenzen_Waldkauz_*.csv"))
        if not f.endswith(bp.REVIEW_FILE_SUFFIX)
    ]
    assert len(csv_files) == 1

    exported = pd.read_csv(csv_files[0])
    assert exported["Rufzeit"].notna().all()

    rufzeit = bp.detection_times(player.df.loc[[best]]).iloc[0]
    assert exported.at[0, "Rufzeit"] == f"{rufzeit:%Y-%m-%d %H:%M:%S}"

    # Ausschnitt öffnen: Prüfung kommt mit, Rufzeit bleibt gleich
    player.load_csv(csv_files[0])
    assert player.df[bp.REVIEW_COLUMN].tolist() == [bp.STATUS_CONFIRMED]
    assert bp.detection_times(player.df).iloc[0] == rufzeit


# Filter nach Recorder, Nacht und Zeitfenster
# ------------------------------------------------------------

def shown_rows(player):
    proxy = player.proxy_model
    return [proxy.mapToSource(proxy.index(row, 0)).row() for row in range(proxy.rowCount())]


def test_recorder_and_night_filter(bp, player, examples):
    load_both(player, examples)

    # Zwei Recorder: Auswahl sichtbar, mit Anzahl
    assert player.recorder_filter.isVisibleTo(player)
    labels = [player.recorder_filter.itemText(i) for i in range(player.recorder_filter.count())]
    assert labels[0] == "alle"
    assert any(label.startswith("MOTTE2 (") for label in labels)

    player.recorder_filter.setCurrentIndex(player.recorder_filter.findData("MOTTE2"))
    rows = shown_rows(player)
    assert rows and set(player.df[bp.RECORDER_COLUMN].iloc[rows]) == {"MOTTE2"}
    assert "angezeigt" in player.review_summary_label.text()

    # Nacht: nur Erkennungen dieser Nacht (12 bis 12 Uhr)
    night = player.night_filter.itemData(1)
    player.night_filter.setCurrentIndex(1)
    nights = bp.detection_nights(player.df).iloc[shown_rows(player)]
    assert (nights == pd.Timestamp(night)).all()

    # Auswahl bleibt nach erneutem Füllen erhalten
    player.update_filter_choices()
    assert player.night_filter.currentData() == night
    assert player.recorder_filter.currentData() == "MOTTE2"

    player.recorder_filter.setCurrentIndex(0)
    player.night_filter.setCurrentIndex(0)
    assert len(shown_rows(player)) == len(player.df)

    # Nur ein Recorder: keine Auswahl
    load_motte1(player, examples)
    assert not player.recorder_filter.isVisibleTo(player)


def test_time_filter_clock_and_sun(bp, player, examples):
    first = str(examples / MOTTE1_CSV)
    load_motte1(player, examples)

    # Ohne Standort: Hinweis, Sonnenfilter zeigt nichts
    player.time_filter.setCurrentIndex(player.time_filter.findData(bp.TIME_FILTER_NIGHT))
    assert "Standort fehlt" in player.time_hint.text()
    assert shown_rows(player) == []

    # Uhrzeit 00:00 bis 03:00
    player.time_filter.setCurrentIndex(player.time_filter.findData(bp.TIME_FILTER_CLOCK))
    assert player.time_from_edit.isVisibleTo(player)
    assert not player.time_from_spin.isVisibleTo(player)
    from PyQt5.QtCore import QTime
    player.time_from_edit.setTime(QTime(0, 0))
    player.time_to_edit.setTime(QTime(3, 0))
    times = bp.detection_times(player.df).iloc[shown_rows(player)]
    assert len(times) and (times.dt.hour < 3).all()

    # Mit Standort: Nacht zwischen SU und SA
    bp.write_location_file(bp.location_file_path(first), {"MOTTE1": MUNICH})
    player.load_csv(first)
    player.time_filter.setCurrentIndex(player.time_filter.findData(bp.TIME_FILTER_NIGHT))
    assert player.time_hint.text() == ""
    rows = shown_rows(player)
    assert rows
    assert (player.df[bp.SUN_AFTER_SUNSET_COLUMN].iloc[rows] >= 0).all()
    assert (player.df[bp.SUN_BEFORE_SUNRISE_COLUMN].iloc[rows] >= 0).all()

    # Zeitfenster um Sonnenuntergang: Werte gelten je Art des Fensters
    player.time_filter.setCurrentIndex(player.time_filter.findData(bp.TIME_FILTER_SUNSET))
    assert player.time_from_spin.value() == -30
    player.time_to_spin.setValue(240)
    minutes = player.df[bp.SUN_AFTER_SUNSET_COLUMN].iloc[shown_rows(player)]
    assert minutes.between(-30, 240).all()

    # Gespeichert für den nächsten Start
    assert player.settings.value("table_time_filter") == bp.TIME_FILTER_SUNSET
    assert player.settings.value("table_time_filter_sunset") == "-30,240"


def test_filters_apply_to_bulk_review(bp, player, examples, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    load_both(player, examples)
    player.recorder_filter.setCurrentIndex(player.recorder_filter.findData("MOTTE2"))
    monkeypatch.setattr(
        bp.QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes)
    )

    player.bulk_review(bp.STATUS_REJECTED)

    motte2 = player.df[bp.RECORDER_COLUMN] == "MOTTE2"
    assert (player.df.loc[motte2, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED).all()
    assert (player.df.loc[~motte2, bp.REVIEW_COLUMN] == bp.STATUS_NONE).all()


# Fortschritt der Prüfung
# ------------------------------------------------------------

def test_review_progress_display(bp, player, examples, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    load_motte1(player, examples)
    total = len(player.df)

    assert player.review_progress_bar.isVisibleTo(player)
    assert player.review_progress_bar.value() == 0
    text = player.review_summary_label.text().replace("\u202f", "")
    assert f"von {total} (0 %)" in text

    # Eine Prüfung: noch unter 1 %
    model = player.proxy_model.sourceModel()
    column = player.df.columns.get_loc(bp.REVIEW_COLUMN)
    model.setData(model.index(0, column), bp.STATUS_CONFIRMED)
    assert "Geprüft: 1 von" in player.review_summary_label.text()

    # Alle übrigen auf einmal
    monkeypatch.setattr(
        bp.QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes)
    )
    player.bulk_review(bp.STATUS_CONFIRMED)

    assert player.review_progress_bar.value() == 100
    assert "(100 %)" in player.review_summary_label.text()

    # Artfilter auf eine Art: deren Stand
    player.filter_edit.setText("Waldkauz")
    QTest.qWait(50)
    assert "Waldkauz:" in player.review_summary_label.text()


# Abhören: Verstärkung, Filter, Tempo
# ------------------------------------------------------------

def test_listening_settings_reach_playback(bp, player, examples):
    load_motte1(player, examples)

    player.gain_spin.setValue(12)
    player.filter_checkbox.setChecked(True)
    player.filter_low_spin.setValue(400)
    player.max_frequency_combo.setCurrentIndex(player.max_frequency_combo.findData(4000))
    player.speed_combo.setCurrentIndex(player.speed_combo.findData(0.5))

    expected = bp.PlaybackEffects(gain_db=12, low_hz=400, high_hz=4000, speed=0.5)
    assert player.audio.effects == expected
    assert player.reference_audio.effects == expected
    assert player.filter_high_label.text() == "bis 4 kHz"

    # Beim Abspielen bekommt das Backend die Einstellungen
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    show_row(player, row)
    assert player.audio.player.effects == expected

    # Filter aus: keine Grenzen mehr
    player.filter_checkbox.setChecked(False)
    assert player.audio.player.effects == bp.PlaybackEffects(gain_db=12, speed=0.5)

    # Gespeichert
    assert player.settings.value("playback_gain_db", type=int) == 12
    assert player.settings.value("playback_speed", type=float) == 0.5


# ------------------------------------------------------------
# xeno-canto-Batch
# ------------------------------------------------------------

def test_location_dialog_details(bp, player, examples, monkeypatch, tmp_path):
    load_motte1(player, examples)
    player.tile_fetcher = fake_tiles([])

    dialog = bp.LocationDialog(
        player.recorder_names(), {}, {}, player.guess_file_timezone,
        str(tmp_path / "tiles"), tile_fetcher=player.tile_fetcher,
    )

    # Ohne Standort sind Land, Ort und Höhe gesperrt
    assert not dialog.country_edit.isEnabled()
    assert not dialog.lookup_button.isEnabled()

    dialog.coordinates_edit.setText("48.137, 11.575")
    dialog.coordinates_edited("48.137, 11.575")
    assert dialog.country_edit.isEnabled()

    QTest.keyClicks(dialog.country_edit, "Germany")
    QTest.keyClicks(dialog.elevation_edit, "520")

    # Abfrage aus dem Netz (hier ohne Netz) füllt den Ortsnamen
    monkeypatch.setattr(
        bp.location_dialog, "fetch_place_details",
        lambda lat, lon: {"country": "Germany", "place": "München, Bavaria", "elevation": 519},
    )
    dialog.lookup_details()
    assert dialog.place_edit.text() == "München, Bavaria"

    # Neue Koordinaten behalten Land, Ort und Höhe
    dialog.map_clicked(48.2, 11.6)
    location = dialog.locations()["MOTTE1"]
    assert (location["lat"], location["country"], location["place"], location["elevation"]) == (
        48.2, "Germany", "München, Bavaria", 519,
    )

    # Ungültige Höhe wird nicht übernommen
    dialog.elevation_edit.clear()
    QTest.keyClicks(dialog.elevation_edit, "hoch")
    assert dialog.locations()["MOTTE1"]["elevation"] == 519
    assert "Höhe nicht erkannt" in dialog.coordinates_hint.text()


def test_export_xc_batch(bp, player, examples, tmp_path, monkeypatch):
    import zipfile

    load_motte1(player, examples)
    rows = rows_with_wav(bp, player, "Waldkauz")
    for row in rows[:2]:
        player.df.at[row, bp.REVIEW_COLUMN] = bp.STATUS_CONFIRMED

    player.locations = {"MOTTE1": {
        "lat": 48.137, "lon": 11.575, "timezone": "UTC+1",
        "country": "Germany", "place": "München, Bayern", "elevation": 520,
    }}

    target = tmp_path / "xc"
    target.mkdir()

    player.filter_edit.setText("Waldkauz")
    player.settings.setValue("export/xc_batch", True)
    player.settings.setValue("xeno_canto_batch/recordist", "Erika Muster")

    seen = {}

    def accept_xc(self):
        seen["report"] = self.report.toPlainText()
        seen["recordist"] = self.recordist_edit.text()
        return QDialog.Accepted

    def accept_export(self):
        seen["export_summary"] = self.summary_label.text()
        seen["status_enabled"] = self.status_checkboxes[bp.STATUS_CONFIRMED].isEnabled()
        return QDialog.Accepted

    monkeypatch.setattr(bp.ExportDialog, "exec_", accept_export)
    monkeypatch.setattr(bp.XcBatchDialog, "exec_", accept_xc)
    monkeypatch.setattr(
        bp.QFileDialog, "getExistingDirectory", staticmethod(lambda *args: str(target))
    )
    monkeypatch.setattr(bp.QMessageBox, "exec_", lambda self: 0)

    player.export_dataset()
    wait_until(lambda: player.copy_worker is None, timeout=30)

    assert not seen["status_enabled"]
    assert "bestätigten Erkennungen" in seen["export_summary"]
    assert seen["recordist"] == "Erika Muster"
    assert "Alle Pflichtangaben sind vorhanden." in seen["report"]

    csv_files = glob.glob(str(target / "xeno-canto_batch_*.csv"))
    zip_files = glob.glob(str(target / "xeno-canto_batch_*.zip"))
    assert len(csv_files) == 1 and len(zip_files) == 1

    table = pd.read_csv(csv_files[0], dtype=str, keep_default_na=False)
    assert list(table.columns) == bp.XC_COLUMNS
    assert 1 <= len(table) <= 2
    assert set(table["genus"]) == {"Strix"} and set(table["species"]) == {"aluco"}
    assert set(table["recordist name"]) == {"Erika Muster"}
    assert table["recording date"].str.fullmatch(r"2026-0[23]-\d\d").all()
    assert table["time of day"].str.fullmatch(r"\d\d:\d\d").all()
    assert (table["elevation"] == "520").all()

    names = zipfile.ZipFile(zip_files[0]).namelist()
    assert sorted(names) == sorted(table["filename"])
    for name in names:
        assert os.path.isfile(target / bp.XC_AUDIO_FOLDER / name)


def test_export_dialog_xc_mode_keeps_own_settings(bp, player, examples):
    load_motte1(player, examples)
    statuses = {bp.STATUS_CONFIRMED, bp.STATUS_UNCERTAIN}
    dialog = bp.ExportDialog(
        player.df, ["Waldkauz"], None, player, statuses=statuses,
        excerpts=True, padding=1.0, xc_padding=6.0,
    )
    assert dialog.padding_spin.value() == 1.0

    dialog.xc_checkbox.setChecked(True)
    shown = {s for s, c in dialog.status_checkboxes.items() if c.isChecked()}
    assert shown == {bp.STATUS_CONFIRMED}
    assert dialog.padding_spin.value() == 6.0
    assert dialog.ok_button.text() == "Weiter …"
    # Gemerkt wird weiter die eigene Auswahl
    assert dialog.statuses() == statuses and dialog.padding() == 1.0

    dialog.padding_spin.setValue(8.0)
    dialog.xc_checkbox.setChecked(False)
    assert dialog.statuses() == statuses
    assert dialog.padding_spin.value() == 1.0 and dialog.xc_padding() == 8.0


# Raven-Selection-Table
# ------------------------------------------------------------

def test_open_raven_selection_table(bp, player, examples):
    table = str(examples / "Card 1" / "BirdNET_SelectionTable.txt")
    player.load_csv(table)

    assert len(player.df) == 3733
    assert "Raven-Selection-Table" in player.status_label.text()
    assert "Ohne wissenschaftlichen Namen" not in player.status_label.text()
    assert player.score_label() == "BirdNET-Confidence"

    # WAV-Dateien werden wie bei der BirdNET-CSV in testdata/ gefunden
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    assert player.df.at[row, "Scientific name"] == "Strix aluco"
    show_row(player, row)

    # Prüfung in eigener Prüfdatei neben der Tabelle
    QTest.keyClick(player.table, Qt.Key_S)
    player.flush_reviews()   # sonst erst nach einer Pause im Hintergrund
    review = bp.read_review_file(bp.review_file_path(table))
    assert list(review[bp.REVIEW_COLUMN]) == [bp.STATUS_CONFIRMED]
    assert review_path_name(bp, table) == "BirdNET_SelectionTable.pruefung.csv"

    # Erneut geöffnet: Prüfung ist wieder da
    player.load_csv(table)
    assert player.df.at[row, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED


def review_path_name(bp, table):
    return os.path.basename(bp.review_file_path(table))


def test_raven_table_without_birdnet_csv_names_missing(bp, player, examples):
    for path in (examples / "Card 1").glob("*.csv"):
        path.unlink()

    player.load_csv(str(examples / "Card 1" / "BirdNET_SelectionTable.txt"))

    text = player.status_label.text()
    assert "Ohne wissenschaftlichen Namen" in text
    assert "artnamen_de.csv" in text
    assert player.df.loc[player.df["Common name"] == "Waldkauz", "Scientific name"].eq("Strix aluco").all()


def test_playback_continues_while_editing_species(bp, player, examples, monkeypatch):
    """Doppelklick in „Korrigierte Art“ und Auswahl per Enter stoppen nichts."""

    from PyQt5.QtWidgets import QApplication, QComboBox

    load_motte1(player, examples)
    row = rows_with_wav(bp, player, "Waldkauz")[0]
    proxy_row = show_row(player, row)
    player.activateWindow()

    calls = []
    for name in ("play_segment", "stop"):
        original = getattr(player.audio, name)

        def record(*args, name=name, original=original):
            calls.append(name)
            return original(*args)

        monkeypatch.setattr(player.audio, name, record)

    column = player.df.columns.get_loc(bp.CORRECTED_COLUMN)
    index = player.proxy_model.index(proxy_row, column)
    player.table.scrollTo(index)
    viewport = player.table.viewport()
    pos = player.table.visualRect(index).center()

    QTest.mouseClick(viewport, Qt.LeftButton, pos=pos)
    QTest.mouseDClick(viewport, Qt.LeftButton, pos=pos)
    QTest.mouseRelease(viewport, Qt.LeftButton, pos=pos)
    editor = viewport.findChild(QComboBox)
    assert editor is not None

    # Aus der aufgeklappten Liste mit Enter wählen
    editor.showPopup()
    QTest.qWait(300)
    popup = QApplication.activePopupWidget()
    assert popup is not None
    QTest.keyClick(popup.windowHandle(), Qt.Key_Space)
    QTest.keyClick(popup.windowHandle(), Qt.Key_Down)
    QTest.keyClick(popup.windowHandle(), Qt.Key_Return)
    QTest.qWait(50)
    species = editor.currentText()
    assert species
    assert QApplication.activePopupWidget() is None

    # und übernehmen
    QTest.keyClick(player.windowHandle(), Qt.Key_Return)
    QTest.qWait(50)
    assert player.df.at[row, bp.CORRECTED_COLUMN] == species

    assert calls == []
    assert player.audio.is_playing()


def test_click_on_playing_row_keeps_playing(bp, player, examples, monkeypatch):
    """Klicks in die laufende Zeile und Sortieren stören die Wiedergabe nicht."""

    load_motte1(player, examples)
    first, second = rows_with_wav(bp, player, "Waldkauz")[:2]
    show_row(player, first)
    assert player.audio.is_playing()

    calls = []
    for name in ("play_segment", "stop"):
        original = getattr(player.audio, name)

        def record(*args, name=name, original=original):
            calls.append(name)
            return original(*args)

        monkeypatch.setattr(player.audio, name, record)

    def click(row, column):
        source = player.proxy_model.sourceModel()
        index = player.proxy_model.mapFromSource(source.index(row, column))
        player.table.scrollTo(index)
        QTest.mouseClick(
            player.table.viewport(), Qt.LeftButton,
            pos=player.table.visualRect(index).center(),
        )
        assert player.table.currentIndex() == index

    columns = [
        column for column in range(len(player.df.columns))
        if not player.table.isColumnHidden(column)
    ]
    assert len(columns) > 5
    for column in columns:
        click(first, column)

    # Auch nach dem Umsortieren ist es noch dieselbe Zeile
    name_column = player.df.columns.get_loc("Common name")
    player.table.sortByColumn(name_column, Qt.DescendingOrder)
    click(first, name_column)

    assert calls == []
    assert player.audio.is_playing()

    # Eine andere Zeile wird abgespielt
    click(second, name_column)
    assert calls == ["play_segment"]
    assert player.spectrogram_row == second

    # Nach dem Stoppen spielt ein Klick dieselbe Zeile wieder ab
    player.stop_all()
    calls.clear()
    click(second, name_column)
    assert calls == ["play_segment"]


def test_footer_and_about_dialog(bp, player, monkeypatch):
    from gegenhoerer import main_window

    opened = []
    monkeypatch.setattr(
        main_window.QDesktopServices, "openUrl",
        staticmethod(lambda url: opened.append(url.toString())),
    )
    monkeypatch.setattr(
        main_window.AboutDialog, "exec_",
        lambda dialog: opened.append(dialog.text_label.text()),
    )

    assert bp.AUTHOR in player.footer_label.text()

    player.footer_label.linkActivated.emit(bp.AUTHOR_WEBSITE)
    assert opened == [bp.AUTHOR_WEBSITE]

    player.footer_label.linkActivated.emit("about")
    for text in (f"Gegenhörer {bp.VERSION}", bp.AUTHOR, bp.AUTHOR_EMAIL, "GPL-3.0-or-later", *bp.ABOUT_AUTHOR, *bp.ABOUT_PROGRAM):
        assert text in opened[1]

    # Der Text ist ganz zu sehen
    dialog = bp.AboutDialog(player)
    dialog.show()
    label = dialog.text_label
    assert label.height() >= label.heightForWidth(label.width())
    assert not dialog.icon_label.pixmap().isNull()
    dialog.close()


def test_app_icon_has_all_sizes(qapp):
    from gegenhoerer.system import app_icon

    sizes = {size.width() for size in app_icon().availableSizes()}
    assert {16, 32, 48, 256, 1024} <= sizes
