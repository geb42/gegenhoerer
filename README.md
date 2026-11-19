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

## Erkennungen prüfen

Jede Erkennung lässt sich beim Durchhören bewerten, per Taste in der Tabelle
oder über die Buttons unter der Tabelle:

| Taste | Prüfung      | Bedeutung                                                  |
|-------|--------------|------------------------------------------------------------|
| B     | ✔ bestätigt  | Die von BirdNET angegebene Art ist im Ausschnitt zu hören. |
| F     | ✘ falsch     | Die angegebene Art ist nicht zu hören (Fehlbestimmung).    |
| U     | ? unsicher   | Nicht eindeutig zuzuordnen.                                |
| ⌫     | (leer)       | Prüfstatus entfernen.                                      |

Nach dem Bewerten springt der Player zur nächsten Erkennung und spielt sie ab
(abschaltbar über „Danach nächste Erkennung“).

- **Korrigierte Art** und **Notiz** per Doppelklick bearbeiten. Wird eine
  andere Art eingetragen, gilt eine noch ungeprüfte Erkennung als „falsch“.
- Der Filter **Prüfung** zeigt z. B. nur ungeprüfte Erkennungen. Der
  Artfilter durchsucht BirdNET-Art und korrigierte Art.
- Die Spalte „Prüfung“ lässt sich sortieren: ungeprüft – bestätigt – unsicher – falsch.

Die Prüfungen werden sofort in einer eigenen Datei neben der CSV gespeichert
(`<CSV-Name>.pruefung.csv`); die BirdNET-CSV selbst bleibt unverändert. Die
Zuordnung erfolgt über den Dateipfad, wie er in der CSV steht, Start, Ende und
wissenschaftlichen Artnamen. Sie bleibt also erhalten, wenn die WAV-Dateien
verschoben werden. Gespeicherte Prüfungen, die zu keiner Erkennung mehr passen
(z. B. nach einer neuen BirdNET-Analyse mit anderen Pfaden), bleiben in der
Prüfdatei erhalten.
