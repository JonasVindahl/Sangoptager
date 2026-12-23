"""Designsystem: farver, skrift, global stylesheet og app-ikon.

Alt styles centralt herfra, så dialoger og widgets ser ens ud uden lokale
stylesheets spredt i koden. Widgets med særlige roller markeres med
setObjectName ("primary", "link", "heading", "muted", ...).

Farverne betyder noget, og de betyder altid det samme:
  - Blå er det, der kan trykkes på som det næste.
  - Grøn er kun til "niveauet passer".
  - Rød er kun til forvrængning og fejl, og til den lille optagelampe.
En farve står aldrig alene. Der er altid et ord ved siden af, så appen også
kan bruges af en, der ikke kan skelne rød fra grøn.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFontDatabase,
    QIcon,
    QLinearGradient,
    QPainter,
    QPalette,
    QPixmap,
)
from PySide6.QtWidgets import QApplication

from ..logsetup import log

# ── Farver ───────────────────────────────────────────────────────────────────
#
# Alle par af tekst og bund herunder har mindst 4,5:1 i kontrast (WCAG AA);
# tests/test_theme.py regner efter.

BG       = "#f0f4f9"   # vinduet
PANEL    = "#fcfdff"   # knapper, felter og målerens tomme felter
INK      = "#19263f"   # tekst, og niveauet når det hverken passer eller klipper
INK_SOFT = "#4c586f"   # hjælpetekst
LINE     = "#cbd1dd"   # tynde streger, der ikke bærer betydning
EDGE     = "#7886a0"   # kanten på felter, der kan skrives i (3:1 mod bunden)
BLUE     = "#214a9b"   # handlinger
BLUE_HOVER = "#2b58b1"
BLUE_DOWN  = "#1a3c80"
ON_BLUE  = "#fafcff"
GREEN    = "#33742d"
RED      = "#c51b32"
HOVER    = "#e4ebf5"   # lyse knapper under musen
SELECTED = "#dbe5f5"

RADIUS = 12

# ── Skrift ───────────────────────────────────────────────────────────────────

FONT_FAMILY = "Atkinson Hyperlegible Next"
FONT_FILES = ("AtkinsonHyperlegibleNext-Regular.ttf",
              "AtkinsonHyperlegibleNext-Bold.ttf")
_FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")

_loaded: list[str] = []


def load_fonts() -> list[str]:
    """Indlæs den medfølgende skrift. Returnerer de filer, der ikke kunne
    indlæses; så bruges Segoe UI i stedet, og appen virker stadig."""
    failed = []
    for name in FONT_FILES:
        if name in _loaded:
            continue
        if QFontDatabase.addApplicationFont(os.path.join(_FONT_DIR, name)) < 0:
            failed.append(name)
        else:
            _loaded.append(name)
    if failed:
        log.warning("Skriften kunne ikke indlæses: %s", ", ".join(failed))
    return failed


QSS = f"""
* {{
    color: {INK};
    font-family: "{FONT_FAMILY}", "Segoe UI", "Helvetica Neue", sans-serif;
    font-size: 16px;
}}
QMainWindow, QDialog, QMessageBox {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QLabel#appName {{ font-weight: 700; }}
QLabel#muted {{ color: {INK_SOFT}; }}
QLabel#heading {{ font-size: 22px; font-weight: 700; }}
QLabel#strong {{ font-weight: 700; }}

QPushButton {{
    background: {PANEL};
    border: 1px solid {LINE};
    border-radius: {RADIUS}px;
    padding: 11px 18px;
    font-weight: 700;
}}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: {SELECTED}; }}
QPushButton:focus {{ border: 2px solid {BLUE}; padding: 10px 17px; }}
QPushButton:disabled {{ color: {INK_SOFT}; background: {BG}; }}

QPushButton#primary {{
    background: {BLUE};
    border: 1px solid {BLUE};
    color: {ON_BLUE};
}}
QPushButton#primary:hover {{ background: {BLUE_HOVER}; }}
QPushButton#primary:pressed {{ background: {BLUE_DOWN}; }}
QPushButton#primary:focus {{ border: 2px solid {INK}; }}
QPushButton#primary:disabled {{
    background: {BG}; border-color: {LINE}; color: {INK_SOFT};
}}

QPushButton#link {{
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 9px 0;
    font-weight: 400;
    text-decoration: underline;
}}
QPushButton#link:hover, QPushButton#link:pressed {{
    background: transparent; color: {BLUE};
}}
QPushButton#link:focus {{
    border: none; border-bottom: 2px solid {BLUE}; padding: 9px 0 7px 0;
    color: {BLUE};
}}
QPushButton#link:disabled {{
    background: transparent; color: {INK_SOFT}; text-decoration: none;
}}
QPushButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit {{
    background: white;
    border: 1px solid {EDGE};
    border-radius: {RADIUS}px;
    padding: 11px 13px;
    font-size: 18px;
    selection-background-color: {BLUE};
    selection-color: {ON_BLUE};
    placeholder-text-color: {INK_SOFT};
}}
QLineEdit:focus {{ border: 2px solid {BLUE}; padding: 10px 12px; }}

QAbstractItemView, QMenu {{
    background: white;
    border: 1px solid {EDGE};
    selection-background-color: {SELECTED};
    selection-color: {INK};
    outline: none;
}}
QMenu {{ padding: 6px; }}
QMenu::item {{ padding: 9px 22px 9px 30px; border-radius: 6px; }}
QMenu::item:selected {{ background: {SELECTED}; }}
QMenu::indicator {{ left: 8px; width: 14px; height: 14px; }}

QSlider::groove:horizontal {{
    height: 6px;
    border-radius: 3px;
    background: {EDGE};
}}
QSlider::handle:horizontal {{
    width: 24px;
    height: 24px;
    margin: -9px 0;
    border-radius: 12px;
    background: {BLUE};
}}
QSlider::handle:horizontal:hover {{ background: {BLUE_HOVER}; }}
QSlider::handle:horizontal:focus {{ border: 2px solid {INK}; width: 20px; height: 20px; }}

QCheckBox {{ spacing: 12px; padding: 7px 0; }}
QCheckBox::indicator {{
    width: 20px; height: 20px;
    border: 1px solid {EDGE}; border-radius: 5px; background: white;
}}
QCheckBox::indicator:hover {{ border-color: {BLUE}; }}
QCheckBox::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; }}
QCheckBox:focus {{ text-decoration: underline; }}

QWidget#banner {{
    background: {PANEL};
    border: 1px solid {LINE};
    border-radius: {RADIUS}px;
}}
QWidget#songRow {{ border-bottom: 1px solid {LINE}; }}
QScrollArea, QWidget#plain {{ background: transparent; border: none; }}
QScrollBar:vertical {{
    background: transparent; width: 18px; margin: 2px 2px 2px 6px;
}}
QScrollBar::handle:vertical {{
    background: {EDGE}; border-radius: 5px; min-height: 36px;
}}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}

QToolTip {{
    background: {PANEL};
    color: {INK};
    border: 1px solid {EDGE};
    padding: 5px 8px;
}}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    # Uden dette tegner Windows en mørk titellinje om det lyse vindue, når
    # computeren står i mørk tilstand
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme(Qt.ColorScheme.Light)
    load_fonts()

    palette = QPalette()
    for role, color in (
        (QPalette.Window, BG), (QPalette.WindowText, INK),
        (QPalette.Base, "#ffffff"), (QPalette.AlternateBase, PANEL),
        (QPalette.Text, INK), (QPalette.Button, PANEL),
        (QPalette.ButtonText, INK), (QPalette.Highlight, BLUE),
        (QPalette.HighlightedText, ON_BLUE),
        (QPalette.PlaceholderText, INK_SOFT),
        (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, INK),
        (QPalette.Accent, BLUE),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(QSS)
    app.setWindowIcon(make_app_icon())


def make_app_icon(size: int = 256) -> QIcon:
    """Tegner app-ikonet programmatisk: rød plade med hvid lydbølge."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    grad = QLinearGradient(0, 0, 0, size)
    grad.setColorAt(0.0, QColor("#f0565b"))
    grad.setColorAt(1.0, QColor("#c23237"))
    painter.setBrush(grad)
    painter.setPen(Qt.NoPen)
    radius = size * 0.22
    painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    # Lydbølge: fem afrundede søjler
    painter.setBrush(QColor("white"))
    heights = (0.28, 0.52, 0.72, 0.44, 0.30)
    bar_w = size * 0.075
    gap = size * 0.055
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = (size - total) / 2
    for h in heights:
        bar_h = size * h
        y = (size - bar_h) / 2
        painter.drawRoundedRect(QRectF(x, y, bar_w, bar_h), bar_w / 2, bar_w / 2)
        x += bar_w + gap

    painter.end()
    return QIcon(pixmap)
