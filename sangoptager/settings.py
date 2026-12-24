"""Indstillinger gemt som JSON i brugerens app-data-mappe.

Windows: %APPDATA%\\Sangoptager\\config.json
macOS/Linux (udvikling): ~/.config/sangoptager/config.json
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field

# Samme logger som logsetup.log. logsetup importerer selv herfra, så den kan
# ikke importeres omvendt
_log = logging.getLogger("sangoptager")


def _config_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
        return os.path.join(base, "Sangoptager")
    return os.path.join(os.path.expanduser("~"), ".config", "sangoptager")


def _default_output_dir() -> str:
    if sys.platform == "win32":
        return os.path.join(os.path.expanduser("~"), "Nextcloud", "Sange")
    return os.path.join(os.path.expanduser("~"), "Sange")


@dataclass
class Settings:
    output_dir: str = field(default_factory=_default_output_dir)
    artist: str = "Far"
    balance: float = 0.5  # 0 = kun melodi, 1 = kun mikrofon
    mic_device: str | None = None   # None = systemets standard
    loop_device: str | None = None  # None = standard-højttaler
    window_geometry: str = ""       # QMainWindow.saveGeometry() som hex
    normalize: bool = True          # EBU R128 loudness-normalisering ved gem
    # Auto-balance: mixet lægger selv stemmen over melodien (se
    # audio/autobalance.py), og balance er finjustering omkring det. Også
    # slået til for en config fra før v1.18.0, der ikke har nøglen
    auto_balance: bool = True
    # Sidste gang mikrofonen blev stemt: dato (ÅÅÅÅ-MM-DD) og hvilken mikrofon
    tuned_on: str = ""
    tuned_mic: str = ""
    # Mikrofonens loft (se audio/capture.Levels), og hvilken mikrofon det er
    # fundet på
    mic_ceiling: float = 1.0
    ceiling_mic: str = ""
    # Sat, når stemmen er blevet forvrænget siden sidste stemning
    needs_tuning: bool = False

    @property
    def path(self) -> str:
        return os.path.join(_config_dir(), "config.json")

    @classmethod
    def load(cls) -> "Settings":
        settings = cls()
        try:
            with open(settings.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return settings
        for key in ("output_dir", "artist", "balance", "mic_device",
                    "loop_device", "window_geometry", "normalize",
                    "auto_balance", "tuned_on", "tuned_mic", "mic_ceiling",
                    "ceiling_mic", "needs_tuning"):
            if key in data:
                setattr(settings, key, data[key])
        settings.balance = min(1.0, max(0.0, float(settings.balance)))
        # Der divideres med loftet, så det må aldrig være 0
        settings.mic_ceiling = min(1.0, max(0.05, float(settings.mic_ceiling)))
        if "auto_balance" not in data and settings.balance != 0.5:
            # Config fra før v1.18.0. Dengang var balancen absolut, men med
            # Auto er den finjustering oven i det, Auto finder. En gammel
            # kompensation (fx flyttet mod Stemme efter klip-advarslen i
            # v1.17.0) ville ellers blive lagt oven i Auto, og stemmen ende
            # flere dB for højt i første sang efter opdateringen
            _log.info("Auto-balance slået til ved opdatering: den gamle "
                      "balance %.2f nulstilles til 0.50", settings.balance)
            settings.balance = 0.5
        return settings

    def save(self) -> None:
        # Atomisk: skriv til tempfil + omdøb, så et crash midt i skrivningen
        # aldrig efterlader en halv config.json
        os.makedirs(_config_dir(), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)


def temp_recording_dir() -> str:
    """Mappe til de midlertidige WAV-spor under/efter optagelse."""
    return os.path.join(_config_dir(), "seneste_optagelse")
