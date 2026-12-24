"""Stemning af mikrofonen: hvor højt er der sunget, og hvad skal der gøres?

En guitarstemmer viser, om strengen er for lav, for høj eller passer. Her er
det mikrofonens MIC-knap, der stemmes: den sidder før A/D-omsætningen, og
drejes den for højt op, bliver toppene skåret af i mikrofonen. Det kan intet
bagefter rette op på.

Målet er, at det kraftigste sted i sangen har 9-18 dB op til loftet. Den, der
stemmer, synger sjældent helt så kraftigt som midt i en sang, så der skal være
plads. Under 18 dB er der stadig langt ned til mikrofonens egen støj, og
Auto-balancen løfter stemmen igen i mixet.

Modulet regner kun. Teksterne hører til i ui/.
"""

from __future__ import annotations

import collections
import enum
import math
from typing import NamedTuple

from .capture import Levels

# Zonen, der passer, målt på den højeste top i forhold til loftet
FITS_FROM_DB = -18.0
FITS_TO_DB = -9.0
# Skalaen er tre lige store felter: for lavt, passer, for højt
SCALE_FLOOR_DB = 2 * FITS_FROM_DB - FITS_TO_DB
# Under dette er der ikke sunget; det er rummet, der høres
VOICE_FLOOR_DB = -42.0
# Så meget skal niveauet over en grænse, før der skiftes tilbage. Ellers
# blinkede teksten, når der synges lige på grænsen
_HYSTERESIS_DB = 1.0
# Så længe skal niveauet have passet i alt, før stemningen er færdig
DONE_AFTER_S = 3.0


class Level(enum.IntEnum):
    QUIET = 0
    LOW = 1
    SLIGHTLY_LOW = 2
    FITS = 3
    HIGH = 4
    CLIPPING = 5


# Grænserne mellem QUIET, LOW, SLIGHTLY_LOW, FITS og HIGH
_LIMITS = (VOICE_FLOOR_DB, SCALE_FLOOR_DB, FITS_FROM_DB, FITS_TO_DB)


class Reading(NamedTuple):
    level: Level = Level.QUIET
    position: float = 0.0       # 0..1 på skalaen


class Advice(NamedTuple):
    level: Level = Level.QUIET
    position: float = 0.0
    done: bool = False          # niveauet har passet længe nok
    quiet_s: float = 0.0        # så længe er der ikke blevet sunget


def position(db: float) -> float:
    """Pladsen på skalaen: 0 = bunden, 1 = loftet, midterste tredjedel passer."""
    return min(1.0, max(0.0, 1.0 - db / SCALE_FLOOR_DB))


class LevelTracker:
    """Holder det kraftigste øjeblik i hold_s, så en vejrtrækning eller en
    stavelse ikke får måleren til at hoppe ned."""

    def __init__(self, hold_s: float):
        self._hold_s = hold_s
        self._recent: collections.deque[tuple[float, float]] = collections.deque()
        self._clip_until = -math.inf
        self._level = Level.QUIET

    def update(self, levels: Levels, now: float) -> Reading:
        ratio = levels.peak / levels.ceiling
        self._recent.append((now, 20 * math.log10(ratio) if ratio > 0
                             else -math.inf))
        while now - self._recent[0][0] > self._hold_s:
            self._recent.popleft()
        if levels.clipping:
            self._clip_until = now + self._hold_s
        if now < self._clip_until:
            # Afgøres før niveauet: er loftet først lige fundet, regnes de
            # ældre toppe stadig fra det gamle
            self._level = Level.CLIPPING
            return Reading(Level.CLIPPING, 1.0)
        db = max(value for _, value in self._recent)
        self._level = self._classify(db)
        if self._level is Level.QUIET:
            return Reading()
        return Reading(self._level, position(db))

    def _classify(self, db: float) -> Level:
        level = 0
        for i, limit in enumerate(_LIMITS):
            # Grænsen flyttes væk fra det, der vises lige nu
            if self._level == i:
                limit += _HYSTERESIS_DB
            elif self._level == i + 1:
                limit -= _HYSTERESIS_DB
            if db > limit:
                level = i + 1
        return Level(level)


class Tuner:
    """Stemningens forløb oven på måleren."""

    _HOLD_S = 1.5

    def __init__(self):
        self._tracker = LevelTracker(self._HOLD_S)
        self._last: float | None = None
        self._fits_s = 0.0
        self._quiet_since: float | None = None

    def update(self, levels: Levels, now: float) -> Advice:
        level, pos = self._tracker.update(levels, now)
        # Hakker UI'et, må den tabte tid ikke tælle med som sang, der passede
        step = 0.0 if self._last is None else min(now - self._last, 0.2)
        self._last = now
        if level is Level.FITS:
            self._fits_s += step
        elif level is not Level.QUIET:      # en vejrtrækning starter ikke forfra
            self._fits_s = 0.0
        if level is Level.QUIET:
            if self._quiet_since is None:
                self._quiet_since = now
        else:
            self._quiet_since = None
        return Advice(level, pos, self._fits_s >= DONE_AFTER_S,
                      0.0 if self._quiet_since is None else now - self._quiet_since)
