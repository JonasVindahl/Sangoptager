"""Appens egne widgets: måleren med tre felter, den store optageknap, uret,
balance-skyderen, linjerne i hovedvinduet og beskedbokse med danske knapper."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from ..audio.autobalance import balance_offset_db
from ..audio.tuning import Level, Reading
from . import theme

# ── Beskedbokse ──────────────────────────────────────────────────────────────

# Qt's standardknapper (Yes/No/OK) er engelske, uanset sproget i resten af
# appen. Knapperne laves derfor selv med danske tekster; rollen bestemmer
# kun placeringen i boksen.
_BUTTON_ROLES = {
    "Ja": QMessageBox.YesRole,
    "Nej": QMessageBox.NoRole,
    "OK": QMessageBox.AcceptRole,
    "Annullér": QMessageBox.RejectRole,
    "Slet": QMessageBox.DestructiveRole,
}


def show_message(parent, title: str, text: str, *,
                 icon=QMessageBox.Information,
                 buttons: tuple[str, ...] = ("OK",),
                 default: str | None = None,
                 escape: str | None = None,
                 details: str | None = None) -> str | None:
    """Vis en modal beskedboks og returnér teksten på den knap, der blev
    trykket.

    escape er knappen, Esc og X svarer til. Uden den returneres None ved
    Esc/X, så et valg som "Slet" kun kan ske ved et udtrykkeligt klik.
    details lægges bag "Vis detaljer": teknisk tekst, som brugeren ikke skal
    forstå, men som kan læses op i telefonen.
    """
    box = QMessageBox(icon, title, text, QMessageBox.NoButton, parent)
    made = {}
    for label in buttons:
        made[label] = box.addButton(label,
                                    _BUTTON_ROLES.get(label, QMessageBox.AcceptRole))
    if default is not None:
        box.setDefaultButton(made[default])
    if escape is not None:
        box.setEscapeButton(made[escape])
    else:
        # Uden en escape-knap ignorerer QMessageBox både Esc og X. En skjult
        # knap gør dem til "ingen beslutning" i stedet
        hidden = box.addButton(QMessageBox.Cancel)
        hidden.hide()
        box.setEscapeButton(hidden)
    if details:
        box.setDetailedText(details)
        _danish_details_button(box)
    box.exec()
    clicked = box.clickedButton()
    return next((label for label, button in made.items() if button is clicked),
                None)


def _danish_details_button(box: QMessageBox) -> None:
    """Qt skriver selv "Show Details..." på knappen og skifter til "Hide
    Details..." ved hvert klik. Teksten kommer fra Qt's egne oversættelser,
    og dem har appen ikke med, så den sættes her, hver gang Qt har skiftet."""
    button = next((b for b in box.buttons()
                   if box.buttonRole(b) == QMessageBox.ActionRole), None)
    if button is None:
        return
    shown = [False]

    def relabel():
        button.setText("Skjul detaljer…" if shown[0] else "Vis detaljer…")

    def toggled():
        # Qt's egen håndtering er koblet på før denne og har allerede skiftet
        # teksten tilbage til engelsk, når vi når hertil
        shown[0] = not shown[0]
        relabel()

    button.clicked.connect(toggled)
    relabel()


# ── Små byggesten ────────────────────────────────────────────────────────────


def link_button(text: str, focus=Qt.TabFocus) -> QPushButton:
    """En knap, der ser ud som et link: til det, der sjældent bruges."""
    button = QPushButton(text)
    button.setObjectName("link")
    button.setCursor(Qt.PointingHandCursor)
    button.setFocusPolicy(focus)
    button.setAutoDefault(False)
    return button


def screen_room(widget: QWidget) -> int:
    """Så højt må et vindue være, hvis knapperne i bunden skal kunne nås: det
    ledige på skærmen uden proceslinjen og vinduets egen titellinje."""
    return widget.screen().availableGeometry().height() - 40


class Shrinkable(QScrollArea):
    """Den del af et vindue, der får en rullebjælke, når skærmen er for lav.
    Ved 175 % forstørrelse er der kun omkring 530 pixels, og før kunne Gem
    ende under skærmens kant. Ellers ser den ud som det, der er i den."""

    _MIN_HEIGHT = 90

    def __init__(self, content: QVBoxLayout, parent=None):
        super().__init__(parent)
        body = QWidget()
        body.setObjectName("plain")
        content.setContentsMargins(0, 0, 0, 0)
        body.setLayout(content)
        self.setWidget(body)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        for child in body.findChildren(QWidget):
            # Ellers måles teksterne med Qts egen skrift, til vinduet er vist
            child.ensurePolished()
            child.installEventFilter(self)

    def _sync_bar(self):
        """Qt lader en rullebjælke blive, når den først har været fremme: den
        gør teksten smallere, og så er der brug for den. Derfor afgøres det
        her, ud fra pladsen uden den."""
        needed = self.heightForWidth(self.width()) > self.height()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if needed
                                        else Qt.ScrollBarAlwaysOff)

    def resizeEvent(self, event):
        self._sync_bar()
        super().resizeEvent(event)

    def eventFilter(self, watched, event):
        result = super().eventFilter(watched, event)
        if watched is self.widget() and event.type() == QEvent.LayoutRequest:
            self._sync_bar()        # en tekst er blevet længere eller kortere
        elif event.type() == QEvent.FocusIn and watched is not self.widget():
            # Qt følger kun fokus, når det flytter inde i området. Kom det
            # udefra med Tab, stod det på en knap, der ikke kunne ses
            # (ensureWidgetVisible viser kun markøren i et tekstfelt, ikke
            # hele feltet)
            half = watched.height() // 2
            middle = watched.mapTo(self.widget(), QPoint(0, half)).y()
            self.ensureVisible(0, middle, 0, half + 12)
        return result

    def heightForWidth(self, width: int) -> int:
        layout = self.widget().layout()
        if layout.hasHeightForWidth():
            return layout.totalHeightForWidth(width)
        return layout.totalSizeHint().height()

    def sizeHint(self) -> QSize:
        width = self.widget().sizeHint().width()
        return QSize(width, self.heightForWidth(max(width, self.width())))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.widget().minimumSizeHint().width(),
                     min(self._MIN_HEIGHT, self.sizeHint().height()))


class CheckBox(QCheckBox):
    """Fluebenet tegnes her. Et stylesheet kan kun vise det som en billedfil,
    og den ville være uskarp på en skærm med forstørrelse."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        box = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option,
                                          self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(theme.ON_BLUE), 2.6, Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        painter.translate(box.x(), box.y())
        painter.scale(box.width() / 22, box.height() / 22)
        painter.drawPolyline([QPointF(5.5, 11.5), QPointF(9.5, 15.5),
                              QPointF(16.5, 7)])


class Lamp(QWidget):
    """Rund lampe. Rød ved fejl og forvrængning, ellers i tekstens farve."""

    def __init__(self, color: str = theme.RED, size: int = 14, parent=None):
        super().__init__(parent)
        self.color = color
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawEllipse(self.rect())


class ElidedLabel(QLabel):
    """Én linje, der ender på … i stedet for at skubbe til vinduet. Lange
    enhedsnavne kan læses i værktøjstippet."""

    def minimumSizeHint(self) -> QSize:
        return QSize(20, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight,
                                             self.width())
        painter.drawText(self.rect(), int(self.alignment()), text)


class InfoRow(QWidget):
    """Navn til venstre, værdi til højre: "Mikrofon    stemt i går"."""

    def __init__(self, name: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self._name = QLabel(name)
        row.addWidget(self._name)
        self._lamp = Lamp(size=12)
        self._lamp.hide()
        self._value = ElidedLabel("")
        self._value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._value, 1)
        row.addWidget(self._lamp)
        self._px = 16
        self._look = (theme.INK, False)
        self._style()

    def set_scale(self, s: float):
        self._px = round(16 * s)
        self._style()

    def _style(self):
        color, bold = self._look
        self._name.setStyleSheet(f"font-size: {self._px}px;")
        self._value.setStyleSheet(
            f"font-size: {self._px}px; color: {color};"
            f"font-weight: {700 if bold else 400};")

    def set(self, name: str, value: str, color: str = theme.INK,
            bold: bool = False, lamp: bool = False):
        if self._name.text() != name:
            self._name.setText(name)
        if self._value.text() != value:
            self._value.setText(value)
        if (color, bold) != self._look:
            # Et nyt stylesheet koster en gennemregning, så kun ved skift
            self._look = (color, bold)
            self._style()
        self._lamp.setVisible(lamp)

    @property
    def text(self) -> str:
        return f"{self._name.text()}: {self._value.text()}"

    def setToolTip(self, text: str):
        self._value.setToolTip(text)


class StatusText(QLabel):
    """Beskeder til brugeren nederst i hovedvinduet. Har altid plads til to
    linjer, så knapperne under den ikke flytter sig, når der kommer en."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._px = 16
        self.set_scale(1.0)

    def set_scale(self, s: float):
        self._px = round(16 * s)
        self.setStyleSheet(f"font-size: {self._px}px;")
        # Først nu er det temaets skrift, der måles. Med Qts egen blev der et
        # par pixels for lidt plads, og så hoppede knapperne alligevel
        self.ensurePolished()
        self.setMinimumHeight(2 * self.fontMetrics().lineSpacing() + 2)

    def showMessage(self, text: str):
        self.setText(text)

    def currentMessage(self) -> str:
        return self.text()


class TimerLabel(QWidget):
    """Uret. Cifrene i skriften er ikke lige brede, så de tegnes i hver sin
    faste kolonne. Ellers rykkede tallene til siden hvert sekund."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = "00:00"
        self._active = False
        self._px = 44
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def text(self) -> str:
        return self._text

    def setText(self, text: str):
        if text != self._text:
            self._text = text
            self.setAccessibleName(text)
            self.update()

    def set_active(self, active: bool):
        self._active = active
        self.update()

    def set_scale(self, s: float):
        self._px = round(44 * s)
        self.updateGeometry()
        self.update()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(self._px)
        return font

    def sizeHint(self) -> QSize:
        return QSize(self._px * 3, round(self._px * 1.1))

    minimumSizeHint = sizeHint

    def paintEvent(self, event):
        painter = QPainter(self)
        font = self._font()
        painter.setFont(font)
        painter.setPen(QColor(theme.INK if self._active else theme.INK_SOFT))
        metrics = QFontMetrics(font)
        digit = max(metrics.horizontalAdvance(d) for d in "0123456789")
        widths = [digit if c.isdigit() else metrics.horizontalAdvance(c) + 4
                  for c in self._text]
        x = (self.width() - sum(widths)) / 2
        for char, width in zip(self._text, widths):
            painter.drawText(QRectF(x, 0, width, self.height()),
                             Qt.AlignCenter, char)
            x += width


# ── Måleren ──────────────────────────────────────────────────────────────────

# Hvilket felt niveauet hører til. Feltet følger ordet og ikke viserens plads,
# så de to aldrig siger hver sit, når der synges lige på en grænse
_FIELD = {Level.QUIET: None, Level.LOW: 0, Level.SLIGHTLY_LOW: 0,
          Level.FITS: 1, Level.HIGH: 2, Level.CLIPPING: 2}


def level_field(level: Level) -> int | None:
    """0, 1 eller 2: det felt, der er fyldt. None, når der ikke synges."""
    return _FIELD[level]


def level_color(level: Level) -> str:
    return {Level.FITS: theme.GREEN, Level.CLIPPING: theme.RED}.get(
        level, theme.INK)


class FieldMeter(QWidget):
    """Tre felter: for lavt, passer, for højt. Feltet med stemmen er fyldt, og
    en viser står på det nøjagtige niveau. Farve kun, når den betyder noget:
    grøn = passer, rød = forvrænget."""

    _GAP = 3.0
    _ARROW = 9.0

    def __init__(self, field_height: int, parent=None):
        super().__init__(parent)
        self._base = field_height
        self._reading = Reading()
        self._shown = 0.0
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.set_scale(1.0)

    def set_scale(self, s: float):
        self.setFixedHeight(round(self._base * s + self._ARROW))

    @property
    def reading(self) -> Reading:
        return self._reading

    def set_reading(self, reading: Reading):
        if reading == self._reading and reading.level is Level.QUIET:
            return
        was_quiet = self._reading.level is Level.QUIET
        self._reading = reading
        # Viseren glider det halve af vejen hver gang, så den kan følges, men
        # den er altid inde i det felt, der er fyldt. Ellers sagde ordet ét og
        # viseren noget andet, lige når niveauet skiftede
        self._shown = self._inside(self._reading.position if was_quiet else
                                   (self._shown + self._reading.position) / 2)
        self.update()

    def reset(self):
        self.set_reading(Reading())

    def _inside(self, position: float) -> float:
        field = _FIELD[self._reading.level]
        if field is None:
            return 0.0
        margin = 0.02
        return min((field + 1) / 3 - margin, max(field / 3 + margin, position))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, self._ARROW, -0.5, -0.5)
        width = (area.width() - 2 * self._GAP) / 3
        active = _FIELD[self._reading.level]
        color = QColor(level_color(self._reading.level))
        for i in range(3):
            rect = QRectF(area.left() + i * (width + self._GAP), area.top(),
                          width, area.height())
            painter.setPen(QColor(color if i == active else theme.EDGE))
            painter.setBrush(color if i == active else QColor(theme.PANEL))
            painter.drawRoundedRect(rect, 5, 5)
        if active is None:
            return
        x = area.left() + 9 + self._shown * (area.width() - 18)
        painter.setPen(Qt.NoPen)
        # Lys kant om viseren, så den også kan ses oven på et fyldt felt
        painter.setBrush(QColor(theme.BG))
        painter.drawRect(QRectF(x - 4.5, area.top() - 1, 9, area.height() + 2))
        painter.setBrush(QColor(theme.INK))
        painter.drawRect(QRectF(x - 2.5, area.top() - 2, 5, area.height() + 2.5))
        painter.drawPolygon(QPolygonF([QPointF(x - 8, 0), QPointF(x + 8, 0),
                                       QPointF(x, self._ARROW)]))


# ── Balance ──────────────────────────────────────────────────────────────────


class _SteadySlider(QSlider):
    """Skyder der kun flyttes med vilje: træk og piletaster.

    Den ægte log viste balancen hoppe præcis ét hjulhak ad gangen, uden at
    brugeren havde rørt den med vilje: musehjulet rammer skyderen, når man
    scroller hen over vinduet. Home/End og PageUp/PageDown flytter 10-100
    trin på én gang og er lige så lette at ramme ved et uheld.
    """

    _JUMP_KEYS = (Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown)

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() in self._JUMP_KEYS:
            event.ignore()
            return
        super().keyPressEvent(event)


class BalanceSlider(QWidget):
    """Lydbalancen fra Melodi til Stemme. Værdi 0..1 (1 = kun stemme).

    Med auto=True måler mixet selv, hvor højt der synges i forhold til
    melodien (audio/autobalance.py), og skyderen er finjustering omkring det:
    midten er præcis det, auto fandt."""

    # Under så mange dB fra midten hedder det "lidt"
    _LITTLE_DB = 3.0

    def __init__(self, value: float = 0.5, parent=None, auto: bool = False):
        super().__init__(parent)
        self.auto = auto
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        header = QHBoxLayout()
        header.addWidget(QLabel("Melodi"), 1)
        self._value_label = QLabel("")
        self._value_label.setObjectName("strong")
        header.addWidget(self._value_label)
        right = QLabel("Stemme")
        right.setAlignment(Qt.AlignRight)
        header.addWidget(right, 1)
        outer.addLayout(header)

        self._slider = _SteadySlider(Qt.Horizontal)
        self._slider.setAccessibleName("Lydbalance mellem melodi og stemme")
        self._slider.setMinimumHeight(30)
        self._slider.setRange(0, 100)
        # round, ikke int: 0.29 * 100 er 28.999..., som int() gør til 28
        self._slider.setValue(round(value * 100))
        self._slider.valueChanged.connect(self._update_label)
        outer.addWidget(self._slider)
        self._update_label()

    def _update_label(self):
        self._value_label.setText(self._text(self._slider.value()))

    def _text(self, voice: int) -> str:
        # Helt ude er et bevidst valg, som auto ikke rører (apply_shift)
        if voice <= 0:
            return "Kun melodi"
        if voice >= 100:
            return "Kun stemme"
        if voice == 50:
            return "Auto" if self.auto else "Lige meget"
        offset = balance_offset_db(voice / 100.0)
        text = ("mere stemme" if offset > 0 else "mere melodi")
        if abs(offset) < self._LITTLE_DB:
            text = "lidt " + text
        return f"Auto, {text}" if self.auto else text.capitalize()

    @property
    def value(self) -> float:
        return self._slider.value() / 100.0

    def set_value(self, value: float):
        self._slider.setValue(round(min(1.0, max(0.0, value)) * 100))

    @property
    def valueChanged(self):
        return self._slider.valueChanged


# ── Optage-knap ──────────────────────────────────────────────────────────────


class RecordButton(QPushButton):
    """Den store knap. Blå, når den starter en optagelse; mens der optages, er
    den lys med en rød lampe. Den røde flade fra før v1.19.0 lignede en fejl
    og stod i vejen for, at rød kan betyde "forvrænget"."""

    _STATES = {
        "idle":      ("Optag", theme.BLUE, theme.BLUE_HOVER, theme.ON_BLUE),
        "recording": ("Stop", theme.PANEL, theme.HOVER, theme.INK),
        "resolve":   ("Gem eller slet", theme.PANEL, theme.HOVER, theme.INK),
        "busy":      ("Gemmer…", theme.BG, theme.BG, theme.INK_SOFT),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.set_state("idle")

    def set_state(self, state: str):
        self.state = state
        self.setEnabled(state != "busy")
        self.setAccessibleName(self._STATES[state][0])
        self.update()

    def paintEvent(self, event):
        label, color, hover, text_color = self._STATES[self.state]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        over = self.underMouse() and self.isEnabled()
        painter.setPen(Qt.NoPen if self.state == "idle" else QColor(theme.LINE))
        painter.setBrush(QColor(hover if over else color))
        painter.drawRoundedRect(rect, theme.RADIUS, theme.RADIUS)

        # Skriften følger knappens højde, så knappen kan vokse med vinduet
        font = QFont(self.font())
        font.setPixelSize(round(min(44.0, max(26.0, rect.height() * 0.25))))
        font.setBold(True)
        painter.setFont(font)
        text_w = QFontMetrics(font).horizontalAdvance(label)
        lamp = font.pixelSize() * 0.68 if self.state == "recording" else 0.0
        gap = lamp * 0.7
        x = rect.center().x() - (text_w + lamp + gap) / 2
        if lamp:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.RED))
            painter.drawEllipse(QRectF(x, rect.center().y() - lamp / 2, lamp, lamp))
            x += lamp + gap
        painter.setPen(QColor(text_color))
        painter.drawText(QRectF(x, rect.top(), text_w + 4, rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, label)
