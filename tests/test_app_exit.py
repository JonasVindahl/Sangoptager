"""Appen skal kunne lukkes, også mens en tråd er i gang.

En QThread, der nedlægges mens den kører, river processen ned med en fejlboks
fra Windows. Det skete, når vinduet blev lukket, mens biblioteket på et
langsomt drev blev læst. Prøves i en proces for sig, for det er nedlukningen
af hele appen, der gik galt.
"""

from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SCRIPT = """
import sys, time
sys.path.insert(0, "tests")
from PySide6.QtCore import QTimer
from sangoptager import app
from sangoptager.ui import main_window as mw
from uihelpers import StubRecorder

def slow(root):
    time.sleep(20)          # et netværksdrev, der ikke svarer
    return []

app._THREAD_WAIT_MS = 200
app.notify_existing_instance = lambda: False
mw.DualRecorder = StubRecorder
mw.collect_titles = slow
mw.can_self_update = lambda: False
shown = mw.MainWindow.showEvent

def show(self, event):
    shown(self, event)
    QTimer.singleShot(150, self.close)
mw.MainWindow.showEvent = show
sys.argv = ["sangoptager"]
sys.exit(app.main())
"""


def test_closing_while_the_library_is_being_read(tmp_path):
    env = dict(os.environ, HOME=str(tmp_path), APPDATA=str(tmp_path),
               USERPROFILE=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    proc = subprocess.run([sys.executable, "-c", _SCRIPT], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "Destroyed while" not in proc.stderr
