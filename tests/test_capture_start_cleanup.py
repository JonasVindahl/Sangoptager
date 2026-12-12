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
