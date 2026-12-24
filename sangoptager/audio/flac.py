"""Pak et råt WAV-spor som FLAC, uden at miste en eneste sample.

Alle rå spor gemmes fra v1.19.0, og FLAC fylder omkring det halve af WAV.
WAV'en er originalen, så den slettes først, når FLAC-filen er læst tilbage og
viser sig at indeholde præcis de samme samples.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

from ..logsetup import log
from .mixdown import _NO_WINDOW, find_ffmpeg

_HASH = re.compile(r"MD5=([0-9a-f]{32})", re.IGNORECASE)
_TIMEOUT_S = 300
# BELOW_NORMAL_PRIORITY_CLASS: der pakkes, mens næste sang måske allerede
# optages, og den går forud
_LOW_PRIORITY = 0x00004000 if sys.platform == "win32" else 0


def _ffmpeg(args: list[str]) -> str:
    proc = subprocess.run(
        [find_ffmpeg(), "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
         *args],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=_TIMEOUT_S,
        creationflags=_NO_WINDOW | _LOW_PRIORITY)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[-500:]
                           or f"returkode {proc.returncode}")
    return proc.stdout.decode("ascii", "replace")


def _samples_md5(path: str) -> str:
    """MD5 af selve lyden som 16-bit PCM, uafhængigt af filformatet."""
    out = _ffmpeg(["-i", path, "-map", "0:a", "-c:a", "pcm_s16le",
                   "-f", "hash", "-hash", "md5", "-"])
    match = _HASH.search(out)
    if not match:
        raise RuntimeError(f"ingen kontrolsum for {os.path.basename(path)}")
    return match.group(1)


def pack_wav(wav: str) -> str:
    """Erstat mic.wav med mic.flac i samme mappe. Returnerer stien til den
    fil, der nu ligger der: går noget galt, er det stadig WAV'en."""
    flac = os.path.splitext(wav)[0] + ".flac"
    tmp = flac + ".del"
    try:
        _ffmpeg(["-i", wav, "-map", "0:a", "-c:a", "flac",
                 "-sample_fmt", "s16", "-f", "flac", tmp])
        if _samples_md5(tmp) != _samples_md5(wav):
            raise RuntimeError("lyden er ikke ens efter pakning")
        os.replace(tmp, flac)
        os.remove(wav)
        return flac
    except Exception as exc:
        log.warning("Kunne ikke pakke %s som FLAC, så WAV'en beholdes: %s",
                    os.path.basename(wav), exc)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return wav if os.path.isfile(wav) else flac
