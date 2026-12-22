# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Erzeugt das Demo-Projekt in demo/.

Aus den Beispieldaten (examples/Card 1 und Card 2) wird eine kleine, bunte
Auswahl an Erkennungen getroffen: besondere Rufe (Eulen, Nachtzug), häufige
Arten, Lärm, Arten zur falschen Jahreszeit und Arten anderer Erdteile. Zu
jeder Erkennung gehört ein kurzer Ausschnitt der Aufnahme.

Das Demo-Projekt verrät keinen Ort: Die CSV enthält nur relative Pfade, die
Recorder heißen DEMO1 und DEMO2, die Gerätekennung steht weder im Dateinamen
noch im WAV-Kommentar, eine Standortdatei gibt es nicht. Erkennungen der
Klasse „Mensch Stimme“ und Ausschnitte, die eine solche berühren, bleiben
draußen.

Aufruf aus dem Hauptordner:

    python demo/erzeuge_demo.py --aufnahmen /Pfad/zu/den/Originalaufnahmen

Der Ordner wird samt Unterordnern nach den Original-WAVs durchsucht
(…/MOTTE1/20260227/24E1440163FA459B_20260227_190100.WAV). Ohne --aufnahmen
oder für fehlende Dateien entstehen künstliche Ausschnitte wie in testdata/.

Vor dem Veröffentlichen jeden echten Ausschnitt anhören: Stimmen oder
andere Hinweise auf den Ort gehören nicht in die Demo.
"""

import argparse
import os
import shutil
import sys
from datetime import timedelta

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [REPO, os.path.join(REPO, "testdata")]

import erzeuge_testdaten as testdaten                                    # noqa: E402
from gegenhoerer.csv_import import audiomoth_timezone, extract_audiomoth_datetime  # noqa: E402
from gegenhoerer.wav_files import build_wav_index, find_in_wav_index     # noqa: E402

DEMO = os.path.join(REPO, "demo")
CSV_NAME = "Demo BirdNET_CombinedTable.csv"
LIST_NAME = "BirdNET_SelectionTable.list.txt"
PARAMS_NAME = "BirdNET_analysis_params.csv"

# Sekunden vor und nach der Erkennung, die der Ausschnitt mitnimmt
PADDING = 3
# Abtastrate der Ausschnitte (BirdNET wertet mit 48 kHz aus); Originale mit
# einem Vielfachen davon werden heruntergerechnet, andere bleiben, wie sie sind
RATE = 48000

# Nie in der Demo, auch nicht am Rand eines Ausschnitts
EXCLUDED = ("Human vocal",)

# Auswahl: wissenschaftlicher Name (wie in der CSV) -> Anzahl Erkennungen.
# Je Art die sicherste Erkennung, bei mehreren dazu schwächere (siehe pick).
SELECTION = {
    "Besondere Rufe: Eulen": {
        "Strix aluco": 4, "Tyto alba": 3, "Bubo bubo": 2, "Asio otus": 1,
        "Athene noctua": 1, "Aegolius funereus": 1,
    },
    "Besondere Rufe: Nachtzug und Wasservögel": {
        "Scolopax rusticola": 2, "Grus grus": 2, "Numenius arquata": 2,
        "Pluvialis apricaria": 1, "Fulica atra": 2, "Gallinula chloropus": 1,
        "Rallus aquaticus": 1, "Anas crecca": 1, "Anser anser": 1,
        "Ardea cinerea": 1, "Botaurus stellaris": 1, "Turdus iliacus": 2,
    },
    "Häufige Arten": {
        "Turdus merula": 3, "Erithacus rubecula": 3, "Parus major": 2,
        "Cyanistes caeruleus": 2, "Passer domesticus": 2, "Turdus philomelos": 2,
        "Corvus corone": 2, "Troglodytes troglodytes": 1, "Fringilla coelebs": 1,
        "Carduelis carduelis": 1, "Turdus pilaris": 1, "Corvus corax": 1,
        "Dendrocopos major": 1, "Picus viridis": 1, "Dryocopus martius": 1,
    },
    "Lärm": {
        "Engine": 3, "Siren": 2, "Dog": 2, "Canis lupus": 2,
        "Fireworks": 1, "Power tools": 1,
    },
    "Zur falschen Jahreszeit": {
        "Porzana porzana": 2, "Otus scops": 1, "Apus apus": 1,
        "Oriolus oriolus": 1, "Caprimulgus europaeus": 1,
        "Muscicapa striata": 1, "Ixobrychus minutus": 1,
    },
    "Arten anderer Erdteile": {
        "Bubo virginianus": 2, "Ninox boobook": 1, "Megascops kennicottii": 1,
        "Antrostomus ridgwayi": 1, "Crypturellus boucardi": 1,
        "Icterus chrysater": 1, "Zoothera lunulata": 1,
        "Eleoscytalopus indigoticus": 1, "Parus minor": 1,
        "Poecile carolinensis": 1, "Gymnorhinus cyanocephalus": 1,
        "Meleagris gallopavo": 1, "Rhyticeros cassidix": 1, "Hyliola regilla": 1,
    },
}


ALSO_REPORTED = "Im selben Abschnitt mitgemeldet"


def window(row):
    """Ausschnitt um eine Erkennung: (Beginn, Ende) in Sekunden der Datei."""

    return max(0, int(row["Start (s)"]) - PADDING), int(np.ceil(row["End (s)"])) + PADDING


def pick(candidates, count):
    """
    count Erkennungen einer Art: die sicherste, dazu in gleichen Schritten
    schwächere bis ins untere Viertel – so kommen auch Zweifelsfälle vor.
    """

    ranked = candidates.sort_values(
        ["Confidence", "key", "Start (s)"], ascending=[False, True, True]
    )
    positions = np.linspace(0, (len(ranked) - 1) * 0.75, count).round().astype(int)

    return ranked.iloc[sorted(set(positions))]


def select(det):
    """Die Erkennungen der Demo, mit Spalte "Gruppe"."""

    # Ausschnitte, die eine ausgeschlossene Klasse berühren, kommen nicht in Frage
    blocked = {}
    for _, row in det[det["Scientific name"].isin(EXCLUDED)].iterrows():
        blocked.setdefault(row["key"], []).append((row["Start (s)"], row["End (s)"]))

    def usable(row):
        first, last = window(row)
        return all(end <= first or start >= last for start, end in blocked.get(row["key"], ()))

    chosen = []

    for group, species in SELECTION.items():
        for name, count in species.items():
            candidates = det[det["Scientific name"] == name]
            candidates = candidates[candidates.apply(usable, axis=1)]
            if len(candidates) < count:
                sys.exit(f"{name}: nur {len(candidates)} Erkennungen, {count} verlangt")
            chosen.append(pick(candidates, count).assign(Gruppe=group))

    chosen = pd.concat(chosen)

    # Was BirdNET im selben Abschnitt außerdem gemeldet hat, gehört dazu
    # (z. B. Uhu und Virginiauhu für denselben Ruf)
    segments = ["key", "Start (s)"]
    together = det.set_index(segments).index.isin(chosen.set_index(segments).index)
    same = det[together & ~det.index.isin(chosen.index)].assign(Gruppe=ALSO_REPORTED)

    return pd.concat([chosen, same])


def assign_clips(chosen):
    """
    Ausschnitte festlegen: Erkennungen derselben Datei, deren Ausschnitte sich
    berühren, teilen sich einen. Ergänzt "clip_start", "clip_end" (Sekunden in
    der Originaldatei) und "File" (relativer Pfad des Ausschnitts).
    """

    chosen = chosen.sort_values(["key", "Start (s)"]).copy()
    starts, ends = [], []

    for _, rows in chosen.groupby("key", sort=False):
        first = last = None
        members = 0
        for _, row in rows.iterrows():
            begin, end = window(row)
            if first is not None and begin <= last:
                last = max(last, end)
                members += 1
                continue
            starts += [first] * members
            ends += [last] * members
            first, last, members = begin, end, 1
        starts += [first] * members
        ends += [last] * members

    chosen["clip_start"], chosen["clip_end"] = starts, ends
    chosen["File"] = [
        demo_path(key, start) for key, start in zip(chosen["key"], chosen["clip_start"])
    ]

    return chosen


def demo_path(key, offset=0):
    """
    "MOTTE1/20260227/<Gerät>_20260227_190100.WAV", 24 s
    -> "DEMO1/20260227/DEMO1_20260227_190124.WAV"
    """

    recorder = "DEMO" + key.split("/")[0][-1]
    begin = extract_audiomoth_datetime(key) + timedelta(seconds=int(offset))

    return f"{recorder}/{begin:%Y%m%d}/{recorder}_{begin:%Y%m%d_%H%M%S}.WAV"


def decimate(samples, factor):
    """Abtastrate durch factor teilen (Tiefpass mit gefenstertem sinc davor)."""

    taps = 64 * factor + 1
    position = np.arange(taps) - taps // 2
    kernel = np.sinc(position / factor) * np.hamming(taps)
    filtered = np.convolve(samples.astype(float), kernel / kernel.sum(), mode="same")

    return np.clip(np.round(filtered[::factor]), -32768, 32767).astype("<i2")


def cut_original(source, start, end):
    """Ausschnitt einer Originalaufnahme: (16-Bit-Samples, Abtastrate, Zeitzone)."""

    import soundfile

    with soundfile.SoundFile(source) as audio:
        rate = audio.samplerate
        audio.seek(min(int(start * rate), audio.frames))
        samples = audio.read(int((end - start) * rate), dtype="int16", always_2d=True)[:, 0]

    if rate > RATE and rate % RATE == 0:
        samples, rate = decimate(samples, rate // RATE), RATE

    return samples, rate, audiomoth_timezone(source)


def write_clips(chosen, det, originals):
    """WAV-Ausschnitte schreiben. Rückgabe: Anzahl (echt, künstlich)."""

    index = build_wav_index(originals) if originals else {}
    real = artificial = 0

    for (key, start, end, target), rows in chosen.groupby(
        ["key", "clip_start", "clip_end", "File"], sort=False
    ):
        path = os.path.join(DEMO, *target.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        source = find_in_wav_index(key, index)

        if source:
            samples, rate, timezone = cut_original(source, start, end)
            comment = testdaten.audiomoth_comment(path, timezone, details="")
            real += 1
        else:
            # künstlich: nur die gewählten Erkennungen sind zu hören
            samples = testdaten.synthesize(key, rows, seconds=end - start, offset=start)
            rate = testdaten.RATE
            if rate % RATE == 0:
                samples, rate = decimate(samples, rate // RATE), RATE
            comment = testdaten.audiomoth_comment(path, details=" (kuenstlich erzeugt)")
            artificial += 1

        testdaten.write_audiomoth_wav(path, samples.tobytes(), rate, comment)

    return real, artificial


def write_tables(chosen, det):
    """CSV, Dateiliste und Analyseparameter in demo/ schreiben."""

    table = chosen.copy()
    for column in ("Start (s)", "End (s)"):
        table[column] = table[column] - table["clip_start"]
    table = table.sort_values(["File", "Start (s)", "Confidence"], ascending=[True, True, False])
    table[["Start (s)", "End (s)", "Scientific name", "Common name", "Confidence", "File"]].to_csv(
        os.path.join(DEMO, CSV_NAME), index=False, lineterminator="\n"
    )

    # Dateiliste: wann die Recorder aufgenommen haben (alle ausgewerteten
    # Dateien der Beispieldaten unter Demo-Namen) und die Ausschnitte selbst
    listed = set(table["File"])
    for card in ("Card 1", "Card 2"):
        with open(os.path.join(REPO, "examples", card, LIST_NAME), encoding="utf-8") as handle:
            for line in handle:
                parts = line.strip().replace("\\", "/").split("/")
                if len(parts) >= 3:
                    listed.add(demo_path("/".join(parts[-3:])))

    with open(os.path.join(DEMO, LIST_NAME), "w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(name + "\n" for name in sorted(listed))

    shutil.copyfile(
        os.path.join(REPO, "examples", "Card 1", PARAMS_NAME), os.path.join(DEMO, PARAMS_NAME)
    )

    return table


def build():
    """Auswahl mit Ausschnitten (ohne etwas zu schreiben). Rückgabe: (Auswahl, alle Erkennungen)."""

    os.chdir(REPO)
    det = testdaten.read_examples()

    return assign_clips(select(det)), det


def main():
    parser = argparse.ArgumentParser(description="Demo-Projekt in demo/ erzeugen.")
    parser.add_argument("--aufnahmen", metavar="ORDNER",
                        help="Ordner mit den Originalaufnahmen (wird samt Unterordnern durchsucht)")
    parser.add_argument("--nur-tabellen", action="store_true",
                        help="nur CSV und Dateiliste schreiben, keine WAV-Dateien")
    args = parser.parse_args()

    if args.aufnahmen and not os.path.isdir(args.aufnahmen):
        sys.exit(f"Ordner nicht gefunden: {args.aufnahmen}")

    chosen, det = build()
    table = write_tables(chosen, det)

    for group in [*SELECTION, ALSO_REPORTED]:
        rows = chosen[chosen["Gruppe"] == group]
        names = rows.groupby("Common name", sort=False).size()
        print(f"{group} ({len(rows)}): " + ", ".join(
            name if count == 1 else f"{name} ×{count}" for name, count in names.items()))

    print(f"\n{len(table)} Erkennungen, {table['Scientific name'].nunique()} Arten und Klassen, "
          f"{table['File'].nunique()} Ausschnitte -> demo/{CSV_NAME}")

    if args.nur_tabellen:
        return

    for recorder in sorted({name.split("/")[0] for name in table["File"]}):
        shutil.rmtree(os.path.join(DEMO, recorder), ignore_errors=True)

    real, artificial = write_clips(chosen, det, args.aufnahmen)
    print(f"{real} Ausschnitte aus Originalaufnahmen, {artificial} künstlich erzeugt")

    if real:
        print("Vor dem Veröffentlichen jeden Ausschnitt anhören (Stimmen, Hinweise auf den Ort).")


if __name__ == "__main__":
    main()
