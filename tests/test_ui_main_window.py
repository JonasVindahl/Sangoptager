"""Hovedvinduet må aldrig miste en optagelse.

Hver test svarer til en fejl, der er genskabt eller set i en ægte log: gem
der hænger, luk under gem, opdatering midt i en optagelse, Optag der sletter
en ikke-gemt sang, og en start() der fejler uden at appen kommer sig.
Optageren er en stub, og beskedboksene svares automatisk.
"""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QShortcut, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sangoptager.audio.capture import LOOP_FILENAME, MIC_FILENAME
from sangoptager.audio.mixdown import MixdownError
from sangoptager.rawarchive import raw_archive_dir
from sangoptager.settings import Settings, temp_recording_dir
from sangoptager.ui import main_window as mw
from sangoptager.update import UpdateInfo

from uihelpers import (
    FakeSaveDialog,
    StubRecorder,
    make_result,
    press_record,
    pump,
    wait_until,
    write_wav,
)


def _temp_tracks():
    tmp = temp_recording_dir()
    return sorted(f for f in (os.listdir(tmp) if os.path.isdir(tmp) else [])
                  if f.endswith(".wav"))


def _record_and_save(win, title="Testsang", balance=0.5, auto=True):
    """Optag → Stop → Gem i (den falske) gem-dialog."""
    FakeSaveDialog.actions.append(("save", title, balance, auto))
    press_record(win)
    assert win.recording
    press_record(win)


def _saving(win):
    return win._worker is not None and win._worker.isRunning()


def _archive_dirs():
    root = raw_archive_dir()
    return sorted(os.listdir(root)) if os.path.isdir(root) else []


# ── B: luk under "Gemmer…" ─────────────────────────────────────────────────


def test_close_while_saving_waits_and_closes_when_saved(window):
    window.fake_mix.mode = "block"
    _record_and_save(window)
    assert window.fake_mix.started.wait(5)

    assert window.close() is False          # lukket udskudt, ikke afbrudt
    assert window.isVisible()
    assert _saving(window)
    assert "gem" in window.status.currentMessage().lower()

    window.fake_mix.release.set()
    assert wait_until(lambda: not window.isVisible(), 5000)
    out = os.path.join(window.settings.output_dir)
    mp3s = [f for _, _, files in os.walk(out) for f in files if f.endswith(".mp3")]
    assert len(mp3s) == 1


def test_close_while_saving_stays_open_if_save_fails(window, messages):
    window.fake_mix.mode = "block"
    _record_and_save(window)
    assert window.fake_mix.started.wait(5)
    window.close()
    window.fake_mix.mode = MixdownError("ffmpeg fejlede: testfejl")
    window.fake_mix.release.set()

    assert wait_until(lambda: "Kunne ikke gemme" in messages.titles(), 5000)
    pump(100)
    assert window.isVisible()
    assert window.pending is not None
    assert window.record_btn.state == "resolve"


# ── C: uventede fejl i gem, og Optag der aldrig sletter ikke-gemte spor ────


def test_unexpected_save_error_goes_to_not_saved(window, messages):
    window.fake_mix.mode = TypeError("expected str, got NoneType")
    _record_and_save(window, "Vigtig sang")

    assert wait_until(lambda: "Kunne ikke gemme" in messages.titles(), 5000)
    assert window.record_btn.state == "resolve"
    assert window.record_btn.isEnabled()
    assert window.pending is not None
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]
    box = messages.get("Kunne ikke gemme")
    assert "TypeError" in box["details"]          # teknikken i "Vis detaljer"
    assert "TypeError" not in box["text"]         # ikke i selve beskeden

    # Næste tryk på knappen skal spørge om den ikke-gemte sang, ikke optage
    press_record(window)
    assert not window.recording
    assert window.recorder.start_calls == 1
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]


def test_toggle_while_saving_does_not_start(window):
    window.fake_mix.mode = "block"
    _record_and_save(window)
    assert window.fake_mix.started.wait(5)
    press_record(window)
    assert not window.recording
    assert window.recorder.start_calls == 1
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]


def test_start_recording_never_deletes_leftover_tracks(window):
    """Spor fra en tidligere kørsel må ikke ryddes væk af et tryk på Optag."""
    make_result(temp_recording_dir(), seconds=3.0)
    press_record(window)
    assert not window.recording
    assert window.recorder.start_calls == 0
    assert len(FakeSaveDialog.opened) == 1        # brugeren skal tage stilling
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]


def test_save_finished_without_signal_is_treated_as_failure(window, messages):
    """Sikkerhedsnet: slutter gem-tråden uden at melde noget, må knappen
    ikke blive stående på "Gemmer…"."""
    window.fake_mix.mode = "block"
    result = make_result(temp_recording_dir())
    window._save(result, "Sang", 0.5, True)
    window._worker.done.disconnect()
    window._worker.failed.disconnect()
    window.fake_mix.release.set()
    assert wait_until(lambda: not window._save_busy, 5000)
    assert window.record_btn.state in ("idle", "resolve")


# ── D: opdatering mod optagelse ────────────────────────────────────────────


def _patch_update(monkeypatch, calls, launch_error=None):
    monkeypatch.setattr(mw, "apply_update", lambda d: calls.append("apply"))
    monkeypatch.setattr(mw, "mark_update_pending", lambda tag: None)
    monkeypatch.setattr(mw, "take_pending_update", lambda: None)

    def launch():
        calls.append("launch")
        if launch_error is not None:
            raise launch_error
    monkeypatch.setattr(mw, "launch_new_version", launch)


def test_update_is_deferred_while_recording(window, monkeypatch, tmp_path):
    calls = []
    _patch_update(monkeypatch, calls)
    window._update_info = UpdateInfo("v99.0.0", "x", 1)
    tmp_root = tmp_path / "opdatering"
    tmp_root.mkdir()

    press_record(window)
    window._apply_update(str(tmp_root / "ny"), str(tmp_root))
    assert calls == []
    assert window.recording
    assert window.isVisible()
    assert tmp_root.exists()                       # skal bruges senere
    assert window.update_banner.isVisibleTo(window)
    assert not window.update_btn.isEnabled()

    press_record(window)                            # stop → gem-dialog: luk
    pump(200)
    assert window.pending is not None
    assert calls == []
    assert not window.update_btn.isEnabled()        # venter stadig på gem/slet

    FakeSaveDialog.actions.append(("delete",))
    press_record(window)                            # tag stilling: slet
    assert window.pending is None
    assert wait_until(window.update_btn.isEnabled, 2000)
    assert calls == []                              # tilbydes, ikke tvunget

    QTest.mouseClick(window.update_btn, Qt.LeftButton)
    assert calls == ["apply", "launch"]


def test_update_is_deferred_while_saving(window, monkeypatch, tmp_path):
    calls = []
    _patch_update(monkeypatch, calls)
    window._update_info = UpdateInfo("v99.0.0", "x", 1)
    window.fake_mix.mode = "block"
    _record_and_save(window)
    assert window.fake_mix.started.wait(5)
    window._apply_update(str(tmp_path / "ny"), str(tmp_path))
    assert calls == []
    window.fake_mix.release.set()
    assert wait_until(window.update_btn.isEnabled, 5000)
    assert calls == []


def test_launch_failure_shows_manual_download(window, monkeypatch, tmp_path):
    calls = []
    _patch_update(monkeypatch, calls, launch_error=OSError("adgang nægtet"))
    window._update_info = UpdateInfo("v99.0.0", "x", 1)
    window._apply_update(str(tmp_path / "ny"), str(tmp_path / "rod"))
    assert calls == ["apply", "launch"]
    assert window.isVisible()
    assert window.update_label.text() != "Genstarter…"
    assert window.update_btn.text() == "Hent manuelt"
    assert window.update_btn.isEnabled()


def test_update_without_checksum_goes_straight_to_manual_download(
        window, monkeypatch):
    """Uden .sha256 i releasen nægter updateren at installere. Så skal
    banneret ikke tilbyde "Opdatér nu" og fejle bagefter."""
    from sangoptager.ui import main_window as mw

    monkeypatch.setattr(mw, "can_self_update", lambda: True)
    monkeypatch.setattr(mw, "install_dir_writable", lambda: True)
    window._update_found(UpdateInfo("v99.0.0", "x", 1, sha256_url=None))
    assert window.update_btn.text() == "Hent manuelt"
    assert "v99.0.0" in window.update_label.text()
    assert not window.update_banner.isHidden()


def test_rolled_back_swap_clears_the_pending_marker(window, monkeypatch,
                                                    tmp_path):
    from sangoptager.ui import main_window as mw

    calls = []
    monkeypatch.setattr(mw, "mark_update_pending", lambda tag: calls.append("mark"))
    monkeypatch.setattr(mw, "clear_pending_update", lambda: calls.append("clear"))

    def rolled_back(new_dir):
        raise OSError("filen er låst")

    monkeypatch.setattr(mw, "apply_update", rolled_back)
    monkeypatch.setattr(mw, "launch_new_version", lambda: calls.append("launch"))
    window._update_info = UpdateInfo("v99.0.0", "x", 1, sha256_url="y")
    window._apply_update(str(tmp_path / "ny"), str(tmp_path / "rod"))
    assert calls == ["mark", "clear"]
    assert window.update_btn.text() == "Hent manuelt"


# ── E: gendannelse efter crash ─────────────────────────────────────────────


def test_recovery_offers_danish_buttons_and_restores(window, messages):
    make_result(temp_recording_dir(), seconds=3.0)
    messages.answers["Ikke-gemt optagelse"] = "Gendan"
    window._offer_recovery()
    box = messages.get("Ikke-gemt optagelse")
    assert box["buttons"] == ("Gendan", "Slet")
    assert box["default"] == "Gendan"
    assert len(FakeSaveDialog.opened) == 1
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]


def test_recovery_escape_keeps_tracks(window, messages):
    make_result(temp_recording_dir(), seconds=3.0)
    messages.answers["Ikke-gemt optagelse"] = None     # Esc eller X
    window._offer_recovery()
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]
    assert window.pending is not None
    assert window.record_btn.state == "resolve"


def test_recovery_delete_only_on_explicit_click(window, messages):
    make_result(temp_recording_dir(), seconds=3.0)
    messages.answers["Ikke-gemt optagelse"] = "Slet"
    window._offer_recovery()
    assert _temp_tracks() == []
    assert window.pending is None


# ── F: start() der fejler ──────────────────────────────────────────────────


def test_start_failure_recovers_recorder(window, messages):
    first = window.recorder
    StubRecorder.fail_start = [OSError(-9992, "Insufficient memory")]
    press_record(window)

    assert not window.recording
    assert window.record_btn.state == "idle"
    box = messages.get("Kan ikke optage")
    assert "-9992" in box["details"]
    assert "Insufficient" not in box["text"]
    assert first.closed
    assert window.recorder is not first            # frisk optager

    press_record(window)
    assert window.recording
    assert window.recorder.start_calls == 1


def test_unexpected_start_failure_is_caught(window, messages):
    StubRecorder.fail_start = [RuntimeError("uventet")]
    press_record(window)
    assert not window.recording
    assert "Kan ikke optage" in messages.titles()
    press_record(window)
    assert window.recording


# ── G: et fejlet gem må ikke kunne koste sangen ───────────────────────────


def test_failed_save_copies_tracks_to_archive(window, messages):
    window.fake_mix.mode = MixdownError("ffmpeg fejlede: testfejl")
    _record_and_save(window, "Min sang")
    assert wait_until(lambda: "Kunne ikke gemme" in messages.titles(), 5000)

    dirs = _archive_dirs()
    assert len(dirs) == 1
    assert "IKKE GEMT" in dirs[0]
    copy = os.path.join(raw_archive_dir(), dirs[0])
    assert sorted(os.listdir(copy)) == ["info.json", LOOP_FILENAME, MIC_FILENAME]
    with open(os.path.join(copy, "info.json"), encoding="utf-8") as fh:
        info = json.load(fh)
    assert info["titel"] == "Min sang"
    assert "testfejl" in info["fejl"]
    # Den ventende optagelse kan stadig gemmes
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]

    # Gem igen: lykkes det, er kopien "IKKE GEMT" ikke længere sand
    window.fake_mix.mode = "ok"
    FakeSaveDialog.actions.append(("save", "Min sang", 0.5, True))
    press_record(window)
    assert wait_until(lambda: window.record_btn.state == "idle", 5000)
    dirs = _archive_dirs()
    assert len(dirs) == 1 and "IKKE GEMT" not in dirs[0]


def test_unsaved_copy_survives_delete_and_next_song(window, messages):
    """Kopien hører til den sang, der fejlede. Slettes den ventende
    optagelse, og gemmes en ny sang bagefter, må kopien ikke forsvinde."""
    window.fake_mix.mode = MixdownError("ffmpeg fejlede: testfejl")
    _record_and_save(window, "Fejlet sang")
    assert wait_until(lambda: "Kunne ikke gemme" in messages.titles(), 5000)
    FakeSaveDialog.actions.append(("delete",))
    press_record(window)
    assert window.pending is None

    window.fake_mix.mode = "ok"
    _record_and_save(window, "Ny sang")
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    dirs = _archive_dirs()
    assert len(dirs) == 2
    assert any("IKKE GEMT" in d and "Fejlet sang" in d for d in dirs)


def test_successful_save_stores_measurements_in_archive(window):
    _record_and_save(window, "Målt sang")
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    dirs = _archive_dirs()
    assert len(dirs) == 1
    with open(os.path.join(raw_archive_dir(), dirs[0], "info.json"),
              encoding="utf-8") as fh:
        info = json.load(fh)
    assert info["maaling"]["input_i"] == "-21.3"


# ── H: mellemrum og dobbeltklik ────────────────────────────────────────────


def test_space_shortcut_does_not_autorepeat(window):
    shortcuts = window.findChildren(QShortcut)
    assert shortcuts and all(not s.autoRepeat() for s in shortcuts)


def test_quick_second_toggle_is_ignored(window):
    press_record(window)
    assert window.recording
    window._toggle()          # 0 ms senere: holdt tast eller dobbeltklik
    assert window.recording
    assert window.recorder.stop_calls == 0


# ── I: luk mens der optages, når indstillingerne ikke kan gemmes ──────────


def _failing_save(self):
    raise PermissionError(13, "Adgang nægtet", self.path)


def test_close_while_recording_stops_even_if_settings_fail(window, monkeypatch):
    monkeypatch.setattr(Settings, "save", _failing_save)
    press_record(window)
    recorder = window.recorder
    window.close()
    assert recorder.stop_calls == 1
    assert not window.recording
    assert recorder.closed
    assert not window.isVisible()
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]


def test_balance_change_survives_failing_settings_save(window, monkeypatch):
    monkeypatch.setattr(Settings, "save", _failing_save)
    window._balance_changed()          # må ikke kaste


# ── K: balance-skyderen ────────────────────────────────────────────────────


def test_main_slider_ignores_wheel_and_jump_keys(window):
    slider = window.balance._slider
    window.balance.set_value(0.5)
    pos = QPointF(slider.width() / 2, slider.height() / 2)
    wheel = QWheelEvent(pos, slider.mapToGlobal(pos), QPoint(0, 0),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    QApplication.sendEvent(slider, wheel)
    for key in (Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown):
        QTest.keyClick(slider, key)
    assert window.balance.value == 0.5
    QTest.keyClick(slider, Qt.Key_Right)          # piletasterne virker stadig
    assert window.balance.value == 0.51


def test_main_slider_follows_balance_saved_in_dialog(window):
    window.balance.set_value(0.5)
    _record_and_save(window, "Sang", 0.73)
    assert window.balance.value == 0.73
    assert window.settings.balance == 0.73


# ── L: Auto-balance ────────────────────────────────────────────────────────


def test_auto_is_on_for_a_new_user_and_reaches_the_dialog(window):
    assert window.settings.auto_balance is True
    assert window.balance.auto is True
    press_record(window)
    press_record(window)
    assert FakeSaveDialog.opened[-1].auto is True


def test_main_auto_button_is_remembered(window):
    window.balance._auto_btn.click()
    assert window.settings.auto_balance is False
    assert Settings.load().auto_balance is False
    window.balance._auto_btn.click()
    assert Settings.load().auto_balance is True


def test_auto_choice_from_dialog_is_used_for_the_mix_and_kept(window):
    _record_and_save(window, "Uden auto", auto=False)
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert window.fake_mix.auto is False
    assert window.settings.auto_balance is False
    assert window.balance.auto is False          # hovedvinduet følger med
    assert Settings.load().auto_balance is False
    with open(os.path.join(raw_archive_dir(), _archive_dirs()[0], "info.json"),
              encoding="utf-8") as fh:
        assert json.load(fh)["auto"] is False

    _record_and_save(window, "Med auto", auto=True)
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert window.fake_mix.auto is True


def test_auto_change_survives_failing_settings_save(window, monkeypatch):
    monkeypatch.setattr(Settings, "save", _failing_save)
    window.balance._auto_btn.click()   # må ikke kaste
    assert window.settings.auto_balance is False


def test_long_banner_text_wraps_and_never_squeezes_the_balance(
        window, monkeypatch):
    """I et lille vindue blev en lang bannertekst skåret af midt i en
    sætning, og banneret tog pladsen fra lydbalancen, så den blev klemt
    sammen til ulæselighed. Vinduets mindstehøjde skal følge indholdet."""
    monkeypatch.setattr(mw, "can_self_update", lambda: True)
    monkeypatch.setattr(mw, "install_dir_writable", lambda: True)
    window.resize(window.minimumWidth(), window.minimumHeight())
    pump(50)
    window._update_found(UpdateInfo("v99.0.0", "x", 1, sha256_url=None))
    pump(100)

    label = window.update_label
    assert label.height() >= label.heightForWidth(label.width())
    for part in (window.balance, window.mic_meter, window.loop_meter,
                 window.record_btn, window.timer_label):
        assert part.height() >= part.minimumSizeHint().height(), part


def test_long_device_names_never_squeeze_the_balance(window):
    """Linjen med enhedsnavne ombrydes også. Designets mindstehøjde regner
    med én linje, og med Windows' skrifttype var to linjer nok til at klemme
    lydbalancen i det mindste vindue. Her er navnene lange nok til, at det
    også sker med testens skrifttype."""
    window.resize(window.minimumWidth(), window.minimumHeight())
    window.device_label.setText(
        "Mikrofon: Mikrofon (2- USB Audio Device med et meget langt navn, "
        "der fortsætter og fortsætter langt ud over hvad der er rimeligt)"
        "  ·  Melodi: Højttalere (Realtek High Definition Audio, bagpanel, "
        "den grønne udgang ved siden af den lyserøde og den blå)")
    pump(150)

    label = window.device_label
    assert label.height() >= label.heightForWidth(label.width())
    for part in (window.balance, window.mic_meter, window.loop_meter,
                 window.record_btn, window.timer_label):
        assert part.height() >= part.minimumSizeHint().height(), part


def test_window_can_shrink_again_after_being_tall(window):
    """Mindstehøjden må ikke hænge fast på det, indholdet krævede, mens
    vinduet var stort og skalaen høj: vinduet skal lande samme sted, hver
    gang det gøres lille igen.

    Hvor det lander, afhænger af skrifttypen. Med Windows' kræver indholdet
    lidt mere end designets 380, og så er det layoutets krav, der gælder.
    """
    width, floor = window.minimumWidth(), window._MIN_HEIGHT
    landed = []
    for _ in range(2):
        window.resize(width, 900)
        pump(100)
        window.resize(width, floor)
        pump(100)
        landed.append(window.height())
    assert landed[0] == landed[1]
    assert 0 <= landed[0] - floor < 40
    central = window.centralWidget()
    assert (central.layout().totalMinimumHeightForWidth(central.width())
            <= central.height())


def test_hidden_window_is_not_resized_by_its_content(window):
    """Et vindue, der ikke er vist, har ikke en bredde at regne ombrydningen
    ud for. Blev højden tilpasset dér, kunne vinduet åbne alt for højt."""
    window.hide()
    pump(50)
    before = window.minimumHeight()
    window.device_label.setText("Mikrofon: " + "et langt navn " * 30)
    pump(100)
    assert window.minimumHeight() == before
