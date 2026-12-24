"""Indstillinger: valg af enheder, balancen når Auto skiftes, og at alt
gemmes, uanset hvordan vinduet lukkes."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sangoptager.settings import Settings
from sangoptager.ui import settings_dialog as sd
from sangoptager.ui.settings_dialog import DEFAULT_DEVICE, SettingsDialog
from uihelpers import pump, wait_until

MICS = ["Mikrofon (G-Track Pro)", "Mikrofon (Webcam)"]
SPEAKERS = ["Højttalere (Realtek)"]


@pytest.fixture
def make(qapp, home):
    made = []

    def build(settings=None, mics=MICS, loops=SPEAKERS, **kw):
        dlg = SettingsDialog(settings or Settings(), mics, loops, **kw)
        dlg.show()
        made.append(dlg)
        return dlg
    yield build
    for dlg in made:
        dlg.done(0)
        dlg.deleteLater()


def _choose(row, text):
    next(a for a in row.menu.actions() if a.text() == text).trigger()


def test_picking_a_microphone(make):
    dlg = make()
    assert dlg._mic_row.value.text() == DEFAULT_DEVICE
    _choose(dlg._mic_row, MICS[1])
    assert dlg._mic_row.value.text() == MICS[1]
    assert dlg._settings.mic_device == MICS[1]
    assert dlg.devices_changed
    assert [a.text() for a in dlg._mic_row.menu.actions() if a.isChecked()] \
        == [MICS[1]]


def test_picking_the_same_device_changes_nothing(make):
    dlg = make(Settings(mic_device=MICS[0]))
    _choose(dlg._mic_row, MICS[0])
    assert not dlg.devices_changed


def test_back_to_the_windows_default(make):
    dlg = make(Settings(loop_device=SPEAKERS[0]))
    _choose(dlg._loop_row, DEFAULT_DEVICE)
    assert dlg._settings.loop_device is None
    assert dlg.devices_changed


def test_unplugged_device_is_shown_and_kept(make):
    dlg = make(Settings(mic_device="Mikrofon (Væk)"))
    assert "ikke tilsluttet" in dlg._mic_row.value.text()
    dlg.accept()
    assert Settings.load().mic_device == "Mikrofon (Væk)"


def test_no_melody_row_without_melody_sources(make):
    assert make(loops=[])._loop_row.isHidden()


@pytest.mark.parametrize("way", ["button", "escape", "close"])
def test_every_way_out_saves(make, way):
    dlg = make()
    dlg._artist_edit.setText("Opdigtet Navn")
    dlg._normalize_check.setChecked(False)
    if way == "button":
        dlg.accept()
    elif way == "escape":
        QTest.keyClick(dlg, Qt.Key_Escape)
    else:
        dlg.close()
    saved = Settings.load()
    assert saved.artist == "Opdigtet Navn"
    assert saved.normalize is False


def test_balance_starts_over_only_when_auto_is_changed(make):
    """Skyderen betyder noget andet med Auto end uden."""
    dlg = make(Settings(balance=0.8, auto_balance=True))
    dlg.accept()
    assert Settings.load().balance == 0.8
    dlg = make(Settings(balance=0.8, auto_balance=True))
    dlg._auto_check.setChecked(False)
    dlg.accept()
    saved = Settings.load()
    assert saved.auto_balance is False and saved.balance == 0.5


def test_raw_tracks_are_counted(make, monkeypatch):
    monkeypatch.setattr(sd, "archive_size", lambda: (312, 14 * 10 ** 9))
    dlg = make()
    assert wait_until(lambda: "312" in dlg._raw_row.value.text(), 3000)
    assert "GB" in dlg._raw_row.value.text()


def test_new_folder_is_shown_and_saved(make, monkeypatch, tmp_path):
    chosen = str(tmp_path / "Ny mappe")
    monkeypatch.setattr(sd.QFileDialog, "getExistingDirectory",
                        lambda *a: chosen)
    dlg = make()
    dlg._browse()
    assert dlg._dir_row.value.text() == chosen
    dlg.accept()
    assert Settings.load().output_dir == chosen


def test_update_answers_are_plain_words(make):
    found = []
    dlg = make(on_update_found=found.append)
    dlg._update_check_failed("SSL: CERTIFICATE_VERIFY_FAILED")
    assert "SSL" not in dlg._update_status.text()
    assert dlg._check_btn.isEnabled()
    dlg._update_none()
    assert dlg._update_status.text() == "Nyeste version"

    class Info:
        tag = "v99.0.0"
    dlg._update_available(Info())
    assert "v99.0.0" in dlg._update_status.text()
    assert len(found) == 1


@pytest.mark.parametrize("room", [440, 2000])
@pytest.mark.parametrize("folder", [
    "C:\\Sange",
    "/tmp/en-lang-sti-uden-mellemrum/som-ombrydes-et-andet-sted/Sange",
    "C:\\Users\\Navn Efternavn\\Documents\\Synkroniserede mapper\\Musik\\Sange"])
def test_done_can_always_be_reached(qapp, make, monkeypatch, room, folder):
    from sangoptager.ui.theme import apply_theme

    apply_theme(qapp)       # højderne afhænger af skriften
    monkeypatch.setattr(sd, "screen_room", lambda widget: room)
    dlg = make(Settings(output_dir=folder))
    pump(50)
    assert dlg.height() <= room
    bar = dlg.findChild(sd.Shrinkable).verticalScrollBar()
    assert (bar.maximum() > 0) == (room == 440)


def test_the_focused_button_can_be_seen(qapp, make, monkeypatch):
    """Med Tab fra Færdig og rundt til den første knap igen lå den over
    kanten af det, der vises."""
    from PySide6.QtCore import QPoint

    from sangoptager.ui.theme import apply_theme

    apply_theme(qapp)
    monkeypatch.setattr(sd, "screen_room", lambda widget: 440)
    dlg = make()
    dlg.activateWindow()
    pump(50)
    area = dlg.findChild(sd.Shrinkable)
    seen = 0
    for _ in range(2 * 9):
        QTest.keyClick(dlg.focusWidget(), Qt.Key_Tab)
        pump(5)
        now = dlg.focusWidget()
        if area.widget().isAncestorOf(now):
            top = now.mapTo(area.viewport(), QPoint(0, 0)).y()
            assert top >= 0, now
            assert top + now.height() <= area.viewport().height(), now
            seen += 1
    assert seen > 9
