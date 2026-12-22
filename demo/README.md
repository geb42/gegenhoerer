# Demo-Projekt

Eine kleine Auswahl für Demo und Schulung: 67 Erkennungen von 36 Arten und
Klassen in 46 kurzen Ausschnitten (meist 9 s, 48 kHz), aufgenommen von zwei
Recordern in vier Nächten Ende Februar / Anfang März. Gut zu hörende
Allerweltsarten stehen neben schwierigen Fällen, besonderen Rufen, Lärm und
Fehlbestimmungen.

Öffnen: im Gegenhörer **„CSV öffnen …“** → `Demo BirdNET_CombinedTable.csv`.
Die Ausschnitte liegen in `DEMO1/` und `DEMO2/` daneben und werden von selbst
gefunden.

Der Aufnahmeort ist nicht bekannt: Die CSV enthält nur relative Pfade, die
Recorder heißen DEMO1 und DEMO2, eine Standortdatei gibt es nicht. Spalten
zur Sonne bleiben deshalb leer, bis unter „Standort …“ ein Ort gewählt ist.

## Was drin ist

| Gruppe | Erkennungen | Arten und Klassen |
|--------|------------:|-------------------|
| Gut zu hören: häufige Arten | 10 | Amsel, Rotkehlchen, Kohlmeise, Blaumeise, Haussperling, Singdrossel, Zaunkönig, Buchfink, Stieglitz, Rabenkrähe |
| Schwierig: im Rauschen | 8 | Amsel (2), Kohlmeise, Singdrossel, Rotkehlchen, Ringeltaube, Rabenkrähe, Waldkauz |
| Schwierig: schwache Erkennungen | 4 | Waldkauz, Schleiereule, Rotkehlchen, Blaumeise |
| Besondere Rufe: Eulen | 6 | Waldkauz (2), Schleiereule, Uhu, Waldohreule, Steinkauz |
| Besondere Rufe: Nachtzug und Wasservögel | 6 | Waldschnepfe, Kranich, Brachvogel, Blässhuhn, Krickente, Rotdrossel |
| Lärm | 5 | Motor, Siren, Hund, Wolf, Feuerwerk |
| Zur falschen Jahreszeit | 3 | Tüpfelsumpfhuhn, Mauersegler, Pirol |
| Arten anderer Erdteile | 5 | Virginiauhu, Boobookkauz, Braunhals-Nachtschwalbe, Japankohlmeise, Truthuhn |
| Mitgemeldet | 20 | der Lärm zu den Rufen im Rauschen (Motor), dazu z. B. Uhu und Virginiauhu, Wolf und Siren, Japankohlmeise und Kohlmeise für denselben Ruf |

So ist ausgewählt:

- **Gut zu hören:** je Art die Erkennung mit der höchsten Confidence.
- **Im Rauschen:** Erkennungen, bei denen BirdNET im selben oder im direkt
  angrenzenden Abschnitt Motor, Sirene, Elektrowerkzeug oder Feuerwerk
  meldet. Der Lärm steht als eigene Zeile daneben.
- **Schwache Erkennungen:** je Art die Erkennung mit der niedrigsten
  Confidence (um 0,30).
- **Mitgemeldet:** alles, was BirdNET im selben Abschnitt außerdem gemeldet
  hat.

Die Gruppen sind eine Vorauswahl nach den BirdNET-Ergebnissen, keine Prüfung:
Ob der Waldkauz wirklich einer ist und wie stark das Rauschen stört, zeigt
erst das Gegenhören.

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

Die Auswahl steht oben in `erzeuge_demo.py` (`SELECTION`: je Gruppe Art → Anzahl) und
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
