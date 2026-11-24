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
"""

import glob, os, re, struct, zlib
import numpy as np, pandas as pd
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RATE, SECONDS = 96000, 55.0
N = int(RATE * SECONDS)
det = pd.concat([pd.read_csv(f) for f in glob.glob('examples/Card */*CombinedTable.csv')])
det['key'] = det['File'].str.extract(r'(MOTTE\d/\d+/[^/\\]+\.WAV)$', flags=re.I)[0]
t_all = np.arange(N) / RATE

def chunk(tag, data):
    if len(data) % 2: data += b"\0"
    return tag + struct.pack("<I", len(data)) + data

def write_audiomoth_wav(path, frames):
    """WAV wie von AudioMoth: fmt, LIST/INFO (Kommentar, Gerät), data."""
    device, date, time = os.path.splitext(os.path.basename(path))[0].split("_")
    comment = (f"Recorded at {time[:2]}:{time[2:4]}:{time[4:]} {date[6:]}/{date[4:6]}/{date[:4]} "
               f"(UTC+1) by AudioMoth {device} at medium-high gain while battery was 4.6V "
               f"and temperature was 5.0C.")
    fmt = struct.pack("<HHIIHH", 1, 1, RATE, RATE * 2, 2, 16)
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

for path in sorted(glob.glob('testdata/*/*/*.WAV')):
    key = '/'.join(path.split(os.sep)[-3:])
    rng = np.random.default_rng(zlib.crc32(key.encode()))
    white = rng.standard_normal(N)
    spec = np.fft.rfft(white); freqs = np.fft.rfftfreq(N, 1 / RATE)
    spec[1:] /= np.sqrt(freqs[1:] / 100.0); spec[0] = 0      # rosa Rauschen
    noise = np.fft.irfft(spec, N); noise *= 0.01 / noise.std()
    sig = noise.copy()
    for _, d in det[det['key'] == key].iterrows():
        start = float(d['Start (s)']); h = zlib.crc32(f"{key}{start}{d['Common name']}".encode())
        r = np.random.default_rng(h); amp = 0.05 + 0.15 * float(d['Confidence'])
        name = str(d['Scientific name'])
        if name in ('Strix aluco', 'Tyto alba', 'Asio otus', 'Bubo bubo', 'Athene noctua', 'Aegolius funereus', 'Glaucidium passerinum'):
            parts = [(0.0, hoot(r.uniform(650, 900), 0.6)), (1.2, hoot(r.uniform(650, 900), 1.0))]
        elif name in ('Engine', 'Motor') or 'engine' in name.lower() or name.lower() == 'human vocal':
            n = int(3 * RATE); parts = [(0.0, np.sin(2 * np.pi * r.uniform(80, 140) * np.arange(n) / RATE) * env(n, 0.5) * 0.8)]
        else:
            f1 = r.uniform(2500, 5000); parts = [(0.3 * k, chirp(f1, f1 * r.uniform(1.2, 1.6), 0.15)) for k in range(int(r.integers(3, 7)))]
        for off, s in parts:
            i = int((start + 0.4 + off) * RATE); j = min(N, i + len(s))
            if i < N: sig[i:j] += amp * s[: j - i]
    pcm = np.clip(sig, -1, 1); pcm = (pcm * 32767).astype('<i2')
    write_audiomoth_wav(path, pcm.tobytes())
    print(key, (det['key'] == key).sum(), 'Rufe')
