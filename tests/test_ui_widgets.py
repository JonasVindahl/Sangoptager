"""Beskedbokse med danske knapper, måleren, uret, balancen og klip-beskeden."""

from __future__ import annotations

import os

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QLabel,
    QMessageBox,
    QPushButton,
)

from sangoptager.audio.capture import RecordingResult, TrackStats
from sangoptager.audio.tuning import Level, Reading
from sangoptager.ui import theme, widgets
from sangoptager.ui.save_dialog import SaveDialog
from sangoptager.ui.widgets import (
    BalanceSlider,
    FieldMeter,
    InfoRow,
    StatusText,
    TimerLabel,
    show_message,
)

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
    """Qt's standardknapper (Yes/No/OK) er engelske. Alle UI-filer skal
    gå gennem show_message i stedet for QMessageBox' statiske funktioner."""
    for name in sorted(f for f in os.listdir(UI_DIR) if f.endswith(".py")):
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


# ── Lydbalancens ord ────────────────────────────────────────────────────────

def _label(slider):
    return slider._value_label.text()


@pytest.mark.parametrize("value, with_auto, without", [
    (0.5, "Auto", "Lige meget"),
    (0.55, "Auto, lidt mere stemme", "Lidt mere stemme"),
    (0.8, "Auto, mere stemme", "Mere stemme"),
    (0.45, "Auto, lidt mere melodi", "Lidt mere melodi"),
    (0.2, "Auto, mere melodi", "Mere melodi"),
    (0.0, "Kun melodi", "Kun melodi"), (1.0, "Kun stemme", "Kun stemme")])
def test_balance_is_said_in_words(qapp, value, with_auto, without):
    assert _label(BalanceSlider(value, auto=True)) == with_auto
    assert _label(BalanceSlider(value, auto=False)) == without


def test_slider_ignores_wheel_and_jump_keys(qapp):
    """Balancen må ikke flytte sig, fordi nogen scroller hen over den."""
    slider = BalanceSlider(0.5)
    slider.show()
    bar = slider._slider
    pos = QPointF(bar.width() / 2, bar.height() / 2)
    wheel = QWheelEvent(pos, bar.mapToGlobal(pos), QPoint(0, 0),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    QApplication.sendEvent(bar, wheel)
    for key in (Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown):
        QTest.keyClick(bar, key)
    assert slider.value == 0.5
    QTest.keyClick(bar, Qt.Key_Right)          # piletasterne virker stadig
    assert slider.value == 0.51


# ── Måleren og uret ─────────────────────────────────────────────────────────

def _pixel(widget, x_share):
    image = widget.grab().toImage()
    ratio = image.width() / widget.width()
    return image.pixelColor(int(widget.width() * x_share * ratio),
                            image.height() - int(6 * ratio)).name()


@pytest.mark.parametrize("level, pos, field, color", [
    (Level.LOW, 0.1, 0, theme.INK), (Level.FITS, 0.5, 1, theme.GREEN),
    (Level.HIGH, 0.8, 2, theme.INK), (Level.CLIPPING, 1.0, 2, theme.RED)])
def test_only_the_field_with_the_voice_is_filled(qapp, level, pos, field, color):
    meter = FieldMeter(40)
    meter.resize(300, meter.height())
    meter.set_reading(Reading(level, pos))
    # Midt mellem kanten og viseren i hvert felt
    for i, x in enumerate((0.25, 0.42, 0.72)):
        assert _pixel(meter, x) == (color if i == field else theme.PANEL), i


def test_needle_never_leaves_the_field_the_word_names(qapp):
    """Lige på grænsen holder ordet fast (hysterese). Viseren skal blive i
    det samme felt, ellers siger de to hver sit."""
    meter = FieldMeter(40)
    meter.set_reading(Reading(Level.FITS, 0.69))
    assert 1 / 3 < meter._shown < 2 / 3
    meter.set_reading(Reading(Level.HIGH, 0.64))
    for _ in range(20):
        meter.set_reading(Reading(Level.HIGH, 0.64))
    assert meter._shown > 2 / 3


def test_timer_digits_stand_still(qapp):
    """Skriftens 1-tal er smallere end de andre. 11:11 og 08:08 skal fylde
    det samme."""
    timer = TimerLabel()
    timer.resize(300, 60)

    def colon(text):
        timer.setText(text)
        image = timer.grab().toImage()
        rows = range(image.height())
        dark = [x for x in range(image.width() * 48 // 100,
                                 image.width() * 52 // 100)
                if any(image.pixelColor(x, y).lightness() < 140 for y in rows)]
        return min(dark), max(dark)
    timer.setStyleSheet("background: white;")
    assert colon("11:11") == colon("08:08")


def test_long_values_are_cut_instead_of_widening_the_window(qapp):
    row = InfoRow()
    row.set("Melodi", "Et meget langt enhedsnavn " * 10)
    assert row.minimumSizeHint().width() < 200


def test_status_reserves_two_lines(qapp):
    status = StatusText()
    empty = status.sizeHint().height()
    status.setFixedWidth(340)
    status.showMessage("Mikrofonen sender ingen lyd. Tjek, at USB-kablet "
                       "sidder fast.")
    assert status.heightForWidth(340) <= max(empty, status.minimumHeight())
    assert status.currentMessage().startswith("Mikrofonen")


# ── Klip-advarslen i gem-dialogen ───────────────────────────────────────────

def _clip_notice(*, auto, with_melody=True, seconds=2.0, **kw):
    mic = TrackStats(rms_peak=0.7, true_peak=1.0, clipped_seconds=seconds,
                     seconds=30.0)
    loop = (TrackStats(rms_peak=0.3, true_peak=0.5, seconds=30.0)
            if with_melody else None)
    dlg = SaveDialog(RecordingResult(None, None, 30.0, mic=mic, loop=loop),
                     0.5, True, titles=[], parent=None, auto=auto, **kw)
    notices = [w for w in dlg._warnings() if "forvrænget" in w.text]
    assert len(notices) == 1 and notices[0].serious
    return dlg, notices[0].text


def test_clipping_sends_him_to_the_knob_and_never_to_windows(qapp, home,
                                                            messages):
    """Niveauet i Windows er en dæmpning efter mikrofonen. Skrues der ned
    dér, er toppene stadig skåret af, og appen kunne bare ikke se det mere."""
    dlg, text = _clip_notice(auto=True, seconds=7.2)
    assert "7 sekunder" in text and "Stem mikrofonen" in text
    assert "Windows" not in text and "niveau" not in text
    assert "mod Stemme" not in text         # Auto retter selv forholdet
    dlg.deleteLater()


def test_clipping_without_auto_says_to_move_the_balance_too(qapp, home,
                                                            messages):
    """En stemt mikrofon giver en svagere stemme mod melodien. Uden Auto skal
    balancen flyttes med; det råd manglede i v1.16.0."""
    dlg, text = _clip_notice(auto=False)
    assert "lydbalancen mod Stemme" in text
    dlg.deleteLater()


def test_clipping_without_melody_track_skips_balance_advice(qapp, home,
                                                            messages):
    for auto in (False, True):
        dlg, text = _clip_notice(auto=auto, with_melody=False)
        assert "balance" not in text.lower()
        dlg.deleteLater()


def test_the_microphone_can_be_tuned_from_the_save_dialog(qapp, home, messages):
    calls = []

    def tune():
        calls.append(1)
        return len(calls) == 2      # første gang lukkes stemningen for tidligt
    dlg, _ = _clip_notice(auto=True, on_tune=tune)
    dlg.show()
    button = next(b for b in dlg.findChildren(QPushButton)
                  if b.text() == "Stem mikrofonen")
    button.click()
    assert button.isVisible()
    button.click()
    assert not button.isVisible()
    assert any("stemt til den næste" in label.text()
               for label in dlg.findChildren(QLabel))
    assert dlg.result_action is None        # sangen venter stadig på Gem
    dlg.close()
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
