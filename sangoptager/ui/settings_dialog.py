"""Indstillinger: lydenheder, sync-mappe (Nextcloud/Syncthing), rå optagelser,
opdatering og kunstnernavn. Alt gælder med det samme og gemmes, når vinduet
lukkes; der er intet at fortryde ved et uheld."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..logsetup import log
from ..rawarchive import archive_size, raw_archive_dir
from ..settings import Settings
from ..update import UpdateCheckWorker
from .dates import size_text
from .widgets import CheckBox, Shrinkable, screen_room

DEFAULT_DEVICE = "Windows' standard"


class _SizeWorker(QThread):
    """Tæller arkivet i baggrunden: det kan rumme tusinder af mapper."""

    done = Signal(int, object)      # object: over 2 GB passer ikke i en int

    def run(self):
        self.done.emit(*archive_size())


class _Row(QWidget):
    """Navn, værdi og en eller to knapper."""

    def __init__(self, name: str, value: str, *buttons: str):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(1)
        title = QLabel(name)
        title.setObjectName("strong")
        words.addWidget(title)
        self.value = QLabel(value)
        self.value.setObjectName("muted")
        self.value.setTextFormat(Qt.PlainText)
        self.value.setWordWrap(True)
        words.addWidget(self.value)
        self.value.setVisible(bool(value))
        row.addLayout(words, 1)
        self.buttons = []
        for text in buttons:
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setAccessibleName(f"{text}: {name}")
            row.addWidget(button, 0, Qt.AlignVCenter)
            self.buttons.append(button)


class SettingsDialog(QDialog):
    """Sat .devices_changed hvis mikrofon/melodikilde blev ændret."""

    def __init__(self, settings: Settings, mics: list[str], loopbacks: list[str],
                 parent=None, on_update_found=None):
        super().__init__(parent)
        self.setWindowTitle("Indstillinger")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(460)
        self._settings = settings
        self.devices_changed = False
        self._on_update_found = on_update_found
        self._update_worker: UpdateCheckWorker | None = None
        self._size_worker: _SizeWorker | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(14)
        layout = QVBoxLayout()
        layout.setSpacing(14)

        self._mic_row = self._device_row("Mikrofon", "mic_device", mics)
        layout.addWidget(self._mic_row)
        self._loop_row = self._device_row("Melodien spiller på", "loop_device",
                                          loopbacks)
        # Uden melodikilder (kun Windows har dem) er der intet at vælge
        self._loop_row.setVisible(bool(loopbacks))
        layout.addWidget(self._loop_row)

        self._dir_row = _Row("Sync-mappe", settings.output_dir, "Åbn", "Skift")
        self._dir_row.buttons[0].clicked.connect(
            lambda: self._open(settings.output_dir))
        self._dir_row.buttons[1].clicked.connect(self._browse)
        layout.addWidget(self._dir_row)

        self._raw_row = _Row("Rå optagelser", "tæller…", "Åbn")
        self._raw_row.buttons[0].clicked.connect(
            lambda: self._open(raw_archive_dir()))
        layout.addWidget(self._raw_row)

        self._version_row = _Row(f"Version {__version__}", "", "Søg nu")
        self._check_btn = self._version_row.buttons[0]
        self._check_btn.setToolTip("Se om der er en nyere version")
        self._check_btn.clicked.connect(self._check_update)
        self._update_status = self._version_row.value
        layout.addWidget(self._version_row)

        checks = QVBoxLayout()
        checks.setSpacing(0)
        self._normalize_check = CheckBox("Samme lydstyrke på alle sange")
        self._normalize_check.setChecked(settings.normalize)
        checks.addWidget(self._normalize_check)
        self._auto_check = CheckBox("Auto-balance: læg stemmen over melodien")
        self._auto_check.setToolTip(
            "Appen måler, hvor højt der synges i forhold til melodien. "
            "Lydbalancen ved Gem finjusterer derfra.")
        self._auto_check.setChecked(settings.auto_balance)
        checks.addWidget(self._auto_check)
        layout.addLayout(checks)

        artist = QVBoxLayout()
        artist.setSpacing(6)
        label = QLabel("Kunstner")
        label.setObjectName("strong")
        artist.addWidget(label)
        self._artist_edit = QLineEdit(settings.artist)
        self._artist_edit.setAccessibleName("Kunstner")
        artist.addWidget(self._artist_edit)
        layout.addLayout(artist)
        outer.addWidget(Shrinkable(layout), 1)

        close = QPushButton("Færdig")
        close.setObjectName("primary")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        outer.addWidget(close)
        close.setFocus()

        self._size_worker = _SizeWorker(self)
        self._size_worker.done.connect(self._show_size)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_height()
        if not self._size_worker.isRunning():
            self._size_worker.start()

    def _fit_height(self):
        lay = self.layout()
        lay.activate()
        self.resize(self.width(), min(lay.totalHeightForWidth(self.width()),
                                      screen_room(self)))

    def _show_size(self, count: int, size: int):
        songs = "1 sang" if count == 1 else f"{count} sange"
        self._raw_row.value.setText(f"{songs}, {size_text(size)}")

    # ── Lydenheder ─────────────────────────────────────────────────────────

    def _device_row(self, name: str, attr: str, devices: list[str]) -> _Row:
        chosen = getattr(self._settings, attr)
        text = chosen or DEFAULT_DEVICE
        if chosen and chosen not in devices:
            # Valget huskes: enheden kan være taget ud og kommer måske igen
            text += " (ikke tilsluttet)"
        row = _Row(name, text, "Skift")
        menu = QMenu(row)
        for device in (None, *devices):
            action = menu.addAction(device or DEFAULT_DEVICE)
            action.setCheckable(True)
            action.setChecked(device == chosen)
            action.triggered.connect(
                lambda _=False, d=device: self._pick(row, attr, d))
        row.buttons[0].setMenu(menu)
        row.menu = menu
        return row

    def _pick(self, row: _Row, attr: str, device: str | None):
        if device != getattr(self._settings, attr):
            setattr(self._settings, attr, device)
            self.devices_changed = True
            log.info("Indstilling ændret: %s = %s", attr, device or "standard")
        row.value.setText(device or DEFAULT_DEVICE)
        for action in row.menu.actions():
            action.setChecked(action.text() == (device or DEFAULT_DEVICE))

    # ── Manuelt opdaterings-tjek ───────────────────────────────────────────

    def _check_update(self):
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self._check_btn.setEnabled(False)
        self._update_status.setText("Søger…")
        self._update_status.show()
        self._update_worker = UpdateCheckWorker(self)
        self._update_worker.found.connect(self._update_available)
        self._update_worker.up_to_date.connect(self._update_none)
        self._update_worker.failed.connect(self._update_check_failed)
        self._update_worker.start()

    def _update_available(self, info):
        self._update_status.setText(
            f"{info.tag} er klar. Tryk på Færdig, og opdatér i hovedvinduet.")
        self._check_btn.setEnabled(True)
        if self._on_update_found is not None:
            self._on_update_found(info)

    def _update_none(self):
        self._update_status.setText("Nyeste version")
        self._check_btn.setEnabled(True)

    def _update_check_failed(self, message: str):
        # Den tekniske fejl hører hjemme i loggen, ikke i dialogen
        log.info("Manuelt opdaterings-tjek fejlede: %s", message)
        self._update_status.setText("Kunne ikke søge. Er der internet?")
        self._check_btn.setEnabled(True)

    # ── Mapper ─────────────────────────────────────────────────────────────

    def _browse(self):
        chosen = QFileDialog.getExistingDirectory(
            self, "Vælg mappe til sangene", self._settings.output_dir)
        if chosen:
            chosen = os.path.normpath(chosen)       # Qt svarer med / på Windows
            log.info("Sync-mappe ændret til %s", chosen)
            self._settings.output_dir = chosen
            self._dir_row.value.setText(chosen)
            self._fit_height()

    def _open(self, path: str):
        if os.path.isdir(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ── Luk ────────────────────────────────────────────────────────────────

    def _apply(self):
        s = self._settings
        s.artist = self._artist_edit.text().strip() or "Far"
        s.normalize = self._normalize_check.isChecked()
        auto = self._auto_check.isChecked()
        if auto != s.auto_balance:
            # Skyderen betyder noget andet med og uden Auto (finjustering mod
            # et fast forhold), så et gammelt valg må ikke følge med over
            s.auto_balance = auto
            s.balance = 0.5
        try:
            s.save()
        except Exception as exc:
            log.warning("Kunne ikke gemme indstillingerne: %s", exc)

    def done(self, result):
        """Færdig, Esc og X går alle herigennem."""
        # QThread må ikke destrueres mens den kører — vent den ud først
        for worker in (self._update_worker, self._size_worker):
            if worker is not None and worker.isRunning():
                worker.wait(10_000)
        self._apply()
        super().done(result)
