"""Gem-dialogens prøvelyt må aldrig vælte appen.

Før: Esc mens prøvelyt-mixet kørte nedlagde en kørende QThread (proces-
abort, exit 134), og Gem/X ventede op til 15 sekunder, før det samme skete.
Nu annulleres mixet og tråden ventes ud, uanset hvilken vej man forlader
dialogen.
"""

from __future__ import annotations

import threading
import time

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sangoptager.audio.mixdown import MixdownCancelled
from sangoptager.settings import temp_recording_dir
from sangoptager.ui import save_dialog as sd

from uihelpers import make_result, pump, wait_until

pytestmark = pytest.mark.skipif(not sd.HAS_AUDIO,
                                reason="QtMultimedia mangler, så der er ingen prøvelyt")


class BlockingMix:
    """Mixer "for evigt": slutter først, når cancel sættes (som den rigtige
    mixdown lover), eller aldrig, hvis honor_cancel er False."""

    def __init__(self, honor_cancel=True):
        self.honor_cancel = honor_cancel
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel = None

    def __call__(self, mic, loop, out, balance=0.5, normalize=True,
                 cancel=None, measured=None):
        self.cancel = cancel
        self.started.set()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not self.release.is_set():
            if self.honor_cancel and cancel is not None and cancel.is_set():
                raise MixdownCancelled("afbrudt")
            time.sleep(0.01)
        return out


@pytest.fixture
def dialog(qapp, home, messages, monkeypatch):
    mix = BlockingMix()
    monkeypatch.setattr(sd, "mixdown", mix)
    played = []
    monkeypatch.setattr(sd.SaveDialog, "_play",
                        lambda self, path: played.append(path))
    result = make_result(temp_recording_dir())
    dlg = sd.SaveDialog(result, 0.5, True, titles=[], parent=None)
    dlg.mix = mix
    dlg.played = played
    dlg.show()
    yield dlg
    mix.release.set()
    worker = dlg._preview_worker if shiboken6.isValid(dlg) else None
    if worker is not None and shiboken6.isValid(worker):
        worker.wait(10_000)
    if shiboken6.isValid(dlg):
        shiboken6.delete(dlg)


def _start_preview(dlg):
    dlg._on_listen()
    assert dlg.mix.started.wait(5)
    worker = dlg._preview_worker
    assert worker.isRunning()
    return worker


def _leave(dlg, how, messages):
    if how == "esc":
        QTest.keyClick(dlg, Qt.Key_Escape)
    elif how == "x":
        dlg.close()
    elif how == "save":
        dlg._title_edit.setText("Prøvesang")
        dlg._on_save()
    elif how == "delete":
        messages.answers["Slet optagelse"] = "Ja"
        dlg._on_delete()


EXPECTED = {"esc": ("keep",), "x": ("keep",), "save": ("save", "Prøvesang", 0.5),
            "delete": ("delete",)}


@pytest.mark.parametrize("how", ["esc", "x", "save", "delete"])
def test_leaving_while_mixing_cancels_and_waits(dialog, messages, how):
    worker = _start_preview(dialog)
    t0 = time.monotonic()
    _leave(dialog, how, messages)
    assert time.monotonic() - t0 < 3.0            # ingen 15-sekunders frys
    assert not worker.isRunning()                 # tråden er ventet ud
    assert dialog.mix.cancel.is_set()
    assert dialog.result_action == EXPECTED[how]
    assert not dialog.isVisible()
    pump(100)
    assert dialog.played == []                    # ingen afspilning bagefter
    assert "Prøvelyt" not in messages.titles()    # afbrudt er ikke en fejl
    shiboken6.delete(dialog)                      # som når exec() er færdig


def test_unkillable_mix_neither_freezes_nor_kills_thread(dialog, messages,
                                                         monkeypatch):
    """Skulle ffmpeg ikke lade sig stoppe, må dialogen hverken fryse eller
    tage tråden med sig i graven."""
    monkeypatch.setattr(sd.SaveDialog, "_PREVIEW_WAIT_MS", 200)
    dialog.mix.honor_cancel = False
    worker = _start_preview(dialog)
    t0 = time.monotonic()
    QTest.keyClick(dialog, Qt.Key_Escape)
    assert time.monotonic() - t0 < 2.0
    assert dialog.result_action == ("keep",)
    shiboken6.delete(dialog)                      # tråden må ikke følge med
    assert shiboken6.isValid(worker) and worker.isRunning()
    dialog.mix.release.set()
    assert wait_until(lambda: not shiboken6.isValid(worker)
                      or worker.isFinished(), 5000)
    pump(50)


def test_delete_confirmation_uses_danish_buttons(dialog, messages):
    messages.answers["Slet optagelse"] = "Nej"
    dialog._on_delete()
    box = messages.get("Slet optagelse")
    assert box["buttons"] == ("Ja", "Nej")
    assert box["default"] == "Nej"
    assert dialog.result_action is None

