"""Auto-balance gennem hele mixet, med rigtig ffmpeg: forgennemløbet måler
sporene, og mixet lægger stemmen det rigtige stykke over melodien."""

import logging
import math
import os
import shutil
import threading
import time
import wave

import numpy as np
import pytest

from sangoptager.audio import autobalance as ab
from sangoptager.audio import mixdown as mx

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret"
)

RATE = 48000


def _write(path, samples, channels=1, rate=RATE):
    x = np.asarray(samples, dtype=np.float64)
    pcm = np.clip(np.round(x * 32767), -32767, 32767).astype("<i2")
    if channels == 2:
        pcm = np.repeat(pcm, 2)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return str(path)


def _tone(freq, amp, seconds, rate=RATE):
    t = np.arange(int(seconds * rate)) / rate
    return amp * np.sin(2 * np.pi * freq * t)


def _pair(tmp_path, voice_amp=0.5, melody_amp=0.1, seconds=10.0):
    """Stemme (mono) og melodi (stereo) som rene toner hele vejen igennem.
    Med 0,5 mod 0,1 ligger stemmen ca. 14 LU over melodien, som i den
    optagelse, hvor melodien druknede."""
    mic = _write(tmp_path / "mic.wav", _tone(440, voice_amp, seconds))
    loop = _write(tmp_path / "melodi.wav", _tone(220, melody_amp, seconds),
                  channels=2)
    return mic, loop


def _mix(tmp_path, mic, loop, **kw):
    measured = {}
    mx.mixdown(mic, loop, str(tmp_path / "ud.mp3"), measured=measured, **kw)
    return measured


def test_auto_puts_voice_at_target_over_melody(tmp_path):
    mic, loop = _pair(tmp_path)
    before = _mix(tmp_path, mic, loop, auto=False)
    after = _mix(tmp_path, mic, loop, auto=True)

    assert before["voice_minus_melody_lu"] == pytest.approx(14.0, abs=1.0)
    assert after["auto_voice_over_melody_lu"] == pytest.approx(
        before["voice_minus_melody_lu"], abs=0.2)
    assert after["auto_shift_db"] == pytest.approx(
        ab.TARGET_LU - after["auto_voice_over_melody_lu"])
    # Målingen efter balance-gain (gennemløb 1) bekræfter resultatet
    assert after["voice_minus_melody_lu"] == pytest.approx(ab.TARGET_LU, abs=0.2)
    assert after["balance"] < 0.5
    # Normaliseringen bygger på det endelige mix
    assert after["mix_lufs"] + after["gain_db"] == pytest.approx(-16.0)


def test_slider_fine_tunes_around_auto(tmp_path):
    mic, loop = _pair(tmp_path)
    measured = _mix(tmp_path, mic, loop, auto=True,
                    balance=ab.balance_for_offset(3.0))
    assert measured["voice_minus_melody_lu"] == pytest.approx(
        ab.TARGET_LU + 3.0, abs=0.2)


def test_auto_off_reports_balance_and_no_auto_keys(tmp_path):
    mic, loop = _pair(tmp_path)
    measured = _mix(tmp_path, mic, loop, auto=False, balance=0.6)
    assert measured["auto"] is False
    assert measured["balance"] == 0.6
    assert "auto_shift_db" not in measured


def test_silent_melody_leaves_balance_alone(tmp_path, caplog):
    mic, loop = _pair(tmp_path, melody_amp=0.0)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        measured = _mix(tmp_path, mic, loop, auto=True)
    assert measured["auto"] is True
    assert measured["auto_shift_db"] is None
    assert measured["balance"] == 0.5
    assert any("Auto-balance springes over" in r.getMessage()
               for r in caplog.records)


def test_voice_only_recording_is_not_touched(tmp_path):
    mic, _ = _pair(tmp_path)
    measured = _mix(tmp_path, mic, None, auto=True)
    assert measured["balance"] == 0.5
    assert "auto_shift_db" not in measured


def test_auto_works_without_normalisation(tmp_path):
    mic, loop = _pair(tmp_path)
    measured = _mix(tmp_path, mic, loop, auto=True, normalize=False)
    assert measured["auto_shift_db"] == pytest.approx(-8.0, abs=1.0)
    assert measured["balance"] == pytest.approx(
        ab.apply_shift(0.5, measured["auto_shift_db"]))


def test_auto_result_is_logged_in_danish(tmp_path, caplog):
    mic, loop = _pair(tmp_path)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        _mix(tmp_path, mic, loop, auto=True)
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("Auto-balance:")]
    assert len(lines) == 1
    assert "over melodien" in lines[0] and "sang" in lines[0]


def test_failed_auto_measurement_still_saves(tmp_path, monkeypatch, caplog):
    """Fejler forgennemløbet, gemmes sangen med brugerens balance. En sang
    uden auto er bedre end ingen sang."""
    real = mx._run_ffmpeg

    def failing_prepass(ffmpeg, inputs, filt, *args, **kw):
        if "framelog=verbose" in filt:
            raise OSError("kunne ikke starte")
        return real(ffmpeg, inputs, filt, *args, **kw)

    monkeypatch.setattr(mx, "_run_ffmpeg", failing_prepass)
    mic, loop = _pair(tmp_path)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        measured = _mix(tmp_path, mic, loop, auto=True)
    assert measured["balance"] == 0.5
    assert measured["auto_shift_db"] is None
    assert os.path.getsize(tmp_path / "ud.mp3") > 0
    assert any("Auto-balance" in r.getMessage() and r.levelno == logging.WARNING
               for r in caplog.records)


def test_cancel_during_auto_measurement(tmp_path):
    seconds = 600
    mic = _write(tmp_path / "mic.wav", _tone(500, 0.3, seconds, 8000), rate=8000)
    loop = _write(tmp_path / "melodi.wav", _tone(250, 0.3, seconds, 8000),
                  rate=8000)
    out = tmp_path / "ud.mp3"
    cancel = threading.Event()
    timer = threading.Timer(0.3, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(mx.MixdownCancelled):
            mx.mixdown(mic, loop, str(out), auto=True, cancel=cancel)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 2.0
    assert not out.exists()


def test_framelog_lines_come_from_the_prepass_filter(tmp_path):
    """Forgennemløbets graf giver blokke for begge spor, også når melodien
    er kortere end stemmen."""
    mic = _write(tmp_path / "mic.wav", _tone(440, 0.5, 3.0))
    loop = _write(tmp_path / "melodi.wav", _tone(220, 0.1, 2.0), channels=2)
    proc = mx._run_ffmpeg(mx.find_ffmpeg(), [mic, loop],
                          mx._auto_filter(1, 2), "verbose",
                          ["-f", "null", mx._NULL_SINK])
    assert proc.returncode == 0
    frames = ab.parse_framelog(proc.stderr)
    assert len(frames["stemme"]) == pytest.approx(30, abs=1)
    assert len(frames["melodi"]) == pytest.approx(20, abs=1)
    assert all(math.isfinite(v) for v in frames["stemme"][5:])
