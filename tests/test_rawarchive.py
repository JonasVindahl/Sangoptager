"""Rå-spor-arkivet: kopier af ikke-gemte sange skal blive liggende."""

from __future__ import annotations

import json
import os
import time

from sangoptager import rawarchive
from sangoptager.rawarchive import (
    UNSAVED_MARK,
    archive_recording,
    copy_unsaved,
    prune_archive,
    raw_archive_dir,
)


def _tracks(folder):
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name in ("mic.wav", "melodi.wav"):
        path = os.path.join(folder, name)
        with open(path, "wb") as fh:
            fh.write(b"RIFF-test")
        paths.append(path)
    return paths


def test_copy_unsaved_keeps_originals(home):
    mic, loop = _tracks(str(home / "tmp"))
    dest = copy_unsaved(mic, loop, "2026-01-02_03-04-05_Testsang",
                        dict(titel="Testsang", fejl="disk fuld"))
    assert dest is not None and UNSAVED_MARK in os.path.basename(dest)
    assert os.path.isfile(mic) and os.path.isfile(loop)      # stadig i temp
    assert sorted(os.listdir(dest)) == ["info.json", "melodi.wav", "mic.wav"]
    with open(os.path.join(dest, "info.json"), encoding="utf-8") as fh:
        assert json.load(fh)["fejl"] == "disk fuld"


def test_prune_never_removes_unsaved_copies(home, monkeypatch):
    monkeypatch.setattr(rawarchive, "KEEP_COUNT", 1)
    mic, loop = _tracks(str(home / "tmp"))
    unsaved = copy_unsaved(mic, loop, "gammel_Sang", {})
    old = time.time() - 60 * 86400
    os.utime(unsaved, (old, old))
    for i in range(3):
        archive_recording(*_tracks(str(home / f"t{i}")), f"gemt_{i}", {})
    prune_archive()
    left = os.listdir(raw_archive_dir())
    assert os.path.basename(unsaved) in left
    assert len(left) == 2
