"""Optagelser: listen over det, der er optaget, og rapporten om en dårlig
optagelse. Selve rapporten laves i report.py."""

from __future__ import annotations

import datetime
import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..logsetup import log
from ..rawarchive import Recording, iter_recordings
from ..report import REASONS, read_reply, write_report
from . import theme
from .dates import day_text, size_text
from .widgets import CheckBox, ElidedLabel, link_button

# Så mange vises ad gangen. Arkivet kan rumme tusinder af sange
_PAGE = 20


def _when_text(rec: Recording) -> str:
    # "kl." skal med: "i dag 15.12" ligner en dato i december
    text = f"{day_text(rec.when.date())} kl. {rec.when:%H.%M}"
    if rec.unsaved:
        text += ", ikke gemt"
    if rec.reported:
        try:
            day = datetime.date.fromisoformat(rec.reported)
            text += f", rapporteret {day_text(day)}"
        except ValueError:
            text += ", rapporteret"
    return text


class RecordingsDialog(QDialog):
    def __init__(self, output_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Optagelser")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(420)
        self.resize(440, 480)
        self._output_dir = output_dir

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 16, 0, 10)
        layout.setSpacing(12)
        self._recordings = iter_recordings()
        # Altid én foran, så det vides, om der er flere at vise
        self._next = next(self._recordings, None)
        intro = QLabel("Lød en sang forkert, så tryk på Rapportér."
                       if self._next else
                       "Der er ingen optagelser endnu.")
        intro.setWordWrap(True)
        intro.setContentsMargins(20, 0, 20, 0)
        layout.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("plain")
        self._list = QVBoxLayout(body)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(0)
        self._list.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        self._more = link_button("Vis ældre")
        self._more.clicked.connect(self._show_more)
        row = QHBoxLayout()
        row.setContentsMargins(20, 0, 20, 0)
        row.addWidget(self._more)
        row.addStretch(1)
        layout.addLayout(row)
        self._show_more()
        self._more.setVisible(self._next is not None)

    def _show_more(self):
        for _ in range(_PAGE):
            if self._next is None:
                break
            self._list.insertWidget(self._list.count() - 1,
                                    self._row(self._next))
            self._next = next(self._recordings, None)
        # Bliver stående uden at kunne trykkes på, så listen ikke hopper
        self._more.setEnabled(self._next is not None)

    def _row(self, rec: Recording) -> QWidget:
        row = QWidget()
        row.setObjectName("songRow")
        row.setAttribute(Qt.WA_StyledBackground)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(20, 9, 20, 9)
        layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(1)
        title = ElidedLabel(rec.title)
        title.setObjectName("strong")
        title.setToolTip(rec.title)
        words.addWidget(title)
        when = ElidedLabel(_when_text(rec))
        when.setObjectName("muted")
        words.addWidget(when)
        reply = read_reply(rec, self._output_dir)
        if reply:
            answer = QLabel(f"Svar fra Jonas: {reply}")
            answer.setTextFormat(Qt.PlainText)
            answer.setWordWrap(True)
            words.addWidget(answer)
        layout.addLayout(words, 1)
        button = QPushButton("Rapportér")
        button.setAutoDefault(False)
        button.setAccessibleName(f"Rapportér {rec.title}")
        button.clicked.connect(lambda: self._report(rec, when))
        layout.addWidget(button)
        return row

    def _report(self, rec: Recording, when: QLabel):
        dialog = ReportDialog(rec, self._output_dir, self)
        dialog.exec()
        if dialog.sent:
            today = datetime.date.today().isoformat()
            when.setText(_when_text(Recording(
                rec.path, rec.title, rec.when, rec.unsaved, today)))


class _ReportWorker(QThread):
    """Kopierer i baggrunden: sync-mappen kan ligge på et langsomt drev."""

    ok = Signal()
    failed = Signal(str)

    def __init__(self, rec: Recording, reasons: list[str], note: str,
                 output_dir: str, parent=None):
        super().__init__(parent)
        self._args = (rec, reasons, note, output_dir)

    def run(self):
        try:
            write_report(*self._args)
        except Exception as exc:
            log.exception("Rapporten fejlede")
            self.failed.emit(str(exc))
        else:
            self.ok.emit()


class ReportDialog(QDialog):
    """Sat .sent, når rapporten ligger i sync-mappen."""

    def __init__(self, rec: Recording, output_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rapportér dårlig optagelse")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(400)
        self.sent = False
        self._rec = rec
        self._output_dir = output_dir
        self._worker: _ReportWorker | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        self._pages = QStackedWidget()
        outer.addWidget(self._pages)
        self._pages.addWidget(self._form())
        self._pages.addWidget(self._receipt())

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setObjectName("plain")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        return page, layout

    def _form(self) -> QWidget:
        page, layout = self._page()
        title = QLabel(self._rec.title)
        title.setObjectName("heading")
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addSpacing(8)
        question = QLabel("Hvad var galt?")
        question.setObjectName("strong")
        layout.addWidget(question)
        self._checks = [CheckBox(reason) for reason in REASONS]
        for check in self._checks:
            layout.addWidget(check)
        layout.addSpacing(6)
        self._note = QLineEdit()
        self._note.setPlaceholderText("Skriv evt. mere")
        self._note.setAccessibleName("Skriv evt. mere")
        self._note.setMaxLength(500)
        layout.addWidget(self._note)
        layout.addSpacing(6)
        self._info = QLabel(f"Sang og rå spor følger med, "
                            f"ca. {size_text(self._size())}.")
        self._info.setObjectName("muted")
        self._info.setWordWrap(True)
        layout.addWidget(self._info)
        layout.addStretch(1)
        layout.addSpacing(8)
        self._send = QPushButton("Send til Jonas")
        self._send.setObjectName("primary")
        self._send.setDefault(True)
        self._send.clicked.connect(self._on_send)
        layout.addWidget(self._send)
        return page

    def _receipt(self) -> QWidget:
        page, layout = self._page()
        title = QLabel("Rapporten er gemt")
        title.setObjectName("heading")
        layout.addWidget(title)
        text = QLabel("Den når frem til Jonas, når PC'en er på nettet. Når "
                      "Jonas svarer, står svaret ud for sangen under "
                      "Optagelser.")
        text.setWordWrap(True)
        layout.addWidget(text)
        layout.addSpacing(8)
        song = QLabel(self._rec.title)
        song.setObjectName("muted")
        song.setTextFormat(Qt.PlainText)
        song.setWordWrap(True)
        layout.addWidget(song)
        self._chosen = QLabel("")
        self._chosen.setObjectName("muted")
        self._chosen.setWordWrap(True)
        layout.addWidget(self._chosen)
        layout.addStretch(1)
        close = QPushButton("Færdig")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        self._close_btn = close
        layout.addWidget(close)
        return page

    def _size(self) -> int:
        """Det, der bliver lagt i sync-mappen. MP3'en er ikke med i arkivets
        størrelse, og den fylder 40 KB i sekundet ved 320 kbps."""
        try:
            return self._rec.size + os.path.getsize(
                self._rec.info.get("destination") or "")
        except (OSError, TypeError):
            return self._rec.size

    def _on_send(self):
        if self._worker is not None:
            return
        reasons = [c.text() for c in self._checks if c.isChecked()]
        note = self._note.text().strip()
        if not reasons and not note:
            self._say("Sæt et kryds, eller skriv, hvad der var galt.")
            return
        self._send.setEnabled(False)
        self._send.setText("Gemmer…")
        self._chosen.setText("\n".join(reasons))
        self._worker = _ReportWorker(self._rec, reasons, note,
                                     self._output_dir, self)
        self._worker.ok.connect(self._on_ok)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _say(self, text: str):
        self._info.setText(text)
        self._info.setStyleSheet(f"color: {theme.RED};")

    def _on_ok(self):
        self._release()
        self.sent = True
        self._pages.setCurrentIndex(1)
        self._close_btn.setDefault(True)
        self._close_btn.setFocus()

    def _on_failed(self, _message: str):
        self._release()
        self._send.setEnabled(True)
        self._send.setText("Prøv igen")
        self._say("Rapporten kunne ikke gemmes. Se, om sync-mappen under "
                  "Indstillinger findes, og prøv igen.")

    def _release(self):
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.wait()
            worker.deleteLater()

    def reject(self):
        # En kørende QThread må ikke nedlægges, så vinduet venter på kopien
        if self._worker is None:
            super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            event.ignore()
            return
        super().closeEvent(event)
