"""SANGOPTAGER_KRAEV_FFMPEG i tests/ffmpeg_krav.py.

Køres som en separat pytest-proces på en lille prøvemappe med en kopi af
ffmpeg_krav.py, så PATH kan fjernes, uden at det rører den kørende
testsession.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))

SAMPLE_TESTS = '''
import shutil
import pytest

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret")
def test_needs_ffmpeg_on_path():
    pass

def test_skips_for_other_ffmpeg_reason():
    pytest.skip("find_ffmpeg() fandt ingen ffmpeg")

def test_unrelated_skip():
    pytest.skip("kun på Windows")
'''


def _run_pytest(tmp_path, require: bool, with_ffmpeg: bool):
    shutil.copy(os.path.join(HERE, "ffmpeg_krav.py"), tmp_path / "ffmpeg_krav.py")
    (tmp_path / "conftest.py").write_text(
        "from ffmpeg_krav import pytest_runtest_makereport, pytest_sessionstart\n",
        encoding="utf-8")
    (tmp_path / "test_sample.py").write_text(SAMPLE_TESTS, encoding="utf-8")
    env = dict(os.environ)
    env.pop("SANGOPTAGER_KRAEV_FFMPEG", None)
    if require:
        env["SANGOPTAGER_KRAEV_FFMPEG"] = "1"
    if with_ffmpeg:
        bindir = os.path.dirname(shutil.which("ffmpeg"))
        env["PATH"] = bindir
    else:
        empty = tmp_path / "tom-bin"
        empty.mkdir(exist_ok=True)
        env["PATH"] = str(empty)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider",
         str(tmp_path)],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120,
    )


def test_without_variable_missing_ffmpeg_only_skips(tmp_path):
    proc = _run_pytest(tmp_path, require=False, with_ffmpeg=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "3 skipped" in proc.stdout


def test_required_and_missing_stops_the_run(tmp_path):
    proc = _run_pytest(tmp_path, require=True, with_ffmpeg=False)
    assert proc.returncode != 0
    assert "SANGOPTAGER_KRAEV_FFMPEG=1" in proc.stdout + proc.stderr


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret")
def test_required_turns_ffmpeg_skips_into_failures(tmp_path):
    proc = _run_pytest(tmp_path, require=True, with_ffmpeg=True)
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    # Testen med ffmpeg på PATH består; den anden ffmpeg-grund fejler, og en
    # overspringning af en helt anden grund får lov at stå
    assert "1 passed" in out
    assert "1 skipped" in out
    assert "test_skips_for_other_ffmpeg_reason" in out
    assert "1 error" in out or "1 failed" in out
