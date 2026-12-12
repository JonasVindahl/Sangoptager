import logging
import math
import os
import re
import shutil
import struct
import sys
import threading
import time
import wave

import pytest

from sangoptager.audio.mixdown import balance_gains, mixdown

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret"
)


def _write_sine(path, freq, rate, seconds=1.0, channels=1):
    frames = int(rate * seconds)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        for i in range(frames):
            val = int(0.4 * 32767 * math.sin(2 * math.pi * freq * i / rate))
            wf.writeframes(struct.pack("<h", val) * channels)


def test_balance_gains_neutral_is_unity():
    mic, loop = balance_gains(0.5)
    assert mic == pytest.approx(1.0)
    assert loop == pytest.approx(1.0)


def test_balance_gains_extremes():
    mic, loop = balance_gains(1.0)
    assert loop == pytest.approx(0.0)
    assert mic > 1.0
    mic, loop = balance_gains(0.0)
    assert mic == pytest.approx(0.0)


def test_mix_two_tracks_different_rates(tmp_path):
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    out = str(tmp_path / "ud.mp3")
    _write_sine(mic, 440, 44100)
    _write_sine(loop, 330, 48000, channels=2)

    result = mixdown(mic, loop, out, balance=0.5)
    assert os.path.getsize(result) > 1000
    # WAV-filerne må ikke være rørt
    assert os.path.isfile(mic) and os.path.isfile(loop)


def test_mix_single_track(tmp_path):
    mic = str(tmp_path / "mic.wav")
    out = str(tmp_path / "ud.mp3")
    _write_sine(mic, 440, 44100)
    assert os.path.getsize(mixdown(mic, None, out)) > 1000


def test_mix_without_normalize(tmp_path):
    mic = str(tmp_path / "mic.wav")
    out = str(tmp_path / "ud.mp3")
    _write_sine(mic, 440, 44100)
    assert os.path.getsize(mixdown(mic, None, out, normalize=False)) > 1000


def test_normalize_lifts_quiet_recording(tmp_path):
    """En meget stille optagelse skal komme ud væsentligt kraftigere."""
    import subprocess

    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100, seconds=3.0)

    # Dæmp kildesignalet kraftigt (-30 dB) og mix med/uden normalisering
    quiet = str(tmp_path / "quiet.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mic,
                    "-af", "volume=-30dB", quiet], check=True)

    def mean_volume(path):
        out = subprocess.run(
            ["ffmpeg", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True,
        ).stderr
        for line in out.splitlines():
            if "mean_volume" in line:
                return float(line.split("mean_volume:")[1].split("dB")[0])
        raise AssertionError("volumedetect gav intet resultat")

    raw = str(tmp_path / "raw.mp3")
    norm = str(tmp_path / "norm.mp3")
    mixdown(quiet, None, raw, normalize=False)
    mixdown(quiet, None, norm, normalize=True)
    assert mean_volume(norm) > mean_volume(raw) + 10  # mindst 10 dB løft


def test_mix_no_tracks_raises(tmp_path):
    from sangoptager.audio.mixdown import MixdownError

    with pytest.raises(MixdownError):
        mixdown(None, None, str(tmp_path / "ud.mp3"))


def test_full_pipeline_mix_then_tag(tmp_path):
    """End-to-end: mix → læg i månedsmappe → retag hele mappen."""
    import datetime

    from mutagen.mp3 import MP3

    from sangoptager.library import album_folder, build_filename, retag_folder

    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100)

    when = datetime.datetime(2026, 7, 30, 12, 0, 0)
    dest_dir = album_folder(str(tmp_path / "sync"), when)
    os.makedirs(dest_dir)
    dest = os.path.join(dest_dir, build_filename("Testsangen", when))

    mixdown(mic, None, dest)
    total = retag_folder(dest_dir, "2026-07", artist="Far")

    assert total == 1
    audio = MP3(dest)
    assert str(audio.tags["TIT2"]) == "Testsangen"
    assert str(audio.tags["TALB"]) == "2026-07"
    assert str(audio.tags["TPE1"]) == "Far"
    assert str(audio.tags["TRCK"]) == "1/1"


# ── Normalisering: måling, gain og limiter ──────────────────────────────────

def _write_samples(path, samples, rate=44100, channels=1):
    """Skriv en liste af float-samples (-1..1) som 16-bit WAV."""
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"".join(
            struct.pack("<h", max(-32767, min(32767, round(s * 32767)))) * channels
            for s in samples))


def _peak_dbfs(path):
    """Højeste sample (dBFS) efter dekodning, via ffmpegs astats."""
    import subprocess

    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", path, "-af", "astats=metadata=0",
         "-f", "null", "-"], capture_output=True, text=True).stderr
    peaks = [float(v) for v in re.findall(r"Peak level dB:\s*(-?[\d.]+|-inf)", err)]
    return max(peaks)


def test_measured_dict_is_filled(tmp_path):
    """measured fyldes med måletallene; returværdien er stadig stien."""
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    out = str(tmp_path / "ud.mp3")
    _write_sine(mic, 440, 44100, seconds=3.0)
    _write_sine(loop, 330, 48000, seconds=3.0, channels=2)

    measured = {}
    assert mixdown(mic, loop, out, measured=measured) == out
    for key in ("voice_lufs", "melody_lufs", "voice_minus_melody_lu",
                "mix_lufs", "mix_peak_db", "gain_db"):
        assert isinstance(measured[key], float), key
    assert isinstance(measured["limiter"], bool)
    assert isinstance(measured["normalized"], bool)
    assert measured["normalized"] is True
    assert measured["voice_minus_melody_lu"] == pytest.approx(
        measured["voice_lufs"] - measured["melody_lufs"])
    assert measured["gain_db"] == pytest.approx(-16.0 - measured["mix_lufs"])


def test_measurement_is_logged_in_one_danish_line(tmp_path, caplog):
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    _write_sine(mic, 440, 44100, seconds=3.0)
    _write_sine(loop, 330, 44100, seconds=3.0, channels=2)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        mixdown(mic, loop, str(tmp_path / "ud.mp3"))
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("Måling:")]
    assert len(lines) == 1
    assert re.match(r"Måling: stemme -?\d+\.\d LUFS, melodi -?\d+\.\d LUFS "
                    r"\(forskel [+-]\d+\.\d\), mix -?\d+\.\d LUFS, "
                    r"peak -?\d+\.\d dB → gain [+-]\d+\.\d dB", lines[0])


@pytest.mark.parametrize("seconds", [3.0, 0.1])
def test_silent_or_tiny_recording_saves_with_zero_gain(tmp_path, caplog, seconds):
    """Tavs optagelse (ebur128 giver -70 LUFS / -inf peak) eller kortere end
    én måleblok: ingen exception, gain 0 dB, og det står i loggen."""
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    n = int(44100 * seconds)
    _write_samples(mic, [0.0] * n)
    _write_samples(loop, [0.0] * n, channels=2)
    measured = {}
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        out = mixdown(mic, loop, str(tmp_path / "ud.mp3"), measured=measured)
    assert os.path.getsize(out) > 0
    assert measured["gain_db"] == 0.0
    assert measured["normalized"] is False
    assert measured["limiter"] is False
    assert any("for stille" in r.getMessage() for r in caplog.records)


def test_failed_measurement_still_saves_behind_a_limiter(tmp_path, monkeypatch,
                                                         caplog):
    """Fejler målingen, gemmes sangen uden normalisering. Men to kraftige
    spor lagt sammen går over fuld styrke, og uden noget værn ville MP3'en
    blive klippet hårdt. Så sættes limiteren på."""
    import subprocess

    from sangoptager.audio import mixdown as mod

    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    _write_sine(mic, 440, 44100, seconds=1.0)
    _write_sine(loop, 220, 44100, seconds=1.0, channels=2)

    real = mod._run_ffmpeg
    filters = []

    def measuring_fails(ffmpeg, inputs, filt, loglevel, tail, cancel=None):
        if "-f" in tail and "null" in tail:
            return subprocess.CompletedProcess([ffmpeg], 1, "", "")
        filters.append(filt)
        return real(ffmpeg, inputs, filt, loglevel, tail, cancel)

    monkeypatch.setattr(mod, "_run_ffmpeg", measuring_fails)
    measured = {}
    with caplog.at_level(logging.WARNING, logger="sangoptager"):
        out = mixdown(mic, loop, str(tmp_path / "ud.mp3"), measured=measured)
    assert os.path.getsize(out) > 0
    assert measured["normalized"] is False
    assert measured["gain_db"] == 0.0
    assert measured["limiter"] is True
    assert "alimiter" in filters[0]
    assert any("uden normalisering" in r.getMessage() for r in caplog.records)


def test_final_lift_is_capped(tmp_path, caplog):
    """En næsten tavs optagelse (her ca. -60 LUFS) løftes højst MAX_GAIN_DB,
    så støjgulvet ikke skrues op til fuld styrke."""
    from sangoptager.audio.mixdown import MAX_GAIN_DB

    mic = str(tmp_path / "mic.wav")
    rate = 44100
    _write_samples(mic, [0.0015 * math.sin(2 * math.pi * 440 * i / rate)
                         for i in range(rate * 3)])
    measured = {}
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        mixdown(mic, None, str(tmp_path / "ud.mp3"), measured=measured)
    assert measured["mix_lufs"] < -16.0 - MAX_GAIN_DB
    assert measured["gain_db"] == MAX_GAIN_DB
    assert measured["gain_capped"] is True
    assert any("loft" in r.getMessage() for r in caplog.records)


def test_no_limiter_when_peaks_stay_below_ceiling(tmp_path):
    """Normaltilfældet (mixet skal skrues ned) er ren, konstant forstærkning:
    hverken loudnorm eller limiter i filterkæden."""
    from sangoptager.audio import mixdown as mx

    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100, seconds=3.0)
    filters = []
    real = mx._run_ffmpeg

    def spy(ffmpeg, inputs, filt, *a, **kw):
        filters.append(filt)
        return real(ffmpeg, inputs, filt, *a, **kw)

    mx._run_ffmpeg = spy
    try:
        measured = {}
        mixdown(mic, None, str(tmp_path / "ud.mp3"), measured=measured)
    finally:
        mx._run_ffmpeg = real
    assert measured["limiter"] is False
    assert not any("loudnorm" in f for f in filters)
    assert "alimiter" not in filters[-1]


def test_without_normalize_level_is_untouched(tmp_path):
    """normalize=False: limiteren må ikke efterforstærke. alimiter har
    level=true som standard og løftede så alt med 1/0.97 (+0,26 dB)."""
    mic = str(tmp_path / "mic.wav")
    rate = 44100
    amp = 10 ** (-20 / 20)
    _write_samples(mic, [amp * math.sin(2 * math.pi * 441 * i / rate)
                         for i in range(rate * 2)])
    out = str(tmp_path / "ud.wav")
    from sangoptager.audio import mixdown as mx

    mx._mixdown(mic, None, out, normalize=False,
                codec_args=["-c:a", "pcm_f32le"])
    assert _peak_dbfs(out) == pytest.approx(-20.0, abs=0.02)


def test_without_normalize_limiter_still_catches_overs(tmp_path):
    """Lægges to kraftige spor sammen, holder limiteren stadig loftet."""
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    rate = 44100
    tone = [0.9 * math.sin(2 * math.pi * 441 * i / rate) for i in range(rate * 2)]
    _write_samples(mic, tone)
    _write_samples(loop, tone, channels=2)
    out = str(tmp_path / "ud.wav")
    from sangoptager.audio import mixdown as mx

    mx._mixdown(mic, loop, out, normalize=False,
                codec_args=["-c:a", "pcm_f32le"])
    assert _peak_dbfs(out) <= 20 * math.log10(0.97) + 0.05


# ── Annullering ─────────────────────────────────────────────────────────────

def _long_pair(tmp_path, minutes=10, rate=8000):
    """Lange, men små spor: 8 kHz mono, så de er hurtige at skrive."""
    mic = str(tmp_path / "mic.wav")
    loop = str(tmp_path / "melodi.wav")
    period = [int(0.3 * 32767 * math.sin(2 * math.pi * i / 16)) for i in range(16)]
    chunk = struct.pack("<16h", *period) * (rate // 16)
    for path in (mic, loop):
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(chunk * (60 * minutes))
    return mic, loop


@pytest.mark.parametrize("normalize", [False, True])
def test_cancel_stops_ffmpeg_quickly_and_leaves_no_file(tmp_path, normalize):
    from sangoptager.audio.mixdown import MixdownCancelled, MixdownError

    assert issubclass(MixdownCancelled, MixdownError)
    mic, loop = _long_pair(tmp_path)
    out = str(tmp_path / "ud.mp3")
    cancel = threading.Event()
    set_at = []

    def fire():
        set_at.append(time.monotonic())
        cancel.set()

    timer = threading.Timer(0.5, fire)
    timer.start()
    try:
        with pytest.raises(MixdownCancelled):
            mixdown(mic, loop, out, normalize=normalize, cancel=cancel)
    finally:
        timer.cancel()
    returned = time.monotonic()
    assert set_at, "mixet blev færdigt, før der blev annulleret"
    assert returned - set_at[0] < 1.0
    assert not os.path.exists(out)


def test_cancel_before_start_raises_without_running(tmp_path):
    from sangoptager.audio.mixdown import MixdownCancelled

    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100)
    cancel = threading.Event()
    cancel.set()
    out = str(tmp_path / "ud.mp3")
    with pytest.raises(MixdownCancelled):
        mixdown(mic, None, out, cancel=cancel)
    assert not os.path.exists(out)


# ── Fejl fra ffmpeg skal kunne spores ───────────────────────────────────────

_FAKE_FFMPEG = ("import sys\n"
                "sys.stderr.write(sys.argv[1])\n"
                "sys.exit(int(sys.argv[2]))\n")


def _fake_ffmpeg(monkeypatch, stderr_text, code):
    """Lad mixdown starte et falsk ffmpeg, der skriver stderr_text og afslutter
    med code.

    Det er en rigtig proces, så pipe-læsningen og returkoden går den ægte vej.
    Den køres med Python selv i stedet for et sh-script: scriptet kunne ikke
    køre på Windows, og det er dér, appen og udgivelsens tests kører.
    """
    from sangoptager.audio import mixdown as mx

    real_popen = mx.subprocess.Popen

    def popen(cmd, **kwargs):
        return real_popen([sys.executable, "-c", _FAKE_FFMPEG, stderr_text,
                           str(code)], **kwargs)

    monkeypatch.setattr(mx, "find_ffmpeg", lambda: "ffmpeg-falsk")
    monkeypatch.setattr(mx.subprocess, "Popen", popen)


@pytest.mark.parametrize("normalize", [False, True])
def test_ffmpeg_failure_with_empty_stderr_says_so(tmp_path, monkeypatch,
                                                  caplog, normalize):
    """11. september: 'ffmpeg fejlede:' og intet andet. Returkoden skal med,
    og en tom fejlbesked skal siges tydeligt."""
    from sangoptager.audio import mixdown as mx

    _fake_ffmpeg(monkeypatch, "", 3)
    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        with pytest.raises(mx.MixdownError) as exc:
            mixdown(mic, None, str(tmp_path / "ud.mp3"), normalize=normalize)
    text = str(exc.value)
    assert "returkode 3" in text
    assert "ingen fejlbesked" in text
    assert any(r.levelno == logging.ERROR and "returkode 3" in r.getMessage()
               for r in caplog.records)


def test_ffmpeg_failure_logs_whole_stderr(tmp_path, monkeypatch, caplog):
    from sangoptager.audio import mixdown as mx

    long_err = "\n".join(f"linje {i}: noget gik galt i filteret" for i in range(80))
    _fake_ffmpeg(monkeypatch, long_err, 1)
    mic = str(tmp_path / "mic.wav")
    _write_sine(mic, 440, 44100)
    with caplog.at_level(logging.INFO, logger="sangoptager"):
        with pytest.raises(mx.MixdownError) as exc:
            mixdown(mic, None, str(tmp_path / "ud.mp3"), normalize=False)
    assert "returkode 1" in str(exc.value)
    errors = "\n".join(r.getMessage() for r in caplog.records
                       if r.levelno == logging.ERROR)
    assert "linje 0:" in errors and "linje 79:" in errors
