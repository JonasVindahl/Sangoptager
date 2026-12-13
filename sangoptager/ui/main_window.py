"""Hovedvinduet: Optag/Stop, niveaumetre, balance, timer og gem-flowet."""

from __future__ import annotations

import datetime
import math
import os
import shutil
import time
import wave

from PySide6.QtCore import QEvent, QRect, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..audio.capture import (
    LOOP_FILENAME,
    MIC_FILENAME,
    CaptureError,
    DualRecorder,
    RecordingResult,
    TrackStats,
)
from ..audio.mixdown import MixdownError, mixdown
from ..library import (
    album_folder,
    build_filename,
    collect_titles,
    retag_folder,
    unique_path,
)
from .. import __version__
from ..logsetup import log
from ..rawarchive import archive_recording, copy_unsaved
from ..settings import Settings, temp_recording_dir
from ..update import (
    RELEASES_PAGE,
    UpdateCheckWorker,
    UpdateDownloadWorker,
    UpdateInfo,
    apply_update,
    can_self_update,
    cleanup_old_versions,
    clear_pending_update,
    install_dir,
    install_dir_writable,
    launch_new_version,
    mark_update_pending,
    take_pending_update,
    update_took_effect,
)
from .save_dialog import SaveDialog
from .settings_dialog import SettingsDialog
from .widgets import BalanceSlider, LevelMeter, RecordButton, show_message


class SaveWorker(QThread):
    """Mixer i temp, verificerer, flytter til sync-mappen og re-tagger albummet."""

    done = Signal(str)
    # Teknisk fejltekst og mappen med arkivkopien af sporene ("" = ingen)
    failed = Signal(str, str)

    def __init__(self, result: RecordingResult, title: str, balance: float,
                 settings: Settings, parent=None, *,
                 unsaved_copy: str | None = None, auto: bool = False):
        super().__init__(parent)
        self._result = result
        self._title = title
        self._balance = balance
        self._auto = auto
        self._settings = settings
        # Kopi i arkivet fra et tidligere, fejlet forsøg på at gemme sangen
        self._unsaved_copy = unsaved_copy

    def run(self):
        now = datetime.datetime.now()
        try:
            dest_dir = album_folder(self._settings.output_dir, now)
            album = os.path.basename(dest_dir)
            os.makedirs(dest_dir, exist_ok=True)

            tmp_mp3 = os.path.join(temp_recording_dir(), "mix.mp3")
            measured: dict = {}
            mixdown(self._result.mic_path, self._result.loop_path,
                    tmp_mp3, self._balance, self._settings.normalize,
                    measured=measured, auto=self._auto)

            dest = unique_path(
                os.path.join(dest_dir, build_filename(self._title, now)))
            shutil.move(tmp_mp3, dest)

            total = retag_folder(dest_dir, album, self._settings.artist)

            # MP3'en er på plads — flyt de rå spor til "sort boks"-arkivet,
            # så en skæv optagelse kan re-mixes i stedet for at synges om
            loop = self._result.loop
            archive_recording(
                self._result.mic_path, self._result.loop_path,
                now.strftime("%Y-%m-%d_%H-%M-%S_") + self._title,
                dict(titel=self._title, destination=dest,
                     balance=self._balance, normalize=self._settings.normalize,
                     auto=self._auto,
                     udfyldte_huller=loop.gaps.count if loop else 0,
                     udfyldt_sek=round(loop.gaps.seconds, 2) if loop else 0.0,
                     overflows=self._result.overflows,
                     maaling=measured),
            )
            if self._unsaved_copy:
                # Sangen er gemt nu, så en kopi med "IKKE GEMT" i navnet
                # ville kun vildlede
                shutil.rmtree(self._unsaved_copy, ignore_errors=True)
            _cleanup_temp()
            log.info("Gemt '%s' → %s (balance=%.2f, normalize=%s, auto=%s)",
                     self._title, dest, self._balance,
                     self._settings.normalize, self._auto)
            self.done.emit(f"✓ Gemt — {total} sange i {album}")
        except Exception as exc:
            # ALT fanges: en fejl, der slap ud her, efterlod tidligere knappen
            # på "Gemmer…", og næste Optag slettede så den ikke-gemte sang
            log.exception("Gem fejlede for '%s'", self._title)
            detail = (str(exc) if isinstance(exc, MixdownError)
                      else f"{type(exc).__name__}: {exc}")
            self.failed.emit(detail, self._copy_unsaved(now, detail))

    def _copy_unsaved(self, now: datetime.datetime, detail: str) -> str:
        """Læg straks en kopi af de rå spor i arkivet. Sporene i temp-mappen
        kan stadig gå tabt (appen lukkes, et nyt forsøg rydder op), og så er
        arkivet det eneste sted, sangen findes."""
        if self._unsaved_copy and os.path.isdir(self._unsaved_copy):
            return self._unsaved_copy
        try:
            dest = copy_unsaved(
                self._result.mic_path, self._result.loop_path,
                now.strftime("%Y-%m-%d_%H-%M-%S_") + self._title,
                dict(titel=self._title, fejl=detail, balance=self._balance,
                     normalize=self._settings.normalize, auto=self._auto),
            )
        except Exception:
            log.exception("Kunne ikke kopiere de rå spor til arkivet")
            return ""
        if dest:
            log.info("Rå spor af den ikke-gemte sang kopieret til %s", dest)
        return dest or ""


def _cleanup_temp():
    shutil.rmtree(temp_recording_dir(), ignore_errors=True)


class TitlesWorker(QThread):
    """Skanner biblioteket for eksisterende titler uden at fryse UI'et —
    et bibliotek på et netværksdrev kan være længe om at svare."""

    done = Signal(list)

    def __init__(self, root: str, parent=None):
        super().__init__(parent)
        self._root = root

    def run(self):
        try:
            self.done.emit(collect_titles(self._root))
        except OSError as exc:
            log.warning("Kunne ikke læse titler fra biblioteket: %s", exc)


def _dbfs(level: float) -> str:
    return f"{20 * math.log10(level):.1f} dB" if level > 0.0 else "-inf dB"


def _describe_track(name: str, track: TrackStats) -> str:
    clipped = (f", KLIPPET {track.clipped_seconds:.1f} sek"
               if track.clipped_seconds else "")
    return (f"{name} peak={_dbfs(track.true_peak)} "
            f"rms={_dbfs(track.rms_peak)} {track.seconds:.1f} sek{clipped}")


def _log_recording(result: RecordingResult) -> None:
    """Optagelsens måletal i loggen — første sted at kigge, når noget undrer.

    Peak og RMS står side om side med vilje: et pænt RMS udelukker ikke
    klippede toppe, og det er kun peaken der afslører forvrængning.
    """
    tracks = [_describe_track(name, track)
              for name, track in (("stemme", result.mic), ("melodi", result.loop))
              if track is not None]
    log.info("Optagelse stoppet: %.1f sek, overflows=%d | %s",
             result.duration, result.overflows,
             " | ".join(tracks) or "ingen måletal")

    if result.loop is not None and result.loop.gaps:
        log.info("Melodien tav %d gang(e), i alt %.1f sek — fyldt ud med "
                 "stilhed, så sporet ikke mister tid",
                 result.loop.gaps.count, result.loop.gaps.seconds)
    if result.mic is not None and result.mic.gaps:
        log.warning("Mikrofonen tav %d gang(e), i alt %.1f sek — usædvanligt",
                    result.mic.gaps.count, result.mic.gaps.seconds)
    # Sporene skal dække samme tidsrum uanset hvad. Gør de ikke det, er der
    # noget, udfyldningen ikke fangede
    if result.mic is not None and result.loop is not None:
        drift = abs(result.mic.seconds - result.loop.seconds)
        if drift > 0.25:
            log.warning("Sporlængder afviger %.0f ms trods udfyldning — "
                        "melodien kan ligge forskudt i denne optagelse",
                        drift * 1000)


def _pending_recording() -> RecordingResult | None:
    """Ligger der en ikke-gemt optagelse fra en tidligere (crashet) kørsel?"""
    tmp = temp_recording_dir()
    mic = os.path.join(tmp, MIC_FILENAME)
    loop = os.path.join(tmp, LOOP_FILENAME)
    if not os.path.isfile(mic):
        return None
    try:
        with wave.open(mic, "rb") as wf:
            duration = wf.getnframes() / (wf.getframerate() or 1)
    except (OSError, wave.Error):
        return None
    if duration < 1.0:
        return None
    return RecordingResult(mic, loop if os.path.isfile(loop) else None, duration)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings.load()
        self.recorder: DualRecorder | None = None
        self.recording = False
        self.pending: RecordingResult | None = None
        self._worker: SaveWorker | None = None
        self._elapsed = 0.0
        self._titles: list[str] = []
        self._titles_worker: TitlesWorker | None = None
        self._failed_result: RecordingResult | None = None
        self._started_at = 0.0
        self._save_busy = False         # fra Gem, til gemmet har meldt tilbage
        self._close_when_saved = False  # luk blev trykket under et gem
        self._last_toggle = -1e9        # monotonic-tid for sidste start/stop
        self._unsaved_copy: str | None = None  # arkivkopi efter fejlet gem
        self._deferred_update: tuple[str, str] | None = None
        self._reset_mic_watchdog()

        self._build_ui()
        if self.settings.window_geometry:
            try:
                self.restoreGeometry(
                    bytes.fromhex(self.settings.window_geometry)
                )
            except ValueError:
                pass
            self._ensure_on_screen()
        self._init_recorder()
        self._refresh_titles()

        self._poll = QTimer(self)
        self._poll.setInterval(80)
        self._poll.timeout.connect(self._update_live)
        self._poll.start()

        QTimer.singleShot(200, self._offer_recovery)

        self._update_check: UpdateCheckWorker | None = None
        self._update_dl: UpdateDownloadWorker | None = None
        self._update_info: UpdateInfo | None = None
        self._failed_update_tag: str | None = None
        self._check_previous_update()
        if can_self_update():
            # De gamle filer er ikke længere i brug nu, hvor vi kører den nye
            cleanup_old_versions()
            QTimer.singleShot(3000, self._check_updates)

    # ── UI ──────────────────────────────────────────────────────────────────

    def _build_ui(self):
        self.setWindowTitle("Sangoptager")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumSize(420, self._MIN_HEIGHT)

        central = QWidget(self)
        self.setCentralWidget(central)
        # Banneret kommer og går, og dets tekst skifter højde (se
        # _fit_minimum_height). Indholdet melder sig med en LayoutRequest,
        # hver gang noget har skiftet størrelse
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit_minimum_height)
        central.installEventFilter(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(12)
        self._root_layout = layout

        header = QHBoxLayout()
        title = QLabel("Sangoptager")
        title.setObjectName("titleLabel")
        self._title_label = title
        header.addWidget(title)

        # Synligt versionsnummer: så man kan se med det samme, om en
        # opdatering rent faktisk er slået igennem
        self.version_label = QLabel(f"v{__version__}")
        self.version_label.setObjectName("versionLabel")
        self.version_label.setToolTip("Installeret version")
        header.addWidget(self.version_label)

        header.addStretch(1)
        gear = QPushButton("⚙")
        gear.setObjectName("gear")
        gear.setFixedSize(32, 32)
        gear.setToolTip("Indstillinger")
        gear.setFocusPolicy(Qt.NoFocus)
        gear.setCursor(Qt.PointingHandCursor)
        gear.clicked.connect(self._open_settings)
        header.addWidget(gear)
        layout.addLayout(header)

        self.device_label = QLabel("")
        self.device_label.setObjectName("deviceLabel")
        self.device_label.setWordWrap(True)
        layout.addWidget(self.device_label)

        # Opdaterings-banner — skjult indtil en ny version er fundet
        self.update_banner = QWidget()
        self.update_banner.setObjectName("updateBanner")
        banner_layout = QHBoxLayout(self.update_banner)
        banner_layout.setContentsMargins(12, 8, 8, 8)
        self.update_label = QLabel("")
        self.update_label.setObjectName("updateLabel")
        # Flere af teksterne er hele sætninger. Uden ombrydning blev de
        # skåret af midt i et ord, hvor vinduet holdt op
        self.update_label.setWordWrap(True)
        banner_layout.addWidget(self.update_label, stretch=1)
        self.update_btn = QPushButton("Opdatér nu")
        self.update_btn.setObjectName("primary")
        self.update_btn.clicked.connect(self._start_update)
        banner_layout.addWidget(self.update_btn)
        self.update_banner.hide()
        layout.addWidget(self.update_banner)

        self.record_btn = RecordButton()
        self.record_btn.clicked.connect(self._toggle)
        # stretch=1: al ekstra lodret plads ved resize går til optage-knappen
        layout.addWidget(self.record_btn, 1)

        self.timer_label = QLabel("00:00")
        self.timer_label.setObjectName("timerLabel")
        self.timer_label.setAlignment(Qt.AlignHCenter)
        layout.addWidget(self.timer_label)

        card = QWidget()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(12)
        self._card_layout = card_layout

        self.mic_meter = LevelMeter("Stemme")
        self.loop_meter = LevelMeter("Melodi")
        card_layout.addWidget(self.mic_meter)
        card_layout.addWidget(self.loop_meter)

        self.balance = BalanceSlider(self.settings.balance, steady=True,
                                     auto=self.settings.auto_balance)
        self.balance.valueChanged.connect(self._balance_changed)
        self.balance.autoChanged.connect(self._auto_changed)
        card_layout.addWidget(self.balance)
        layout.addWidget(card)

        self.status = QStatusBar(self)
        self.setStatusBar(self.status)
        self.status.showMessage("Klar")

        space = QShortcut(QKeySequence(Qt.Key_Space), self,
                          activated=self._toggle)
        # En holdt tast må ikke gentage: det gav start+stop på 130-210 ms
        space.setAutoRepeat(False)

        self._scale = 1.0
        self._apply_scale(1.0)

    # ── Proportional skalering ─────────────────────────────────────────────

    _BASE_HEIGHT = 430  # design-højden; skalafaktor = designets højde / denne
    _MIN_HEIGHT = 380   # designets mindstehøjde, uden banner og ekstra linjer
    _MIN_SCALE = 0.9
    _MAX_SCALE = 1.7
    _DEVICE_FONT_PX = 11  # enhedsnavnenes skriftstørrelse ved skala 1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()
        self._fit_timer.start()

    def eventFilter(self, obj, event):
        if obj is self.centralWidget() and event.type() == QEvent.LayoutRequest:
            self._fit_timer.start()
        return super().eventFilter(obj, event)

    def _extra_height(self) -> int:
        """Den højde, der kommer oven i designet: opdaterings-banneret og de
        linjer med enhedsnavne, der ligger ud over den første. Begge dele
        ombrydes, så højden regnes ud for den bredde, vinduet faktisk har."""
        margins = self._root_layout.contentsMargins()
        width = max(1, self.centralWidget().width()
                    - margins.left() - margins.right())
        extra = 0
        if not self.update_banner.isHidden():
            height = self.update_banner.heightForWidth(width)
            if height < 0:
                height = self.update_banner.sizeHint().height()
            extra += height + self._root_layout.spacing()
        # Enhedsnavnene måles med skriften ved den mindste skala og ikke den
        # aktuelle. Ellers afhang højden af skalaen, som afhænger af højden,
        # og vinduet kunne blive ved med at vokse
        font = QFont(self.device_label.font())
        font.setPixelSize(round(self._DEVICE_FONT_PX * self._MIN_SCALE))
        metrics = QFontMetrics(font)
        area = QRect(0, 0, width, 10_000)
        text = self.device_label.text()
        wrapped = metrics.boundingRect(area, Qt.TextWordWrap, text).height()
        one_line = metrics.boundingRect(area, Qt.TextSingleLine, text).height()
        extra += max(0, wrapped - one_line)
        return extra

    def _rescale(self):
        # Banneret og de ekstra linjer hører ikke med til designet: de skal
        # have deres plads oveni. Ellers voksede skalaen med vinduet, når
        # banneret kom frem, og indholdet krævede så endnu mere plads, end
        # banneret havde givet
        design = self.height() - self._extra_height()
        s = min(self._MAX_SCALE,
                max(self._MIN_SCALE, design / self._BASE_HEIGHT))
        if abs(s - self._scale) > 0.03:
            self._scale = s
            self._apply_scale(s)

    def _fit_minimum_height(self):
        """Hold vinduet højt nok til sit indhold.

        Med en fast mindstehøjde tog banneret pladsen fra kortet nederst i
        et lille vindue, og lydbalancen blev klemt sammen til en streg, man
        ikke kunne læse. Banneret og ekstra linjer med enhedsnavne får derfor
        deres højde lagt oven i designets.

        Som sikkerhedsnet (en skrifttype, der fylder mere end ventet) hæves
        mindstehøjden desuden til det, layoutet kræver lige nu. Det krav
        bruges kun, når vinduet faktisk er for lavt: det vokser med skalaen,
        og som fast grænse ville det forhindre et stort vindue i at blive
        lille igen.

        Er vinduet lavere end mindstehøjden, gør Qt det selv højere.
        """
        if not self.isVisible():
            # Før vinduet er vist, har indholdet ingen rigtig bredde, og
            # ombrydningen ville blive regnet ud for en tilfældig
            return
        central = self.centralWidget()
        floor = self._MIN_HEIGHT + self._extra_height()
        need = (self._root_layout.totalMinimumHeightForWidth(central.width())
                + self.height() - central.height())
        if need > self.height():
            floor = max(floor, need)
        self.setMinimumHeight(floor)
        self._rescale()

    def _apply_scale(self, s: float):
        """Skalér typografi, metre og luft, så appens proportioner holder."""
        self._title_label.setStyleSheet(f"font-size: {round(16 * s)}px;")
        self.version_label.setStyleSheet(f"font-size: {round(11 * s)}px;")
        self.device_label.setStyleSheet(
            f"font-size: {round(self._DEVICE_FONT_PX * s)}px;")
        self.timer_label.setStyleSheet(f"font-size: {round(40 * s)}px;")
        self.mic_meter.set_scale(s)
        self.loop_meter.set_scale(s)
        self.balance.set_scale(s)
        self._root_layout.setContentsMargins(
            round(16 * s), round(14 * s), round(16 * s), round(12 * s))
        self._root_layout.setSpacing(round(12 * s))
        self._card_layout.setContentsMargins(*(round(14 * s),) * 4)
        self._card_layout.setSpacing(round(12 * s))

    def _ensure_on_screen(self):
        """Var vinduet sidst på en skærm der nu er koblet fra, ville det ligge
        usynligt uden for skrivebordet — centrér det i stedet."""
        frame = self.frameGeometry()
        for screen in QGuiApplication.screens():
            if screen.availableGeometry().intersects(frame):
                return
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            frame.moveCenter(screen.availableGeometry().center())
            self.move(frame.topLeft())
            log.info("Gemt vinduesplacering var uden for skærmen — centreret")

    def _refresh_titles(self):
        """Opdatér autocomplete-listen i baggrunden (kaldes ved start og gem)."""
        if self._titles_worker is not None and self._titles_worker.isRunning():
            return
        self._titles_worker = TitlesWorker(self.settings.output_dir, self)
        self._titles_worker.done.connect(self._titles_ready)
        self._titles_worker.finished.connect(self._titles_finished)
        self._titles_worker.start()

    def _titles_ready(self, titles: list):
        self._titles = titles

    def _titles_finished(self):
        """Slip tråden, når den er færdig. Referencen SKAL ryddes samtidig —
        ellers kalder næste _refresh_titles isRunning() på et slettet
        C++-objekt, og PySide6 rejser RuntimeError."""
        worker = self._titles_worker
        self._titles_worker = None
        if worker is not None:
            worker.deleteLater()

    def _open_settings(self):
        mics = self.recorder.list_mics() if self.recorder else []
        loopbacks = self.recorder.list_loopbacks() if self.recorder else []
        old_output = self.settings.output_dir
        dialog = SettingsDialog(self.settings, mics, loopbacks, self,
                                on_update_found=self._update_found)
        dialog.exec()
        if dialog.devices_changed and not self.recording:
            if self.recorder:
                self.recorder.close()
                self.recorder = None
            self._init_recorder()
        if self.settings.output_dir != old_output:
            self._refresh_titles()

    def _init_recorder(self):
        try:
            self.recorder = DualRecorder(
                mic_name=self.settings.mic_device,
                loop_name=self.settings.loop_device,
            )
            self.device_label.setText(self.recorder.device_summary())
            self.loop_meter.set_enabled_look(self.recorder.has_loopback)
        except Exception as exc:  # manglende driver/enhed må ikke crashe appen
            self.recorder = None
            self.device_label.setText(f"⚠ Lydfejl: {exc}")
            log.error("Kunne ikke initialisere lydsystemet: %s", exc)

    # ── Live-opdatering ────────────────────────────────────────────────────

    # Sekunder uden mic-data før vagthunden slår alarm
    _MIC_STALL_S = 2.0

    def _update_live(self):
        self._refresh_deferred_update()
        if self.recording and self.recorder:
            # Ur-tid, ikke summerede poll-intervaller: et hakkende UI må ikke
            # få timeren til at vise mindre end der faktisk er optaget
            self._elapsed = time.monotonic() - self._started_at
            mins, secs = divmod(int(self._elapsed), 60)
            self.timer_label.setText(f"{mins:02d}:{secs:02d}")
            self.mic_meter.set_levels(*self.recorder.mic_levels)
            self.loop_meter.set_levels(*self.recorder.loop_levels)
            self._watch_mic()
        elif not self.recording:
            self.mic_meter.reset()
            if self.recorder is None or self.recorder.has_loopback:
                self.loop_meter.reset()

    def _reset_mic_watchdog(self):
        """Nulstil vagthunden. -1 som startværdi, så den første poll altid
        ser en ændring og ikke tæller stilstand med fra før optagelsen."""
        self._mic_watch_bytes = -1
        self._mic_watch_stall = 0.0
        self._mic_stalled = False
        self._disk_warned = False

    def _watch_mic(self):
        """Alarm hvis mikrofonen holder op med at levere data midt i optagelsen
        (USB hevet ud, Bluetooth død), eller hvis disken svigter. Kun mic —
        loopback er legitimt stille, når PC'en ikke afspiller noget."""
        if self.recorder.disk_failed and not self._disk_warned:
            self._disk_warned = True
            self.status.showMessage(
                "⚠ KAN IKKE GEMME TIL DISKEN — stop og tjek pladsen!")
            log.error("Disk-skrivning svigtede under optagelse")
            return

        bytes_now = self.recorder.mic_bytes
        if bytes_now != self._mic_watch_bytes:
            self._mic_watch_bytes = bytes_now
            self._mic_watch_stall = 0.0
            if self._mic_stalled:
                self._mic_stalled = False
                self.status.showMessage("Optager…")
                log.info("Mikrofonen leverer data igen")
            return
        self._mic_watch_stall += self._poll.interval() / 1000.0
        if self._mic_watch_stall >= self._MIC_STALL_S and not self._mic_stalled:
            self._mic_stalled = True
            self.status.showMessage(
                "⚠ MIKROFONEN SENDER INGEN LYD — tjek forbindelsen!")
            log.warning("Mikrofonen er holdt op med at levere data under "
                        "optagelse (%.0f s uden buffere)", self._mic_watch_stall)

    def _balance_changed(self):
        self.settings.balance = self.balance.value
        self._save_settings()

    def _auto_changed(self, auto: bool):
        self.settings.auto_balance = auto
        self._save_settings()

    def _save_settings(self):
        """Gem indstillingerne uden at lade en skrivefejl vælte det, der er i
        gang. config.json kan være låst (fx af antivirus); det er ærgerligt,
        men aldrig værd at miste en optagelse for."""
        try:
            self.settings.save()
        except Exception as exc:
            log.warning("Kunne ikke gemme indstillingerne: %s", exc)

    # ── Optag/Stop ─────────────────────────────────────────────────────────

    # Så længe efter et start/stop ignoreres et nyt tryk. En holdt tast eller
    # et dobbeltklik gav ellers start og stop på 130-210 ms
    _TOGGLE_GUARD_S = 0.4

    def _toggle(self):
        if self._save_busy:
            self.status.showMessage("Vent — er ved at gemme…")
            return
        if self.pending is not None:
            self._resolve_pending()
            return
        since = time.monotonic() - self._last_toggle
        if since < self._TOGGLE_GUARD_S:
            log.info("Optag/Stop ignoreret %.0f ms efter forrige skift",
                     since * 1000)
            return
        if not self.recording:
            self._start_recording()
        else:
            self._stop_recording()

    # To rå spor i 48 kHz/16-bit stereo fylder ca. 0,4 MB/sek. tilsammen;
    # 500 MB rækker til over 20 minutters sang
    _MIN_FREE_MB = 500

    def _check_disk_space(self) -> bool:
        """Advar før optagelsen, hvis der næsten ikke er plads til de rå spor."""
        try:
            free_mb = shutil.disk_usage(
                os.path.dirname(temp_recording_dir())).free // (1024 * 1024)
        except OSError as exc:
            log.warning("Kunne ikke tjekke diskplads: %s", exc)
            return True
        if free_mb >= self._MIN_FREE_MB:
            return True
        log.warning("Lav diskplads før optagelse: %d MB fri", free_mb)
        answer = show_message(
            self, "Lidt plads tilbage",
            f"Der er kun {free_mb} MB fri plads på disken.\n"
            "En lang optagelse kan løbe tør undervejs.\n\nOptag alligevel?",
            icon=QMessageBox.Warning, buttons=("Ja", "Nej"),
            default="Ja", escape="Nej",
        )
        return answer == "Ja"

    def _start_recording(self):
        if self.recorder is None:
            self._init_recorder()
            if self.recorder is None:
                show_message(self, "Lydfejl",
                             "Kunne ikke starte lydsystemet. Tjek at mikrofonen "
                             "er tilsluttet, og prøv igen.",
                             icon=QMessageBox.Critical,
                             details=self.device_label.text())
                return
        # Ligger der spor fra en optagelse, der hverken er gemt eller slettet,
        # skal brugeren tage stilling først. Ellers ville _cleanup_temp
        # herunder slette sangen uden et ord
        leftover = _pending_recording()
        if leftover is not None:
            log.warning("Ikke-gemt optagelse fundet ved Optag. Spørger, "
                        "før der optages igen")
            self.pending = leftover
            self._resolve_pending()
            return
        _cleanup_temp()
        if not self._check_disk_space():
            return
        try:
            self.recorder.start(temp_recording_dir())
        except CaptureError as exc:
            log.warning("Optagelsen kunne ikke starte: %s", exc)
            # Ny optager: en mikrofon, der er sat i siden, findes kun ved en
            # ny gennemgang af enhederne
            self._recover_recorder()
            show_message(self, "Kan ikke optage", str(exc),
                         icon=QMessageBox.Critical)
            return
        except Exception as exc:
            # Ægte log: "OSError: [Errno -9992] Insufficient memory" fra
            # lydkortet, ti tryk i træk, fordi kun CaptureError blev fanget og
            # den halvt åbnede optager blev genbrugt
            log.exception("Optagelsen kunne ikke starte")
            self._recover_recorder()
            show_message(
                self, "Kan ikke optage",
                "Optagelsen kunne ikke starte, fordi lydkortet ikke svarede.\n\n"
                "Prøv at trykke Optag igen om lidt. Hjælper det ikke, så luk "
                "andre programmer, der bruger mikrofonen, tag mikrofonen ud og "
                "sæt den i igen, eller genstart computeren.",
                icon=QMessageBox.Warning,
                details=f"{type(exc).__name__}: {exc}",
            )
            return
        self._last_toggle = time.monotonic()
        self.recording = True
        self._elapsed = 0.0
        self._started_at = time.monotonic()
        self._reset_mic_watchdog()
        self.record_btn.set_state("recording")
        self.status.showMessage("Optager…")
        log.info("Optagelse startet (%s)", self.recorder.device_summary())

    def _recover_recorder(self):
        """Smid optageren væk og lav en ny, så næste tryk på Optag kan virke
        uden at genstarte appen. Kaldes kun, når der ikke ligger en ikke-gemt
        optagelse i temp-mappen (se _start_recording), så de halve filer fra
        det fejlede forsøg kan ryddes."""
        old, self.recorder = self.recorder, None
        if old is not None:
            try:
                old.close()
            except Exception as exc:
                log.warning("Kunne ikke lukke den gamle optager: %s", exc)
        _cleanup_temp()
        self._init_recorder()

    def _take_recording(self) -> RecordingResult | None:
        """Stop optageren. Fejler stop(), ligger sporene stadig på disken."""
        try:
            return self.recorder.stop()
        except Exception:
            log.exception("Optageren kunne ikke stoppes rent. Læser sporene "
                          "fra disken i stedet")
            return _pending_recording()

    def _stop_recording(self):
        self.pending = self._take_recording()
        self.recording = False
        self._last_toggle = time.monotonic()
        self.record_btn.set_state("idle")
        self.status.showMessage("Optagelse stoppet")
        if self.pending is not None:
            _log_recording(self.pending)
        self._resolve_pending()

    def _resolve_pending(self):
        if self.pending is None:
            return
        dialog = SaveDialog(
            result=self.pending,
            balance=self.settings.balance,
            normalize=self.settings.normalize,
            titles=self._titles,
            parent=self,
            auto=self.settings.auto_balance,
        )
        dialog.exec()
        action = dialog.result_action or ("keep",)

        if action[0] == "save":
            _, title, balance, auto = action
            self.settings.balance = balance
            self.settings.auto_balance = auto
            # Hovedvinduets skyder skal vise den balance, sangen blev gemt med
            self.balance.set_value(balance)
            self.balance.set_auto(auto)
            self._save_settings()
            self._save(self.pending, title, balance, auto)
            self.pending = None
        elif action[0] == "delete":
            _cleanup_temp()
            self.pending = None
            # En arkivkopi fra et fejlet gem bliver liggende (brugeren har
            # kun slettet temp-sporene), men hører ikke til næste sang
            self._unsaved_copy = None
            self.record_btn.set_state("idle")
            self.status.showMessage("Optagelse slettet")
        else:  # keep — brugeren lukkede dialogen
            self.status.showMessage(
                "Optagelsen er IKKE gemt — tryk på knappen for at gemme eller slette"
            )
            self.record_btn.set_state("resolve")

    # ── Gem i baggrunden ───────────────────────────────────────────────────

    def _save(self, result: RecordingResult, title: str, balance: float,
              auto: bool):
        self.status.showMessage(f"Gemmer '{title}'…")
        self.record_btn.set_state("busy")
        self._save_busy = True
        self._failed_result = result  # bevares hvis gemmet fejler
        self._worker = SaveWorker(result, title, balance, self.settings, self,
                                  unsaved_copy=self._unsaved_copy, auto=auto)
        self._worker.done.connect(self._save_done)
        self._worker.failed.connect(self._save_failed)
        self._worker.finished.connect(self._save_finished)
        self._worker.start()

    def _save_done(self, message: str):
        self._save_busy = False
        self._failed_result = None
        self._unsaved_copy = None
        self.record_btn.set_state("idle")
        self.status.showMessage(message)
        if self._close_when_saved:
            # Ingen ny titel-skanning: dens tråd ville stadig køre, når
            # appen lukker
            log.info("Sangen er gemt. Lukker vinduet som bedt om")
            QTimer.singleShot(0, self.close)
            return
        self._refresh_titles()

    def _save_finished(self):
        """Sikkerhedsnet: done/failed sendes altid før finished. Er der
        stadig ikke meldt tilbage, må knappen ikke blive stående på
        "Gemmer…". Så regnes gemmet for fejlet."""
        if self._save_busy:
            log.error("Gem-tråden sluttede uden at melde tilbage")
            self._save_failed("Gem-tråden sluttede uden at melde tilbage", "")

    def _save_failed(self, message: str, copy_dir: str = ""):
        self._save_busy = False
        # Vinduet bliver åbent med fejlen, også hvis der blev trykket luk
        self._close_when_saved = False
        if copy_dir:
            self._unsaved_copy = copy_dir
        self.status.showMessage("⚠ Sangen er IKKE gemt")
        # De rå WAV-spor er bevaret, så intet er tabt — prøv igen. Behold det
        # oprindelige resultat, så offset-kompensation og advarsler ikke går
        # tabt ved andet forsøg; kun hvis sporene er væk, læses de fra disk.
        if self._failed_result is not None and \
                self._failed_result.mic_path is not None and \
                os.path.isfile(self._failed_result.mic_path):
            self.pending = self._failed_result
        else:
            self.pending = _pending_recording()
        self._failed_result = None
        self.record_btn.set_state("resolve" if self.pending else "idle")
        if self.pending is not None:
            text = ("Sangen blev ikke gemt, men optagelsen er ikke tabt.\n\n"
                    "Tryk på den gule knap for at prøve at gemme igen. Bliver "
                    "det ved med at fejle, så tjek at der er plads på disken, "
                    "og at sync-mappen findes (⚙).")
        else:
            text = "Sangen blev ikke gemt."
        if copy_dir:
            text += ("\n\nEn sikkerhedskopi af optagelsen ligger i appens "
                     "arkiv, mærket \"IKKE GEMT\".")
        show_message(self, "Kunne ikke gemme", text,
                     icon=QMessageBox.Critical, details=message)

    # ── Selv-opdatering ────────────────────────────────────────────────────

    def _check_updates(self):
        self._update_check = UpdateCheckWorker(self)
        self._update_check.found.connect(self._update_found)
        self._update_check.start()

    def _check_previous_update(self):
        """Slog sidste opdateringsforsøg overhovedet igennem?

        Uden det her kan en updater, der fejler i tavshed, blive ved med at
        tilbyde den samme version ved hver opstart — appen genstarter jo som
        den gamle udgave og finder "en ny version" igen.
        """
        marker = take_pending_update()
        if marker is None:
            return
        tag = marker.get("tag", "?")
        if update_took_effect(marker):
            log.info("Opdatering til %s gennemført", tag)
            self.status.showMessage(f"✓ Opdateret til {tag}")
            return
        self._failed_update_tag = tag
        log.error("Opdatering til %s slog IKKE igennem — kører stadig v%s "
                  "fra %s", tag, __version__, install_dir())
        self._show_manual_update_banner(tag)

    def _set_update_button(self, text: str, handler):
        """Sæt bannerknappens tekst og handling — den skifter mellem
        'Opdatér nu' og 'Hent manuelt', så begge dele skal nulstilles samlet."""
        self.update_btn.setText(text)
        try:
            self.update_btn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.update_btn.clicked.connect(handler)
        self.update_btn.setEnabled(True)
        self.update_btn.show()

    def _show_manual_update_banner(self, tag: str):
        """Selv-opdateringen virker ikke her — send brugeren til download."""
        self.update_label.setText(
            f"Opdateringen til {tag} gik ikke igennem — appen kører stadig "
            f"v{__version__}. Hent den nye version manuelt."
        )
        self._set_update_button("Hent manuelt", self._open_releases_page)
        self.update_banner.show()

    def _open_releases_page(self):
        QDesktopServices.openUrl(QUrl(RELEASES_PAGE))

    def _update_found(self, info: UpdateInfo):
        self._update_info = info
        if not can_self_update():
            # Udviklingskørsel (ikke den byggede exe): vis kun beskeden —
            # updateren ville ellers forsøge at udskifte Pythons egen mappe
            self.update_label.setText(
                f"Ny version {info.tag} findes — hent den fra GitHub."
            )
            self._set_update_button("Hent manuelt", self._open_releases_page)
            self.update_banner.show()
            return
        if self._failed_update_tag == info.tag:
            # Selv-opdatering til netop denne version er allerede prøvet og
            # mislykkedes — tilbyd ikke den samme knap igen
            self._show_manual_update_banner(info.tag)
            return
        if info.sha256_url is None:
            # Uden checksum-fil nægter updateren at installere (zippen kan
            # ikke kontrolleres). Tilbyd ikke en knap, der kun kan fejle
            log.warning("Release %s har ingen checksum-fil. Tilbyder kun "
                        "manuel download", info.tag)
            self.update_label.setText(
                f"Ny version {info.tag} findes, men den kan ikke kontrolleres "
                "automatisk. Hent den manuelt."
            )
            self._set_update_button("Hent manuelt", self._open_releases_page)
            self.update_banner.show()
            return
        if not install_dir_writable():
            # Fx pakket ud i Program Files: sig det i stedet for at hente
            # hele zippen og fejle bagefter
            self.update_label.setText(
                f"Ny version {info.tag} findes, men appen kan ikke opdatere "
                f"sig selv her ({install_dir()}). Flyt mappen til fx "
                "C:\\Sangoptager."
            )
            self.update_btn.hide()
        else:
            self.update_label.setText(f"Ny version {info.tag} er klar")
            self._set_update_button("Opdatér nu", self._start_update)
        self.update_banner.show()

    def _busy(self) -> bool:
        """Er appen midt i noget, en genstart ville afbryde: optagelse, en
        optagelse der venter på gem/slet, et gem, eller en åben dialog?"""
        return (self.recording or self.pending is not None or self._save_busy
                or QApplication.activeModalWidget() is not None)

    def _start_update(self):
        if self._busy():
            self.status.showMessage(
                "Gør optagelsen færdig først — opdatér bagefter")
            return
        self.update_btn.setEnabled(False)
        self.update_label.setText("Henter opdatering… 0%")
        self._update_dl = UpdateDownloadWorker(self._update_info, self)
        self._update_dl.progress.connect(
            lambda pct: self.update_label.setText(f"Henter opdatering… {pct}%"))
        self._update_dl.ready.connect(self._apply_update)
        self._update_dl.failed.connect(self._update_failed)
        self._update_dl.start()

    def _apply_update(self, new_dir: str, tmp_root: str):
        if self._busy():
            # Downloaden tager tid, og imens kan der være trykket Optag.
            # Tidligere blev exe'en så skiftet ud og appen genstartet midt i
            # optagelsen. Nu venter den, til appen er ledig
            log.info("Opdatering %s hentet, men appen er optaget. Venter med "
                     "at installere", self._update_info.tag)
            self._deferred_update = (new_dir, tmp_root)
            self._set_update_button("Installér nu", self._install_deferred_update)
            self.update_btn.setEnabled(False)
            self._show_deferred_text(ready=False)
            self.update_banner.show()
            return
        self._install_update(new_dir, tmp_root)

    def _show_deferred_text(self, ready: bool):
        tag = self._update_info.tag
        if ready:
            self.update_label.setText(f"Ny version {tag} er klar til at blive "
                                      "installeret")
        else:
            self.update_label.setText(
                f"Ny version {tag} er hentet. Den kan installeres, når "
                "optagelsen er gemt eller slettet.")

    def _refresh_deferred_update(self):
        """Kaldes løbende: tilbyd den udskudte opdatering, så snart appen
        er ledig igen, men installér den først, når brugeren trykker."""
        if self._deferred_update is None:
            return
        ready = not self._busy()
        if ready != self.update_btn.isEnabled():
            self.update_btn.setEnabled(ready)
            self._show_deferred_text(ready)

    def _install_deferred_update(self):
        if self._deferred_update is None:
            return
        if self._busy():
            self.status.showMessage(
                "Gør optagelsen færdig først, og opdatér bagefter")
            return
        new_dir, tmp_root = self._deferred_update
        self._deferred_update = None
        self._install_update(new_dir, tmp_root)

    def _install_update(self, new_dir: str, tmp_root: str):
        self.update_label.setText("Installerer…")
        # Notér hvad vi forsøger, så næste opstart kan afsløre, om exe'en
        # rent faktisk blev udskiftet
        mark_update_pending(self._update_info.tag)
        try:
            apply_update(new_dir)
        except OSError as exc:
            # Installationen er rullet tilbage; appen kan køre videre
            log.error("Kunne ikke udskifte installationen: %s", exc)
            clear_pending_update()         # ikke en fejlet opdatering at melde
            self._show_manual_update_banner(self._update_info.tag)
            self.status.showMessage("⚠ Opdatering mislykkedes — hent manuelt")
            return
        finally:
            # Zippen og den udpakkede kopi fylder let 200 MB — de har gjort
            # deres nu, uanset om udskiftningen lykkedes
            shutil.rmtree(tmp_root, ignore_errors=True)
        self.update_label.setText("Genstarter…")
        try:
            launch_new_version()
        except Exception:
            # Ellers stod banneret fast på "Genstarter…", og intet skete
            log.exception("Den nye version kunne ikke startes")
            self._show_manual_update_banner(self._update_info.tag)
            self.status.showMessage(
                "⚠ Den nye version kunne ikke starte. Hent den manuelt")
            return
        self.close()

    def _update_failed(self, message: str):
        self.update_label.setText("Opdatering mislykkedes — prøver igen næste gang")
        self.update_btn.setEnabled(True)
        self.status.showMessage(f"⚠ Opdatering: {message}")

    # ── Gendannelse efter crash ────────────────────────────────────────────

    def _offer_recovery(self):
        if self.pending is not None or self.recording:
            return
        recovered = _pending_recording()
        if recovered is None:
            return
        answer = show_message(
            self, "Ikke-gemt optagelse",
            "Der ligger en optagelse fra sidst, som aldrig blev gemt.\n"
            "Vil du gendanne den, så du kan gemme den nu?",
            icon=QMessageBox.Question, buttons=("Gendan", "Slet"),
            default="Gendan",
        )
        if answer == "Gendan":
            self.pending = recovered
            self._resolve_pending()
        elif answer == "Slet":
            log.info("Ikke-gemt optagelse fra sidst slettet efter brugerens valg")
            _cleanup_temp()
        else:
            # Esc eller X er ingen beslutning. Tidligere slettede alt andet
            # end Ja sporene; nu bliver de liggende, og knappen spørger igen
            log.info("Ikke-gemt optagelse fra sidst beholdt (dialog lukket)")
            self.pending = recovered
            self.record_btn.set_state("resolve")
            self.status.showMessage(
                "Optagelsen fra sidst er IKKE gemt. Tryk på knappen for at "
                "gemme eller slette den")

    # ── Luk ────────────────────────────────────────────────────────────────

    def closeEvent(self, event):
        # Optagelsen stoppes FØR alt andet. Tidligere kom settings.save()
        # først, og kastede den (config.json låst), lukkede vinduet med
        # optageren kørende og uden stop
        if self.recording and self.recorder:
            self.pending = self._take_recording()
            self.recording = False
            self.record_btn.set_state("idle")
            if self.pending is not None:
                _log_recording(self.pending)
            self._resolve_pending()
        if self._save_busy:
            # Et luk under "Gemmer…" må ikke afbryde gemmet. Før ventede den
            # højst 30 sekunder og nedlagde så tråden midt i det hele. Nu
            # lukker vinduet selv, når sangen er gemt, og bliver åbent med
            # fejlen, hvis det mislykkes
            self._close_when_saved = True
            self.status.showMessage(
                "Gemmer sangen. Vinduet lukker af sig selv, når den er gemt")
            log.info("Luk udskudt, til gemmet er færdigt")
            event.ignore()
            return
        self.settings.window_geometry = bytes(self.saveGeometry()).hex()
        self._save_settings()
        if self._deferred_update is not None:
            # Den hentede opdatering fylder let 200 MB; næste start henter den
            # igen
            shutil.rmtree(self._deferred_update[1], ignore_errors=True)
            self._deferred_update = None
        if self.recorder:
            try:
                self.recorder.close()
            except Exception as exc:
                log.warning("Kunne ikke lukke optageren: %s", exc)
        event.accept()
