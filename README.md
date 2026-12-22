# Gegenhörer

Erkennungen aus akustischen Aufnahmen gegenhören: Der Gegenhörer liest die
Ergebnisse von BirdNET, der BTO Acoustic Pipeline und Raven-Selection-Tables,
spielt die Originalaufnahmen ab und hilft, jede Erkennung als bestätigt,
unsicher oder falsch zu prüfen. Dazu kommen Plausibilität über eine
Artenliste, Referenzrufe von xeno-canto, Artenübersicht, Diagramme und
Exporte für Berichte.

**Zum Namen:** „Gegenhören“ ist gebildet wie *gegenlesen* oder *gegenprüfen*:
Man hört die automatischen Erkennungen zur Kontrolle selbst an. Ich habe ein
Werkzeug gesucht, mit dem ich BirdNET-Erkennungen bequem verifizieren kann.
Daraus ist der Gegenhörer entstanden, und ich teile ihn gern mit allen.

![Rufzeiten je Art aus den Beispieldaten](docs/diagramm_rufzeiten.png)

## Fertige Programme

Ohne Python-Installation geht es mit den fertigen Programmen für Windows,
macOS und Linux:

- **[Releases](https://github.com/geb42/gegenhoerer/releases)** (ohne
  GitHub-Konto): die neueste Version öffnen und das passende Paket laden:
  `Gegenhoerer-windows.zip`, `Gegenhoerer-macos.zip` oder
  `Gegenhoerer-linux.tar.gz`.
- **Neuester Stand** (nur mit GitHub-Konto):
  [Actions → Build](https://github.com/geb42/gegenhoerer/actions/workflows/build.yml),
  den obersten erfolgreichen Lauf öffnen und unten unter *Artifacts* das
  Paket laden. GitHub verpackt es noch einmal als ZIP, darin liegt das
  eigentliche Paket. Artifacts werden nach 7 Tagen gelöscht.

Auspacken und starten:

- **Windows:** `Gegenhoerer.exe` starten. SmartScreen warnt beim ersten
  Start, weil das Programm nicht signiert ist: *Weitere Informationen →
  Trotzdem ausführen*.
- **macOS:** `Gegenhoerer.app` in den Programme-Ordner ziehen. Beim ersten
  Start blockiert macOS die nicht signierte App: Meldung schließen, dann
  *Systemeinstellungen → Datenschutz & Sicherheit → Dennoch öffnen* (bis
  macOS 14 geht auch Rechtsklick → *Öffnen*). Die App
  läuft auf Macs mit Apple-Chip.
- **Linux:** auspacken (`tar -xzf Gegenhoerer-linux.tar.gz`) und `./Gegenhoerer`
  starten. Für den Ton braucht es die PulseAudio-Bibliothek, siehe unten.

Wie die Pakete gebaut werden, steht unter
[Fertige Programme bauen](#fertige-programme-bauen).

## Installation aus dem Quellcode

Der Gegenhörer läuft unter macOS, Linux und Windows.

```bash
pip install -r requirements.txt
```

```bash
python gegenhoerer.py
```

`requirements.txt` enthält pandas, numpy, matplotlib, PyQt5 und soundfile. Abgespielt
wird auf allen Systemen über QtMultimedia, das in PyQt5 enthalten ist.

| System  | Tonausgabe (QtMultimedia)  | Datei anzeigen             | Referenz umwandeln      |
|---------|----------------------------|----------------------------|-------------------------|
| macOS   | CoreAudio                  | Finder                     | `soundfile`             |
| Windows | Windows-Audio              | Explorer                   | `soundfile`             |
| Linux   | PulseAudio/PipeWire        | Dateimanager (freedesktop) | `soundfile`             |

**Linux:** QtMultimedia aus PyQt5 braucht die PulseAudio-Bibliothek des
Systems (läuft auch mit PipeWire). Unter Debian/Ubuntu:

```bash
sudo apt install libpulse-mainloop-glib0 libxcb-xinerama0 libxkbcommon-x11-0
```

Fehlt sie, startet der Gegenhörer trotzdem; die Statuszeile meldet dann beim
Abspielen, warum keine Wiedergabe möglich ist.

**Windows:** Python von python.org installieren, dann wie oben. `curl` ist
ab Windows 10 eingebaut. Referenzrufe von xeno-canto wandelt das Paket
`soundfile` um, ein eigenes `ffmpeg` ist nicht nötig.

Die Wiedergabe liest die WAV-Dateien selbst (8, 16, 24
oder 32 Bit). Nimmt das Audiogerät die Abtastrate der Aufnahme nicht an
(z. B. 96 kHz), wird für die Wiedergabe auf 48 bzw. 44,1 kHz umgetastet;
Spektrogramm und Export nutzen weiter die Originaldatei.
QtMultimedia meldet die Abspielposition nur in Sprüngen; die Abspiellinie im
Spektrogramm läuft dazwischen mit der Uhr weiter und bewegt sich so
gleichmäßig.

Pfade in den CSV-Dateien dürfen von einem anderen System stammen
(z. B. `/Users/…` auf dem Mac erstellt, unter Windows geöffnet): Der Gegenhörer
sucht die WAV-Dateien dann wie unten beschrieben anhand von Dateiname und
Ordnern.

Die Knöpfe zeigen bunte Symbole (📍, 📋, 📊, 📁, 🔑), wenn eine Emoji-Schrift
installiert ist. Fehlt sie unter Linux, steht dort nur Text; nachinstallieren
z. B. mit `sudo apt install fonts-noto-color-emoji`.

## Beispieldaten

Im Ordner `examples/` liegen zwei BirdNET-Exporte (AudioMoth „Motte 1“ und
„Motte 2“, Februar 2026). Pfade, Standort und Kennungen sind
anonymisiert: Die WAV-Pfade zeigen auf `/Users/beispiel/Aufnahmen/…`, als
Standort steht ein Beispielpunkt in München.

- `* BirdNET_CombinedTable.csv` – kombinierte Ergebnistabelle (diese Datei im Gegenhörer öffnen)
- `BirdNET_SelectionTable.txt` – Raven-Selection-Table (lässt sich ebenfalls öffnen)
- `BirdNET_SelectionTable.list.txt` – Liste der analysierten WAV-Dateien
- `BirdNET_analysis_params.csv` – verwendete Analyseparameter
- `index.html` (nur Card 1) – HTML-Übersicht der Erkennungen

Außerdem liegt in `examples/BTO/` ein Export der BTO Acoustic Pipeline
(Schleiereule, Februar 2026; Benutzer `DEMO`, Koordinaten ersetzt).

`examples/Artenliste_KW09.txt` ist eine mit BirdNET-Analyzer
erzeugte Artenliste für den Raum München und die Woche der Beispieldaten (siehe
[Eigene Artenliste erzeugen](#eigene-artenliste-erzeugen)).

### Testdaten (WAV)

Für Tests gibt es 13 **künstlich erzeugte** WAV-Dateien (je 55 s, 96 kHz,
zusammen etwa 130 MB) in derselben Ordnerstruktur und mit denselben Namen wie
auf der Speicherkarte (`MOTTE1/20260227/…WAV`). Sie liegen nicht im
Repository: `python testdata/erzeuge_testdaten.py` legt sie in `testdata/`
an, die Tests erzeugen fehlende Dateien selbst. Jede Datei enthält rosa Rauschen und an
den Stellen der Erkennungen einen künstlichen Ruf: Eulen als tiefe Huhlaute,
Motor als Brummen, alle anderen Arten als kurze Pfeiftöne. Wie bei einem
AudioMoth stehen Zeit, Zeitzone und Gerät im WAV-Kommentar. Zu den Dateien
gehören 61 Erkennungen von Motte 1 und 27 von Motte 2.

Zum Ausprobieren eine Beispiel-CSV öffnen. Liegen die Originalaufnahmen nicht
unter den Pfaden aus der CSV, fragt der Gegenhörer nach dem WAV-Ordner: dann
`testdata/` wählen. Die übrigen Erkennungen bleiben ohne WAV-Datei.
Die Tests (siehe unten) verwenden dieselben Dateien.

Die BTO-Beispieldatei verweist auf Aufnahmen, die nicht in `testdata/` liegen.

### Demo-Projekt

Im Ordner `demo/` liegt ein kleines Projekt für Demo und Schulung: 85
Erkennungen von 38 Arten und Klassen, ausgewählt aus den Beispieldaten, mit
Musterlösung (`Demo Musterloesung.csv`). Dabei
sind gut zu hörende häufige Arten, schwierige Rufe (im Rauschen, schwache
Erkennungen), besondere Rufe (Eulen, Nachtüberflug), Lärm, Arten zur falschen
Jahreszeit und Arten anderer Erdteile. Zu jeder Erkennung gehört ein kurzer
Ausschnitt der Aufnahme. Ein Ort ist nicht bekannt: Die CSV enthält nur
relative Pfade, die Recorder heißen DEMO1 und DEMO2.

`demo/Demo BirdNET_CombinedTable.csv` öffnen; die Ausschnitte daneben
(`DEMO1/`, `DEMO2/`) werden von selbst gefunden. Es sind echte Aufnahmen,
geschnitten mit `python demo/erzeuge_demo.py --aufnahmen <Ordner>` aus den
Originalen. Einzelheiten stehen in
[demo/README.md](demo/README.md).

## CSVs aus Excel

Wurde eine Ergebnis-CSV in Excel bearbeitet und wieder als CSV gespeichert,
öffnet der Gegenhörer sie trotzdem: Er erkennt Komma, Semikolon (deutsches Excel)
oder Tabulator als Trennzeichen, UTF-8 oder den Windows-Zeichensatz
(Umlaute in Artnamen und Pfaden) und Dezimalkommas wie `0,85`. Leere
Spalten und Zeilen, die Excel anhängt, werden ignoriert. Windows-Pfade
(`C:\Aufnahmen\…`) werden wie macOS- und Linux-Pfade nach dem Dateinamen
und den Ordnern davor zugeordnet.

## BTO Acoustic Pipeline

Neben BirdNET-CSVs öffnet der Gegenhörer auch CSV-Exporte der
BTO Acoustic Pipeline.
Das Format wird an den Spalten erkannt (`ORIGINAL FILE NAME`, `SCIENTIFIC NAME`,
`ENGLISH NAME`, `SCORE`, `ACTUAL DATE`, `TIME`) und beim Öffnen umgerechnet:

| BTO-Spalte                  | im Gegenhörer                                          |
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
Der Gegenhörer leitet die Länge aus den Startzeiten ab (alle auf einem 3- oder
4-s-Raster); ist das nicht eindeutig, gelten 4 s. Die Segmentlänge steht nach
dem Öffnen in der Statuszeile. Ohne AudioMoth-Dateinamen fehlt die Startzeit
der Datei – solche Erkennungen werden ab Dateibeginn abgespielt.

Da der Export nur Dateinamen enthält, werden die WAV-Dateien wie unten
beschrieben gesucht (Ordner der CSV, zuletzt gewählter WAV-Ordner, sonst
Nachfrage). Prüfungen werden wie bei BirdNET in `<CSV-Name>.pruefung.csv`
gespeichert; die BTO-CSV bleibt unverändert. Beim Datensatz-Export entsteht
eine CSV im BirdNET-Format, die BTO-Spalten sind zusätzlich enthalten.

## Raven-Selection-Tables

Der Gegenhörer öffnet auch die Raven-Selection-Tables von BirdNET-Analyzer
(Ausgabe „table“), z. B. `BirdNET_SelectionTable.txt` aus `examples/`. Im
Öffnen-Dialog stehen dafür neben `*.csv` auch `*.txt`-Dateien zur Wahl.
Das Format wird an den Spalten erkannt (`Begin Time (s)`, `End Time (s)`,
`Confidence`, dazu `Common Name` oder `Species Code`) und beim Öffnen
umgerechnet:

| Raven-Spalte                     | im Gegenhörer                                         |
|----------------------------------|---------------------------------------------------|
| `File Offset (s)`, sonst `Begin Time (s)` | Start (s)                                |
| `End Time (s)` − `Begin Time (s)` | Länge des Segments                               |
| `Begin Path`, sonst `Begin File` | File (WAV wird wie unten beschrieben gesucht)     |
| `Common Name`                    | Common name                                       |
| `Confidence`                     | Confidence                                        |

- **Kombinierte Tabelle** (eine für alle Aufnahmen): `Begin Time (s)` läuft
  über alle Dateien hinweg, die Stelle in der Aufnahme steht in
  `File Offset (s)`. **Tabelle je Aufnahme**
  (`<Aufnahme>.BirdNET.selection.table.txt`): Die Aufnahme ergibt sich aus
  dem Namen der Tabelle.
- Führt Raven eine Auswahl je Ansicht auf (Spectrogram und Waveform), zählt
  sie einmal.
- **Wissenschaftlicher Name:** Die Tabelle enthält ihn nicht. Der Gegenhörer
  übernimmt ihn aus einer BirdNET-CSV im selben Ordner (BirdNET-Analyzer
  schreibt mit „table, csv“ beide; in `examples/` ergibt das genau dieselben
  Erkennungen wie die CombinedTable), sonst aus `artnamen_de.csv` über den
  deutschen Namen, bei Motor, Sirene, Hund usw. über das Kürzel. Fehlt er,
  steht der Common Name an seiner Stelle; die Statuszeile nennt diese
  Arten. Für sie gibt es keinen Referenzruf von xeno-canto, und die
  Plausibilitätsprüfung markiert sie mit ⚠.
- Beschriftungen wie „BirdNET-Confidence“ bleiben, es sind BirdNET-Ergebnisse.
  Die Raven-Spalten (Frequenzgrenzen, Kürzel, Selection) werden mitgeführt.
- Prüfungen kommen wie gewohnt in `<Tabellenname>.pruefung.csv` neben der
  Tabelle, z. B. `BirdNET_SelectionTable.pruefung.csv`; die Tabelle bleibt
  unverändert.

## Fehlende WAV-Dateien

Die CSV-Dateien enthalten die absoluten Pfade, unter denen BirdNET die
WAV-Dateien analysiert hat. Liegen die Dateien dort nicht (anderer Rechner,
externe Festplatte, verschobener Ordner), sucht der Gegenhörer automatisch:

1. im Ordner der CSV-Datei (bis 3 Ebenen tief),
2. im zuletzt gewählten WAV-Ordner.

Werden dann immer noch Dateien vermisst, fragt der Gegenhörer nach dem Ordner mit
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
                                     R
                                     Referenz ▶ / ■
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
| R                 | Referenzruf abspielen bzw. stoppen (siehe „Referenzruf von xeno-canto“)  |
| ⌫                 | Prüfstatus entfernen                                                     |
| ⌘Z / Strg+Z       | letzte Bearbeitung zurücknehmen (Prüfung, Sammelbewertung, Art, Notiz)   |
| ⌘⇧Z, Strg+Y / Strg+Umschalt+Z | zurückgenommene Bearbeitung wiederherstellen                 |

R liegt direkt über F, der Zeigefinger erreicht es ohne die Hand zu bewegen.
Andere Buchstaben lösen nichts aus, damit ein Vertipper nicht in eine andere
Zeile springt. Im Filterfeld bleibt die Leertaste normale Texteingabe; Enter
startet/stoppt auch dort die Wiedergabe. Beim Bearbeiten von „Korrigierte Art“
und „Notiz“ bestätigt Enter die Eingabe; eine laufende Wiedergabe spielt dabei
weiter.

**Vorlauf / Nachlauf:** Neben „Playback Loop“ lässt sich einstellen, wie viele
Sekunden vor und nach dem erkannten Segment mit abgespielt werden
(Voreinstellung 1 s Vorlauf, 0 s Nachlauf, jeweils bis 10 s). Die Werte werden
gespeichert; das Spektrogramm zeigt den abgespielten Bereich immer ganz.

## Abhören: Verstärkung, Filter, Tempo

Die Zeile **„Abhören“** unter den Wiedergabe-Buttons verändert nur, was zu
hören ist; Spektrogramm, PNG-Export und Datensatz-Export bleiben unverändert.
Die Einstellungen gelten auch für den Referenzruf (gleiche Bedingungen beim
Vergleich), wirken sofort, auch während der Wiedergabe, und werden gespeichert.

- **Verstärkung** +0 bis +30 dB, z. B. für leise, weit entfernte Käuze.
  Laute Stellen werden sanft begrenzt, statt zu übersteuern und zu knacken.
- **Filter** lässt nur den Frequenzbereich durch, den das Spektrogramm zeigt:
  unten ab der eingestellten Grenze (Voreinstellung 300 Hz, gegen Wind und
  Verkehr; 0 = keine untere Grenze), oben bis zur Grenze „bis …“ des
  Spektrogramms („alles“ = keine obere Grenze). Für Eulen eignet sich z. B.
  300 Hz bis 4 kHz. Der Filter verschiebt den Ton nicht, die Abspiellinie
  bleibt synchron.
- **Tempo** ½×, ¼× oder ⅒×: schnelle Strophen und Triller werden leichter
  erkennbar. Die Tonhöhe sinkt mit (Zeitdehnung): Bei ¼× klingt ein Ruf bei
  4 kHz wie 1 kHz, und bei 96-kHz-Aufnahmen werden auch Ultraschall-Anteile
  hörbar (40 kHz → 10 kHz). Die Abspiellinie läuft entsprechend langsamer,
  Vor- und Nachlauf gelten weiter in Sekunden der Aufnahme. Der Filter
  bezieht sich auch bei langsamem Tempo auf die Frequenzen der Aufnahme.

## Erkennungen prüfen

Jede Erkennung lässt sich beim Durchhören bewerten – mit **S**, **D** oder
**F** in der Tabelle oder über die Buttons darunter. Danach springt der Gegenhörer
zur nächsten Erkennung und spielt sie ab (abschaltbar über „Danach nächste
Erkennung“). Im Normalfall reicht also eine Taste pro Erkennung.

- **Korrigierte Art** und **Notiz** per Doppelklick bearbeiten. Wird eine
  andere Art eingetragen, gilt eine noch ungeprüfte Erkennung als „falsch“.
- Der Filter **Prüfung** zeigt z. B. nur ungeprüfte Erkennungen. Der
  Artfilter durchsucht BirdNET-Art und korrigierte Art.
- **„Confidence von … bis …“** zeigt nur Erkennungen, deren Confidence in
  diesem Bereich liegt (Grenzen eingeschlossen), z. B. 0,10 bis 0,30, um
  gezielt die schwachen Erkennungen durchzuhören. 0,00 bis 1,00 zeigt alle.
  Der Filter wirkt nur auf die Tabelle; Artenübersicht, Diagramm und Export
  haben einen eigenen Confidence-Bereich.
- Die Spalte „Prüfung“ lässt sich sortieren: ungeprüft – bestätigt – unsicher – falsch.
  Leere Werte (z. B. Sonne ohne Standort) stehen beim Sortieren immer am Ende.
- In der Zeile darunter filtern **Recorder**, **Nacht** und **Zeit**:
  - **Recorder** erscheint nur bei mehreren Recordern, z. B. nur `MOTTE2`.
  - **Nacht** zeigt nur eine Nacht (12 bis 12 Uhr, benannt nach dem Datum
    des Abends, z. B. „Fr 27.02.2026“); die Zahl nennt ihre Erkennungen.
  - **Zeit**: „Nacht (SU bis SA)“ zeigt nur Erkennungen zwischen
    Sonnenuntergang und Sonnenaufgang, „um Sonnenuntergang“ bzw. „um
    Sonnenaufgang“ ein Zeitfenster in Minuten davor (−) bis danach (+),
    z. B. −30 bis 120 min für Eulen in der Abenddämmerung, ohne den
    Morgenchor. Der Sonnenbezug braucht einen Standort; fehlt er, weist die
    Zeile darauf hin. „Uhrzeit“ filtert nach der Uhrzeit der Dateinamen,
    auch über Mitternacht (20:00 bis 06:00, Ende ausgeschlossen).
  - Recorder und Nacht gelten für die geöffneten CSVs, das Zeitfenster wird
    gespeichert (je Art des Fensters mit eigenen Werten).
- Alle Filter wirken auf die Tabelle und damit auch auf „🏆 je Art“ und
  „Alle angezeigten ungeprüften …“, nicht auf Artenübersicht, Diagramm und
  Export.
- **Fortschritt:** Rechts in der Prüfzeile steht der Stand aller geöffneten
  Erkennungen, z. B. „Geprüft: 412 von 1 830 (23 %)“, mit Balken. Zeigt die
  Tabelle wegen eines Filters nicht alle, folgt der Stand der angezeigten,
  bei nur einer Art mit deren Namen, z. B. „· Waldkauz: 7 von 7 geprüft“.
- **„🏆 je Art“** zeigt je Art nur die besten 1, 3, 5 oder 10 Erkennungen
  (höchste Confidence), nach Art sortiert, die beste zuerst. So lassen sich
  schnell die deutlichsten Rufe jeder Art anhören – etwa um gute Aufnahmen als
  Referenz zu finden oder um zu prüfen, ob eine Art überhaupt sicher dabei
  ist. Der Filter wirkt auf die Erkennungen, die Art- und Prüffilter
  durchlassen: „✔ Bestätigt“ + „beste 3“ ergibt die drei besten bestätigten
  Rufe je Art. Mit korrigierter Art zählt die Erkennung für die korrigierte Art.
- **„Alle angezeigten ungeprüften …“** bewertet alle ungeprüften
  Erkennungen, die gerade angezeigt werden, auf einmal: als falsch, unsicher
  oder bestätigt. Vorher fragt der Gegenhörer nach und nennt Anzahl und Arten.
  Bereits geprüfte Erkennungen bleiben unverändert. Typischer Ablauf: mit
  „⚠ nur unplausible“ oder dem Artfilter z. B. alle Virginiauhus anzeigen,
  ein paar anhören, dann den Rest als falsch markieren.
- **„↶ Rückgängig“** (⌘Z / Strg+Z) nimmt die letzte Bearbeitung zurück:
  eine Prüfung, eine Sammelbewertung als Ganzes oder eine Änderung an
  „Korrigierte Art“ bzw. „Notiz“. Eine korrigierte Art samt dem automatisch
  gesetzten „falsch“ ist ein Schritt. Mehrfaches Rückgängig geht schrittweise
  zurück, bis zum Öffnen der CSV.
- **„↷ Wiederherstellen“** (⌘⇧Z auf dem Mac, Strg+Y oder Strg+Umschalt+Z)
  holt zurückgenommene Bearbeitungen schrittweise wieder. Eine neue
  Bearbeitung nach dem Rückgängigmachen leert die Liste.

Die Prüfungen werden automatisch in einer eigenen Datei neben der CSV
gespeichert (`<CSV-Name>.pruefung.csv`); die BirdNET-CSV selbst bleibt
unverändert. Geschrieben wird eine Sekunde nach der letzten Bewertung im
Hintergrund (bei vielen schnell hintereinander gedrückten Tasten also nur
einmal), beim Schließen des Fensters und vor dem erneuten Öffnen einer CSV
sofort. Die
Zuordnung erfolgt über den Dateipfad, wie er in der CSV steht, Start, Ende und
wissenschaftlichen Artnamen. Sie bleibt also erhalten, wenn die WAV-Dateien
verschoben werden. Gespeicherte Prüfungen, die zu keiner Erkennung mehr passen
(z. B. nach einer neuen BirdNET-Analyse mit anderen Pfaden), bleiben in der
Prüfdatei erhalten.

## Mehrere CSV-Dateien

Im Dialog von **„CSV öffnen …“** lassen sich mehrere Dateien auf einmal
wählen, z. B. die Ergebnisse von Motte 1 und Motte 2. **„+ CSV …“** fügt
weitere zu den geöffneten hinzu. Alle Erkennungen stehen dann in einer
gemeinsamen Tabelle:

- Die Spalte **Quelle** nennt die CSV, **Recorder** den Ordner über den
  Tagesordnern (z. B. `MOTTE1`). Beide Spalten erscheinen nur, wenn es
  mehrere Quellen bzw. Recorder gibt.
- Filter, Sammelbewertung, Artenübersicht, Diagramm und Export gelten für
  alle geöffneten CSVs zusammen.
- Prüfungen werden weiterhin je CSV in deren eigene Prüfdatei geschrieben.
  Jede CSV lässt sich also später auch einzeln öffnen.
- BirdNET- und BTO-CSVs können gemischt werden. Beschriftungen wie
  „BirdNET-Confidence“ oder „BTO-Score“ richten sich nach der Quelle der
  jeweiligen Erkennung.
- Eine schon geöffnete Datei wird nicht doppelt geladen. Beim Hinzufügen
  beginnt Rückgängig wieder bei null.

## Standort, Sonnenauf- und -untergang

**„📍 Standort …“** legt für jeden Recorder fest, wo er hing:

- **Koordinaten** eintippen, z. B. `48.13743, 11.57549`, `48,137; 11,575`
  oder `48°08'13"N 11°34'30"E`. Man kann auch einen Link von Google Maps
  oder OpenStreetMap einfügen.
- Alternativ **in die Karte klicken** (OpenStreetMap). Ziehen verschiebt die
  Karte, Mausrad, Doppelklick und +/− zoomen. Die übrigen Recorder sind als
  graue Punkte eingezeichnet. Die Karte braucht Internet, Kacheln werden
  30 Tage zwischengespeichert. Offline bleibt die Eingabe der Koordinaten.
- **„Für alle Recorder übernehmen“** gibt allen Recordern ohne Standort
  denselben Standort.
- **Zeitzone der Dateinamen:** AudioMoth schreibt sie in den Kommentar der
  WAV-Datei, von dort wird sie übernommen, z. B. `UTC+1`. Ohne Angabe am
  Gerät gilt UTC. Ist die Zeitzone falsch, verschieben sich alle Werte um
  die Differenz.
- **Land, Ortsname, Höhe** braucht nur der
  [Export als xeno-canto-Batch](#xeno-canto-batch). Das Land steht auf
  Englisch da, z. B. `Germany`. **„Ort und Höhe abfragen“** holt alle drei
  Angaben: Land und Ort von OpenStreetMap (Nominatim), die Höhe von
  Open-Meteo. Dafür gehen die Koordinaten an diese beiden Dienste, und zwar
  nur, wenn man auf den Knopf drückt. Danach die Werte prüfen. Wer einen
  Standort verschiebt, behält diese Angaben und sollte sie danach neu
  abfragen.

Die Standorte werden je CSV in `<CSV-Name>.standorte.json` neben der CSV
gespeichert, mit einem Eintrag je Recorder. Beim nächsten Öffnen sind sie
wieder da.

Zum Wiederverwenden, z. B. für alle Analysen eines Projekts:

- **„Standorte speichern unter …“** schreibt alle Standorte des Dialogs in
  eine eigene Datei an beliebigem Ort, z. B. `Projekt Standorte.json`.
- **„Standorte laden …“** übernimmt sie für die geöffneten CSVs. Zugeordnet
  wird über den Recorder-Namen, z. B. `MOTTE1`. Enthält die Datei nur einen
  Standort mit anderem Namen, fragt der Gegenhörer, ob er für alle Recorder
  gelten soll.

Das Format ist dasselbe wie bei der Datei neben der CSV:

```json
{
  "MOTTE1": {"lat": 48.137, "lon": 11.575, "timezone": "UTC+1",
             "country": "Germany", "place": "Isarauen, Bayern", "elevation": 520}
}
```

`country`, `place` und `elevation` sind optional.

Mit Standort zeigt die Tabelle die Spalte **Sonne**: die Zeit zum näheren
Sonnenereignis der Nacht, z. B. `SU +1:07` (1 h 7 min nach
Sonnenuntergang) oder `SA −0:40` (40 min vor Sonnenaufgang). Bezug ist die
Nacht von 12 bis 12 Uhr, also der Untergang am Abend und der Aufgang am
Morgen danach.

- Sortiert wird die Spalte nach Minuten seit Sonnenuntergang.
- Der Tooltip nennt die Uhrzeiten von Untergang und Aufgang.
- Die Statuszeile und die Kopfzeile des PNG-Exports enthalten den Wert.
- Berechnet wird nach dem Verfahren der NOAA, auf etwa eine Minute genau,
  für den Sonnenmittelpunkt 0,833° unter dem Horizont (wie in Kalendern).
  Bei Polartag oder Polarnacht bleibt die Spalte leer.

## Plausibilität: Artenliste

Erkennungen von Arten, die nicht auf der Artenliste stehen, markiert der Gegenhörer
in der Spalte „Common name“ mit **⚠** (orange). Meist sind das
Fehlbestimmungen: Läuft BirdNET ohne Ortsfilter, meldet es auch Arten aus
Amerika, Asien oder Australien. In den Beispieldaten von Motte 1 sind das 90
von 167 Arten, z. B. Virginiauhu, Rotbrustkleiber und Tasmanerddrossel.

- **„⚠ nur unplausible“** zeigt nur diese Erkennungen. So lassen sie sich
  gezielt anhören und als „falsch“ markieren. Die Zahl dahinter nennt die
  Anzahl der markierten Erkennungen.
- **„Artenliste …“** wählt die Liste:
  - **Eingebaute Liste** (Standard): alle Arten aus `artnamen_de.csv`, also
    Vögel Europas, häufige Säugetiere, Amphibien und Heuschrecken. Fehlt dort
    eine heimische Art, einfach eine Zeile ergänzen.
  - **Eigene Artenliste(n):** eine oder mehrere Textdateien, die
    zusammengefasst werden. Für Ort und Jahreszeit passende Listen erzeugt
    BirdNET-Analyzer (Format `Strix aluco_Waldkauz`, siehe
    [Eigene Artenliste erzeugen](#eigene-artenliste-erzeugen)). Ebenso geht
    eine Datei mit einem wissenschaftlichen Namen pro Zeile oder eine CSV mit
    dem wissenschaftlichen Namen in der ersten Spalte.
  - **Keine Prüfung.**
- Der Dialog zeigt vorab, wie viele Arten der geöffneten CSV nicht auf der
  gewählten Liste stehen.
- Nicht-Vogel-Klassen (Motor, Sirene, Hund, menschliche Stimme …) werden nie
  markiert.

Die eingebaute Liste erkennt Arten aus anderen Erdteilen. Ob eine europäische
Art an diesem Ort und zu dieser Jahreszeit zu erwarten ist (z. B. das
Tüpfelsumpfhuhn im Februar), kann nur eine Liste für Ort und Woche beurteilen.

### Gruppen in der Artenliste

Für das Diagramm „Aktivität je Gruppe und Art“ lassen sich Arten in einer
eigenen Artenliste zu Gruppen zusammenfassen, z. B. planungsrelevante Arten,
Gebäudebrüter oder Rote Liste. Zwei Schreibweisen, auch gemischt:

- **Überschrift** `# Gruppe: …` – alle Arten darunter gehören zu dieser
  Gruppe, bis zur nächsten Überschrift. Andere Kommentarzeilen (z. B. der Kopf
  einer BirdNET-Liste) sind keine Gruppen. Eine Art darf unter mehreren
  Überschriften stehen.

  ```text
  # Gruppe: Gebäudebrüter
  Passer domesticus_Haussperling
  Apus apus_Mauersegler
  # Gruppe: Rote Liste
  Passer domesticus_Haussperling
  ```

- **Spalte „Gruppe“** in einer CSV mit Kopfzeile (Trennzeichen Komma,
  Semikolon oder Tabulator); mehrere Gruppen mit `|` trennen:

  ```text
  Wissenschaftlicher Name;Deutscher Name;Gruppe
  Passer domesticus;Haussperling;Gebäudebrüter | Rote Liste
  Strix aluco;Waldkauz;Eulen
  ```

Enthält keine der gewählten Listen Gruppen (oder ist die eingebaute Liste
bzw. keine Prüfung gewählt), nimmt das Diagramm die Vogelgruppen aus
`artnamen_de.csv`.

**Gruppenlisten:** Steht in einer Datei die Zeile `# Nur Gruppen`, liefert
sie nur Gruppen für das Diagramm und ändert die Plausibilitätsprüfung nicht.
Sonst würde z. B. eine Rote Liste ausgestorbene Arten wie den Waldrapp
plausibel machen. Gruppenlisten unter „Artenliste …“ zusammen mit einer
Artenliste für Ort und Woche wählen; ohne eine solche bleibt die Prüfung aus.
In `examples/` liegen zwei Gruppenlisten:

- `Gruppe_RoteListe_Bayern_Brutvoegel.txt` – Rote Liste der Brutvögel
  Bayerns 2016 (LfU, Kategorien 0, 1, 2, 3, R und V, Stand 2015) aus der
  Tabelle `rl_brutvoegel_bayern_gesamt.xlsx` auf der
  [LfU-Seite der Roten Listen](https://www.lfu.bayern.de/natur/rote_listen_bayern/rote_liste_tiere/2016/).
  Nennt BirdNET eine Art anders (z. B. *Curruca nisoria* statt
  *Sylvia nisoria*), steht der BirdNET-Name aus `artnamen_de.csv` als zweite
  Zeile dabei.
- `Gruppe_RoteListe_Deutschland_Brutvoegel.txt` – Rote Liste der Brutvögel
  Deutschlands, 6. Fassung (Ryslavy et al. 2020, Kategorien 0, 1, 2, 3, R
  und V) aus den Daten der
  [DDA-Seite zur Roten Liste](https://www.dda-web.de/voegel/rote-liste-brutvoegel),
  BirdNET-Namen wie bei der bayerischen Liste. Die bayerische Liste von 2016
  ist die aktuelle Fassung für Bayern; die deutsche ist neuer, gilt aber
  bundesweit.
- `Gruppe_Gebaeudebrueter.txt` – häufige und gelegentliche Gebäudebrüter
  nach den [Artenporträts des LBV-Projekts „Gebäudebrüter in Oberbayern“](https://www.botschafter-spatz.de/gebaeudebrueter/artenportraets)
  (ohne Fledermäuse).

### Eigene Artenliste erzeugen

BirdNET-Analyzer berechnet aus Koordinaten und Woche, welche Arten dort zu
erwarten sind (Standortmodell auf Grundlage von eBird-Beobachtungen).
Anleitung: [BirdNET-Analyzer-Dokumentation](https://birdnet-team.github.io/BirdNET-Analyzer/),
Abschnitt *Usage → CLI → birdnet_analyzer.species*
([Quelltext der Seite auf GitHub](https://github.com/birdnet-team/BirdNET-Analyzer/blob/main/docs/usage/cli.rst)).

- **Oberfläche:** im BirdNET-Analyzer-GUI den Reiter **„Arten“** („Species“)
  öffnen, Breitengrad, Längengrad, Woche und „Schwellenwert für
  Standortfilter“ einstellen, Ausgabeverzeichnis wählen. Gespeichert wird
  `species_list.txt`.
- **Kommandozeile** (nach `pip install birdnet-analyzer`):

  ```bash
  python -m birdnet_analyzer.species Artenliste_Woche08.txt --lat 48.1 --lon 11.4 --week 8 --sf_thresh 0.003
  ```

Beim Einstellen beachten:

- **Woche ist nicht die Kalenderwoche.** BirdNET teilt jeden Monat in vier
  Wochen (1–48): Woche 1–4 = Januar, 5–8 = Februar, 9–12 = März usw. Die
  Kalenderwoche 9 (Ende Februar) entspricht also BirdNET-Woche 8, Anfang
  März ist Woche 9. Für einen längeren Zeitraum je Woche eine Liste erzeugen
  und unter „Artenliste …“ alle zusammen wählen; der Gegenhörer vereinigt sie.
- **Schwellenwert für Eulen senken.** Der Standardwert 0,03 ist für
  nachtaktive Arten zu hoch, weil sie bei eBird selten gemeldet werden:
  Im Raum München liegen Ende Februar Waldkauz bei 0,027, Schleiereule bei 0,005
  und Uhu bei 0,004. Mit 0,03 würden alle Rufe dieser Arten als ⚠ markiert.
  Mit 0,003 stehen alle heimischen Eulen auf der Liste, Sommervögel wie
  Grauschnäpper, Mauersegler oder Tüpfelsumpfhuhn aber weiterhin nicht.
- **Sprache:** Der Gegenhörer liest nur den wissenschaftlichen Namen vor dem
  `_`. Ob dahinter der deutsche oder englische Name steht, ist egal.

Die Beispielliste `examples/Artenliste_KW09.txt` (205 Arten)
enthält alle Arten mit einem Wert ab 0,003 in Woche 8 oder 9. In den
Beispieldaten von Motte 1 markiert sie 100 von 172 Arten, die eingebaute
Liste 90. Die zehn zusätzlichen sind europäische Arten, die Ende Februar
nicht zu erwarten sind, z. B. Tüpfelsumpfhuhn, Grauschnäpper, Zwergohreule
und Nachtschwalbe.

## Artenübersicht

„📋 Artenübersicht“ öffnet eine Tabelle mit einer Zeile pro Art, als
Grundlage für die Ergebnistabelle im Gutachten. Sie aktualisiert sich bei
jeder Prüfung; Auswahl, Sortierung und Bildlauf bleiben dabei erhalten.

| Spalte | Inhalt |
|---|---|
| Nachweis | **verifiziert** (mindestens eine Erkennung bestätigt), **unsicher** (keine bestätigt, mindestens eine unsicher), **nicht verifiziert** (nur ungeprüfte), **verworfen** (alle falsch) |
| Erkennungen | gezählte Erkennungen: alles außer „falsch“, im Confidence-Bereich (gilt nicht für bestätigte) |
| bestätigt / unsicher / ungeprüft / falsch | alle Erkennungen der Art nach Prüfstatus |
| Nächte | Nächte (12 bis 12 Uhr) mit mindestens einer gezählten Erkennung |
| Erster / Letzter Nachweis | Rufzeit der frühesten und spätesten gezählten Erkennung |
| Max. Confidence | höchste Confidence der gezählten Erkennungen |
| Gerät/Standort | Ordnername über den Tagesordnern, z. B. `MOTTE1` |
| Hinweis | ⚠ nicht auf der Artenliste |

- **Korrigierte Art übernehmen** (Standard: an): wie im Diagramm. Der
  wissenschaftliche Name korrigierter Arten kommt aus der CSV oder aus
  `artnamen_de.csv`.
- **Nicht-Vogel-Klassen ausblenden** (Standard: an) und **Verworfene Arten
  ausblenden**.
- **Confidence von … bis** – wie im Diagramm; gilt nicht für bestätigte
  Erkennungen.
- Ein Klick auf einen Spaltenkopf sortiert. Ein Doppelklick auf eine Art
  zeigt ihre Erkennungen in der Tabelle im Hauptfenster.
- **Kopieren** legt die Tabelle in der angezeigten Reihenfolge in die
  Zwischenablage. In Word wird sie als Tabelle eingefügt, in Excel in Zellen.
- **Als CSV speichern …** schreibt eine CSV für ein deutsches Excel
  (Semikolon, Dezimalkomma, UTF-8).

Die Einstellungen werden gespeichert.

## Diagramm

„📊 Diagramm“ öffnet die Diagramm-Einstellungen; im Diagrammfenster lassen
sie sich über „Einstellungen …“ ändern, „Aktualisieren“ übernimmt neue
Prüfungen. Die Einstellungen werden gespeichert.
Die Höhe des Diagramms richtet sich nach der Zahl der Arten, bei vielen Arten
scrollt das Fenster; „Als PNG speichern“ speichert das ganze Diagramm.
Linien zwischen den Artzeilen liegen vor den Daten und laufen bis in die
Anzahlspalte, so lässt sich jede Zahl rechts ihrer Art zuordnen.

Beispiele aus `examples/` (Motte 1 und 2, Arten ab 20 Erkennungen, Standort
München; neu erzeugen mit `python docs/beispiel_diagramme.py`). Oben im
README stehen die Rufzeiten je Art nach Confidence gefärbt, Nachtaufnahmen
mit schraffierten Lücken am Tag.

| Heatmap Art × Stunde | Nachweismatrix Art × Nacht |
|:---:|:---:|
| ![Heatmap Art × Stunde](docs/diagramm_heatmap.png) | ![Nachweismatrix Art × Nacht](docs/diagramm_nachweismatrix.png) |

Die Beispieldaten sind ungeprüft, daher ist die Nachweismatrix einheitlich
grau; nach dem Prüfen zeigt sie je Nacht den besten Prüfstatus. Dasselbe
gilt für die Balken im Diagramm „Aktivität je Gruppe und Art“:

![Aktivität je Gruppe und Art](docs/diagramm_gruppen.png)

- **Arten** – mit Suchfeld; abgewählte Arten (z. B. Motor, Siren) bleiben
  auch für andere CSV-Dateien abgewählt.
- **Nur Arten der Artenliste** – nur Arten ins Diagramm übernehmen, die auf
  der unter „Artenliste …“ gewählten Liste stehen (eingebaute Liste oder
  eigene Datei); die übrigen werden in der Artenauswahl ausgeblendet, unter
  dem Diagramm steht ein Hinweis. Ohne gewählte Artenliste ist die Option
  gesperrt. Wird die Artenliste gewechselt, zeichnet ein offenes
  Diagrammfenster mit der neuen Liste neu.
- **Prüfung** – welche Erkennungen zählen; Standard: alles außer „falsch“.
- **Korrigierte Art übernehmen** – Erkennungen mit korrigierter Art zählen für
  die korrigierte Art; „falsch“ mit korrigierter Art gilt dabei als bestätigt.
- **Confidence von … bis** – nur Erkennungen in diesem Bereich (Grenzen
  eingeschlossen); gilt nicht für bestätigte Erkennungen.
- **Diagramm**
  - **Rufzeiten je Art** – jede Erkennung als senkrechter Strich in der Zeile
    ihrer Art.
  - **Heatmap Art × Stunde** – Erkennungen je Art und Stunde, über alle
    Nächte zusammengezählt; die Zahl steht in der Zelle, die Farbskala ist
    logarithmisch (sonst überstrahlt die Amsel alles), leere Zellen bleiben
    grau. Eine Linie markiert Mitternacht.
  - **Nachweismatrix Art × Nacht** – eine Spalte je Nacht (Datum des Abends,
    12 bis 12 Uhr); die Zelle ist gefüllt, wenn die Art in der Nacht
    nachgewiesen wurde, die Farbe zeigt den besten Prüfstatus der Nacht
    (bestätigt vor unsicher vor ungeprüft vor falsch), die Zahl die
    Erkennungen. Mit „Anzahl … als Spalte rechts“ steht dort die Stetigkeit,
    z. B. `3/4` Nächte. Nächte ohne Aufnahme bleiben als schraffierte Lücke
    frei; mehr als drei fehlende Nächte am Stück werden zu einer Spalte
    („05.03.–19.03.“) zusammengefasst und zählen bei der Stetigkeit nicht
    mit. Bei wenigen Nächten sind die Spalten höchstens
    0,8 Zoll breit, die Legende steht dann rechts daneben.
  - **Aktivität je Gruppe und Art (Minuten)** – eingerückte Liste: alle
    Arten, darunter jede Gruppe und ihre Arten, rechts die Minuten mit
    Rufaktivität. Eine Minute zählt je Recorder (Ordner der WAV-Datei)
    einmal, auch wenn darin mehrfach gerufen wurde. Alle Balken haben
    denselben Maßstab (alle Minuten = volle Breite). Jeder Balken ist nach
    dem besten Prüfstatus der Minute geteilt: bestätigt in der Farbe der
    Gruppe, unsicher blass, ungeprüft grau; als falsch markierte
    Erkennungen zählen nicht. So zeigt das Diagramm auf einen Blick, wie
    viel der Aktivität schon abgesichert ist. Die Gruppen kommen aus der
    gewählten Artenliste (siehe
    [Gruppen in der Artenliste](#gruppen-in-der-artenliste)), sonst sind es
    die Vogelgruppen aus `artnamen_de.csv` (Eulen, Singvögel, Limikolen …).
    Arten ohne Gruppe stehen unter „ohne Gruppe“. Eine Art kann in mehreren
    Gruppen stehen, und mehrere Arten können in derselben Minute rufen; die
    Minuten einer Gruppe sind deshalb nicht die Summe ihrer Arten. Bei
    „nach Anzahl“ sind Gruppen und Arten nach Minuten sortiert, sonst stehen
    die Gruppen in der Reihenfolge der Artenliste. Mit **„Arten ohne Gruppe
    ausblenden“** fallen Arten, die in keiner Gruppe stehen, weg, auch aus
    der obersten Zeile („Alle Arten in Gruppen“); unter dem Diagramm steht,
    wie viele Arten das betrifft. Zeitachse,
    Farbe, Anzahlspalte und Sonne gelten hier nicht.
- **Aufnahmezeiten** – Zeiten, in denen kein Recorder aufgenommen hat, sind
  in allen Diagrammen schraffiert (bei den Rufzeiten z. B. der Tag zwischen
  zwei Nachtaufnahmen, in der Heatmap Stunden ganz ohne Aufnahme). So lässt
  sich „nichts gerufen“ von „nicht aufgenommen“ unterscheiden. Die
  Aufnahmezeiten stammen aus der Dateiliste, die BirdNET neben die
  Ergebnisse schreibt (`BirdNET_SelectionTable.list.txt` bzw.
  `<Name der CSV>.list.txt`, alle analysierten WAV-Dateien), sonst aus den
  WAV-Dateien in den Ordnern der erkannten Dateien. Beginn jeder Datei aus
  dem AudioMoth-Dateinamen, die Länge aus dem üblichen Abstand zur nächsten
  Datei. Ohne beides werden keine Lücken eingezeichnet.
- **Tagesbeginn** – „alle Nächte übereinander“, Heatmap und Nachweismatrix
  teilen die Zeit in 24-Stunden-Abschnitte. Ein Abschnitt beginnt mitten in
  der längsten täglichen Aufnahmepause: bei Nachtaufnahmen (z. B.
  19:00–07:30) um 13 Uhr, die Abschnitte heißen „Nacht“ (Datum des Abends);
  bei Tagaufnahmen (z. B. 05–21 Uhr) um 1 Uhr, die Abschnitte heißen „Tag“.
  So werden auch Tagesaufnahmen nicht mittags zerschnitten. Bei Aufnahmen
  rund um die Uhr bleibt es bei 12 Uhr.
- **Zeitachse** (nur Rufzeiten) – Datum und Uhrzeit oder nur Uhrzeit, alle
  Nächte bzw. Tage übereinander, um die Rufaktivität im Tagesverlauf zu
  vergleichen. Bis zwei Wochen ist Mitternacht eine kräftige Linie mit
  Wochentag und Datum („Sa 28.02.“), dazwischen Stundenstriche, bei bis zu
  vier Tagen mit Stundenzahlen.
- **Farbe** (nur Rufzeiten) – nach Prüfstatus (bestätigt grün, unsicher
  orange, ungeprüft grau, falsch rot; Legende mit Anzahl über dem Diagramm),
  nach Confidence (mit Farbskala) oder einheitlich.
- **Arten sortieren** – alphabetisch, nach Anzahl der Erkennungen oder nach
  mittlerer Rufzeit in der Nacht (Nachtrufer oben, Morgenchor unten).
- **Artnamen** – deutsch oder deutsch und wissenschaftlich (kursiv). Für
  korrigierte Arten, die BirdNET nie gemeldet hat, kommt der wissenschaftliche
  Name aus `artnamen_de.csv`.
- **Arten ab … Erkennungen** – seltenere Arten werden ausgeblendet, z. B. um
  bei ungeprüften Daten Einzelmeldungen wegzulassen; unter der Zeitachse steht,
  wie viele Arten das betrifft.
- **Anzahl der Erkennungen als Spalte rechts** – schmale Balken mit der Zahl;
  bei Farbe nach Prüfstatus nach Status gestapelt.
- **Sonnenuntergang und -aufgang einzeichnen** (Standard: an, braucht einen
  Standort): Die Nacht ist blau hinterlegt, Untergang und Aufgang sind
  gestrichelt. Bei „alle Nächte übereinander“ und in der Heatmap stehen die
  Uhrzeiten an den Linien, z. B. `SU 17:54–17:59` für den Bereich über alle
  Nächte.
- **Titel** – leer lassen für ein Diagramm ohne Titel.

## Datensatz exportieren

„📁 Exportieren …“ kopiert die WAV-Dateien ausgewählter Arten in einen neuen
Ordner; die Originale bleiben unverändert. Die Auswahl folgt denselben Regeln
wie das Diagramm, die Einstellungen werden gespeichert:

- **Prüfung** – welche Erkennungen exportiert werden; Standard: alles außer
  „falsch“.
- **Korrigierte Art übernehmen** – Erkennungen mit korrigierter Art zählen für
  die korrigierte Art (auch für „Unterordner pro Art“); „falsch“ mit
  korrigierter Art gilt dabei als bestätigt. Die Artenliste enthält deshalb
  auch die korrigierten Arten.
- **Confidence von … bis** – nur Erkennungen in diesem Bereich (Grenzen
  eingeschlossen); gilt nicht für bestätigte Erkennungen.
- **🏆 Je Art … beste Erkennungen** – nur die N Erkennungen mit der höchsten
  Confidence je Art (nach Prüfung und Confidence-Bereich), „alle“ = ohne
  Begrenzung. Vorbelegt mit der Einstellung „🏆 je Art“ der Tabelle.
- **Nur Ausschnitte als eigene WAVs, ± … s** – statt der ganzen Aufnahme je
  Erkennung eine kurze WAV-Datei: die Erkennung plus Vor- und Nachlauf
  (Standard ± 1 s), Abtastrate und Bittiefe wie im Original. Gedacht für
  Referenzrufe, etwa für eine eigene Rufsammlung oder eine Datenbank.
  Name: Art, Rang (01 = höchste Confidence der Art) und bei
  AudioMoth-Dateien die Uhrzeit des Ausschnittbeginns, z. B.
  `Waldkauz_01_20260227_013012.wav` – der Ausschnitt lässt sich also wie
  eine AudioMoth-Datei wieder öffnen, Rufzeit und Sonnenbezug stimmen.
  Die CSV (`BirdNET_Referenzen_….csv`) zeigt mit Start/Ende auf den
  Ausschnitt und enthält zusätzlich `Originaldatei`, `Original Start (s)`,
  `Ausschnitt ab (s)`, `Rufzeit`, Prüfung, korrigierte Art, Notiz und mit
  Standort `Breite`/`Länge`. Typisch: Prüfung nur „✔ bestätigt“, beste 3,
  Ausschnitte, Unterordner pro Art.
- **Unterordner pro Art** – sonst landen alle Dateien in einem Ordner.
- **CSV mit ablegen** – eine BirdNET-CSV der exportierten Erkennungen mit
  Pfaden relativ zum Zielordner. Die Prüfungen dieser Erkennungen kommen in
  eine Prüfdatei daneben (`<CSV-Name>.pruefung.csv`). Öffnet man den
  exportierten Datensatz im Gegenhörer, sind die Prüfungen also wieder da.
  Mit Standort enthält die CSV zusätzlich die Spalten `Sonne`,
  `Min. nach SU` und `Min. vor SA` (ganze Minuten) für die Auswertung in
  Excel.
  Außerdem steht der Recorder als Spalte `Recorder` in der CSV, weil die
  neuen Pfade keine Recorder-Ordner mehr haben. Die Standorte der
  exportierten Recorder kommen in eine Standortdatei daneben. Der
  exportierte Datensatz zeigt beim Öffnen also gleich die Sonnenwerte.

### xeno-canto-Batch

Wer viele bestätigte Aufnahmen mit [xeno-canto](https://xeno-canto.org)
teilen will, kann sie als Batch vorbereiten
([Artikel bei xeno-canto](https://xeno-canto.org/article/297)). Selbst
hochladen kann man einen Batch nicht: Die CSV geht per Mail an
`contact@xeno-canto.org`, die Aufnahmen gehen als ZIP über einen Dienst wie
WeTransfer oder Dropbox. Die Admins prüfen die Metadaten und melden sich,
wenn etwas nicht passt. Den ersten Batch sollte man klein halten (bis etwa
100 Aufnahmen).

Im Export-Dialog **„Als xeno-canto-Batch“** anhaken:

- Exportiert werden **nur bestätigte Erkennungen**, mit „Korrigierte Art
  übernehmen“ auch „falsch“ mit korrigierter Art. Die Auswahl der
  Prüfstatus ist dabei gesperrt.
- Je Erkennung entsteht ein **Ausschnitt** mit Vor- und Nachlauf
  (Standard ± 5 s, getrennt von den normalen Ausschnitten gespeichert).
  Erkennungen derselben Art in derselben Datei, deren Ausschnitte sich
  überschneiden, werden **zu einem Ausschnitt zusammengefasst**. So
  entstehen nicht viele fast gleiche Aufnahmen eines Vogels, der
  durchgehend ruft.
- „🏆 Je Art“ und der Confidence-Bereich gelten wie beim normalen Export.

„Weiter …“ öffnet einen zweiten Dialog für die Angaben, die für alle
Aufnahmen gleich sind (sie werden gespeichert): **Aufnehmer**, **Lizenz**
(die Creative-Commons-Lizenzen der Vorlage), **Gerät** (Standard
`AudioMoth`), **Mikrofon**, **Qualität** A–E (Standard C, weil automatische
Aufnahmen leicht zu gut bewertet werden) und **Uhrzeit in** (Standard
MEZ/MESZ). Die Uhrzeit der Dateinamen wird mit der Zeitzone aus
„Standort …“ in Ortszeit umgerechnet, wahlweise mit EU-Sommerzeit.

Darunter stehen die Arten mit der Zahl der Aufnahmen und alles, was noch
fehlt: Aufnehmer, Standort, Land, Ortsname, Höhe, Uhrzeit. Fehlende
Angaben bleiben in der CSV leer und lassen sich dort nachtragen.
**„Artnamen bei xeno-canto prüfen“** fragt je Art ab, wie viele Aufnahmen
xeno-canto dazu hat (dafür braucht es den [API-Schlüssel](#api-schlüssel)).
Keine einzige Aufnahme heißt meist, dass BirdNET die Art anders benennt als
xeno-canto, z. B. mit einer anderen Gattung. Dann den Namen in der CSV
anpassen.

Im Zielordner landen:

- `xeno-canto_batch_JJJJMMTT_HHMMSS.csv` mit den 29 Spalten der Vorlage, in
  derselben Reihenfolge, UTF-8.
- `xeno-canto_batch_JJJJMMTT_HHMMSS.zip` mit den Ausschnitten, ohne Ordner.
- `audio/` mit denselben Ausschnitten, zum Anhören.

Die Ausschnitte heißen nach dem wissenschaftlichen Namen, z. B.
`Strix_aluco_01_20260227_190130.wav`. Die Nummer gibt den Rang innerhalb
der Art an (01 = höchste Confidence), dahinter steht der Beginn wie in
AudioMoth-Dateinamen. Abtastrate und Bittiefe bleiben wie im Original;
WAV nimmt xeno-canto an.

So werden die Spalten gefüllt:

| Spalte                          | Wert                                                        |
|---------------------------------|-------------------------------------------------------------|
| filename                        | Name des Ausschnitts                                        |
| latitude, longitude             | Standort des Recorders                                      |
| country, location name, elevation | Land, Ortsname, Höhe aus „Standort …“                     |
| recording date, time of day     | Beginn des Ausschnitts in Ortszeit (`JJJJ-MM-TT`, `hh:mm`); ohne AudioMoth-Namen leer bzw. `??:??` |
| license, recordist name, recording device, microphone, quality | aus dem Dialog               |
| type                            | `single species`                                            |
| automatic recording             | `yes`                                                       |
| genus, species, subspecies      | wissenschaftlicher Name; bei korrigierter Art über die CSV und `artnamen_de.csv` |
| animal seen?, playback used?    | `no`                                                        |
| recording method                | `field recording`                                           |
| background species              | andere bestätigte Arten, die sich mit dem Ausschnitt überschneiden |
| remarks                         | auf Wunsch „Automatic recording, identified with BirdNET (confidence 0.92, 3 detections), verified by listening and spectrogram.“, dazu die Notizen |
| sex(es), life stage(s), sound type(s), collection date, temperature, collection specimen reference | leer |

Die Qualität gilt zunächst für alle Aufnahmen. Bessere Werte je Aufnahme
liefert z. B. das Werkzeug „wSNR batch“ aus
[Artikel 275](https://xeno-canto.org/article/275). Seine Liste lässt sich
in die Spalte `quality` der CSV einfügen. Rufart, Geschlecht und
Lebensstadium kann man ebenfalls in der CSV nachtragen. Die erlaubten Werte
stehen in der Vorlage von xeno-canto.

BirdNET-Klassen ohne Art (Motor, Sirene, …) und korrigierte Arten, deren
wissenschaftlicher Name sich nicht finden lässt, werden nicht exportiert.
Beide Dialoge zeigen sie an.

## Spektrogramm

Unter der Tabelle zeigt der Gegenhörer das Spektrogramm der gewählten Erkennung:
das BirdNET-Segment plus je eine Sekunde davor und danach.

- Das BirdNET-Segment ist durch gestrichelte Linien begrenzt, der Kontext
  links und rechts ist leicht grau hinterlegt.
- Die orange Linie zeigt die aktuelle Abspielposition.
- Ein Klick ins Spektrogramm spielt ab dieser Stelle bis zum Ende des
  Ausschnitts ab.
- Rechts daneben lässt sich ein Referenzruf einblenden (siehe unten).
- **„Rauschen ausgleichen“** (Standard: an) zieht je Frequenz den
  Rauschteppich ab, also den Median des Pegels im gezeigten Ausschnitt.
  Gleichmäßiges Rauschen wird dadurch überall gleich hell. Leise Rufe im
  tiefen Bereich, z. B. ein Waldkauz bei 0,8 kHz über Verkehrsrauschen,
  heben sich so deutlich ab. Die Einstellung gilt auch für die Referenz und
  den PNG-Export. Ausschalten, wenn ein Ruf den ganzen Ausschnitt füllt: Dann
  zählt er selbst zum Rauschteppich und wird abgeschwächt.
- **„bis …“** legt die obere Frequenzgrenze fest (2 / 4 / 8 / 12 / 24 kHz
  oder alles). Für Eulen eignet sich 4 kHz. 24 kHz entspricht dem Bereich, den
  BirdNET auswertet; „alles“ reicht bis zur halben Abtastrate, bei
  96-kHz-Aufnahmen also bis 48 kHz.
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
unabhängig von der Fenstergröße, und enthält keine Abspiellinie und keinen
Referenzruf (zu den Lizenzen siehe unten).

- **Kopfzeile:** Art (deutsch und wissenschaftlich), Datum und Uhrzeit des
  Rufs, BirdNET-Confidence (bei BTO-Exporten „BTO-Score“) und Prüfstatus („ungeprüft“, „bestätigt“,
  „unsicher“, „falsch“, ggf. mit korrigierter Art).
- **Fußzeile:** Dateiname, Gerät/Standort, BirdNET-Segment mit Erklärung der
  Markierung sowie die Spektrogramm-Einstellungen (Abtastrate, FFT-Länge,
  Fenster, Überlappung, Frequenzauflösung). Ist „Rauschen ausgleichen“ an,
  steht das in einer eigenen Zeile darunter.

Die Uhrzeit ist der Dateistart aus dem AudioMoth-Dateinamen plus Segmentbeginn.
Die Zeitzone (z. B. „UTC+1“) stammt aus dem Kommentar, den AudioMoth in den
WAV-Dateikopf schreibt; fehlt er, steht die Uhrzeit ohne Zeitzone da.
Gerät/Standort ist der Ordnername über den Tagesordnern, z. B. `MOTTE1` aus
`…/MOTTE1/20260227/…WAV`.

Der Prüfstatus kommt aus den Spalten „Prüfung“ und „Korrigierte Art“ der
Prüfung der Erkennungen. Er wird erst beim Speichern gelesen, eine eben
gesetzte Prüfung steht also mit drin. Fehlen die Spalten, steht „ungeprüft“
im Bild.

## Referenzruf von xeno-canto

Zum Vergleich zeigt der Gegenhörer rechts neben dem Spektrogramm eine
Referenzaufnahme der von BirdNET angegebenen Art von
[xeno-canto](https://xeno-canto.org). Eingeschaltet wird sie über
**„Referenzruf von xeno-canto“** in der Zeile unter den Wiedergabe-Buttons.

- **Gleicher Maßstab:** Das Referenzfeld hat dieselbe kHz-Achse und dieselben
  Sekunden pro Pixel wie das Spektrogramm. Ein Ruf, der in beiden gleich lang
  ist, ist also auch gleich breit.
- **Ausschnitt:** 3 Sekunden, automatisch an der lautesten Stelle der
  Aufnahme. Ziehen mit der Maus im Referenzfeld zeigt einen anderen Teil der
  Aufnahme.
- **Overlay:** Der vom Rauschen bereinigte Referenzruf liegt halbtransparent
  in Himbeerrot über dem Spektrogramm – in derselben Form wie im
  Referenzfeld, laute Anteile kräftiger als leise. Gleichmäßiges Rauschen,
  einzelne Rauschspitzen und Wind unter 150 Hz sind ausgeblendet. Der
  Gegenhörer richtet das Overlay automatisch am besten passenden Zeitpunkt
  aus. Es lässt sich mit der Maus waagerecht verschieben, die Frequenz bleibt
  fest. Rechtsklick → „Overlay automatisch ausrichten“ stellt die Ausrichtung
  wieder her. Ein Klick ohne Ziehen spielt wie gewohnt ab.
- **Abhören:** **R** oder der Button **„▶ Referenz (R)“** spielt den
  Referenzausschnitt ab, ein Klick ins Referenzfeld ab dieser Stelle. So lassen
  sich Erkennung (Leertaste) und Referenz (R) im Wechsel vergleichen; es läuft
  immer nur eines von beiden. „Playback Loop“ gilt für beide.
- **Typ:** „alle Laute“, „Ruf (call)“ oder „Gesang (song)“. Beim Waldkauz
  ist z. B. das „Huhuhu“ des Männchens bei xeno-canto als *song* eingetragen,
  das „Ku-witt“ als *call*.
- **Aufnahme:** Pro Art stehen bis zu 10 Aufnahmen zur Wahl. Zuerst kommen
  Qualität A, typische Laute (keine „aberrant“-Gesänge oder Nachahmungen),
  Aufnahmen ohne Hintergrundarten, Aufnahmen von 5 bis 90 Sekunden (laden
  schnell), Aufnahmen aus Deutschland. Gesucht wird zuerst in Europa, bei zu wenigen Treffern
  weltweit. Die gewählte Aufnahme merkt sich der Gegenhörer je Art.

Für BirdNET-Klassen ohne Tierart (Motor, Sirene, menschliche Stimme …) gibt
es keine Referenz. Bei manchen geschützten Arten gibt xeno-canto keine
Audiodateien heraus, das Referenzfeld zeigt dann einen Hinweis.

### API-Schlüssel

xeno-canto verlangt seit Oktober 2025 einen kostenlosen API-Schlüssel:

1. Unter [xeno-canto.org/account](https://xeno-canto.org/account) ein Konto
   anlegen bzw. anmelden und die E-Mail-Adresse bestätigen.
2. Den Schlüssel von der Kontoseite kopieren.
3. Im Gegenhörer auf **„🔑“** klicken und einfügen. Beim ersten Einschalten der
   Referenz fragt der Gegenhörer von selbst danach.

Der Schlüssel wird nur in den Einstellungen des Gegenhörers gespeichert.

Für die Entwicklung kann der Schlüssel auch in der Datei `.xeno-canto-key` im
Repository-Ordner oder in der Umgebungsvariablen `XENO_CANTO_API_KEY` stehen.
Er gilt, wenn in den Einstellungen keiner eingetragen ist. Die Datei steht in
`.gitignore` und wird nicht committet.

### Zwischenspeicher und Offline-Betrieb

Heruntergeladene Aufnahmen werden in WAV umgewandelt (mit dem Paket
`soundfile`, das libsndfile samt MP3-Unterstützung für macOS, Windows und
Linux mitbringt; nur für seltene Formate, die libsndfile nicht kennt, wird
`afconvert` bzw. `ffmpeg` verwendet) und dauerhaft gespeichert:

- macOS: `~/Library/Caches/gegenhoerer/xeno-canto/`
- Linux: `~/.cache/gegenhoerer/xeno-canto/`
- Windows: `%LOCALAPPDATA%\cache\gegenhoerer\xeno-canto\`

Suchergebnisse werden 30 Tage zwischengespeichert. Einmal geladene Referenzen
stehen also auch ohne Internet zur Verfügung, z. B. im Feld. Die Verbindung
läuft über `curl` (macOS, Windows 10+ und die meisten Linux-Systeme), damit
die Zertifikate des Systems verwendet werden; ohne `curl` über Python selbst.

### Lizenzen

Die Aufnahmen gehören den Aufnehmenden. Jede steht unter der Lizenz, die
die aufnehmende Person bei xeno-canto gewählt hat, meist Creative Commons
**mit NC (nicht kommerziell)**. Katalognummer, Aufnehmer und Lizenz stehen
deshalb direkt am Referenzfeld. Der Link rechts in der Referenzzeile öffnet
die Seite der Aufnahme.

Die Anzeige im Gegenhörer zum Bestimmen gibt die Aufnahme nicht weiter. Für
Abbildungen in bezahlten Gutachten oder anderen kommerziellen Veröffentlichungen
gilt das NC-Verbot dagegen. Laut xeno-canto-FAQ fragt man in diesem Fall
die aufnehmende Person. Der PNG-Export enthält deshalb keine Referenz.

## Große Datensätze

Der Gegenhörer ist für große Datensätze optimiert: Auch eine ganze Saison
mit Hunderttausenden Erkennungen lässt sich flüssig filtern, sortieren und
per Taste prüfen. Filter und Sortierung rechnen alle Zeilen auf einmal, die
Prüfdatei wird im Hintergrund gespeichert, die Artenübersicht rechnet nach
einer Prüfung nur die betroffenen Arten neu. Bei 500 000 Erkennungen
dauern Filtern und Sortieren Bruchteile einer Sekunde. Nur Diagramme mit
sehr vielen Arten brauchen einige Sekunden; „Arten ab … Erkennungen“ macht
sie schneller.

Selbst messen:

```bash
python benchmarks/large_dataset.py
```

## Aufbau des Codes

Gestartet wird mit `python gegenhoerer.py`; die Datei ruft
nur noch `main()` auf. Der Programmcode liegt im Paket `gegenhoerer/`,
ein Modul je Thema. Jedes Modul importiert nur, was es selbst braucht; die
Abhängigkeiten laufen von oben nach unten (keine Zyklen).

| Modul                   | Inhalt                                                        |
|-------------------------|---------------------------------------------------------------|
| `system.py`             | Plattform, QtMultimedia, Emoji-Schrift, Dateimanager          |
| `constants.py`          | Spalten, Prüfstatus, Tasten, Wiedergabe-Knöpfe                |
| `helpers.py`            | Ordnernamen, deutsche Sortierung, Rufzeiten, `map_unique`     |
| `filters.py`            | Tabellenfilter nach Recorder, Nacht und Zeitfenster           |
| `csv_import.py`         | BirdNET-, BTO-, Raven- und Excel-Dateien lesen, AudioMoth-Zeiten, Artnamen |
| `wav_files.py`          | WAV-Dateien suchen und zuordnen                               |
| `location.py`           | Standorte, Koordinaten, Sonnenauf- und -untergang             |
| `review.py`             | Prüfdatei (Schreiben im Hintergrund), Auswahl nach Prüfstatus |
| `summary.py`            | Artenübersicht (auch schrittweise nach Prüfungen) und Artenliste |
| `table.py`              | Datenmodell, Filter und Sortierung (numpy), Editoren und Ansicht der Tabelle |
| `audio.py`              | Wiedergabe über QtMultimedia, Abspielposition, Verstärkung, Filter, Tempo |
| `spectrogram.py`        | Spektrogramm berechnen und zeichnen, PNG-Export               |
| `reference.py`          | Referenzrufe von xeno-canto, Dialog für den API-Schlüssel     |
| `recordings.py`         | Aufnahmezeiten und Aufnahmelücken für das Diagramm           |
| `quality.py`            | Störabstand dB(ISO/ITU), Qualität A–E für xeno-canto          |
| `spectrogram_widget.py` | Spektrogramm mit Referenz und Overlay unter der Tabelle       |
| `export.py`             | Datensatz-Export                                              |
| `xc_batch.py`           | Export als xeno-canto-Batch: Ausschnitte, CSV nach Vorlage, Dialog |
| `chart.py`              | Diagramm-Einstellungen und Diagrammfenster                    |
| `summary_window.py`     | Dialog Artenliste, Fenster Artenübersicht                     |
| `location_dialog.py`    | Karte (OpenStreetMap) und Standortdialog                      |
| `flow_layout.py`        | umbrechende Bedienzeilen des Hauptfensters                    |
| `about.py`              | Fußzeile und Dialog „Über den Gegenhörer“                     |
| `main_window.py`        | Hauptfenster (`Gegenhoerer`): Aufbau, Schließen, `main()`   |

Das Hauptfenster selbst ist auf Mixin-Klassen verteilt, eine je Aufgabe.
`Gegenhoerer` erbt von allen; `init_ui` setzt das Fenster aus den
Bausteinen `build_…_row` der Mixins zusammen.

| Modul                   | Klasse           | Inhalt                                             |
|-------------------------|------------------|----------------------------------------------------|
| `window_sources.py`     | `SourcesMixin`   | CSVs öffnen und laden, Tabelle füllen              |
| `window_filters.py`     | `FilterMixin`    | Filterzeile: Recorder, Nacht, Zeitfenster          |
| `window_locations.py`   | `LocationMixin`  | Recorder, Standorte, Sonnenzeiten                  |
| `window_review.py`      | `ReviewMixin`    | Prüf-Buttons und Tasten, Prüfdatei, Sammelbewertung, Rückgängig, Fortschritt |
| `window_wav_folder.py`  | `WavFolderMixin` | fehlende WAV-Dateien suchen, WAV-Ordner            |
| `window_playback.py`    | `PlaybackMixin`  | Wiedergabe, Vor-/Nachlauf, Abhören, Spektrogramm-Einstellungen |
| `window_reference.py`   | `ReferenceMixin` | Referenzruf von xeno-canto                         |
| `window_analysis.py`    | `AnalysisMixin`  | Diagramm, Artenliste, Artenübersicht               |
| `window_export.py`      | `ExportMixin`    | Datensatz-Export                                   |

Alle öffentlichen Namen stehen zusätzlich direkt im Paket
(`gegenhoerer.Gegenhoerer`), so greifen auch die Tests darauf zu.

## Tests

Die Tests laufen ohne Bildschirm unter macOS, Linux und Windows (auf GitHub
für alle drei Systeme, siehe `.github/workflows/tests.yml`). Abgespielt wird
in den Oberflächen-Tests nie etwas, ein Audiogerät ist nicht nötig. Einstellungen und Prüfdateien landen in
temporären Ordnern, die echten Einstellungen des Gegenhörers bleiben unberührt.

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest
```

- `tests/test_core.py` – WAV-Zuordnung, Prüfdatei, Auswahl nach Prüfung,
  Export-Plan, BTO-Import, Spektrogramm-Berechnung, Artenübersicht,
  Artenlisten, Sonnenauf- und -untergang, Koordinaten, Standortdatei,
  CSVs aus Excel, Raven-Selection-Tables, versteckte Ordner, Beschriftung ohne Emoji-Schrift,
  Filter nach Recorder/Nacht/Zeitfenster, Fortschritt der Prüfung,
  Bandpass und Begrenzer.
- `tests/test_gui.py` – das Hauptfenster mit den Beispiel-CSVs und
  `testdata/`: WAV-Suche, Spektrogramm, Abspiellinie, Prüfung per Taste,
  PNG-Export, Datensatz-Export samt Prüfdatei, BTO-Import, Diagramm,
  ⚠-Markierung und Filter, Wahl der Artenliste, Artenübersicht,
  Sammelbewertung, Rückgängig und Wiederherstellen, mehrere CSVs,
  Standortdialog mit Karte (Kacheln ohne Internet nachgebildet) und Sonne
  in Tabelle, Diagramm und Export, Filterzeile, Fortschrittsanzeige und
  Abhör-Einstellungen.
- `tests/test_platform.py` – Wiedergabe-Datenstrom (Umtasten, Kanäle,
  24 Bit), gleichmäßige Abspielposition, Fehlermeldung ohne Audiogerät,
  Pfade von Windows, macOS und Linux, Hochpass ohne Zeitversatz, halbes
  Tempo, Verstärkung mit Begrenzung.
- `tests/test_large.py` – große Datensätze: die schnellen Berechnungen im
  Vergleich mit der einfachen Zeile-für-Zeile-Fassung (Filter, Sortierung,
  Prüfschlüssel, Recorder, Sonne), Auswahl beim Filtern, die schrittweise
  aktualisierte Artenübersicht im Vergleich mit `species_summary`
  (Zufallsdaten, Prüfungen, Sammelbewertung, korrigierte Arten, alle
  Optionen) und im offenen Fenster, verzögertes Speichern der Prüfdatei samt
  Fehlermeldung und eine Saison mit 50 000 Erkennungen (mit großzügigen
  Zeitgrenzen).

Der xeno-canto-Zugriff wird nicht getestet (dafür bräuchte es einen
API-Schlüssel und Internet).

Von Hand starten: auf GitHub unter *Actions → Tests → Run workflow*.

## Fertige Programme bauen

`.github/workflows/build.yml` baut mit PyInstaller ein Programm, das ohne
Python-Installation läuft: für Linux eine einzelne Datei, für Windows
`Gegenhoerer.exe`, für macOS `Gegenhoerer.app`. Jedes Programm wird
nach dem Bau einmal ohne Bildschirm gestartet.

- Von Hand: [*Actions → Build*](https://github.com/geb42/gegenhoerer/actions/workflows/build.yml) → *Run workflow*. Die drei Pakete liegen danach
  unten im Lauf unter *Artifacts*.
- Mit einem Versions-Tag entsteht statt der Artifacts ein
  [GitHub-Release](https://github.com/geb42/gegenhoerer/releases) mit den drei
  Paketen:

  ```bash
  git tag v1.0
  git push origin v1.0
  ```

Die Programme sind nicht signiert. Windows zeigt beim ersten Start einen
SmartScreen-Hinweis (*Weitere Informationen → Trotzdem ausführen*), macOS
öffnet die App erst nach Freigabe unter *Datenschutz & Sicherheit* (siehe
[Fertige Programme](#fertige-programme)). Die macOS-App ist für Macs
mit Apple-Chip gebaut.

Das Linux-Paket ist größer als die anderen. Unter Windows und macOS gehören
viele Bibliotheken zum System, unter Linux packt PyInstaller sie selbst mit
ein: X11-, D-Bus- und GStreamer-Bibliotheken, die Unicode-Tabellen von Qt
(ICU, rund 30 MB) und libpython mit Debug-Symbolen. Außerdem nutzt numpy
auf dem Mac die eingebaute Rechenbibliothek von Apple, unter Linux und
Windows bringt es OpenBLAS (rund 25 MB) selbst mit.

## Lizenz

Copyright © 2026 Gregor Baumert

- **Programmcode** (alles außer den unten genannten Daten): [GNU General
  Public License, Version 3 oder neuer](LICENSE) (GPL-3.0-or-later). Der
  Gegenhörer darf frei genutzt, verändert und weitergegeben werden; wer eine
  veränderte Fassung weitergibt, muss sie ebenfalls unter der GPL mit
  Quellcode weitergeben. Die GPL passt zu PyQt5, das ebenfalls unter der GPL
  steht und in den fertigen Programmen mitgeliefert wird.
- **Beispiel- und Testdaten** (`examples/`, `demo/`, die WAV-Dateien in `testdata/`,
  die Diagramme in `docs/`): [CC0 1.0](LICENSE-CC0.txt), also ohne
  Einschränkungen nutzbar, auch ohne Namensnennung.

Referenzrufe von xeno-canto gehören nicht zum Gegenhörer; für sie gilt die
Lizenz der jeweiligen Aufnahme (siehe [Lizenzen](#lizenzen) beim Referenzruf).

## Über mich

Ich bin Gregor Baumert. Seit 2018 habe ich meine Leidenschaft für die Natur
zum Beruf gemacht: als Bildungsreferent in der Umweltbildung und seit 2025
auch als Gutachter im Artenschutz, mit Kartierungen (z. B. Vögel und
Fledermäuse), Gutachten und Nisthilfen-Konzepten. Dazu kommen Führungen,
Workshops und Seminare. Ehrenamtlich engagiere ich mich als Biberberater und
bei der NAJU Bayern. Aktuelle Angebote stehen auf
[gbaumert.de](https://gbaumert.de).

Im Programm steht das auch unten rechts unter „Über …“.

## Kontakt

Gregor Baumert · [gbaumert.de](https://gbaumert.de) ·
[servus@gbaumert.de](mailto:servus@gbaumert.de)
