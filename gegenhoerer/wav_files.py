# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""WAV-Dateien suchen und neu zuordnen."""

import os
import re
import stat

from .system import IS_WINDOWS


# ============================================================
# WAV-Dateien suchen / neu zuordnen
# ============================================================

def split_path_parts(path):
    """Pfad in Bestandteile zerlegen (macOS-, Linux- und Windows-Pfade)."""

    return [part for part in re.split(r"[\\/]+", str(path)) if part]


# Ordner, die Windows bzw. macOS selbst auf Speicherkarten anlegen
SYSTEM_DIRECTORIES = {"system volume information", "$recycle.bin", "found.000"}


def is_hidden_directory(parent, name):
    """
    Versteckter Ordner: Name mit Punkt (macOS, Linux), Windows-Attribut
    „versteckt“/„System“ oder ein bekannter Systemordner wie
    „System Volume Information“ auf der Speicherkarte.
    """

    if name.startswith(".") or name.lower() in SYSTEM_DIRECTORIES:
        return True

    if IS_WINDOWS:
        try:
            attributes = os.stat(os.path.join(parent, name)).st_file_attributes
        except (OSError, AttributeError):
            return False
        return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))

    return False


def file_missing(path):
    return bool(path) and not os.path.exists(path)


def build_wav_index(root, max_depth=None):
    """
    Durchsucht einen Ordner rekursiv nach WAV-Dateien.

    Rückgabe: {dateiname_klein: [voller_pfad, ...]}
    """

    index = {}

    if not root or not os.path.isdir(root):
        return index

    root = os.path.abspath(root)
    root_depth = root.rstrip(os.sep).count(os.sep)

    for directory, subdirs, files in os.walk(root):

        # Versteckte Ordner überspringen
        subdirs[:] = [d for d in subdirs if not is_hidden_directory(directory, d)]

        if max_depth is not None:
            if directory.rstrip(os.sep).count(os.sep) - root_depth >= max_depth:
                subdirs[:] = []

        for name in files:
            if name.lower().endswith(".wav"):
                index.setdefault(name.lower(), []).append(os.path.join(directory, name))

    return index


def find_in_wav_index(original_path, index):
    """
    Passende Datei im Index zu einem nicht vorhandenen Pfad finden.

    Gibt es mehrere Dateien mit gleichem Namen, gewinnt die mit den meisten
    übereinstimmenden Ordnernamen am Pfadende (z. B. .../MOTTE1/20260227/x.WAV).
    """

    parts = [p.lower() for p in split_path_parts(original_path)]

    if not parts:
        return None

    candidates = index.get(parts[-1])

    if not candidates:
        return None

    if len(candidates) == 1:
        return candidates[0]

    def score(candidate):
        count = 0
        for a, b in zip(reversed(parts), reversed(split_path_parts(candidate))):
            if a != b.lower():
                break
            count += 1
        return count

    return max(candidates, key=score)
