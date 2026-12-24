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
import filecmp
import itertools
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from .audio.flac import pack_wav
from .logsetup import log
from .settings import _config_dir

# Så meget plads lader arkivet være fri på disken
MIN_FREE_BYTES = 10 * 1024 ** 3

# Forsøg på at lægge sporene i arkivet, og pausen imellem
_ATTEMPTS = 6
_PAUSE_S = 0.5
# Foran navnet på en mappe, der ikke er færdig. Originalerne ligger stadig i
# temp-mappen, så den kan altid slettes
_UNFINISHED = "undervejs_"

# Står i mappenavnet på kopier af sange, der ikke blev gemt som MP3
UNSAVED_MARK = "IKKE GEMT"
# Ligger i mappen, når optagelsen er rapporteret. Første linje er datoen, anden
# linje navnet på rapportens mappe, så et svar kan findes igen
REPORTED_FILENAME = "rapporteret.txt"

INFO_FILENAME = "info.json"
_TRACK_ENDINGS = (".wav", ".flac")
_FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_(.*)$", re.DOTALL)
_TIME_FORMAT = "%Y-%m-%d_%H-%M-%S"


# Holdes, mens en fil pakkes, og mens en rapport kopierer sporene. Pakningen
# sletter WAV-filen til sidst, og det må ikke ske midt i en kopi
tracks_lock = threading.Lock()


def raw_archive_dir() -> str:
    return os.path.join(_config_dir(), "raa_spor")


def _store(mic_path: str | None, loop_path: str | None, name: str,
           info: dict) -> str | None:
    """Læg en kopi af sporene + info.json i arkivet. Returnerer mappen.

    Alt lægges først i en mappe, som resten af appen ikke ser, og den omdøbes,
    når begge spor er kontrolleret. Så findes optagelsen enten hel i arkivet
    eller slet ikke, også hvis strømmen går midt i det. Originalerne røres
    ikke: sporene blev engang flyttet et ad gangen, og gik det galt imellem de
    to, lå de hver sit sted, og næste optagelse slettede det ene.

    None betyder, at intet er arkiveret, og at originalerne ikke må slettes.
    """
    tracks = [p for p in (mic_path, loop_path) if p and os.path.isfile(p)]
    if not tracks:
        return None
    dest = os.path.join(raw_archive_dir(), name)
    unfinished = os.path.join(raw_archive_dir(), _UNFINISHED + name)
    copied = False
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            if not copied:
                shutil.rmtree(unfinished, ignore_errors=True)
                os.makedirs(unfinished)
                for path in tracks:
                    target = os.path.join(unfinished, os.path.basename(path))
                    shutil.copy2(path, target)
                    if not filecmp.cmp(path, target, shallow=False):
                        raise OSError(f"kopien af {path} er ikke ens")
                _write_info(unfinished, info)
                copied = True
            os.rename(unfinished, dest)
            return dest
        except OSError as exc:
            # Et antivirusprogram kan holde filerne et øjeblik, lige når de er
            # skrevet, og så kan mappen ikke omdøbes på Windows
            log.warning("Kunne ikke arkivere rå spor (forsøg %d af %d): %s",
                        attempt, _ATTEMPTS, exc)
            if attempt < _ATTEMPTS:
                time.sleep(_PAUSE_S)
    shutil.rmtree(unfinished, ignore_errors=True)
    return None


def _write_info(folder: str, info: dict) -> None:
    try:
        with open(os.path.join(folder, INFO_FILENAME), "w",
                  encoding="utf-8") as fh:
            json.dump(info, fh, indent=2, ensure_ascii=False)
    except OSError as exc:
        # Sporene er det vigtige
        log.warning("Kunne ikke skrive %s i arkivet: %s", INFO_FILENAME, exc)


def archive_recording(mic_path: str | None, loop_path: str | None,
                      name: str, info: dict) -> str | None:
    """Læg sporene af en gemt sang i arkivet. Se _store."""
    return _store(mic_path, loop_path, name, info)


def copy_unsaved(mic_path: str | None, loop_path: str | None,
                 name: str, info: dict) -> str | None:
    """Kopiér de rå spor til arkivet efter et fejlet gem. Den ventende
    optagelse i temp-mappen skal stadig kunne gemmes igen. Se _store."""
    return _store(mic_path, loop_path, f"{name} ({UNSAVED_MARK})", info)


def pack_tracks(folder: str) -> None:
    """Pak WAV-sporene i en arkivmappe som FLAC. Går det galt, eller lukkes
    computeren midt i det, ligger WAV-filen der stadig."""
    for name in sorted(os.listdir(folder)):
        if name.endswith(".wav"):
            with tracks_lock:
                pack_wav(os.path.join(folder, name))


def _free_bytes(path: str) -> int:
    return shutil.disk_usage(path).free


def prune_archive() -> None:
    """Slet de ældste optagelser, men kun mens der er for lidt plads på
    disken. Den nyeste og kopier af ikke-gemte sange bliver altid liggende, og
    mapper, appen ikke selv har lavet, røres ikke."""
    root = raw_archive_dir()
    try:
        for entry in os.scandir(root):
            if entry.is_dir() and entry.name.startswith(_UNFINISHED):
                shutil.rmtree(entry.path, ignore_errors=True)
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
    report: str = ""                    # navnet på dens mappe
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
    reported, _, report = _read(entry.path, REPORTED_FILENAME).partition("\n")
    return Recording(entry.path, title, when, UNSAVED_MARK in entry.name,
                     reported.strip(), report.strip(),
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


def pack_leftover() -> None:
    """Pak den nyeste optagelse, der stadig ligger som WAV. Lukkes appen lige
    efter et gem, når pakningen ikke at blive færdig, og den tages så her efter
    næste sang. Kun én ad gangen, og kun blandt de seneste."""
    for rec in itertools.islice(iter_recordings(), 30):
        if not rec.unsaved and any(t.endswith(".wav") for t in rec.tracks):
            pack_tracks(rec.path)
            return


def list_recordings() -> list[Recording]:
    return list(iter_recordings())


def archive_size() -> tuple[int, int]:
    """(antal optagelser, bytes) i arkivet."""
    recs = list_recordings()
    return len(recs), sum(r.size for r in recs)
