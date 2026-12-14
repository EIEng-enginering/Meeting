"""End to end without a phone and without the real speech engine: a stand-in phone talks to the real link over HTTPS, the words come from a scripted engine.
Run from the program folder:  python -m unittest discover -s tests"""
import hashlib
import http.client
import json
import math
import os
import ssl
import struct
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QMessageBox

from minutes.app import make_window
from minutes.link import audio_chunks as ac
from minutes.link import transcribe as tr
from minutes.link import transcript_review as rv
from minutes.link import transcript_store as ts
from minutes.link.server import SessionStore


class StandInPhone:
    """Does what the phone app does on the wire. See contracts/ for the messages."""

    def __init__(self, payload):
        self.p, self.token = payload, None

    def call(self, method, path, body=None, content_type="application/json"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        c = http.client.HTTPSConnection(self.p["host"], self.p["port"], context=ctx, timeout=20)
        c.connect()
        assert hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest() == self.p["cert_sha256"], "certificate does not match the QR"
        headers = {"Content-Type": content_type}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        c.request(method, path, body=json.dumps(body).encode() if isinstance(body, dict) else body, headers=headers)
        r = c.getresponse()
        out = (r.status, json.loads(r.read()))
        c.close()
        return out

    def pair(self):
        status, data = self.call("POST", "/pair", {"schema": "eie.wlink.pair_request/1", "case_id": self.p["case_id"], "pair_token": self.p["pair_token"], "device_name": "Stand-in phone"})
        self.token = data.get("device_token")
        return status

    def new_recording(self):
        sid = str(uuid.uuid4())
        status, _ = self.call("POST", "/session", {"schema": "eie.wlink.session_request/1", "session_id": sid, "case_id": self.p["case_id"], "workshop_type": "CUSTOM", "capture_source": "AUDIO",
                                                   "consent": {"announced_utc": "2026-12-13T00:00:00Z", "announced_by": "Stand-in phone", "text_version": "audio-v1",
                                                               "participants_informed": True, "audio_allowed": True}})
        return status, sid

    def send(self, sid, seq, ms=1000):
        data = b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(16 * ms))
        raw = ac.wav_header(len(data)) + data
        return self.call("POST", f"/audio?session_id={sid}&seq={seq}&start_offset_ms={seq * ms}&duration_ms={ms}&sha256={hashlib.sha256(raw).hexdigest()}", raw, "audio/wav")[0]


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.window = make_window(self.root)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def pump(self, until, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if until():
                return True
            time.sleep(0.05)
        return False

    def test_a_meeting_is_recorded_transcribed_and_downloaded(self):
        engine = tr.FakeEngine([(100, 900, "Invented words about the budget.")])
        with patch.object(rv.EngineSettings, "build", lambda self, **kw: engine), patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.window.new_meeting("Invented board meeting")
            self.window.show_link()
            panel = self.window.panel
            panel.iface.setCurrentText("127.0.0.1")
            panel.port.setValue(0)
            panel.start()
            self.assertTrue(self.window.link.link.active, panel.status.text())
            phone = StandInPhone(panel.qr_payload)
            self.assertEqual(phone.pair(), 200)
            panel.audio.click()                                    # allow audio (the consent question is answered Yes)
            status, sid = phone.new_recording()
            self.assertEqual(status, 201)
            self.assertEqual(phone.send(sid, 0), 201)
            self.assertEqual(phone.send(sid, 1), 201)
            store = SessionStore(self.root / "sessions", self.window.session.case_id)
            self.assertTrue(self.pump(lambda: self.window.live is not None and not [i for i in ts.timeline(store, sid) if i["kind"] == "UNTRANSCRIBED"]), "no words appeared")
            result = self.window.review().export_all()
            self.assertIn("Meeting: Invented board meeting", result["text"])
            self.assertIn("Invented words about the budget.", result["text"])
            self.assertIn("COMPLETE", result["state"])
            worker = self.window.live
            self.window.new_meeting("Second invented meeting")     # switching stops the link and the speech program
            self.assertIsNone(self.window.link.link)
            self.assertIsNone(self.window.live)
            self.assertIsNone(worker._thread)
            with self.assertRaises(rv.ReviewError):
                self.window.review().export_all()                  # the new meeting has nothing yet
            self.assertIn("Invented words", ts.text_of_session(store, sid), "the first meeting keeps its words")


if __name__ == "__main__":
    unittest.main()
