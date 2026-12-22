# Gegenhörer

Erkennungen aus akustischen Aufnahmen gegenhören: Der Gegenhörer liest die
Ergebnisse von BirdNET, der BTO Acoustic Pipeline und Raven-Selection-Tables,
spielt die Originalaufnahmen ab und hilft, jede Erkennung als bestätigt,
unsicher oder falsch zu prüfen. Er läuft unter Windows, macOS und Linux.

![Hauptfenster mit Erkennungen, Spektrogramm und Prüfung](docs/screenshot_hauptfenster.png)

*Das Demo-Projekt, zum Teil geprüft; ausgewählt ist eine Blaumeise.*

## Funktionen

- **Prüfen mit einer Taste** je Erkennung, danach springt die Wiedergabe zur
  nächsten. Die Prüfungen liegen in einer eigenen Datei neben der CSV, das
  Original bleibt unverändert.
- **Spektrogramm** mit Rauschausgleich; beim Abhören Verstärkung,
  Frequenzfilter und langsameres Tempo.
- **Referenzrufe von xeno-canto** zum Vergleich daneben oder als Overlay
  (kostenloser API-Schlüssel nötig).
- **Plausibilität:** Arten, die nicht auf der Artenliste stehen, sind mit ⚠
  markiert.
- **Filter** nach Art, Prüfstatus, Confidence, Recorder, Nacht und Uhrzeit,
  mit Standort auch nach Sonnenauf- und -untergang.
- **Artenübersicht und Diagramme** für Berichte.
- **Export** als Datensatz, als kurze Ausschnitte oder als xeno-canto-Batch.

Alle Einzelheiten stehen im **[Handbuch](docs/HANDBUCH.md)**.

## Installation

Fertige Programme gibt es unter
**[Releases](https://github.com/geb42/gegenhoerer/releases)**. Sie sind nicht
signiert, deshalb warnt das System beim ersten Start:

- **Windows:** `Gegenhoerer.exe` starten, dann *Weitere Informationen →
  Trotzdem ausführen*.
- **macOS** (Apple-Chip): `Gegenhoerer.app` starten, Meldung schließen, dann
  *Systemeinstellungen → Datenschutz & Sicherheit → Dennoch öffnen*.
- **Linux:** auspacken und `./Gegenhoerer` starten. Für den Ton:
  `sudo apt install libpulse-mainloop-glib0`.

Oder aus dem Quellcode mit Python:

```bash
pip install -r requirements.txt
```

```bash
python gegenhoerer.py
```

## Schritt für Schritt

Zum Ausprobieren liegt in [`demo/`](demo/README.md) ein kleines Projekt mit
Aufnahmen und Musterlösung: in Schritt 2 einfach
`Demo BirdNET_CombinedTable.csv` öffnen, Schritt 3 entfällt dann.

1. **Aufnahmen auswerten.** Der Gegenhörer erkennt selbst keine Arten. Die
   Aufnahmen (WAV) vorher mit BirdNET-Analyzer oder der BTO Acoustic Pipeline
   auswerten und das Ergebnis als CSV oder Raven-Selection-Table speichern.
2. **Ergebnis öffnen.** **„CSV öffnen …“** klicken und die Tabelle wählen,
   auch mehrere auf einmal. **„+ CSV …“** fügt später weitere hinzu.
3. **Aufnahmen zuordnen.** Findet der Gegenhörer die WAV-Dateien nicht, fragt
   er nach ihrem Ordner. Unterordner durchsucht er mit. Ändern lässt sich der
   Ordner über **„WAV-Ordner …“**.
4. **Standort und Artenliste wählen** (optional). Mit **„📍 Standort …“** zeigt
   die Tabelle den Abstand zu Sonnenauf- und -untergang. Unter
   **„Artenliste …“** lässt sich eine
   [Liste für Ort und Jahreszeit](docs/HANDBUCH.md#eigene-artenliste-erzeugen)
   einstellen; Arten, die nicht darauf stehen, bekommen ein ⚠.
5. **Auswahl eingrenzen** (optional). Bei vielen Erkennungen hilft
   **„🏆 je Art“**: Es zeigt nur die Erkennungen mit der höchsten Confidence
   je Art, z. B. die besten 3. Mit **„⚠ nur unplausible“** lassen sich
   wahrscheinliche Fehlbestimmungen gesammelt durchgehen.
6. **Anhören.** Eine Zeile anklicken und die **Leertaste** drücken. Das
   Spektrogramm zeigt den Ruf zwischen den gestrichelten Linien. Bei leisen
   Rufen helfen **Verstärkung** und **Filter**, zum Vergleich ein
   [Referenzruf von xeno-canto](docs/HANDBUCH.md#referenzruf-von-xeno-canto).
7. **Bewerten.** **S**, **D** oder **F** drücken, der Gegenhörer springt dann
   zur nächsten Erkennung und spielt sie ab. Ist eine andere Art zu hören,
   per Doppelklick in **„Korrigierte Art“** eintragen; ebenso geht eine
   **„Notiz“**.
8. **Ergebnis ausgeben.** **„📋 Artenübersicht“** liefert die Tabelle für den
   Bericht, **„📊 Diagramm“** die Abbildungen, **„📁 Exportieren …“** die
   Aufnahmen oder kurze Ausschnitte davon.

Gespeichert wird automatisch, in `<CSV-Name>.pruefung.csv` neben der CSV. Zum
Weiterarbeiten einfach dieselbe CSV wieder öffnen.

### Tasten

| Taste | Funktion |
|---|---|
| **S** / **D** / **F** | ✔ bestätigt / ? unsicher / ✘ falsch |
| **A** / **G** | vorherige / nächste Erkennung |
| **Leertaste** | Wiedergabe starten und stoppen |
| **R** | Referenzruf abspielen |
| **Strg+Z** / **⌘Z** | rückgängig |

## Artenübersicht

Eine Zeile je Art mit Nachweisstatus, Anzahl und Zeitraum, zum Kopieren in
Word oder Excel oder als CSV.

![Artenübersicht](docs/screenshot_artenuebersicht.png)

## Diagramme

Vier Diagrammtypen, als PNG speicherbar. Die Beispiele zeigen die
Musterlösung der Demo. Schraffiert sind Zeiten ohne Aufnahme.

**Rufzeiten je Art:** jede Erkennung als Strich, hier nach Prüfstatus gefärbt

![Rufzeiten je Art](docs/diagramm_rufzeiten.png)

**Heatmap Art × Stunde:** wann welche Art ruft, über alle Nächte gezählt

![Heatmap Art × Stunde](docs/diagramm_heatmap.png)

**Nachweismatrix Art × Nacht:** bester Prüfstatus je Nacht und Zahl der
Erkennungen

![Nachweismatrix Art × Nacht](docs/diagramm_nachweismatrix.png)

**Aktivität je Gruppe und Art:** Minuten mit Rufaktivität

![Aktivität je Gruppe und Art](docs/diagramm_gruppen.png)

## Lizenz

Copyright © 2026 Gregor Baumert

- **Programmcode:** [GPL-3.0-or-later](LICENSE)
- **Beispiel- und Testdaten** (`examples/`, `demo/`, `testdata/`) und die
  Bilder in `docs/`: [CC0 1.0](LICENSE-CC0.txt)

Für Referenzrufe von xeno-canto gilt die Lizenz der jeweiligen Aufnahme.

## Über mich

Ich bin Gregor Baumert und auf vielfältige Weise im Artenschutz tätig. Ich
habe ein Werkzeug gesucht, mit dem ich BirdNET-Erkennungen bequem verifizieren
kann; daraus ist der Gegenhörer entstanden. Der Name ist gebildet wie
*gegenlesen*: Man hört die automatischen Erkennungen zur Kontrolle selbst an.

[gbaumert.de](https://gbaumert.de) ·
[servus@gbaumert.de](mailto:servus@gbaumert.de)
