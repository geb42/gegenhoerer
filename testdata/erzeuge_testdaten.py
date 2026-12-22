# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Erzeugt die künstlichen Test-WAVs in testdata/.

Die Dateien ersetzen echte Aufnahmen (Datenschutz). Format und Namen sind
wie auf der Speicherkarte (96 kHz, 16 Bit, mono, 55 s). Jede Datei enthält
rosa Rauschen und an den Stellen der Erkennungen aus examples/Card */
einen künstlichen Ruf: Eulen als tiefe Huhlaute, Motor als Brummen,
alle anderen Arten als kurze Pfeiftöne. Die Ergebnisse sind reproduzierbar.

Aufruf aus dem Hauptordner:  python testdata/erzeuge_testdaten.py

Die WAV-Dateien liegen nicht im Repository. Die Tests erzeugen fehlende
Dateien selbst (tests/conftest.py).

demo/erzeuge_demo.py nutzt dieselben Funktionen für künstliche Demo-Aufnahmen.
"""

import glob, os, re, struct, zlib
import numpy as np, pandas as pd
RATE, SECONDS = 96000, 55.0
OWLS = ('Strix aluco', 'Tyto alba', 'Asio otus', 'Bubo bubo', 'Athene noctua', 'Aegolius funereus', 'Glaucidium passerinum')

def chunk(tag, data):
    if len(data) % 2: data += b"\0"
    return tag + struct.pack("<I", len(data)) + data

def audiomoth_comment(path, timezone="UTC+1", details=" at medium-high gain while battery was 4.6V and temperature was 5.0C"):
    """Kommentar wie von AudioMoth; Zeit und Gerät aus dem Dateinamen <Gerät>_<JJJJMMTT>_<HHMMSS>.WAV."""
    device, date, time = os.path.splitext(os.path.basename(path))[0].split("_")
    zone = f" ({timezone})" if timezone else ""
    return (f"Recorded at {time[:2]}:{time[2:4]}:{time[4:]} {date[6:]}/{date[4:6]}/{date[:4]}{zone} "
            f"by AudioMoth {device}{details}.")

def write_audiomoth_wav(path, frames, rate=RATE, comment=None):
    """WAV wie von AudioMoth (16 Bit, mono): fmt, LIST/INFO (Kommentar, Gerät), data."""
    device = os.path.basename(path).split("_")[0]
    comment = comment or audiomoth_comment(path)
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    info = b"INFO" + chunk(b"ICMT", comment.encode() + b"\0") + chunk(b"IART", f"AudioMoth {device}".encode() + b"\0")
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"LIST", info) + chunk(b"data", frames)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)

def env(n, attack=0.02):
    e = np.ones(n); a = max(1, int(attack * RATE)); e[:a] = np.linspace(0, 1, a); e[-a:] = np.linspace(1, 0, a); return e

def hoot(f0, dur):            # Eulenartig: tiefer Grundton + Obertöne, leicht fallend
    n = int(dur * RATE); t = np.arange(n) / RATE
    f = f0 * (1 - 0.08 * t / dur); ph = 2 * np.pi * np.cumsum(f) / RATE
    s = np.sin(ph) + 0.35 * np.sin(2 * ph) + 0.15 * np.sin(3 * ph)
    return s * env(n, 0.04)

def chirp(f1, f2, dur):       # Singvogelartig: schneller Frequenzsweep
    n = int(dur * RATE); t = np.arange(n) / RATE
    f = f1 + (f2 - f1) * t / dur; ph = 2 * np.pi * np.cumsum(f) / RATE
    return np.sin(ph) * env(n, 0.005)

def synthesize(key, detections, seconds=SECONDS, offset=0.0):
    """
    Künstliche Aufnahme (16-Bit-PCM, RATE) für die Erkennungen einer Datei.

    key: "MOTTE1/20260227/<Name>.WAV", bestimmt Rauschen und Rufe.
    detections: Zeilen der BirdNET-CSV zu dieser Datei.
    offset: Beginn des Ausschnitts in der Datei (Sekunden); die Rufe klingen
    wie in der ganzen Datei, nur das Rauschen ist ein anderes.
    """
    n_all = int(RATE * seconds)
    rng = np.random.default_rng(zlib.crc32((key if not offset else f"{key}@{offset}").encode()))
    white = rng.standard_normal(n_all)
    spec = np.fft.rfft(white); freqs = np.fft.rfftfreq(n_all, 1 / RATE)
    spec[1:] /= np.sqrt(freqs[1:] / 100.0); spec[0] = 0      # rosa Rauschen
    noise = np.fft.irfft(spec, n_all); noise *= 0.01 / noise.std()
    sig = noise.copy()
    for _, d in detections.iterrows():
        start = float(d['Start (s)']); h = zlib.crc32(f"{key}{start}{d['Common name']}".encode())
        r = np.random.default_rng(h); amp = 0.05 + 0.15 * float(d['Confidence'])
        name = str(d['Scientific name'])
        if name in OWLS:
            parts = [(0.0, hoot(r.uniform(650, 900), 0.6)), (1.2, hoot(r.uniform(650, 900), 1.0))]
        elif name in ('Engine', 'Motor') or 'engine' in name.lower() or name.lower() == 'human vocal':
            n = int(3 * RATE); parts = [(0.0, np.sin(2 * np.pi * r.uniform(80, 140) * np.arange(n) / RATE) * env(n, 0.5) * 0.8)]
        else:
            f1 = r.uniform(2500, 5000); parts = [(0.3 * k, chirp(f1, f1 * r.uniform(1.2, 1.6), 0.15)) for k in range(int(r.integers(3, 7)))]
        for off, s in parts:
            i = int((start - offset + 0.4 + off) * RATE); j = min(n_all, i + len(s))
            if 0 <= i < n_all: sig[i:j] += amp * s[: j - i]
    pcm = np.clip(sig, -1, 1)
    return (pcm * 32767).astype('<i2')

def read_examples():
    """Alle Erkennungen aus examples/Card */ mit Spalte key ("MOTTE1/20260227/<Name>.WAV")."""
    det = pd.concat([pd.read_csv(f) for f in sorted(glob.glob('examples/Card */*CombinedTable.csv'))], ignore_index=True)
    det['key'] = det['File'].str.extract(r'(MOTTE\d/\d+/[^/\\]+\.WAV)$', flags=re.I)[0]
    return det

# Die Test-WAVs (liegen nicht im Repository, sie entstehen hier)
FILES = (
    "MOTTE1/20260227/24E1440163FA459B_20260227_190000.WAV",
    "MOTTE1/20260227/24E1440163FA459B_20260227_190100.WAV",
    "MOTTE1/20260227/24E1440163FA459B_20260227_213800.WAV",
    "MOTTE1/20260228/24E1440163FA459B_20260228_062000.WAV",
    "MOTTE1/20260301/24E1440163FA459B_20260301_211500.WAV",
    "MOTTE1/20260301/24E1440163FA459B_20260301_221100.WAV",
    "MOTTE1/20260302/24E1440163FA459B_20260302_063600.WAV",
    "MOTTE2/20260227/243B1F0264879A49_20260227_190000.WAV",
    "MOTTE2/20260227/243B1F0264879A49_20260227_190100.WAV",
    "MOTTE2/20260227/243B1F0264879A49_20260227_213800.WAV",
    "MOTTE2/20260301/243B1F0264879A49_20260301_211500.WAV",
    "MOTTE2/20260301/243B1F0264879A49_20260301_221100.WAV",
    "MOTTE2/20260302/243B1F0264879A49_20260302_063600.WAV",
)


def ensure(folder=None, force=False):
    """Fehlende Test-WAVs in testdata/ erzeugen (force: alle neu). Rückgabe: Anzahl erzeugter Dateien."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    folder = folder or os.path.join(repo, "testdata")
    missing = [key for key in FILES if force or not os.path.exists(os.path.join(folder, *key.split("/")))]
    if not missing:
        return 0
    here = os.getcwd()
    os.chdir(repo)
    try:
        det = read_examples()
    finally:
        os.chdir(here)
    for key in missing:
        path = os.path.join(folder, *key.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_audiomoth_wav(path, synthesize(key, det[det['key'] == key]).tobytes())
        print(key, (det['key'] == key).sum(), 'Rufe')
    return len(missing)


if __name__ == "__main__":
    ensure(force=True)
