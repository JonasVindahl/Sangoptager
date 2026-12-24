"""Dialogen efter Stop: navngiv og Gem — eller Slet. Med lydbalance, prøvelyt
og besked, hvis noget gik galt under optagelsen."""

from __future__ import annotations

import os
import threading
from typing import Callable, NamedTuple

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtWidgets import (
    QCompleter,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..audio.capture import SILENCE_PEAK, RecordingResult
from ..audio.mixdown import MixdownCancelled, mixdown
from ..library import sanitize_title
from ..logsetup import log
from ..settings import temp_recording_dir
from . import theme
from .dates import duration_text
from .widgets import (
    BalanceSlider,
    Lamp,
    Shrinkable,
    link_button,
    screen_room,
    show_message,
)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAS_AUDIO = True
except ImportError:  # QtMultimedia mangler — skjul blot prøvelyt-knappen
    HAS_AUDIO = False

# Så mange sekunders stilhed til sidst i melodisporet udløser en advarsel om,
# at lyden kan være skiftet til en anden enhed midt i sangen. Rundhåndet, så
# et normalt outro/fade aldrig giver falsk alarm.
LOOP_TAIL_SILENCE_S = 20.0

# Så meget udfyldt stilhed i melodisporet er værd at nævne før der gemmes.
# Sporet er tidsmæssigt korrekt, men så lange pauser betyder som regel, at
# videoen hakkede eller blev sat på pause.
BIG_GAP_S = 2.0

# Så mange steder skal stemmen være skåret af, før der advares. Til og med
# v1.18.0 skulle der være klip i et helt sekund, og det nåede ingen af syv
# rigtige, forvrængede sange: de havde 0,1-0,7 sekund, for hvert klip varer kun
# et øjeblik. Målingen tager fejl højst to gange i en sang, så to er ikke nok
CLIPPING_SPOTS = 3

# Prøvelyt-tråde, som dialogen har måttet slippe, fordi mixet ikke lod sig
# stoppe i tide. En QThread, der destrueres mens den kører, river hele
# processen ned, så referencen holdes her, til tråden selv er færdig.
_orphaned_workers: set = set()


class _PreviewWorker(QThread):
    # Stien til prøvelyt-filen og mixets måletal (se mixdown's measured)
    done = Signal(str, object)
    failed = Signal(str)

    def __init__(self, result: RecordingResult, balance: float, normalize: bool,
                 auto: bool, parent=None):
        super().__init__(parent)
        self._result = result
        self._balance = balance
        self._normalize = normalize
        self._auto = auto
        self.cancel = threading.Event()

    def run(self):
        try:
            path = os.path.join(temp_recording_dir(), "preview.mp3")
            measured: dict = {}
            mixdown(self._result.mic_path, self._result.loop_path, path,
                    self._balance, self._normalize, cancel=self.cancel,
                    measured=measured, auto=self._auto)
            self.done.emit(path, measured)
        except MixdownCancelled:
            log.info("Prøvelyt-mix afbrudt, fordi dialogen blev lukket")
        except Exception as exc:
            log.exception("Prøvelyt fejlede")
            self.failed.emit(str(exc))


def _auto_hint_text(measured: dict) -> str | None:
    """Hvad auto-balancen gjorde ved prøvelyt-mixet. None, når auto ikke
    målte noget (slået fra, kun ét spor, eller skyderen helt ude)."""
    if "auto_shift_db" not in measured:
        return None
    shift = measured["auto_shift_db"]
    if shift is None:
        return "Auto kunne ikke måle sangen, så balancen følger skyderen."
    # Under en halv dB kan ingen høre forskel. Tallet står i loggen
    if abs(shift) < 0.5:
        return "Auto: stemmen lå allerede rigtigt i forhold til melodien."
    way = "op" if shift > 0 else "ned"
    return f"Auto har skruet stemmen {way}, så den passer til melodien."


class Notice(NamedTuple):
    """En besked om optagelsen. serious: sangen har fejl, der kan høres, eller
    et spor mangler. Så er lampen rød."""

    text: str
    serious: bool = True
    clipped: bool = False   # stemmen blev forvrænget: tilbyd at stemme


class SaveDialog(QDialog):
    """Returnerer via .result_action: ('save', titel, balance) eller
    ('delete',).

    on_tune åbner stemningen af mikrofonen og returnerer True, når den er
    stemt. Uden den vises knappen til det ikke."""

    def __init__(self, result: RecordingResult, balance: float, normalize: bool,
                 titles: list[str] | None = None, parent=None,
                 auto: bool = False,
                 on_tune: Callable[[], bool] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Gem sangen")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(400)
        self.result_action: tuple | None = None
        self._result = result
        self._normalize = normalize
        self._player = None
        self._audio_out = None
        self._preview_worker: _PreviewWorker | None = None
        self._preview_path: str | None = None
        # Balancen, prøvelyt-filen blev mixet med, og mixets måletal, når det
        # er færdigt
        self._preview_key: float | None = None
        self._preview_measured: dict | None = None
        self._leaving = False   # sat, når dialogen er på vej ud
        self._tuning = False    # sat, mens mikrofonen stemmes herfra
        self._auto = auto
        self._on_tune = on_tune

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(16)

        heading = QLabel("Hvad hedder sangen?")
        heading.setObjectName("heading")
        layout.addWidget(heading)

        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText("Sangens navn")
        self._title_edit.setAccessibleName("Sangens navn")
        if titles:
            completer = QCompleter(titles, self._title_edit)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            self._title_edit.setCompleter(completer)
        layout.addWidget(self._title_edit)

        warnings = self._warnings()
        if warnings:
            notices = QVBoxLayout()
            notices.setSpacing(16)
            for notice in warnings:
                notices.addLayout(self._notice_row(notice))
            layout.addWidget(Shrinkable(notices))

        self._balance = BalanceSlider(balance, auto=auto)
        self._balance.valueChanged.connect(self._sync_auto_hint)
        # Hvad auto gjorde, vises efter prøvelyt, så man kan høre og se det
        self._auto_hint = QLabel("")
        self._auto_hint.setObjectName("muted")
        self._auto_hint.setWordWrap(True)
        self._auto_hint.hide()
        if result.loop_path is not None:
            layout.addWidget(self._balance)
            layout.addWidget(self._auto_hint)

        length = QLabel(duration_text(result.duration))
        length.setObjectName("muted")
        layout.addWidget(length)

        if HAS_AUDIO:
            self._listen_btn = QPushButton("Lyt først")
            self._listen_btn.setAutoDefault(False)
            self._listen_btn.setToolTip(
                "Hør sangen med den valgte balance, før du gemmer"
            )
            self._listen_btn.clicked.connect(self._on_listen)
            layout.addWidget(self._listen_btn)
        else:
            self._listen_btn = None

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        delete_btn = QPushButton("Slet")
        delete_btn.setAutoDefault(False)
        delete_btn.clicked.connect(self._on_delete)
        buttons.addWidget(delete_btn)
        save_btn = QPushButton("Gem")
        save_btn.setObjectName("primary")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        buttons.addWidget(save_btn, 1)
        layout.addLayout(buttons)

        # Enter i titelfeltet rammer Gem, fordi den er standardknappen. Var
        # feltets returnPressed også koblet på, blev der gemt to gange, og
        # "Mangler navn" kom frem to gange i træk
        self._title_edit.setFocus()

        # Kun bredden må trækkes — højden følger indholdet
        self._fit_height()

    # ── Advarsler ──────────────────────────────────────────────────────────

    def _notice_row(self, notice: Notice) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        lamp = QVBoxLayout()
        lamp.setContentsMargins(0, 4, 0, 0)
        lamp.addWidget(Lamp(theme.RED if notice.serious else theme.INK_SOFT))
        lamp.addStretch(1)
        row.addLayout(lamp)
        words = QVBoxLayout()
        words.setSpacing(0)
        text = QLabel(notice.text)
        text.setWordWrap(True)
        words.addWidget(text)
        if notice.clipped and self._on_tune is not None:
            button = link_button("Stem mikrofonen")
            line = QHBoxLayout()
            line.addWidget(button)
            line.addStretch(1)
            words.addLayout(line)
            button.clicked.connect(lambda: self._tune(button, text))
        row.addLayout(words, 1)
        return row

    def _tune(self, button: QPushButton, text: QLabel):
        self._stop_playback()       # ellers stemmes der efter højttaleren
        self._tuning = True
        try:
            tuned = self._on_tune()
        finally:
            self._tuning = False
        if tuned:
            text.setText("Stemmen blev forvrænget i denne sang. Mikrofonen er "
                         "stemt til den næste.")
            button.hide()
            self._fit_height()

    def _warnings(self) -> list[Notice]:
        """Alt der er værd at vide, før der gemmes. Måletallene mangler på en
        optagelse gendannet efter et crash — så springes de tjek over."""
        mic, loop = self._result.mic, self._result.loop
        warnings = []
        if self._result.disk_failed:
            warnings.append(Notice(
                "Disken svigtede under optagelsen, så sangen kan være "
                "afkortet. Lyt den igennem, før du gemmer."
            ))
        if mic is not None and mic.rms_peak < SILENCE_PEAK:
            warnings.append(Notice(
                "Stemmen var meget lav eller helt stille under optagelsen. "
                "Tjek mikrofonen, før du gemmer."
            ))
        elif mic is not None and mic.clipped_spots >= CLIPPING_SPOTS:
            # Toppene er skåret af i mikrofonen: hørbar forvrængning, som
            # hverken balancen eller normaliseringen kan rette op på bagefter.
            #
            # Til og med v1.18.0 var rådet at skrue ned for mikrofonens niveau
            # i Windows. Men det er en digital dæmpning efter mikrofonen: den
            # gør lyden svagere og fjerner ikke forvrængningen. Det skal ske
            # på mikrofonens egen MIC-knap, og det er dét, stemningen gør.
            #
            # En stemt mikrofon giver en svagere stemme mod melodien. Med
            # Auto retter mixet det selv; uden skal balancen flyttes med, og
            # det råd manglede i v1.16.0
            advice = "Stem mikrofonen før næste sang."
            if loop is not None and not self._auto:
                advice = ("Stem mikrofonen før næste sang, og flyt så "
                          "lydbalancen mod Stemme.")
            warnings.append(Notice(
                f"Stemmen blev forvrænget {mic.clipped_spots} steder i "
                "sangen. "
                + advice, clipped=True))
        if loop is not None and loop.rms_peak < SILENCE_PEAK:
            warnings.append(Notice(
                "Melodien var næsten stille. Spillede musikken på PC'en?"
            ))
        elif loop is not None and loop.tail_silence >= LOOP_TAIL_SILENCE_S \
                and self._result.duration > LOOP_TAIL_SILENCE_S * 2:
            # Melodien havde signal, men forsvandt undervejs — typisk fordi
            # lyden skiftede til en anden enhed (Bluetooth-hovedtelefoner)
            warnings.append(Notice(
                f"Melodien forsvandt de sidste {int(loop.tail_silence)} "
                "sekunder. Skiftede lyden til en anden højttaler undervejs?"
            ))
        if loop is not None and loop.gaps and loop.gaps.seconds >= BIG_GAP_S:
            warnings.append(Notice(
                f"Melodien tav i alt {loop.gaps.seconds:.0f} sekunder "
                "undervejs. Spillede videoen uafbrudt? Lyt sangen igennem.",
                serious=False))
        if self._result.overflows > 0:
            warnings.append(Notice(
                "Der kan være små hak i optagelsen, fordi PC'en havde travlt. "
                "Lyt den igennem, før du gemmer.", serious=False))
        if warnings:
            log.warning("Advarsel ved gem: %s",
                        "; ".join(w.text for w in warnings))
        return warnings

    # ── Prøvelyt ───────────────────────────────────────────────────────────

    def _on_listen(self):
        if self._player is not None and \
                self._player.playbackState() == QMediaPlayer.PlayingState:
            self._stop_playback()
            return

        key = self._current_key()
        if self._preview_path and self._preview_key == key:
            self._play(self._preview_path)
            return

        self._listen_btn.setEnabled(False)
        self._listen_btn.setText("Mixer…")
        self._preview_worker = _PreviewWorker(
            self._result, key, self._normalize, self._auto, self
        )
        self._preview_key = key
        self._preview_measured = None
        self._sync_auto_hint()
        self._preview_worker.done.connect(self._preview_ready)
        self._preview_worker.failed.connect(self._preview_failed)
        self._preview_worker.start()

    def _preview_ready(self, path: str, measured: dict):
        if self._leaving:
            return      # mixet blev færdigt lige som dialogen lukkede
        self._preview_path = path
        self._preview_measured = measured
        self._listen_btn.setEnabled(True)
        self._listen_btn.setText("Lyt først")
        self._sync_auto_hint()
        if not self._tuning:
            # Et mix, der blev bestilt før stemningen, må ikke begynde at
            # spille ind i mikrofonen. Det ligger klar til næste tryk
            self._play(path)

    def _current_key(self) -> float:
        return self._balance.value

    def _sync_auto_hint(self, *_):
        """Teksten om, hvad Auto gjorde, hører til det mix, man hørte. Den
        vises kun, når skyderen står, som da der blev mixet, og kommer igen,
        når den stilles tilbage, eller mixet afspilles igen."""
        text = None
        if self._preview_measured is not None \
                and self._preview_key == self._current_key():
            text = _auto_hint_text(self._preview_measured)
        shown = not self._auto_hint.isHidden()
        if text:
            self._auto_hint.setText(text)
        if bool(text) != shown:
            self._auto_hint.setVisible(bool(text))
            self._fit_height()

    def _fit_height(self):
        """Kun bredden må trækkes, højden følger indholdet. Med ombrudt tekst
        afhænger højden af bredden, så den regnes ud fra den aktuelle."""
        lay = self.layout()
        lay.activate()
        height = (lay.totalHeightForWidth(self.width())
                  if lay.hasHeightForWidth() else self.sizeHint().height())
        self.setFixedHeight(min(height, screen_room(self)))

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_height()      # først nu er det kendt, hvilken skærm det er

    def _preview_failed(self, message: str):
        if self._leaving:
            return
        self._listen_btn.setEnabled(True)
        self._listen_btn.setText("Lyt først")
        self._preview_key = None
        self._preview_measured = None
        self._sync_auto_hint()
        show_message(self, "Prøvelyt",
                     "Prøvelyt kunne ikke laves. Du kan stadig gemme sangen.",
                     icon=QMessageBox.Warning, details=message)

    def _play(self, path: str):
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio_out = QAudioOutput(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.playbackStateChanged.connect(self._playback_changed)
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    def _playback_changed(self, state):
        if self._listen_btn is None:
            return
        if state == QMediaPlayer.PlayingState:
            self._listen_btn.setText("Stop")
        else:
            self._listen_btn.setText("Lyt først")

    def _stop_playback(self):
        if self._player is not None:
            self._player.stop()
            # Frigiv filhåndtaget, ellers kan temp-mappen ikke ryddes på Windows
            self._player.setSource(QUrl())

    # ── Gem/Slet ───────────────────────────────────────────────────────────

    def _on_save(self):
        title = sanitize_title(self._title_edit.text())
        if not title:
            show_message(self, "Mangler navn", "Skriv sangens navn først.",
                         icon=QMessageBox.Warning)
            self._title_edit.setFocus()
            return
        self._finish(("save", title, self._balance.value))

    def _on_delete(self):
        answer = show_message(
            self, "Slet optagelse",
            "Er du sikker på, at optagelsen skal slettes?",
            icon=QMessageBox.Question, buttons=("Slet", "Behold"),
            default="Behold", escape="Behold",
        )
        if answer == "Slet":
            self._finish(("delete",))

    # Så længe ventes der på et prøvelyt-mix, der er bedt om at stoppe.
    # Annulleringen dræber ffmpeg straks, så normalt går der millisekunder.
    _PREVIEW_WAIT_MS = 5000

    def _release_preview(self):
        """Stop afspilningen og vent mixer-tråden ud — en QThread må ikke
        destrueres mens den kører, og filhåndtaget skal slippes, før
        temp-mappen kan ryddes på Windows.

        Tidligere ventede den blot op til 15 sekunder på, at mixet blev
        færdigt af sig selv. Et normaliseret mix af en lang sang tager
        længere, og så blev tråden nedlagt alligevel (proces-abort). Nu
        annulleres mixet først, og ventetiden er kort.
        """
        self._leaving = True
        self._stop_playback()
        worker = self._preview_worker
        if worker is None or not worker.isRunning():
            return
        worker.cancel.set()
        if worker.wait(self._PREVIEW_WAIT_MS):
            return
        # Mixet lod sig ikke stoppe. Hellere lade tråden køre færdig for sig
        # selv end at fryse dialogen eller nedlægge den kørende tråd
        log.warning("Prøvelyt-mixet stoppede ikke inden for %d ms. "
                    "Tråden får lov at køre færdig", self._PREVIEW_WAIT_MS)
        for signal in (worker.done, worker.failed):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
        worker.setParent(None)
        _orphaned_workers.add(worker)
        # Qt sletter tråden i hovedtråden, når den er færdig; først da må
        # referencen slippes
        worker.finished.connect(worker.deleteLater)
        worker.destroyed.connect(lambda: _orphaned_workers.discard(worker))
        self._preview_worker = None

    def _finish(self, action: tuple):
        self._release_preview()
        self.result_action = action
        self.accept()

    def reject(self):
        """Esc går samme vej som X. Uden dette sprang Esc _release_preview
        over, og dialogen blev nedlagt med prøvelyt-tråden kørende."""
        self._release_preview()
        if self.result_action is None:
            self.result_action = ("keep",)
        super().reject()

    def closeEvent(self, event):
        self._release_preview()
        # Luk med X = behold intet valg; hovedvinduet spørger igen næste gang
        if self.result_action is None:
            self.result_action = ("keep",)
        event.accept()
