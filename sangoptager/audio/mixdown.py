"""Mix af mikrofon- og melodispor til én MP3 (320 kbps) med ffmpeg.

Balancen (0..1) styrer forholdet mellem stemme og melodi med equal-power-
kurver, så samlet lydstyrke føles konstant når man skruer:
    0.0 = kun melodi, 0.5 = neutral, 1.0 = kun mikrofon.

Normalisering (EBU R128) sker i to gennemløb: først måles stemmen, melodien
og hele mixet i én ffmpeg-kørsel, derefter anvendes ét konstant gain, så
mixet rammer -16 LUFS. Forstærkningen ændres aldrig undervejs i sangen.

Med auto-balance (se autobalance.py) kommer et gennemløb før de to: det
måler sporene blok for blok og flytter balancen, så stemmen ligger et fast
stykke over melodien dér, hvor der synges. Skyderen finjusterer derfra.

Tidligere brugte andet gennemløb loudnorm med linear=true. Men loudnorm
skifter uden besked til dynamisk tilstand, når målt peak + løft ville gå over
loftet, eller når lydstyrkeområdet (LRA) er over 11 LU. Så skrues der op og
ned undervejs, og melodien dykker, når stemmen kommer ind. Det ramte netop
de stille optagelser med en spids stemme. Nu er gain'et regnet ud på
forhånd, og en peak-limiter sættes kun på, når toppene efter gain ellers ville
gå over loftet.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import threading
import wave

from ..logsetup import log
from .autobalance import apply_shift, measure_shift, parse_framelog

MP3_BITRATE = "320k"
OUT_RATE = 44100

# EBU R128: -16 LUFS passer godt til musik på almindelige afspillere
TARGET_LUFS = -16.0
# Loftet for toppe efter normalisering, samme tal som loudnorms TP=-1.5
CEILING_DB = -1.5
# Største løft af en stille optagelse. En sang på -40 LUFS (stemme langt fra
# mikrofonen, lav lydstyrke i Windows) løftes stadig helt op til -16. Er mixet
# endnu svagere, er det næsten altid en fejl (forkert kilde, slukket mikrofon),
# og så ville et større løft mest skrue støjgulv og brum op til fuld styrke.
MAX_GAIN_DB = 24.0
# ebur128 melder -70 LUFS, når intet når over den absolutte gate (tavshed, eller
# kortere end én 400 ms-måleblok). Så er der intet at normalisere efter.
SILENT_LUFS = -69.5
# Limiter uden normalisering: fanger kun summen af to kraftige spor
_RAW_LIMIT = 0.97

# CREATE_NO_WINDOW: ellers blinker en sort konsol forbi, hver gang den
# vinduesløse exe kalder ffmpeg
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_NULL_SINK = "NUL" if sys.platform == "win32" else "/dev/null"

# Stemmen er mono og lægges med fuld styrke i begge kanaler (midt i billedet)
_VOICE_TO_STEREO = "pan=stereo|c0=c0|c1=c0"


class MixdownError(RuntimeError):
    """Fejl der skal vises for brugeren (ffmpeg mangler/fejlede)."""


class MixdownCancelled(MixdownError):
    """Mixet blev afbrudt via cancel-eventet; der er ingen outputfil."""


def find_ffmpeg() -> str:
    """Find ffmpeg: bundlet (PyInstaller), resources/-mappen, eller på PATH."""
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

    bundle_dir = getattr(sys, "_MEIPASS", None)
    candidates = []
    if bundle_dir:
        candidates.append(os.path.join(bundle_dir, exe))
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    candidates.append(os.path.join(here, exe))
    candidates.append(
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                     "resources", exe)
    )
    for cand in candidates:
        if os.path.isfile(cand):
            return cand

    found = shutil.which("ffmpeg")
    if found:
        return found
    raise MixdownError(
        "ffmpeg blev ikke fundet. Læg ffmpeg.exe i programmappen eller installér det."
    )


def balance_gains(balance: float) -> tuple[float, float]:
    """(mic_gain, melodi_gain) ud fra balance 0..1 — equal-power."""
    b = min(1.0, max(0.0, balance))
    mic_gain = math.sin(b * math.pi / 2)
    loop_gain = math.cos(b * math.pi / 2)
    # Normalisér så neutral (0.5) giver gain 1.0 på begge spor
    scale = 1.0 / math.sin(math.pi / 4)
    return mic_gain * scale, loop_gain * scale


# ── Kanalformat ─────────────────────────────────────────────────────────────
#
# Formatet sættes eksplicit for hvert spor, før amix ser det. Ellers forhandler
# ffmpeg selv et fælles format, og så bestemte mikrofonen MP3'ens format: en
# mono-mikrofon gav en mono-MP3 med stemmen 3 dB lavere end med en
# stereo-mikrofon. pan og aresample forskyder ikke i tid.

def _wav_channels(path: str) -> int | None:
    """Antal kanaler i en WAV-fil, eller None hvis headeren ikke kan læses."""
    try:
        with wave.open(path, "rb") as wf:
            return wf.getnchannels()
    except (wave.Error, EOFError, OSError):
        return None


def _conform_voice(channels: int | None) -> str:
    """Mikrofon → mono 44,1 kHz. Kanalerne midles (ikke summeres), så en
    stereo-mikrofon med ens kanaler giver præcis samme stemme som før."""
    if channels == 1:
        return f"aresample={OUT_RATE}"
    if channels and channels > 1:
        coeffs = "+".join(f"{1 / channels:.6g}*c{i}" for i in range(channels))
        return f"pan=mono|c0={coeffs},aresample={OUT_RATE}"
    # Ukendt antal kanaler: lad ffmpeg nedmixe med sin standardmatrix
    return f"aformat=channel_layouts=mono,aresample={OUT_RATE}"


def _conform_melody(channels: int | None) -> str:
    """Melodi → stereo 44,1 kHz. Surround fra loopback (5.1/7.1) foldes ned
    med faste koefficienter, så centerkanalen (ofte sangen) ikke forsvinder."""
    if channels == 1:
        return f"aresample={OUT_RATE},pan=stereo|c0=c0|c1=c0"
    if channels == 2:
        return f"pan=stereo|c0=c0|c1=c1,aresample={OUT_RATE}"
    if channels == 6:      # FL FR FC LFE BL BR
        return ("pan=stereo|c0=c0+0.707*c2+0.707*c4|c1=c1+0.707*c2+0.707*c5,"
                f"aresample={OUT_RATE}")
    if channels == 8:      # FL FR FC LFE BL BR SL SR
        return ("pan=stereo|c0=c0+0.707*c2+0.707*c4+0.707*c6|"
                f"c1=c1+0.707*c2+0.707*c5+0.707*c7,aresample={OUT_RATE}")
    return f"aformat=channel_layouts=stereo,aresample={OUT_RATE}"


# ── Filterkæden ─────────────────────────────────────────────────────────────

# ebur128-instanserne navngives, så deres opsummering i stderr kan kendes fra
# hinanden uanset rækkefølgen i grafen
_METER = "ebur128@{name}=framelog=quiet"
_MIX_METER = "ebur128@mix=peak=true:framelog=quiet"
# Auto-balancens måler: én linje pr. 100 ms-blok (kræver -loglevel verbose)
_FRAME_METER = "ebur128@{name}=framelog=verbose"


def _limiter(limit: float) -> str:
    """alimiter uden efterforstærkning og uden forsinkelse.

    level=0: standarden (level=1) skalerer bagefter op, så loftet bliver 0 dBFS,
    dvs. alt blev løftet med 1/limit, også når intet blev begrænset.
    latency=1: kompenserer lookahead'en, ellers kommer outputtet 5 ms for sent.
    """
    return f"alimiter=limit={limit:.6f}:level=0:latency=1"


def _finisher(normalize: bool, gain_db: float, limiter: bool) -> str | None:
    if not normalize:
        return _limiter(_RAW_LIMIT)
    parts = []
    if gain_db != 0.0:
        parts.append(f"volume={gain_db:.4f}dB")
    if limiter:
        parts.append(_limiter(10 ** (CEILING_DB / 20)))
    return ",".join(parts) or None


def _premix(mic_gain: float, loop_gain: float, two_inputs: bool,
            mic_channels: int | None, loop_channels: int | None,
            single: str, meters: bool) -> str:
    """Graf fra input til summen (uden afsluttende gain/limiter).

    Med meters=True måles stemme og melodi hver for sig (efter balance-gain,
    som de lægges i mixet) og mixet selv, i samme ffmpeg-kørsel.
    """
    if not two_inputs:
        if single == "mic":
            chain = f"[0:a]{_conform_voice(mic_channels)},{_VOICE_TO_STEREO}"
        else:
            chain = f"[0:a]{_conform_melody(loop_channels)}"
        return chain + (f",{_MIX_METER}" if meters else "")

    voc = (f"[0:a]{_conform_voice(mic_channels)},volume={mic_gain:.4f},"
           f"{_VOICE_TO_STEREO}")
    mel = f"[1:a]{_conform_melody(loop_channels)},volume={loop_gain:.4f}"
    mix = "[voc][mel]amix=inputs=2:duration=longest:normalize=0"
    if not meters:
        return f"{voc}[voc];{mel}[mel];{mix}"
    return (f"{voc},asplit[voc][vm];"
            f"[vm]{_METER.format(name='stemme')},anullsink;"
            f"{mel},asplit[mel][mm];"
            f"[mm]{_METER.format(name='melodi')},anullsink;"
            f"{mix},{_MIX_METER}")


def build_filter(mic_gain: float, loop_gain: float, normalize: bool,
                 two_inputs: bool = True, *,
                 mic_channels: int | None = None,
                 loop_channels: int | None = None,
                 single: str = "mic",
                 gain_db: float = 0.0,
                 limiter: bool = False,
                 meters: bool = False) -> str:
    """ffmpeg-filterkæden: kanalformat, balance, sum og afsluttende gain/limiter.

    Sporene lægges oven på hinanden præcis som optaget — der forskydes ALDRIG
    i tid. Det er ikke nødvendigt: begge WAV-filer starter i samme øjeblik,
    der blev trykket Optag, fordi optagelsen selv fylder stilhed i, mens
    WASAPI-loopbacken endnu ikke leverer data (se _WavWriter.begin).

    Tidligere forsøg på at kompensere i mixet gjorde det kun værre — først
    med ADC-tidsstempler uden fælles nulpunkt (v1.3.0-v1.6.0), siden ud fra
    sporlængder (v1.9.0) og målt startforskydning (v1.10.0). Problemet hørte
    hjemme i optagelsen, ikke i mixet.

    normalize=True: gain_db (allerede målt) lægges på som ét konstant gain,
    og limiteren kun hvis limiter=True. normalize=False: kun en limiter ved
    0.97, som ikke rører niveauet under loftet. single ("mic"/"loop") siger,
    hvilket spor der er tale om, når two_inputs=False. Ukendt kanalantal (None)
    overlader nedmixningen til ffmpeg.
    """
    graph = _premix(mic_gain, loop_gain, two_inputs, mic_channels,
                    loop_channels, single, meters)
    finisher = _finisher(normalize, gain_db, limiter)
    return f"{graph},{finisher}" if finisher else graph


def _auto_filter(mic_channels: int | None, loop_channels: int | None) -> str:
    """Auto-balancens forgennemløb: hvert spor måles uden balance-gain, i
    samme kanalformat som i mixet. amix med duration=longest sørger for, at
    begge spor læses helt igennem, også når det ene er kortest."""
    return (f"[0:a]{_conform_voice(mic_channels)},{_VOICE_TO_STEREO},"
            f"{_FRAME_METER.format(name='stemme')}[v];"
            f"[1:a]{_conform_melody(loop_channels)},"
            f"{_FRAME_METER.format(name='melodi')}[m];"
            "[v][m]amix=inputs=2:duration=longest:normalize=0")


# ── ffmpeg-kørsel ───────────────────────────────────────────────────────────

def _run_ffmpeg(ffmpeg: str, inputs: list[str], filt: str, loglevel: str,
                tail: list[str], cancel: threading.Event | None = None
                ) -> subprocess.CompletedProcess:
    """Kør ffmpeg med de givne input, filterkæde og output-argumenter.

    Kan afbrydes via cancel: processen slås ihjel med det samme, og der kastes
    MixdownCancelled. stderr læses i en tråd, så en fuld pipe aldrig kan
    blokere ffmpeg, mens der ventes.
    """
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostdin", "-nostats",
           "-loglevel", loglevel]
    for path in inputs:
        cmd += ["-i", path]
    cmd += ["-filter_complex", filt, *tail]
    if cancel is not None and cancel.is_set():
        raise MixdownCancelled("Gemningen blev annulleret.")

    # stdin=DEVNULL: den vinduesløse exe har intet gyldigt stdin at arve
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW)
    chunks: list[bytes] = []
    reader = threading.Thread(target=lambda: chunks.append(proc.stderr.read()),
                              daemon=True)
    reader.start()
    while True:
        try:
            proc.wait(timeout=0.05)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                reader.join(timeout=2)
                raise MixdownCancelled("Gemningen blev annulleret.") from None
    reader.join()
    # ffmpeg skriver UTF-8 (også stier med æøå); errors="replace", så en
    # mærkelig byte aldrig kan skjule selve fejlbeskeden
    stderr = b"".join(chunks).decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(cmd, proc.returncode, "", stderr)


def _describe_code(code: int) -> str:
    """Returkoden som tekst. På Windows er et crash en NTSTATUS-kode, som kun
    giver mening i hex (fx 0xC0000005 = adgangsfejl)."""
    if code < 0 or code > 255:
        return f"returkode {code} / 0x{code & 0xFFFFFFFF:08X}"
    return f"returkode {code}"


def _ffmpeg_failed(proc: subprocess.CompletedProcess, what: str) -> MixdownError:
    """Log hele fejlen og byg beskeden til brugeren. Tidligere kom der kun
    'ffmpeg fejlede:' og intet andet, uden returkode."""
    code = _describe_code(proc.returncode)
    err = proc.stderr.strip()
    cmd = subprocess.list2cmdline(proc.args)
    if not err:
        log.error("ffmpeg fejlede under %s (%s) og skrev ingen fejlbesked. "
                  "Kommando: %s", what, code, cmd)
        return MixdownError(
            f"ffmpeg fejlede ({code}) og skrev ingen fejlbesked. "
            "Detaljer er gemt i app.log.")
    log.error("ffmpeg fejlede under %s (%s). Kommando: %s\n"
              "Hele fejlbeskeden fra ffmpeg:\n%s", what, code, cmd, err)
    return MixdownError(f"ffmpeg fejlede ({code}):\n{err[-500:]}")


# ── Måling ──────────────────────────────────────────────────────────────────

_SUMMARY = re.compile(r"^\[ebur128@(\w+) @ [^\]]*\] Summary:(.*?)(?=^\[|\Z)",
                      re.MULTILINE | re.DOTALL)
_NUM = r"(-?inf|-?\d+(?:\.\d+)?)"


def _parse_meters(stderr: str) -> dict[str, dict[str, float]]:
    """ebur128-opsummeringerne fra stderr: {navn: {"I", "LRA", "TP"}}.

    Opsummeringen har kun én decimal. Det er nok: loudnorm og ebur128 er
    alligevel kun enige om lydstyrken inden for et par hundrededele.
    """
    meters: dict[str, dict[str, float]] = {}
    for m in _SUMMARY.finditer(stderr):
        body = m.group(2)
        vals: dict[str, float] = {}
        for key, pattern in (("I", rf"\bI:\s*{_NUM} LUFS"),
                             ("LRA", rf"\bLRA:\s*{_NUM} LU\b"),
                             ("TP", rf"True peak:\s*Peak:\s*{_NUM} dBFS")):
            found = re.search(pattern, body)
            if found:
                vals[key] = float(found.group(1))
        if "I" in vals:
            meters[m.group(1)] = vals
    return meters


def _fill_measured(info: dict, meters: dict[str, dict[str, float]],
                   two_inputs: bool, single: str) -> bool:
    """Læg målingerne i info. False hvis mixet ikke blev målt."""
    mix = meters.get("mix")
    if mix is None:
        return False
    if two_inputs:
        if "stemme" in meters and "melodi" in meters:
            info["voice_lufs"] = meters["stemme"]["I"]
            info["melody_lufs"] = meters["melodi"]["I"]
            info["voice_minus_melody_lu"] = info["voice_lufs"] - info["melody_lufs"]
    else:
        # Ét spor: sporet ER mixet
        info["voice_lufs" if single == "mic" else "melody_lufs"] = mix["I"]
    info["mix_lufs"] = mix["I"]
    info["mix_lra_lu"] = mix.get("LRA", 0.0)
    info["mix_peak_db"] = mix.get("TP", -math.inf)
    return True


def _log_measurement(info: dict) -> None:
    parts = []
    if "voice_lufs" in info:
        parts.append(f"stemme {info['voice_lufs']:.1f} LUFS")
    if "melody_lufs" in info:
        parts.append(f"melodi {info['melody_lufs']:.1f} LUFS")
    tracks = ", ".join(parts)
    if "voice_minus_melody_lu" in info:
        tracks += f" (forskel {info['voice_minus_melody_lu']:+.1f})"
    line = (f"Måling: {tracks + ', ' if tracks else ''}"
            f"mix {info['mix_lufs']:.1f} LUFS, "
            f"peak {info['mix_peak_db']:.1f} dB → gain {info['gain_db']:+.1f} dB")
    if info["limiter"] and info.get("normalized"):
        line += ", limiter på"
    if not info.get("normalized"):
        line += " (ingen normalisering)"
    log.info(line)


# ── Mixdown ─────────────────────────────────────────────────────────────────

def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def mixdown(
    mic_wav: str | None,
    loop_wav: str | None,
    out_mp3: str,
    balance: float = 0.5,
    normalize: bool = True,
    measured: dict | None = None,
    cancel: threading.Event | None = None,
    auto: bool = False,
) -> str:
    """Mix (eller konvertér et enkelt spor) til MP3. Returnerer stien.

    normalize=True: gennemløb 1 måler stemme, melodi og mix (EBU R128),
    gennemløb 2 lægger ét konstant gain på, så mixet rammer -16 LUFS. Er mixet
    for stille til at måle, gemmes det uden gain; løftet er højst MAX_GAIN_DB.
    Limiteren (loft -1,5 dBFS) kommer kun på, hvis toppene ellers ville gå
    over loftet.

    Output er altid stereo 44,1 kHz. Sporene tidsforskydes ikke: de er
    allerede synkrone fra optagelsen.

    auto=True: balancen flyttes, så stemmen ligger autobalance.TARGET_LU
    over melodien i de sungne afsnit, og balance er så finjustering omkring
    det (0,5 = præcis det, auto fandt). Kun med begge spor, og ikke når
    balancen står helt ude (0 eller 1). Kan auto ikke måle noget brugbart,
    bruges balance uændret. Virker også uden normalisering.

    measured: gives en dict, fyldes den med måletallene (voice_lufs,
    melody_lufs, voice_minus_melody_lu, mix_lufs, mix_lra_lu, mix_peak_db,
    gain_db, gain_capped, limiter, normalized). Et spor, der ikke er med, får
    ingen nøgle, og blev intet målt (normalize=False, eller målingen fejlede),
    er kun gain_db, gain_capped, limiter og normalized med. Altid med er auto
    (bad man om det) og balance (den balance, der faktisk blev mixet med).
    Kørte auto-målingen, er auto_shift_db (None = ingen ændring),
    auto_voice_over_melody_lu og auto_sung_s også med.

    cancel: sættes eventet, mens ffmpeg kører, afbrydes processen, en halv
    outputfil slettes, og der kastes MixdownCancelled.

    WAV-filerne røres ikke — kald selv cleanup bagefter, når MP3'en er
    verificeret.
    """
    return _mixdown(mic_wav, loop_wav, out_mp3, balance, normalize,
                    measured, cancel, auto=auto)


def _mixdown(mic_wav, loop_wav, out_path, balance=0.5, normalize=True,
             measured=None, cancel=None, codec_args=None, auto=False) -> str:
    """mixdown med valgfrit codec. Testene skriver PCM i stedet for MP3, så
    resultatet kan sammenlignes sample for sample."""
    inputs = [p for p in (mic_wav, loop_wav) if p and os.path.isfile(p)]
    if not inputs:
        raise MixdownError("Ingen lydspor at gemme — optagelsen er tom.")
    # Outputtet må aldrig være et af de rå spor: ffmpeg nægter, og oprydningen
    # efter en fejl ville så slette selve optagelsen
    if any(os.path.abspath(out_path) == os.path.abspath(p) for p in inputs):
        raise MixdownError("Outputfilen må ikke være et af lydsporene.")

    ffmpeg = find_ffmpeg()
    two_inputs = len(inputs) == 2
    single = "mic" if inputs[0] == mic_wav else "loop"
    layout = dict(
        mic_channels=_wav_channels(mic_wav) if mic_wav in inputs else None,
        loop_channels=_wav_channels(loop_wav) if loop_wav in inputs else None,
        single=single,
    )
    info: dict = {"gain_db": 0.0, "gain_capped": False,
                  "limiter": not normalize, "normalized": False,
                  "auto": auto, "balance": balance}

    if auto and two_inputs and 0.0 < balance < 1.0:
        balance = _auto_balance(ffmpeg, inputs, layout, balance, info, cancel)
        info["balance"] = balance
    mic_gain, loop_gain = balance_gains(balance)

    # Uden normalisering måles der ikke: ebur128 på tre strømme koster ca. 1 s
    # på en 4-minutters sang, og så ville et gem blive langsommere end før
    if normalize:
        _measure_and_decide(ffmpeg, inputs, mic_gain, loop_gain, two_inputs,
                            layout, info, cancel)
    filt = build_filter(mic_gain, loop_gain, normalize, two_inputs, **layout,
                        gain_db=info["gain_db"], limiter=info["limiter"])

    codec = codec_args or ["-codec:a", "libmp3lame", "-b:a", MP3_BITRATE]
    try:
        proc = _run_ffmpeg(ffmpeg, inputs, filt, "error",
                           ["-ar", str(OUT_RATE), *codec, out_path], cancel)
    except MixdownCancelled:
        _remove(out_path)
        log.info("Mixdown annulleret; halv outputfil slettet")
        raise
    except OSError as exc:
        raise MixdownError(f"Kunne ikke starte ffmpeg: {exc}") from exc

    if proc.returncode != 0:
        _remove(out_path)
        raise _ffmpeg_failed(proc, "mixdown")
    if measured is not None:
        measured.update(info)
    if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        raise MixdownError("MP3-filen blev ikke skrevet korrekt.")
    return out_path


def _auto_balance(ffmpeg, inputs, layout, balance, info, cancel) -> float:
    """Forgennemløbet for auto-balance. Returnerer balancen, der skal mixes
    med. Fejler målingen, er det brugerens egen balance: en sang uden auto
    er bedre end ingen sang."""
    info["auto_shift_db"] = None
    info["auto_voice_over_melody_lu"] = None
    info["auto_sung_s"] = 0.0
    filt = _auto_filter(layout["mic_channels"], layout["loop_channels"])
    try:
        proc = _run_ffmpeg(ffmpeg, inputs, filt, "verbose",
                           ["-f", "null", _NULL_SINK], cancel)
    except OSError as exc:
        log.warning("Auto-balance kunne ikke starte ffmpeg (%s); balancen "
                    "%.2f bruges uændret", exc, balance)
        return balance
    if proc.returncode != 0:
        # -loglevel verbose skriver meget; fejlen står til sidst
        log.warning("Auto-balance-målingen fejlede (%s); balancen %.2f bruges "
                    "uændret. ffmpeg skrev til sidst:\n%s",
                    _describe_code(proc.returncode), balance,
                    proc.stderr.strip()[-2000:] or "(ingen fejlbesked)")
        return balance

    frames = parse_framelog(proc.stderr)
    result = measure_shift(frames.get("stemme", []), frames.get("melodi", []))
    info["auto_shift_db"] = result.shift_db
    info["auto_voice_over_melody_lu"] = result.voice_over_melody_lu
    info["auto_sung_s"] = round(result.sung_s, 1)
    if result.shift_db is None:
        log.info("Auto-balance springes over: %s. Balancen %.2f bruges "
                 "uændret", result.reason, balance)
        return balance

    new_balance = apply_shift(balance, result.shift_db)
    log.info("Auto-balance: stemmen %+.1f LU over melodien i %.0f s sang → "
             "flyttes %+.1f dB%s, balance %.2f → %.2f",
             result.voice_over_melody_lu, result.sung_s, result.shift_db,
             " (begrænset)" if result.capped else "", balance, new_balance)
    return new_balance


def _measure_and_decide(ffmpeg, inputs, mic_gain, loop_gain, two_inputs,
                        layout, info, cancel) -> None:
    """Gennemløb 1: mål og bestem gain og limiter. Fejler målingen, gemmes
    der alligevel, bare uden normalisering: en sang uden gain er bedre end
    ingen sang."""
    filt = build_filter(mic_gain, loop_gain, True, two_inputs, **layout,
                        meters=True)
    # Uden måling vides det ikke, hvor høje toppene er. To kraftige spor lagt
    # sammen går let over fuld styrke, så limiteren sættes på for en sikkerheds
    # skyld. Den fjernes igen nedenfor, når der er et måleresultat at gå efter.
    info["limiter"] = True
    try:
        proc = _run_ffmpeg(ffmpeg, inputs, filt, "info",
                           ["-f", "null", _NULL_SINK], cancel)
    except OSError as exc:
        log.warning("Lydstyrkemåling kunne ikke starte ffmpeg (%s); "
                    "gemmes uden normalisering", exc)
        return
    if proc.returncode != 0:
        log.warning("Lydstyrkemåling fejlede (%s); gemmes uden normalisering. "
                    "ffmpeg skrev:\n%s", _describe_code(proc.returncode),
                    proc.stderr.strip() or "(ingen fejlbesked)")
        return
    if not _fill_measured(info, _parse_meters(proc.stderr), two_inputs,
                          layout["single"]):
        log.warning("Lydstyrkemåling gav intet resultat; gemmes uden "
                    "normalisering. ffmpeg skrev:\n%s", proc.stderr.strip())
        return
    info["limiter"] = False

    mix_i = info["mix_lufs"]
    if mix_i <= SILENT_LUFS:
        _log_measurement(info)
        log.warning("Mixet er for stille til at måle (%.1f LUFS); gemmes "
                    "uden normalisering (gain 0 dB)", mix_i)
        return

    gain = TARGET_LUFS - mix_i
    if gain > MAX_GAIN_DB:
        log.warning("Løftet begrænses til loftet på %+.1f dB (ville have "
                    "været %+.1f dB): optagelsen er usædvanligt stille",
                    MAX_GAIN_DB, gain)
        gain = MAX_GAIN_DB
        info["gain_capped"] = True
    info["gain_db"] = gain
    info["normalized"] = True
    # Peak målt som true peak (som loudnorm), så MP3'ens rekonstruerede
    # toppe også holdes under loftet
    info["limiter"] = info["mix_peak_db"] + gain > CEILING_DB
    _log_measurement(info)
