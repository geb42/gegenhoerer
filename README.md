<img src="icon/gegenhoerer.png" alt="Programmsymbol: Vogel mit Kopfhörer" width="128" align="right">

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
  (kostenloser [API-Schlüssel](#6-anhören) nötig).
- **Plausibilität:** Arten, die nicht auf der Artenliste stehen, sind mit ⚠
  markiert.
- **Filter** nach Art, Prüfstatus, Confidence, Recorder, Nacht und Uhrzeit,
  mit Standort auch nach Sonnenauf- und -untergang.
- **Artenübersicht und Diagramme** für Berichte.
- **Export** als Datensatz, als kurze Ausschnitte oder als xeno-canto-Batch.

Alle Einzelheiten stehen im **[Handbuch](docs/HANDBUCH.md)**.

## Installation

Fertige Programme gibt es unter
**[Releases](https://github.com/geb42/gegenhoerer/releases)**, Python ist dafür
nicht nötig. Sie sind nicht signiert, deshalb warnen Windows und macOS beim
ersten Start. Danach startet das Programm ganz normal.

### Windows

1. `Gegenhoerer-windows.zip` laden und entpacken (Rechtsklick → *Alle
   extrahieren …*).
2. `Gegenhoerer.exe` doppelklicken.
3. Erscheint „Der Computer wurde durch Windows geschützt“: auf *Weitere
   Informationen* klicken, dann auf *Trotzdem ausführen*.

### macOS

Das Paket läuft auf Macs mit Apple-Chip (ab M1). Auf Intel-Macs den Gegenhörer
[aus dem Quellcode](#aus-dem-quellcode) starten.

1. `Gegenhoerer-macos.zip` laden, per Doppelklick entpacken und
   `Gegenhoerer.app` in den Ordner *Programme* ziehen.
2. Die App doppelklicken. macOS meldet, dass sie nicht überprüft werden
   konnte: auf *Fertig* klicken, nicht auf *In den Papierkorb legen*.
3. *Systemeinstellungen → Datenschutz & Sicherheit* öffnen, nach unten
   scrollen und beim Hinweis auf den Gegenhörer auf *Dennoch öffnen* klicken.
4. Bestätigen und mit Passwort oder Touch ID freigeben.

*Dennoch öffnen* erscheint erst nach dem Startversuch und nur etwa eine Stunde
lang. Fehlt der Knopf, die App noch einmal doppelklicken.

Meldet macOS die App als „beschädigt“, hilft dieser Befehl im Terminal. Er
entfernt die Download-Markierung, nur bei dieser App:

```bash
xattr -dr com.apple.quarantine /Applications/Gegenhoerer.app
```

### Linux

Ab Ubuntu 22.04 oder vergleichbar (glibc 2.35): `Gegenhoerer-linux.tar.gz`
auspacken und `./Gegenhoerer` starten. Für den Ton:

```bash
sudo apt install libpulse-mainloop-glib0
```

### Aus dem Quellcode

Mit Python, im Ordner des Repositorys:

```bash
pip install -r requirements.txt
```

```bash
python gegenhoerer.py
```

## Schritt für Schritt

Der Gegenhörer braucht zwei Dinge:

- die **Ergebnisdatei**, also die CSV-Datei, die BirdNET nach der Analyse
  schreibt. Darin steht je Erkennung eine Zeile mit Art, Confidence,
  Zeitpunkt und Name der Aufnahme, aber kein Ton.
- die **Aufnahmen** (WAV-Dateien), aus denen sie entstanden ist.

**Erst einmal ausprobieren?** In [`demo/`](demo/README.md) liegt beides
bereit: das Repository über *Code → Download ZIP* laden, entpacken, in
Schritt 2 `demo/Demo BirdNET_CombinedTable.csv` öffnen und bei Schritt 5
weitermachen.

### 1. Aufnahmen mit BirdNET auswerten

Der Gegenhörer erkennt selbst keine Arten, das macht vorher BirdNET-Analyzer.
Dort als Ausgabeformat **CSV** wählen und die Ergebnisse zu einer Tabelle
zusammenfassen lassen. Die passende Datei heißt dann
`BirdNET_CombinedTable.csv` und enthält alle Aufnahmen des Ordners.

Ebenfalls lesbar sind die Raven-Selection-Table von BirdNET
(`BirdNET_SelectionTable.txt`) und der CSV-Export der BTO Acoustic Pipeline.
`BirdNET_analysis_params.csv` enthält nur die Einstellungen der Analyse und
ist nicht die richtige Datei.

### 2. CSV-Datei öffnen

Oben links auf **„CSV öffnen …“** klicken und die Ergebnisdatei wählen. Jede
Erkennung erscheint als Zeile in der Tabelle. Bei mehreren Recordern lassen
sich mehrere Dateien zugleich wählen oder später mit **„+ CSV …“** ergänzen.

### 3. Aufnahmen zuordnen

Liegen die WAV-Dateien noch dort, wo BirdNET sie ausgewertet hat, oder im
Ordner der CSV-Datei, findet der Gegenhörer sie selbst. Sonst fragt er nach
dem Ordner, z. B. auf einer externen Festplatte. Es genügt der oberste
Ordner, Unterordner werden mit durchsucht. Später ändern lässt er sich über
**„WAV-Ordner …“**.

### 4. Standort und Artenliste einstellen (optional)

- **„📍 Standort …“**: Koordinaten eintippen oder in die Karte klicken. Die
  Tabelle zeigt dann, wie lange vor oder nach Sonnenauf- oder -untergang
  gerufen wurde.
- **„Artenliste …“**: Arten, die nicht auf der Liste stehen, bekommen ein ⚠.
  Voreingestellt ist eine Liste für Europa. Genauer ist eine
  [eigene Liste für Ort und Jahreszeit](docs/HANDBUCH.md#eigene-artenliste-erzeugen).

### 5. Auswählen, was geprüft wird

Ohne Filter zeigt die Tabelle alles. Bei vielen Erkennungen helfen die
Filter über der Tabelle:

- **„🏆 je Art“** auf „beste 3“: nur die drei Erkennungen mit der höchsten
  Confidence je Art. So ist schnell klar, welche Arten sicher dabei sind.
- **„Common name“**: nur eine Art, z. B. `Waldkauz`.
- **„⚠ nur unplausible“**: Arten, die nicht auf der Artenliste stehen, meist
  Fehlbestimmungen.
- **„Prüfung“** auf „Ungeprüft“: nur, was noch offen ist.

### 6. Anhören

Ein Klick auf eine Zeile spielt sie ab, die **Leertaste** stoppt und startet
die Wiedergabe. Unter der Tabelle zeigt das Spektrogramm den Ruf; die
erkannte Stelle liegt zwischen den gestrichelten Linien. Wenn es schwierig wird:

- **Leiser Ruf:** „Verstärkung“ erhöhen.
- **Wind oder Verkehr:** „Filter“ einschalten.
- **Schnelle Strophe:** „Tempo“ auf ½× stellen.
- **Unbekannter Ruf:** „Referenzruf von xeno-canto“ einschalten und mit **R**
  abspielen. Dafür braucht es einmalig einen kostenlosen API-Schlüssel.

**So bekommt man den API-Schlüssel für xeno-canto:**

1. Auf [xeno-canto.org](https://xeno-canto.org) ein kostenloses Konto anlegen
   und die E-Mail-Adresse über den Link in der Mail bestätigen.
2. Anmelden und die Kontoseite
   [xeno-canto.org/account](https://xeno-canto.org/account) öffnen. Dort steht
   der API-Schlüssel („API key“); kopieren.
3. Im Gegenhörer **„Referenzruf von xeno-canto“** einschalten. Beim ersten
   Mal fragt er nach dem Schlüssel: einfügen und bestätigen. Später ändern
   lässt er sich über **„🔑“**.

Der Schlüssel ist persönlich, also nicht weitergeben. Ohne ihn funktioniert
alles außer den Referenzrufen und der Artnamen-Prüfung beim
xeno-canto-Export.

### 7. Bewerten

Ist die Art zu hören, die in der Zeile steht?

- **S**: ja, bestätigt
- **D**: unsicher
- **F**: nein, falsch

Danach springt der Gegenhörer zur nächsten Erkennung und spielt sie ab.
Meist reicht also eine Taste je Erkennung. Vertippt? **Strg+Z** (Mac: **⌘Z**)
nimmt die letzte Bewertung zurück.

Ist eine andere Art zu hören, sie per Doppelklick in die Spalte
**„Korrigierte Art“** eintragen. In **„Notiz“** ist Platz für Bemerkungen.

Gespeichert wird automatisch in einer zweiten Datei neben der CSV, z. B.
`BirdNET_CombinedTable.pruefung.csv`. Die Datei von BirdNET bleibt
unverändert. Zum Weiterarbeiten wieder die ursprüngliche CSV öffnen, die
Bewertungen sind dann da. Beide Dateien sollten im selben Ordner bleiben.

### 8. Ergebnisse weiterverwenden

- **„📋 Artenübersicht“**: eine Zeile je Art für den Bericht, zum Kopieren in
  Word oder Excel.
- **„📊 Diagramm“**: Rufzeiten und Nachweise als Bild (PNG).
- **„📁 Exportieren …“**: Aufnahmen ausgewählter Arten oder kurze Ausschnitte
  davon in einen neuen Ordner kopieren.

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
