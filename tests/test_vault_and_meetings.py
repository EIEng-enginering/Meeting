import tempfile
import unittest
from pathlib import Path

import helpers
from minutes import vault
from minutes.ai.source import build_source
from minutes.meetings import MeetingError, Meetings
from minutes.settings import Settings


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_round_trip_tamper_and_old_plain_data(self):
        v = vault.for_folder(self.root)
        sealed = v.seal(b"secret words")
        self.assertNotIn(b"secret", sealed)
        self.assertEqual(v.open(sealed), b"secret words")
        self.assertEqual(v.open(b"RIFF....plain"), b"RIFF....plain")
        self.assertEqual(v.open_text(v.seal_text("héllo")), "héllo")
        with self.assertRaises(vault.VaultError):
            v.open(sealed[:-1] + bytes([sealed[-1] ^ 1]))

    def test_recovery_key_restores_and_a_missing_key_is_never_replaced(self):
        v = vault.for_folder(self.root)
        sealed, recovery = v.seal(b"kept"), v.recovery_key()
        (self.root / vault.KEY_FILE).unlink()
        with self.assertRaises(vault.VaultError):
            vault.Vault(self.root)
        wrong = ("A" if recovery[0] != "A" else "B") + recovery[1:]
        with self.assertRaises(vault.VaultError):
            vault.restore_key(self.root, wrong)
        vault.restore_key(self.root, recovery.lower())
        self.assertEqual(vault.for_folder(self.root).open(sealed), b"kept")

    def test_nothing_from_a_meeting_is_readable_on_disk(self):
        meetings = Meetings(self.root)
        m = meetings.add("Quarterly Zebra review", "BOARD")
        meetings.update(m["id"], details={"attendees": "Ms Pangolin"})
        helpers.add_audio(self.root, m["id"], [(100, "The marmalade budget was approved.")])
        helpers.add_note(self.root, m["id"], "Follow up the platypus contract")
        Settings(self.root).save(replacements="Narwhal Ltd = Client A")
        everything = b"".join(p.read_bytes() for p in self.root.rglob("*") if p.is_file())
        for word in (b"Zebra", b"Pangolin", b"marmalade", b"platypus", b"Narwhal", b"Invented Person", b"RIFF"):
            self.assertNotIn(word, everything, word)
        source = build_source(self.root, m["id"])
        self.assertIn("marmalade", source["sessions"][0]["lines"][0]["text"])

    def test_rename_search_and_delete(self):
        meetings = Meetings(self.root)
        a, b = meetings.add("Alpha board", "BOARD"), meetings.add("Beta project", "PROJECT")
        helpers.add_audio(self.root, b["id"], [(100, "We discussed the gearbox.")])
        meetings.update(a["id"], title="Gamma board")
        self.assertEqual([m["id"] for m in meetings.search("gamma")], [a["id"]])
        text = lambda mid: " ".join(x["text"] for s in build_source(self.root, mid)["sessions"] for x in s["lines"])
        self.assertEqual([m["id"] for m in meetings.search("gearbox project", text)], [b["id"]])
        meetings.delete(b["id"])
        self.assertEqual([m["id"] for m in meetings.all()], [a["id"]])
        self.assertFalse(list((self.root / "sessions").glob(b["id"] + "*")))

    def test_a_damaged_list_is_an_error_not_an_empty_list(self):
        meetings = Meetings(self.root)
        meetings.add("One")
        meetings.path.write_bytes(b"not json")
        with self.assertRaises(MeetingError):
            meetings.all()


if __name__ == "__main__":
    unittest.main()
