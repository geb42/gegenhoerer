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
- Rechtsklick → **„Als PNG speichern …“** exportiert das Bild mit 300 dpi
  (ohne Abspiellinie), z. B. für Gutachten.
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
