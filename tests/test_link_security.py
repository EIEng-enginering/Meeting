import json
import socket
import tempfile
import time
import unittest
import uuid
from pathlib import Path

import helpers
from test_end_to_end import StandInPhone
from minutes.link import certs
from minutes.link.server import DEFAULT_CONSENT, WorkshopLink


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        cert, key, _ = certs.generate(root / "tls")
        self.link = WorkshopLink(str(uuid.uuid4()), root / "sessions", "Invented meeting", {"audio": "Our own wording."})
        self.link.start("127.0.0.1", 0, cert, key)
        self.phone = StandInPhone(self.link.pairing_payload())

    def tearDown(self):
        self.link.stop()
        self.temp.cleanup()

    def session(self, kind, sid=None):
        return self.phone.call("POST", "/session", {"schema": "eie.wlink.session_request/1", "session_id": sid or str(uuid.uuid4()), "case_id": self.link.case_id,
                                                    "workshop_type": kind, "capture_source": "TYPED_NOTE",
                                                    "consent": {"announced_utc": "2026-12-13T00:00:00Z", "announced_by": "P", "text_version": "v",
                                                                "participants_informed": True, "audio_allowed": False}})

    def test_the_phone_gets_the_consent_wording_and_the_new_meeting_types(self):
        status, data = self.phone.call("POST", "/pair", {"schema": "eie.wlink.pair_request/1", "case_id": self.link.case_id,
                                                         "pair_token": self.phone.p["pair_token"], "device_name": "Phone"})
        self.assertEqual(status, 200)
        self.assertEqual(data["consent"]["audio"], "Our own wording.")
        self.assertEqual(data["consent"]["notes"], DEFAULT_CONSENT["notes"])
        self.assertTrue(data["consent"]["audio_version"].startswith("audio-"))
        self.assertLessEqual(len(data["consent"]["audio_version"]), 40)
        self.phone.token = data["device_token"]
        for kind in ("BOARD", "TEAM", "PROJECT", "CLIENT", "OTHER", "CUSTOM"):
            self.assertEqual(self.session(kind)[0], 201, kind)
        self.assertEqual(self.session("HAZOP")[0], 400)
        sid = str(uuid.uuid4())
        first = self.session("TEAM", sid)
        self.assertEqual(first[0], 201)
        self.assertEqual(self.session("BOARD", sid)[0], 409, "the same id with other content is refused")

    def test_a_silent_connection_does_not_hold_up_the_phone(self):
        stalled = [socket.create_connection((self.phone.p["host"], self.phone.p["port"])) for _ in range(2)]
        try:
            started = time.monotonic()
            self.assertEqual(self.phone.pair(), 200)
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            for s in stalled:
                s.close()

    def test_one_device_cannot_take_every_connection(self):
        stalled = [socket.create_connection((self.phone.p["host"], self.phone.p["port"])) for _ in range(4)]
        try:
            time.sleep(0.3)
            extra = socket.create_connection((self.phone.p["host"], self.phone.p["port"]))
            extra.settimeout(2)
            try:
                self.assertEqual(extra.recv(1), b"")
            except ConnectionError:
                pass
            extra.close()
        finally:
            for s in stalled:
                s.close()


if __name__ == "__main__":
    unittest.main()
