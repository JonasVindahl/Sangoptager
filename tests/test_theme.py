"""Farverne skal kunne læses, og skriften skal følge med appen."""

from __future__ import annotations

import os

import pytest
from PySide6.QtGui import QColor, QFontDatabase

from sangoptager.ui import theme


def _luminance(color: str) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    c = QColor(color)
    return (0.2126 * channel(c.redF()) + 0.7152 * channel(c.greenF())
            + 0.0722 * channel(c.blueF()))


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("text, ground", [
    ("INK", "BG"), ("INK", "PANEL"), ("INK", "HOVER"), ("INK", "SELECTED"),
    ("INK_SOFT", "BG"), ("INK_SOFT", "PANEL"), ("GREEN", "BG"), ("RED", "BG"),
    ("BLUE", "HOVER"), ("ON_BLUE", "BLUE"), ("ON_BLUE", "BLUE_HOVER"),
    ("ON_BLUE", "BLUE_DOWN")])
def test_text_has_at_least_4_5_to_1(text, ground):
    assert contrast(getattr(theme, text), getattr(theme, ground)) >= 4.5


@pytest.mark.parametrize("part", ["GREEN", "RED", "INK", "EDGE"])
def test_meter_and_edges_have_at_least_3_to_1(part):
    for ground in (theme.BG, theme.PANEL):
        assert contrast(getattr(theme, part), ground) >= 3.0


def test_the_font_is_bundled_and_loads(qapp):
    assert theme.load_fonts() == []
    assert theme.FONT_FAMILY in QFontDatabase.families()
    styles = QFontDatabase.styles(theme.FONT_FAMILY)
    assert "Regular" in styles and "Bold" in styles
    # Licensen skal følge skriften (SIL OFL 1.1, punkt 2)
    assert os.path.isfile(os.path.join(theme._FONT_DIR, "OFL.txt"))


def test_a_missing_font_does_not_stop_the_app(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(theme, "_loaded", [])
    monkeypatch.setattr(theme, "_FONT_DIR", str(tmp_path))
    assert theme.load_fonts() == list(theme.FONT_FILES)
