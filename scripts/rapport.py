"""Fra rapport til rettelse: mål på en rapport om en dårlig optagelse.

    python scripts/rapport.py se  <rapportmappe> [--json]
    python scripts/rapport.py ret <rapportmappe> --ud sang.mp3
                              [--balance 0..1] [--flyt-melodi MS]

"se" siger, om rapporten er nået helt frem, hvad der blev klaget over, hvad der
kan måles, og hvad der bør gøres. "ret" mixer sangen igen fra de rå spor med de
gamle tags. Værktøjet er ikke med i appen og kræver ffmpeg og numpy.

Rapporten rummer en privat optagelse. Hverken den, sangtitlen eller den rettede
sang må lægges i repoet, i en PR eller i et issue: alt det er offentligt.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sangoptager.audio.autobalance import apply_shift  # noqa: E402
from sangoptager.audio.capture import SILENCE_PEAK, _Meter  # noqa: E402
from sangoptager.audio.mixdown import find_ffmpeg, mixdown  # noqa: E402

BLOCK = 1024            # samme bufferstørrelse som i optagelsen
STEP_DB = 3.0           # et skridt op eller ned, man tydeligt kan høre
WINDOW_S, MAX_LAG_S, SYNC_RATE = 8, 3, 8000
SURE = 1.4              # så meget højere end alt andet skal toppen være
# Med G-Track Pro ligger melodien altid 40-50 ms for tidligt: den optages, før
# den når ud i hovedtelefonerne, og der synges efter det, der høres
USUAL_LAG_MS, LAG_SLACK_MS = -47, 40


def pcm(path: str, channels: int, rate: int) -> np.ndarray:
    raw = subprocess.run(
        [find_ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-f", "s16le",
         "-ac", str(channels), "-ar", str(rate), "-"],
        capture_output=True, check=True).stdout
    return np.frombuffer(raw, "<i2").reshape(-1, channels)


def find_track(folder: str, stem: str) -> str | None:
    for ending in (".flac", ".wav"):
        path = os.path.join(folder, stem + ending)
        if os.path.isfile(path):
            return path
    return None


def load(folder: str, name: str) -> dict:
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def not_arrived(folder: str, data: dict) -> list[str]:
    """Filer, der mangler eller ikke har fuld størrelse endnu."""
    if not data:
        return ["rapport.json"]
    return [name for name, size in data.get("filer", {}).items()
            if not os.path.isfile(os.path.join(folder, name))
            or os.path.getsize(os.path.join(folder, name)) != size]


def measure(path: str, flat_tops: bool) -> dict:
    channels, rate = 2, 48000
    samples = pcm(path, channels, rate)
    meter, spots, before = _Meter(channels, rate, flat_tops=flat_tops), [], 0
    for i in range(0, len(samples), BLOCK):
        meter.write(samples[i: i + BLOCK].tobytes())
        if meter.clipped_spots > before:
            before = meter.clipped_spots
            spots.append(i // rate)
    # Ren digital stilhed midt i sporet er udfyldte huller
    quiet = np.abs(samples).max(axis=1) == 0
    edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet, [0]))))
    holes = [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])
             if b - a >= rate // 2 and a > 0 and b < len(samples)]
    return dict(sekunder=round(len(samples) / rate, 2),
                top=round(meter.max_peak, 3), kraftigst=round(meter.max_level, 4),
                klippet=spots, huller=[(round(a / rate, 1), round((b - a) / rate, 1))
                                       for a, b in holes])


def melody_lag(mic: str, melody: str) -> int | None:
    """Hvor mange ms ligger melodien efter stemmen? None er "ved ikke".

    Måles på den smule musik fra hovedtelefonerne, som mikrofonen fanger sammen
    med stemmen. Den er så svag, at et enkelt stykke ikke kan bruges, så
    korrelationen fra hele sangen lægges sammen, før toppen findes. Prøvet på
    ni rigtige sange, også med melodien flyttet 400 ms: fem svar, alle rigtige,
    og fire "ved ikke". En median af korte stykker fandt ingen af dem."""
    a = pcm(mic, 1, SYNC_RATE)[:, 0].astype(float)
    b = pcm(melody, 1, SYNC_RATE)[:, 0].astype(float)
    n, reach = WINDOW_S * SYNC_RATE, MAX_LAG_S * SYNC_RATE
    window, total = np.hanning(n), np.zeros(2 * reach + 1)
    freq = np.fft.rfftfreq(2 * n, 1 / SYNC_RATE)
    band = (freq > 100) & (freq < 3900)
    for at in range(0, min(len(a), len(b)) - n, n // 2):
        x, y = a[at: at + n] * window, b[at: at + n] * window
        if np.abs(y).max() < 100:
            continue
        spec = np.fft.rfft(y, 2 * n) * np.conj(np.fft.rfft(x, 2 * n)) * band
        r = np.fft.irfft(spec / (np.abs(spec) + 1e-3), 2 * n)
        total += np.concatenate((r[-reach:], r[: reach + 1]))
    size = np.abs(total)
    top = int(size.argmax())
    rest = size.copy()
    rest[max(0, top - 80): top + 81] = 0
    if size[top] == 0 or size[top] < SURE * rest.max():
        return None
    return round((top - reach) * 1000 / SYNC_RATE)


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def look(folder: str) -> dict:
    data, info = load(folder, "rapport.json"), load(folder, "info.json")
    mic, melody = find_track(folder, "mic"), find_track(folder, "melodi")
    reasons = data.get("grunde", [])
    out = dict(rapport=data, mangler=not_arrived(folder, data), raad=[])
    say = out["raad"].append
    # Det, der blev mixet med. info["balance"] er kun skyderen, og med Auto er
    # den en finjustering: et råd ud fra den kunne skrue den gale vej
    balance = float((info.get("maaling") or {}).get(
        "balance", info.get("balance", 0.5)))
    if mic:
        out["stemme"] = m = measure(mic, True)
        if len(m["klippet"]) >= 3:
            say(f"Mikrofonen skar stemmen af {len(m['klippet'])} steder, første "
                f"gang ved {', '.join(clock(s) for s in m['klippet'][:6])}. Det "
                "kan ikke rettes i mixet: stem mikrofonen (MIC-knappen ned).")
        if m["kraftigst"] < SILENCE_PEAK:
            say("Stemmen er næsten stille hele vejen. Forkert eller slukket "
                "mikrofon?")
    if melody:
        out["melodi"] = m = measure(melody, False)
        if m["kraftigst"] < SILENCE_PEAK:
            say("Melodien er næsten stille. Blev den afspillet på en anden "
                "enhed end den, der optages?")
        for at, length in m["huller"][:3]:
            say(f"Melodien tav {length} s ved {clock(at)}.")
    if mic and melody:
        out["melodi_efter_stemme_ms"] = lag = melody_lag(mic, melody)
        asked = "Stemme og melodi følges ikke ad" in reasons
        odd = lag is not None and abs(lag - USUAL_LAG_MS) > LAG_SLACK_MS
        if odd or (asked and lag):
            say(f"Melodien ligger {abs(lag)} ms {'efter' if lag > 0 else 'før'} "
                f"stemmen{'' if odd else ' (det plejer den)'}. Ret med "
                f"--flyt-melodi {-lag}.")
        elif asked and lag is None:
            say("Forskydningen kan ikke måles her. Lyt, og prøv --flyt-melodi.")
    if info.get("overflows"):
        say(f"Lydkortet tabte data {info['overflows']} gange.")
    for reason, step in (("Stemmen er for lav", STEP_DB),
                         ("Melodien er for lav", -STEP_DB)):
        if reason in reasons:
            say(f"{reason}: ret med --balance "
                f"{apply_shift(balance, step):.2f} (var {balance:.2f}).")
    if not out["raad"]:
        say("Målingerne viser ingen fejl. Lyt til sporene, og se i app.log.")
    return out


def fix(folder: str, out: str, balance: float | None, move_ms: int) -> dict:
    info, measured = load(folder, "info.json"), {}
    mic, melody = find_track(folder, "mic"), find_track(folder, "melodi")
    old = next((os.path.join(folder, n) for n in sorted(os.listdir(folder))
                if n.endswith(".mp3")), None)
    with tempfile.TemporaryDirectory() as tmp:
        if melody and move_ms:
            moved = os.path.join(tmp, "melodi.wav")
            change = (f"adelay={move_ms}:all=1" if move_ms > 0 else
                      f"atrim=start={-move_ms / 1000},asetpts=PTS-STARTPTS")
            subprocess.run([find_ffmpeg(), "-v", "error", "-nostdin", "-i",
                            melody, "-af", change, moved], check=True)
            melody = moved
        new = os.path.join(tmp, "sang.mp3")
        # En valgt balance er et facit, og så må Auto ikke lægge sit oveni.
        # Uden er det samme mix som sidst
        mixdown(mic, melody, new,
                info.get("balance", 0.5) if balance is None else balance,
                info.get("normalize", True), measured=measured,
                auto=balance is None and info.get("auto", False))
        if old:
            from mutagen.id3 import ID3
            ID3(old).save(new)
        shutil.move(new, out)
    return measured


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    todo = parser.add_subparsers(dest="todo", required=True)
    see = todo.add_parser("se")
    see.add_argument("mappe")
    see.add_argument("--json", action="store_true")
    mend = todo.add_parser("ret")
    mend.add_argument("mappe")
    mend.add_argument("--ud", required=True)
    mend.add_argument("--balance", type=float)
    mend.add_argument("--flyt-melodi", type=int, default=0)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if args.todo == "ret":
        done = fix(args.mappe, args.ud, args.balance, args.flyt_melodi)
        print(f"{args.ud}: stemmen {done.get('voice_minus_melody_lu', 0):+.1f} LU "
              f"over melodien, balance {done.get('balance', 0):.2f}")
        return 0
    found = look(args.mappe)
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return 0
    data = found["rapport"]
    print(f"{data.get('sang', '?')}, optaget {data.get('optaget', '?')}, "
          f"version {data.get('version', '?')}")
    print("Klagen: " + (", ".join(data.get("grunde", [])) or "intet valgt")
          + (f". \"{data['kommentar']}\"" if data.get("kommentar") else ""))
    if found["mangler"]:
        print("Ikke nået frem endnu: " + ", ".join(found["mangler"]))
    for line in found["raad"]:
        print("- " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
