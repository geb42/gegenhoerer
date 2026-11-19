# birdnet_qt_player
Tool to read birdnet csv export, playback the original sounds and perform further data analysis

## Beispieldaten

Im Ordner `examples/` liegen zwei BirdNET-Exporte (AudioMoth „Motte 1“ und
„Motte 2“, Februar 2026):

- `* BirdNET_CombinedTable.csv` – kombinierte Ergebnistabelle (diese Datei im Player öffnen)
- `BirdNET_SelectionTable.txt` – Raven-Selection-Table
- `BirdNET_SelectionTable.list.txt` – Liste der analysierten WAV-Dateien
- `BirdNET_analysis_params.csv` – verwendete Analyseparameter
- `index.html` (nur Card 1) – HTML-Übersicht der Erkennungen

Die WAV-Dateien selbst sind zu groß für das Repository und **nicht** enthalten.

## Fehlende WAV-Dateien

Die CSV-Dateien enthalten die absoluten Pfade, unter denen BirdNET die
WAV-Dateien analysiert hat. Liegen die Dateien dort nicht (anderer Rechner,
externe Festplatte, verschobener Ordner), sucht der Player automatisch:

1. im Ordner der CSV-Datei (bis 3 Ebenen tief),
2. im zuletzt gewählten WAV-Ordner.

Werden dann immer noch Dateien vermisst, fragt der Player nach dem Ordner mit
den WAV-Dateien. Dieser wird inklusive Unterordnern durchsucht; die Zuordnung
erfolgt über den Dateinamen (bei gleichen Namen gewinnt der Pfad mit den
meisten übereinstimmenden Ordnernamen, z. B. `MOTTE1/20260227/…`).
Der gewählte Ordner wird für den nächsten Start gespeichert.

Über den Button **„WAV-Ordner …“** lässt sich die Suche jederzeit erneut
starten; beim Abspielen einer fehlenden Datei wird ebenfalls nachgefragt.

## Tastatur

| Taste | Funktion |
|---|---|
| Leertaste / Enter | Wiedergabe der aktuellen Zeile starten bzw. stoppen (ohne Auswahl: erste Zeile) |
| ↑ / ↓ | vorherige / nächste Zeile auswählen und abspielen |

Im Filterfeld bleibt die Leertaste normale Texteingabe; Enter startet/stoppt
auch dort die Wiedergabe.
