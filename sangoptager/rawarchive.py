"""Arkiv af de rå spor efter gem — appens "sorte boks".

Lyder en gemt optagelse skæv, kan den re-mixes fra de rå spor her (med
justeret offset/balance) i stedet for at skulle synges om, og den kan sendes
med, når en dårlig optagelse rapporteres (report.py).

Fra v1.19.0 gemmes alle optagelser. Før blev kun de nyeste 10 gemt, i højst 14
dage, og så var de rå spor ofte væk, når nogen opdagede, at en sang lød skævt.
De pakkes som FLAC, som fylder omkring det halve uden at ændre lyden. Der
slettes kun, når disken er ved at være fuld (MIN_FREE_BYTES), og så de ældste
først: en fuld systemdisk er værre for brugeren end et mistet råspor.

Fejler et gem, kopieres sporene hertil med det samme under et navn med
UNSAVED_MARK. De kopier slettes aldrig automatisk: de er måske det eneste
sted, sangen findes, hvis appen lukkes, før nogen opdager fejlen.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from .audio.flac import pack_wav
from .logsetup import log
from .settings import _config_dir

# Så meget plads lader arkivet være fri på disken
MIN_FREE_BYTES = 10 * 1024 ** 3

# Forsøg på at flytte sporene til arkivet, og pausen imellem
_MOVE_ATTEMPTS = 4
_MOVE_PAUSE_S = 0.5

# Står i mappenavnet på kopier af sange, der ikke blev gemt som MP3
UNSAVED_MARK = "IKKE GEMT"
# Ligger i mappen, når optagelsen er rapporteret, med datoen som indhold
REPORTED_FILENAME = "rapporteret.txt"

INFO_FILENAME = "info.json"
_TRACK_ENDINGS = (".wav", ".flac")
_FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_(.*)$", re.DOTALL)
_TIME_FORMAT = "%Y-%m-%d_%H-%M-%S"


def raw_archive_dir() -> str:
    return os.path.join(_config_dir(), "raa_spor")


def _move_all(tracks: list[str], dest: str) -> None:
    """Flyt alle sporene eller ingen af dem."""
    moved = []
    try:
        for path in tracks:
            target = os.path.join(dest, os.path.basename(path))
            shutil.move(path, target)
            moved.append((path, target))
    except OSError:
        for path, target in moved:
            shutil.move(target, path)
        raise


def archive_recording(mic_path: str | None, loop_path: str | None,
                      name: str, info: dict) -> str | None:
    """Flyt rå spor + info.json til arkivet. Returnerer mappen.

    None betyder, at sporene ligger, hvor de lå, og at kalderen ikke må slette
    dem. Et antivirusprogram kan holde filerne et øjeblik, lige når de er
    skrevet, så der prøves et par gange."""
    tracks = [p for p in (mic_path, loop_path) if p and os.path.isfile(p)]
    if not tracks:
        return None
    dest = os.path.join(raw_archive_dir(), name)
    for attempt in range(1, _MOVE_ATTEMPTS + 1):
        try:
            os.makedirs(dest, exist_ok=True)
            _move_all(tracks, dest)
            break
        except OSError as exc:
            log.warning("Kunne ikke arkivere rå spor (forsøg %d af %d): %s",
                        attempt, _MOVE_ATTEMPTS, exc)
            if attempt == _MOVE_ATTEMPTS:
                try:
                    os.rmdir(dest)      # kun hvis den er tom
                except OSError:
                    pass
                return None
            time.sleep(_MOVE_PAUSE_S)
    try:
        with open(os.path.join(dest, INFO_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=2, ensure_ascii=False)
    except OSError as exc:
        # Sporene er det vigtige, og de er på plads
        log.warning("Kunne ikke skrive %s i arkivet: %s", INFO_FILENAME, exc)
    return dest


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
        with open(os.path.join(dest, INFO_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=2, ensure_ascii=False)
        return dest
    except OSError as exc:
        log.error("Kunne ikke kopiere de rå spor af en ikke-gemt sang: %s", exc)
        return None


def pack_tracks(folder: str) -> None:
    """Pak WAV-sporene i en arkivmappe som FLAC. Går det galt, eller lukkes
    computeren midt i det, ligger WAV-filen der stadig."""
    for name in sorted(os.listdir(folder)):
        if name.endswith(".wav"):
            pack_wav(os.path.join(folder, name))


def _free_bytes(path: str) -> int:
    return shutil.disk_usage(path).free


def prune_archive() -> None:
    """Slet de ældste optagelser, men kun mens der er for lidt plads på
    disken. Den nyeste og kopier af ikke-gemte sange bliver altid liggende, og
    mapper, appen ikke selv har lavet, røres ikke."""
    root = raw_archive_dir()
    try:
        # Mappenavnet begynder med dato og tid, så det sorterer efter alder.
        # Mappens egen dato duer ikke: den ændrer sig, når sporene pakkes
        folders = sorted(entry.name for entry in os.scandir(root)
                         if entry.is_dir() and _FOLDER.match(entry.name)
                         and UNSAVED_MARK not in entry.name)
        for name in folders[:-1]:
            if _free_bytes(root) >= MIN_FREE_BYTES:
                return
            folder = os.path.join(root, name)
            shutil.rmtree(folder, ignore_errors=True)
            log.warning("Under %d GB fri på disken. Rå spor %s: %s",
                        MIN_FREE_BYTES // 1024 ** 3,
                        "kunne ikke slettes" if os.path.isdir(folder)
                        else "slettet", name)
    except FileNotFoundError:
        return
    except OSError as exc:
        log.warning("Kunne ikke rydde op i de rå spor: %s", exc)


@dataclass(frozen=True)
class Recording:
    """Én optagelse i arkivet."""

    path: str
    title: str
    when: datetime.datetime
    unsaved: bool = False               # blev aldrig gemt som MP3
    reported: str = ""                  # dato for sidste rapport
    size: int = 0
    info: dict = field(default_factory=dict, compare=False)

    @property
    def tracks(self) -> list[str]:
        return [os.path.join(self.path, name)
                for name in sorted(os.listdir(self.path))
                if name.endswith(_TRACK_ENDINGS)]


def _read(folder: str, name: str) -> str:
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            return fh.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _recording(entry: os.DirEntry) -> Recording | None:
    match = _FOLDER.match(entry.name)
    if not match or not entry.is_dir():
        return None
    try:
        when = datetime.datetime.strptime(match.group(1), _TIME_FORMAT)
    except ValueError:
        return None
    files = [f for f in os.scandir(entry.path) if f.is_file()]
    if not any(f.name.endswith(_TRACK_ENDINGS) for f in files):
        return None
    try:
        info = json.loads(_read(entry.path, INFO_FILENAME))
    except ValueError:
        info = {}
    if not isinstance(info, dict):
        info = {}
    title = str(info.get("titel") or "") or match.group(2).replace(f" ({UNSAVED_MARK})", "")
    return Recording(entry.path, title, when, UNSAVED_MARK in entry.name,
                     _read(entry.path, REPORTED_FILENAME),
                     sum(f.stat().st_size for f in files), info)


def iter_recordings() -> Iterator[Recording]:
    """Optagelserne i arkivet, nyeste først. Hver mappe læses først, når der er
    brug for den: arkivet vokser med hver sang, og listen skal åbne lige
    hurtigt om et år."""
    try:
        # Navnet begynder med dato og tid, så det sorterer efter alder
        entries = sorted(os.scandir(raw_archive_dir()),
                         key=lambda e: e.name, reverse=True)
    except OSError:
        return              # intet arkiv endnu
    for entry in entries:
        try:
            rec = _recording(entry)
        except OSError as exc:
            log.warning("Kunne ikke læse %s i arkivet: %s", entry.name, exc)
            continue
        if rec is not None:
            yield rec


def list_recordings() -> list[Recording]:
    return list(iter_recordings())


def archive_size() -> tuple[int, int]:
    """(antal optagelser, bytes) i arkivet."""
    recs = list_recordings()
    return len(recs), sum(r.size for r in recs)
