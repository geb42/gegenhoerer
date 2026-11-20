"""
Große Datensätze (Issue #13): vektorisierte Berechnungen, Filter und
Sortierung der Tabelle, verzögertes Speichern der Prüfdatei.

Die schnellen Fassungen werden mit einfachen Zeile-für-Zeile-Fassungen
verglichen, wie sie vorher im Player steckten. Ein Test öffnet eine
synthetische Saison mit 50 000 Erkennungen; die Zeitgrenzen dort sind
großzügig (vielfach über den gemessenen Werten), damit er auch auf
langsamen Testrechnern stabil bleibt.
"""

import os
import time

import numpy as np
import pandas as pd
import pytest

from PyQt5.QtCore import QModelIndex, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QTableView

from test_gui import load_motte1, wait_until


# ------------------------------------------------------------
# Berechnung je verschiedenem Wert
# ------------------------------------------------------------

def test_map_unique_matches_elementwise(bp):
    values = pd.Series(["b", "a", None, "b", np.nan, "a", ""], dtype=object)
    calls = []

    def describe(value):
        calls.append(value)
        return "fehlt" if bp.is_missing(value) else value.upper()

    result = bp.map_unique(values, describe)

    assert list(result) == ["B", "A", "fehlt", "B", "fehlt", "A", ""]
    # „a“, „b“ und „“ einmal, die beiden fehlenden Werte einzeln
    assert len(calls) == 5

    assert list(bp.map_unique(pd.Series([], dtype=object), describe)) == []
    assert list(bp.map_unique([None, None], describe)) == ["fehlt", "fehlt"]


def test_review_keys_match_review_key(bp):
    raw = pd.DataFrame({
        "File": ["/a/x.WAV", "/a/x.WAV", None, "/b/y.WAV"],
        "Start (s)": [27.0, 3.00049, np.nan, 27.0],
        "End (s)": ["30", "6.0004", "", "30.0"],
        "Scientific name": ["Strix aluco", np.nan, "Strix aluco", "Tyto alba"],
        "Common name": "",
        "Confidence": 0.5,
    })

    expected = [
        bp.review_key(*values)
        for values in zip(*(raw[c] for c in bp.REVIEW_KEY_COLUMNS))
    ]

    assert bp.review_keys_from_dataframe(raw) == expected
    assert expected[1] == ("/a/x.WAV", 3.0, 6.0, "")


def test_apply_reviews_last_duplicate_wins(bp):
    df = pd.DataFrame({
        "File": ["/a/x.WAV", "/a/x.WAV"],
        "Start (s)": [0.0, 3.0],
        "End (s)": [3.0, 6.0],
        "Scientific name": ["Strix aluco", "Strix aluco"],
        "Common name": "Waldkauz",
        "Confidence": 0.5,
    })
    for column in bp.REVIEW_COLUMNS:
        df[column] = ""

    review = pd.DataFrame(
        [
            ["/a/x.WAV", "0.0", "3.0", "Strix aluco", "Waldkauz", "0.5", "falsch", "", ""],
            ["/a/x.WAV", "0", "3", "Strix aluco", "Waldkauz", "0.5", "bestätigt", "", "2."],
            ["/alt.WAV", "0", "3", "Bubo bubo", "Uhu", "0.5", "falsch", "", ""],
        ],
        columns=bp.REVIEW_FILE_COLUMNS,
    )

    matched, unmatched = bp.apply_reviews(df, bp.review_keys_from_dataframe(df), review)

    assert matched == 1
    assert df[bp.REVIEW_COLUMN].tolist() == [bp.STATUS_CONFIRMED, ""]
    assert df[bp.NOTE_COLUMN].tolist() == ["2.", ""]
    assert unmatched["File"].tolist() == ["/alt.WAV"]


def test_recorder_names_match_recorder_name(bp):
    paths = [
        "/a/MOTTE1/20260227/x.WAV", "C:\\Daten\\MOTTE2\\20260227\\y.wav",
        "\\\\server\\M3\\20260101\\20260102\\z.wav", "MOTTE1/x.wav", "x.wav",
        "a/b/", "/20260227/x.wav", "", None, np.nan,
    ]

    assert list(bp.recorder_names(np.array(paths, dtype=object))) == [
        bp.recorder_name(path) for path in paths
    ]


def test_sun_columns_each_row_like_alone(bp):
    """Vektorisiert berechnet: jede Zeile wie bei einer Berechnung für sich allein."""

    locations = {
        "M": {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"},
        "N": {"lat": 78.2, "lon": 15.6, "timezone": "UTC"},   # Polartag/-nacht
        "K": {"lat": 50.0, "lon": 8.0, "timezone": "unlesbar"},
    }
    rng = np.random.default_rng(1)
    count = 60
    times = pd.Series(
        pd.Timestamp("2026-03-20 18:00")
        + pd.to_timedelta(rng.integers(0, 90 * 86400, count), unit="s")
    )
    times[::7] = pd.NaT
    recorders = list(rng.choice(["M", "N", "K", "X"], count))

    sun = bp.sun_columns(times, recorders, locations)

    for row in range(count):
        alone = bp.sun_columns(times.iloc[[row]], [recorders[row]], locations)
        for column in sun.columns:
            a, b = sun[column].iloc[row], alone[column].iloc[0]
            assert (pd.isna(a) and pd.isna(b)) or a == b, (row, column)


def test_review_file_writer_in_order_with_errors(bp, tmp_path):
    columns = {
        "Start (s)": np.array([0.0, 3.0]),
        "End (s)": np.array([3.0, 6.0]),
        "Scientific name": np.array(["Strix aluco", "Tyto alba"], dtype=object),
        "Common name": np.array(["Waldkauz", "Schleiereule"], dtype=object),
        "Confidence": np.array([0.5, 0.7]),
        bp.REVIEW_COLUMN: np.array(["bestätigt", ""], dtype=object),
        bp.CORRECTED_COLUMN: np.array(["", ""], dtype=object),
        bp.NOTE_COLUMN: np.array(["", ""], dtype=object),
    }
    files = ["/a/x.WAV", "/a/x.WAV"]
    path = str(tmp_path / "x.pruefung.csv")

    writer = bp.ReviewFileWriter()
    writer.submit("erste", path, columns, files)

    later = dict(columns)
    later[bp.REVIEW_COLUMN] = np.array(["bestätigt", "falsch"], dtype=object)
    writer.submit("zweite", path, later, files)
    writer.submit("kaputt", str(tmp_path / "fehlt" / "x.pruefung.csv"), later, files)

    done = writer.finished(wait=True)

    assert [owner for owner, _error in done] == ["erste", "zweite", "kaputt"]
    assert done[0][1] is None and done[1][1] is None
    assert isinstance(done[2][1], OSError)
    assert not writer.pending()

    # Der spätere Auftrag gilt
    assert bp.read_review_file(path)[bp.REVIEW_COLUMN].tolist() == ["bestätigt", "falsch"]

    # Noch nichts geprüft: keine leere Datei anlegen
    empty = dict(columns)
    empty[bp.REVIEW_COLUMN] = np.array(["", ""], dtype=object)
    writer.submit("leer", str(tmp_path / "leer.pruefung.csv"), empty, files)
    writer.finished(wait=True)
    assert not os.path.exists(tmp_path / "leer.pruefung.csv")


# ------------------------------------------------------------
# Filter und Sortierung der Tabelle
# ------------------------------------------------------------

def random_detections(bp, count=3000, seed=7):
    rng = np.random.default_rng(seed)
    names = np.array(
        ["Waldkauz", "waldkauz", "Waldohreule", "Amsel", "Motor", " ", None], dtype=object
    )
    corrected = np.array(["", "", "", "", "", "Uhu", "Amsel", "  "], dtype=object)

    df = pd.DataFrame({
        "Start (s)": rng.integers(0, 19, count) * 3.0,
        "Common name": names[rng.integers(0, len(names), count)],
        "Confidence": np.round(rng.uniform(0, 1, count), 1),
        bp.SUN_COLUMN: "",
        bp.REVIEW_COLUMN: rng.choice(["", "bestätigt", "falsch", "unsicher"], count),
        bp.CORRECTED_COLUMN: corrected[rng.integers(0, len(corrected), count)],
        "File": [f"/a/{i % 97:03d}.WAV" for i in range(count)],
        bp.SUN_AFTER_SUNSET_COLUMN: np.round(rng.uniform(-60, 600, count)),
    })
    df.loc[rng.random(count) < 0.05, "Confidence"] = np.nan
    df.loc[rng.random(count) < 0.1, bp.SUN_AFTER_SUNSET_COLUMN] = np.nan

    return df


def make_proxy(bp, df, qapp):
    model = bp.PandasModel(
        df, editable_columns=[bp.CORRECTED_COLUMN], status_column=bp.REVIEW_COLUMN
    )
    proxy = bp.DetectionFilterProxyModel()
    proxy.setSourceModel(model)
    columns = df.columns
    proxy.set_columns(
        [columns.get_loc("Common name"), columns.get_loc(bp.CORRECTED_COLUMN)],
        columns.get_loc(bp.REVIEW_COLUMN),
        columns.get_loc("Confidence"),
    )
    return model, proxy


def species_of(bp, df, row):
    """Art einer Zeile wie früher im Proxy: korrigierte Art, sonst BirdNET-Art."""
    for column in (bp.CORRECTED_COLUMN, "Common name"):
        value = df[column].iat[row]
        if not bp.is_missing(value) and str(value).strip():
            return str(value)
    return ""


def confidence_of(df, row):
    value = df["Confidence"].iat[row]
    return float("-inf") if np.isnan(value) else float(value)


def reference_rows(bp, df, text="", status=None, confidence=(0.0, 1.0),
                   flagged=(), top_n=0):
    """Gefilterte Zeilen wie früher: jede Zeile einzeln geprüft."""

    rows = []

    for row in range(len(df)):
        if flagged and row not in flagged:
            continue
        if status is not None and df[bp.REVIEW_COLUMN].iat[row] != status:
            continue
        if confidence != (0.0, 1.0):
            value = df["Confidence"].iat[row]
            if bp.is_missing(value) or not (
                confidence[0] - 1e-9 <= value <= confidence[1] + 1e-9
            ):
                continue
        if text and not any(
            not bp.is_missing(df[c].iat[row]) and text in str(df[c].iat[row]).casefold()
            for c in ("Common name", bp.CORRECTED_COLUMN)
        ):
            continue
        rows.append(row)

    if top_n:
        best = {}
        for row in rows:
            best.setdefault(species_of(bp, df, row), []).append(row)
        top = set()
        for group in best.values():
            group.sort(key=lambda row: (-confidence_of(df, row), row))
            top.update(group[:top_n])
        rows = [row for row in rows if row in top]

    return rows


@pytest.mark.parametrize("settings", [
    {},
    {"text": "kauz"},
    {"text": "AMSEL"},
    {"status": ""},
    {"status": "falsch", "text": "eule"},
    {"confidence": (0.3, 0.5)},
    {"flagged": True},
    {"top_n": 1},
    {"top_n": 3, "status": "bestätigt"},
    {"top_n": 5, "confidence": (0.2, 0.8), "text": "a"},
])
def test_proxy_filter_matches_row_by_row(bp, qapp, settings):
    df = random_detections(bp)
    model, proxy = make_proxy(bp, df, qapp)

    flagged = set()
    if settings.get("flagged"):
        flagged = set(range(0, len(df), 3))
        model.set_flags(df.columns.get_loc("Common name"), flagged)
        proxy.set_flagged_only(True)

    proxy.set_species_text(settings.get("text", ""))
    proxy.set_review_status(settings.get("status"))
    proxy.set_confidence_range(*settings.get("confidence", (0.0, 1.0)))
    proxy.set_top_n(settings.get("top_n", 0))

    expected = reference_rows(
        bp, df, settings.get("text", "").strip().casefold(), settings.get("status"),
        settings.get("confidence", (0.0, 1.0)), flagged, settings.get("top_n", 0),
    )

    assert proxy.source_rows().tolist() == expected
    assert proxy.rowCount() == len(expected)

    # Abbildung in beide Richtungen
    for proxy_row, row in list(enumerate(expected))[:50]:
        assert proxy.mapToSource(proxy.index(proxy_row, 0)).row() == row
        assert proxy.mapFromSource(model.index(row, 0)).row() == proxy_row
        assert proxy.headerData(proxy_row, Qt.Vertical) == str(row + 1)


def reference_order(keys, descending):
    """Fehlende Werte (None) ans Ende, sonst stabil nach Wert sortiert."""
    rows = range(len(keys))
    present = sorted(
        (r for r in rows if keys[r] is not None), key=keys.__getitem__, reverse=descending
    )
    return present + [r for r in rows if keys[r] is None]


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("column", [
    "Confidence", "Start (s)", "File", "Prüfung", "Sonne",
])
def test_proxy_sort_matches_reference(bp, qapp, column, descending):
    df = random_detections(bp)
    model, proxy = make_proxy(bp, df, qapp)
    index = df.columns.get_loc(column)
    order = Qt.DescendingOrder if descending else Qt.AscendingOrder

    proxy.sort(index, order)

    keys = [model.data(model.index(row, index), bp.SORT_ROLE) for row in range(len(df))]
    assert proxy.source_rows().tolist() == reference_order(keys, descending)

    # Zurück zur Reihenfolge der CSV
    proxy.sort(-1)
    assert proxy.source_rows().tolist() == list(range(len(df)))


@pytest.mark.parametrize("descending", [False, True])
def test_proxy_sort_by_species_best_first(bp, qapp, descending):
    df = random_detections(bp)
    model, proxy = make_proxy(bp, df, qapp)

    proxy.sort(df.columns.get_loc("Common name"),
               Qt.DescendingOrder if descending else Qt.AscendingOrder)

    # Innerhalb einer Art die beste zuerst, bei Gleichstand die frühere Zeile
    rows = sorted(range(len(df)), key=lambda row: -confidence_of(df, row))
    rows.sort(key=lambda row: species_of(bp, df, row).casefold(), reverse=descending)

    assert proxy.source_rows().tolist() == rows


def test_proxy_follows_changes_and_keeps_current_row(bp, qapp):
    df = random_detections(bp, count=400)
    model, proxy = make_proxy(bp, df, qapp)
    review = df.columns.get_loc(bp.REVIEW_COLUMN)

    view = QTableView()
    view.setModel(proxy)
    view.setSelectionBehavior(QTableView.SelectRows)

    proxy.set_review_status("")   # nur ungeprüfte
    unreviewed = proxy.source_rows().tolist()
    current, other = unreviewed[10], unreviewed[3]
    view.setCurrentIndex(proxy.mapFromSource(model.index(current, 0)))

    def current_source_row():
        index = view.currentIndex()
        return proxy.mapToSource(index).row() if index.isValid() else None

    # Andere Zeile geprüft: verschwindet, die aktuelle Zeile bleibt aktuell
    model.setData(model.index(other, review), bp.STATUS_CONFIRMED)
    assert other not in proxy.source_rows().tolist()
    assert proxy.rowCount() == len(unreviewed) - 1
    assert current_source_row() == current
    assert view.selectionModel().isRowSelected(view.currentIndex().row(), QModelIndex())

    # Filter ändern: die aktuelle Zeile bleibt gewählt, solange sie sichtbar ist
    proxy.set_review_status(None)
    assert current_source_row() == current
    proxy.set_species_text("gibt es nicht")
    assert proxy.rowCount() == 0 and current_source_row() is None
    proxy.set_species_text("")

    # Sortiert nach Prüfung: eine geänderte Zeile wandert an ihren Platz
    proxy.sort(review)
    model.setData(model.index(current, review), bp.STATUS_REJECTED)
    assert proxy.source_rows().tolist()[-1] == max(
        row for row in range(len(df)) if model.raw_value(row, review) == bp.STATUS_REJECTED
    )
    statuses = [model.raw_value(row, review) for row in proxy.source_rows()]
    ranks = [bp.REVIEW_SORT_ORDER[s] for s in statuses]
    assert ranks == sorted(ranks)

    # Neue Tabelle: alles neu
    other_model, _ = make_proxy(bp, df.iloc[:5].reset_index(drop=True), qapp)
    proxy.setSourceModel(other_model)
    assert proxy.rowCount() == 5


# ------------------------------------------------------------
# Prüfdatei: verzögert und im Hintergrund speichern
# ------------------------------------------------------------

def test_review_saved_after_pause_and_on_close(bp, player, examples, messages):
    csv = load_motte1(player, examples)
    path = bp.review_file_path(csv)

    player.table.setFocus()
    player.table.select_row(0)
    QTest.keyClick(player.table, Qt.Key_S)

    # Nicht sofort, sondern nach einer Pause im Hintergrund
    assert player.df.at[0, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED
    assert not os.path.exists(path)
    assert player.review_save_timer.isActive()

    wait_until(lambda: os.path.exists(path), timeout=10)
    assert bp.read_review_file(path)[bp.REVIEW_COLUMN].tolist() == [bp.STATUS_CONFIRMED]

    # Beim Schließen wird sofort gespeichert
    QTest.keyClick(player.table, Qt.Key_D)
    player.close()
    assert sorted(bp.read_review_file(path)[bp.REVIEW_COLUMN]) == [
        bp.STATUS_CONFIRMED, bp.STATUS_UNCERTAIN,
    ]


def test_review_save_error_is_reported(bp, player, examples, messages):
    csv = load_motte1(player, examples)

    # Statt der Prüfdatei liegt dort ein Ordner -> Schreiben schlägt fehl
    os.makedirs(bp.review_file_path(csv))

    player.table.setFocus()
    player.table.select_row(0)
    QTest.keyClick(player.table, Qt.Key_S)
    player.flush_reviews()

    assert any(m[1] == "Prüfung nicht gespeichert" for m in messages)
    assert "Speichern fehlgeschlagen" in player.review_summary_label.text()


def test_reopen_writes_pending_reviews_first(bp, player, examples):
    csv = load_motte1(player, examples)

    player.table.setFocus()
    player.table.select_row(0)
    QTest.keyClick(player.table, Qt.Key_F)

    # Gleich wieder geöffnet: die Prüfung ist schon in der Datei
    player.load_csv(csv)
    assert player.df.at[0, bp.REVIEW_COLUMN] == bp.STATUS_REJECTED


# ------------------------------------------------------------
# Eine Saison mit 50 000 Erkennungen
# ------------------------------------------------------------

def timed_action(qapp, action):
    started = time.perf_counter()
    action()
    qapp.processEvents()
    return time.perf_counter() - started


def test_large_dataset_stays_responsive(bp, player, qapp, tmp_path):
    from benchmarks.large_dataset import make_dataset

    csv = make_dataset(str(tmp_path / "saison"), 50_000, reviewed=0.2, with_wavs=False)
    player.spectrogram_checkbox.setChecked(False)

    seconds = timed_action(qapp, lambda: player.load_csv(csv))
    assert len(player.df) == 50_000
    assert (player.df[bp.REVIEW_COLUMN] != "").sum() == 10_000
    assert seconds < 30

    columns = player.df.columns
    proxy = player.proxy_model
    species = player.df["Common name"].value_counts().index[0]
    slow = {}

    def check(label, action):
        slow[label] = timed_action(qapp, action)

    for length in range(1, len(species) + 1):
        check(f"Artfilter {length}", lambda: player.filter_edit.setText(species[:length]))
    assert proxy.rowCount() == int(
        player.df["Common name"].str.casefold().str.contains(species.casefold(), regex=False).sum()
    )
    check("Artfilter leeren", lambda: player.filter_edit.setText(""))

    check("Ungeprüft", lambda: player.review_filter.setCurrentIndex(1))
    assert proxy.rowCount() == 40_000
    check("Alle", lambda: player.review_filter.setCurrentIndex(0))

    check("beste 3", lambda: player.top_filter.setCurrentIndex(2))
    check("beste N aus", lambda: player.top_filter.setCurrentIndex(0))

    for name in ("Confidence", "Common name", bp.REVIEW_COLUMN, "File"):
        check(f"Sortieren {name}", lambda: player.table.sortByColumn(
            columns.get_loc(name), Qt.DescendingOrder))

    player.table.sortByColumn(columns.get_loc("Confidence"), Qt.DescendingOrder)
    confidences = player.df["Confidence"].to_numpy()[proxy.source_rows()]
    assert (np.diff(confidences[~np.isnan(confidences)]) <= 0).all()

    # Prüfen per Taste
    player.table.setFocus()
    player.table.select_row(0)
    first = proxy.mapToSource(proxy.index(0, 0)).row()
    for number in range(10):
        check(f"Taste S {number}", lambda: QTest.keyClick(player.table, Qt.Key_S))
    assert player.df.at[first, bp.REVIEW_COLUMN] == bp.STATUS_CONFIRMED

    too_slow = {label: round(s, 2) for label, s in slow.items() if s > 3.0}
    assert not too_slow, too_slow

    player.flush_reviews()
    review = bp.read_review_file(bp.review_file_path(csv))
    assert len(review) >= 10_000
