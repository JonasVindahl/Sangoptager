"""Beskedbokse med danske knapper, og balance-skyderens afrunding."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QMessageBox

from sangoptager.ui import widgets
from sangoptager.ui.widgets import BalanceSlider, show_message

UI_DIR = os.path.dirname(widgets.__file__)


def _answer_box(action):
    """Udfør action på den beskedboks, der åbner om lidt."""
    seen = {}

    def run():
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(20, run)
            return
        seen["buttons"] = [b.text() for b in box.findChildren(QAbstractButton)
                           if b.isVisibleTo(box) and b.text()]
        seen["details"] = box.detailedText()
        action(box)
    QTimer.singleShot(20, run)
    return seen


def test_show_message_has_danish_buttons_and_details(qapp):
    seen = _answer_box(lambda box: QTest.keyClick(box, Qt.Key_Escape))
    answer = show_message(None, "Titel", "Tekst", buttons=("Ja", "Nej"),
                          default="Ja", escape="Nej", details="teknik")
    assert answer == "Nej"
    assert "Ja" in seen["buttons"] and "Nej" in seen["buttons"]
    assert not {"&Yes", "Yes", "&No", "No"} & set(seen["buttons"])
    assert seen["details"] == "teknik"


def test_show_message_without_escape_returns_none_on_esc(qapp):
    _answer_box(lambda box: QTest.keyClick(box, Qt.Key_Escape))
    answer = show_message(None, "Titel", "Tekst", buttons=("Gendan", "Slet"),
                          default="Gendan")
    assert answer is None


def test_show_message_returns_clicked_button(qapp):
    def click_slet(box):
        button = next(b for b in box.findChildren(QAbstractButton)
                      if b.text() == "Slet")
        QTest.mouseClick(button, Qt.LeftButton)
    _answer_box(click_slet)
    assert show_message(None, "T", "x", buttons=("Gendan", "Slet"),
                        default="Gendan") == "Slet"


def test_ui_uses_the_danish_helper_everywhere():
    """Qt's standardknapper (Yes/No/OK) er engelske. De to UI-filer skal
    gå gennem show_message i stedet for QMessageBox' statiske funktioner."""
    for name in ("main_window.py", "save_dialog.py"):
        with open(os.path.join(UI_DIR, name), encoding="utf-8") as fh:
            source = fh.read()
        for call in ("QMessageBox.question(", "QMessageBox.warning(",
                     "QMessageBox.critical(", "QMessageBox.information("):
            assert call not in source, f"{name} bruger {call}"


def test_balance_slider_rounds_instead_of_truncating(qapp):
    for value in (0.29, 0.57, 0.58):
        assert BalanceSlider(value).value == value
        slider = BalanceSlider(0.5)
        slider.set_value(value)
        assert slider.value == value


# ── Auto-knappen ────────────────────────────────────────────────────────────

def _label(slider):
    return slider._value_label.text()


def test_auto_label_shows_fine_tuning_around_auto(qapp):
    slider = BalanceSlider(0.5, auto=True)
    assert slider.auto is True
    assert _label(slider) == "auto"
    slider.set_value(0.6)
    assert _label(slider) == "auto · stemme 2,8 dB op"
    slider.set_value(0.4)
    assert _label(slider) == "auto · melodi 2,8 dB op"
    slider.set_value(0.0)
    assert _label(slider) == "kun melodi"
    slider.set_value(1.0)
    assert _label(slider) == "kun stemme"


def test_without_auto_the_label_is_as_before(qapp):
    slider = BalanceSlider(0.5, auto=False)
    assert slider.auto is False
    assert _label(slider) == "neutral"
    slider.set_value(0.6)
    assert _label(slider) == "40 · 60"


def test_toggling_auto_updates_label_and_signals(qapp):
    slider = BalanceSlider(0.5, auto=False)
    seen = []
    slider.autoChanged.connect(seen.append)
    slider._auto_btn.click()
    assert slider.auto is True and seen == [True]
    assert _label(slider) == "auto"
    slider.set_auto(False)
    assert seen == [True, False]
    assert _label(slider) == "neutral"


def test_auto_button_never_takes_space_from_the_main_window(qapp):
    """Mellemrum starter og stopper optagelsen i hovedvinduet. En knap med
    fokus ville tage tasten."""
    from PySide6.QtCore import Qt

    steady = BalanceSlider(0.5, steady=True)
    assert steady._auto_btn.focusPolicy() == Qt.NoFocus
    loose = BalanceSlider(0.5)
    assert loose._auto_btn.focusPolicy() == Qt.TabFocus  # klik flytter ikke fokus
    assert not loose._auto_btn.autoDefault()             # Enter er stadig Gem


# ── Klip-advarslen i gem-dialogen ───────────────────────────────────────────

def test_clipping_warning_says_to_move_the_balance(qapp, home, messages):
    """Rådet "skru ned for mikrofonen" er kun halvt. Appen måler ikke de to
    spor mod hinanden, så stemmen bliver lavere i den færdige fil, medmindre
    balancen flyttes med. Det var netop det, der gav skæv balance, første
    gang advarslen blev fulgt (v1.16.0)."""
    from sangoptager.audio.capture import RecordingResult, TrackStats
    from sangoptager.ui.save_dialog import SaveDialog

    mic = TrackStats(rms_peak=0.7, true_peak=1.0, clipped_seconds=2.0,
                     seconds=30.0)
    loop = TrackStats(rms_peak=0.3, true_peak=0.5, seconds=30.0)
    dlg = SaveDialog(RecordingResult(None, None, 30.0, mic=mic, loop=loop),
                     0.5, True, titles=[], parent=None)
    try:
        clip = [w for w in dlg._warnings() if "forvrænget" in w]
        assert len(clip) == 1
        assert "balance" in clip[0].lower()
        assert "Stemme" in clip[0]
    finally:
        dlg.deleteLater()


def test_clipping_warning_with_auto_does_not_say_move_the_slider(qapp, home,
                                                                messages):
    """Med Auto retter mixet selv forholdet. Flyttede man også skyderen mod
    Stemme, ville stemmen ende for højt."""
    from sangoptager.audio.capture import RecordingResult, TrackStats
    from sangoptager.ui.save_dialog import SaveDialog

    mic = TrackStats(rms_peak=0.7, true_peak=1.0, clipped_seconds=2.0,
                     seconds=30.0)
    loop = TrackStats(rms_peak=0.3, true_peak=0.5, seconds=30.0)
    dlg = SaveDialog(RecordingResult(None, None, 30.0, mic=mic, loop=loop),
                     0.5, True, titles=[], parent=None, auto=True)
    try:
        clip = [w for w in dlg._warnings() if "forvrænget" in w]
        assert len(clip) == 1
        assert "Auto-balancen" in clip[0]
        assert "mod Stemme" not in clip[0]
    finally:
        dlg.deleteLater()


def test_clipping_warning_without_melody_track_skips_balance_advice(
        qapp, home, messages):
    """Kun stemmen er optaget: der er ingen melodi og ingen balance at
    flytte."""
    from sangoptager.audio.capture import RecordingResult, TrackStats
    from sangoptager.ui.save_dialog import SaveDialog

    mic = TrackStats(rms_peak=0.7, true_peak=1.0, clipped_seconds=2.0,
                     seconds=30.0)
    for auto in (False, True):
        dlg = SaveDialog(RecordingResult(None, None, 30.0, mic=mic, loop=None),
                         0.5, True, titles=[], parent=None, auto=auto)
        try:
            clip = [w for w in dlg._warnings() if "forvrænget" in w]
            assert len(clip) == 1
            assert "melodien" not in clip[0]
            assert "balance" not in clip[0].lower()
        finally:
            dlg.deleteLater()


def test_details_button_is_danish_in_both_states(qapp):
    """Qt sætter selv "Show Details..." / "Hide Details..." på knappen og
    skifter mellem dem ved hvert klik. Appens eneste bruger læser dansk."""
    labels = []

    def toggle_twice(box):
        def detail_button():
            return next(b for b in box.findChildren(QAbstractButton)
                        if "etalje" in b.text() or "etail" in b.text())
        labels.append(detail_button().text())
        QTest.mouseClick(detail_button(), Qt.LeftButton)
        labels.append(detail_button().text())
        QTest.mouseClick(detail_button(), Qt.LeftButton)
        labels.append(detail_button().text())
        QTest.keyClick(box, Qt.Key_Escape)
    _answer_box(toggle_twice)
    show_message(None, "Titel", "Tekst", details="teknik")
    assert labels == ["Vis detaljer…", "Skjul detaljer…", "Vis detaljer…"]
