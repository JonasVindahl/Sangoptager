"""Auto-balance: målingen af stemme mod melodi i de sungne afsnit og
omregningen mellem balance og dB. Rene funktioner, ingen ffmpeg."""

import math

import pytest

from sangoptager.audio import autobalance as ab
from sangoptager.audio.mixdown import balance_gains

SILENCE = -120.7   # det ebur128 melder for digital stilhed


def _song(sung_voice, sung_melody, *, sung_s=60.0, intro_s=20.0,
          intro_melody=None, pause_voice=SILENCE):
    """Momentane blokke for en sang: et intro uden sang og derefter sang.
    intro_melody: melodiens niveau i introet (standard = som under sang)."""
    intro = round(intro_s / ab.FRAME_S)
    sung = round(sung_s / ab.FRAME_S)
    voice = [pause_voice] * intro + [sung_voice] * sung
    melody = ([sung_melody if intro_melody is None else intro_melody] * intro
              + [sung_melody] * sung)
    return voice, melody


def test_shift_brings_voice_to_target_over_melody():
    voice, melody = _song(-14.0, -28.0)     # stemmen 14 LU over
    res = ab.measure_shift(voice, melody)
    assert res.voice_over_melody_lu == pytest.approx(14.0)
    assert res.shift_db == pytest.approx(ab.TARGET_LU - 14.0)
    assert res.sung_s == pytest.approx(60.0)
    assert not res.capped


def test_only_sung_blocks_count_not_a_loud_intro():
    """Et højt instrumentalt intro må ikke trække melodiens tal op: så ville
    stemmen blive skruet op i hele sangen."""
    voice, melody = _song(-20.0, -24.0, intro_melody=-10.0)
    res = ab.measure_shift(voice, melody)
    assert res.voice_over_melody_lu == pytest.approx(4.0)
    assert res.shift_db == pytest.approx(2.0)


def test_quiet_breaths_between_lines_are_not_counted_as_singing():
    """Blokke under stemmens relative gate (vejrtrækning, rumstøj) er ikke
    sang, selv om de er over den absolutte gate."""
    voice, melody = _song(-18.0, -26.0, pause_voice=-45.0)
    res = ab.measure_shift(voice, melody)
    assert res.sung_s == pytest.approx(60.0)
    assert res.voice_over_melody_lu == pytest.approx(8.0)


def test_mean_is_taken_over_energy_not_over_lufs_numbers():
    # Halvdelen af sangen 10 LU højere: energimiddel = -20 + 10·log10(5,5)
    voice = [-20.0] * 300 + [-10.0] * 300
    melody = [-30.0] * 600
    res = ab.measure_shift(voice, melody)
    expected = 10 * math.log10((10 ** -2 + 10 ** -1) / 2) - -30.0
    assert res.voice_over_melody_lu == pytest.approx(expected)


@pytest.mark.parametrize("diff, shift, capped", [(40.0, -12.0, True),
                                                 (-30.0, 20.0, True),
                                                 (-13.0, 19.0, False),
                                                 (18.0, -12.0, False)])
def test_shift_is_capped(diff, shift, capped):
    voice, melody = _song(-10.0, -10.0 - diff)
    res = ab.measure_shift(voice, melody)
    assert res.shift_db == pytest.approx(shift)
    assert res.capped is capped


def test_silent_voice_track_gives_no_shift():
    res = ab.measure_shift([SILENCE] * 600, [-20.0] * 600)
    assert res.shift_db is None
    assert res.reason


def test_too_little_singing_gives_no_shift():
    voice, melody = _song(-15.0, -25.0, sung_s=3.0)
    res = ab.measure_shift(voice, melody)
    assert res.shift_db is None
    assert "3.0 s" in res.reason


def test_a_cappella_gives_no_shift():
    """Uden melodi under sangen er der intet forhold at sætte. Ellers ville
    stemmen blive skruet 12 dB ned mod en melodi, der ikke findes."""
    voice, melody = _song(-15.0, SILENCE, intro_melody=-20.0)
    res = ab.measure_shift(voice, melody)
    assert res.shift_db is None
    assert "melodien" in res.reason


def test_melody_dropping_out_while_singing_does_not_pull_voice_down():
    """Forsvinder melodien et stykke (lyden skiftede til Bluetooth, videoen
    blev sat på pause), må de stille blokke ikke tælle som en svagere
    melodi. Ellers blev stemmen skruet ned i hele sangen."""
    voice, melody = _song(-15.0, -25.0)
    melody[-200:] = [SILENCE] * 200          # en tredjedel af sangen
    res = ab.measure_shift(voice, melody)
    assert res.voice_over_melody_lu == pytest.approx(10.0)


def test_tracks_of_different_length_are_paired_from_the_start():
    voice, melody = _song(-15.0, -25.0)
    res = ab.measure_shift(voice + [-15.0] * 200, melody)
    assert res.voice_over_melody_lu == pytest.approx(10.0)


def test_nan_blocks_are_ignored_and_minus_inf_is_silence():
    voice, melody = _song(-15.0, -25.0)
    voice[-5:] = [math.nan] * 5
    melody[-10:-5] = [-math.inf] * 5
    res = ab.measure_shift(voice, melody)
    assert res.shift_db is not None
    assert math.isfinite(res.voice_over_melody_lu)


# ── Balance ↔ dB ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("balance", [0.1, 0.3, 0.5, 0.62, 0.9])
def test_offset_matches_the_gains_of_the_mix(balance):
    mic, loop = balance_gains(balance)
    assert ab.balance_offset_db(balance) == pytest.approx(
        20 * math.log10(mic / loop), abs=1e-9)


@pytest.mark.parametrize("offset", [-14.1, -3.0, 0.0, 2.5, 8.0])
def test_balance_for_offset_is_the_inverse(offset):
    assert ab.balance_offset_db(ab.balance_for_offset(offset)) == \
        pytest.approx(offset, abs=1e-9)


def test_apply_shift_adds_to_the_users_choice():
    # Skyderen 3 dB mod stemme, auto vil 5 dB ned: i alt 2 dB ned
    user = ab.balance_for_offset(3.0)
    final = ab.apply_shift(user, -5.0)
    assert ab.balance_offset_db(final) == pytest.approx(-2.0)


def test_apply_shift_at_neutral_is_exactly_the_shift():
    final = ab.apply_shift(0.5, -8.1)
    mic, loop = balance_gains(final)
    assert 20 * math.log10(mic / loop) == pytest.approx(-8.1)


@pytest.mark.parametrize("balance", [0.0, 1.0])
def test_apply_shift_leaves_one_track_only_alone(balance):
    assert ab.apply_shift(balance, 6.0) == balance


def test_apply_shift_without_result_leaves_balance_alone():
    assert ab.apply_shift(0.37, None) == 0.37


# ── ffmpeg-output ───────────────────────────────────────────────────────────

FRAMELOG = """\
[ebur128@stemme @ 0x558a4576b000] EBU +9 scale
[ebur128@stemme @ 0x558a4574d980] t: 0.0999773  TARGET:-23 LUFS    M:-120.7 S:-120.7     I: -70.0 LUFS       LRA:   0.0 LU
[ebur128@melodi @ 0x558a45810540] t: 0.0999773  TARGET:-23 LUFS    M:-120.7 S:-120.7     I: -70.0 LUFS       LRA:   0.0 LU
[ebur128@melodi @ 0x558a45810540] t: 0.199977   TARGET:-23 LUFS    M: -22.0 S:-120.7     I: -22.0 LUFS       LRA:   0.0 LU
[ebur128@stemme @ 0x558a4574d980] t: 0.199977   TARGET:-23 LUFS    M: -18.7 S:-120.7     I: -18.7 LUFS       LRA:   0.0 LU
[ebur128@stemme @ 0x558a4574d980] t: 0.299977   TARGET:-23 LUFS    M:  -inf S:-120.7     I: -18.7 LUFS       LRA:   0.0 LU
[ebur128@mix @ 0x558a45810540] t: 0.0999773  TARGET:-23 LUFS    M: -30.0 S:-120.7     I: -70.0 LUFS       LRA:   0.0 LU
[ebur128@stemme @ 0x558a4574d980] Summary:

  Integrated loudness:
    I:         -18.7 LUFS
"""


def test_parse_framelog_keeps_order_per_meter():
    frames = ab.parse_framelog(FRAMELOG)
    assert frames["stemme"] == [-120.7, -18.7, -math.inf]
    assert frames["melodi"] == [-120.7, -22.0]
    assert frames["mix"] == [-30.0]


def test_parse_framelog_of_nothing_is_empty():
    assert ab.parse_framelog("") == {}
