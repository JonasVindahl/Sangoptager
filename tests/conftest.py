"""Fælles pytest-opsætning."""

from __future__ import annotations

import os

# Qt skal køre uden skærm, både på CI (Windows) og på Linux uden display.
# Skal sættes, før PySide6 importeres første gang.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Kravet om ffmpeg i CI: pytest registrerer hooks, der importeres hertil
from ffmpeg_krav import (  # noqa: E402,F401
    pytest_runtest_makereport,
    pytest_sessionstart,
)

# Fixtures til UI-testene ligger sammen med stub-optageren i uihelpers
from uihelpers import home, messages, qapp, window  # noqa: E402,F401
