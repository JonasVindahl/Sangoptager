"""Gem-dialogens prøvelyt må aldrig vælte appen.

Før: Esc mens prøvelyt-mixet kørte nedlagde en kørende QThread (proces-
abort, exit 134), og Gem/X ventede op til 15 sekunder, før det samme skete.
Nu annulleres mixet og tråden ventes ud, uanset hvilken vej man forlader
dialogen.
"""

from __future__ import annotations

import datetime
import threading
import time

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sangoptager.audio.mixdown import MixdownCancelled
from sangoptager.settings import temp_recording_dir
from sangoptager.ui import save_dialog as sd
from sangoptager.ui.dates import day_text, duration_text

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
    dlg = sd.SaveDialog(result, 0.5, True, titles=[], parent=None, auto=True)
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
        messages.answers["Slet optagelse"] = "Slet"
        dlg._on_delete()


EXPECTED = {"esc": ("keep",), "x": ("keep",),
            "save": ("save", "Prøvesang", 0.5), "delete": ("delete",)}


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
    messages.answers["Slet optagelse"] = "Behold"
    dialog._on_delete()
    box = messages.get("Slet optagelse")
    assert box["buttons"] == ("Slet", "Behold")
    assert box["default"] == "Behold"
    assert dialog.result_action is None



# ── Auto-balance ────────────────────────────────────────────────────────────


def _finish_preview(dlg):
    dlg.mix.release.set()
    assert wait_until(lambda: dlg.played, 5000)
    dlg.mix.release.clear()
    dlg.mix.started.clear()


def test_enter_saves_once(dialog, monkeypatch):
    """Enter i titelfeltet når både feltets signal og dialogens standardknap."""
    calls = []
    real = dialog._finish
    monkeypatch.setattr(dialog, "_finish",
                        lambda action: (calls.append(action), real(action)))
    dialog._title_edit.setText("Prøvesang")
    QTest.keyClick(dialog._title_edit, Qt.Key_Return)
    assert calls == [("save", "Prøvesang", 0.5)]


def test_enter_without_a_title_asks_once(dialog, messages):
    QTest.keyClick(dialog._title_edit, Qt.Key_Return)
    assert messages.titles() == ["Mangler navn"]
    assert dialog.result_action is None


def test_preview_uses_auto_and_says_what_it_did(dialog):
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1,
                           "auto_voice_over_melody_lu": 14.1,
                           "auto_sung_s": 89.9, "balance": 0.24}
    assert dialog._auto_hint.isHidden()
    _start_preview(dialog)
    assert dialog.mix.auto is True
    _finish_preview(dialog)
    assert not dialog._auto_hint.isHidden()
    assert "stemmen ned" in dialog._auto_hint.text()
    # Dialogen er vokset, så teksten ikke klemmes
    lay = dialog.layout()
    assert dialog.height() >= lay.totalHeightForWidth(dialog.width())


@pytest.mark.parametrize("measured, expected", [
    ({"auto": True, "auto_shift_db": 3.5}, "stemmen op"),
    ({"auto": True, "auto_shift_db": 0.3}, "allerede"),
    ({"auto": True, "auto_shift_db": None}, "kunne ikke"),
])
def test_auto_hint_texts(dialog, measured, expected):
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
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1}
    _start_preview(dialog)
    _finish_preview(dialog)
    assert not dialog._auto_hint.isHidden()
    dialog._balance.set_value(0.0)          # kun melodi: auto gør intet
    assert dialog._auto_hint.isHidden()
    dialog._balance.set_value(0.5)
    assert not dialog._auto_hint.isHidden()


def test_same_balance_is_played_again_without_a_new_mix(dialog):
    dialog.mix.measured = {"auto": True, "auto_shift_db": -8.1}
    _start_preview(dialog)
    _finish_preview(dialog)
    dialog._on_listen()
    assert dialog.mix.calls == 1
    dialog._balance.set_value(0.6)
    _start_preview(dialog)
    assert dialog.mix.calls == 2
    assert dialog._auto_hint.isHidden()     # gælder ikke længere


def test_a_normal_song_has_no_notices(dialog):
    assert dialog._warnings() == []


@pytest.mark.parametrize("seconds, text", [
    (0, "0 sekunder"), (1, "1 sekund"), (60, "1 minut"),
    (214, "3 minutter og 34 sekunder"), (121, "2 minutter og 1 sekund")])
def test_duration_is_said_in_words(seconds, text):
    assert duration_text(seconds) == text


def test_days_are_said_in_words():
    today = datetime.date(2026, 12, 23)
    assert day_text(today, today) == "i dag"
    assert day_text(datetime.date(2026, 12, 22), today) == "i går"
    assert day_text(datetime.date(2026, 5, 1), today) == "1. maj"
    assert day_text(datetime.date(2025, 12, 31), today) == "31. december 2025"


# ── Prøvelyt og stemning på samme tid ──────────────────────────────────────


def test_a_finished_preview_never_plays_into_the_tuning(dialog):
    """Mixet kan blive færdigt, mens der stemmes. Begyndte det at spille, ville
    mikrofonen blive stemt efter højttaleren."""
    from PySide6.QtWidgets import QLabel, QPushButton

    _start_preview(dialog)

    def tune():
        dialog.mix.release.set()
        assert wait_until(lambda: dialog._listen_btn.isEnabled(), 5000)
        assert dialog.played == []
        return False
    dialog._on_tune = tune
    dialog._tune(QPushButton(), QLabel())
    assert dialog.played == []
    assert dialog._listen_btn.text() == "Lyt først"
    dialog._on_listen()                 # ligger klar, og mixes ikke igen
    assert len(dialog.played) == 1 and dialog.mix.calls == 1


# ── Lave skærme ────────────────────────────────────────────────────────────


def _troubled(folder):
    """En optagelse, der giver så mange advarsler som muligt på én gang."""
    from sangoptager.audio.capture import GapReport

    result = make_result(folder)
    result.duration = 200.0
    result.mic.clipped_seconds = 12.0
    result.mic.write_failed = True
    result.mic.overflows = 3
    result.loop.tail_silence = 40.0
    result.loop.gaps = GapReport(4, 9.0)
    return result


@pytest.fixture
def themed(qapp):
    """Højderne afhænger af skriften, så de måles med appens egen."""
    from sangoptager.ui.theme import apply_theme

    apply_theme(qapp)


@pytest.mark.parametrize("room", [440, 530, 2000])
def test_gem_can_always_be_reached(themed, home, messages, monkeypatch, room):
    """1080 pixels ved 175 % giver omkring 530. Med flere advarsler lå Gem
    under skærmens kant."""
    from PySide6.QtCore import QPoint

    monkeypatch.setattr(sd, "screen_room", lambda widget: room)
    dlg = sd.SaveDialog(_troubled(temp_recording_dir()), 0.5, True,
                        on_tune=lambda: False)
    dlg.show()
    pump(50)
    assert dlg.height() <= room
    save = next(b for b in dlg.findChildren(sd.QPushButton)
                if b.text() == "Gem")
    assert (save.mapTo(dlg, QPoint(0, save.height())).y()
            <= dlg.contentsRect().bottom() + 1)
    assert save.height() >= save.minimumSizeHint().height()
    bar = dlg.findChild(sd.Shrinkable).verticalScrollBar()
    assert (bar.maximum() > 0) == (room < 2000)
    dlg.close()
    shiboken6.delete(dlg)


def test_one_warning_needs_no_scroll_bar(themed, home, messages, monkeypatch):
    monkeypatch.setattr(sd, "screen_room", lambda widget: 700)
    result = make_result(temp_recording_dir())
    result.mic.clipped_seconds = 12.0
    dlg = sd.SaveDialog(result, 0.5, True, on_tune=lambda: False)
    dlg.show()
    pump(50)
    assert dlg.findChild(sd.Shrinkable).verticalScrollBar().maximum() == 0
    dlg.close()
    shiboken6.delete(dlg)
