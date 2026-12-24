"""Hovedvinduet må aldrig miste en optagelse.

Hver test svarer til en fejl, der er genskabt eller set i en ægte log: gem
der hænger, luk under gem, opdatering midt i en optagelse, Optag der sletter
en ikke-gemt sang, og en start() der fejler uden at appen kommer sig.
Optageren er en stub, og beskedboksene svares automatisk.
"""

from __future__ import annotations

import json
import os
import shutil
import threading

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest

from sangoptager.audio.capture import LOOP_FILENAME, MIC_FILENAME, Levels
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
)


def _temp_tracks():
    tmp = temp_recording_dir()
    return sorted(f for f in (os.listdir(tmp) if os.path.isdir(tmp) else [])
                  if f.endswith(".wav"))


def _record_and_save(win, title="Testsang", balance=0.5):
    """Optag → Stop → Gem i (den falske) gem-dialog."""
    FakeSaveDialog.actions.append(("save", title, balance))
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
    FakeSaveDialog.actions.append(("save", "Min sang", 0.5))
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


def test_save_survives_failing_settings_save(window, monkeypatch):
    monkeypatch.setattr(Settings, "save", _failing_save)
    _record_and_save(window, "Sang", 0.7)      # må ikke kaste
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)


# ── K: lydbalancen ─────────────────────────────────────────────────────────


def test_balance_from_the_dialog_is_used_and_remembered(window):
    _record_and_save(window, "Sang", 0.73)
    assert window.settings.balance == 0.73
    assert Settings.load().balance == 0.73
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    press_record(window)
    press_record(window)
    assert FakeSaveDialog.opened[-1].balance == 0.73


@pytest.mark.parametrize("auto", [True, False])
def test_auto_from_settings_reaches_the_dialog_and_the_mix(window, auto):
    window.settings.auto_balance = auto
    _record_and_save(window, "Sang")
    assert FakeSaveDialog.opened[-1].auto is auto
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert window.fake_mix.auto is auto
    with open(os.path.join(raw_archive_dir(), _archive_dirs()[0], "info.json"),
              encoding="utf-8") as fh:
        assert json.load(fh)["auto"] is auto


# ── L: de rå spor ──────────────────────────────────────────────────────────


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="ffmpeg ikke installeret")
def test_saved_song_is_archived_as_flac_with_what_was_measured(window):
    StubRecorder.mic_stats = dict(clipped_seconds=4.0, clipped_spots=9, true_peak=0.7,
                                  ceiling=0.7)
    _record_and_save(window, "Pakket sang")
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 10_000)
    folder = os.path.join(raw_archive_dir(), _archive_dirs()[0])
    assert sorted(os.listdir(folder)) == ["info.json", "melodi.flac", "mic.flac"]
    with open(os.path.join(folder, "info.json"), encoding="utf-8") as fh:
        info = json.load(fh)
    assert info["stemme_forvraenget_sek"] == 4.0
    assert info["stemme_forvraenget_steder"] == 9
    assert info["mikrofonens_loft"] == 0.7
    assert os.path.isfile(info["destination"])
    assert _temp_tracks() == []


def test_a_failed_packing_does_not_fail_the_save(window, messages, monkeypatch):
    from sangoptager.audio import flac

    def missing():
        raise RuntimeError("ffmpeg blev ikke fundet")
    monkeypatch.setattr(flac, "find_ffmpeg", missing)
    _record_and_save(window, "Sang")
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert messages.shown == []
    folder = os.path.join(raw_archive_dir(), _archive_dirs()[0])
    assert sorted(os.listdir(folder)) == ["info.json", LOOP_FILENAME, MIC_FILENAME]


def test_nothing_is_deleted_when_the_archive_fails(window, messages, monkeypatch):
    """Sangen er gemt, men sporene kunne ikke flyttes. Hverken de eller en
    kopi fra et tidligere forsøg må forsvinde."""
    window.fake_mix.mode = MixdownError("ffmpeg fejlede: testfejl")
    _record_and_save(window, "Sang")
    assert wait_until(lambda: "Kunne ikke gemme" in messages.titles(), 5000)
    window.fake_mix.mode = "ok"
    monkeypatch.setattr(mw, "archive_recording", lambda *a: None)
    FakeSaveDialog.actions.append(("save", "Sang", 0.5))
    press_record(window)
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert "gemt" in window.status.currentMessage()
    assert "arkivet" in window.status.currentMessage()
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]
    assert any("IKKE GEMT" in d for d in _archive_dirs())


def test_trouble_after_the_save_is_not_a_failed_save(window, messages,
                                                     monkeypatch):
    def locked(folder):
        raise PermissionError(13, "låst")
    monkeypatch.setattr(mw, "pack_tracks", locked)
    _record_and_save(window, "Sang")
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)
    assert messages.shown == []
    assert "Sangen er gemt" in window.status.currentMessage()
    assert not any("IKKE GEMT" in d for d in _archive_dirs())


def test_the_next_song_does_not_wait_for_the_packing(window, messages,
                                                     monkeypatch):
    """Fars log: næste optagelse går i gang 1-2 sekunder efter et gem."""
    release, packed = threading.Event(), []

    def slow(folder):
        release.wait(20)
        packed.append(os.path.basename(folder))
    monkeypatch.setattr(mw, "pack_tracks", slow)
    monkeypatch.setattr(mw, "pack_leftover", lambda: None)
    try:
        _record_and_save(window, "Første")
        first = window._worker
        assert wait_until(lambda: window.record_btn.state == "idle", 5000)
        assert first.isRunning() and _temp_tracks() == []
        press_record(window)
        assert window.recording
        # Næste gem er i gang, når den første sang bliver færdigpakket
        window.fake_mix.mode = "block"
        window.fake_mix.started.clear()
        FakeSaveDialog.actions.append(("save", "Anden", 0.5))
        press_record(window)
        assert window.fake_mix.started.wait(5)
        assert window._worker is not first
        release.set()
        assert wait_until(lambda: not first.isRunning(), 5000)
        assert wait_until(lambda: len(packed) == 1, 100)
        assert window._save_busy and messages.shown == []
        window.fake_mix.release.set()
        assert wait_until(lambda: len(packed) == 2, 5000)
        assert messages.shown == []
    finally:
        release.set()


def test_a_song_being_saved_is_not_offered_as_forgotten(window, messages):
    window.fake_mix.mode = "block"
    _record_and_save(window)
    window._offer_recovery()
    assert messages.shown == [] and window.pending is None
    window.fake_mix.release.set()
    assert wait_until(lambda: window.record_btn.state == "idle"
                      and not _saving(window), 5000)


def test_the_list_waits_until_the_song_is_saved(window, monkeypatch):
    opened = []
    monkeypatch.setattr(mw, "RecordingsDialog", lambda *a: opened.append(a))
    window.fake_mix.mode = "block"
    _record_and_save(window)
    window.recordings_btn.click()
    assert opened == [] and "Vent" in window.status.currentMessage()


# ── M: stemning ────────────────────────────────────────────────────────────


class FakeTune:
    """Erstatter TuneDialog: tuned/failed/ceiling som bestilt."""

    opened: list = []
    outcome: dict = {}

    def __init__(self, recorder, parent=None):
        self.recorder = recorder
        self.tuned = FakeTune.outcome.get("tuned", True)
        self.failed = FakeTune.outcome.get("failed", False)
        self.ceiling = FakeTune.outcome.get("ceiling", 1.0)
        FakeTune.opened.append(self)

    def exec(self):
        return 0


@pytest.fixture
def tune(monkeypatch):
    FakeTune.opened, FakeTune.outcome = [], {}
    monkeypatch.setattr(mw, "TuneDialog", FakeTune)
    return FakeTune


def test_tuning_is_remembered_with_date_microphone_and_ceiling(window, tune):
    assert "ikke stemt endnu" in window.voice_row.text
    tune.outcome = dict(ceiling=0.6)
    window.tune_btn.click()
    assert window.voice_row.text == "Mikrofon: stemt i dag"
    saved = Settings.load()
    assert saved.tuned_mic == window.recorder.mic_label
    assert saved.mic_ceiling == 0.6


def test_tuning_closed_too_early_is_not_counted(window, tune):
    tune.outcome = dict(tuned=False)
    window.tune_btn.click()
    assert "ikke stemt endnu" in window.voice_row.text


def test_another_microphone_is_not_tuned(window, tune):
    window.tune_btn.click()
    window.recorder.mic_label = "Mikrofon (Webcam)"
    window._show_idle()
    assert "ikke stemt endnu" in window.voice_row.text


def test_the_ceiling_belongs_to_one_microphone(window, tune):
    """Windows kan selv skifte standardmikrofon. Den nye må ikke arve loftet,
    men et skift af melodikilde må heller ikke få det glemt."""
    tune.outcome = dict(ceiling=0.6)
    window.tune_btn.click()
    window._reset_recorder()                    # samme mikrofon
    assert window.recorder.mic_ceiling == 0.6
    window.settings.ceiling_mic = "Mikrofon (En anden)"
    window._reset_recorder()
    assert window.recorder.mic_ceiling == 1.0


def test_a_distorted_song_asks_for_tuning_until_it_is_done(window, tune):
    window.tune_btn.click()
    StubRecorder.mic_stats = dict(clipped_seconds=0.1, clipped_spots=3)
    press_record(window)
    press_record(window)
    assert window.voice_row.text == "Mikrofon: skal stemmes"
    assert Settings.load().needs_tuning is True     # huskes til næste start
    FakeSaveDialog.opened[-1].on_tune()             # knappen i gem-dialogen
    assert window.voice_row.text == "Mikrofon: stemt i dag"


def test_the_log_only_blames_windows_when_the_level_is_lowered():
    """Mikrofonen skærer af ved 0,93-0,99, også med niveauet på 100 %."""
    from sangoptager.audio.capture import TrackStats
    from sangoptager.ui.main_window import _describe_track

    text = _describe_track("stemme", TrackStats(
        true_peak=0.98, clipped_seconds=0.3, clipped_spots=6, ceiling=0.95))
    assert "KLIPPET 6 steder" in text and "Windows" not in text
    assert "Windows" in _describe_track("stemme", TrackStats(ceiling=0.7))


def test_one_or_two_spots_do_not_ask_for_tuning(window, tune):
    window.tune_btn.click()
    StubRecorder.mic_stats = dict(clipped_seconds=0.3, clipped_spots=2)
    press_record(window)
    press_record(window)
    assert window.voice_row.text == "Mikrofon: stemt i dag"


def test_failed_tuning_never_touches_the_waiting_song(window, tune):
    """Fra gem-dialogen ligger sangen stadig i temp-mappen. En ny optager må
    ikke rydde op dér, som den gør efter en fejlet start."""
    tune.outcome = dict(failed=True, tuned=False)
    press_record(window)
    press_record(window)
    first = window.recorder
    assert FakeSaveDialog.opened[-1].on_tune() is False
    assert first.closed and window.recorder is not first
    assert _temp_tracks() == [LOOP_FILENAME, MIC_FILENAME]
    assert window.pending is not None


def test_no_tuning_settings_or_list_while_recording(window, tune, monkeypatch):
    opened = []
    monkeypatch.setattr(mw, "RecordingsDialog",
                        lambda *a: opened.append(a))
    monkeypatch.setattr(mw, "SettingsDialog", lambda *a, **k: opened.append(a))
    press_record(window)
    for button in (window.tune_btn, window.recordings_btn, window.settings_btn):
        button.click()
        assert window.status.currentMessage()
    assert tune.opened == [] and opened == []
    assert window.recording


# ── N: måleren under optagelse ─────────────────────────────────────────────


def _live(win, levels):
    win.recorder.mic_levels = levels
    win.recorder.mic_bytes += 1
    win._update_live()
    return win.voice_row.text


def test_live_words_follow_the_voice(window):
    press_record(window)
    assert _live(window, Levels(0.1, 0.25)) == "Stemme: Passer"
    assert window.meter.isVisibleTo(window)
    text = _live(window, Levels(0.3, 1.0, True))
    assert "Forvrænget" in text and "gå lidt tilbage" in text
    assert "drej" not in text.lower() and "skru" not in text.lower()
    press_record(window)
    assert not window.meter.isVisibleTo(window)


def test_melody_is_playing_or_silent(window):
    press_record(window)
    _live(window, Levels(0.1, 0.25))
    assert window.melody_row.text == "Melodi: spiller"
    window.recorder.loop_levels = Levels(0.0, 0.0)
    window._melody_at -= 10
    _live(window, Levels(0.1, 0.25))
    assert window.melody_row.text == "Melodi: stille"


def test_lost_microphone_is_said_in_words(window):
    press_record(window)
    _live(window, Levels(0.1, 0.25))
    for _ in range(40):
        window._update_live()       # 3,2 s uden nye data
    assert window.voice_row.text == "Stemme: Ingen lyd"
    assert "USB" in window.status.currentMessage()


def test_nothing_moves_when_recording_starts(window):
    """Knapperne skal ligge det samme sted, uanset hvad der vises."""
    def places():
        pump(50)
        return [w.mapTo(window, QPoint(0, 0)).y() for w in
                (window.record_btn, window.timer_label, window.voice_row,
                 window.status, window.tune_btn)]
    before = places()
    press_record(window)
    assert places() == before
    window.status.showMessage("Mikrofonen sender ingen lyd. Tjek, at "
                              "USB-kablet sidder fast.")
    assert places() == before


# ── O: vinduets højde ──────────────────────────────────────────────────────


def _parts(win):
    return (win.record_btn, win.timer_label, win.voice_row, win.melody_row,
            win.status, win.tune_btn, win.recordings_btn)


def test_long_banner_text_wraps_and_never_squeezes_the_rest(window, monkeypatch):
    """I et lille vindue blev en lang bannertekst skåret af midt i en
    sætning, og banneret tog pladsen fra resten, som blev klemt sammen til
    ulæselighed. Vinduets mindstehøjde skal følge indholdet."""
    monkeypatch.setattr(mw, "can_self_update", lambda: True)
    monkeypatch.setattr(mw, "install_dir_writable", lambda: True)
    window.resize(window.minimumWidth(), window.minimumHeight())
    pump(50)
    window._update_found(UpdateInfo("v99.0.0", "x", 1, sha256_url=None))
    pump(100)

    label = window.update_label
    assert label.height() >= label.heightForWidth(label.width())
    for part in _parts(window):
        assert part.height() >= part.minimumSizeHint().height(), part


def test_long_device_names_never_widen_or_squeeze_the_window(window):
    window.resize(window.minimumWidth(), window.minimumHeight())
    pump(50)
    size = window.size()
    window.recorder.loop_label = "Højttalere bagpanel den grønne udgang " * 6
    window._show_idle()
    pump(150)
    assert window.size() == size
    for part in _parts(window):
        assert part.height() >= part.minimumSizeHint().height(), part


def test_window_can_shrink_again_after_being_tall(window):
    """Mindstehøjden må ikke hænge fast på det, indholdet krævede, mens
    vinduet var stort og skalaen høj: vinduet skal lande samme sted, hver
    gang det gøres lille igen.

    Hvor det lander, afhænger af skrifttypen. Kræver indholdet lidt mere end
    designets mindstehøjde, er det layoutets krav, der gælder.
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
    window.status.showMessage("en lang besked " * 40)
    pump(100)
    assert window.minimumHeight() == before
