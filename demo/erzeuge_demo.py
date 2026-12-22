# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Erzeugt das Demo-Projekt in demo/.

Aus den Beispieldaten (examples/Card 1 und Card 2) wird eine kleine Auswahl
an Erkennungen für Demo und Schulung getroffen: gut zu hörende häufige
Arten, schwierige Rufe (im Rauschen, schwache Erkennungen), besondere Rufe
(Eulen, Nachtzug), Lärm, Arten zur falschen Jahreszeit und Arten anderer
Erdteile. Zu jeder Erkennung gehört ein kurzer Ausschnitt der Aufnahme.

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
# Musterlösung: dieselben Erkennungen unter anderem Namen, daneben die
# Prüfung (von Hand gepflegt, siehe move_solution). Die Demo-CSV bekommt
# daraus nur einen Teil (siehe write_partial_review).
SOLUTION_NAME = "Demo Musterloesung.csv"
LIST_NAME = "BirdNET_SelectionTable.list.txt"
PARAMS_NAME = "BirdNET_analysis_params.csv"

# Sekunden vor und nach der Erkennung, die der Ausschnitt mitnimmt
PADDING = 3
# Abtastrate der Ausschnitte (BirdNET wertet mit 48 kHz aus); Originale mit
# einem Vielfachen davon werden heruntergerechnet, andere bleiben, wie sie sind
RATE = 48000

# Nie in der Demo, auch nicht am Rand eines Ausschnitts
EXCLUDED = ("Human vocal",)

# Lärmklassen von BirdNET: Ein Vogel, der gleichzeitig oder direkt daneben
# gemeldet wird, ruft im Rauschen
NOISE = ("Engine", "Siren", "Power tools", "Fireworks")

# Auswahl: Gruppe -> (Art der Auswahl, {wissenschaftlicher Name: Anzahl}).
#   "gut"      die sichersten Erkennungen der Art
#   "rauschen" Erkennungen, in oder neben deren Abschnitt BirdNET Lärm meldet
#   "schwach"  die unsichersten Erkennungen der Art
#   "überflug" statt der Anzahl die Aufnahme (Datum_Uhrzeit): alle Erkennungen
#              der Art darin, auf jedem Recorder, als ein langer Ausschnitt –
#              ein Vogel, der rufend vorbeizieht
SELECTION = {
    "Gut zu hören: häufige Arten": ("gut", {
        "Turdus merula": 1, "Erithacus rubecula": 1, "Parus major": 1,
        "Cyanistes caeruleus": 1, "Passer domesticus": 1, "Turdus philomelos": 1,
        "Troglodytes troglodytes": 1, "Fringilla coelebs": 1,
        "Carduelis carduelis": 1, "Corvus corone": 1,
    }),
    "Schwierig: im Rauschen": ("rauschen", {
        "Turdus merula": 2, "Parus major": 1, "Turdus philomelos": 1,
        "Erithacus rubecula": 1, "Columba palumbus": 1, "Corvus corone": 1,
        "Strix aluco": 1,
    }),
    "Schwierig: schwache Erkennungen": ("schwach", {
        "Strix aluco": 1, "Tyto alba": 1, "Erithacus rubecula": 1,
        "Cyanistes caeruleus": 1,
    }),
    "Besondere Rufe: Eulen": ("gut", {
        "Strix aluco": 2, "Tyto alba": 1, "Bubo bubo": 1, "Asio otus": 1,
        "Athene noctua": 1,
    }),
    # Blässhuhn: um 02:57 Uhr gleichzeitig auf beiden Recordern
    "Besondere Rufe: Nachtüberflug": ("überflug", {
        "Fulica atra": "20260302_025700", "Anser anser": "20260302_011000",
    }),
    "Besondere Rufe: Nachtzug und Wasservögel": ("gut", {
        "Scolopax rusticola": 1, "Grus grus": 1, "Numenius arquata": 1,
        "Anas crecca": 1, "Turdus iliacus": 1,
    }),
    "Lärm": ("gut", {
        "Engine": 1, "Siren": 1, "Dog": 1, "Canis lupus": 1, "Fireworks": 1,
    }),
    "Zur falschen Jahreszeit": ("gut", {
        "Porzana porzana": 1, "Apus apus": 1, "Oriolus oriolus": 1,
    }),
    "Arten anderer Erdteile": ("gut", {
        "Bubo virginianus": 1, "Ninox boobook": 1, "Antrostomus ridgwayi": 1,
        "Parus minor": 1, "Meleagris gallopavo": 1,
    }),
}

ALSO_REPORTED = "Im selben Abschnitt mitgemeldet"


def window(row):
    """Ausschnitt um eine Erkennung: (Beginn, Ende) in Sekunden der Datei."""

    return max(0, int(row["Start (s)"]) - PADDING), int(np.ceil(row["End (s)"])) + PADDING


def pick(candidates, count, weakest=False):
    """Die count sichersten (oder unsichersten) Erkennungen einer Art."""

    return candidates.sort_values(
        ["Confidence", "key", "Start (s)"], ascending=[weakest, True, True]
    ).head(count)


def beside_noise(det):
    """
    Für jede Erkennung: Meldet BirdNET im selben oder in einem direkt
    angrenzenden Abschnitt derselben Datei Lärm (NOISE)? Rückgabe: Zeilen von
    det mit den Spalten der Erkennung und "noise_index" (Zeile des Lärms).
    """

    noise = det[det["Scientific name"].isin(NOISE)].reset_index()
    noise = noise.rename(columns={"index": "noise_index"})
    pairs = det.reset_index().merge(
        noise[["key", "Start (s)", "End (s)", "noise_index"]], on="key", suffixes=("", " Lärm")
    )
    touching = (pairs["Start (s) Lärm"] <= pairs["End (s)"]) & (
        pairs["End (s) Lärm"] >= pairs["Start (s)"]
    )

    return pairs[touching & (pairs["index"] != pairs["noise_index"])].set_index("index")


def select(det):
    """Die Erkennungen der Demo, mit Spalte "Gruppe"."""

    # Ausschnitte, die eine ausgeschlossene Klasse berühren, kommen nicht in Frage
    blocked = {}
    for _, row in det[det["Scientific name"].isin(EXCLUDED)].iterrows():
        blocked.setdefault(row["key"], []).append((row["Start (s)"], row["End (s)"]))

    def usable(row):
        first, last = window(row)
        return all(end <= first or start >= last for start, end in blocked.get(row["key"], ()))

    noisy = beside_noise(det)
    chosen, taken = [], set()

    for group, (how, species) in SELECTION.items():
        for name, count in species.items():
            candidates = det[(det["Scientific name"] == name) & ~det.index.isin(taken)]
            if how == "rauschen":
                candidates = candidates[candidates.index.isin(noisy.index)]
            candidates = candidates[candidates.apply(usable, axis=1)]
            if how == "überflug":
                picked = candidates[candidates["key"].str.endswith(f"_{count}.WAV")]
                if picked.empty:
                    sys.exit(f"{group}, {name}: keine Erkennung in den Aufnahmen {count}")
                picked = picked.assign(Folge=name)
            elif len(candidates) < count:
                sys.exit(f"{group}, {name}: nur {len(candidates)} Erkennungen, {count} verlangt")
            else:
                picked = pick(candidates, count, weakest=(how == "schwach"))
            taken.update(picked.index)
            chosen.append(picked.assign(Gruppe=group))

    chosen = pd.concat(chosen)

    # Was BirdNET im selben Abschnitt außerdem gemeldet hat, gehört dazu
    # (z. B. Uhu und Virginiauhu für denselben Ruf), bei den Rufen im
    # Rauschen auch der Lärm im Abschnitt daneben
    segments = ["key", "Start (s)"]
    together = det.set_index(segments).index.isin(chosen.set_index(segments).index)
    in_noise = chosen.index[chosen["Gruppe"].map(lambda group: SELECTION[group][0] == "rauschen")]
    together |= det.index.isin(noisy.loc[noisy.index.isin(in_noise), "noise_index"])
    same = det[together & ~det.index.isin(chosen.index)]
    same = same[same.apply(usable, axis=1)].assign(Gruppe=ALSO_REPORTED)

    return pd.concat([chosen, same])


def assign_clips(chosen):
    """
    Ausschnitte festlegen: Erkennungen derselben Datei, deren Ausschnitte sich
    berühren, teilen sich einen; eine Folge bekommt einen durchgehenden. Ergänzt "clip_start", "clip_end" (Sekunden in
    der Originaldatei) und "File" (relativer Pfad des Ausschnitts).
    """

    chosen = chosen.sort_values(["key", "Start (s)"]).copy()
    windows = pd.DataFrame([window(row) for _, row in chosen.iterrows()],
                           index=chosen.index, columns=["begin", "end"])

    # Eine Folge (Überflug) bleibt ein Ausschnitt, auch mit Pausen dazwischen
    if "Folge" in chosen:
        for _, rows in chosen[chosen["Folge"].notna()].groupby(["key", "Folge"]):
            windows.loc[rows.index, "begin"] = windows.loc[rows.index, "begin"].min()
            windows.loc[rows.index, "end"] = windows.loc[rows.index, "end"].max()

    starts, ends = [], []

    for _, rows in chosen.groupby("key", sort=False):
        first = last = None
        members = 0
        for begin, end in windows.loc[rows.index].sort_values("begin").itertuples(index=False):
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


def moment(file, start):
    """Recorder und Uhrzeit einer Erkennung – gleich, wie auch immer geschnitten ist."""

    recorder = os.path.basename(file).split("_")[0]
    begin = pd.to_datetime(pd.Series(file).str.extract(r"_(\d{8}_\d{6})\.WAV$")[0], format="%Y%m%d_%H%M%S")[0]

    return recorder, begin + timedelta(seconds=float(start))


def move_solution(table):
    """
    Musterlösung an neu geschnittene Ausschnitte anpassen: Jede Bewertung
    wandert zu der Erkennung mit demselben Recorder, derselben Uhrzeit und
    Art. Bewertungen ohne Erkennung in der Auswahl entfallen.
    """

    path = os.path.splitext(os.path.join(DEMO, SOLUTION_NAME))[0] + ".pruefung.csv"

    if not os.path.exists(path):
        return

    review = pd.read_csv(path, dtype=str, keep_default_na=False)
    place = {
        (*moment(row["File"], row["Start (s)"]), row["Scientific name"]): row
        for _, row in table.iterrows()
    }
    kept = []

    for _, row in review.iterrows():
        target = place.get((*moment(row["File"], row["Start (s)"]), row["Scientific name"]))
        if target is None:
            print(f"Musterlösung: Bewertung entfällt ({row['Common name']}, {row['File']})")
            continue
        row = row.copy()
        row["File"] = target["File"]
        row["Start (s)"], row["End (s)"] = str(target["Start (s)"]), str(target["End (s)"])
        kept.append(row)

    order = {key: number for number, key in enumerate(zip(table["File"], table["Start (s)"].astype(str)))}
    kept.sort(key=lambda row: order[(row["File"], row["Start (s)"])])
    pd.DataFrame(kept, columns=review.columns).to_csv(path, index=False, lineterminator="\n")


def write_partial_review(table):
    """
    Prüfdatei der Demo-CSV: die Bewertungen der Musterlösung für jeden zweiten
    Ausschnitt. So ist die Demo teils geprüft (bestätigt, falsch, unsicher),
    teils offen.
    """

    solution = os.path.splitext(os.path.join(DEMO, SOLUTION_NAME))[0] + ".pruefung.csv"

    if not os.path.exists(solution):
        return

    review = pd.read_csv(solution, dtype=str, keep_default_na=False)
    reviewed = sorted(set(table["File"]))[::2]
    review[review["File"].isin(reviewed)].to_csv(
        os.path.splitext(os.path.join(DEMO, CSV_NAME))[0] + ".pruefung.csv",
        index=False, lineterminator="\n",
    )


def write_tables(chosen, det):
    """CSV, Dateiliste und Analyseparameter in demo/ schreiben."""

    table = chosen.copy()
    for column in ("Start (s)", "End (s)"):
        table[column] = table[column] - table["clip_start"]
    table = table.sort_values(["File", "Start (s)", "Confidence"], ascending=[True, True, False])
    for name in (CSV_NAME, SOLUTION_NAME):
        table[["Start (s)", "End (s)", "Scientific name", "Common name", "Confidence", "File"]].to_csv(
            os.path.join(DEMO, name), index=False, lineterminator="\n"
        )

    move_solution(table)
    write_partial_review(table)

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
