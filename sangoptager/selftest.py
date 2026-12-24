"""Selvtest af den færdige app: `Sangoptager.exe --selvtest [logfil]`.

CI kører den på den BYGGEDE exe, før noget udgives. Testene i tests/ kører
mod kildekoden, så de opdager ikke, hvis PyInstaller har glemt et modul, et
Qt-plugin, ffmpeg eller SSL-bibliotekerne. Det opdager brugeren til gengæld
med det samme, for en udgivelse lander af sig selv på hans PC.

Krav til selvtesten, fordi den kører i en vinduesløs exe uden konsol:
- den skriver ikke i brugerens konfigurationsmappe eller app.log, åbner ingen
  vinduer eller beskedbokse og må ikke kunne hænge (en vagthund afbryder);
- den kaster aldrig en undtagelse ud af run(): i den vinduesløse exe ville
  PyInstaller vise en fejlboks, som ingen kan lukke på en CI-maskine;
- modul-niveauet importerer kun standardbiblioteket, så selv en exe hvor
  appens egne moduler er i stykker, kan nå at skrive en log.

Hvert trin giver én linje i logfilen (UTF-8). Fejler et fatalt trin, er
returkoden 1.
"""

from __future__ import annotations

import importlib
import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import wave

FLAG = "--selvtest"

# Alle pakkens moduler. Listen er det, der med sikkerhed importeres i den
# byggede exe: pkgutil lister dér kun, hvad PyInstallers importer vil oplyse,
# og det er ikke prøvet på Windows. Finder pkgutil flere, importeres de også;
# finder den færre, er det en oplysning i loggen og ikke en fejl. En test
# (test_required_modules_cover_the_whole_package) holder listen ajour.
REQUIRED_MODULES = (
    "sangoptager.app",
    "sangoptager.audio",
    "sangoptager.audio.autobalance",
    "sangoptager.audio.capture",
    "sangoptager.audio.flac",
    "sangoptager.audio.mixdown",
    "sangoptager.audio.tuning",
    "sangoptager.library",
    "sangoptager.logsetup",
    "sangoptager.rawarchive",
    "sangoptager.report",
    "sangoptager.selftest",
    "sangoptager.settings",
    "sangoptager.singleinstance",
    "sangoptager.ui",
    "sangoptager.ui.dates",
    "sangoptager.ui.main_window",
    "sangoptager.ui.recordings_dialog",
    "sangoptager.ui.save_dialog",
    "sangoptager.ui.settings_dialog",
    "sangoptager.ui.theme",
    "sangoptager.ui.tune_dialog",
    "sangoptager.ui.widgets",
    "sangoptager.update",
)

# Qt-moduler appen bruger. QtMultimedia importeres i save_dialog inde i en
# try (prøvelyt skjules, hvis det mangler), så et manglende modul ville ikke
# vise sig ved import af pakken. Her skal det med.
QT_MODULES = (
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtMultimedia",
)

# Selvtesten afbrydes efter så mange sekunder. Holdt under CI's egen grænse,
# så det er selvtesten og ikke CI, der skriver hvorfor i loggen.
WATCHDOG_S = 90.0

_SAMPLE_RATE = 44100


def parse_argv(argv: list[str]) -> tuple[bool, str | None]:
    """(skal selvtesten køre, logfil) ud fra kommandolinjen."""
    if FLAG not in argv:
        return False, None
    i = argv.index(FLAG)
    if i + 1 < len(argv) and not argv[i + 1].startswith("-"):
        return True, argv[i + 1]
    return True, None


class _Report:
    """Skriver én linje pr. trin og holder styr på fatale fejl."""

    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()
        self.failures: list[str] = []

    def line(self, status: str, step: str, detail: str = "") -> None:
        text = f"{status:<6} {step}"
        if detail:
            text += f": {detail}"
        with self._lock:
            if self._stream is None:
                return
            try:
                self._stream.write(text + "\n")
                # Hænger noget senere, skal det hidtidige stå i filen
                self._stream.flush()
            except (OSError, ValueError):
                pass

    def ok(self, step: str, detail: str = "") -> None:
        self.line("OK", step, detail)

    def info(self, step: str, detail: str = "") -> None:
        self.line("INFO", step, detail)

    def fail(self, step: str, detail: str = "") -> None:
        self.failures.append(step)
        self.line("FEJL", step, detail)


def _short_error(exc: BaseException) -> str:
    """Fejlen + sidste del af tracebacken på én linje, så loggen kan læses."""
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    tail = "".join(tb[-3:]).strip().replace("\n", " | ")
    return tail[-800:]


def _step(report: _Report, name: str, func, fatal: bool = True):
    """Kør ét trin; en undtagelse bliver til en FEJL-linje, ikke et nedbrud."""
    try:
        detail = func()
    except Exception as exc:  # noqa: BLE001 - alt skal i loggen, intet må slippe ud
        if fatal:
            report.fail(name, _short_error(exc))
        else:
            report.info(name, f"ikke fatalt: {_short_error(exc)}")
        return None
    report.ok(name, detail or "")
    return detail


# --- de enkelte trin --------------------------------------------------------

def _check_imports(report: _Report) -> None:
    import pkgutil

    import sangoptager

    names = {"sangoptager"}
    errors: list[str] = []

    def onerror(name):
        # walk_packages kalder denne, når en underpakke ikke kan importeres
        errors.append(name)

    for info in pkgutil.walk_packages(sangoptager.__path__, "sangoptager.",
                                      onerror=onerror):
        names.add(info.name)

    for name in errors:
        report.fail(f"import {name}", "underpakken kunne ikke importeres")

    missing = [m for m in REQUIRED_MODULES if m not in names]
    if missing:
        # Ikke en fejl i pakken: de importeres alligevel herunder, og det er
        # importen, der afgør sagen
        report.info("modulliste", "pkgutil fandt ikke: " + ", ".join(missing)
                    + " (importeres alligevel)")
        names.update(missing)
    else:
        report.ok("modulliste", f"{len(names)} moduler fundet")

    for name in sorted(names) + list(QT_MODULES):
        _step(report, f"import {name}", lambda name=name: _import(name))


def _import(name: str) -> str:
    importlib.import_module(name)
    return ""


def _check_version() -> str:
    import sangoptager
    from sangoptager.update import _parse_version

    version = sangoptager.__version__
    parts = _parse_version(version)
    if len(parts) != 3:
        # (1, 16) < (1, 16, 0): appen ville tilbyde den samme opdatering
        # ved hver opstart, se CLAUDE.md
        raise ValueError(f"versionen {version!r} har {len(parts)} led, ikke 3")
    return version


def _check_ffmpeg() -> str:
    from sangoptager.audio import mixdown as mixdown_mod

    path = mixdown_mod.find_ffmpeg()
    if getattr(sys, "frozen", False):
        # I CI ligger ffmpeg også i repoets resources\ og måske på PATH. Den
        # frosne app skal bruge sin egen, ellers dækker selvtesten over en
        # ffmpeg der ikke blev bundlet.
        install = os.path.normcase(os.path.dirname(os.path.abspath(sys.executable)))
        found = os.path.normcase(os.path.abspath(path))
        if not found.startswith(install + os.sep):
            raise RuntimeError(f"ffmpeg fundet uden for appens mappe: {path}")
    proc = subprocess.run(
        [path, "-hide_banner", "-version"],
        capture_output=True, text=True, timeout=30,
        creationflags=mixdown_mod._NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg -version gav returkode {proc.returncode}")
    first = (proc.stdout.splitlines() or ["(intet output)"])[0]
    return f"{path} ({first})"


def _write_sine(path: str, freq: float, channels: int, seconds: float = 2.0,
                amplitude: int = 8000) -> None:
    """Kort syntetisk tone; nok til at ffmpeg har noget at måle og mixe."""
    frames = int(_SAMPLE_RATE * seconds)
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(_SAMPLE_RATE)
        data = bytearray()
        for i in range(frames):
            value = int(amplitude * math.sin(2 * math.pi * freq * i / _SAMPLE_RATE))
            data += struct.pack("<h", value) * channels
        w.writeframes(bytes(data))


def _check_mixdown(workdir: str) -> str:
    import datetime

    from sangoptager.audio.mixdown import mixdown
    from sangoptager.library import album_folder, build_filename

    mic = os.path.join(workdir, "mic.wav")
    loop = os.path.join(workdir, "melodi.wav")
    _write_sine(mic, 440.0, channels=1)
    _write_sine(loop, 220.0, channels=2)

    # Samme mappe- og navnestruktur som et rigtigt gem, så tagge-trinnet
    # bagefter kan bruge bibliotekets egne funktioner uændret
    when = datetime.datetime(2026, 1, 2, 3, 4, 5)
    folder = album_folder(os.path.join(workdir, "sync"), when)
    os.makedirs(folder)
    out = os.path.join(folder, build_filename("Selvtest", when))
    mixdown(mic, loop, out, balance=0.5, normalize=True)
    size = os.path.getsize(out) if os.path.isfile(out) else 0
    if size == 0:
        raise RuntimeError("MP3-filen er tom eller mangler")
    return f"{size} bytes"


def _check_auto_balance(workdir: str) -> str:
    """Auto-balancen læser ebur128's linje pr. måleblok. Formatet kommer fra
    den ffmpeg, der følger med exe'en, og kunne de linjer ikke læses, ville
    auto i stilhed springe over ved hvert gem. Derfor prøves det her, med
    netop den ffmpeg."""
    from sangoptager.audio.mixdown import mixdown

    mic = os.path.join(workdir, "auto_mic.wav")
    loop = os.path.join(workdir, "auto_melodi.wav")
    # Mere end autobalance.MIN_SUNG_S, og stemmen ca. 10 LU over melodien
    _write_sine(mic, 440.0, channels=1, seconds=8.0, amplitude=8000)
    _write_sine(loop, 220.0, channels=2, seconds=8.0, amplitude=2500)
    measured: dict = {}
    mixdown(mic, loop, os.path.join(workdir, "auto.mp3"), auto=True,
            measured=measured)
    shift = measured.get("auto_shift_db")
    if shift is None:
        raise RuntimeError("auto-balancen målte intet; ffmpegs måleblokke "
                           "kunne ikke læses")
    return (f"stemmen {measured['auto_voice_over_melody_lu']:+.1f} LU over "
            f"melodien → flyttes {shift:+.1f} dB")


def _check_flac(workdir: str) -> str:
    """De rå spor pakkes med den ffmpeg, der følger med exe'en. Kan den ikke
    det, beholdes de som WAV, og så fylder arkivet det dobbelte, uden at nogen
    opdager det."""
    from sangoptager.audio.flac import pack_wav

    wav = os.path.join(workdir, "pak.wav")
    _write_sine(wav, 440.0, channels=2)
    before = os.path.getsize(wav)
    packed = pack_wav(wav)
    if not packed.endswith(".flac") or os.path.exists(wav):
        raise RuntimeError("sporet blev ikke pakket")
    return f"{before} → {os.path.getsize(packed)} bytes"


def _check_tags(workdir: str) -> str:
    from mutagen.id3 import ID3
    from mutagen.mp3 import MP3

    from sangoptager.library import retag_folder

    folder = os.path.join(workdir, "sync", "2026-01")
    total = retag_folder(folder, "2026-01", artist="Selvtest")
    if total != 1:
        raise RuntimeError(f"retag_folder fandt {total} filer, ventede 1")
    mp3s = [f for f in os.listdir(folder) if f.endswith(".mp3")]
    audio = MP3(os.path.join(folder, mp3s[0]), ID3=ID3)
    got = {key: str(audio.tags[key]) if audio.tags and key in audio.tags else None
           for key in ("TIT2", "TALB", "TPE1", "TRCK")}
    want = {"TIT2": "Selvtest", "TALB": "2026-01", "TPE1": "Selvtest",
            "TRCK": "1/1"}
    if got != want:
        raise RuntimeError(f"tags læst tilbage: {got}, ventede {want}")
    return f"{audio.info.length:.1f} s, {audio.info.bitrate // 1000} kbps"


def _check_qt(report: _Report) -> None:
    # Kun hvis den ikke er sat: en udvikler eller CI kan have valgt en anden
    if "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    report.info("Qt-platform", os.environ["QT_QPA_PLATFORM"])

    holder: list = []

    def make_app():
        from PySide6 import __version__ as pyside_version
        from PySide6.QtWidgets import QApplication

        # Under pytest kan der allerede findes en; Qt tillader kun én
        app = QApplication.instance() or QApplication(["Sangoptager"])
        holder.append(app)
        return f"PySide6 {pyside_version}, platform {app.platformName()}"

    if _step(report, "QApplication", make_app) is None:
        return
    app = holder[0]

    from sangoptager.ui.theme import apply_theme, load_fonts

    def fonts():
        # Skriften er en datafil, som PyInstaller skal have at vide, at den
        # skal tage med. Uden den falder appen stille tilbage på Segoe UI
        missing = load_fonts()
        if missing:
            raise RuntimeError("kunne ikke indlæses: " + ", ".join(missing))
        return "indlæst"

    _step(report, "skrift", fonts)
    _step(report, "tema", lambda: apply_theme(app))

    # MainWindow oprettes bevidst ikke: den læser brugerens config.json,
    # rydder op efter opdateringer og spørger GitHub om nye versioner. Det er
    # bivirkninger, en selvtest ikke må have. Widgets og dialoger dækker de
    # samme Qt-moduler og hele temaets stylesheet.
    def make_widgets():
        import datetime

        from sangoptager.audio.capture import RecordingResult
        from sangoptager.rawarchive import Recording
        from sangoptager.settings import Settings
        from sangoptager.ui.recordings_dialog import (
            RecordingsDialog,
            ReportDialog,
        )
        from sangoptager.ui.save_dialog import SaveDialog
        from sangoptager.ui.settings_dialog import SettingsDialog
        from sangoptager.ui.tune_dialog import TuneDialog
        from sangoptager.ui.widgets import FieldMeter, RecordButton

        class NoMicrophone:
            """Stemningen åbner først mikrofonen, når vinduet vises. Det sker
            ikke her, men den spørger om navnet med det samme."""

            mic_label = "Selvtest"

            def start_monitor(self):
                raise RuntimeError("selvtesten åbner ingen mikrofon")

        song = Recording(os.path.join("findes", "ikke"), "Selvtest",
                         datetime.datetime(2026, 1, 2, 3, 4))
        widgets = [
            FieldMeter(22),
            RecordButton(),
            TuneDialog(NoMicrophone()),
            # Læser listen over optagelser, men skriver intet
            RecordingsDialog(""),
            ReportDialog(song, ""),
            # Settings() uden load(): standardværdier, intet læses eller skrives
            SettingsDialog(Settings(), [], []),
            SaveDialog(RecordingResult(None, None, 1.0), 0.5, True),
        ]
        for w in widgets:
            w.ensurePolished()
            w.adjustSize()
        app.processEvents()
        names = ", ".join(type(w).__name__ for w in widgets)
        for w in widgets:
            w.deleteLater()
        app.processEvents()
        return names

    _step(report, "widgets", make_widgets)


def _check_ssl(report: _Report) -> None:
    """Byg hver af de SSL-kontekster, updateren bruger.

    truststore og certifi er de to pakker, PyInstaller lettest glemmer noget
    fra (certifis cacert.pem er en datafil, ikke kode). Mangler en af dem i
    den byggede exe, ville opdateringstjekket falde tilbage på den vej, der
    fejlede hos brugeren, uden at nogen opdagede det.
    """
    import ssl

    from sangoptager import update

    report.info("OpenSSL", ssl.OPENSSL_VERSION)
    for route, _make, label in update._SSL_ROUTES:
        _step(report, f"SSL {route}",
              lambda route=route, label=label: _build_route(route, label))


def _build_route(route: str, label: str) -> str:
    from sangoptager import update

    update.build_ssl_context(route)
    return label


def _probe_https(report: _Report) -> None:
    """Ét rigtigt kald til GitHub ad hver vej, kun i den byggede exe.

    Det er det eneste sted, truststores Windows-kontrol bliver prøvet, før
    den lander hos brugeren. Resultatet er aldrig fatalt: netværket på
    CI-maskinen og GitHubs rate limit må ikke kunne blokere en udgivelse.
    """
    if not getattr(sys, "frozen", False):
        report.info("HTTPS", "sprunget over (prøves kun i den byggede exe)")
        return
    import urllib.request

    from sangoptager import update

    for route, _make, label in update._SSL_ROUTES:
        try:
            ctx = update.build_ssl_context(route)
            req = urllib.request.Request(update.API_LATEST,
                                         headers=update._HEADERS)
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                detail = f"HTTP {getattr(resp, 'status', '?')}"
        except Exception as exc:  # noqa: BLE001 - kun til loggen
            detail = f"fejlede: {exc}"
        report.info(f"HTTPS via {route}", detail)


def _check_windows_audio(report: _Report) -> None:
    if sys.platform != "win32":
        report.info("PyAudioWPatch", "sprunget over (ikke Windows)")
        return

    # Importen er det, PyInstaller kan have ødelagt (modulet eller dets
    # PortAudio-DLL mangler). Den er fatal.
    if _step(report, "import pyaudiowpatch",
             lambda: _import("pyaudiowpatch")) is None:
        return

    # At PortAudio kan starte og finde enheder, afhænger af maskinen.
    # CI-maskinen har hverken lydtjeneste eller lydkort, så det er aldrig en
    # fejl her. Det skal bare stå i loggen, så man kan se forskel.
    try:
        import pyaudiowpatch as pyaudio

        pa = pyaudio.PyAudio()
    except Exception as exc:  # noqa: BLE001
        report.info("PortAudio", f"kunne ikke startes på denne maskine: {exc}")
        return
    try:
        count = pa.get_device_count()
        report.info("lydenheder", f"{count} fundet")
        try:
            wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            report.info("WASAPI", f"{wasapi.get('deviceCount')} enheder")
        except OSError as exc:
            report.info("WASAPI", f"ingen: {exc}")
    except Exception as exc:  # noqa: BLE001
        report.info("lydenheder", f"kunne ikke tælles: {exc}")
    finally:
        pa.terminate()


# --- samlet kørsel ----------------------------------------------------------

def _start_watchdog(report: _Report, done: threading.Event) -> None:
    """Afbryd processen, hvis selvtesten hænger. Hellere en hård exit med
    en forklaring i loggen end en CI-kørsel der står og venter."""
    def watch():
        if not done.wait(WATCHDOG_S):
            report.fail("tidsgrænse", f"selvtesten blev ikke færdig på {WATCHDOG_S:.0f} s")
            report.line("RESULTAT", "FEJL")
            os._exit(1)

    threading.Thread(target=watch, name="selvtest-vagthund", daemon=True).start()


def _run_checks(report: _Report) -> None:
    # Appens egne log-kald (fx fra mixdown) skal i selvtestens log, ikke i
    # app.log, og uden setup_logging() rører vi ikke konfigurationsmappen
    handler = logging.StreamHandler(report._stream) if report._stream else None
    app_log = logging.getLogger("sangoptager")
    if handler is not None:
        handler.setFormatter(logging.Formatter("LOG    %(levelname)s %(message)s"))
        app_log.addHandler(handler)
    try:
        report.info("Python", f"{sys.version.split()[0]} på {sys.platform}, "
                    f"frosset={bool(getattr(sys, 'frozen', False))}")
        _check_imports(report)
        _step(report, "version", _check_version)
        _step(report, "ffmpeg", _check_ffmpeg)

        workdir = tempfile.mkdtemp(prefix="sangoptager-selvtest-")
        try:
            if _step(report, "mixdown til MP3", lambda: _check_mixdown(workdir)) is not None:
                _step(report, "ID3-tags", lambda: _check_tags(workdir))
            else:
                report.fail("ID3-tags", "sprunget over, fordi mixdown fejlede")
            _step(report, "auto-balance", lambda: _check_auto_balance(workdir))
            _step(report, "FLAC-pakning", lambda: _check_flac(workdir))
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        _check_qt(report)
        _check_ssl(report)
        _probe_https(report)
        _check_windows_audio(report)
    finally:
        if handler is not None:
            app_log.removeHandler(handler)


def run(log_path: str | None) -> int:
    """Kør selvtesten. 0 = alt i orden, 1 = mindst ét fatalt trin fejlede.

    log_path=None skriver til stdout, hvis der er en (ikke i den vinduesløse
    exe; dér er logfilen den eneste måde at se resultatet på)."""
    stream = None
    own_stream = False
    try:
        if log_path:
            stream = open(log_path, "w", encoding="utf-8")
            own_stream = True
        else:
            stream = sys.stdout
    except OSError:
        return 1

    report = _Report(stream)
    done = threading.Event()
    started = time.monotonic()
    _start_watchdog(report, done)
    try:
        report.line("START", "Sangoptager selvtest")
        try:
            _run_checks(report)
        except Exception as exc:  # noqa: BLE001 - sidste net: aldrig en fejlboks
            report.fail("selvtest", _short_error(exc))
        elapsed = time.monotonic() - started
        if report.failures:
            report.line("RESULTAT", f"FEJL i {len(report.failures)} trin "
                        f"({', '.join(report.failures)}) efter {elapsed:.1f} s")
            return 1
        report.line("RESULTAT", f"OK efter {elapsed:.1f} s")
        return 0
    finally:
        done.set()
        if own_stream:
            stream.close()


def main_from_argv(argv: list[str]) -> int:
    """Indgang fra run.py/app.main, når --selvtest står på kommandolinjen."""
    _, log_path = parse_argv(argv)
    return run(log_path)
