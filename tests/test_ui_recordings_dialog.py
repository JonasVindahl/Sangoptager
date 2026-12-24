"""Listen over optagelser og rapporten om en dårlig optagelse."""

from __future__ import annotations

import datetime
import json
import os

import pytest
from PySide6.QtWidgets import QPushButton

from sangoptager.audio.capture import MIC_FILENAME
from sangoptager.rawarchive import list_recordings, raw_archive_dir
from sangoptager.ui import recordings_dialog as rd
from sangoptager.ui.recordings_dialog import RecordingsDialog, ReportDialog
from uihelpers import wait_until, write_wav

START = datetime.datetime(2026, 3, 1, 12, 0, 0)


def _archive(count):
    for i in range(count):
        when = START + datetime.timedelta(minutes=i)
        folder = os.path.join(raw_archive_dir(),
                              f"{when:%Y-%m-%d_%H-%M-%S}_Sang {i:03d}")
        os.makedirs(folder)
        write_wav(os.path.join(folder, MIC_FILENAME), 0.05)
        with open(os.path.join(folder, "info.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"titel": f"Sang {i:03d}"}, fh)


@pytest.fixture
def show(qapp, home):
    made = []

    def build(cls, *args):
        dlg = cls(*args)
        dlg.show()
        made.append(dlg)
        return dlg
    yield build
    for dlg in made:
        if getattr(dlg, "_worker", None) is not None:
            wait_until(lambda: dlg._worker is None, 5000)
        dlg.close()
        dlg.deleteLater()


def _report_buttons(dlg):
    return [b for b in dlg.findChildren(QPushButton) if b.text() == "Rapportér"]


def test_empty_list_says_so(show):
    dlg = show(RecordingsDialog, "")
    assert "ingen optagelser" in dlg.findChildren(rd.QLabel)[0].text()
    assert dlg._more.isHidden()


def test_newest_first_and_older_on_request(show):
    _archive(45)
    dlg = show(RecordingsDialog, "")
    names = [b.accessibleName() for b in _report_buttons(dlg)]
    assert len(names) == 20
    assert "Rapportér Sang 044" in names and "Rapportér Sang 024" not in names
    dlg._more.click()
    dlg._more.click()
    assert len(_report_buttons(dlg)) == 45
    assert not dlg._more.isEnabled()


def test_a_cross_or_a_text_is_needed(show, home):
    _archive(1)
    out = home / "Sync"
    out.mkdir()
    dlg = show(ReportDialog, list_recordings()[0], str(out))
    dlg._send.click()
    assert dlg._worker is None and not dlg.sent
    assert "kryds" in dlg._info.text()
    assert os.listdir(out) == []


def test_sending_puts_the_report_in_the_sync_folder(show, home):
    _archive(1)
    out = home / "Sync"
    out.mkdir()
    dlg = show(ReportDialog, list_recordings()[0], str(out))
    dlg._checks[0].setChecked(True)
    dlg._note.setText("Det knasede")
    dlg._send.click()
    assert wait_until(lambda: dlg.sent, 5000)
    assert dlg._pages.currentIndex() == 1
    reports = [name for name in os.listdir(out / "_rapporter")
               if not name.startswith(".")]
    assert len(reports) == 1
    assert MIC_FILENAME in os.listdir(out / "_rapporter" / reports[0])
    assert list_recordings()[0].reported


def test_failed_report_can_be_tried_again(show, home, monkeypatch):
    _archive(1)

    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(rd, "write_report", full)
    dlg = show(ReportDialog, list_recordings()[0], str(home))
    dlg._checks[0].setChecked(True)
    dlg._send.click()
    assert wait_until(lambda: dlg._send.text() == "Prøv igen", 5000)
    assert not dlg.sent and dlg._send.isEnabled()
    assert "space" not in dlg._info.text()
    monkeypatch.setattr(rd, "write_report", lambda *args: "")
    dlg._send.click()
    assert wait_until(lambda: dlg.sent, 5000)


def test_a_reply_is_shown_next_to_the_song(show, home):
    _archive(2)
    sync = home / "Sync"
    folder = sync / "_rapporter" / "2026-03-02_10-00-00_Sang 000"
    folder.mkdir(parents=True)
    (folder / "svar.txt").write_text("Den er <b>rettet</b>.", encoding="utf-8")
    rec = list_recordings()[-1]
    with open(os.path.join(rec.path, "rapporteret.txt"), "w",
              encoding="utf-8") as fh:
        fh.write(f"2026-03-02\n{folder.name}")
    dlg = show(RecordingsDialog, str(sync))
    replies = [label for label in dlg.findChildren(rd.QLabel)
               if label.text().startswith("Svar fra Jonas")]
    assert [r.text() for r in replies] == ["Svar fra Jonas: Den er <b>rettet</b>."]
    assert replies[0].textFormat() == rd.Qt.PlainText


def test_the_list_shows_what_was_reported(show, monkeypatch):
    _archive(1)

    class Sent:
        def __init__(self, *args):
            self.sent = True

        def exec(self):
            return 0
    monkeypatch.setattr(rd, "ReportDialog", Sent)
    dlg = show(RecordingsDialog, "")
    _report_buttons(dlg)[0].click()
    assert any(label.text() == "1. marts kl. 12.00, rapporteret i dag"
               for label in dlg.findChildren(rd.QLabel))
