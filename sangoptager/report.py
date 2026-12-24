"""Rapportér en dårlig optagelse: læg alt, der skal til for at finde fejlen,
i en mappe i sync-mappen.

Appen sender ikke selv noget. Synkroniseringen, der i forvejen flytter
sangene, tager rapporten med, så der er hverken en server, en konto eller en
adgangskode, der kan holde op med at virke. Rapporten rummer brugerens sang og
må derfor aldrig ende i GitHub-repoet, som er offentligt.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sys

from . import __version__
from .library import sanitize_title
from .logsetup import log
from .rawarchive import (
    INFO_FILENAME,
    REPORTED_FILENAME,
    Recording,
    tracks_lock,
)
from .settings import _config_dir

REPORTS_DIRNAME = "_rapporter"
# En tom .ndignore får Navidrome til at springe mappen over. Ellers dukkede
# de rå spor op i musikbiblioteket som sange
_IGNORE_FILENAME = ".ndignore"
# Det samme som rapport.txt, men til et program. Listen over filer er med,
# fordi synkroniseringen sender dem i tilfældig rækkefølge: først når alle
# ligger der i fuld størrelse, er rapporten nået frem
DATA_FILENAME = "rapport.json"
# Lægges i rapportens mappe af den, der har set på den, og vises ud for sangen
REPLY_FILENAME = "svar.txt"
_REPLY_MAX = 300

REASONS = (
    "Lyden er forvrænget",
    "Stemmen er for lav",
    "Melodien er for lav",
    "Stemme og melodi følges ikke ad",
)


class ReportError(RuntimeError):
    """Rapporten blev ikke lagt i sync-mappen."""


def _text(rec: Recording, reasons: list[str], note: str,
          now: datetime.datetime, missing: list[str]) -> str:
    lines = [f"Sang:        {rec.title}",
             f"Optaget:     {rec.when:%Y-%m-%d %H:%M:%S}",
             f"Rapporteret: {now:%Y-%m-%d %H:%M:%S}",
             f"Version:     {__version__}", "", "Hvad var galt:"]
    lines += [f"- {reason}" for reason in reasons] or ["- (intet valgt)"]
    if note:
        lines += ["", "Kommentar:", note]
    if missing:
        lines += ["", "Kunne ikke komme med:"] + [f"- {m}" for m in missing]
    return "\n".join(lines) + "\n"


def _system() -> str:
    # Ikke platform.platform(): den spørger WMI på Windows, som kan hænge eller
    # fejle, og en rapport må ikke gå tabt på et versionsnummer
    if sys.platform == "win32":
        return "Windows " + ".".join(map(str, sys.getwindowsversion()[:3]))
    return sys.platform


def _data(rec: Recording, reasons: list[str], note: str, output_dir: str,
          now: datetime.datetime, missing: list[str], dest: str) -> dict:
    try:
        # Hvor den rettede sang skal lægges, set fra sync-mappens rod
        song = os.path.relpath(str(rec.info["destination"]), output_dir)
        song = None if song.startswith("..") else song.replace(os.sep, "/")
    except (KeyError, ValueError):
        song = None         # aldrig gemt, eller på et andet drev
    return dict(
        format=1, sang=rec.title, optaget=f"{rec.when:%Y-%m-%dT%H:%M:%S}",
        rapporteret=f"{now:%Y-%m-%dT%H:%M:%S}", version=__version__,
        system=_system(), grunde=reasons, kommentar=note, mp3=song,
        mangler=missing,
        filer={e.name: e.stat().st_size for e in os.scandir(dest)})


def read_reply(rec: Recording, output_dir: str) -> str:
    """Svaret på den sidste rapport om optagelsen, eller ""."""
    if not rec.report or os.path.basename(rec.report) != rec.report:
        return ""
    try:
        with open(os.path.join(output_dir, REPORTS_DIRNAME, rec.report,
                               REPLY_FILENAME), encoding="utf-8-sig") as fh:
            return " ".join(fh.read(4 * _REPLY_MAX).split())[:_REPLY_MAX]
    except (OSError, UnicodeDecodeError):
        return ""


def write_report(rec: Recording, reasons: list[str], note: str,
                 output_dir: str, now: datetime.datetime | None = None) -> str:
    """Læg rapporten i sync-mappen og returnér dens mappe.

    Kaster ReportError, hvis de rå spor eller teksten ikke kunne lægges der;
    så er den halve mappe fjernet igen. Mangler MP3'en eller loggen, står det
    i rapporten i stedet.
    """
    now = now or datetime.datetime.now()
    if not os.path.isdir(output_dir):
        # Oprettes ikke: er drevet ikke tilsluttet, ville rapporten ende et
        # sted, som intet synkroniserer
        raise ReportError(f"Sync-mappen findes ikke: {output_dir}")
    root = os.path.join(output_dir, REPORTS_DIRNAME)
    name = f"{now:%Y-%m-%d_%H-%M-%S}_{sanitize_title(rec.title) or 'uden navn'}"
    dest = os.path.join(root, name)
    made = False
    try:
        with tracks_lock:
            tracks = rec.tracks
            if not tracks:
                raise ReportError("De rå spor findes ikke længere.")
            os.makedirs(root, exist_ok=True)
            with open(os.path.join(root, _IGNORE_FILENAME), "a",
                      encoding="utf-8"):
                pass
            os.makedirs(dest)
            made = True
            for path in tracks:
                shutil.copy2(path, dest)

        missing = []
        mp3 = rec.info.get("destination")
        extras = [(os.path.join(rec.path, INFO_FILENAME), "info.json"),
                  (os.path.join(_config_dir(), "app.log"), "app.log")]
        if not rec.unsaved:
            extras.append((str(mp3 or ""), "MP3-filen"))
        for path, label in extras:
            try:
                shutil.copy2(path, dest)
            except OSError as exc:
                missing.append(f"{label} ({exc.strerror or exc})")
        with open(os.path.join(dest, "rapport.txt"), "w", encoding="utf-8") as fh:
            fh.write(_text(rec, reasons, note.strip(), now, missing))
        data = _data(rec, reasons, note.strip(), output_dir, now, missing, dest)
        with open(os.path.join(dest, DATA_FILENAME), "w",
                  encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
    except (OSError, ReportError) as exc:
        if made:
            shutil.rmtree(dest, ignore_errors=True)
        log.error("Rapporten om '%s' kunne ikke laves: %s", rec.title, exc)
        raise ReportError(str(exc)) from exc
    try:
        with open(os.path.join(rec.path, REPORTED_FILENAME), "w",
                  encoding="utf-8") as fh:
            fh.write(f"{now:%Y-%m-%d}\n{name}")
    except OSError as exc:
        log.warning("Kunne ikke notere, at optagelsen er rapporteret: %s", exc)
    log.info("Dårlig optagelse rapporteret: '%s' (%s) → %s", rec.title,
             ", ".join(reasons) or "intet valgt", dest)
    return dest
