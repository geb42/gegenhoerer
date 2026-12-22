# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Erzeugt die Screenshots und Diagramme für README und Handbuch aus demo/.

    python docs/erzeuge_bilder.py

Läuft ohne Bildschirm auf einer Kopie der Demo; Einstellungen landen in einem
temporären Ordner, die echten Einstellungen und Prüfungen bleiben unberührt.
Liegen die echten Ausschnitte (demo/DEMO1, demo/DEMO2) nicht vor, erzeugt
demo/erzeuge_demo.py in der Kopie künstliche; das Spektrogramm im
Hauptfenster zeigt dann einen künstlichen Ruf.
"""

import os
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "2")   # scharfe Screenshots

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "docs")
sys.path.insert(0, REPO)

from PIL import Image, ImageChops  # noqa: E402
from PyQt5.QtCore import QEventLoop, QSettings, QTimer  # noqa: E402
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

# Art, deren Erkennung mit der höchsten Confidence im Hauptfenster ausgewählt ist
SELECTED = "Blaumeise"

CHARTS = {
    "diagramm_rufzeiten.png": dict(
        chart_type="timeline", color_by="status", sort="time",
        time_axis="night", title="Rufzeiten je Art",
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


def copy_demo(work):
    """Kopie der Demo, bei fehlenden Ausschnitten mit künstlichen WAVs."""

    demo = os.path.join(work, "demo")
    shutil.copytree(os.path.join(REPO, "demo"), demo)
    if os.path.isdir(os.path.join(demo, "DEMO1")):
        return demo

    for name in ("examples", "testdata", "gegenhoerer"):
        shutil.copytree(os.path.join(REPO, name), os.path.join(work, name))
    shutil.copy(os.path.join(REPO, "artnamen_de.csv"), work)
    subprocess.run(
        [sys.executable, os.path.join(demo, "erzeuge_demo.py")],
        check=True, stdout=subprocess.DEVNULL,
    )
    return demo


def wait(milliseconds=600):
    """Ereignisse abarbeiten, auch verzögerte (Spektrogramm, Artenübersicht)."""

    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec_()


def save(widget, filename):

    wait()
    widget.grab().save(os.path.join(OUT, filename))
    print("geschrieben:", os.path.join("docs", filename))


def crop_white(path):
    """Leeren weißen Rand abschneiden (Nachweismatrix mit wenigen Nächten)."""

    image = Image.open(path).convert("RGB")
    left, top, right, bottom = ImageChops.difference(
        image, Image.new("RGB", image.size, "white")).getbbox()
    margin = 12
    image.crop((
        max(0, left - margin), max(0, top - margin),
        min(image.width, right + margin), min(image.height, bottom + margin),
    )).save(path)


def main():
    app = QApplication([])
    font = app.font()
    font.setPointSizeF(9.5)
    app.setFont(font)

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
        demo = copy_demo(work)

        window = gh.Gegenhoerer()
        window.show()
        # Nur anzeigen, nicht abspielen (braucht sonst ein Audiogerät)
        window.audio.play_segment = lambda *a, **k: None

        # Hauptfenster: die zum Teil geprüfte Demo, eine Erkennung ausgewählt
        window.resize(1500, 1000)
        window.splitter.setSizes([400, 300])
        window.load_csvs([os.path.join(demo, "Demo BirdNET_CombinedTable.csv")])
        window.max_frequency_combo.setCurrentIndex(
            window.max_frequency_combo.findText("12 kHz"))
        row = window.df.loc[window.df["Common name"] == SELECTED, "Confidence"].idxmax()
        index = window.proxy_model.mapFromSource(
            window.proxy_model.sourceModel().index(int(row), 0))
        window.table.selectRow(index.row())
        window.table.scrollTo(index, window.table.PositionAtCenter)
        window.table_clicked(index)
        save(window, "screenshot_hauptfenster.png")
        window.stop_all()

        # Artenübersicht und Diagramme: die Musterlösung
        window.load_csvs([os.path.join(demo, "Demo Musterloesung.csv")])
        window.show_summary()
        window.summary_window.resize(1500, 560)
        save(window.summary_window, "screenshot_artenuebersicht.png")

        for filename, options in CHARTS.items():
            settings = gh.ChartSettings()
            settings.show_counts = True
            settings.only_species_list = True   # ohne Motor, Hupe, „Unklar“ …
            for key, value in options.items():
                setattr(settings, key, value)

            window.show_chart(settings)
            chart = window.chart_window
            chart.show()
            chart.resize(2200, 900)
            app.processEvents()
            window.show_chart(settings)
            app.processEvents()

            path = os.path.join(OUT, filename)
            chart.figure.savefig(path, dpi=150, bbox_inches="tight")
            crop_white(path)
            print("geschrieben:", os.path.join("docs", filename))

        window.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
