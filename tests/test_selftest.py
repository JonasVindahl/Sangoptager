"""Selvtesten (`--selvtest`), som CI kører på den byggede exe før udgivelse.

Her køres den fra kildekoden. Det vigtigste er ikke, at den består, men at
den FEJLER, når noget er galt: en selvtest der altid giver 0, er værre end
ingen, for så stoler man på den.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

import sangoptager
from sangoptager import selftest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret"
)


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """Peg brugerens hjemmemappe et tomt sted hen, så det kan ses, hvis
    selvtesten skriver i konfigurationsmappen."""
    home = tmp_path / "hjem"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData"))
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    return home


def _run(tmp_path) -> tuple[int, str]:
    log = tmp_path / "selvtest.log"
    code = selftest.run(str(log))
    return code, log.read_text(encoding="utf-8")


def test_parse_argv():
    assert selftest.parse_argv(["run.py"]) == (False, None)
    assert selftest.parse_argv(["run.py", "--selvtest"]) == (True, None)
    assert selftest.parse_argv(["x.exe", "--selvtest", r"C:\t\l.log"]) == (True, r"C:\t\l.log")
    # Et efterfølgende flag er ikke en logfil
    assert selftest.parse_argv(["x", "--selvtest", "--andet"]) == (True, None)


@needs_ffmpeg
def test_passes_from_source_and_writes_one_line_per_step(tmp_path, isolated_home):
    code, text = _run(tmp_path)
    assert code == 0, text
    lines = text.splitlines()
    assert lines[0].startswith("START")
    assert lines[-1].startswith("RESULTAT OK")
    for step in ("modulliste", "import sangoptager.ui.main_window",
                 "import PySide6.QtMultimedia", "version", "ffmpeg",
                 "mixdown til MP3", "ID3-tags", "auto-balance",
                 "FLAC-pakning", "QApplication", "skrift", "tema",
                 "widgets", "SSL truststore", "SSL certifi",
                 "SSL standard"):
        assert any(line.startswith(f"OK     {step}") for line in lines), step
    assert "FEJL" not in text
    # Hverken config.json, app.log eller andet i konfigurationsmappen
    assert list(isolated_home.rglob("*")) == []


@needs_ffmpeg
def test_wrong_version_format_fails(tmp_path, isolated_home, monkeypatch):
    # To led: appen ville regne sig selv for ældre end v1.16.0 for evigt
    monkeypatch.setattr(sangoptager, "__version__", "1.16")
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   version" in text
    assert "RESULTAT FEJL" in text


@needs_ffmpeg
def test_missing_ffmpeg_fails(tmp_path, isolated_home, monkeypatch):
    from sangoptager.audio import mixdown

    def no_ffmpeg():
        raise mixdown.MixdownError("bevidst indsat fejl")

    monkeypatch.setattr(mixdown, "find_ffmpeg", no_ffmpeg)
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   ffmpeg" in text
    assert "FEJL   mixdown til MP3" in text
    assert "bevidst indsat fejl" in text


@needs_ffmpeg
def test_missing_font_fails(tmp_path, isolated_home, monkeypatch):
    """Mangler skriften i den byggede exe, siger appen selv intet: den falder
    tilbage på Segoe UI. Så det skal opdages her."""
    from sangoptager.ui import theme

    monkeypatch.setattr(theme, "load_fonts", lambda: ["Regular.ttf"])
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   skrift" in text


@needs_ffmpeg
def test_failed_packing_fails(tmp_path, isolated_home, monkeypatch):
    from sangoptager.audio import flac

    monkeypatch.setattr(flac, "pack_wav", lambda wav: wav)
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   FLAC-pakning" in text


@needs_ffmpeg
def test_broken_module_in_package_fails(tmp_path, isolated_home, monkeypatch):
    extra = tmp_path / "ekstra"
    extra.mkdir()
    (extra / "kaputt.py").write_text('raise ImportError("bevidst indsat fejl")\n',
                                     encoding="utf-8")
    monkeypatch.setattr(sangoptager, "__path__",
                        list(sangoptager.__path__) + [str(extra)])
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   import sangoptager.kaputt" in text


def test_missing_required_module_fails(tmp_path, isolated_home, monkeypatch):
    """Et påkrævet modul, der ikke kan importeres, er en fejl, uanset om
    pkgutil har fundet det."""
    monkeypatch.setattr(selftest, "REQUIRED_MODULES",
                        selftest.REQUIRED_MODULES + ("sangoptager.findes_ikke",))
    code, text = _run(tmp_path)
    assert code == 1
    assert "FEJL   import sangoptager.findes_ikke" in text


def test_required_modules_cover_the_whole_package():
    """Listen er det eneste, der med sikkerhed bliver importeret i den byggede
    exe. Kommer der et nyt modul i pakken, skal det på listen."""
    import pkgutil

    found = {info.name for info in pkgutil.walk_packages(
        sangoptager.__path__, "sangoptager.")}
    assert found == set(selftest.REQUIRED_MODULES)


@needs_ffmpeg
def test_pkgutil_finding_nothing_is_not_a_failure(tmp_path, isolated_home,
                                                  monkeypatch):
    """Kan pkgutil ikke liste modulerne i den frosne exe, importeres de
    påkrævede alligevel. Det må ikke blokere en udgivelse, at et hjælpeværktøj
    ikke virker i PyInstallers importer."""
    import pkgutil

    monkeypatch.setattr(pkgutil, "walk_packages", lambda *a, **k: iter(()))
    code, text = _run(tmp_path)
    assert code == 0, text
    assert "INFO   modulliste" in text
    for name in selftest.REQUIRED_MODULES:
        assert f"OK     import {name}" in text


# ── HTTPS-vejene fra updateren ──────────────────────────────────────────────

class _ListReport:
    def __init__(self):
        self.lines: list[tuple[str, str, str]] = []
        self.failures: list[str] = []

    def ok(self, step, detail=""):
        self.lines.append(("OK", step, detail))

    def info(self, step, detail=""):
        self.lines.append(("INFO", step, detail))

    def fail(self, step, detail=""):
        self.failures.append(step)
        self.lines.append(("FEJL", step, detail))


def test_ssl_step_builds_every_route_the_updater_uses():
    from sangoptager import update

    report = _ListReport()
    selftest._check_ssl(report)
    assert report.failures == []
    for route, _make, _label in update._SSL_ROUTES:
        assert ("OK", f"SSL {route}") in [(s, n) for s, n, _d in report.lines]


def test_ssl_step_fails_when_a_route_cannot_be_built(monkeypatch):
    """Fx hvis PyInstaller ikke har taget truststore eller certifis
    cacert.pem med i pakken."""
    from sangoptager import update

    real = update.build_ssl_context

    def broken(route):
        if route == "certifi":
            raise FileNotFoundError("cacert.pem mangler")
        return real(route)

    monkeypatch.setattr(update, "build_ssl_context", broken)
    report = _ListReport()
    selftest._check_ssl(report)
    assert report.failures == ["SSL certifi"]


def test_https_probe_is_skipped_from_source():
    report = _ListReport()
    selftest._probe_https(report)
    assert report.failures == []
    assert [s for s, n, _d in report.lines if n == "HTTPS"] == ["INFO"]


def test_https_probe_never_fails_the_selftest(monkeypatch):
    """Netværket på CI-maskinen (eller GitHubs rate limit) må ikke kunne
    blokere en udgivelse. Resultatet skal bare stå i loggen."""
    import urllib.request

    calls = []

    def offline(req, timeout=None, context=None):
        calls.append(context)
        raise OSError("intet netværk")

    monkeypatch.setattr(urllib.request, "urlopen", offline)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    report = _ListReport()
    selftest._probe_https(report)
    assert report.failures == []
    assert len(calls) == 3
    assert all(s == "INFO" for s, _n, _d in report.lines)


# ── Lyd på Windows ──────────────────────────────────────────────────────────

def test_windows_audio_without_a_sound_service_is_not_a_failure(monkeypatch):
    """CI-maskinen har ingen lydtjeneste. Kan PortAudio ikke starte dér, er
    det maskinen og ikke pakken, der er noget galt med."""
    import types

    fake = types.ModuleType("pyaudiowpatch")
    fake.__version__ = "0.0.test"

    def no_audio():
        raise OSError("[Errno -9999] Unanticipated host error")

    fake.PyAudio = no_audio
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    report = _ListReport()
    selftest._check_windows_audio(report)
    assert report.failures == []
    assert ("OK", "import pyaudiowpatch") in [(s, n) for s, n, _d in report.lines]


def test_windows_audio_missing_module_is_a_failure(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", None)
    monkeypatch.setattr(sys, "platform", "win32")
    report = _ListReport()
    selftest._check_windows_audio(report)
    assert report.failures == ["import pyaudiowpatch"]


def test_unwritable_log_returns_1(tmp_path):
    assert selftest.run(str(tmp_path / "mappe-findes-ikke" / "l.log")) == 1


def _subprocess_env(home) -> dict:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["APPDATA"] = str(home / "AppData")
    # Selvtesten skal selv vælge offscreen, når intet er sat
    env.pop("QT_QPA_PLATFORM", None)
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return env


@needs_ffmpeg
def test_cli_flag_runs_before_app(tmp_path):
    """run.py --selvtest <logfil>: returkode 0, log skrevet, og intet i
    konfigurationsmappen (ingen app.log, ingen config.json)."""
    home = tmp_path / "hjem"
    home.mkdir()
    log = tmp_path / "cli æøå.log"
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "run.py"), "--selvtest", str(log)],
        cwd=str(tmp_path), env=_subprocess_env(home),
        capture_output=True, text=True, timeout=120,
    )
    text = log.read_text(encoding="utf-8")
    assert proc.returncode == 0, text + proc.stderr
    assert "INFO   Qt-platform: offscreen" in text
    assert text.splitlines()[-1].startswith("RESULTAT OK")
    assert list(home.rglob("*")) == []


def test_watchdog_stops_a_hanging_selftest(tmp_path):
    """Hænger et trin, afbryder vagthunden med returkode 1 og en forklaring
    i loggen, i stedet for at CI står og venter."""
    log = tmp_path / "haenger.log"
    code = (
        "import sys, time\n"
        "from sangoptager import selftest\n"
        "selftest.WATCHDOG_S = 0.5\n"
        "selftest._check_version = lambda: time.sleep(30)\n"
        f"sys.exit(selftest.run({str(log)!r}))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                          env=_subprocess_env(tmp_path), capture_output=True,
                          text=True, timeout=60)
    text = log.read_text(encoding="utf-8")
    assert proc.returncode == 1, text + proc.stderr
    assert "FEJL   tidsgrænse" in text


def test_app_main_runs_selftest_before_logging(monkeypatch):
    """Indgangen `sangoptager` (pip) går gennem app.main: flaget skal fanges
    før setup_logging og enkelt-instans-vagten."""
    from sangoptager import app

    calls = []
    monkeypatch.setattr(sys, "argv", ["sangoptager", "--selvtest", "x.log"])
    monkeypatch.setattr(selftest, "run", lambda path: calls.append(path) or 7)
    monkeypatch.setattr(app, "setup_logging",
                        lambda: pytest.fail("setup_logging må ikke kaldes"))
    assert app.main() == 7
    assert calls == ["x.log"]
