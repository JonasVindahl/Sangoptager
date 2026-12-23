"""Fælles hjælpere til UI-testene: stub-optager, styrede beskedbokse og en
falsk gem-dialog, så hovedvinduet kan drives uden lydenheder og uden at en
modal dialog nogensinde står og venter på et klik.

Alle titler og stier er opdigtede.
"""

from __future__ import annotations

import math
import os
import struct
import threading
import time
import wave

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from sangoptager.audio.capture import (
    LOOP_FILENAME,
    MIC_FILENAME,
    Levels,
    RecordingResult,
    TrackStats,
)


def pump(ms: int = 0) -> None:
    """Kør hændelsesløkken i ms. QTest.qWait holder GIL'en i PySide6, så
    Python-QThreads står stille imens; en QEventLoop gør ikke."""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_until(pred, timeout_ms: int = 5000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if pred():
            return True
        pump(20)
    return pred()


def write_wav(path: str, seconds: float, freq: float = 440.0,
              rate: int = 8000, channels: int = 1) -> None:
    n = int(seconds * rate)
    frames = b"".join(
        struct.pack("<h", int(0.3 * 32767 * math.sin(2 * math.pi * freq * i / rate)))
        * channels for i in range(n))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(frames)


def make_result(folder: str, seconds: float = 2.0) -> RecordingResult:
    os.makedirs(folder, exist_ok=True)
    mic = os.path.join(folder, MIC_FILENAME)
    loop = os.path.join(folder, LOOP_FILENAME)
    write_wav(mic, seconds, 440)
    write_wav(loop, seconds, 660)
    stats = dict(rms_peak=0.2, true_peak=0.3, seconds=seconds)
    return RecordingResult(mic, loop, seconds, mic=TrackStats(**stats),
                           loop=TrackStats(**stats))


class StubRecorder:
    """Erstatter DualRecorder. fail_start er en liste af undtagelser, der
    kastes ved de næste start()-kald."""

    instances: list = []
    fail_start: list = []
    fail_monitor: list = []
    # Måletallene på det spor, stop() leverer for stemmen
    mic_stats: dict = {}

    def __init__(self, mic_name=None, loop_name=None, mic_ceiling=1.0):
        self.has_loopback = True
        self.mic_label = "Mikrofon (Testmikrofon)"
        self.loop_label = "Højttalere (Testlydkort)"
        self.mic_ceiling = mic_ceiling
        self.mic_levels = Levels(0.1, 0.25)          # -12 dB: passer
        self.loop_levels = Levels(0.1, 0.3)
        self.monitoring = False
        self.mic_bytes = 0
        self.disk_failed = False
        self.out_dir = None
        self.start_calls = 0
        self.stop_calls = 0
        self.closed = False
        StubRecorder.instances.append(self)

    def device_summary(self):
        return "Mikrofon: Testmikrofon  ·  Melodi: Testhøjttaler"

    def read_mic_levels(self):
        return self.mic_levels

    def read_loop_levels(self):
        return self.loop_levels

    def start_monitor(self):
        if StubRecorder.fail_monitor:
            raise StubRecorder.fail_monitor.pop(0)
        self.monitoring = True

    def stop_monitor(self):
        self.monitoring = False
        return self.mic_levels.ceiling

    def list_mics(self):
        return []

    def list_loopbacks(self):
        return []

    def start(self, out_dir):
        self.start_calls += 1
        if StubRecorder.fail_start:
            raise StubRecorder.fail_start.pop(0)
        os.makedirs(out_dir, exist_ok=True)
        self.out_dir = out_dir

    def stop(self):
        self.stop_calls += 1
        if self.out_dir is None:
            return RecordingResult(None, None, 0.0)
        result = make_result(self.out_dir)
        for key, value in StubRecorder.mic_stats.items():
            setattr(result.mic, key, value)
        self.out_dir = None
        return result

    def close(self):
        self.closed = True


class Messages:
    """Erstatter show_message: noterer hver beskedboks og svarer efter
    titlen. Uden et svar vælges standardknappen."""

    def __init__(self):
        self.shown: list[dict] = []
        self.answers: dict[str, object] = {}

    def __call__(self, parent, title, text, *, icon=None, buttons=("OK",),
                 default=None, escape=None, details=None):
        self.shown.append(dict(title=title, text=text, buttons=tuple(buttons),
                               default=default, escape=escape, details=details))
        if title in self.answers:
            return self.answers[title]
        return default if default is not None else buttons[0]

    def titles(self):
        return [m["title"] for m in self.shown]

    def get(self, title):
        return next(m for m in self.shown if m["title"] == title)


class FakeSaveDialog:
    """Erstatter SaveDialog i hovedvinduets tests. actions er en kø af
    result_action-tupler; tom kø = brugeren lukkede dialogen."""

    actions: list = []
    opened: list = []

    def __init__(self, result, balance, normalize, titles=None, parent=None,
                 auto=False, on_tune=None):
        self.result = result
        self.on_tune = on_tune
        self.balance = balance
        self.auto = auto
        self.result_action = None
        FakeSaveDialog.opened.append(self)

    def exec(self):
        if FakeSaveDialog.actions:
            self.result_action = FakeSaveDialog.actions.pop(0)
        return 0


class FakeMix:
    """Erstatter mixdown(). mode: 'ok', 'block' (venter på release),
    eller en undtagelse der kastes."""

    def __init__(self):
        self.mode = "ok"
        self.release = threading.Event()
        self.started = threading.Event()
        self.measured = {"input_i": "-21.3", "target_offset": "0.4"}
        self.calls = 0
        self.auto = None

    def __call__(self, mic, loop, out_mp3, balance=0.5, normalize=True,
                 cancel=None, measured=None, auto=False):
        self.calls += 1
        self.auto = auto
        self.started.set()
        if self.mode == "block":
            self.release.wait(20)
        if isinstance(self.mode, BaseException):
            raise self.mode
        if measured is not None:
            measured.update(self.measured)
        with open(out_mp3, "wb") as fh:
            fh.write(b"ID3-falsk-mp3")
        return out_mp3


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Privat app-data-mappe, så testene aldrig rører en rigtig config."""
    for var in ("HOME", "USERPROFILE", "APPDATA"):
        monkeypatch.setenv(var, str(tmp_path))
    return tmp_path


@pytest.fixture
def messages(monkeypatch):
    from sangoptager.ui import main_window as mw
    from sangoptager.ui import save_dialog as sd
    msgs = Messages()
    monkeypatch.setattr(mw, "show_message", msgs)
    monkeypatch.setattr(sd, "show_message", msgs)
    return msgs


@pytest.fixture
def window(qapp, home, messages, monkeypatch):
    from sangoptager.ui import main_window as mw
    StubRecorder.instances = []
    StubRecorder.fail_start = []
    StubRecorder.fail_monitor = []
    StubRecorder.mic_stats = {}
    FakeSaveDialog.actions = []
    FakeSaveDialog.opened = []
    fake_mix = FakeMix()
    monkeypatch.setattr(mw, "DualRecorder", StubRecorder)
    monkeypatch.setattr(mw, "can_self_update", lambda: False)
    monkeypatch.setattr(mw, "SaveDialog", FakeSaveDialog)
    monkeypatch.setattr(mw, "mixdown", fake_mix)
    monkeypatch.setattr(mw, "retag_folder", lambda folder, album, artist: 1)
    win = mw.MainWindow()
    win.settings.output_dir = str(home / "Sange")
    win.fake_mix = fake_mix
    win.show()
    yield win
    fake_mix.release.set()
    if win._worker is not None:
        win._worker.wait(10_000)
    # En QThread, der nedlægges mens den kører, afbryder hele testkørslen
    if win._titles_worker is not None:
        win._titles_worker.wait(10_000)
    win.recording = False
    win.hide()
    win.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def press_record(win) -> None:
    """Som et tryk på Optag/Stop. Debouncen nulstilles, så testene ikke skal
    vente 400 ms mellem hvert tryk."""
    win._last_toggle = -1e9
    win._toggle()
