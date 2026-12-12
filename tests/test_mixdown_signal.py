"""Signal-tests af mixdown på PCM-niveau: normalisering, pumpning og timing.

Alle signaler er syntetiske (rene toner, pulser og klik), så forventningen
kan regnes ud på forhånd i stedet for at blive aflyttet.
"""

import json
import re
import shutil
import subprocess
import wave

import numpy as np
import pytest

from sangoptager.audio import mixdown as mx

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg ikke installeret"
)

OUT_RATE = 44100


def _write(path, samples, rate):
    """Skriv float-samples (-1..1) som 16-bit WAV. 1-D = mono, 2-D = (n, kanaler)."""
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    pcm = np.clip(np.round(x * 32767), -32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(x.shape[1])
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return str(path)


def _as_read(samples):
    """Det, ffmpeg faktisk ser: værdien efter 16-bit afrunding, skaleret 1/32768."""
    x = np.asarray(samples, dtype=np.float64)
    return np.clip(np.round(x * 32767), -32767, 32767) / 32768.0


def _decode(path):
    """Dekodér en lydfil til float32 stereo. En mono-fil (som den gamle kæde
    kunne give) dubleres, så målingerne kan sammenlignes; at outputtet
    faktisk ER stereo, testes for sig."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "2", "-f", "f32le", "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, dtype="<f4").reshape(-1, 2).astype(np.float64)


def _render_wav(mic, loop, out, **kw):
    """Kør mixdowns egen kæde, men skriv ukomprimeret PCM i stedet for MP3,
    så sammenligningen ikke drukner i MP3-kodningens støj."""
    return mx._mixdown(mic, loop, str(out), codec_args=["-c:a", "pcm_f32le"], **kw)


def _tone_level_db(x, freq, rate):
    """Niveau (dB) af én frekvens i x via projektion på sin/cos (Goertzel-agtigt)."""
    t = np.arange(len(x)) / rate
    c = np.dot(x, np.cos(2 * np.pi * freq * t))
    s = np.dot(x, np.sin(2 * np.pi * freq * t))
    amp = 2 * np.hypot(c, s) / len(x)
    return 20 * np.log10(max(amp, 1e-12))


# ── R2: normaltilfældet ændrer ikke lyden ───────────────────────────────────

def _old_loudnorm_linear(mic, loop, out):
    """Den hidtidige kæde (to-pass loudnorm, linear=true), genskabt her i
    testen som facit. Mixet ligger over -16 LUFS, så loudnorm blev i lineær
    tilstand, og resultatet var et rent, konstant gain."""
    base = ("[0:a]volume=1.0000[voc];[1:a]volume=1.0000[mel];"
            "[voc][mel]amix=inputs=2:duration=longest:normalize=0,")
    ln = "loudnorm=I=-16:TP=-1.5:LRA=11"
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", mic, "-i", loop, "-filter_complex",
         base + ln + ":print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, check=True)
    st = json.loads(re.findall(r"\{[^{}]+\}", proc.stderr)[-1])
    linear = (f"{ln}:measured_I={st['input_i']}:measured_TP={st['input_tp']}"
              f":measured_LRA={st['input_lra']}"
              f":measured_thresh={st['input_thresh']}"
              f":offset={st['target_offset']}:linear=true:print_format=json")
    proc = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-i", mic, "-i", loop,
         "-filter_complex", base + linear, "-ar", "44100", "-c:a", "pcm_f32le",
         out], capture_output=True, text=True, check=True)
    after = json.loads(re.findall(r"\{[^{}]+\}", proc.stderr)[-1])
    assert after["normalization_type"] == "linear"   # forudsætningen for facit
    return out


def test_normal_case_is_plain_constant_gain(tmp_path):
    """Stereo-mikrofon med ens kanaler + stereo-melodi, samme samplerate, mix
    over -16 LUFS: resultatet skal være kildernes sum gange ét konstant gain
    (= -16 - målt), præcis som den gamle lineære loudnorm gav."""
    rate = OUT_RATE
    t = np.arange(rate * 8) / rate
    voice = (0.35 * np.sin(2 * np.pi * 300 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 1.3 * t))
             + 0.1 * np.sin(2 * np.pi * 900 * t))
    mel = np.stack([0.3 * np.sin(2 * np.pi * 440 * t),
                    0.3 * np.sin(2 * np.pi * 550 * t)], 1)
    mic_p = _write(tmp_path / "mic.wav", np.stack([voice, voice], 1), rate)
    mel_p = _write(tmp_path / "melodi.wav", mel, rate)

    measured = {}
    out = _render_wav(mic_p, mel_p, tmp_path / "ny.wav", measured=measured)
    got = _decode(out)

    # Ét konstant gain = target - målt; ingen limiter i normaltilfældet
    assert measured["limiter"] is False
    assert measured["gain_db"] == pytest.approx(-16.0 - measured["mix_lufs"], abs=1e-6)
    assert measured["gain_db"] < 0

    ref = _as_read(np.stack([voice, voice], 1)) + _as_read(mel)
    assert len(got) == len(ref)
    g = 10 ** (measured["gain_db"] / 20)
    resid = got - g * ref
    # Sample for sample: kun float-afrunding tilbage (langt under hørbart)
    assert np.max(np.abs(resid)) < 1e-5

    # Og samme gain som den gamle kæde (ebur128 og loudnorm runder forskelligt)
    old = _decode(_old_loudnorm_linear(mic_p, mel_p, str(tmp_path / "gammel.wav")))
    g_old = np.sum(old * ref) / np.sum(ref * ref)
    assert 20 * np.log10(g) == pytest.approx(20 * np.log10(g_old), abs=0.1)
    # Den gamle var også et rent gain på samme samples: ingen forskydning
    assert np.max(np.abs(old - g_old * ref)) < 1e-4


# ── R3: ingen pumpning ──────────────────────────────────────────────────────

MEL_HZ = 220
VOICE_HZ = 1000
VOICE_FROM_S = 10


def _pumping_case(tmp_path, kind):
    """Stille mix, hvor den gamle loudnorm faldt tilbage til dynamisk tilstand.

    peaky: korte, spidse stemmepulser (høj crest-faktor) - peak + løft
           overstiger loftet, så den gamle gik dynamisk, og den nye skal
           bruge limiteren.
    lra:   en jævn stemme, der først kommer ind halvvejs - lydstyrkeområdet
           (LRA) overstiger 11 LU, så den gamle gik dynamisk, uden at toppene
           kommer i nærheden af loftet.
    """
    rate = 48000
    seconds = 30
    t = np.arange(rate * seconds) / rate
    mel = 0.02 * np.sin(2 * np.pi * MEL_HZ * t)
    on = t >= VOICE_FROM_S
    if kind == "peaky":
        phase = t % 1.0
        env = np.where(on & (phase < 0.1), np.exp(-phase * 40), 0.0)
        voice = 0.3 * env * np.sin(2 * np.pi * VOICE_HZ * t)
    else:
        voice = np.where(on, 0.12, 0.0) * np.sin(2 * np.pi * VOICE_HZ * t)
    mic_p = _write(tmp_path / "mic.wav", voice, rate)
    mel_p = _write(tmp_path / "melodi.wav", np.stack([mel, mel], 1), rate)
    return mic_p, mel_p


def _melody_levels(path):
    """Melodiens niveau (dB) i hele sekunder før og efter stemmen kommer ind.
    Hele sekunder giver et helt antal perioder af begge toner, så stemmen ikke
    lækker ind i målingen af melodien."""
    x = _decode(path)[:, 0]
    sec = [x[i * OUT_RATE:(i + 1) * OUT_RATE] for i in range(len(x) // OUT_RATE)]
    lv = [_tone_level_db(s, MEL_HZ, OUT_RATE) for s in sec]
    before = lv[1:VOICE_FROM_S - 1]
    during = lv[VOICE_FROM_S + 2:len(lv) - 1]
    return float(np.mean(before)), float(np.mean(during)), lv


@pytest.mark.parametrize("kind", ["peaky", "lra"])
def test_melody_never_ducks_when_voice_enters(tmp_path, kind):
    """Melodien skal ligge på samme niveau, uanset om stemmen synger med.
    Med dynamisk loudnorm blev intro-melodien skruet op og dykkede, når
    stemmen kom ind - det, brugeren hørte som pumpning."""
    mic_p, mel_p = _pumping_case(tmp_path, kind)
    out = str(tmp_path / "ud.mp3")
    mx.mixdown(mic_p, mel_p, out, balance=0.5, normalize=True)

    before, during, per_second = _melody_levels(out)
    assert during == pytest.approx(before, abs=0.5), per_second
    # Hvert enkelt sekund med stemme, ikke kun gennemsnittet
    for lv in per_second[VOICE_FROM_S + 2:-1]:
        assert lv == pytest.approx(before, abs=0.5), per_second


def test_pumping_cases_report_limiter_as_expected(tmp_path):
    """Spidse toppe kræver limiteren; den jævne stemme gør ikke."""
    for kind, want in (("peaky", True), ("lra", False)):
        d = tmp_path / kind
        d.mkdir()
        mic_p, mel_p = _pumping_case(d, kind)
        measured = {}
        mx.mixdown(mic_p, mel_p, str(d / "ud.mp3"), measured=measured)
        assert measured["limiter"] is want
        assert measured["gain_db"] > 0      # stille mix: der skrues op


# ── R6: kanalformat og timing ───────────────────────────────────────────────

CLICK_AT_S = 1.0


def _click(rate, channels, seconds=2.0):
    x = np.zeros(int(rate * seconds))
    start = int(CLICK_AT_S * rate)
    x[start:start + int(0.002 * rate)] = 0.8
    return x if channels == 1 else np.stack([x] * channels, 1)


def _onset(x):
    """Første sample over halvdelen af maksimum."""
    a = np.abs(x)
    return int(np.argmax(a > 0.5 * a.max()))


COMBOS = [(mc, mr, lc, lr) for mc in (1, 2) for mr in (44100, 48000)
          for lc in (1, 2) for lr in (44100, 48000)]


@pytest.mark.parametrize("normalize", [True, False])
@pytest.mark.parametrize("mic_ch,mic_rate,mel_ch,mel_rate", COMBOS)
def test_click_lands_on_same_sample_in_both_tracks(tmp_path, mic_ch, mic_rate,
                                                    mel_ch, mel_rate, normalize):
    """Et klik på samme tidspunkt i begge spor skal ligge samme sted i
    outputtet - ingen kanal- eller samplerate-tilpasning må forskyde et spor.
    Sporene isoleres med balancen (0 = kun melodi, 1 = kun stemme)."""
    mic_p = _write(tmp_path / "mic.wav", _click(mic_rate, mic_ch), mic_rate)
    mel_p = _write(tmp_path / "melodi.wav", _click(mel_rate, mel_ch), mel_rate)
    onsets = {}
    for name, balance in (("stemme", 1.0), ("melodi", 0.0)):
        out = _render_wav(mic_p, mel_p, tmp_path / f"ud_{name}.wav",
                          balance=balance, normalize=normalize)
        y = _decode(out)
        # Stemmen ligger midt i billedet, melodien er stereo: begge kanaler
        assert _onset(y[:, 0]) == _onset(y[:, 1])
        onsets[name] = _onset(y[:, 0])
    tol = int(0.001 * OUT_RATE)
    expected = int(CLICK_AT_S * OUT_RATE)
    assert abs(onsets["stemme"] - onsets["melodi"]) <= tol, onsets
    assert abs(onsets["stemme"] - expected) <= tol, onsets


@pytest.mark.parametrize("mic_ch", [1, 2])
def test_output_is_always_stereo_44k_with_centered_voice(tmp_path, mic_ch):
    """En mono-mikrofon må ikke længere give en mono-MP3 med 3 dB lavere
    stemme: stemmen nedmixes til mono og lægges med fuld styrke i begge
    kanaler, uanset om mikrofonen leverede én eller to kanaler."""
    rate = 48000
    t = np.arange(rate * 3) / rate
    tone = 0.25 * np.sin(2 * np.pi * 500 * t)
    src = tone if mic_ch == 1 else np.stack([tone, tone], 1)
    mic_p = _write(tmp_path / "mic.wav", src, rate)
    out = str(tmp_path / "ud.mp3")
    mx.mixdown(mic_p, None, out, normalize=False)

    probe = subprocess.run(["ffmpeg", "-hide_banner", "-i", out],
                           capture_output=True, text=True).stderr
    assert "44100 Hz" in probe and "stereo" in probe
    y = _decode(out)
    sl = slice(OUT_RATE // 2, OUT_RATE * 5 // 2)
    for ch in (0, 1):
        assert _tone_level_db(y[sl, ch], 500, OUT_RATE) == pytest.approx(
            20 * np.log10(0.25), abs=0.2)


def test_stereo_mic_is_averaged_not_summed(tmp_path):
    """En stemme kun i venstre kanal kommer ud i begge kanaler med halv
    amplitude (gennemsnit), så en stereo-mikrofon ikke giver +6 dB."""
    rate = 44100
    t = np.arange(rate * 3) / rate
    left = 0.4 * np.sin(2 * np.pi * 700 * t)
    mic_p = _write(tmp_path / "mic.wav", np.stack([left, 0 * left], 1), rate)
    y = _decode(_render_wav(mic_p, None, tmp_path / "ud.wav", normalize=False))
    sl = slice(OUT_RATE // 2, OUT_RATE * 5 // 2)
    for ch in (0, 1):
        assert _tone_level_db(y[sl, ch], 700, OUT_RATE) == pytest.approx(
            20 * np.log10(0.2), abs=0.1)
