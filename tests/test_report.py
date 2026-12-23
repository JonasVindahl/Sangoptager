"""En rapport skal nå hele vejen frem i sync-mappen eller slet ikke."""

from __future__ import annotations

import datetime
import os
import shutil

import pytest

from sangoptager import report
from sangoptager.library import collect_titles
from sangoptager.rawarchive import archive_recording, copy_unsaved, list_recordings
from sangoptager.report import ReportError, write_report
from sangoptager.settings import _config_dir

NOW = datetime.datetime(2026, 12, 23, 14, 5, 6)


@pytest.fixture
def song(home):
    """En gemt sang med rå spor i arkivet, MP3 i sync-mappen og en log."""
    sync = home / "Sange"
    (sync / "2026-12").mkdir(parents=True)
    mp3 = sync / "2026-12" / "7973-87-76_85-94-93_Lærken.mp3"
    mp3.write_bytes(b"ID3-test")
    tmp = home / "tmp"
    tmp.mkdir()
    for name in ("mic.wav", "melodi.wav"):
        (tmp / name).write_bytes(b"RIFF-" + name.encode())
    archive_recording(str(tmp / "mic.wav"), str(tmp / "melodi.wav"),
                      "2026-12-23_14-00-00_Lærken",
                      dict(titel="Lærken", destination=str(mp3)))
    with open(os.path.join(_config_dir(), "app.log"), "w") as fh:
        fh.write("log")
    return str(sync), str(mp3)


def test_report_has_everything_needed_to_find_the_fault(song):
    sync, mp3 = song
    rec = list_recordings()[0]
    dest = write_report(rec, ["Lyden er forvrænget"], " Omkvædet skratter ",
                        sync, NOW)
    assert dest == os.path.join(sync, "_rapporter", "2026-12-23_14-05-06_Lærken")
    assert sorted(os.listdir(dest)) == [
        os.path.basename(mp3), "app.log", "info.json", "melodi.wav", "mic.wav",
        "rapport.txt"]
    with open(os.path.join(dest, "rapport.txt"), encoding="utf-8") as fh:
        text = fh.read()
    assert "Lærken" in text and "- Lyden er forvrænget" in text
    assert "Omkvædet skratter" in text
    assert "Kunne ikke komme med" not in text
    # De rå spor er kopieret, ikke flyttet, og listen viser det
    after = list_recordings()[0]
    assert len(after.tracks) == 2 and after.reported == "2026-12-23"


def test_reports_are_hidden_from_the_music_library(song):
    sync, _ = song
    write_report(list_recordings()[0], [], "", sync, NOW)
    ignore = os.path.join(sync, "_rapporter", ".ndignore")
    assert os.path.getsize(ignore) == 0
    assert collect_titles(sync) == ["Lærken"]


def test_missing_mp3_and_log_are_mentioned(song):
    sync, mp3 = song
    os.remove(mp3)
    os.remove(os.path.join(_config_dir(), "app.log"))
    dest = write_report(list_recordings()[0], [], "", sync, NOW)
    with open(os.path.join(dest, "rapport.txt"), encoding="utf-8") as fh:
        text = fh.read()
    assert "MP3-filen" in text and "app.log" in text


def test_a_song_that_was_never_saved_can_be_reported(home):
    sync = home / "Sange"
    sync.mkdir()
    (home / "mic.wav").write_bytes(b"RIFF")
    copy_unsaved(str(home / "mic.wav"), None, "2026-12-23_14-00-00_Tabt",
                 dict(titel="Tabt"))
    dest = write_report(list_recordings()[0], [], "", str(sync), NOW)
    with open(os.path.join(dest, "rapport.txt"), encoding="utf-8") as fh:
        assert "MP3-filen" not in fh.read()


def test_missing_sync_folder_is_an_error_and_is_not_created(song, home):
    gone = str(home / "drev-der-ikke-er-tilsluttet")
    with pytest.raises(ReportError):
        write_report(list_recordings()[0], [], "", gone, NOW)
    assert not os.path.exists(gone)


def test_a_failed_copy_leaves_no_half_report(song, monkeypatch):
    sync, _ = song
    calls = []
    real = shutil.copy2

    def full_disk(src, dst):
        calls.append(src)
        if len(calls) == 2:
            raise OSError(28, "Ikke mere plads")
        return real(src, dst)
    monkeypatch.setattr(report.shutil, "copy2", full_disk)
    rec = list_recordings()[0]
    with pytest.raises(ReportError):
        write_report(rec, [], "", sync, NOW)
    assert os.listdir(os.path.join(sync, "_rapporter")) == [".ndignore"]
    assert list_recordings()[0].reported == ""


def test_a_title_with_odd_characters_makes_a_valid_folder(song):
    sync, _ = song
    rec = list_recordings()[0]
    odd = type(rec)(rec.path, 'Hvad: "nu"/?', rec.when, info=rec.info)
    dest = write_report(odd, [], "", sync, NOW)
    assert not set(os.path.basename(dest)) & set('\\/:*?"<>|')
