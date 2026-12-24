"""scripts/rapport.py: rådene om en rapporteret optagelse skal pege rigtigt."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import wave

import pytest

np = pytest.importorskip("numpy", reason="kun til værktøjet, ikke til appen")
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                reason="ffmpeg ikke installeret")

RATE = 8000


@pytest.fixture(scope="module")
def tool():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "scripts", "rapport.py")
    spec = importlib.util.spec_from_file_location("rapport_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path, samples):
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(np.clip(samples, -32767, 32767).astype("<i2").tobytes())


def _report(folder, lag_ms, bleed, reasons=(), **info):
    """Musik og stemme er støj; musikken høres svagt i mikrofonen."""
    rng = np.random.default_rng(1)
    n = 30 * RATE
    music, voice = rng.normal(0, 3000, n), rng.normal(0, 3000, n)
    lag = lag_ms * RATE // 1000
    _write(folder / "mic.wav", voice + bleed * music)
    _write(folder / "melodi.wav", np.roll(music, lag))
    (folder / "info.json").write_text(json.dumps(info))
    files = {n: os.path.getsize(folder / n)
             for n in ("mic.wav", "melodi.wav", "info.json")}
    (folder / "rapport.json").write_text(
        json.dumps(dict(grunde=list(reasons), filer=files)))
    return str(folder)


@pytest.mark.parametrize("lag", [-47, 0, 400])
def test_the_shift_is_found_with_the_right_sign(tool, tmp_path, lag):
    folder = _report(tmp_path, lag, 0.1)
    assert tool.look(folder)["melodi_efter_stemme_ms"] == pytest.approx(lag, abs=1)


def test_no_music_in_the_microphone_gives_no_answer(tool, tmp_path):
    found = tool.look(_report(tmp_path, 400, 0.0,
                              ["Stemme og melodi følges ikke ad"]))
    assert found["melodi_efter_stemme_ms"] is None
    assert any("kan ikke måles" in line for line in found["raad"])


def test_the_fix_puts_the_shift_right(tool, tmp_path):
    folder = _report(tmp_path, 400, 0.1)
    [line] = [t for t in tool.look(folder)["raad"] if "--flyt-melodi" in t]
    assert "--flyt-melodi -400" in line


def test_the_advice_starts_from_what_was_really_mixed(tool, tmp_path):
    """Skyderen stod på 0,50, men Auto mixede med 0,75. Et råd om 0,61 ville
    skrue ned for den stemme, der blev klaget over."""
    folder = _report(tmp_path, 0, 0.1, ["Stemmen er for lav"], balance=0.5,
                     auto=True, maaling=dict(balance=0.75))
    [line] = [t for t in tool.look(folder)["raad"] if "--balance" in t]
    assert float(line.split("--balance ")[1].split()[0]) > 0.75


def test_a_report_on_its_way_is_not_complete(tool, tmp_path):
    folder = _report(tmp_path, 0, 0.1)
    assert tool.look(folder)["mangler"] == []
    with open(tmp_path / "mic.wav", "ab") as fh:
        fh.truncate(1000)
    os.remove(tmp_path / "info.json")
    assert sorted(tool.not_arrived(folder, tool.load(folder, "rapport.json"))) == [
        "info.json", "mic.wav"]
