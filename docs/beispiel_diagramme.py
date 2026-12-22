# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Erzeugt die Beispiel-Diagramme im README aus examples/ (Motte 1 und 2).

    python docs/beispiel_diagramme.py

Läuft ohne Bildschirm; Einstellungen und Standortdateien landen in einem
temporären Ordner, die echten Einstellungen bleiben unberührt. Als Standort
dient München.
"""

import os
import shutil
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "docs")
sys.path.insert(0, REPO)

from PyQt5.QtCore import QSettings  # noqa: E402
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

MUNICH = {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1"}
NOT_BIRDS = {"Motor", "Siren", "Wolf", "Hund", "Gewehr", "Feuerwerk", "Mensch"}

CHARTS = {
    "diagramm_rufzeiten.png": dict(
        chart_type="timeline", color_by="confidence", sort="count",
        title="Rufzeiten je Art",
    ),
    "diagramm_heatmap.png": dict(
        chart_type="hours", sort="time", title="Heatmap Art × Stunde",
    ),
    "diagramm_nachweismatrix.png": dict(
        chart_type="nights", sort="count", title="Nachweismatrix Art × Nacht",
    ),
    "diagramm_gruppen.png": dict(
        chart_type="groups", sort="count", title="Aktivität je Gruppe und Art",
    ),
}


def main():
    app = QApplication([])

    import gegenhoerer as gh

    work = tempfile.mkdtemp()
    ini = os.path.join(work, "einstellungen.ini")

    # Eigene Einstellungen, keine Rückfragen
    for name, module in list(sys.modules.items()):
        if name.startswith("gegenhoerer") and hasattr(module, "QSettings"):
            module.QSettings = lambda *a, **k: QSettings(ini, QSettings.IniFormat)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
    for kind in ("information", "warning", "critical"):
        setattr(QMessageBox, kind, staticmethod(lambda *a, **k: QMessageBox.Ok))
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")

    try:
        examples = os.path.join(work, "examples")
        shutil.copytree(os.path.join(REPO, "examples"), examples)
        csvs = []
        for card, recorder in (("Card 1", "MOTTE1"), ("Card 2", "MOTTE2")):
            number = recorder[-1]
            csv = os.path.join(examples, card, f"Motte {number} BirdNET_CombinedTable.csv")
            gh.write_location_file(gh.location_file_path(csv), {recorder: MUNICH})
            csvs.append(csv)

        window = gh.Gegenhoerer()
        window.load_csvs(csvs)

        for filename, options in CHARTS.items():
            settings = gh.ChartSettings()
            settings.min_count = 20
            settings.show_counts = True
            settings.excluded_species = set(NOT_BIRDS)
            for key, value in options.items():
                setattr(settings, key, value)

            window.show_chart(settings)
            chart = window.chart_window
            chart.show()
            chart.resize(1900, 900)
            app.processEvents()
            window.show_chart(settings)
            app.processEvents()

            path = os.path.join(OUT, filename)
            chart.figure.savefig(path, dpi=90, bbox_inches="tight")
            print("geschrieben:", os.path.relpath(path, REPO))

        window.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
