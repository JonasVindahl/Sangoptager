"""Optagelse af mikrofon + systemlyd (WASAPI loopback) til to separate WAV-filer.

To backends:
  - Windows: PyAudioWPatch — mikrofon og WASAPI-loopback (det PC'en afspiller).
  - Andre platforme (udvikling): sounddevice — kun mikrofon; loopback-sporet
    udelades, og mixdown håndterer så et enkelt spor.

Sporene optages separat og mixes først ved "Gem" (se mixdown.py), så der er
ingen realtidsmixing eller clock-drift-håndtering her.
"""

from __future__ import annotations

import array
import collections
import math
import os
import sys
import threading
import time
import wave
from typing import NamedTuple

from ..logsetup import log

IS_WINDOWS = sys.platform == "win32"

MIC_FILENAME = "mic.wav"
LOOP_FILENAME = "melodi.wav"

_FRAMES_PER_BUFFER = 1024
# Glidende udjævning af niveaumetrene, så de ikke flimrer
_METER_DECAY = 0.6
# Under denne peak-RMS regnes et helt spor for (nær-)stille — ca. -34 dB.
# En glemt mikrofon eller en melodi der aldrig blev afspillet lander her.
SILENCE_PEAK = 0.02
# 16-bit topper ved ±32767 (og -32768). Rammer en sample loftet, er signalet
# klippet — dét, og ikke et højt RMS, er hvad der lyder forvrænget.
_FULL_SCALE = 32768.0
CLIP_LEVEL = 32767 / _FULL_SCALE
# Hvor længe "klipper lige nu" bliver hængende. En buffer er 23 ms, men UI'et
# kigger kun hver 80 ms — uden et hold ville de fleste klip aldrig blive vist.
CLIP_HOLD_S = 1.5
# Under denne RMS regnes en enkelt buffer for stille i hale-stilheds-målingen
# (ca. -40 dB — lavere end SILENCE_PEAK, så musikkens svage passager ikke
# tæller med som "melodien er væk")
TAIL_SILENCE_RMS = 0.01
# Mindste hul der fyldes med stilhed. Konservativt med vilje: leveres buffere
# i et lille bundt efter en planlægnings-forsinkelse, ser den første ud som om
# der mangler tid. Ægte huller (pause i videoen, buffering, reklame) er typisk
# over et sekund. At misse en forskydning på under et halvt sekund er langt at
# foretrække frem for at indsætte stilhed, der ikke var der.
GAP_FILL_MIN_S = 0.5
# Skårne toppe. Målt på ni rigtige sange fra G-Track Pro'en (40 minutter): den
# skærer af et sted mellem 0,93 og 1,0, og toppen bliver ikke helt flad, men
# hælder og kruser en smule. Første udgave krævede fem samples inden for 3 trin
# af hinanden og fandt derfor kun de toppe, der også ramte 32767.
#
# Nu ses der på formen: hvor mange samples i træk ligger tæt på bølgens højeste,
# og hvor brat falder den lige udenfor? En rund top falder blødt, og hvor meget
# afhænger ikke af, hvor dyb tonen er. Et stykke ud svarende til 1/2 og 1/4 af
# toppens bredde er den faldet 2 % og 4,5 % for de to former herunder. En skåret
# top falder langt mere. Den brede form er til lange toppe, der når at hælde.
#
# Af 109.600 buffere med top under 0,9, som ikke kan være skåret, tager reglen
# fejl af 7. Af 874 mellem 0,94 og 1,0 finder den 294; den gamle fandt 0. Lavere
# krav til faldet finder flere, men så stiger de falske alarmer hurtigt
FLAT_SHAPES = (     # bånd under toppen, mindste bredde, 1/afstand, mindste fald
    (0.005, 5, 2, 0.08),
    (0.02, 8, 4, 0.12),
)
# Under -20 dBFS er der for få trin i 16 bit til at kende en flad top
FLAT_MIN_PEAK = 0.1


class Levels(NamedTuple):
    """Øjebliksbillede af et spor til niveaumåleren."""

    rms: float = 0.0        # udjævnet RMS 0..1
    peak: float = 0.0       # højeste sample 0..1 siden sidste aflæsning
    clipping: bool = False  # lyden har ramt loftet inden for CLIP_HOLD_S
    # Hvor loftet ligger, 0..1. Mikrofonen skærer af ved 0,93-1,0, og er dens
    # niveau i Windows sænket, bliver toppene skruet ned bagefter
    ceiling: float = 1.0


def _measure(pcm16: bytes) -> tuple[float, float]:
    """(RMS, sample-peak) 0..1 af en buffer med 16-bit PCM.

    Begge tal skal bruges hver gang: RMS er den oplevede lydstyrke (bjælken),
    mens sample-peaken er den eneste der afslører forvrængning. En stemme har
    12-15 dB mellem de to, så et pænt RMS udelukker ikke klippede toppe.
    """
    n = len(pcm16) // 2
    if n == 0:
        return 0.0, 0.0
    samples = memoryview(pcm16)[: n * 2].cast("h")
    if hasattr(math, "sumprod"):  # Python 3.12+: C-hastighed
        acc = math.sumprod(samples, samples)
    else:
        acc = 0
        for s in samples:
            acc += s * s
    # -min fanger -32768, som abs() ikke kan repræsentere i 16-bit
    peak = max(max(samples), -min(samples))
    return math.sqrt(acc / n) / _FULL_SCALE, peak / _FULL_SCALE


def _has_flat_top(pcm16: bytes, channels: int, peak: float) -> bool:
    """Er toppene skåret af i et niveau under fuld styrke?

    Mikrofonen klipper FØR Windows' niveau, som er en digital dæmpning. Står
    niveauet på fx 70 %, er lyden lige så forvrænget, men toppene ligger på
    0,7. Og selv ved 100 % skærer mikrofonen ofte af lidt under 32767. Til og
    med v1.18.0 talte kun 32767 som klip, så det meste blev overset, og et råd
    om at skrue ned i Windows skjulte fejlen i stedet for at fjerne den.

    Kaldes for hver buffer i lyd-callbacken, så kun bufferens højeste og
    laveste punkt undersøges. Stemmen er skæv, og ofte er det kun den ene side,
    der bliver skåret.
    """
    if peak < FLAT_MIN_PEAK:
        return False
    samples = array.array("h", pcm16[: len(pcm16) // 2 * 2])
    n = len(samples)
    for extreme, sign in ((max(samples), 1), (min(samples), -1)):
        top = extreme * sign
        if top < FLAT_MIN_PEAK * _FULL_SCALE:
            continue
        first = last = samples.index(extreme)
        for band, least, part, drop in FLAT_SHAPES:
            limit = top * (1 - band)
            while (first >= channels
                   and samples[first - channels] * sign >= limit):
                first -= channels
            while (last + channels < n
                   and samples[last + channels] * sign >= limit):
                last += channels
            run = (last - first) // channels + 1
            if run < least:
                continue
            reach = run // part * channels
            foot = top * (1 - drop)
            # En kant uden for bufferen er ukendt; den anden skal så afgøre
            # det. Er begge ukendte, er det et konstant signal og ikke lyd
            edges = [samples[i] * sign <= foot
                     for i in (first - reach, last + reach) if 0 <= i < n]
            if edges and all(edges):
                return True
    return False


class _Meter:
    """Måler et spor, buffer for buffer. Skriver intet; _WavWriter bygger
    videre på den, og stemningen af mikrofonen bruger den alene."""

    def __init__(self, channels: int, rate: int, *, flat_tops: bool = False,
                 ceiling: float = 1.0):
        self._channels = channels
        self._rate = rate
        self._bytes_per_second = 2 * channels * rate
        # Kun mikrofonen tjekkes for flade toppe: kraftigt masteret musik har
        # dem med vilje
        self._flat_tops = flat_tops
        self.ceiling = ceiling
        self.level = 0.0        # udjævnet RMS
        self.max_level = 0.0    # højeste RMS i hele optagelsen (stilheds-tjek)
        self.max_peak = 0.0     # højeste sampleværdi i hele optagelsen
        self._new_peak = 0.0    # højeste sampleværdi siden sidste aflæsning
        self._clipped_bytes = 0             # bytes i buffere der ramte loftet
        self.clipped_spots = 0              # steder i sangen, man kan høre det
        self._spot_until = 0                # bytes: herfra er det et nyt sted
        self._clip_until = 0.0              # monotonic-tid hvor klip-holdet slut
        self._tail_silence_bytes = 0        # bytes siden sidste hørbare buffer
        self.bytes_received = 0             # til vagthunden i UI'et
        self.overflows = 0      # antal buffere hvor driveren meldte overflow
        self.first_ts: float | None = None  # tid for første buffer

    def mark_first_buffer(self):
        """Kaldes fra callbacken ved første buffer. Bruger altid
        time.monotonic(), som er procesbred og derfor fælles for begge spor."""
        if self.first_ts is None:
            self.first_ts = time.monotonic()

    def write(self, data: bytes):
        """Fra audio-callbacken: kun tal, ingen disk-I/O."""
        self._measure_buffer(data)

    def _measure_buffer(self, data: bytes):
        self.bytes_received += len(data)
        rms, peak = _measure(data)
        self.level = max(rms, self.level * _METER_DECAY)
        self.max_level = max(rms, self.max_level)
        self.max_peak = max(peak, self.max_peak)
        self._new_peak = max(peak, self._new_peak)

        clipped = True
        if peak >= CLIP_LEVEL:
            self.ceiling = 1.0
        elif self._flat_tops and _has_flat_top(data, self._channels, peak):
            self.ceiling = peak
        else:
            clipped = False
            if peak > self.ceiling * 1.02:
                # Lyd over loftet: der er skruet op i Windows igen
                self.ceiling = 1.0
        if clipped:
            self._clipped_bytes += len(data)
            if self.bytes_received > self._spot_until:
                # Højst ét sted i sekundet: et skåret ord rammer flere buffere
                self.clipped_spots += 1
                self._spot_until = self.bytes_received + self._bytes_per_second
            self._clip_until = time.monotonic() + CLIP_HOLD_S

        if rms >= TAIL_SILENCE_RMS:
            self._tail_silence_bytes = 0
        else:
            self._tail_silence_bytes += len(data)

    def read_levels(self) -> Levels:
        """Til niveaumåleren. Klip-flaget holder CLIP_HOLD_S, og peak er den
        højeste siden sidste kald. Ellers kunne en kort top nå at forsvinde
        mellem to opdateringer af UI'et."""
        peak, self._new_peak = self._new_peak, 0.0
        return Levels(self.level, peak, time.monotonic() < self._clip_until,
                      self.ceiling)

    @property
    def clipped_seconds(self) -> float:
        """Hvor meget af sporet lå i loftet. Tælles pr. buffer, så tallet er
        rundhåndet — ét klippet sample koster hele bufferens 23 ms."""
        return self._clipped_bytes / self._bytes_per_second

    @property
    def tail_silence_seconds(self) -> float:
        """Hvor længe har sporet været (nær-)stille op til nu?"""
        return self._tail_silence_bytes / self._bytes_per_second


class _WavWriter(_Meter):
    """WAV-skriver med writer-tråd: audio-callbacken lægger kun bytes i en kø,
    så et disk-hik aldrig kan blokere lyd-tråden (og dermed tabe samples).
    Måler desuden niveau, første-buffer-tidsstempel og overflow."""

    def __init__(self, path: str, channels: int, rate: int, *,
                 flat_tops: bool = False, ceiling: float = 1.0):
        super().__init__(channels, rate, flat_tops=flat_tops, ceiling=ceiling)
        self._path = path
        self._wf = wave.open(path, "wb")
        self._wf.setnchannels(channels)
        self._wf.setsampwidth(2)  # 16-bit
        self._wf.setframerate(rate)
        self._queue: collections.deque[bytes] = collections.deque()
        self._wakeup = threading.Event()
        self._closing = False
        self._closed = threading.Event()
        self.bytes_written = 0
        self.write_failed = False           # disk-skrivning er brudt sammen
        self._start_ts: float | None = None  # nulpunkt: da der blev trykket Optag
        self._accepted = 0                  # bytes lagt i kø (lyd + stilhed)
        self.filled_gaps = 0                # antal huller vi har fyldt ud
        self.filled_seconds = 0.0           # samlet udfyldt tid, til log
        threading.Thread(target=self._drain, daemon=True,
                         name="wav-writer").start()

    def begin(self, start_ts: float):
        """Sæt optagelsens nulpunkt — tidspunktet hvor der blev trykket Optag.

        Sporet fyldes med stilhed fra dette tidspunkt og frem til den første
        rigtige lyddata. Det er nødvendigt, fordi WASAPI-loopback ikke
        leverer noget, før der faktisk afspilles lyd: uden udfyldning ville
        melodisporets første sample være det øjeblik, musikken startede, og
        sporet ville ligge for tidligt i forhold til mikrofonen.
        """
        self._start_ts = start_ts

    def _missing_bytes(self, incoming: int) -> int:
        """Hvor mange bytes stilhed mangler, for at sporet passer med uret?

        Kaldes ved HVER buffer, ikke kun den første: WASAPI-loopback holder op
        med at levere data, hver gang der ikke afspilles lyd — også midt i en
        sang, hvis videoen sættes på pause eller hakker. Uden det her ville de
        sekunder mangle i filen, og alt derefter ligge for tidligt.

        Ingen allokering her — vi er i lyd-callbacken; nullerne skrives af
        writer-tråden.
        """
        if self._start_ts is None:
            return 0
        per_sec = self._bytes_per_second
        # Bufferen dækker selv tiden umiddelbart før callbacken
        expected = int((time.monotonic() - self._start_ts) * per_sec) - incoming
        missing = expected - self._accepted
        if missing < GAP_FILL_MIN_S * per_sec:
            return 0                          # jitter, ikke et ægte hul
        return missing - missing % (2 * self._channels)   # hele frames

    def write(self, data: bytes):
        """Fra audio-callbacken: kø + niveauer, ingen disk-I/O."""
        if not self.write_failed:
            missing = self._missing_bytes(len(data))
            if missing:
                # int i køen = stilhed; rækkefølgen i forhold til lyden
                # bevares automatisk, fordi de deler kø
                self._queue.append(missing)
                self._accepted += missing
                self.filled_gaps += 1
                self.filled_seconds += missing / self._bytes_per_second
            self._queue.append(data)
            self._accepted += len(data)
            self._wakeup.set()
        self._measure_buffer(data)

    def _drain(self):
        try:
            while True:
                self._wakeup.wait(0.2)
                self._wakeup.clear()
                while self._queue:
                    item = self._queue.popleft()
                    if isinstance(item, int):
                        self._write_silence(item)
                    else:
                        self._wf.writeframes(item)
                        self.bytes_written += len(item)
                if self._closing and not self._queue:
                    self._wf.close()
                    self._closed.set()
                    return
        except Exception as exc:
            # Disk fuld/forsvundet: smid resten væk i stedet for at æde RAM,
            # og lad UI'et melde diskfejlen via write_failed
            self.write_failed = True
            self._queue.clear()
            log.error("Skrivefejl på %s: %s", self._path, exc)
            try:
                self._wf.close()
            except Exception:
                pass
            self._closed.set()

    def _write_silence(self, remaining: int):
        """Fyld et hul med stilhed. Skrives i portioner, så en lang pause ikke
        kræver én kæmpe buffer i hukommelsen."""
        block = bytes(65536)
        while remaining > 0:
            size = min(len(block), remaining)
            self._wf.writeframes(block[:size])
            self.bytes_written += size
            remaining -= size

    @property
    def seconds_written(self) -> float:
        return self.bytes_written / self._bytes_per_second

    def close(self):
        if self._closing:
            return
        self._closing = True
        self._wakeup.set()
        self._closed.wait(timeout=15)


class GapReport:
    """Hvor mange huller blev fyldt ud i et spor, og hvor meget i alt.

    Tallene er ren diagnostik: sporet er synkront takket være udfyldningen.
    Men bliver de ved med at være store, virker stilheds-afspilningen (som
    skal holde lydenheden vågen) ikke som forventet.
    """

    def __init__(self, count: int = 0, seconds: float = 0.0):
        self.count = count
        self.seconds = seconds

    def __bool__(self) -> bool:
        return self.count > 0

    def __repr__(self) -> str:
        return f"{self.count} hul(ler), {self.seconds:.1f} sek"


class TrackStats:
    """Hvad der blev målt på ét spor gennem en optagelse."""

    def __init__(self, rms_peak: float = 0.0, true_peak: float = 0.0,
                 clipped_seconds: float = 0.0, clipped_spots: int = 0,
                 seconds: float = 0.0,
                 overflows: int = 0, tail_silence: float = 0.0,
                 gaps: GapReport | None = None, write_failed: bool = False,
                 ceiling: float = 1.0):
        # Højeste RMS — afslører et spor der stod (nær-)stille hele vejen
        self.rms_peak = rms_peak
        # Højeste sampleværdi — afslører forvrængning, som RMS ikke kan
        self.true_peak = true_peak
        self.clipped_seconds = clipped_seconds
        # Så mange steder i sangen skete det. Tallet til brugeren: klippene er
        # korte, og 24 af dem fylder tilsammen under et sekund
        self.clipped_spots = clipped_spots
        self.seconds = seconds              # sporets længde på disken
        self.overflows = overflows          # buffere driveren meldte tabt
        self.tail_silence = tail_silence    # stilhed op til stop
        # Udfyldte huller — kun til log; sporet er synkront takket være dem
        self.gaps = gaps or GapReport()
        self.write_failed = write_failed
        # Under 1: mikrofonen skærer af under fuld styrke (se Levels)
        self.ceiling = ceiling

    @classmethod
    def of(cls, writer: _WavWriter) -> TrackStats:
        return cls(
            rms_peak=writer.max_level,
            true_peak=writer.max_peak,
            clipped_seconds=writer.clipped_seconds,
            clipped_spots=writer.clipped_spots,
            seconds=writer.seconds_written,
            overflows=writer.overflows,
            tail_silence=writer.tail_silence_seconds,
            gaps=GapReport(writer.filled_gaps, writer.filled_seconds),
            write_failed=writer.write_failed,
            ceiling=writer.ceiling,
        )


class RecordingResult:
    """Stier, længde og måletal for én optagelse.

    mic/loop er None når sporet ikke findes — eller når måletallene er ukendte,
    fx en optagelse der gendannes fra disken efter et crash. Advarslerne i
    gem-dialogen springes så over frem for at gætte.
    """

    def __init__(self, mic_path: str | None, loop_path: str | None,
                 duration: float, mic: TrackStats | None = None,
                 loop: TrackStats | None = None):
        self.mic_path = mic_path
        self.loop_path = loop_path
        self.duration = duration
        self.mic = mic
        self.loop = loop

    @property
    def tracks(self) -> tuple[TrackStats, ...]:
        return tuple(t for t in (self.mic, self.loop) if t is not None)

    @property
    def overflows(self) -> int:
        return sum(t.overflows for t in self.tracks)

    @property
    def disk_failed(self) -> bool:
        """True hvis disk-skrivningen brød sammen undervejs (spor ufuldstændige)."""
        return any(t.write_failed for t in self.tracks)


class CaptureError(RuntimeError):
    """Fejl der skal vises for brugeren (manglende enhed osv.)."""


class _Backend:
    """Fælles tilstand for de to backends: writerne og aflæsningen af dem."""

    def __init__(self):
        self.has_loopback = False
        # Mikrofonens loft fra sidste stemning, så måleren under optagelsen
        # og måleren ved stemningen er enige om, hvad der passer
        self.mic_ceiling = 1.0
        self.monitor: _Meter | None = None   # kun under stemning
        self.mic_writer: _WavWriter | None = None
        self.loop_writer: _WavWriter | None = None
        self.mic_path: str | None = None
        self.loop_path: str | None = None

    @property
    def writers(self) -> list[_WavWriter]:
        return [w for w in (self.mic_writer, self.loop_writer) if w is not None]

    def read_mic_levels(self) -> Levels:
        meter = self.monitor or self.mic_writer
        return meter.read_levels() if meter else Levels()

    def read_loop_levels(self) -> Levels:
        return self.loop_writer.read_levels() if self.loop_writer else Levels()

    @property
    def mic_bytes(self) -> int:
        if self.monitor:
            return self.monitor.bytes_received
        return self.mic_writer.bytes_written if self.mic_writer else 0

    @property
    def disk_failed(self) -> bool:
        return any(w.write_failed for w in self.writers)

    def _take_stats(self) -> dict:
        """Saml måletallene fra stop() og slip writerne."""
        stats = dict(
            mic_path=self.mic_path, loop_path=self.loop_path,
            mic=TrackStats.of(self.mic_writer) if self.mic_writer else None,
            loop=TrackStats.of(self.loop_writer) if self.loop_writer else None,
        )
        if self.mic_writer:
            self.mic_ceiling = self.mic_writer.ceiling
        self.mic_writer = self.loop_writer = None
        self.mic_path = self.loop_path = None
        return stats

    def _discard_writers(self):
        """Luk writerne efter en start(), der fejlede halvvejs. Ellers bliver
        WAV-filerne holdt åbne, og på Windows kan temp-mappen så hverken
        ryddes eller bruges af næste forsøg."""
        for writer in self.writers:
            try:
                writer.close()
            except Exception as exc:
                log.warning("Kunne ikke lukke WAV-fil efter fejlet start: %s", exc)
        self._take_stats()


class DualRecorder:
    """Optager mikrofon + systemlyd til to WAV-filer i en given mappe.

    mic_name/loop_name er enhedsnavne fra list_mics()/list_loopbacks();
    None betyder systemets standardenhed. Sæt mic_ceiling til loftet fra
    sidste gang (se Levels.ceiling), hvis det er den samme mikrofon.

    Brug:
        rec = DualRecorder(mic_name=..., loop_name=...)
        rec.start(tmpdir)
        ... rec.read_mic_levels() / rec.read_loop_levels() kaldes løbende ...
        result = rec.stop()

    Til stemning af mikrofonen er der start_monitor()/stop_monitor(): samme
    måling, men intet bliver skrevet, og en optagelse på disken røres ikke.
    """

    def __init__(self, mic_name: str | None = None, loop_name: str | None = None):
        if IS_WINDOWS:
            self._backend = _WindowsBackend(mic_name, loop_name)
        else:
            self._backend = _DevBackend(mic_name)
        self._start_time: float | None = None
        self._duration: float = 0.0

    @property
    def mic_ceiling(self) -> float:
        return self._backend.mic_ceiling

    @mic_ceiling.setter
    def mic_ceiling(self, value: float):
        self._backend.mic_ceiling = value

    def read_mic_levels(self) -> Levels:
        return self._backend.read_mic_levels()

    def read_loop_levels(self) -> Levels:
        return self._backend.read_loop_levels()

    def start_monitor(self):
        """Lyt til mikrofonen uden at optage."""
        if self._backend.monitor or self._backend.writers:
            raise CaptureError("Mikrofonen er allerede i brug i appen.")
        self._backend.start_monitor()

    def stop_monitor(self) -> float:
        """Slip mikrofonen igen. Returnerer det loft, der blev fundet, og
        bruger det selv i næste optagelse."""
        ceiling = self._backend.stop_monitor()
        self._backend.mic_ceiling = ceiling
        return ceiling

    @property
    def has_loopback(self) -> bool:
        return self._backend.has_loopback

    @property
    def mic_bytes(self) -> int:
        """Bytes modtaget fra mikrofonen indtil nu — til vagthund i UI'et."""
        return self._backend.mic_bytes

    @property
    def disk_failed(self) -> bool:
        """True hvis disk-skrivningen er brudt sammen — til vagthund i UI'et."""
        return self._backend.disk_failed

    def device_summary(self) -> str:
        return self._backend.device_summary()

    @property
    def mic_label(self) -> str | None:
        """Mikrofonens navn, eller None hvis der ingen er."""
        return self._backend.mic_label

    @property
    def loop_label(self) -> str | None:
        """Navnet på det, melodien afspilles på, eller None."""
        return self._backend.loop_label

    def list_mics(self) -> list[str]:
        return self._backend.list_mics()

    def list_loopbacks(self) -> list[str]:
        return self._backend.list_loopbacks()

    def start(self, out_dir: str):
        if self._backend.monitor:
            # En optagelse går forud for stemningen. To strømme på den samme
            # mikrofon kan få den ene til at levere stilhed
            self.stop_monitor()
        os.makedirs(out_dir, exist_ok=True)
        self._backend.start(out_dir)
        self._start_time = time.monotonic()

    def stop(self) -> RecordingResult:
        if self._start_time is not None:
            self._duration = time.monotonic() - self._start_time
            self._start_time = None
        stats = self._backend.stop()
        return RecordingResult(duration=self._duration, **stats)

    def close(self):
        self._backend.close()


class _WindowsBackend(_Backend):
    """PyAudioWPatch: mikrofon + WASAPI-loopback, valgfrit navngivet enhed."""

    def __init__(self, mic_name: str | None = None, loop_name: str | None = None):
        import pyaudiowpatch as pyaudio

        super().__init__()
        self._pa_module = pyaudio
        self._pa = pyaudio.PyAudio()
        self._streams = []
        self._mic_info = self._find_mic(mic_name)
        self._loop_info = self._find_loopback(loop_name)
        self.has_loopback = self._loop_info is not None
        self._keepalive = None   # stilheds-afspilning, se _start_keepalive
        self._may_keep_awake = True

    def _wasapi_index(self):
        try:
            return self._pa.get_host_api_info_by_type(self._pa_module.paWASAPI)["index"]
        except OSError:
            return None

    def _iter_mics(self):
        wasapi = self._wasapi_index()
        for i in range(self._pa.get_device_count()):
            info = self._pa.get_device_info_by_index(i)
            if (info.get("maxInputChannels", 0) > 0
                    and not info.get("isLoopbackDevice")
                    and (wasapi is None or info.get("hostApi") == wasapi)):
                yield info

    def list_mics(self) -> list[str]:
        return [info["name"] for info in self._iter_mics()]

    def list_loopbacks(self) -> list[str]:
        try:
            return [info["name"].replace(" [Loopback]", "")
                    for info in self._pa.get_loopback_device_info_generator()]
        except OSError:
            return []

    def _find_mic(self, name: str | None):
        if name:
            for info in self._iter_mics():
                if info["name"] == name:
                    return info
        try:
            return self._pa.get_default_input_device_info()
        except OSError:
            return None

    def _find_loopback(self, name: str | None):
        pyaudio = self._pa_module
        try:
            if name:
                for loopback in self._pa.get_loopback_device_info_generator():
                    if loopback["name"].replace(" [Loopback]", "") == name:
                        return loopback
            wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            speakers = self._pa.get_device_info_by_index(
                wasapi_info["defaultOutputDevice"]
            )
            if speakers.get("isLoopbackDevice"):
                return speakers
            for loopback in self._pa.get_loopback_device_info_generator():
                if speakers["name"] in loopback["name"]:
                    return loopback
        except OSError:
            pass
        return None

    def _find_speaker(self) -> dict | None:
        """Den højttaler, loopback-enheden lytter på."""
        for i in range(self._pa.get_device_count()):
            info = self._pa.get_device_info_by_index(i)
            if (info["name"] == self.loop_label
                    and info.get("hostApi") == self._loop_info.get("hostApi")
                    and info.get("maxOutputChannels", 0) > 0
                    and not info.get("isLoopbackDevice")):
                return info
        return None

    @property
    def mic_label(self) -> str | None:
        return self._mic_info["name"] if self._mic_info else None

    @property
    def loop_label(self) -> str | None:
        if not self._loop_info:
            return None
        return self._loop_info["name"].replace(" [Loopback]", "")

    def device_summary(self) -> str:
        return (f"Mikrofon: {self.mic_label or 'INGEN MIKROFON'}  ·  "
                f"Melodi: {self.loop_label or 'INGEN SYSTEMLYD'}")

    def _open_stream(self, dev_info, writer: _Meter, channels: int, rate: int):
        pyaudio = self._pa_module

        def callback(in_data, frame_count, time_info, status):
            writer.mark_first_buffer()
            if status & pyaudio.paInputOverflow:  # driveren tabte data
                writer.overflows += 1
            writer.write(in_data)
            return (None, pyaudio.paContinue)

        # start=False: den dyre enhedsinitiering sker her, men optagelsen
        # begynder først ved start_stream() — så begge spor kan sættes i gang
        # på samme tid i stedet for med en hel WASAPI-opstart imellem sig
        stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=dev_info["index"],
            frames_per_buffer=_FRAMES_PER_BUFFER,
            stream_callback=callback,
            start=False,
        )
        self._streams.append(stream)

    def _start_keepalive(self):
        """Afspil konstant, uhørlig stilhed på melodikildens enhed.

        WASAPI-loopback leverer kun data, når der faktisk renderes lyd. Uden
        det her forsvinder de sekunder, hvor musikken tier — pause i videoen,
        buffering, reklame — helt ud af melodisporet, og alt derefter ligger
        for tidligt. Ved at holde endpointet vågent kan hullerne slet ikke
        opstå.

        Der skal afspilles på højttaleren, ikke på loopback-enheden: den er en
        ren indgang med 0 udgangskanaler. Fra v1.13.0 til v1.18.0 blev den
        brugt, og så svarede Windows "Invalid number of channels". Fars log
        viser den fejl ved alle 962 optagelser, og 222 af dem fik huller.

        Fejler det, må optagelsen ikke vælte: hul-udfyldningen i _WavWriter
        er sikkerhedsnettet, og loggen afslører at vi er havnet der.
        """
        pyaudio = self._pa_module
        try:
            speaker = self._find_speaker()
            if speaker is None:
                raise OSError(f"højttaleren {self.loop_label} findes ikke")
            rate = int(speaker["defaultSampleRate"])
            channels = int(speaker["maxOutputChannels"])
            silence = bytes(2 * channels * 1024)

            def callback(in_data, frame_count, time_info, status):
                return (silence[: 2 * channels * frame_count], pyaudio.paContinue)

            self._keepalive = self._pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                output=True,
                output_device_index=speaker["index"],
                frames_per_buffer=1024,
                stream_callback=callback,
                start=False,
            )
            log.info("Stilheds-afspilning klar på melodikilden (%d kanaler, "
                     "%d Hz) — holder lydenheden vågen", channels, rate)
        except Exception as exc:
            self._keepalive = None
            log.warning("Kunne ikke holde lydenheden vågen (%s) — huller i "
                        "melodisporet fyldes i stedet ud bagefter", exc)

    def start(self, out_dir: str):
        try:
            self._start(out_dir)
        except BaseException as exc:
            # Fx "Insufficient memory" fra den anden stream: det der nåede at
            # blive åbnet, skal lukkes igen, så næste tryk på Optag starter
            # fra en ren tilstand (ægte log: ti tryk, ti fejl i træk)
            kept_awake = self._keepalive is not None
            self._abort_start()
            if not kept_awake or not isinstance(exc, Exception):
                raise
            # Stilheds-afspilningen er en strøm mere på det samme lydkort. Kan
            # det ikke klare den, er en optagelse med huller stadig langt
            # bedre end ingen
            log.warning("Optagelsen kunne ikke starte med stilheds-afspilning "
                        "(%s). Prøver uden", exc)
            self._may_keep_awake = False
            try:
                self._start(out_dir)
            except BaseException:
                self._abort_start()
                raise

    def _abort_start(self):
        streams = list(self._streams)
        if self._keepalive is not None:
            streams.append(self._keepalive)
        for stream in streams:
            for action in (stream.stop_stream, stream.close):
                try:
                    action()
                except Exception:
                    pass        # stop på en stream der aldrig startede, osv.
        self._streams.clear()
        self._keepalive = None
        self._discard_writers()

    def _mic_format(self) -> tuple[int, int]:
        if self._mic_info is None:
            raise CaptureError(
                "Ingen mikrofon fundet. Tilslut en mikrofon og prøv igen."
            )
        return (min(2, max(1, int(self._mic_info["maxInputChannels"]))),
                int(self._mic_info["defaultSampleRate"]))

    def start_monitor(self):
        channels, rate = self._mic_format()
        meter = _Meter(channels, rate, flat_tops=True, ceiling=self.mic_ceiling)
        try:
            self._open_stream(self._mic_info, meter, channels, rate)
            self._streams[-1].start_stream()
        except BaseException:
            self._abort_start()
            raise
        self.monitor = meter

    def stop_monitor(self) -> float:
        meter, self.monitor = self.monitor, None
        if meter is None:
            return self.mic_ceiling
        self._close_streams()
        return meter.ceiling

    def _start(self, out_dir: str):
        mic_ch, mic_rate = self._mic_format()
        self.mic_path = os.path.join(out_dir, MIC_FILENAME)
        self.mic_writer = _WavWriter(self.mic_path, mic_ch, mic_rate,
                                     flat_tops=True, ceiling=self.mic_ceiling)
        self._open_stream(self._mic_info, self.mic_writer, mic_ch, mic_rate)

        if self._loop_info is not None:
            loop_rate = int(self._loop_info["defaultSampleRate"])
            loop_ch = max(1, int(self._loop_info["maxInputChannels"]))
            self.loop_path = os.path.join(out_dir, LOOP_FILENAME)
            self.loop_writer = _WavWriter(self.loop_path, loop_ch, loop_rate)
            self._open_stream(self._loop_info, self.loop_writer, loop_ch, loop_rate)
            if self._may_keep_awake:
                self._start_keepalive()

        # Alt er klar — ét fælles nulpunkt, og så i gang. Stilheds-afspilningen
        # startes FØRST, så endpointet allerede er vågent, når loopbacken
        # begynder at lytte; ellers ville det første stykke stadig mangle.
        if self._keepalive is not None:
            try:
                self._keepalive.start_stream()
            except OSError as exc:
                log.warning("Stilheds-afspilningen kunne ikke starte: %s", exc)
                self._close_keepalive()

        start_ts = time.monotonic()
        for writer in self.writers:
            writer.begin(start_ts)
        for stream in self._streams:
            stream.start_stream()

    def _close_streams(self):
        # Stop alle streams FØR nogen lukkes: close() kan tage tid, og imens
        # ville den anden stream optage videre og forurene sporlængderne
        for stream in self._streams:
            try:
                stream.stop_stream()
            except OSError:
                pass
        for stream in self._streams:
            try:
                stream.close()
            except OSError:
                pass
        self._streams.clear()

    def stop(self):
        self.monitor = None
        self._close_streams()

        # Stilheds-afspilningen skal først slippe enheden, når der ikke
        # optages mere — ellers kunne endpointet nå at sove i halen
        self._close_keepalive()

        for writer in self.writers:
            writer.close()
        return self._take_stats()

    def _close_keepalive(self):
        stream, self._keepalive = self._keepalive, None
        if stream is None:
            return
        for action in (stream.stop_stream, stream.close):
            try:
                action()
            except OSError:
                pass

    def close(self):
        self.stop()
        self._pa.terminate()


class _DevBackend(_Backend):
    """sounddevice: kun mikrofon — til udvikling/test på macOS/Linux."""

    def __init__(self, mic_name: str | None = None):
        import sounddevice as sd

        super().__init__()
        self._sd = sd
        self._mic_name = mic_name
        self._stream = None

    def list_mics(self) -> list[str]:
        try:
            return [d["name"] for d in self._sd.query_devices()
                    if d["max_input_channels"] > 0]
        except self._sd.PortAudioError:
            return []

    def list_loopbacks(self) -> list[str]:
        return []

    def _find_mic(self):
        """(device_index_eller_None, info) — index None = systemets standard."""
        sd = self._sd
        if self._mic_name:
            for i, dev in enumerate(sd.query_devices()):
                if dev["max_input_channels"] > 0 and dev["name"] == self._mic_name:
                    return i, dev
        return None, sd.query_devices(kind="input")

    loop_label = None

    @property
    def mic_label(self) -> str | None:
        try:
            return self._find_mic()[1]["name"]
        except (self._sd.PortAudioError, ValueError):
            return None

    def device_summary(self) -> str:
        return f"Mikrofon: {self.mic_label or 'INGEN'}  ·  Melodi: (kun Windows)"

    def start(self, out_dir: str):
        try:
            self._start(out_dir)
        except BaseException:
            # Samme oprydning som i Windows-backenden: intet må blive hængende
            # åbent efter en fejlet start
            if self._stream is not None:
                try:
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._discard_writers()
            raise

    def _mic_format(self) -> tuple[int | None, int, int]:
        try:
            index, dev = self._find_mic()
        except (self._sd.PortAudioError, ValueError):
            raise CaptureError(
                "Ingen mikrofon fundet. Tilslut en mikrofon og prøv igen."
            ) from None
        return (index, min(2, max(1, int(dev["max_input_channels"]))),
                int(dev["default_samplerate"]))

    def start_monitor(self):
        index, channels, rate = self._mic_format()
        meter = _Meter(channels, rate, flat_tops=True, ceiling=self.mic_ceiling)
        try:
            self._open_stream(index, meter, channels, rate)
            self._stream.start()
        except BaseException:
            self._close_stream()
            raise
        self.monitor = meter

    def stop_monitor(self) -> float:
        meter, self.monitor = self.monitor, None
        if meter is None:
            return self.mic_ceiling
        self._close_stream()
        return meter.ceiling

    def _close_stream(self):
        stream, self._stream = self._stream, None
        for action in ((stream.stop, stream.close) if stream else ()):
            try:
                action()
            except Exception:
                pass        # stop på en stream der aldrig startede, osv.

    def _start(self, out_dir: str):
        index, channels, rate = self._mic_format()
        self.mic_path = os.path.join(out_dir, MIC_FILENAME)
        self.mic_writer = _WavWriter(self.mic_path, channels, rate,
                                     flat_tops=True, ceiling=self.mic_ceiling)
        self._open_stream(index, self.mic_writer, channels, rate)
        self.mic_writer.begin(time.monotonic())
        self._stream.start()

    def _open_stream(self, index: int | None, writer: _Meter, channels: int,
                     rate: int):
        def callback(indata, frames, time_info, status):
            writer.mark_first_buffer()
            if status and status.input_overflow:
                writer.overflows += 1
            writer.write(bytes(indata))

        self._stream = self._sd.RawInputStream(
            device=index,
            samplerate=rate,
            channels=channels,
            dtype="int16",
            blocksize=_FRAMES_PER_BUFFER,
            callback=callback,
        )

    def stop(self):
        self.monitor = None
        self._close_stream()
        if self.mic_writer is not None:
            self.mic_writer.close()
        return self._take_stats()

    def close(self):
        self.stop()
