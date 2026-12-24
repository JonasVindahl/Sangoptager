"""Sangoptager — optag sang + melodi direkte til MP3 i sync-mappen."""

from __future__ import annotations

import logging
import os
import sys
import time

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from . import __version__
from .logsetup import log, setup_logging
from .rawarchive import prune_archive
from .singleinstance import SingleInstanceServer, notify_existing_instance
from .ui.main_window import MainWindow
from .ui.save_dialog import _orphaned_workers
from .ui.theme import apply_theme


# Så længe får baggrundstråde i alt til at blive færdige, når appen lukkes
_THREAD_WAIT_MS = 3000


def _leave(window: MainWindow, server: SingleInstanceServer, code: int) -> int:
    """Afslut, også hvis en tråd hænger (biblioteket ligger på et drev, der
    ikke svarer). Nedlægges en QThread, mens den kører, river den processen
    ned med en fejlboks. Alt er gemt, når vi når hertil: vinduet lukker ikke
    under en optagelse eller et gem."""
    # Først: efter en opdatering er den nye udgave allerede på vej op, mens
    # der ventes her
    server.close()
    deadline = time.monotonic() + _THREAD_WAIT_MS / 1000
    stuck = [t for t in (*window.findChildren(QThread), *_orphaned_workers)
             if t.isRunning()
             and not t.wait(max(0, int((deadline - time.monotonic()) * 1000)))]
    if stuck:
        log.warning("Lukker uden at vente på: %s",
                    ", ".join(type(t).__name__ for t in stuck))
        logging.shutdown()
        os._exit(code)
    return code


def main() -> int:
    # Samme flag som i run.py, for indgangen `sangoptager` fra pip-
    # installationen. Skal ske før setup_logging (skriver app.log) og før
    # enkelt-instans-vagten (ville lukke stille, hvis appen allerede kører).
    from .selftest import FLAG, main_from_argv

    if FLAG in sys.argv:
        return main_from_argv(sys.argv)

    setup_logging()
    log.info("Sangoptager v%s starter (%s)", __version__, sys.platform)
    app = QApplication(sys.argv)
    app.setApplicationName("Sangoptager")

    if notify_existing_instance():
        return 0  # instans nr. 2: den første er frontet — luk stille

    prune_archive()
    apply_theme(app)
    window = MainWindow()

    def bring_to_front():
        window.showNormal()
        window.activateWindow()
        window.raise_()

    instance_server = SingleInstanceServer(bring_to_front)
    if instance_server.other_instance:
        return 0  # en levende instans dukkede op i racet — luk stille

    window.show()
    window.activateWindow()
    window.raise_()
    return _leave(window, instance_server, app.exec())


if __name__ == "__main__":
    sys.exit(main())
