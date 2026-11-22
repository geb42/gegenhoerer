"""Referenzrufe von xeno-canto: Suche, Download, Ausrichtung, API-Schlüssel."""

import json
import math
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

import numpy as np
from PyQt5.QtCore import QObject, QStandardPaths, Qt, pyqtSignal
from PyQt5.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

try:
    import soundfile
except (ImportError, OSError):  # OSError: Paket da, libsndfile fehlt
    soundfile = None

from .csv_import import is_missing
from .spectrogram import (
    compute_spectrogram,
    noise_floor,
    read_wav_excerpt,
    subtract_noise_floor,
)
from .system import SUBPROCESS_OPTIONS


# ------------------------------------------------------------
# Referenzruf von xeno-canto
# ------------------------------------------------------------

XENO_CANTO_API_URL = "https://xeno-canto.org/api/3/recordings"
XENO_CANTO_ACCOUNT_URL = "https://xeno-canto.org/account"
XENO_CANTO_USER_AGENT = "Gegenhoerer/1.0"

# Auswahl der Lautäußerung (Anzeige, xeno-canto-Suchbegriff für type:)
REFERENCE_TYPES = [
    ("alle Laute", ""),
    ("Ruf (call)", "call"),
    ("Gesang (song)", "song"),
]

# Länge des Referenzausschnitts in Sekunden (= BirdNET-Segmentlänge)
REFERENCE_EXCERPT_SECONDS = 3.0

# So viele Aufnahmen stehen pro Art zur Auswahl
REFERENCE_MAX_CANDIDATES = 10

# Von langen Aufnahmen wird nur der Anfang ausgewertet
REFERENCE_MAX_ANALYSIS_SECONDS = 120.0

# Suchergebnisse werden so lange zwischengespeichert, Audiodateien dauerhaft
REFERENCE_SEARCH_MAX_AGE_DAYS = 30

# Frequenzen unter dieser Grenze (Wind, Verkehr) zählen bei der Suche nach
# dem Ruf nicht mit
REFERENCE_MIN_FREQUENCY = 150.0

# Overlay: Himbeerrot – hebt sich vom blauen Spektrogramm und der orangen
# Abspiellinie ab
REFERENCE_COLOR = "#c2185b"

# Deckkraft des Overlays: das Spektrogramm darunter bleibt gut lesbar
REFERENCE_OVERLAY_ALPHA = 0.45

# Overlay-Verlauf: Nur was mindestens so weit über dem Rauschteppich liegt,
# zählt zum Ruf – ein Anteil des lautesten Pegels im Ausschnitt, mindestens
# REFERENCE_TRACE_MIN_DB (sonst würde in ruhigen Aufnahmen Rauschen gezeichnet)
REFERENCE_TRACE_LEVEL = 0.4
REFERENCE_TRACE_MIN_DB = 10.0

# Verlauf: kürzere Stücke (Klicks, Rauschspitzen) fallen weg
REFERENCE_TRACE_MIN_SECONDS = 0.025
# Höchstens so viele Linien gleichzeitig (Grundton und Obertöne)
REFERENCE_TRACE_MAX_PEAKS = 4
# Lücke (s), über die eine Linie hinweg fortgesetzt wird
REFERENCE_TRACE_MAX_GAP_SECONDS = 0.012

# Ab dieser Mausbewegung (Pixel) ist ein Klick ein Ziehen
DRAG_THRESHOLD_PIXELS = 4

REFERENCE_QUALITY_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}


# ============================================================
# Referenzruf von xeno-canto
# ============================================================

class ReferenceLoadError(Exception):
    """Fehler beim Laden einer Referenz – Text ist für die Anzeige gedacht."""


# BirdNET-Klassen ohne Tierart (in der CSV steht der Klassenname auch als
# „Scientific name“)
BIRDNET_NON_SPECIES = {
    "dog", "engine", "environmental", "fireworks", "gun", "human non-vocal",
    "human vocal", "human whistle", "noise", "power tools", "siren",
}


def reference_species(scientific_name):
    """
    "Strix aluco" -> ("Strix", "aluco"); None für BirdNET-Klassen ohne
    Artnamen (Engine, Siren, Human vocal, …).
    """

    if is_missing(scientific_name):
        return None

    if str(scientific_name).strip().lower() in BIRDNET_NON_SPECIES:
        return None

    parts = str(scientific_name).split()

    if len(parts) < 2 or not parts[0][:1].isupper() or not parts[1].islower():
        return None

    if not all(part.replace("-", "").isalpha() for part in parts[:2]):
        return None

    return parts[0], parts[1]


def reference_queries(genus, epithet, sound_type=""):
    """
    Suchanfragen für xeno-canto in absteigender Strenge: zuerst Qualität A
    aus Europa, dann jede Qualität aus Europa, dann weltweit.
    """

    base = f"gen:{genus} sp:{epithet}"

    if sound_type:
        base += f' type:"{sound_type}"'

    return [
        f"{base} q:A area:europe",
        f"{base} area:europe",
        f"{base} q:A",
        base,
    ]


def absolute_url(url):
    """xeno-canto liefert URLs teils ohne Protokoll ("//xeno-canto.org/…")."""

    url = str(url or "").strip()

    if url.startswith("//"):
        return "https:" + url

    return url


def parse_length(value):
    """Aufnahmedauer "1:02" / "1:02:03" / "42" -> Sekunden (0 wenn unbekannt)."""

    try:
        seconds = 0.0
        for part in str(value).strip().split(":"):
            seconds = seconds * 60 + float(part)
        return seconds
    except (TypeError, ValueError):
        return 0.0


def format_length(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def license_label(url):
    """
    "//creativecommons.org/licenses/by-nc-sa/4.0/" -> "CC BY-NC-SA 4.0"
    """

    url = str(url or "")

    match = re.search(r"licenses/([a-z\-]+)/([\d.]+)", url)
    if match:
        return f"CC {match.group(1).upper()} {match.group(2)}"

    match = re.search(r"publicdomain/zero/([\d.]+)", url)
    if match:
        return f"CC0 {match.group(1)}"

    return url or "Lizenz unbekannt"


def is_restricted_recording(recording):
    """Bei geschützten Arten gibt xeno-canto keine Audiodatei heraus."""

    redacted = (recording.get("_meta") or {}).get("redacted_fields") or {}
    file_url = recording.get("file")

    return "file" in redacted or not file_url or file_url == "restricted_species"


def reference_candidates(recordings):
    """
    Aufnahmen aus der xeno-canto-Antwort -> (Kandidaten, Anzahl gesperrter).

    Sortierung: Qualität, typische Laute vor untypischen (aberrant,
    Nachahmung), ohne Hintergrundarten zuerst, 5–90 s lang (schnell geladen,
    Ruf leicht zu finden), Deutschland zuerst, Länge.
    """

    candidates = []
    restricted = 0

    for recording in recordings or []:

        if not isinstance(recording, dict):
            continue

        number = str(recording.get("id", "")).strip()

        if not number.isdigit():
            continue

        if is_restricted_recording(recording):
            restricted += 1
            continue

        also = recording.get("also") or []
        if isinstance(also, str):
            also = [also]

        candidates.append({
            "id": number,
            "file": absolute_url(recording.get("file")),
            "file_name": str(recording.get("file-name") or ""),
            "url": absolute_url(recording.get("url") or f"//xeno-canto.org/{number}"),
            "gen": str(recording.get("gen") or ""),
            "sp": str(recording.get("sp") or ""),
            "en": str(recording.get("en") or ""),
            "rec": str(recording.get("rec") or ""),
            "cnt": str(recording.get("cnt") or ""),
            "loc": str(recording.get("loc") or ""),
            "type": str(recording.get("type") or ""),
            "q": str(recording.get("q") or ""),
            "length": parse_length(recording.get("length")),
            "lic": absolute_url(recording.get("lic")),
            "also": [str(name) for name in also if str(name).strip()],
        })

    def sort_key(candidate):
        length = candidate["length"]
        atypical = any(
            word in candidate["type"].lower()
            for word in ("aberrant", "imitation", "mimicry")
        )
        return (
            REFERENCE_QUALITY_ORDER.get(candidate["q"], 5),
            1 if atypical else 0,
            1 if candidate["also"] else 0,
            0 if 5 <= length <= 90 else 1,
            0 if candidate["cnt"] == "Germany" else 1,
            length,
        )

    candidates.sort(key=sort_key)

    return candidates, restricted


def candidate_label(candidate):
    """Eintrag in der Auswahlliste der Referenzaufnahmen."""

    parts = [f"XC{candidate['id']}"]

    for key in ("type", "cnt"):
        if candidate.get(key):
            parts.append(candidate[key])

    if candidate.get("q"):
        parts.append(f"Qualität {candidate['q']}")

    if candidate.get("length"):
        parts.append(format_length(candidate["length"]))

    return " · ".join(parts)


def candidate_attribution(candidate):
    """Pflichtangaben laut xeno-canto: Aufnehmer, Katalognummer, Lizenz."""

    return (
        f"XC{candidate['id']} · © {candidate.get('rec') or 'unbekannt'} · "
        f"{license_label(candidate.get('lic'))} · xeno-canto.org"
    )


def api_error_message(data):
    """Fehlermeldung aus einer xeno-canto-Antwort (beide bekannten Formen)."""

    if not isinstance(data, dict):
        return None

    error = data.get("error")

    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "unbekannter Fehler")

    if error:
        return str(data.get("message") or error)

    return None


def http_get(url, output_path=None, timeout=30, service="xeno-canto"):
    """
    GET-Anfrage -> (HTTP-Status, Inhalt). Mit output_path wird der Inhalt in
    die Datei geschrieben (Rückgabe dann b"").

    Bevorzugt curl (macOS, Windows 10+ und die meisten Linux-Systeme): Es
    nutzt die Zertifikate des Systems, die z. B. einer python.org-Installation
    unter macOS ohne „Install Certificates“ fehlen. Die URL
    (mit API-Schlüssel) geht über stdin, damit sie nicht in der Prozessliste
    auftaucht. service nennt den Dienst in Fehlermeldungen.
    """

    if any(ch in url for ch in '"\\\n\r'):
        raise ReferenceLoadError("Ungültige Adresse.")

    curl = shutil.which("curl")

    if curl:

        command = [
            curl, "--silent", "--show-error", "--location",
            "--max-time", str(timeout),
            "--user-agent", XENO_CANTO_USER_AGENT,
            "--config", "-",
            "--write-out", "\n%{http_code}",
        ]

        if output_path:
            command += ["--output", output_path]

        try:
            process = subprocess.run(
                command,
                input=f'url = "{url}"\n'.encode("utf-8"),
                capture_output=True,
                timeout=timeout + 15,
                **SUBPROCESS_OPTIONS,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise ReferenceLoadError(f"Keine Verbindung zu {service} ({e}).")

        if process.returncode != 0:
            detail = process.stderr.decode("utf-8", "replace").strip()
            raise ReferenceLoadError(
                f"Keine Verbindung zu {service}"
                + (f":\n{detail}" if detail else f" (curl-Fehler {process.returncode}).")
            )

        body, _, code = process.stdout.rpartition(b"\n")

        try:
            return int(code), body
        except ValueError:
            return 0, process.stdout

    request = urllib.request.Request(url, headers={"User-Agent": XENO_CANTO_USER_AGENT})

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise ReferenceLoadError(f"Keine Verbindung zu {service} ({e}).")

    if output_path:
        with open(output_path, "wb") as f:
            f.write(body)
        body = b""

    return status, body


def search_xeno_canto(api_key, genus, epithet, sound_type="", api_url=XENO_CANTO_API_URL):
    """
    Sucht Aufnahmen einer Art -> (Kandidaten, Anzahl gesperrter Aufnahmen).
    Die Anfragen werden gelockert, bis etwas gefunden wird.
    """

    restricted_total = 0

    for query in reference_queries(genus, epithet, sound_type):

        url = api_url + "?" + urllib.parse.urlencode(
            {"query": query, "key": api_key, "per_page": 100, "page": 1}
        )

        status, body = http_get(url)

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ReferenceLoadError(f"Unerwartete Antwort von xeno-canto (HTTP {status}).")

        message = api_error_message(data)

        if message or status >= 400:
            hint = ""
            if status in (401, 403) or "key" in str(message).lower():
                hint = "\nAPI-Schlüssel über den Schlüssel-Knopf prüfen."
            raise ReferenceLoadError(
                f"xeno-canto meldet: {message or f'HTTP {status}'}{hint}"
            )

        candidates, restricted = reference_candidates(data.get("recordings"))
        restricted_total += restricted

        if candidates:
            return candidates[:REFERENCE_MAX_CANDIDATES], restricted_total

    return [], restricted_total


def convert_with_soundfile(source, target):
    """
    Umwandlung in Python über libsndfile (Paket soundfile, ab libsndfile 1.1
    auch MP3). Kommt ohne externe Programme aus und wird von Installern
    (PyInstaller & Co.) samt Bibliothek mitgenommen.
    """

    with soundfile.SoundFile(source) as audio:
        with soundfile.SoundFile(
            target, "w", samplerate=audio.samplerate, channels=audio.channels,
            format="WAV", subtype="PCM_16",
        ) as wav:
            for block in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                # Selbst begrenzen, damit übersteuerte MP3s nicht umklappen.
                samples = np.clip(block * 32768.0, -32768, 32767).astype(np.int16)
                wav.write(samples)


def convert_with_program(source, target):
    """Rückfall: macOS afconvert, sonst ffmpeg aus dem PATH."""

    afconvert = shutil.which("afconvert")
    ffmpeg = shutil.which("ffmpeg")

    if afconvert:
        command = [afconvert, "-f", "WAVE", "-d", "LEI16", source, target]
    elif ffmpeg:
        command = [
            ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", source,
            "-acodec", "pcm_s16le", target,
        ]
    else:
        return None

    try:
        process = subprocess.run(
            command, capture_output=True, timeout=180, **SUBPROCESS_OPTIONS
        )
    except (OSError, subprocess.SubprocessError) as e:
        return f"Umwandlung der Referenz fehlgeschlagen ({e})."

    if process.returncode != 0 or not os.path.isfile(target):
        detail = process.stderr.decode("utf-8", "replace").strip()
        return "Umwandlung der Referenz fehlgeschlagen" + (f":\n{detail}" if detail else ".")

    return ""


def convert_to_wav(source, target):
    """
    Beliebiges Audioformat -> 16-Bit-PCM-WAV, damit Spektrogramm (wave-Modul)
    und Wiedergabe dieselbe Datei nutzen. Zuerst soundfile (libsndfile), für
    Formate, die libsndfile nicht kennt, afconvert (macOS) bzw. ffmpeg.
    """

    soundfile_error = None

    if soundfile is not None:
        try:
            convert_with_soundfile(source, target)
            return
        except Exception as e:  # libsndfile meldet unbekannte Formate uneinheitlich
            soundfile_error = e
            try:
                os.remove(target)
            except OSError:
                pass

    error = convert_with_program(source, target)

    if error == "":
        return

    if error is None:
        if soundfile is None:
            error = (
                "Die Referenz kann nicht umgewandelt werden "
                "(Paket soundfile bzw. afconvert/ffmpeg fehlt)."
            )
        else:
            error = (
                f"Die Referenz kann nicht umgewandelt werden ({soundfile_error}); "
                "afconvert/ffmpeg für andere Formate fehlt."
            )

    raise ReferenceLoadError(error)


# Schlüssel für die Entwicklung: Umgebungsvariable oder Datei im
# Repository-Ordner (steht in .gitignore, wird nie committet)
XENO_CANTO_KEY_ENVIRONMENT = "XENO_CANTO_API_KEY"
XENO_CANTO_KEY_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".xeno-canto-key"
)


def development_api_key():
    """API-Schlüssel aus XENO_CANTO_API_KEY oder .xeno-canto-key, sonst ""."""

    key = os.environ.get(XENO_CANTO_KEY_ENVIRONMENT, "").strip()

    if key:
        return key

    try:
        with open(XENO_CANTO_KEY_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def reference_cache_directory():
    """
    Zwischenspeicher für Referenzrufe:
    macOS ~/Library/Caches/gegenhoerer/xeno-canto,
    Linux ~/.cache/gegenhoerer/xeno-canto,
    Windows %LOCALAPPDATA%\\cache\\gegenhoerer\\xeno-canto.
    """

    base = QStandardPaths.writableLocation(QStandardPaths.GenericCacheLocation)

    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache")

    return os.path.join(base, "gegenhoerer", "xeno-canto")


ReferenceRequest = namedtuple("ReferenceRequest", "genus epithet sound_type index")


class ReferenceSignals(QObject):
    """Meldet das Ergebnis von fetch_reference aus dem Hintergrund-Thread."""

    done = pyqtSignal(object)


def cached_search(request, api_key, cache_directory, api_url=XENO_CANTO_API_URL):
    """
    Suchergebnisse einer Art (Kandidaten, Anzahl gesperrter, Hinweis) –
    zwischengespeichert für REFERENCE_SEARCH_MAX_AGE_DAYS Tage.
    """

    directory = os.path.join(cache_directory, "search")
    name = f"{request.genus}_{request.epithet}_{request.sound_type or 'alle'}.json"
    path = os.path.join(directory, name)

    cached = None

    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
    except (OSError, ValueError):
        pass

    if cached is not None:
        age = time.time() - float(cached.get("fetched", 0))
        if 0 <= age < REFERENCE_SEARCH_MAX_AGE_DAYS * 86400:
            return cached.get("candidates", []), cached.get("restricted", 0), None

    try:
        candidates, restricted = search_xeno_canto(
            api_key, request.genus, request.epithet, request.sound_type, api_url,
        )
    except ReferenceLoadError as e:
        # Offline oder Störung: ältere Suchergebnisse sind besser als nichts
        if cached is not None and cached.get("candidates"):
            return cached["candidates"], cached.get("restricted", 0), (
                f"ältere Suchergebnisse, xeno-canto nicht erreichbar ({e})"
            )
        raise

    os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"

    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(
            {"fetched": time.time(), "candidates": candidates, "restricted": restricted},
            f, ensure_ascii=False, indent=1,
        )

    os.replace(temporary, path)

    return candidates, restricted, None


def download_reference(candidate, cache_directory):
    """Aufnahme herunterladen und als WAV ablegen (dauerhaft zwischengespeichert)."""

    directory = os.path.join(cache_directory, "audio")
    target = os.path.join(directory, f"XC{candidate['id']}.wav")

    if os.path.isfile(target):
        return target

    os.makedirs(directory, exist_ok=True)

    extension = os.path.splitext(candidate.get("file_name") or "")[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", extension):
        extension = ".mp3"

    source = os.path.join(directory, f"XC{candidate['id']}.download{extension}")
    temporary = os.path.join(directory, f"XC{candidate['id']}.tmp.wav")

    try:
        status, _body = http_get(candidate["file"], output_path=source, timeout=180)

        if status >= 400 or not os.path.isfile(source) or os.path.getsize(source) == 0:
            raise ReferenceLoadError(
                f"Download von XC{candidate['id']} fehlgeschlagen (HTTP {status})."
            )

        convert_to_wav(source, temporary)
        os.replace(temporary, target)

    finally:
        for path in (source, temporary):
            try:
                os.remove(path)
            except OSError:
                pass

    return target


def fetch_reference(request, api_key, cache_directory, api_url=XENO_CANTO_API_URL):
    """
    Suche -> gewählte Aufnahme laden. Läuft im Hintergrund-Thread.

    Rückgabe: {request, candidates, restricted, candidate, wav, error, notice}
    """

    result = {
        "request": request,
        "candidates": [],
        "restricted": 0,
        "candidate": None,
        "wav": None,
        "error": None,
        "notice": None,
    }

    try:
        candidates, restricted, notice = cached_search(
            request, api_key, cache_directory, api_url
        )
        result.update(candidates=candidates, restricted=restricted, notice=notice)

        if candidates:
            index = min(max(request.index, 0), len(candidates) - 1)
            result["candidate"] = candidates[index]
            result["wav"] = download_reference(candidates[index], cache_directory)

    except ReferenceLoadError as e:
        result["error"] = str(e)
    except Exception as e:
        result["error"] = f"Referenz konnte nicht geladen werden ({e!r})."

    return result


# Ausgewertete Referenzaufnahme (Zeiten in s ab Aufnahmebeginn)
ReferenceData = namedtuple(
    "ReferenceData",
    "db floor excess frame_step freqs rate duration best_start candidate wav",
)


def box_smooth(values, frames=7, bins=3):
    """
    Gleitender Mittelwert über frames Zeitschritte (~35 ms) und bins
    Frequenzstufen – über kumulierte Summen, also auch für lange Aufnahmen
    schnell.
    """

    out = np.asarray(values, dtype=np.float64)

    for axis, size in ((0, frames), (1, bins)):

        if size <= 1 or out.shape[axis] < size:
            continue

        pad = [(0, 0), (0, 0)]
        pad[axis] = (size // 2, size - 1 - size // 2)
        padded = np.pad(out, pad, mode="edge")

        cumulative = np.cumsum(padded, axis=axis)
        zero = np.zeros_like(np.take(cumulative, [0], axis=axis))
        cumulative = np.concatenate([zero, cumulative], axis=axis)

        n = out.shape[axis]
        out = (
            np.take(cumulative, np.arange(size, size + n), axis=axis)
            - np.take(cumulative, np.arange(0, n), axis=axis)
        ) / size

    return out


def noise_excess(db, floor=None):
    """
    Pegel über dem Rauschteppich in dB, geglättet. Der Rauschteppich ist der
    Median je Frequenz – gleichmäßiges Rauschen (Wind, Verkehr) fällt so
    heraus, auch wenn es lauter ist als der Ruf.
    """

    excess = np.maximum(subtract_noise_floor(db, floor), 0.0)
    return box_smooth(excess)


def loudest_window(excess, frame_step, freqs, window_seconds):
    """
    Beginn (s) des Fensters mit der meisten Energie über dem Rauschteppich –
    dort liegt in der Regel der Ruf. Tiefe Frequenzen (Wind) zählen nicht mit.
    """

    frames = max(1, int(round(window_seconds / frame_step)))

    if len(excess) <= frames:
        return 0.0

    band = freqs >= REFERENCE_MIN_FREQUENCY
    energy = excess[:, band].sum(axis=1)

    cumulative = np.concatenate([[0.0], np.cumsum(energy)])
    sums = cumulative[frames:] - cumulative[:-frames]

    return float(np.argmax(sums)) * frame_step


def load_reference_data(wav, candidate):
    """Referenz-WAV lesen und Spektrogramm über alle Frequenzen berechnen."""

    samples, rate, _start = read_wav_excerpt(wav, 0.0, REFERENCE_MAX_ANALYSIS_SECONDS)
    result = compute_spectrogram(samples, rate)

    if result is None:
        raise ValueError("Die Referenzaufnahme ist zu kurz.")

    db, frame_step, freqs = result
    floor = noise_floor(db)
    excess = noise_excess(db, floor)
    duration = len(samples) / rate
    window = min(REFERENCE_EXCERPT_SECONDS, duration)

    return ReferenceData(
        db=db,
        floor=floor,
        excess=excess,
        frame_step=frame_step,
        freqs=freqs,
        rate=rate,
        duration=duration,
        best_start=loudest_window(excess, frame_step, freqs, window),
        candidate=candidate,
        wav=wav,
    )


def frame_range(frame_step, start, end, count):
    """Frame-Indizes, deren Mitte zwischen start und end (s) liegt."""

    first = int(math.ceil(start / frame_step - 1e-9))
    last = int(math.floor(end / frame_step + 1e-9))

    return max(0, first), min(count, last + 1)


def resample_to_grid(values, frame_step, freqs, target_step, target_freqs, frames):
    """
    values [Frames × Frequenzen] auf ein anderes Zeit-/Frequenzraster
    (nächster Nachbar) – z. B. Referenz mit 44,1 kHz auf eine 48-kHz-Aufnahme.
    Frequenzen über dem Bereich der Quelle werden 0.
    """

    times = np.arange(frames) * target_step
    t_index = np.clip(np.round(times / frame_step).astype(int), 0, len(values) - 1)

    bin_width = freqs[1] - freqs[0]
    f_index = np.clip(np.round(target_freqs / bin_width).astype(int), 0, len(freqs) - 1)

    out = values[t_index][:, f_index]
    out[:, target_freqs > freqs[-1] + bin_width / 2] = 0.0

    return out


def best_alignment(target, pattern):
    """
    Verschiebung (in Frames), bei der pattern am besten in target passt
    (Kreuzkorrelation über die Zeit, summiert über alle Frequenzen).
    Rückgabe: (Verschiebung, Güte) – Güte 0 heißt: keine Übereinstimmung.
    """

    n_target, n_pattern = len(target), len(pattern)

    if n_target == 0 or n_pattern == 0:
        return 0, 0.0

    if n_pattern > n_target:
        pattern = pattern[:n_target]
        n_pattern = n_target

    n = n_target + n_pattern
    spectrum = np.fft.rfft(target, n, axis=0) * np.conj(np.fft.rfft(pattern, n, axis=0))
    correlation = np.fft.irfft(spectrum.sum(axis=1), n)[: n_target - n_pattern + 1]

    lag = int(np.argmax(correlation))
    return lag, float(max(correlation[lag], 0.0))


def trace_level(values):
    """Schwelle (dB über Rauschteppich), ab der ein Pixel zum Ruf zählt."""

    if values.size == 0:
        return REFERENCE_TRACE_MIN_DB

    return max(
        REFERENCE_TRACE_MIN_DB,
        REFERENCE_TRACE_LEVEL * float(np.percentile(values, 99.9)),
    )


def _frame_peaks(column, level, freqs, bin_width):
    """
    Spitzen eines Frames über level: [(Frequenz, Pegel)], die stärksten
    zuerst. Die Frequenz ist parabolisch zwischen den Stufen interpoliert,
    damit der Verlauf nicht treppig wird.
    """

    inner = column[1:-1]
    is_peak = (inner >= level) & (inner >= column[:-2]) & (inner > column[2:])
    indices = np.nonzero(is_peak)[0] + 1

    if len(indices) == 0:
        return []

    indices = indices[np.argsort(column[indices])[::-1]]
    peaks = []

    for index in indices:

        left, middle, right = column[index - 1], column[index], column[index + 1]
        curvature = left - 2 * middle + right
        shift = 0.5 * (left - right) / curvature if curvature < 0 else 0.0
        frequency = freqs[index] + float(np.clip(shift, -0.5, 0.5)) * bin_width

        # Nebenmaxima direkt neben einer stärkeren Spitze sind derselbe Ton
        if any(abs(frequency - f) < 3 * bin_width for f, _ in peaks):
            continue

        peaks.append((frequency, float(middle)))

        if len(peaks) >= REFERENCE_TRACE_MAX_PEAKS:
            break

    return peaks


def call_traces(excess, frame_step, freqs, level=None):
    """
    Vom Rauschen bereinigter Verlauf des Rufs: je Frame die Frequenzen der
    Spitzen über dem Rauschteppich, zu Linien über die Zeit verbunden
    (Grundton und Obertöne getrennt). Kurze Stücke – Klicks, einzelne
    Rauschspitzen – fallen weg.

    excess: Pegel über dem Rauschteppich [Frames × Frequenzen].
    Rückgabe: Liste von (Frame-Indizes, Frequenzen in Hz, Pegel in dB).
    """

    excess = np.asarray(excess, dtype=np.float64)
    freqs = np.asarray(freqs, dtype=np.float64)

    if excess.ndim != 2 or excess.shape[0] == 0 or excess.shape[1] < 3:
        return []

    if level is None:
        level = trace_level(excess)

    # Tiefe Frequenzen (Wind, Verkehr) gehören nicht zum Ruf
    excess = np.where(freqs >= REFERENCE_MIN_FREQUENCY, excess, 0.0)

    bin_width = freqs[1] - freqs[0]
    max_gap = max(1, int(round(REFERENCE_TRACE_MAX_GAP_SECONDS / frame_step)))
    min_frames = max(3, int(math.ceil(REFERENCE_TRACE_MIN_SECONDS / frame_step)))

    finished, active = [], []

    for frame, column in enumerate(excess):

        peaks = _frame_peaks(column, level, freqs, bin_width)

        # Linien, die zu lange keine Fortsetzung hatten, abschließen
        still_active = []
        for track in active:
            (finished if frame - track["frames"][-1] > max_gap else still_active).append(track)
        active = still_active

        # Spitzen den nächstgelegenen Linien zuordnen (gierig, kleinster
        # Abstand zuerst). Erlaubt sind schnelle Frequenzsprünge, wie sie bei
        # steilen Rufen vorkommen – aber kein Wechsel zum nächsten Oberton.
        pairs = []
        for t, track in enumerate(active):
            last = track["freqs"][-1]
            frames = frame - track["frames"][-1]
            limit = frames * max(4 * bin_width, 0.12 * last)
            for p, (frequency, _strength) in enumerate(peaks):
                distance = abs(frequency - last)
                if distance <= limit:
                    pairs.append((distance, t, p))

        used_tracks, used_peaks = set(), set()
        for _distance, t, p in sorted(pairs):
            if t in used_tracks or p in used_peaks:
                continue
            used_tracks.add(t)
            used_peaks.add(p)
            track = active[t]
            track["frames"].append(frame)
            track["freqs"].append(peaks[p][0])
            track["levels"].append(peaks[p][1])

        for p, (frequency, strength) in enumerate(peaks):
            if p not in used_peaks:
                active.append({"frames": [frame], "freqs": [frequency], "levels": [strength]})

    finished.extend(active)
    traces = []

    for track in finished:

        frames = np.asarray(track["frames"])

        if frames[-1] - frames[0] + 1 < min_frames:
            continue

        values = np.asarray(track["freqs"])

        # Leicht glätten (3 Punkte), Enden bleiben
        if len(values) >= 3:
            values = values.copy()
            values[1:-1] = (values[:-2] + values[1:-1] + values[2:]) / 3

        traces.append((frames, values, np.asarray(track["levels"])))

    traces.sort(key=lambda trace: trace[0][0])
    return traces


class XenoCantoKeyDialog(QDialog):
    """Eingabe des kostenlosen xeno-canto-API-Schlüssels."""

    def __init__(self, key="", parent=None):
        super().__init__(parent)

        self.setWindowTitle("xeno-canto-API-Schlüssel")

        text = QLabel(
            "Für Referenzrufe braucht der Gegenhörer einen kostenlosen API-Schlüssel "
            "von xeno-canto:<br><br>"
            f'1. Unter <a href="{XENO_CANTO_ACCOUNT_URL}">xeno-canto.org/account</a> '
            "ein Konto anlegen bzw. anmelden.<br>"
            "2. Die E-Mail-Adresse bestätigen.<br>"
            "3. Den Schlüssel von der Kontoseite hier einfügen.<br><br>"
            "Der Schlüssel wird nur in den Einstellungen dieses Programms gespeichert."
        )
        text.setTextFormat(Qt.RichText)
        text.setOpenExternalLinks(True)
        text.setWordWrap(True)

        self.edit = QLineEdit(key)
        self.edit.setPlaceholderText("API-Schlüssel")
        self.edit.setMinimumWidth(360)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.edit)
        layout.addWidget(buttons)

    def key(self):
        return self.edit.text().strip()
