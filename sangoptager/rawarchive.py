"""Arkiv af de rå spor efter gem — appens "sorte boks".

Lyder en gemt optagelse skæv, kan den re-mixes fra de rå spor her (med
justeret offset/balance) i stedet for at skulle synges om. Arkivet beskæres
automatisk: de nyeste 10 optagelser, højst 14 dage gamle.

Fejler et gem, kopieres sporene hertil med det samme under et navn med
UNSAVED_MARK. De kopier beskæres aldrig automatisk: de er måske det eneste
sted, sangen findes, hvis appen lukkes, før nogen opdager fejlen.
"""

from __future__ import annotations

import json
import os
import shutil
import time

from .logsetup import log
from .settings import _config_dir

KEEP_COUNT = 10
KEEP_DAYS = 14

# Står i mappenavnet på kopier af sange, der ikke blev gemt som MP3
UNSAVED_MARK = "IKKE GEMT"


def raw_archive_dir() -> str:
    return os.path.join(_config_dir(), "raa_spor")


def archive_recording(mic_path: str | None, loop_path: str | None,
                      name: str, info: dict) -> str | None:
    """Flyt rå spor + info.json til arkivet. Returnerer mappen (eller None)."""
    tracks = [p for p in (mic_path, loop_path) if p and os.path.isfile(p)]
    if not tracks:
        return None
    dest = os.path.join(raw_archive_dir(), name)
    try:
        os.makedirs(dest, exist_ok=True)
        for path in tracks:
            shutil.move(path, os.path.join(dest, os.path.basename(path)))
        with open(os.path.join(dest, "info.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=2, ensure_ascii=False)
        return dest
    except OSError as exc:
        log.warning("Kunne ikke arkivere rå spor: %s", exc)
        return None


def copy_unsaved(mic_path: str | None, loop_path: str | None,
                 name: str, info: dict) -> str | None:
    """Kopiér rå spor + info.json til arkivet efter et fejlet gem.

    Kopi, ikke flyt: den ventende optagelse i temp-mappen skal stadig kunne
    gemmes igen. Returnerer mappen (eller None).
    """
    tracks = [p for p in (mic_path, loop_path) if p and os.path.isfile(p)]
    if not tracks:
        return None
    dest = os.path.join(raw_archive_dir(), f"{name} ({UNSAVED_MARK})")
    try:
        os.makedirs(dest, exist_ok=True)
        for path in tracks:
            shutil.copy2(path, os.path.join(dest, os.path.basename(path)))
        with open(os.path.join(dest, "info.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=2, ensure_ascii=False)
        return dest
    except OSError as exc:
        log.error("Kunne ikke kopiere de rå spor af en ikke-gemt sang: %s", exc)
        return None


def prune_archive() -> None:
    """Behold de nyeste KEEP_COUNT mapper, og intet ældre end KEEP_DAYS.
    Kopier af ikke-gemte sange tæller ikke med og slettes aldrig her."""
    root = raw_archive_dir()
    if not os.path.isdir(root):
        return
    entries = []
    for entry in os.listdir(root):
        path = os.path.join(root, entry)
        if os.path.isdir(path) and UNSAVED_MARK not in entry:
            entries.append((os.path.getmtime(path), path))
    entries.sort(reverse=True)

    cutoff = time.time() - KEEP_DAYS * 86400
    for index, (mtime, path) in enumerate(entries):
        if index >= KEEP_COUNT or mtime < cutoff:
            shutil.rmtree(path, ignore_errors=True)
            log.info("Rå-spor-arkiv beskåret: %s", os.path.basename(path))
