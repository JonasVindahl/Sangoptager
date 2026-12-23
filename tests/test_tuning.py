"""Stemning af mikrofonen: fra samples til "skru op", "passer", "skru ned".

Målet er, at det kraftigste sted i sangen ligger 9-18 dB under loftet. Så er
der plads til et udbrud, og stemmen er stadig langt over mikrofonens støj.
"""

from __future__ import annotations

import math
import struct

import pytest

from sangoptager.audio.capture import (
    Levels,
    _has_flat_top,
    _measure,
    _WavWriter,
)
from sangoptager.audio.tuning import Level, LevelTracker, Tuner, position

RATE = 48000


def _sine(amplitude: float, freq: float = 220.0, n: int = 1024,
          ceiling: float = 9.9, gain: float = 1.0, channels: int = 1,
          noise: int = 0) -> bytes:
    """Sinus i 16-bit. ceiling er A/D'ens loft (før gain), og gain er Windows'
    niveau, som skruer digitalt ned bagefter."""
    out = []
    for i in range(n):
        v = amplitude * math.sin(2 * math.pi * freq * i / RATE)
        v = max(-ceiling, min(ceiling, v)) * gain
        s = round(v * 32767) + (((i * 7919) % (2 * noise + 1)) - noise
                                if noise else 0)
        out.append(struct.pack("<h", max(-32768, min(32767, s))) * channels)
    return b"".join(out)


def _from_the_microphone(freq: float, channels: int = 1, n: int = 1024,
                         gain: float = 1.0) -> bytes:
    """Sådan ser en for kraftig tone ud fra G-Track Pro'en: skåret af lidt
    under fuld styrke og derefter gennem et højpas, så toppen hælder omkring
    0,06 % pr. sample. Formen og bredden på 10-30 samples er målt på rigtige
    optagelser."""
    out, before, y = [], 0.0, 0.0
    leak = 1 - 2 * math.pi * 5 / RATE
    for i in range(n):
        v = 1.3 * math.sin(2 * math.pi * freq * i / RATE)
        v = max(-0.95, min(0.95, v))
        y = leak * (y + v - before)
        before = v
        s = max(-32768, min(32767, round(y * gain * 32767)))
        out.append(struct.pack("<h", s) * channels)
    return b"".join(out)


def _measure_track(pcm: bytes, channels: int) -> tuple[float, float, bool]:
    rms, peak = _measure(pcm)
    return rms, peak, _has_flat_top(pcm, channels, peak)


def _levels(db: float, clipping: bool = False, ceiling: float = 1.0) -> Levels:
    return Levels(rms=0.1, peak=ceiling * 10 ** (db / 20), clipping=clipping,
                  ceiling=ceiling)


# ── Flade toppe ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gain", [0.95, 0.5, 0.25])
@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("noise", [0, 1])
def test_clipping_below_full_scale_is_found(gain, channels, noise):
    """Er mikrofonens niveau i Windows under 100 %, skrues de klippede toppe
    digitalt ned bagefter. De rammer så aldrig 32767, og før v1.19.0 så
    appen dem ikke. noise er PortAudios dither på ±1."""
    pcm = _sine(1.5, ceiling=1.0, gain=gain, channels=channels, noise=noise)
    _, peak, flat = _measure_track(pcm, channels)
    assert flat is True
    assert peak == pytest.approx(gain, abs=0.001)


@pytest.mark.parametrize("gain", [1.0, 0.7, 0.3])
@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("freq", [400, 600, 900])
def test_the_sloping_tops_of_the_real_microphone_are_found(freq, channels,
                                                           gain):
    """En skåret top fra mikrofonen er ikke helt flad. Den hælder, og den
    ligger under 32767, så den blev overset, selv med niveauet på 100 %."""
    pcm = _from_the_microphone(freq, channels, gain=gain)
    _, peak, flat = _measure_track(pcm, channels)
    assert peak < 0.999
    assert flat is True


def test_a_round_top_with_a_flat_tip_is_not_clipped():
    """Fem samples på næsten samme højde i toppen af en rund bølge. Den
    slags findes i almindelig sang og gav falsk alarm."""
    tip = [6930, 6975, 7010, 7040, 7069, 7069, 7071, 7070, 7069, 7040, 7010,
           6975, 6930]
    ramp = [round(6900 * math.sin(math.pi / 2 * i / 60)) for i in range(60)]
    pcm = struct.pack(f"<{2 * len(ramp) + len(tip)}h", *ramp, *tip,
                      *reversed(ramp))
    assert _measure_track(pcm, 1)[2] is False


@pytest.mark.parametrize("freq", [60, 80, 110, 220, 440, 1000, 3000])
@pytest.mark.parametrize("amplitude", [0.12, 0.3, 0.6, 0.95])
def test_clean_tones_are_not_flat(freq, amplitude):
    """En ren, dyb tone er også næsten flad på toppen. Den må ikke ligne
    forvrængning."""
    for start in range(3):
        pcm = _sine(amplitude, freq=freq + start * 0.7, n=2048)
        assert _measure_track(pcm, 1)[2] is False


def test_silence_and_constant_signal_are_not_flat():
    assert _measure_track(bytes(2048), 1)[2] is False
    assert _measure_track(struct.pack("<h", 12000) * 1024, 1)[2] is False
    assert _measure_track(b"", 2) == (0.0, 0.0, False)


def _writer(tmp_path, **kw):
    return _WavWriter(str(tmp_path / "m.wav"), 1, RATE, **kw)


def test_writer_learns_the_ceiling_and_counts_the_clipping(tmp_path):
    w = _writer(tmp_path, flat_tops=True)
    w.write(_sine(1.5, ceiling=1.0, gain=0.5, n=RATE // 10))
    levels = w.read_levels()
    assert levels.clipping is True
    assert levels.ceiling == pytest.approx(0.5, abs=0.001)
    assert w.clipped_seconds > 0
    # Et signal over loftet viser, at der er skruet op i Windows igen
    w.write(_sine(0.8))
    assert w.read_levels().ceiling == 1.0
    w.close()


def test_clipped_spots_are_what_can_be_heard(tmp_path):
    """Ét skåret ord er ét sted, uanset hvor mange buffere det rammer. Et
    langt råb tæller højst ét sted i sekundet."""
    w = _writer(tmp_path, flat_tops=True)
    loud, soft = _from_the_microphone(600), _sine(0.3)
    second = RATE // 1024 + 1
    assert w.clipped_spots == 0
    for _ in range(3):
        for _ in range(4):
            w.write(loud)
        for _ in range(second):
            w.write(soft)
    assert w.clipped_spots == 3
    for _ in range(5 * second):
        w.write(loud)
    assert w.clipped_spots in (8, 9)
    w.close()


def test_melody_track_is_not_checked_for_flat_tops(tmp_path):
    """Kraftigt masteret musik har flade toppe med vilje."""
    w = _writer(tmp_path)
    w.write(_sine(1.5, ceiling=1.0, gain=0.5))
    assert w.read_levels().clipping is False
    assert w.clipped_seconds == 0
    w.close()


def test_a_known_ceiling_is_used_from_the_start(tmp_path):
    w = _writer(tmp_path, flat_tops=True, ceiling=0.5)
    w.write(_sine(0.2))
    assert w.read_levels().ceiling == 0.5
    w.close()


def test_read_levels_never_misses_a_peak_between_two_reads(tmp_path):
    """Der læses hver 80 ms, men en buffer er 21 ms. En kort top, der kom lige
    efter sidste aflæsning, skal stadig med i den næste."""
    w = _writer(tmp_path, flat_tops=True)
    w.write(_sine(0.8))
    for _ in range(3):
        w.write(_sine(0.05))
    assert w.read_levels().peak == pytest.approx(0.8, abs=0.01)
    w.write(_sine(0.05))
    assert w.read_levels().peak == pytest.approx(0.05, abs=0.01)
    w.close()


# ── Zonerne ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("db, level", [
    (-70, Level.QUIET), (-35, Level.LOW), (-22, Level.SLIGHTLY_LOW),
    (-17, Level.FITS), (-10, Level.FITS), (-5, Level.HIGH)])
def test_levels_follow_the_zones(db, level):
    assert LevelTracker(1.5).update(_levels(db), 0.0).level is level


def test_clipping_wins_over_the_level_and_stands_at_the_far_right():
    """Med et sænket Windows-niveau ligger klippede toppe midt på skalaen.
    Viste måleren "passer", ville den sige det modsatte af teksten."""
    r = LevelTracker(1.5).update(_levels(-13, clipping=True), 0.0)
    assert r.level is Level.CLIPPING
    assert r.position == 1.0


def test_levels_are_measured_from_the_ceiling():
    r = LevelTracker(1.5).update(_levels(-13, ceiling=0.25), 0.0)
    assert r.level is Level.FITS
    assert r.position == pytest.approx(0.52, abs=0.02)


def test_the_three_fields_are_the_three_zones():
    assert position(-27) == 0.0 and position(0) == 1.0
    assert position(-18) == pytest.approx(1 / 3)
    assert position(-9) == pytest.approx(2 / 3)
    assert position(-90) == 0.0 and position(6) == 1.0


def test_loudest_moment_is_held_and_then_let_go():
    t = LevelTracker(1.5)
    assert t.update(_levels(-12), 0.0).level is Level.FITS
    assert t.update(_levels(-60), 1.0).level is Level.FITS     # en vejrtrækning
    assert t.update(_levels(-60), 1.6).level is Level.QUIET


def test_a_level_on_the_border_does_not_flicker():
    t = LevelTracker(0.05)
    seen = {t.update(_levels(-9.0 + d), i * 0.1).level
            for i, d in enumerate((-0.4, 0.4, -0.3, 0.5, -0.5))}
    assert len(seen) == 1


# ── Stemningen ──────────────────────────────────────────────────────────────

def _feed(tuner, db, start, seconds, clipping=False):
    r = None
    for i in range(int(seconds / 0.08) + 1):
        r = tuner.update(_levels(db, clipping), start + i * 0.08)
    return r


def test_tuner_is_done_after_three_seconds_that_fit():
    t = Tuner()
    assert _feed(t, -12, 0, 2.5).done is False
    assert _feed(t, -12, 2.6, 1.0).done is True


def test_a_breath_does_not_start_over():
    t = Tuner()
    _feed(t, -12, 0, 2.0)
    assert _feed(t, -80, 2.1, 3.0).level is Level.QUIET
    assert _feed(t, -12, 5.2, 1.6).done is True


@pytest.mark.parametrize("db, clipping", [(-4, False), (-24, False), (-2, True)])
def test_a_wrong_level_starts_over(db, clipping):
    t = Tuner()
    _feed(t, -12, 0, 2.5)
    _feed(t, db, 2.6, 2.0, clipping)
    assert _feed(t, -12, 6.5, 2.0).done is False


def test_tuner_knows_how_long_it_has_been_quiet():
    t = Tuner()
    assert _feed(t, -80, 0, 7.0).quiet_s == pytest.approx(7.0, abs=0.2)
    assert _feed(t, -12, 7.1, 0.5).quiet_s == 0.0
