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
        self.auto = None
        self.calls = 0
        self.measured = {}

    def __call__(self, mic, loop, out, balance=0.5, normalize=True,
                 cancel=None, measured=None, auto=False):
        self.cancel = cancel
        self.auto = auto
        self.calls += 1
        self.started.set()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not self.release.is_set():
            if self.honor_cancel and cancel is not None and cancel.is_set():
                raise MixdownCancelled("afbrudt")
            time.sleep(0.01)
        if measured is not None:
            measured.update(self.measured)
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


EXPECTED = {"esc": ("keep",), "x": ("keep",),
            "save": ("save", "Prøvesang", 0.5, False), "delete": ("delete",)}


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



# ── Auto-balance ────────────────────────────────────────────────────────────


def _finish_preview(dlg):
    dlg.mix.release.set()
    assert wait_until(lambda: dlg.played, 5000)
    dlg.mix.release.clear()
    dlg.mix.started.clear()


def test_save_carries_the_auto_choice(dialog):
    dialog._balance.set_auto(True)
    dialog._title_edit.setText("Prøvesang")
    dialog._on_save()
    assert dialog.result_action == ("save", "Prøvesang", 0.5, True)


def test_dialog_starts_with_the_auto_choice_it_was_given(qapp, home):
    dlg = sd.SaveDialog(make_result(temp_recording_dir()), 0.5, True,
                        titles=[], auto=True)
    assert dlg._balance.auto is True
    dlg.deleteLater()


def test_preview_uses_auto_and_says_what_it_did(dialog):
    dialog._balance.set_auto(True)
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1,
                           "auto_voice_over_melody_lu": 14.1,
                           "auto_sung_s": 89.9, "balance": 0.24}
    assert dialog._auto_hint.isHidden()
    _start_preview(dialog)
    assert dialog.mix.auto is True
    _finish_preview(dialog)
    assert not dialog._auto_hint.isHidden()
    assert "8,1 dB ned" in dialog._auto_hint.text()
    # Dialogen er vokset, så teksten ikke klemmes
    lay = dialog.layout()
    assert dialog.height() >= lay.totalHeightForWidth(dialog.width())


@pytest.mark.parametrize("measured, expected", [
    ({"auto": True, "auto_shift_db": 3.5}, "3,5 dB op"),
    ({"auto": True, "auto_shift_db": 0.02}, "allerede"),
    ({"auto": True, "auto_shift_db": None}, "kunne ikke"),
])
def test_auto_hint_texts(dialog, measured, expected):
    dialog._balance.set_auto(True)
    dialog.mix.measured = measured
    _start_preview(dialog)
    _finish_preview(dialog)
    assert expected in dialog._auto_hint.text()


def test_no_hint_when_auto_was_not_measured(dialog):
    """Auto af, eller skyderen helt ude: der er intet at fortælle."""
    dialog.mix.measured = {"auto": False, "balance": 0.5}
    _start_preview(dialog)
    _finish_preview(dialog)
    assert dialog._auto_hint.isHidden()


def test_hint_only_shows_for_the_mix_that_was_heard(dialog):
    """Teksten hører til det mix, man hørte. Flyttes skyderen, forsvinder
    den, og den kommer igen, når skyderen står, som da der blev mixet."""
    dialog._balance.set_auto(True)
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1}
    _start_preview(dialog)
    _finish_preview(dialog)
    assert not dialog._auto_hint.isHidden()
    dialog._balance.set_value(0.0)          # kun melodi: auto gør intet
    assert dialog._auto_hint.isHidden()
    dialog._balance.set_value(0.5)
    assert not dialog._auto_hint.isHidden()


def test_hint_returns_when_cached_mix_is_replayed(dialog):
    dialog._balance.set_auto(True)
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1}
    _start_preview(dialog)
    _finish_preview(dialog)
    dialog._balance.set_auto(False)
    dialog._balance.set_auto(True)
    dialog._on_listen()                     # samme mix: ingen ny mixning
    assert dialog.mix.calls == 1
    assert "8,1 dB ned" in dialog._auto_hint.text()
    assert not dialog._auto_hint.isHidden()


def test_toggling_auto_after_preview_mixes_again_and_hides_old_hint(dialog):
    dialog._balance.set_auto(True)
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1}
    _start_preview(dialog)
    _finish_preview(dialog)
    dialog._on_listen()                     # samme valg: ingen ny mix
    assert dialog.mix.calls == 1
    dialog._balance.set_auto(False)
    assert dialog._auto_hint.isHidden()     # gælder ikke længere
    dialog.mix.measured = {"auto": False}
    _start_preview(dialog)
    assert dialog.mix.calls == 2
    assert dialog.mix.auto is False
