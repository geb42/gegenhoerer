# Demo-Projekt

Eine kleine Auswahl für Demo und Schulung: 85 Erkennungen von 38 Arten und
Klassen in 48 kurzen Ausschnitten (meist 9 s, 48 kHz), aufgenommen von zwei
Recordern in vier Nächten Ende Februar / Anfang März. Gut zu hörende
Allerweltsarten stehen neben schwierigen Fällen, besonderen Rufen, Lärm und
Fehlbestimmungen. Eine Musterlösung liegt bei.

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
| Besondere Rufe: Nachtüberflug | 18 | Blässhuhn um 02:57 Uhr, gleichzeitig auf beiden Recordern (je etwa 45 s), Graugans um 01:10 Uhr |
| Besondere Rufe: Nachtzug und Wasservögel | 5 | Waldschnepfe, Kranich, Brachvogel, Krickente, Rotdrossel |
| Lärm | 5 | Motor, Siren, Hund, Wolf, Feuerwerk |
| Zur falschen Jahreszeit | 3 | Tüpfelsumpfhuhn, Mauersegler, Pirol |
| Arten anderer Erdteile | 5 | Virginiauhu, Boobookkauz, Braunhals-Nachtschwalbe, Japankohlmeise, Truthuhn |
| Mitgemeldet | 21 | der Lärm zu den Rufen im Rauschen (Motor), dazu z. B. Uhu und Virginiauhu, Wolf und Siren, Japankohlmeise und Kohlmeise für denselben Ruf |

So ist ausgewählt:

- **Gut zu hören:** je Art die Erkennung mit der höchsten Confidence.
- **Im Rauschen:** Erkennungen, bei denen BirdNET im selben oder im direkt
  angrenzenden Abschnitt Motor, Sirene, Elektrowerkzeug oder Feuerwerk
  meldet. Der Lärm steht als eigene Zeile daneben.
- **Nachtüberflug:** alle Erkennungen der Art in einer Aufnahme als ein
  durchgehender Ausschnitt, so ist der ganze Vorbeiflug zu hören.
- **Schwache Erkennungen:** je Art die Erkennung mit der niedrigsten
  Confidence (um 0,30).
- **Mitgemeldet:** alles, was BirdNET im selben Abschnitt außerdem gemeldet
  hat.

Die Gruppen sind eine Vorauswahl nach den BirdNET-Ergebnissen, keine Prüfung:
Ob der Waldkauz wirklich einer ist und wie stark das Rauschen stört, zeigt
erst das Gegenhören.

## Musterlösung

Die Demo-CSV ist zum Teil schon geprüft (45 von 85 Erkennungen, jeder zweite
Ausschnitt: 28 bestätigt, 14 falsch, 3 unsicher). So sind Fortschritt, Filter
nach Prüfung und Diagramme gleich zu sehen, und der Rest bleibt zum Üben.

`Demo Musterloesung.csv` enthält dieselben Erkennungen, daneben liegt die
vollständige Prüfung (`Demo Musterloesung.pruefung.csv`). Erst selbst die
offenen Erkennungen der Demo-CSV durchhören, dann die Musterlösung öffnen und
vergleichen; mit **„+ CSV …“** stehen beide nebeneinander in einer Tabelle.

Bewertet sind alle 85 Erkennungen: 52 bestätigt, 27 falsch, 6 unsicher. Zu
den falschen steht in „Korrigierte Art“, was tatsächlich zu hören ist.
Einiges daraus:

- Die Nachtüberflüge sind echt: Das Blässhuhn ist auf beiden Recordern in
  allen 15 Abschnitten bestätigt, die Graugans in allen drei.

- Eine hohe Confidence schützt nicht: Der Waldkauz mit 0,99 ist ein Motor,
  der Uhu mit 0,85 eine Hupe, die Krickente mit 0,97 eine Amsel.
- Umgekehrt stimmen schwache Erkennungen: Rotkehlchen und Blaumeise mit
  0,30 sind bestätigt.
- Von den Eulen bleibt nur die Schleiereule (0,9988), dazu ein sehr leiser,
  unsicherer Ruf.
- Die Arten anderer Erdteile sind alle falsch; hinter der Japankohlmeise
  steckt die Kohlmeise, hinter dem Truthuhn ein Lachen.

Zum Ausprobieren:

- **„⚠ nur unplausible“** zeigt mit der eingebauten Artenliste die Arten
  anderer Erdteile.
- Mit `../examples/Artenliste_KW09.txt` unter **„Artenliste …“** (Raum
  München, Kalenderwoche 9) fallen auch die Arten zur falschen Jahreszeit auf.
- **„Diagramm“** zeigt die Rufzeiten über die vier Nächte. Wann die Recorder
  aufgenommen haben, steht in `BirdNET_SelectionTable.list.txt`.

## Dateien

- `Demo BirdNET_CombinedTable.csv` – die Erkennungen (diese Datei öffnen),
  mit `Demo BirdNET_CombinedTable.pruefung.csv` zum Teil geprüft
- `Demo Musterloesung.csv`, `Demo Musterloesung.pruefung.csv` – dieselben
  Erkennungen mit der Musterlösung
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
`--nur-tabellen` schreibt nur die CSVs und die Dateiliste.

Die Musterlösung (`Demo Musterloesung.pruefung.csv`) wird nicht erzeugt,
sondern von Hand gepflegt: `Demo Musterloesung.csv` im Gegenhörer öffnen und
bewerten. Ändert sich die Auswahl oder der Zuschnitt, bleiben die
Bewertungen bei ihren Erkennungen (gleicher Recorder, gleiche Uhrzeit,
gleiche Art); neue Erkennungen sind unbewertet. Die Prüfdatei der Demo-CSV
entsteht bei jedem Lauf neu aus der Musterlösung; wer in der Demo-CSV
weitergeprüft hat, verliert das dabei.

Erkennungen der Klasse „Mensch Stimme“ und Ausschnitte, die eine solche
berühren, sind ausgeschlossen. **Vor dem Veröffentlichen trotzdem jeden
echten Ausschnitt anhören** – Stimmen oder andere Hinweise auf den Ort
gehören nicht in die Demo.

Die Daten stehen wie die übrigen Beispieldaten unter CC0 1.0.
