# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Leistung bei großen Datensätzen messen (Issue #13).

    python benchmarks/large_dataset.py                 # 100 000 und 500 000 Zeilen
    python benchmarks/large_dataset.py 20000 --reviewed 0.5

Erzeugt in einem temporären Ordner eine synthetische BirdNET-CSV wie von
einer ganzen Saison (mehrere Recorder, Tagesordner, AudioMoth-Dateinamen,
Arten aus artnamen_de.csv mit wenigen häufigen und vielen seltenen Arten),
dazu die WAV-Dateien (Hardlinks auf eine stille Datei) und auf Wunsch eine
Prüfdatei. Gemessen wird im Hauptfenster ohne Bildschirm:

- Öffnen der CSV, aufgeschlüsselt nach Schritten
- Artfilter beim Tippen, Prüffilter, Confidence-Bereich, beste N je Art
- Sortieren nach Confidence und Art
- Prüfen per Taste (S) einschließlich Speichern der Prüfdatei
- Sammelbewertung und Rückgängig
- Artenübersicht: Öffnen und Aktualisieren nach Prüfungen bei offenem Fenster
- Diagramme und Schließen des Fensters

Abgespielt wird nichts (stiller Platzhalter wie in den Tests), Spektrogramm
und Referenzruf sind aus – gemessen wird nur, was mit der Größe der Tabelle
wächst. Die echten Einstellungen des Players bleiben unberührt.
"""

import argparse
import functools
import inspect
import os
import shutil
import sys
import tempfile
import time
import wave

import numpy as np
import pandas as pd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


# ============================================================
# Synthetische Daten
# ============================================================

NON_SPECIES = [("Engine", "Motor"), ("Dog", "Hund"), ("Human vocal", "Menschliche Stimme")]


def species_table():
    """(wissenschaftlicher Name, deutscher Name) aus artnamen_de.csv + Geräusche."""

    table = pd.read_csv(
        os.path.join(REPO, "artnamen_de.csv"), dtype=str, comment="#", encoding="utf-8-sig"
    ).dropna()

    return list(table.iloc[:, :2].itertuples(index=False, name=None)) + NON_SPECIES


def write_silent_wav(path, seconds=60, rate=8000):
    with wave.open(path, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\0\0" * int(seconds * rate))


def make_dataset(directory, rows, recorders=3, per_file=4.0, reviewed=0.0,
                 with_wavs=True, seed=13):
    """
    BirdNET-CSV mit rows Erkennungen in directory anlegen.

    Je Recorder und Nacht eine WAV-Datei pro Minute von 19:00 bis 6:00,
    im Mittel per_file Erkennungen je Datei. reviewed: Anteil der
    Erkennungen, die schon in der Prüfdatei stehen.
    Rückgabe: Pfad der CSV.
    """

    os.makedirs(directory, exist_ok=True)
    rng = np.random.default_rng(seed)
    species = species_table()

    # Wenige häufige, viele seltene Arten (Zipf-artig)
    weights = 1.0 / np.arange(1, len(species) + 1) ** 1.1
    weights /= weights.sum()

    files_per_night = 11 * 60
    file_count = max(1, int(np.ceil(rows / per_file)))
    nights = int(np.ceil(file_count / (recorders * files_per_night)))

    file_names = []
    first_night = pd.Timestamp("2026-03-01 19:00:00")

    for night in range(nights):
        for recorder in range(recorders):
            folder_day = (first_night + pd.Timedelta(days=night)).strftime("%Y%m%d")
            for minute in range(files_per_night):
                start = first_night + pd.Timedelta(days=night, minutes=minute)
                file_names.append(os.path.join(
                    f"MOTTE{recorder + 1}", folder_day,
                    f"24E1440163FA459{recorder}_{start:%Y%m%d_%H%M%S}.WAV",
                ))
                if len(file_names) == file_count:
                    break
            if len(file_names) == file_count:
                break
        if len(file_names) == file_count:
            break

    file_index = np.sort(rng.integers(0, len(file_names), rows))
    # Abschnitt innerhalb der Datei: laufende Nummer der Erkennung in der Datei
    rank = pd.Series(file_index).groupby(file_index).cumcount().to_numpy()
    start = (rank % 18) * 3.0
    species_index = rng.choice(len(species), size=rows, p=weights)
    names = np.array(species, dtype=object)

    files = np.array([os.path.join(directory, f) for f in file_names], dtype=object)

    df = pd.DataFrame({
        "Start (s)": start,
        "End (s)": start + 3.0,
        "Scientific name": names[species_index, 0],
        "Common name": names[species_index, 1],
        "Confidence": np.round(rng.uniform(0.1, 1.0, rows), 4),
        "File": files[file_index],
    })

    csv_path = os.path.join(directory, "Saison BirdNET_CombinedTable.csv")
    df.to_csv(csv_path, index=False)

    if with_wavs:
        # Hardlinks auf eine stille Datei; ext4 erlaubt höchstens 65 000
        # Links je Datei, deshalb alle 60 000 eine neue Vorlage
        template = None
        for number, path in enumerate(files.tolist()):
            if number % 60_000 == 0:
                template = os.path.join(directory, f"_stille_{number // 60_000}.wav")
                write_silent_wav(template)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                os.link(template, path)
            except OSError:
                # Ohne Hardlinks (z. B. FAT): kurze Datei statt Kopie der Vorlage
                write_silent_wav(path, seconds=1)

    if reviewed > 0:
        chosen = df.sample(frac=reviewed, random_state=seed)
        statuses = np.array(["bestätigt", "falsch", "unsicher"])
        review = chosen[["File", "Start (s)", "End (s)", "Scientific name",
                         "Common name", "Confidence"]].copy()
        review["Prüfung"] = statuses[rng.integers(0, 3, len(review))]
        review["Korrigierte Art"] = ""
        review["Notiz"] = ""
        review.to_csv(
            os.path.splitext(csv_path)[0] + ".pruefung.csv",
            index=False, encoding="utf-8-sig",
        )

    return csv_path


# ============================================================
# Zeitmessung
# ============================================================

class StepTimer:
    """Summiert die Laufzeit gewrappter Funktionen (inklusive Unteraufrufe)."""

    def __init__(self):
        self.totals = {}
        self.calls = {}
        self._patches = []

    def add(self, label, seconds):
        self.totals[label] = self.totals.get(label, 0.0) + seconds
        self.calls[label] = self.calls.get(label, 0) + 1

    def wrap(self, owner, name, label=None):
        static = inspect.getattr_static(owner, name)
        original = getattr(owner, name)
        label = label or name

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                self.add(label, time.perf_counter() - started)

        replacement = staticmethod(wrapper) if isinstance(static, staticmethod) else wrapper
        # Bei Objekten (statt Klassen/Modulen) steht die Methode in der Klasse:
        # beim Zurücksetzen nur den eigenen Eintrag wieder entfernen
        own = name in getattr(owner, "__dict__", {})
        self._patches.append((owner, name, static if own else None))
        setattr(owner, name, replacement)

    def reset(self):
        self.totals.clear()
        self.calls.clear()

    def restore(self):
        for owner, name, original in reversed(self._patches):
            if original is None:
                delattr(owner, name)
            else:
                setattr(owner, name, original)
        self._patches.clear()


class Results:
    def __init__(self):
        self.lines = []

    def add(self, label, seconds, note=""):
        self.lines.append((label, seconds, note))
        print(f"  {label:<48} {seconds * 1000:>10.0f} ms  {note}", flush=True)


def measure(qapp, action):
    """Laufzeit von action einschließlich Neuzeichnen der Oberfläche."""

    started = time.perf_counter()
    action()
    qapp.processEvents()
    return time.perf_counter() - started


# ============================================================
# Hauptfenster vorbereiten
# ============================================================

class SilentAudioPlayer:
    """Wiedergabe-Platzhalter wie in tests/conftest.py."""

    def __init__(self, path):
        self.path = path
        self.position_seconds = 0.0
        self.playing = False
        self.effects = None
        with wave.open(path, "rb") as wav:
            self.duration = wav.getnframes() / wav.getframerate()

    def position(self):
        return self.position_seconds

    def seek(self, seconds):
        self.position_seconds = float(seconds)

    def play(self):
        self.playing = True
        return True

    def is_playing(self):
        return self.playing

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False

    def close(self):
        self.playing = False

    def set_effects(self, effects):
        self.effects = effects


def prepare_player(work_directory):
    import gegenhoerer
    from PyQt5.QtCore import QSettings
    from PyQt5.QtWidgets import QApplication, QMessageBox

    qapp = QApplication.instance() or QApplication([])

    settings_file = os.path.join(work_directory, "einstellungen.ini")

    def patch(name, value):
        for key, module in list(sys.modules.items()):
            if (key == "gegenhoerer" or key.startswith("gegenhoerer.")) \
                    and hasattr(module, name):
                setattr(module, name, value)

    patch("QSettings", lambda *a, **k: QSettings(settings_file, QSettings.IniFormat))
    patch("create_audio_backend", SilentAudioPlayer)
    patch("reference_cache_directory", lambda: os.path.join(work_directory, "cache"))

    # Rückfragen: Sammelbewertung mit „Ja“, alles andere mit „Nein“
    def question(_parent, title, _text, *args, **kwargs):
        return QMessageBox.Yes if title == "Sammelbewertung" else QMessageBox.No

    def note(*_args, **_kwargs):
        return QMessageBox.Ok

    QMessageBox.question = staticmethod(question)
    for kind in ("information", "warning", "critical"):
        setattr(QMessageBox, kind, staticmethod(note))

    window = gegenhoerer.Gegenhoerer()
    window.resize(1500, 950)
    window.show()
    window.spectrogram_checkbox.setChecked(False)
    window.reference_checkbox.setChecked(False)
    window.advance_checkbox.setChecked(True)
    qapp.processEvents()

    return qapp, window


def load_steps(timer, window):
    """Schritte beim Öffnen einzeln messen."""

    import gegenhoerer.window_sources as sources
    from gegenhoerer.main_window import Gegenhoerer

    timer.wrap(sources, "read_detection_csv")
    timer.wrap(sources, "review_keys_from_dataframe")
    timer.wrap(sources, "PandasModel", "PandasModel (Spalten kopieren)")
    for name in (
        "prepare_dataframe", "load_reviews", "relocate_missing_wavs",
        "count_missing_files", "update_recorders", "update_sun_columns",
        "load_table", "apply_plausibility", "update_review_summary",
        "plausibility_note", "location_note",
    ):
        timer.wrap(Gegenhoerer, name)
    timer.wrap(window.table, "resizeColumnsToContents")
    timer.wrap(window.proxy_model, "setSourceModel")
    timer.wrap(window.proxy_model, "sort", "proxy.sort")


# ============================================================
# Ablauf
# ============================================================

def summary_with_open_window(qapp, window, results, species):
    """
    Prüfen bei geöffneter Artenübersicht: Taste und die (sonst um 250 ms
    verzögerte) Aktualisierung der Übersicht getrennt gemessen.
    """

    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    from gegenhoerer.constants import CORRECTED_COLUMN, STATUS_UNCERTAIN

    proxy = window.proxy_model

    window.table.setFocus()
    window.table.select_row(200)
    qapp.processEvents()

    keys, refreshes = [], []
    for _ in range(10):
        keys.append(measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S)))
        refreshes.append(measure(qapp, window.refresh_summary))
    results.add("Taste S bei offener Artenübersicht (max.)", max(keys))
    results.add("  danach Übersicht aktualisieren (Median)", float(np.median(refreshes)))
    results.add("  danach Übersicht aktualisieren (max.)", max(refreshes))

    # Häufigste Art: die meisten Zeilen neu zu rechnen
    common = window.df["Common name"].value_counts().index[0]
    window.filter_edit.setText(common)
    qapp.processEvents()
    window.table.select_row(0)
    measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S))
    results.add(f"  … nach Taste S bei „{common}“", measure(qapp, window.refresh_summary))

    # Korrigierte Art: zwei Arten betroffen, eine davon neu
    model = proxy.sourceModel()
    row = proxy.mapToSource(proxy.index(1, 0)).row()
    model.setData(model.index(row, window.df.columns.get_loc(CORRECTED_COLUMN)), "Testvogel")
    qapp.processEvents()
    results.add("  … nach korrigierter Art (neue Art)", measure(qapp, window.refresh_summary))

    # Sammelbewertung und Rückgängig
    window.filter_edit.setText(species)
    qapp.processEvents()
    shown = proxy.rowCount()
    measure(qapp, lambda: window.bulk_review(STATUS_UNCERTAIN))
    results.add("  … nach Sammelbewertung „unsicher“", measure(qapp, window.refresh_summary),
                f"{shown} angezeigt")
    measure(qapp, window.undo_review)
    results.add("  … nach Rückgängig", measure(qapp, window.refresh_summary))
    window.filter_edit.setText("")
    qapp.processEvents()

    results.add("Artenübersicht: Confidence 0,50 bis 1,00", measure(
        qapp, lambda: window.summary_window.confidence_range.set_range(0.5, 1.0)))
    window.summary_window.confidence_range.set_range(0.0, 1.0)
    qapp.processEvents()


def run(rows, reviewed, keep, with_wavs):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    from gegenhoerer.constants import REVIEW_COLUMN, STATUS_REJECTED

    work = tempfile.mkdtemp(prefix=f"birdnet_benchmark_{rows}_")
    results = Results()

    try:
        print(f"\n=== {rows:,} Erkennungen".replace(",", " ")
              + (f", {reviewed:.0%} schon geprüft" if reviewed else "") + " ===",
              flush=True)

        started = time.perf_counter()
        csv_path = make_dataset(work, rows, reviewed=reviewed, with_wavs=with_wavs)
        print(f"  (Testdaten erzeugt in {time.perf_counter() - started:.1f} s: {work})")

        qapp, window = prepare_player(work)
        timer = StepTimer()
        load_steps(timer, window)

        seconds = measure(qapp, lambda: window.load_csv(csv_path))
        results.add("CSV öffnen (gesamt)", seconds, f"{len(window.df)} Zeilen")
        for label, total in sorted(timer.totals.items(), key=lambda item: -item[1]):
            calls = timer.calls[label]
            results.add("  davon " + label, total, f"{calls}×" if calls > 1 else "")
        timer.restore()

        columns = window.df.columns
        proxy = window.proxy_model

        # --- Artfilter beim Tippen -------------------------------------
        species = window.df["Common name"].value_counts().index[1]
        times = []
        for length in range(1, len(species) + 1):
            times.append(measure(qapp, lambda: window.filter_edit.setText(species[:length])))
        results.add(f"Artfilter tippen „{species}“ (je Taste, max.)", max(times),
                    f"Summe {sum(times) * 1000:.0f} ms, {proxy.rowCount()} Zeilen")
        results.add("Artfilter leeren", measure(qapp, lambda: window.filter_edit.setText("")))

        # --- Prüffilter, Confidence, beste N --------------------------
        results.add("Prüffilter „Ungeprüft“",
                    measure(qapp, lambda: window.review_filter.setCurrentIndex(1)),
                    f"{proxy.rowCount()} Zeilen")
        results.add("Prüffilter „Alle“",
                    measure(qapp, lambda: window.review_filter.setCurrentIndex(0)))
        results.add("Confidence 0,50 bis 1,00",
                    measure(qapp, lambda: window.confidence_range.set_range(0.5, 1.0)),
                    f"{proxy.rowCount()} Zeilen")
        results.add("Confidence 0,00 bis 1,00",
                    measure(qapp, lambda: window.confidence_range.set_range(0.0, 1.0)))
        results.add("beste 3 je Art (mit Sortieren nach Art)",
                    measure(qapp, lambda: window.top_filter.setCurrentIndex(2)),
                    f"{proxy.rowCount()} Zeilen")

        # Prüfen per Taste bei „beste 3“
        window.table.setFocus()
        window.table.select_row(0)
        qapp.processEvents()
        times = [measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S))
                 for _ in range(5)]
        results.add("Taste S bei „beste 3“ (je Taste, max.)", max(times))

        results.add("beste N aus", measure(qapp, lambda: window.top_filter.setCurrentIndex(0)))

        # --- Sortieren ------------------------------------------------
        results.add("Sortieren nach Confidence", measure(
            qapp, lambda: window.table.sortByColumn(columns.get_loc("Confidence"),
                                                    Qt.DescendingOrder)))
        results.add("Sortieren nach Art", measure(
            qapp, lambda: window.table.sortByColumn(columns.get_loc("Common name"),
                                                    Qt.AscendingOrder)))
        results.add("Sortieren nach Prüfung", measure(
            qapp, lambda: window.table.sortByColumn(columns.get_loc(REVIEW_COLUMN),
                                                    Qt.AscendingOrder)))

        window.table.select_row(0)
        qapp.processEvents()
        times = [measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S))
                 for _ in range(5)]
        results.add("Taste S, sortiert nach Prüfung (max.)", max(times))

        results.add("Sortierung aufheben", measure(
            qapp, lambda: (proxy.sort(-1),
                           window.table.horizontalHeader().setSortIndicator(
                               -1, Qt.AscendingOrder))))

        # --- Prüfen per Taste -----------------------------------------
        window.table.select_row(100)
        qapp.processEvents()
        times = [measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S))
                 for _ in range(20)]
        results.add("Taste S (je Taste, Median)", float(np.median(times)))
        results.add("Taste S (je Taste, max.)", max(times))

        window.review_filter.setCurrentIndex(1)
        qapp.processEvents()
        window.table.select_row(0)
        times = [measure(qapp, lambda: QTest.keyClick(window.table, Qt.Key_S))
                 for _ in range(10)]
        results.add("Taste S bei Filter „Ungeprüft“ (max.)", max(times))
        window.review_filter.setCurrentIndex(0)
        qapp.processEvents()

        # --- Sammelbewertung, Rückgängig ------------------------------
        window.filter_edit.setText(species)
        qapp.processEvents()
        shown = proxy.rowCount()
        results.add("Sammelbewertung „falsch“",
                    measure(qapp, lambda: window.bulk_review(STATUS_REJECTED)),
                    f"{shown} angezeigt")
        results.add("Rückgängig (Sammelbewertung)", measure(qapp, window.undo_review))
        window.filter_edit.setText("")
        qapp.processEvents()

        # --- Artenübersicht, Diagramm, Schließen ---------------------
        results.add("Artenübersicht öffnen", measure(qapp, window.show_summary))
        summary_with_open_window(qapp, window, results, species)
        window.close_summary_window()
        qapp.processEvents()

        from gegenhoerer.chart import ChartSettings

        for chart_type, label in ChartSettings.CHART_TYPES.items():
            settings = ChartSettings()
            settings.chart_type = chart_type
            results.add(f"Diagramm „{label}“",
                        measure(qapp, lambda: window.show_chart(settings)))
        window.close_chart_window()
        qapp.processEvents()

        results.add("Fenster schließen", measure(qapp, window.close))
        window.deleteLater()
        qapp.processEvents()

        review_file = os.path.splitext(csv_path)[0] + ".pruefung.csv"
        if os.path.exists(review_file):
            saved = len(pd.read_csv(review_file))
            print(f"  (Prüfdatei: {saved} Zeilen)")

        return results

    finally:
        if keep:
            print(f"  Testdaten bleiben erhalten: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("rows", nargs="*", type=int, default=[100_000, 500_000],
                        help="Anzahl Erkennungen (mehrere möglich)")
    parser.add_argument("--reviewed", type=float, default=0.2,
                        help="Anteil schon geprüfter Erkennungen in der Prüfdatei (0–1)")
    parser.add_argument("--keep", action="store_true",
                        help="Testdaten nach der Messung nicht löschen")
    parser.add_argument("--no-wav", action="store_true",
                        help="keine WAV-Dateien anlegen (fehlende Dateien)")
    args = parser.parse_args()

    for rows in args.rows:
        run(rows, args.reviewed, args.keep, not args.no_wav)


if __name__ == "__main__":
    main()
