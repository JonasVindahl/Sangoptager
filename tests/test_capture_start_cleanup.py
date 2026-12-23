"""start() der fejler halvvejs, skal rydde op efter sig.

Ægte log: `OSError: [Errno -9992] Insufficient memory` fra _open_stream under
start(). Bagefter lå mikrofonens stream og WAV-skriver stadig åbne, så hvert
nyt tryk på Optag fejlede igen. Begge backends testes med falske lydmoduler,
så testene kører uden lydenheder.
"""

from __future__ import annotations

import os
import types

import pytest

from sangoptager.audio import capture
from sangoptager.audio.capture import _Backend, _DevBackend, _WindowsBackend


class FakeStream:
    def __init__(self, fail_start=False):
        self.fail_start = fail_start
        self.started = False
        self.closed = False

    def start_stream(self):
        if self.fail_start:
            raise OSError(-9999, "Unanticipated host error")
        self.started = True

    def stop_stream(self):
        self.started = False

    def close(self):
        self.started = False
        self.closed = True


class FakePyAudio:
    """open() leverer streams efter plan: en FakeStream eller en undtagelse."""

    def __init__(self, plan):
        self.plan = list(plan)
        self.opened = []

    def open(self, **kwargs):
        item = self.plan.pop(0)
        if isinstance(item, BaseException):
            raise item
        self.opened.append(item)
        return item


def _windows_backend(plan):
    backend = _WindowsBackend.__new__(_WindowsBackend)
    _Backend.__init__(backend)
    backend._pa_module = types.SimpleNamespace(
        paInt16=8, paInputOverflow=2, paContinue=0)
    backend._pa = FakePyAudio(plan)
    backend._streams = []
    backend._keepalive = None
    backend._mic_info = dict(index=0, name="Testmikrofon",
                             defaultSampleRate=8000, maxInputChannels=1)
    backend._loop_info = dict(index=1, name="Testhøjttaler [Loopback]",
                              defaultSampleRate=8000, maxInputChannels=2,
                              maxOutputChannels=2)
    backend.has_loopback = True
    return backend


def _assert_clean(backend, tmp_path):
    assert backend.writers == []
    assert backend.mic_path is None and backend.loop_path is None
    # Ingen åbne filhåndtag: på Windows ville sletningen ellers fejle
    for name in os.listdir(tmp_path):
        os.remove(os.path.join(tmp_path, name))


def test_windows_open_failure_closes_what_was_opened(tmp_path):
    mic_stream = FakeStream()
    backend = _windows_backend(
        [mic_stream, OSError(-9992, "Insufficient memory")])
    with pytest.raises(OSError):
        backend.start(str(tmp_path))
    assert mic_stream.closed
    assert backend._streams == []
    _assert_clean(backend, tmp_path)


def test_windows_start_stream_failure_stops_everything(tmp_path):
    mic_stream, loop_stream = FakeStream(), FakeStream(fail_start=True)
    keepalive = FakeStream()
    backend = _windows_backend([mic_stream, loop_stream, keepalive])
    with pytest.raises(OSError):
        backend.start(str(tmp_path))
    assert mic_stream.closed and loop_stream.closed and keepalive.closed
    assert not mic_stream.started
    assert backend._streams == [] and backend._keepalive is None
    _assert_clean(backend, tmp_path)


def test_windows_can_start_again_after_failure(tmp_path):
    backend = _windows_backend(
        [OSError(-9992, "Insufficient memory"),
         FakeStream(), FakeStream(), FakeStream()])
    with pytest.raises(OSError):
        backend.start(str(tmp_path))
    backend.start(str(tmp_path))
    assert len(backend._streams) == 2
    backend.stop()


class FakeSoundDevice:
    class PortAudioError(Exception):
        pass

    def __init__(self, fail_on):
        self.fail_on = fail_on
        self.streams = []

    def query_devices(self, kind=None):
        dev = dict(name="Testmikrofon", max_input_channels=1,
                   default_samplerate=8000)
        return dev if kind else [dev]

    def RawInputStream(self, **kwargs):
        if self.fail_on == "open":
            raise self.PortAudioError("Insufficient memory [PaErrorCode -9992]")
        stream = FakeSdStream(fail_start=self.fail_on == "start")
        self.streams.append(stream)
        return stream


class FakeSdStream:
    def __init__(self, fail_start):
        self.fail_start = fail_start
        self.closed = False

    def start(self):
        if self.fail_start:
            raise OSError(-9992, "Insufficient memory")

    def stop(self):
        pass

    def close(self):
        self.closed = True


@pytest.mark.parametrize("fail_on", ["open", "start"])
def test_dev_backend_failure_closes_writer_and_stream(tmp_path, fail_on):
    backend = _DevBackend.__new__(_DevBackend)
    _Backend.__init__(backend)
    backend._sd = FakeSoundDevice(fail_on)
    backend._mic_name = None
    backend._stream = None
    with pytest.raises(Exception):
        backend.start(str(tmp_path))
    assert backend._stream is None
    assert all(s.closed for s in backend._sd.streams)
    _assert_clean(backend, tmp_path)


# ── Stemning: lyt uden at optage ───────────────────────────────────────────


def _feed_callback(backend):
    """Fang callbacken, som den falske PyAudio ellers smider væk."""
    seen = {}
    real_open = backend._pa.open

    def open_(**kwargs):
        seen.setdefault("callback", kwargs["stream_callback"])
        seen["device"] = kwargs["input_device_index"]
        return real_open(**kwargs)
    backend._pa.open = open_
    return seen


def test_windows_monitor_only_opens_the_microphone_and_writes_nothing(tmp_path):
    stream = FakeStream()
    backend = _windows_backend([stream])
    seen = _feed_callback(backend)
    backend.mic_ceiling = 0.5
    backend.start_monitor()
    assert stream.started and seen["device"] == 0
    assert backend.writers == [] and backend.mic_path is None

    seen["callback"](b"\x00\x20" * 1024, 1024, None, 0)     # 0x2000 = 0,25
    assert backend.read_mic_levels().peak == pytest.approx(0.25)
    assert backend.read_mic_levels().ceiling == 0.5
    assert backend.mic_bytes == 2048

    assert backend.stop_monitor() == 0.5
    assert stream.closed and backend._streams == []
    assert backend.read_mic_levels().peak == 0.0
    assert os.listdir(tmp_path) == []


def test_windows_monitor_failure_leaves_nothing_open():
    stream = FakeStream(fail_start=True)
    backend = _windows_backend([stream, FakeStream(), FakeStream(), FakeStream()])
    with pytest.raises(OSError):
        backend.start_monitor()
    assert stream.closed and backend._streams == [] and backend.monitor is None


def test_dev_monitor_opens_and_closes():
    backend = _DevBackend.__new__(_DevBackend)
    _Backend.__init__(backend)
    backend._sd = FakeSoundDevice(None)
    backend._mic_name = None
    backend._stream = None
    backend.start_monitor()
    assert backend.writers == []
    backend.stop_monitor()
    assert backend._stream is None and backend._sd.streams[0].closed


def test_recorder_refuses_to_monitor_while_recording(tmp_path):
    """Stemmes der midt i en optagelse, ville stop_monitor lukke optagelsens
    streams."""
    rec = capture.DualRecorder.__new__(capture.DualRecorder)
    rec._backend = _windows_backend([FakeStream(), FakeStream(), FakeStream()])
    rec._start_time = None
    rec._duration = 0.0
    rec.start(str(tmp_path))
    with pytest.raises(capture.CaptureError):
        rec.start_monitor()
    assert len(rec._backend._streams) == 2
    rec.stop()


def test_ceiling_found_while_tuning_is_used_in_the_next_recording(tmp_path):
    rec = capture.DualRecorder.__new__(capture.DualRecorder)
    rec._backend = _windows_backend(
        [FakeStream(), FakeStream(), FakeStream(), FakeStream()])
    rec._start_time = None
    rec._duration = 0.0
    rec.start_monitor()
    rec._backend.monitor.ceiling = 0.4
    assert rec.stop_monitor() == 0.4
    rec.start(str(tmp_path))
    assert rec.read_mic_levels().ceiling == 0.4
    assert rec._backend.loop_writer.ceiling == 1.0
    rec.stop()


def test_a_recording_takes_the_microphone_from_the_tuning(tmp_path):
    from sangoptager.audio.capture import DualRecorder

    streams = [FakeStream(), FakeStream(), FakeStream(), FakeStream()]
    recorder = DualRecorder.__new__(DualRecorder)
    recorder._backend = _windows_backend(list(streams))
    recorder.start_monitor()
    recorder.start(str(tmp_path))
    assert streams[0].closed and recorder._backend.monitor is None
    assert recorder._backend.mic_writer is not None
    recorder._backend.stop()
