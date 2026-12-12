"""SANGOPTAGER_KRAEV_FFMPEG=1 (sat i CI): mangler ffmpeg, skal testene fejle i
stedet for at springe mixdown-testene over. Ellers kan CI stå grønt uden at
have testet mixet, og det er netop dét, der lander hos brugeren ved næste
udgivelse. Lokalt uden variablen springes de over som hidtil.

Ligger i sin egen fil, så test_require_ffmpeg.py kan prøve den i en separat
pytest-proces uden resten af conftest.py (UI-fixtures, Qt).
"""

from __future__ import annotations

import os
import shutil

import pytest

ENV_VAR = "SANGOPTAGER_KRAEV_FFMPEG"


def _ffmpeg_required() -> bool:
    return os.environ.get(ENV_VAR) == "1"


def pytest_sessionstart(session):
    # Testene kalder "ffmpeg" via PATH (shutil.which og subprocess), så det
    # er PATH, der tæller her, ikke find_ffmpeg()s egne steder
    if _ffmpeg_required() and shutil.which("ffmpeg") is None:
        raise pytest.UsageError(
            f"{ENV_VAR}=1, men ffmpeg findes ikke på PATH. "
            "Mixdown-testene ville ellers blive sprunget over i stilhed."
        )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Gør en overspringning på grund af ffmpeg til en fejl, når ffmpeg er
    krævet. Fanger også tests, der springer over af andre ffmpeg-grunde end
    PATH, fx en skipif der kalder find_ffmpeg()."""
    outcome = yield
    report = outcome.get_result()
    if not (_ffmpeg_required() and report.skipped):
        return
    longrepr = report.longrepr
    reason = longrepr[2] if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr)
    if "ffmpeg" in reason.lower():
        report.outcome = "failed"
        report.longrepr = (f"{ENV_VAR}=1, men testen blev sprunget over: {reason}")
