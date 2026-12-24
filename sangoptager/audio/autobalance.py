"""Automatisk lydbalance: læg stemmen et fast stykke over melodien dér, hvor
der synges.

Stemmen og melodien optages hver for sig, og forholdet mellem dem afhænger
af ting, appen ikke styrer: hvor tæt på mikrofonen der synges, mikrofonens
niveau og hvor højt videoen spiller i Windows. På ni rigtige optagelser med
den samme balance (0,50) lå stemmen fra +2,3 til +14,1 LU over melodien i de
sungne afsnit. Ved lytning lød det rigtigt omkring +6 LU: lavere end det
druknede stemmen, højere end det forsvandt melodien.

Der måles kun dér, hvor der synges. Hele sangens integrerede lydstyrke duer
ikke: et langt instrumentalt intro eller outro trækker melodiens tal op, og
så ville stemmen blive skruet for meget op. I stedet bruges den momentane
lydstyrke (400 ms-blokke hver 100 ms, ebur128 framelog) for begge spor. De
blokke, hvor stemmesporet er over sin egen relative gate (BS.1770: 10 LU
under gennemsnittet af blokkene over -70 LUFS), regnes som sang, og
forholdet regnes over de sungne blokke, hvor melodien også spiller.

Stemmen måles, som den lægges i mixet: midlet til mono og lagt med fuld
styrke i begge kanaler. Det måler 3 dB højere end den samme stemme i mono,
og målet på +6 LU er sat i den skala.

Resultatet er én fast forskydning for hele sangen. Balancen ændres aldrig
undervejs, så en sang med store udsving (et stille vers og et højt omkvæd i
melodien) rammes kun i gennemsnit.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

# Stemmen så mange LU over melodien i de sungne afsnit. Fundet ved lytning
TARGET_LU = 6.0
# Største flytning nedad. På de ni optagelser skulle der højst flyttes godt
# 8 dB. Ved en større forskel flyttes der kun så meget. Er melodien bare
# skruet langt ned i Windows, kommer den stadig det meste af vejen op. Er der
# noget galt med et af sporene (forkert kilde, slukket mikrofon), bliver det
# højst 12 dB værre, og gem-dialogens advarsler om stille spor gælder stadig.
# At opgive helt (ingen flytning) ville ramme det første, sandsynlige
# tilfælde hårdest: en sang som den, hvor stemmen lå 14 LU over melodien
MAX_DOWN_DB = 12.0
# Største flytning opad. Højere end nedad fra v1.19.0: når mikrofonen er
# stemt, ligger stemmen 9-18 dB under loftet i stedet for lige i det, altså
# en del lavere mod melodien end på de ni optagelser. Med 12 dB kunne den
# ende med ikke at nå op over melodien
MAX_UP_DB = 20.0
# ebur128 melder én blok hver 100 ms
FRAME_S = 0.1
# Mindre sang end dette er for lidt at måle et forhold på
MIN_SUNG_S = 5.0
# BS.1770-gates
ABS_GATE_LUFS = -70.0
REL_GATE_LU = 10.0
# Melodien skal spille i mindst så stor en del af de sungne blokke. Ellers er
# det a cappella, og et forhold til en melodi, der ikke er der, giver ingen
# mening
MIN_MELODY_SHARE = 0.5


@dataclass(frozen=True)
class AutoResult:
    """shift_db: så mange dB skal stemmen flyttes op i forhold til melodien
    (negativ = ned). None = auto kunne ikke bestemme noget; reason siger
    hvorfor, og balancen bruges uændret."""

    shift_db: float | None
    voice_over_melody_lu: float | None
    sung_s: float
    reason: str = ""
    capped: bool = False


def _energy_mean(values: Iterable[float]) -> float:
    """Lydstyrken af gennemsnittet af blokkenes energi (ikke af tallene i
    LUFS). nan springes over; -inf er stilhed og tæller med som nul."""
    energies = [10 ** (v / 10) for v in values if not math.isnan(v)]
    if not energies:
        return -math.inf
    mean = sum(energies) / len(energies)
    return 10 * math.log10(mean) if mean > 0 else -math.inf


def measure_shift(voice: Sequence[float], melody: Sequence[float],
                  target_lu: float = TARGET_LU) -> AutoResult:
    """Forskydningen ud fra den momentane lydstyrke af hvert spor, blok for
    blok. Sporene starter samtidig (optagelsen sørger for det), så blok i i
    det ene hører sammen med blok i i det andet."""
    n = min(len(voice), len(melody))
    voice, melody = voice[:n], melody[:n]

    gated = [v for v in voice if v > ABS_GATE_LUFS]
    if not gated:
        return AutoResult(None, None, 0.0, "stemmesporet er stille")
    threshold = max(ABS_GATE_LUFS, _energy_mean(gated) - REL_GATE_LU)
    sung = [i for i in range(n) if voice[i] > threshold]
    sung_s = len(sung) * FRAME_S
    if sung_s < MIN_SUNG_S:
        return AutoResult(None, None, sung_s,
                          f"kun {sung_s:.1f} s sang at måle på")

    # Forholdet regnes kun, hvor melodien også spiller. Forsvinder den et
    # stykke (lyden skiftede til Bluetooth, videoen blev sat på pause), ville
    # de stille blokke ellers tælle som en svagere melodi, og stemmen blive
    # skruet ned i hele sangen. På de ni optagelser er der ingen forskel:
    # melodien var aldrig stille under sang
    both = [i for i in sung if melody[i] > ABS_GATE_LUFS]
    if len(both) < MIN_MELODY_SHARE * len(sung):
        return AutoResult(None, None, sung_s,
                          "melodien er stille, mens der synges")

    diff = (_energy_mean(voice[i] for i in both)
            - _energy_mean(melody[i] for i in both))
    shift = target_lu - diff
    limited = max(-MAX_DOWN_DB, min(MAX_UP_DB, shift))
    return AutoResult(limited, diff, sung_s, capped=limited != shift)


# ── Balance ↔ dB ────────────────────────────────────────────────────────────
#
# balance_gains i mixdown er equal-power: stemme = sin(b·π/2), melodi =
# cos(b·π/2). Forholdet mellem dem er tan(b·π/2), så en balance svarer til en
# bestemt forskydning i dB, og omvendt.

def balance_offset_db(balance: float) -> float:
    """Hvor mange dB stemmen ligger over neutral (0,50) ved denne balance.
    ±inf ved 0 og 1, hvor det ene spor er helt væk."""
    if balance <= 0.0:
        return -math.inf
    if balance >= 1.0:
        return math.inf
    return 20 * math.log10(math.tan(balance * math.pi / 2))


def balance_for_offset(offset_db: float) -> float:
    return 2 / math.pi * math.atan(10 ** (offset_db / 20))


def apply_shift(balance: float, shift_db: float | None) -> float:
    """Balancen, der giver brugerens valg plus auto-forskydningen. Skyderen
    er dermed finjustering omkring det, auto fandt. Står skyderen helt ude
    (kun stemme eller kun melodi), er det et bevidst valg, som auto ikke
    rører."""
    if shift_db is None or not 0.0 < balance < 1.0:
        return balance
    return balance_for_offset(balance_offset_db(balance) + shift_db)


# ── ffmpeg-output ───────────────────────────────────────────────────────────

# En linje pr. blok fra ebur128 med framelog=verbose (kræver -loglevel
# verbose), fx:
# [ebur128@stemme @ 0x55d…] t: 1.29998    TARGET:-23 LUFS    M: -18.7 S:…
_FRAME = re.compile(r"^\[ebur128@(\w+) @ [^\]]*\] t:\s*\S+\s.*?\bM:\s*(\S+)",
                    re.MULTILINE)


def parse_framelog(stderr: str) -> dict[str, list[float]]:
    """Den momentane lydstyrke pr. blok for hver navngiven måler, i rækkefølge."""
    frames: dict[str, list[float]] = {}
    for m in _FRAME.finditer(stderr):
        try:
            value = float(m.group(2))
        except ValueError:
            continue
        frames.setdefault(m.group(1), []).append(value)
    return frames
