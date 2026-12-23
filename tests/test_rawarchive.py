"""Rå-spor-arkivet: alle optagelser gemmes, og de fylder så lidt som muligt."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import wave

import pytest

from sangoptager import rawarchive
from sangoptager.audio import flac
from sangoptager.audio.flac import _samples_md5, pack_wav
from sangoptager.rawarchive import (
    UNSAVED_MARK,
    archive_recording,
    archive_size,
    copy_unsaved,
    list_recordings,
    prune_archive,
    raw_archive_dir,
)

from uihelpers import write_wav

GB = 1024 ** 3

requires_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                     reason="ffmpeg ikke installeret")


def _tracks(folder):
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name in ("mic.wav", "melodi.wav"):
        path = os.path.join(folder, name)
        with open(path, "wb") as fh:
            fh.write(b"RIFF-test")
        paths.append(path)
    return paths


@pytest.fixture
def free(monkeypatch):
    """Styr, hvor meget plads disken ser ud til at have. Hver slettet mappe
    giver step tilbage."""
    state = {"free": 100 * GB, "step": 0}
    real = rawarchive.shutil.rmtree

    def rmtree(path, **kw):
        state["free"] += state["step"]
        real(path, **kw)
    monkeypatch.setattr(rawarchive, "_free_bytes", lambda path: state["free"])
    monkeypatch.setattr(rawarchive.shutil, "rmtree", rmtree)
    return state


def test_copy_unsaved_keeps_originals(home):
    mic, loop = _tracks(str(home / "tmp"))
    dest = copy_unsaved(mic, loop, "2026-01-02_03-04-05_Testsang",
                        dict(titel="Testsang", fejl="disk fuld"))
    assert dest is not None and UNSAVED_MARK in os.path.basename(dest)
    assert os.path.isfile(mic) and os.path.isfile(loop)      # stadig i temp
    assert sorted(os.listdir(dest)) == ["info.json", "melodi.wav", "mic.wav"]
    with open(os.path.join(dest, "info.json"), encoding="utf-8") as fh:
        assert json.load(fh)["fejl"] == "disk fuld"


# ── Alle optagelser gemmes ─────────────────────────────────────────────────

def test_old_and_many_recordings_are_all_kept(home, free):
    """Til og med v1.18.0 blev kun de nyeste 10 gemt, og højst i 14 dage."""
    old = time.time() - 400 * 86400
    for i in range(25):
        dest = archive_recording(*_tracks(str(home / f"t{i}")), f"sang_{i:02}", {})
        os.utime(dest, (old, old))
    prune_archive()
    assert len(os.listdir(raw_archive_dir())) == 25


def test_low_disk_removes_the_oldest_until_there_is_room(home, free):
    for i in range(5):
        dest = archive_recording(*_tracks(str(home / f"t{i}")),
                                 f"2026-01-0{i + 1}_10-00-00_Sang", {})
        os.utime(dest, (1_700_000_000 + i, 1_700_000_000 + i))
    unsaved = copy_unsaved(*_tracks(str(home / "u")),
                           "2025-01-01_10-00-00_Tabt", {})
    os.utime(unsaved, (1, 1))
    free.update(free=9 * GB, step=GB // 2)
    prune_archive()
    left = sorted(os.listdir(raw_archive_dir()))
    assert left == [os.path.basename(unsaved), "2026-01-03_10-00-00_Sang",
                    "2026-01-04_10-00-00_Sang", "2026-01-05_10-00-00_Sang"]


def test_the_newest_recording_survives_a_full_disk(home, free):
    """Er disken fuld af noget andet, hjælper det ikke at slette alt. Den
    seneste sang er den, der oftest skal rapporteres."""
    for i in range(3):
        dest = archive_recording(*_tracks(str(home / f"t{i}")), f"2026-01-0{i + 1}_10-00-00_Sang", {})
        os.utime(dest, (1_700_000_000 + i, 1_700_000_000 + i))
    free["free"] = 0
    prune_archive()
    assert os.listdir(raw_archive_dir()) == ["2026-01-03_10-00-00_Sang"]


def test_folders_the_app_did_not_make_are_never_removed(home, free):
    for name in ("Mine egne filer", "2026-01-01_10-00-00_Gammel",
                 "2026-01-02_10-00-00_Ny"):
        os.makedirs(os.path.join(raw_archive_dir(), name))
    free["free"] = 0
    prune_archive()
    assert sorted(os.listdir(raw_archive_dir())) == [
        "2026-01-02_10-00-00_Ny", "Mine egne filer"]


# ── Kan sporene ikke flyttes ───────────────────────────────────────────────


@pytest.fixture
def move(monkeypatch):
    """Styr, hvor mange gange melodisporet er låst (fx af antivirus)."""
    state = {"locked": 0}
    real = rawarchive.shutil.move

    def move_(src, dst):
        if src.endswith("melodi.wav") and state["locked"] > 0:
            state["locked"] -= 1
            raise PermissionError(13, "låst")
        return real(src, dst)
    monkeypatch.setattr(rawarchive.shutil, "move", move_)
    monkeypatch.setattr(rawarchive, "_MOVE_PAUSE_S", 0)
    return state


def test_a_short_lock_is_waited_out(home, move):
    move["locked"] = 2
    dest = archive_recording(*_tracks(str(home / "t")), "sang", {"titel": "A"})
    assert sorted(os.listdir(dest)) == ["info.json", "melodi.wav", "mic.wav"]


def test_both_tracks_stay_when_one_cannot_be_moved(home, move):
    """Ellers lå det ene spor i arkivet og det andet i temp-mappen, hvor
    næste optagelse ville slette det."""
    move["locked"] = 99
    tracks = _tracks(str(home / "t"))
    assert archive_recording(*tracks, "sang", {}) is None
    assert all(os.path.isfile(t) for t in tracks)
    assert os.listdir(raw_archive_dir()) == []


def test_tracks_are_archived_even_without_info(home, monkeypatch):
    def full(*args, **kw):
        raise OSError(28, "disken er fuld")
    monkeypatch.setattr(rawarchive.json, "dump", full)
    dest = archive_recording(*_tracks(str(home / "t")), "sang", {})
    assert dest and os.path.isfile(os.path.join(dest, "mic.wav"))


# ── Listen til "Optagelser" ────────────────────────────────────────────────

def test_recordings_are_listed_newest_first_with_title_and_time(home):
    archive_recording(*_tracks(str(home / "a")), "2026-12-01_10-20-30_Den ene",
                      dict(titel="Den ene", destination="/x/a.mp3"))
    archive_recording(*_tracks(str(home / "b")), "2026-12-02_09-00-00_Den anden",
                      dict(titel="Den anden"))
    copy_unsaved(*_tracks(str(home / "c")), "2026-11-01_08-00-00_Tabt",
                 dict(titel="Tabt"))
    os.makedirs(os.path.join(raw_archive_dir(), "noget helt andet"))
    recs = list_recordings()
    assert [(r.title, r.when.strftime("%d-%m %H.%M"), r.unsaved) for r in recs] == [
        ("Den anden", "02-12 09.00", False), ("Den ene", "01-12 10.20", False),
        ("Tabt", "01-11 08.00", True)]
    assert recs[1].info["destination"] == "/x/a.mp3"
    assert recs[0].size == 18 + os.path.getsize(
        os.path.join(recs[0].path, "info.json"))


def test_title_comes_from_the_folder_when_info_is_broken(home):
    dest = archive_recording(*_tracks(str(home / "a")),
                             "2026-12-01_10-20-30_Den ene", {})
    with open(os.path.join(dest, "info.json"), "w") as fh:
        fh.write("{halv")
    assert [r.title for r in list_recordings()] == ["Den ene"]


def test_archive_size_counts_songs_and_bytes(home):
    assert archive_size() == (0, 0)
    archive_recording(*_tracks(str(home / "a")), "2026-12-01_10-20-30_A", {})
    count, size = archive_size()
    assert count == 1 and size >= 18


# ── FLAC ───────────────────────────────────────────────────────────────────

@requires_ffmpeg
@pytest.mark.parametrize("channels, rate", [(1, 48000), (2, 48000), (2, 44100)])
def test_flac_has_exactly_the_same_samples_and_is_smaller(tmp_path, channels,
                                                          rate):
    wav = str(tmp_path / "mic.wav")
    write_wav(wav, 1.0, rate=rate, channels=channels)
    with wave.open(wav) as wf:
        pcm = wf.readframes(wf.getnframes())
    before = os.path.getsize(wav)
    packed = pack_wav(wav)
    assert packed == str(tmp_path / "mic.flac")
    assert os.listdir(tmp_path) == ["mic.flac"]
    assert os.path.getsize(packed) < before
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", packed, "-f",
                          "s16le", "-"], capture_output=True, check=True).stdout
    assert raw == pcm


@requires_ffmpeg
def test_wav_is_kept_when_the_check_fails(tmp_path, monkeypatch):
    wav = str(tmp_path / "mic.wav")
    write_wav(wav, 0.5)
    monkeypatch.setattr(flac, "_samples_md5",
                        lambda path: "a" if path.endswith(".wav") else "b")
    assert pack_wav(wav) == wav
    assert os.listdir(tmp_path) == ["mic.wav"]


def test_wav_is_kept_when_ffmpeg_is_missing(tmp_path, monkeypatch):
    def missing():
        raise RuntimeError("ffmpeg blev ikke fundet")
    monkeypatch.setattr(flac, "find_ffmpeg", missing)
    wav = str(tmp_path / "mic.wav")
    write_wav(wav, 0.1)
    assert pack_wav(wav) == wav
    assert os.listdir(tmp_path) == ["mic.wav"]


@requires_ffmpeg
def test_checksum_is_of_the_sound_and_not_the_file(tmp_path):
    a, b = str(tmp_path / "a.wav"), str(tmp_path / "b.wav")
    write_wav(a, 0.2, 440)
    write_wav(b, 0.2, 441)
    assert _samples_md5(a) != _samples_md5(b)
