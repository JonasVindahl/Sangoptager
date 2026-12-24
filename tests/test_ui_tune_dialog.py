"""Stemningen af mikrofonen: ordene, hvornår den er færdig, og at mikrofonen
altid slippes igen. Reglerne for selve niveauet er dækket i test_tuning.py."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sangoptager.audio.capture import CaptureError, Levels
from sangoptager.audio.tuning import Advice, Level
from sangoptager.ui import tune_dialog as td
from sangoptager.ui.tune_dialog import TuneDialog, advice_text
from uihelpers import StubRecorder, pump, wait_until

FITS = Levels(0.1, 0.25)            # -12 dB
LOUD = Levels(0.3, 0.7)             # -3 dB
SOFT = Levels(0.01, 0.05)           # -26 dB
SILENT = Levels(0.0, 0.0)


@pytest.fixture
def clock(monkeypatch):
    """Uret i dialogen, så testene ikke skal synge i tre rigtige sekunder."""
    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now
    fake = Clock()
    monkeypatch.setattr(td, "time", fake)
    return fake


@pytest.fixture
def dialog(qapp, clock):
    StubRecorder.fail_monitor = []
    recorder = StubRecorder()
    dlg = TuneDialog(recorder)
    dlg.show()
    dlg._start()
    dlg._poll.stop()                # testene slår selv takten
    yield dlg
    dlg.close()
    dlg.deleteLater()


def sing(dlg, clock, levels, seconds):
    for _ in range(round(seconds / 0.08)):
        clock.now += 0.08
        dlg._recorder.mic_bytes += 1
        dlg._recorder.mic_levels = levels
        dlg._tick()


def test_words_say_which_way_to_turn():
    assert advice_text(Advice(Level.LOW))[0] == "Skru op"
    assert "med uret" in advice_text(Advice(Level.LOW))[1]
    assert advice_text(Advice(Level.HIGH))[0] == "Skru lidt ned"
    assert "mod uret" in advice_text(Advice(Level.HIGH))[1]
    assert advice_text(Advice(Level.CLIPPING))[0] == "Skru ned"


@pytest.mark.parametrize("name, shown", [
    ("Mikrofon (Samson G-Track Pro)", "Samson G-Track Pro"),
    # Windows sætter et tal foran, når mikrofonen har siddet i et andet stik
    ("Mikrofon (2- Samson G-Track Pro)", "Samson G-Track Pro"),
    ("Mikrofon (Realtek(R) Audio)", "Realtek(R) Audio"),
    ("default", "default"),
])
def test_the_microphone_is_called_what_it_says_on_it(name, shown):
    assert td._model(name) == shown


def test_no_decibels_are_shown():
    for level in Level:
        for done in (True, False):
            assert "dB" not in " ".join(advice_text(Advice(level, done=done)))


def test_silence_gets_more_and_more_help():
    texts = [advice_text(Advice(Level.QUIET, quiet_s=s))[1] for s in (0, 7, 16)]
    assert "kraftigste sted" in texts[0]
    assert "med uret" in texts[1]
    assert "slået fra" in texts[2]


def test_becomes_tuned_and_stays_so_in_the_pause(dialog, clock):
    assert not dialog.tuned
    sing(dialog, clock, FITS, 1)
    assert dialog._say.text() == "Passer" and not dialog.tuned
    sing(dialog, clock, FITS, 4)
    assert dialog.tuned
    sing(dialog, clock, SILENT, 5)
    assert dialog.tuned
    assert dialog._say.text() == "Passer"
    assert "optage nu" in dialog._sub.text()


def test_turned_too_far_afterwards_is_not_tuned(dialog, clock):
    sing(dialog, clock, FITS, 5)
    assert dialog.tuned
    sing(dialog, clock, LOUD, 3)
    assert dialog._say.text() == "Skru lidt ned"
    assert not dialog.tuned
    assert dialog._picture.turn == -1


def test_too_soft_points_clockwise(dialog, clock):
    sing(dialog, clock, SOFT, 4)
    assert dialog._say.text() in ("Skru op", "Skru lidt op")
    assert dialog._picture.turn == 1


def test_the_window_never_changes_size(dialog, clock):
    size = dialog.size()
    top = dialog._meter.y()
    for levels in (SILENT, SOFT, FITS, LOUD, Levels(0.5, 1.0, True)):
        sing(dialog, clock, levels, 4)
        pump(20)
        assert dialog.size() == size
        assert dialog._meter.y() == top
        assert (dialog._sub.heightForWidth(dialog._sub.width())
                <= dialog._sub.height())


def test_pulled_cable_is_said_and_forgotten_when_it_is_back(dialog, clock):
    sing(dialog, clock, FITS, 1)
    clock.now += 2.5                # ingen nye data
    dialog._tick()
    assert dialog._say.text() == "Ingen lyd"
    assert "USB" in dialog._sub.text()
    sing(dialog, clock, FITS, 0.5)
    assert dialog._say.text() == "Passer"


@pytest.mark.parametrize("way", ["button", "escape", "close"])
def test_every_way_out_releases_the_microphone(dialog, way):
    assert dialog._recorder.monitoring
    if way == "button":
        dialog._done_btn.click()
    elif way == "escape":
        QTest.keyClick(dialog, Qt.Key_Escape)
    else:
        dialog.close()
    assert not dialog._recorder.monitoring
    assert not dialog.isVisible()


def test_the_ceiling_is_handed_on(dialog, clock):
    sing(dialog, clock, Levels(0.1, 0.2, False, 0.6), 1)
    dialog._done_btn.click()
    assert dialog.ceiling == 0.6


@pytest.mark.parametrize("error, text", [
    (CaptureError("Ingen mikrofon fundet. Sæt den i USB-stikket."), "USB-stikket"),
    (OSError(-9996, "Invalid device"), "USB-kabel"),
])
def test_missing_microphone_is_explained_in_plain_words(qapp, error, text):
    StubRecorder.fail_monitor = [error]
    dlg = TuneDialog(StubRecorder())
    dlg.show()
    assert wait_until(lambda: dlg.failed, 2000)
    assert dlg._say.text() == "Ingen mikrofon"
    assert text in dlg._sub.text()
    assert "9996" not in dlg._sub.text()
    dlg.close()
    assert not dlg.tuned
    dlg.deleteLater()


def test_closed_before_the_microphone_was_opened(qapp):
    """Mikrofonen åbnes først, når vinduet er tegnet. Er det lukket forinden,
    må den ikke blive åbnet bagefter og stå åben."""
    StubRecorder.fail_monitor = []
    dlg = TuneDialog(StubRecorder())
    dlg.show()
    dlg.close()
    pump(150)
    assert not dlg._recorder.monitoring
    dlg.deleteLater()
