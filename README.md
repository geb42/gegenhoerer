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

Außerdem liegt in `examples/BTO/` ein Export der BTO Acoustic Pipeline
(Schleiereule, Februar 2026).

Die WAV-Dateien selbst sind zu groß für das Repository und **nicht** enthalten.

## BTO Acoustic Pipeline

Neben BirdNET-CSVs öffnet der Player auch CSV-Exporte der
BTO Acoustic Pipeline.
Das Format wird an den Spalten erkannt (`ORIGINAL FILE NAME`, `SCIENTIFIC NAME`,
`ENGLISH NAME`, `SCORE`, `ACTUAL DATE`, `TIME`) und beim Öffnen umgerechnet:

| BTO-Spalte                  | im Player                                          |
|-----------------------------|----------------------------------------------------|
| `ORIGINAL FILE NAME`        | File (nur Dateiname, WAV wird gesucht, s. u.)      |
| `SCIENTIFIC NAME`           | Scientific name                                    |
| `SCIENTIFIC NAME`           | Common name: deutscher Name aus `artnamen_de.csv`, sonst `ENGLISH NAME` |
| `SCORE`                     | Confidence                                         |
| `ACTUAL DATE` + `TIME`      | Start (s) = Uhrzeit der Erkennung − Startzeit im AudioMoth-Dateinamen |

Der BTO-Export enthält nur englische Artnamen. Deutsche Namen kommen aus
`artnamen_de.csv` (neben dem Skript; europäische Vögel, dazu häufige
Säugetiere, Amphibien und Heuschrecken, inkl. älterer wissenschaftlicher
Synonyme wie *Parus caeruleus*). Fehlt eine Art, bleibt der englische Name
stehen und die Statuszeile nennt sie – dann einfach eine Zeile
`Wissenschaftlicher Name,Deutscher Name` ergänzen.

Die BTO Pipeline bewertet je nach Klassifikator 3- oder 4-Sekunden-Abschnitte.
Der Player leitet die Länge aus den Startzeiten ab (alle auf einem 3- oder
4-s-Raster); ist das nicht eindeutig, gelten 4 s. Die Segmentlänge steht nach
dem Öffnen in der Statuszeile. Ohne AudioMoth-Dateinamen fehlt die Startzeit
der Datei – solche Erkennungen werden ab Dateibeginn abgespielt.

Da der Export nur Dateinamen enthält, werden die WAV-Dateien wie unten
beschrieben gesucht (Ordner der CSV, zuletzt gewählter WAV-Ordner, sonst
Nachfrage). Prüfungen werden wie bei BirdNET in `<CSV-Name>.pruefung.csv`
gespeichert; die BTO-CSV bleibt unverändert. Beim Datensatz-Export entsteht
eine CSV im BirdNET-Format, die BTO-Spalten sind zusätzlich enthalten.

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

## Spektrogramm

Unter der Tabelle zeigt der Player das Spektrogramm der gewählten Erkennung:
das BirdNET-Segment plus je eine Sekunde davor und danach.

- Das BirdNET-Segment ist durch gestrichelte Linien begrenzt, der Kontext
  links und rechts ist leicht grau hinterlegt.
- Die orange Linie zeigt die aktuelle Abspielposition.
- Ein Klick ins Spektrogramm spielt ab dieser Stelle bis zum Ende des
  Ausschnitts ab.
- **„bis …“** legt die obere Frequenzgrenze fest (2 / 4 / 8 / 12 kHz oder
  alles). Für Eulen eignet sich 4 kHz.
- Rechtsklick → **„Als PNG speichern …“** exportiert eine Abbildung für
  Berichte (siehe unten).
- Über die Checkbox **„Spektrogramm“** lässt es sich ausblenden; die Höhe ist
  über die Trennlinie zur Tabelle verstellbar.

Die Farbskala ist am Rauschteppich verankert: Rauschen bleibt hell, Rufe
erscheinen dunkelblau. Ein Ausschnitt ohne Ruf wirkt deshalb fast weiß, statt
das Rauschen künstlich zu verstärken.

Gelesen wird nur der benötigte Ausschnitt, mit dem `wave`-Modul aus der
Python-Standardbibliothek. Unterstützt werden unkomprimierte PCM-WAV-Dateien
(8/16/24/32 Bit, mono oder mehrkanalig) wie die von AudioMoth; für andere
Formate zeigt das Spektrogramm einen Hinweis, die Wiedergabe funktioniert
trotzdem.

### PNG-Export für Berichte

Das PNG hat immer dieselbe Größe (16 × 8 cm, Textbreite A4, 300 dpi),
unabhängig von der Fenstergröße, und enthält keine Abspiellinie.

- **Kopfzeile:** Art (deutsch und wissenschaftlich), Datum und Uhrzeit des
  Rufs, BirdNET-Confidence und Prüfstatus („ungeprüft“, „bestätigt“,
  „unsicher“, „falsch“, ggf. mit korrigierter Art).
- **Fußzeile:** Dateiname, Gerät/Standort, BirdNET-Segment mit Erklärung der
  Markierung sowie die Spektrogramm-Einstellungen (Abtastrate, FFT-Länge,
  Fenster, Überlappung, Frequenzauflösung).

Die Uhrzeit ist der Dateistart aus dem AudioMoth-Dateinamen plus Segmentbeginn.
Die Zeitzone (z. B. „UTC+1“) stammt aus dem Kommentar, den AudioMoth in den
WAV-Dateikopf schreibt; fehlt er, steht die Uhrzeit ohne Zeitzone da.
Gerät/Standort ist der Ordnername über den Tagesordnern, z. B. `MOTTE1` aus
`…/MOTTE1/20260227/…WAV`.

Der Prüfstatus kommt aus den Spalten „Prüfung“ und „Korrigierte Art“ der
Prüfung der Erkennungen. Er wird erst beim Speichern gelesen, eine eben
gesetzte Prüfung steht also mit drin. Fehlen die Spalten, steht „ungeprüft“
im Bild.
