# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Gegenhörer: Erkennungen aus BirdNET, BTO und Raven anhören, prüfen und auswerten.

Die Module nach Thema (jedes importiert nur, was es braucht):

    system              Plattform, Emoji-Schrift, Dateimanager
    constants           Spalten, Prüfstatus, Tasten, Wiedergabe-Knöpfe
    helpers             Ordnernamen, deutsche Sortierung, Rufzeiten
    filters             Tabellenfilter: Recorder, Nacht, Zeitfenster
    csv_import          BirdNET-, BTO- und Excel-CSVs lesen, AudioMoth-Zeiten
    wav_files           WAV-Dateien suchen und zuordnen
    location            Standorte, Koordinaten, Sonnenauf- und -untergang
    review              Prüfdatei, Auswahl nach Prüfstatus
    summary             Artenübersicht und Artenliste (Berechnung)
    table               Datenmodell, Filter und Ansicht der Tabelle
    audio               Wiedergabe über QtMultimedia
    spectrogram         Spektrogramm berechnen und zeichnen, PNG-Export
    reference           Referenzrufe von xeno-canto
    quality             Störabstand dB(ISO/ITU), Qualität A–E für xeno-canto
    spectrogram_widget  Spektrogramm mit Referenz unter der Tabelle
    export              Datensatz-Export
    xc_batch            Export als xeno-canto-Batch (CSV nach Vorlage, ZIP)
    chart               Diagramm-Einstellungen und Diagrammfenster
    summary_window      Dialog Artenliste, Fenster Artenübersicht
    location_dialog     Karte (OpenStreetMap) und Standortdialog
    flow_layout         Umbrechende Bedienzeilen des Hauptfensters
    about               Fußzeile und Dialog „Über den Gegenhörer“
    main_window         Hauptfenster und main()
    window_*            Teile des Hauptfensters als Mixin-Klassen
                        (sources, locations, review, wav_folder,
                        playback, reference, analysis, export)

Alle öffentlichen Namen sind zusätzlich direkt im Paket verfügbar
(``gegenhoerer.Gegenhoerer``).
"""

# Vor allen Modulen, die matplotlib-Abbildungen erzeugen
import matplotlib

matplotlib.use("Qt5Agg")

from .system import *  # noqa: E402,F401,F403
from .constants import *  # noqa: E402,F401,F403
from .helpers import *  # noqa: E402,F401,F403
from .wav_files import *  # noqa: E402,F401,F403
from .csv_import import *  # noqa: E402,F401,F403
from .location import *  # noqa: E402,F401,F403
from .review import *  # noqa: E402,F401,F403
from .spectrogram import *  # noqa: E402,F401,F403
from .reference import *  # noqa: E402,F401,F403
from .quality import *  # noqa: E402,F401,F403
from .summary import *  # noqa: E402,F401,F403
from .filters import *  # noqa: E402,F401,F403
from .table import *  # noqa: E402,F401,F403
from .audio import *  # noqa: E402,F401,F403
from .spectrogram_widget import *  # noqa: E402,F401,F403
from .export import *  # noqa: E402,F401,F403
from .xc_batch import *  # noqa: E402,F401,F403
from .chart import *  # noqa: E402,F401,F403
from .summary_window import *  # noqa: E402,F401,F403
from .location_dialog import *  # noqa: E402,F401,F403
from .about import *  # noqa: E402,F401,F403
from .main_window import *  # noqa: E402,F401,F403
