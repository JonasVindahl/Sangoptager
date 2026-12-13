"""Dialogen efter Stop: navngiv og Gem — eller Slet. Med prøvelyt og
advarsel, hvis et af sporene var nær-stille under optagelsen."""

from __future__ import annotations

import os
import threading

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
from .widgets import BalanceSlider, show_message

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

# Så meget klippet lyd udløser en advarsel. Klip tælles pr. buffer (23 ms), så
# en enkelt hård konsonant koster allerede et par tiendedele — grænsen skal
# ligge højt nok til, at kun hørbar forvrængning når frem til brugeren.
CLIPPING_S = 1.0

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
    if abs(shift) < 0.05:
        return "Auto: stemmen lå allerede rigtigt i forhold til melodien."
    amount = f"{abs(shift):.1f}".replace(".", ",")
    way = "op" if shift > 0 else "ned"
    return f"Auto har skruet stemmen {amount} dB {way} i forhold til melodien."


class SaveDialog(QDialog):
    """Returnerer via .result_action: ('save', titel, balance, auto) eller
    ('delete',)."""

    def __init__(self, result: RecordingResult, balance: float, normalize: bool,
                 titles: list[str] | None = None, parent=None,
                 auto: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Gem optagelse")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(380)
        self.result_action: tuple | None = None
        self._result = result
        self._normalize = normalize
        self._player = None
        self._audio_out = None
        self._preview_worker: _PreviewWorker | None = None
        self._preview_path: str | None = None
        # (balance, auto) som prøvelyt-filen blev mixet med, og mixets
        # måletal, når det er færdigt
        self._preview_key: tuple | None = None
        self._preview_measured: dict | None = None
        self._leaving = False   # sat, når dialogen er på vej ud
        self._auto_at_start = auto

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        mins, secs = divmod(int(result.duration), 60)
        info = QLabel(f"Optagelse på {mins:02d}:{secs:02d} — hvad hedder sangen?")
        layout.addWidget(info)

        for warning in self._warnings():
            banner = QLabel(f"⚠  {warning}")
            banner.setWordWrap(True)
            banner.setStyleSheet(
                f"background: rgba(245, 165, 36, 0.14); color: {theme.AMBER};"
                f"border: 1px solid {theme.AMBER}; border-radius: 8px;"
                "padding: 8px 10px; font-weight: 600;"
            )
            layout.addWidget(banner)

        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText("Sangens navn…")
        font = self._title_edit.font()
        font.setPointSize(font.pointSize() + 4)
        self._title_edit.setFont(font)
        if titles:
            completer = QCompleter(titles, self._title_edit)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            self._title_edit.setCompleter(completer)
        layout.addWidget(self._title_edit)

        self._balance = BalanceSlider(balance, auto=auto)
        self._balance.autoChanged.connect(self._sync_auto_hint)
        self._balance.valueChanged.connect(self._sync_auto_hint)
        # Hvad auto gjorde, vises efter prøvelyt, så man kan høre og se det
        self._auto_hint = QLabel("")
        self._auto_hint.setObjectName("hintLabel")
        self._auto_hint.setWordWrap(True)
        self._auto_hint.hide()
        if result.loop_path is not None:
            layout.addWidget(self._balance)
            layout.addWidget(self._auto_hint)

        buttons = QHBoxLayout()
        delete_btn = QPushButton("Slet optagelse")
        delete_btn.setObjectName("danger")
        delete_btn.clicked.connect(self._on_delete)
        buttons.addWidget(delete_btn)
        buttons.addStretch(1)

        if HAS_AUDIO:
            self._listen_btn = QPushButton("▶  Lyt")
            self._listen_btn.setToolTip(
                "Hør mixet med den valgte balance, før du gemmer"
            )
            self._listen_btn.clicked.connect(self._on_listen)
            buttons.addWidget(self._listen_btn)
        else:
            self._listen_btn = None

        save_btn = QPushButton("Gem")
        save_btn.setObjectName("primary")
        save_btn.setDefault(True)
        save_btn.setMinimumWidth(110)
        save_btn.clicked.connect(self._on_save)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)

        self._title_edit.returnPressed.connect(self._on_save)
        self._title_edit.setFocus()

        # Kun bredden må trækkes — højden følger indholdet
        self.setFixedHeight(self.sizeHint().height())

    # ── Advarsler ──────────────────────────────────────────────────────────

    def _warnings(self) -> list[str]:
        """Alt der er værd at vide, før der gemmes. Måletallene mangler på en
        optagelse gendannet efter et crash — så springes de tjek over."""
        mic, loop = self._result.mic, self._result.loop
        warnings = []
        if self._result.disk_failed:
            warnings.append(
                "Disken svigtede under optagelsen, så sangen kan være "
                "afkortet. Lyt den igennem, før du gemmer."
            )
        if mic is not None and mic.rms_peak < SILENCE_PEAK:
            warnings.append(
                "Stemmen var meget lav eller helt stille under optagelsen — "
                "tjek mikrofonen, før du gemmer."
            )
        elif mic is not None and mic.clipped_seconds >= CLIPPING_S:
            # Sample-værdier i loftet: hørbar forvrængning, som hverken
            # balancen eller normaliseringen kan rette op på bagefter.
            #
            # Rådet om balancen kom til efter v1.16.0: appen måler ikke de to
            # spor mod hinanden, så da der blev skruet ned for mikrofonen,
            # blev stemmen tilsvarende lavere i den færdige fil. Advarslen
            # var rigtig, men rådet var kun halvt.
            #
            # Med auto-balance (v1.18.0) retter mixet selv forholdet. Så ville
            # rådet om at flytte skyderen give for meget stemme
            if loop is None:
                advice = ""     # kun stemmen er optaget: ingen balance
            elif self._auto_at_start:
                advice = ("Auto-balancen lægger stemmen på plads over "
                          "melodien igen: tryk Lyt for at høre det, før du "
                          "gemmer.")
            else:
                advice = ("Stemmen bliver så lavere i forhold til melodien: "
                          "flyt lydbalancen mod Stemme, og tryk Lyt for at "
                          "høre forholdet, før du gemmer.")
            warnings.append(
                f"Stemmen var så kraftig, at lyden blev forvrænget i "
                f"{mic.clipped_seconds:.0f} sekunder. Syng lidt længere fra "
                "mikrofonen, eller skru ned for mikrofonens niveau."
                + (f" {advice}" if advice else "")
            )
        if loop is not None and loop.rms_peak < SILENCE_PEAK:
            warnings.append(
                "Melodien var næsten stille — spillede musikken på PC'en?"
            )
        elif loop is not None and loop.tail_silence >= LOOP_TAIL_SILENCE_S \
                and self._result.duration > LOOP_TAIL_SILENCE_S * 2:
            # Melodien havde signal, men forsvandt undervejs — typisk fordi
            # lyden skiftede til en anden enhed (Bluetooth-hovedtelefoner)
            warnings.append(
                f"Melodien forsvandt de sidste {int(loop.tail_silence)} "
                "sekunder — skiftede lyden til en anden højttaler undervejs?"
            )
        if loop is not None and loop.gaps and loop.gaps.seconds >= BIG_GAP_S:
            warnings.append(
                f"Melodien tav i alt {loop.gaps.seconds:.0f} sekunder undervejs "
                "— spillede videoen uafbrudt? Optagelsen er tidsmæssigt "
                "korrekt, men lyt den igennem."
            )
        if self._result.overflows > 0:
            warnings.append(
                "Der kan være små hak i optagelsen — PC'en var overbelastet "
                "undervejs. Lyt den igennem, før du gemmer."
            )
        if warnings:
            log.warning("Advarsel ved gem: %s", "; ".join(warnings))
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
        self._listen_btn.setText("…  Mixer")
        self._preview_worker = _PreviewWorker(
            self._result, key[0], self._normalize, key[1], self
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
        self._sync_auto_hint()
        self._play(path)

    def _current_key(self) -> tuple:
        return (self._balance.value, self._balance.auto)

    def _sync_auto_hint(self, *_):
        """Teksten om, hvad Auto gjorde, hører til det mix, man hørte. Den
        vises kun, når skyderen og Auto står, som da der blev mixet, og
        kommer igen, når de stilles tilbage, eller mixet afspilles igen."""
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
        self.setFixedHeight(max(height, self.sizeHint().height()))

    def _preview_failed(self, message: str):
        if self._leaving:
            return
        self._listen_btn.setEnabled(True)
        self._listen_btn.setText("▶  Lyt")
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
            self._listen_btn.setText("⏹  Stop")
        else:
            self._listen_btn.setText("▶  Lyt")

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
        self._finish(("save", title, self._balance.value, self._balance.auto))

    def _on_delete(self):
        answer = show_message(
            self, "Slet optagelse",
            "Er du sikker på, at optagelsen skal slettes?",
            icon=QMessageBox.Question, buttons=("Ja", "Nej"),
            default="Nej", escape="Nej",
        )
        if answer == "Ja":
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
