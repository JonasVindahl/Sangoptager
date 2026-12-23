"""Stem mikrofonen: syng, og drej på MIC-knappen, til der står Passer.

Som at stemme en guitar. Der optages intet, og en optagelse, der venter på at
blive gemt, røres ikke.
"""

from __future__ import annotations

import re
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..audio.capture import CaptureError
from ..audio.tuning import Advice, Level, Reading, Tuner
from ..logsetup import log
from . import theme
from .widgets import ElidedLabel, FieldMeter, level_color, level_field

# Teksten under overskriften, når der ikke synges: først opgaven, så hjælp
_QUIET_HELP_S = 6.0
_MUTED_HELP_S = 15.0
# Så længe må mikrofonen være uden data, før det er kablet og ikke sangeren
_STALL_S = 2.0

_UP = "Drej knappen med uret, mens du synger."
_DOWN = "Drej knappen mod uret, mens du synger."


def _model(name: str) -> str:
    """"Mikrofon (Samson G-Track Pro)" → "Samson G-Track Pro". Det er
    mærket, der står på mikrofonen, og hele navnet er der ikke plads til."""
    match = re.match(r"^[^(]+\((?:\d+- )?(.+)\)$", name.strip())
    return match.group(1) if match else name


def advice_text(advice: Advice) -> tuple[str, str]:
    """(overskrift, forklaring) til det, måleren viser."""
    level = advice.level
    if advice.done and level in (Level.QUIET, Level.FITS):
        # Bliver stående, når der ikke synges mere. Ellers stod der "Syng nu",
        # lige efter at stemningen var lykkedes
        return "Passer", "Lad knappen stå. Du kan optage nu."
    if level is Level.QUIET:
        if advice.quiet_s >= _MUTED_HELP_S:
            return "Syng nu", ("Der kommer næsten ingen lyd. Er mikrofonen "
                               "slået fra på dens egen knap?")
        if advice.quiet_s >= _QUIET_HELP_S:
            return "Syng nu", "Synger du allerede? Så drej knappen med uret."
        return "Syng nu", "Syng det kraftigste sted i sangen."
    return {
        Level.LOW: ("Skru op", _UP),
        Level.SLIGHTLY_LOW: ("Skru lidt op", _UP),
        Level.FITS: ("Passer", "Syng videre et øjeblik."),
        Level.HIGH: ("Skru lidt ned", _DOWN),
        Level.CLIPPING: ("Skru ned", "Lyden bliver forvrænget. Drej knappen "
                                     "mod uret."),
    }[level]


class MicPicture(QWidget):
    """Mikrofonens forside med MIC-knappen fremhævet, og knappen i stort med
    en pil i den retning, den skal drejes."""

    _W, _H = 190.0, 126.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.turn = 0           # 1 = med uret, -1 = mod uret
        self.setFixedSize(QSize(round(self._W), round(self._H)))

    def set_turn(self, turn: int):
        if turn != self.turn:
            self.turn = turn
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        ink = QColor(theme.INK)
        blue = QColor(theme.BLUE)
        pen = QPen(ink, 2)
        painter.setPen(pen)
        # Gitteret øverst, kraven og kroppen (Samson G-Track Pro forfra)
        painter.drawRoundedRect(QRectF(13, 2, 52, 50), 11, 11)
        painter.setPen(QPen(QColor(theme.EDGE), 1))
        for y in (14, 23, 32, 41):
            painter.drawLine(QPointF(14, y), QPointF(64, y))
        for x in (24, 34, 44, 54):
            painter.drawLine(QPointF(x, 3), QPointF(x, 51))
        painter.setPen(pen)
        painter.drawRect(QRectF(12, 52, 54, 10))
        body = QPainterPath(QPointF(15, 62))
        body.lineTo(15, 118)
        body.quadTo(15, 122, 19, 122)
        body.lineTo(59, 122)
        body.quadTo(63, 122, 63, 118)
        body.lineTo(63, 62)
        painter.drawPath(body)
        painter.setPen(QPen(ink, 1.4))
        painter.drawEllipse(QPointF(39, 70), 3, 3)          # slå fra
        painter.drawEllipse(QPointF(39, 98), 5, 5)          # INSTRUMENT
        painter.drawEllipse(QPointF(39, 112), 5, 5)         # VOLUME
        painter.setPen(Qt.NoPen)
        painter.setBrush(blue)
        painter.drawEllipse(QPointF(39, 83), 6.5, 6.5)      # MIC

        # Den samme knap i stort
        painter.drawEllipse(QPointF(140, 74), 26, 26)
        font = QFont(self.font())
        font.setPixelSize(16)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.ON_BLUE))
        painter.drawText(QRectF(114, 48, 52, 52), Qt.AlignCenter, "MIC")
        if not self.turn:
            return
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(ink, 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.translate(140, 74)
        painter.scale(self.turn, 1)
        arc = QRectF(-38, -38, 76, 76)
        painter.drawArc(arc, 35 * 16, 110 * 16)
        painter.drawPolyline([QPointF(32.5, -34.5), QPointF(31, -22),
                              QPointF(19, -25.5)])


class TuneDialog(QDialog):
    """Sat .tuned, når niveauet har passet længe nok. .ceiling er mikrofonens
    loft, som måleren under optagelsen skal bruge."""

    def __init__(self, recorder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Stem mikrofonen")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(460)
        self.tuned = False
        self.failed = False
        self.ceiling = 1.0
        self._recorder = recorder
        self._tuner = Tuner()
        self._running = False
        self._left = False
        self._bytes = -1
        self._bytes_at = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(0)
        self._say = QLabel("")
        layout.addWidget(self._say)
        layout.addSpacing(4)
        self._sub = QLabel("")
        self._sub.setObjectName("muted")
        self._sub.setWordWrap(True)
        self._sub.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        # Altid plads til to linjer, så måleren ikke hopper, når teksten skifter
        self._sub.setFixedHeight(46)
        layout.addWidget(self._sub)
        layout.addSpacing(14)
        self._meter = FieldMeter(44)
        layout.addWidget(self._meter)
        layout.addSpacing(6)
        captions = QHBoxLayout()
        captions.setSpacing(3)
        self._captions = []
        for text in ("for lavt", "passer", "for højt"):
            label = QLabel(text)
            label.setAlignment(Qt.AlignHCenter)
            captions.addWidget(label, 1)
            self._captions.append(label)
        layout.addLayout(captions)
        layout.addSpacing(18)

        row = QHBoxLayout()
        row.setSpacing(16)
        self._picture = MicPicture()
        row.addWidget(self._picture)
        words = QVBoxLayout()
        words.addStretch(1)
        where = QLabel("Den øverste af de tre knapper")
        where.setWordWrap(True)
        words.addWidget(where)
        # Drejes der på den forkerte mikrofon, sker der intet på skærmen. Så
        # skal det kunne ses, hvilken appen lytter på
        self._mic_name = ElidedLabel(_model(recorder.mic_label or ""))
        self._mic_name.setObjectName("muted")
        self._mic_name.setToolTip(recorder.mic_label or "")
        words.addWidget(self._mic_name)
        words.addStretch(1)
        row.addLayout(words, 1)
        layout.addLayout(row)
        layout.addSpacing(18)

        self._done_btn = QPushButton("Færdig")
        self._done_btn.setObjectName("primary")
        self._done_btn.setDefault(True)
        self._done_btn.clicked.connect(self.accept)
        layout.addWidget(self._done_btn)

        self._look = None
        self._show(Advice())
        self._poll = QTimer(self)
        self._poll.setInterval(80)
        self._poll.timeout.connect(self._tick)
        self.setFixedHeight(self.sizeHint().height())
        # Først når vinduet er tegnet: lydkortet kan være et sekund om at åbne
        QTimer.singleShot(50, self._start)

    # ── Mikrofonen ─────────────────────────────────────────────────────────

    def _start(self):
        if self._running or self.failed or self._left:
            return
        try:
            self._recorder.start_monitor()
        except Exception as exc:
            self.failed = True
            log.warning("Stemningen kunne ikke åbne mikrofonen: %s: %s",
                        type(exc).__name__, exc)
            text = (str(exc) if isinstance(exc, CaptureError) else
                    "Tag mikrofonens USB-kabel ud, sæt det i igen, og prøv "
                    "en gang til.")
            self._show_error("Ingen mikrofon", text)
            return
        self._running = True
        self._bytes_at = time.monotonic()
        log.info("Stemning startet (%s)", self._recorder.mic_label)
        self._poll.start()

    def _stop(self):
        self._left = True
        self._poll.stop()
        if not self._running:
            return
        self._running = False
        try:
            self.ceiling = self._recorder.stop_monitor()
        except Exception as exc:
            self.failed = True
            log.warning("Stemningen kunne ikke lukke mikrofonen: %s", exc)
        log.info("Stemning slut: %s, loft %.2f",
                 "passer" if self.tuned else "ikke færdig", self.ceiling)

    def _tick(self):
        now = time.monotonic()
        received = self._recorder.mic_bytes
        if received != self._bytes:
            self._bytes, self._bytes_at = received, now
        elif now - self._bytes_at >= _STALL_S:
            self._show_error("Ingen lyd", "Mikrofonen sender ingen lyd. Tjek, "
                                          "at USB-kablet sidder fast.")
            return
        advice = self._tuner.update(self._recorder.read_mic_levels(), now)
        self.tuned = advice.done
        self._show(advice)

    # ── Visning ────────────────────────────────────────────────────────────

    def _set_caption(self, active: int | None, color: str):
        for i, label in enumerate(self._captions):
            style = (f"font-weight: 700; color: {color};" if i == active
                     else f"color: {theme.INK_SOFT};")
            if label.styleSheet() != style:
                label.setStyleSheet(style)

    def _set_text(self, say: str, sub: str, color: str):
        if self._say.text() != say:
            self._say.setText(say)
        if self._sub.text() != sub:
            self._sub.setText(sub)
        if color != self._look:
            self._look = color
            self._say.setStyleSheet(
                f"font-size: 36px; font-weight: 700; color: {color};")

    def _show(self, advice: Advice):
        say, sub = advice_text(advice)
        fits = say == "Passer"
        self._set_text(say, sub, theme.GREEN if fits else level_color(advice.level))
        self._meter.set_reading(Reading(advice.level, advice.position))
        self._set_caption(level_field(advice.level), level_color(advice.level))
        self._picture.set_turn(
            {Level.LOW: 1, Level.SLIGHTLY_LOW: 1, Level.HIGH: -1,
             Level.CLIPPING: -1}.get(advice.level, 0))

    def _show_error(self, say: str, sub: str):
        self._set_text(say, sub, theme.RED)
        self._meter.reset()
        self._set_caption(None, "")
        self._picture.set_turn(0)

    def done(self, result):
        """Alle veje ud (Færdig, Esc og X) går herigennem, så mikrofonen altid
        bliver sluppet, før der optages."""
        self._stop()
        super().done(result)

    def closeEvent(self, event):
        self._stop()
        super().closeEvent(event)
