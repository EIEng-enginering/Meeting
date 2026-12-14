"""Faults a person met while using the program: each one stays fixed. All words here are invented."""
import hashlib
import tempfile
import time
import unittest
import uuid
from pathlib import Path

import helpers                                   # sets the offscreen platform before Qt is loaded

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from minutes import export
from minutes.ai.source import build_source
from minutes.link import audio_chunks as ac
from minutes.link import transcript_store as ts
from minutes.link.server import SessionStore
from minutes.app import make_window
from minutes.meetings import Meetings
from minutes.minutes_store import MinutesStore
from minutes.ui.review_dialog import SECTIONS, ReviewDialog


class UsabilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def window(self):
        self.windows.append(make_window(self.root))
        return self.windows[-1]

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.02)

    def test_typing_in_the_large_box_stays_in_the_item_being_edited(self):
        meeting_id = Meetings(self.root).add("Editing", "TEAM")["id"]
        dialog = ReviewDialog(self.root, meeting_id, actor=lambda: "Alex", draft_id=MinutesStore(self.root, meeting_id).add_blank())
        self.windows.append(dialog)
        dialog.tabs.setCurrentIndex(list(SECTIONS).index("actions") + 1)
        dialog.add_item()
        dialog.add_item()
        dialog.show()
        table = dialog.tables["actions"]
        for column, words in ((1, "Book the crane"), (2, "Priya")):
            table.setCurrentCell(1, column)
            dialog.cell_text.setFocus()
            dialog.cell_text.selectAll()
            QTest.keyClicks(dialog.cell_text, words)
        self.assertEqual((dialog.content["actions"][1]["what"], dialog.content["actions"][1]["who"]), ("Book the crane", "Priya"))
        self.assertEqual(table.item(1, 2).text(), "Priya")

    def test_names_typed_one_per_line_are_listed_with_commas(self):
        meeting = {"title": "T", "type": "TEAM", "created": "2026-12-13T09:00", "details": {"attendees": "Alex Example\nSam Example,\n\nJordan Example"}}
        model = export.document_model(meeting, {}, None)
        self.assertEqual(model["fields"]["attendees"], "Alex Example, Sam Example, Jordan Example")
        self.assertEqual(model["fields"]["interests"], export.NOT_STATED)

    def test_buttons_follow_what_the_meeting_has_and_what_the_list_shows(self):
        window = self.window()
        window.new_meeting("Invented planning")
        self.assertTrue(window.link_btn.isEnabled())
        self.assertFalse(window.review_btn.isEnabled(), "there are no minutes to check yet")
        self.assertFalse(window.download_btn.isEnabled(), "there is no recording to save yet")
        window.search_edit.setText("nothing has this word")
        self.pump(0.8)
        self.assertFalse(window.delete_btn.isEnabled(), "a meeting the search has hidden cannot be deleted")
        window.search_edit.setText("")
        self.pump(0.8)
        self.assertEqual(window.meeting_list.count(), 1)
        self.assertTrue(window.delete_btn.isEnabled())

    def test_the_name_of_the_person_is_remembered(self):
        first = self.window()
        first.name_edit.setText("Alex Example")
        first.name_edit.editingFinished.emit()
        first.close()
        self.assertEqual(self.window().name_edit.text(), "Alex Example")

    def test_the_wait_before_pressing_start_is_not_reported_as_missing_sound(self):
        meeting_id = Meetings(self.root).add("Late start", "TEAM")["id"]
        store = SessionStore(self.root / "sessions", meeting_id)

        def recording(first_number):
            sid = helpers.session(store)
            raw = helpers.wav(10000)
            ac.add_chunk(store, {"schema": "eie.wlink.audio/1", "session_id": sid, "seq": first_number, "start_offset_ms": 6000, "duration_ms": 10000,
                                 "codec": "audio/wav", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}, raw, str(uuid.uuid4()))
            return sid

        started_late, first_piece_lost = recording(0), recording(1)
        self.assertEqual(ts.timeline(store, started_late)[0]["gap_kind"], "BEFORE_START")
        self.assertIn("recording had not started", ts.text_of_session(store, started_late))
        self.assertEqual(ts.timeline(store, first_piece_lost)[0]["gap_kind"], "UNDECLARED", "a lost first piece is still a fault")
        warnings = build_source(self.root, meeting_id)["warnings"]
        self.assertEqual(len([w for w in warnings if "gap" in w]), 1, warnings)

    def test_a_long_transcript_window_refreshes_quickly(self):
        meeting_id = Meetings(self.root).add("Long", "TEAM")["id"]
        helpers.add_audio(self.root, meeting_id, [(i * 1000, f"Invented sentence number {i}.") for i in range(600)])
        window = self.window()
        window.show_transcript()
        self.pump(0.2)
        started = time.monotonic()
        window.transcript_dialog.reload(verify=False)              # what happens when new words arrive
        self.app.processEvents()
        self.assertLess(time.monotonic() - started, 3.0)

    def test_damaged_and_missing_sound_is_still_found(self):
        store = SessionStore(self.root / "sessions", Meetings(self.root).add("Sound", "TEAM")["id"])
        sid = helpers.session(store)
        raw = ac.wav_header(32000) + bytes(32000)
        digest = hashlib.sha256(raw).hexdigest()
        for seq in range(5):
            ac.add_chunk(store, {"schema": "eie.wlink.audio/1", "session_id": sid, "seq": seq, "start_offset_ms": seq * 1000,
                                 "duration_ms": 1000, "codec": "audio/wav", "sha256": digest, "bytes": len(raw)}, raw, str(uuid.uuid4()))
        self.assertTrue(ac.verify(store, sid)["ok"])
        ac.chunk_path(store, sid, 1).write_bytes(b"not the sound that was recorded")
        ac.chunk_path(store, sid, 3).unlink()
        result = ac.verify(store, sid)
        self.assertEqual((result["ok"], result["damaged"], result["missing"]), (False, [1], [3]))

if __name__ == "__main__":
    unittest.main()
