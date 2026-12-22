# Demo-Projekt

Eine kleine, bunte Auswahl zum Ausprobieren des Gegenhörers: 99 Erkennungen
von 62 Arten und Klassen in 87 kurzen Ausschnitten (je etwa 9 s, 48 kHz),
aufgenommen von zwei Recordern in vier Nächten Ende Februar / Anfang März.

Öffnen: im Gegenhörer **„CSV öffnen …“** → `Demo BirdNET_CombinedTable.csv`.
Die Ausschnitte liegen in `DEMO1/` und `DEMO2/` daneben und werden von selbst
gefunden.

Der Aufnahmeort ist nicht bekannt: Die CSV enthält nur relative Pfade, die
Recorder heißen DEMO1 und DEMO2, eine Standortdatei gibt es nicht. Spalten
zur Sonne bleiben deshalb leer, bis unter „Standort …“ ein Ort gewählt ist.

## Was drin ist

| Gruppe | Erkennungen | Arten und Klassen |
|--------|------------:|-------------------|
| Besondere Rufe: Eulen | 12 | Waldkauz, Schleiereule, Uhu, Waldohreule, Steinkauz, Raufußkauz |
| Besondere Rufe: Nachtzug und Wasservögel | 17 | Waldschnepfe, Kranich, Brachvogel, Goldregenpfeifer, Blässhuhn, Teichhuhn, Wasserralle, Krickente, Graugans, Graureiher, Rohrdommel, Rotdrossel |
| Häufige Arten | 24 | Amsel, Rotkehlchen, Kohlmeise, Blaumeise, Haussperling, Singdrossel, Rabenkrähe, Zaunkönig, Buchfink, Stieglitz, Wacholderdrossel, Kolkrabe, Buntspecht, Grünspecht, Schwarzspecht |
| Lärm | 11 | Motor, Siren, Hund, Wolf, Feuerwerk, Power tools |
| Zur falschen Jahreszeit | 8 | Tüpfelsumpfhuhn, Zwergohreule, Mauersegler, Pirol, Nachtschwalbe, Grauschnäpper, Zwergdommel |
| Arten anderer Erdteile | 15 | Virginiauhu, Boobookkauz, Westkreischeule, Braunhals-Nachtschwalbe, Graukehltinamu, Schwarzflügeltrupial, Tasmanerddrossel, Weißbrusttapaculo, Japankohlmeise, Carolinameise, Schlankschnabelhäher, Truthuhn, Helmhornvogel, Pacific Chorus Frog |
| Im selben Abschnitt mitgemeldet | 12 | z. B. Uhu und Virginiauhu, Wolf und Siren, Japankohlmeise und Kohlmeise für denselben Ruf |

Je Art ist die sicherste Erkennung dabei, bei mehreren Erkennungen auch
schwächere bis herab zu einer Confidence von etwa 0,3. Die Gruppen sind eine
Vorauswahl nach den BirdNET-Ergebnissen, keine Prüfung: Ob der Waldkauz
wirklich einer ist, zeigt erst das Gegenhören.

Zum Ausprobieren:

- **„⚠ nur unplausible“** zeigt mit der eingebauten Artenliste die Arten
  anderer Erdteile.
- Mit `../examples/Artenliste_KW09.txt` unter **„Artenliste …“** (Raum
  München, Kalenderwoche 9) fallen auch die Arten zur falschen Jahreszeit auf.
- **„Diagramm“** zeigt die Rufzeiten über die vier Nächte. Wann die Recorder
  aufgenommen haben, steht in `BirdNET_SelectionTable.list.txt`.

## Dateien

- `Demo BirdNET_CombinedTable.csv` – die Erkennungen (diese Datei öffnen)
- `BirdNET_SelectionTable.list.txt` – alle ausgewerteten Aufnahmen (für die
  Aufnahmezeiten im Diagramm)
- `BirdNET_analysis_params.csv` – Analyseparameter von BirdNET
- `DEMO1/`, `DEMO2/` – die Ausschnitte, je Recorder und Tag
- `erzeuge_demo.py` – erzeugt alles neu

## Neu erzeugen

Die Auswahl steht oben in `erzeuge_demo.py` (`SELECTION`: Art → Anzahl) und
wird aus `examples/Card 1` und `Card 2` getroffen. Aufruf aus dem Hauptordner:

```bash
python demo/erzeuge_demo.py --aufnahmen /Pfad/zu/den/Originalaufnahmen
```

Der Ordner wird samt Unterordnern nach den Original-WAVs durchsucht. Aus
jeder wird der Abschnitt der Erkennung mit 3 s davor und danach geschnitten,
auf 48 kHz heruntergerechnet und unter neuem Namen gespeichert
(`DEMO1_<Datum>_<Uhrzeit>.WAV`, die Uhrzeit ist der Beginn des Ausschnitts).
Gerätekennung, Batteriespannung und Temperatur stehen nicht mehr im
WAV-Kommentar, nur Uhrzeit und Zeitzone.

Ohne `--aufnahmen` und für Aufnahmen, die nicht gefunden werden, entstehen
künstliche Ausschnitte wie in `testdata/` (Rauschen mit Pfeif-, Huh- und
Brummtönen); im WAV-Kommentar steht dann „kuenstlich erzeugt“.
`--nur-tabellen` schreibt nur CSV und Dateiliste.

Erkennungen der Klasse „Mensch Stimme“ und Ausschnitte, die eine solche
berühren, sind ausgeschlossen. **Vor dem Veröffentlichen trotzdem jeden
echten Ausschnitt anhören** – Stimmen oder andere Hinweise auf den Ort
gehören nicht in die Demo.

Die Daten stehen wie die übrigen Beispieldaten unter CC0 1.0.
