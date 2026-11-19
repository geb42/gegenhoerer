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

Alle Tasten liegen für die linke Hand auf der Grundreihe, der Daumen auf der
Leertaste – die Hand muss nicht wandern (QWERTZ und QWERTY gleich):

```
  A          S           D           F          G
  ← zurück   ✔ sicher    ? unsicher  ✘ falsch   → weiter

              [         Leertaste: ▶ / ■         ]
```

| Taste             | Funktion                                                                 |
|-------------------|--------------------------------------------------------------------------|
| S                 | ✔ **bestätigt** – die von BirdNET angegebene Art ist zu hören            |
| D                 | ? **unsicher** – nicht eindeutig zuzuordnen                              |
| F                 | ✘ **falsch** – die angegebene Art ist nicht zu hören (Fehlbestimmung)    |
| A / G, ↑ / ↓      | vorherige / nächste Erkennung auswählen und abspielen                    |
| Leertaste / Enter | Wiedergabe der aktuellen Zeile starten bzw. stoppen (ohne Auswahl: erste Zeile) |
| ⌫                 | Prüfstatus entfernen                                                     |

Andere Buchstaben lösen nichts aus, damit ein Vertipper nicht in eine andere
Zeile springt. Im Filterfeld bleibt die Leertaste normale Texteingabe; Enter
startet/stoppt auch dort die Wiedergabe. Beim Bearbeiten von „Korrigierte Art“
und „Notiz“ bestätigt Enter die Eingabe.

## Erkennungen prüfen

Jede Erkennung lässt sich beim Durchhören bewerten – mit **S**, **D** oder
**F** in der Tabelle oder über die Buttons darunter. Danach springt der Player
zur nächsten Erkennung und spielt sie ab (abschaltbar über „Danach nächste
Erkennung“). Im Normalfall reicht also eine Taste pro Erkennung.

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

## Diagramm

„📊 Diagramm“ öffnet die Diagramm-Einstellungen; im Diagrammfenster lassen
sie sich über „Einstellungen …“ ändern, „Aktualisieren“ übernimmt neue
Prüfungen. Die Einstellungen werden gespeichert.

- **Arten** – mit Suchfeld; abgewählte Arten (z. B. Motor, Siren) bleiben
  auch für andere CSV-Dateien abgewählt.
- **Prüfung** – welche Erkennungen zählen; Standard: alles außer „falsch“.
- **Korrigierte Art übernehmen** – Erkennungen mit korrigierter Art zählen für
  die korrigierte Art; „falsch“ mit korrigierter Art gilt dabei als bestätigt.
- **Mindest-Confidence** – gilt nicht für bestätigte Erkennungen.
- **Zeitachse** – Datum und Uhrzeit oder nur Uhrzeit, alle Nächte übereinander
  (12–12 Uhr), um die nächtliche Rufaktivität zu vergleichen.
- **Artnamen** – deutsch oder deutsch und wissenschaftlich (kursiv),
  optional mit Anzahl der Erkennungen.
- **Titel** – leer lassen für ein Diagramm ohne Titel.
