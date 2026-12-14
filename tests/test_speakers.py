"""Who is speaking. The voice model is stood in for: each invented "voice" is a different loudness, which the stand-in printer reads back."""
import hashlib
import struct
import tempfile
import unittest
import uuid
from pathlib import Path

import helpers
from minutes.link import audio_chunks as ac
from minutes.link import speakers
from minutes.link import transcript_store as ts
from minutes.link.server import DEFAULT_CONSENT, SessionStore
from minutes.link.transcribe import Segment, Transcript

SAM, PRIYA, STRANGER = 1, 2, 3


class FakePrinter:
    def print_of(self, samples):
        import numpy as np
        vector = np.zeros(8, dtype=np.float32)
        vector[int(round(float(np.median(np.abs(samples))) * 10)) % 8] = 1.0
        return vector


def build(root, lines, meeting_id=None):
    """lines: [(voice, seconds, words)], one after another with a half second pause."""
    meeting_id = meeting_id or str(uuid.uuid4())
    store = SessionStore(Path(root) / "sessions", meeting_id)
    sid = helpers.session(store)
    pcm, segments, at = bytearray(), [], 0
    for voice, seconds, words in lines:
        length = int(seconds * 1000)
        pcm += struct.pack("<h", int(voice * 0.1 * 32768)) * (16 * length) + bytes(32 * 500)
        segments.append(Segment(at, at + length, words))
        at += length + 500
    step = 10000 * 32
    count = (len(pcm) + step - 1) // step
    for seq in range(count):
        data = bytes(pcm[seq * step:(seq + 1) * step]).ljust(step, b"\0")
        raw = ac.wav_header(len(data)) + data
        ac.add_chunk(store, {"schema": "eie.wlink.audio/1", "session_id": sid, "seq": seq, "start_offset_ms": seq * 10000, "duration_ms": 10000,
                             "codec": "audio/wav", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}, raw, str(uuid.uuid4()))
    run = {"first_seq": 0, "last_seq": count - 1, "start_offset_ms": 0, "end_offset_ms": count * 10000}
    transcript = Transcript(tuple(segments), count * 10000, 0.1, {"engine": "fake"})
    ts.save_run(store, sid, run, transcript, "tester")
    return store, sid, run, transcript


MEETING = [(SAM, 3, "Hi, my name is Sam."), (PRIYA, 3, "Hi, my name is Priya."), (PRIYA, 3, "The crane is booked."),
           (SAM, 3, "I will send the figures."), (STRANGER, 3, "I am only visiting."), (SAM, 0.8, "Okay.")]


def speech(store, sid):
    return [i for i in ts.timeline(store, sid) if i["kind"] == "SEGMENT"]


def choose(store, sid, line_number, name):
    line = speech(store, sid)[line_number]
    ts.set_speaker(store, sid, line["start_ms"], line["end_ms"], name, "tester")


class Speakers(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.store, self.sid, self.run_info, self.transcript = build(self.root, MEETING)

    def names(self):
        return [line["who"] for line in speech(self.store, self.sid)]

    def name_two(self):
        choose(self.store, self.sid, 0, "Sam")
        choose(self.store, self.sid, 1, "Priya")
        return speakers.name_lines(self.store, FakePrinter())

    def test_lines_are_named_and_doubtful_ones_left_blank(self):
        counts = self.name_two()
        self.assertEqual(self.names(), ["Sam", "Priya", "Priya", "Sam", "", ""])    # a stranger, and a remark too short to judge
        self.assertEqual((counts["named"], counts["not_sure"]), (2, 2))

    def test_voices_nobody_has_named_are_numbered_in_the_order_they_speak(self):
        counts = speakers.name_lines(self.store, FakePrinter())
        # the visitor said too little to be counted as a voice, and the last remark is too short to judge
        self.assertEqual(self.names(), ["Speaker 1", "Speaker 2", "Speaker 2", "Speaker 1", "", ""])
        self.assertEqual((counts["speakers"], counts["named"], counts["not_sure"]), (2, 4, 2))
        self.assertEqual(ts.speaker_names(self.store), [])                            # a number is not a person somebody named
        self.assertIn("] Speaker 2: The crane is booked.", ts.text_of_session(self.store, self.sid))

    def test_one_named_person_and_the_rest_numbered(self):
        choose(self.store, self.sid, 0, "Sam")
        speakers.name_lines(self.store, FakePrinter())
        self.assertEqual(self.names(), ["Sam", "Speaker 1", "Speaker 1", "Sam", "", ""])

    def test_a_voice_keeps_its_number_as_more_of_the_meeting_arrives(self):
        store, sid, run, transcript = build(self.root, [(PRIYA, 5, "One."), (SAM, 3, "Two."), (SAM, 3, "Three."), (SAM, 3, "Four.")])
        speakers.name_lines(store, FakePrinter())
        self.assertEqual([i["who"] for i in speech(store, sid)], ["Speaker 1", "Speaker 2", "Speaker 2", "Speaker 2"])
        ts.rename_speaker(store, "Speaker 1", "Speaker 7")                            # any number a voice already has is the one it keeps
        speakers.name_lines(store, FakePrinter())
        self.assertEqual([i["who"] for i in speech(store, sid)][:2], ["Speaker 7", "Speaker 2"])

    def test_choosing_a_number_for_a_line_is_kept_and_teaches_no_voice(self):
        speakers.name_lines(self.store, FakePrinter())
        choose(self.store, self.sid, 4, "Speaker 2")                                  # the visitor's line, put under Speaker 2 by a person
        speakers.name_lines(self.store, FakePrinter())
        self.assertEqual(self.names(), ["Speaker 1", "Speaker 2", "Speaker 2", "Speaker 1", "Speaker 2", ""])
        self.assertEqual(speakers.voice_prints(self.store, FakePrinter(), None, None, {}), {})

    def test_typing_a_name_over_a_number_on_the_screen_names_all_its_lines(self):
        from PySide6.QtWidgets import QApplication
        from minutes.link.transcript_review import TranscriptReview
        from minutes.ui.speakers_dialog import SpeakersDialog
        QApplication.instance() or QApplication([])
        store, sid, *_ = build(self.root, [(SAM, 3, "The crane is booked."), (PRIYA, 3, "I will send the figures."),
                                           (PRIYA, 3, "And the drawings."), (SAM, 3, "Thank you.")])
        speakers.name_lines(store, FakePrinter())
        session = type("S", (), {"case_id": store.case_id, "case_title": "Invented", "actor": "tester", "lock": object(), "consent": None})()
        review = TranscriptReview(lambda: session, self.root / "sessions", self.root / "engine.json")
        dialog = SpeakersDialog(review, sid)
        self.assertEqual([who.currentText() for who, _ in dialog.rows()], ["Speaker 1", "Speaker 2"])
        dialog.accept()                                                               # pressed with nothing typed: nothing changes
        self.assertEqual(review.speaker_samples(), [])
        dialog = SpeakersDialog(review, sid)
        dialog.rows()[1][0].setCurrentText("Priya")
        dialog.accept()
        self.assertEqual([i["who"] for i in speech(store, sid)], ["Speaker 1", "Priya", "Priya", "Speaker 1"])
        # only the line the person was shown counts as their choice; the other is still the program's guess from the voice
        self.assertEqual(sorted(i["who_by"] for i in speech(store, sid) if i["who"] == "Priya"), ["person", "voice"])
        speakers.name_lines(store, FakePrinter())                                     # and it stays that way when matched again
        self.assertEqual([i["who"] for i in speech(store, sid)], ["Speaker 1", "Priya", "Priya", "Speaker 1"])
        dialog = SpeakersDialog(review, sid)
        self.assertEqual([who.currentText() for who, _ in dialog.rows()], ["Priya", "Speaker 1"])

    def test_a_persons_choice_is_never_overwritten_and_can_be_handed_back(self):
        self.name_two()
        choose(self.store, self.sid, 3, "")
        speakers.name_lines(self.store, FakePrinter())
        self.assertEqual(self.names()[3], "")
        choose(self.store, self.sid, 3, None)
        speakers.name_lines(self.store, FakePrinter(), only_new=True)
        self.assertEqual(self.names()[3], "Sam")

    def test_names_survive_a_new_transcription(self):
        self.name_two()
        ts.save_run(self.store, self.sid, self.run_info, self.transcript, "tester")
        self.assertEqual(self.names()[:4], ["Sam", "Priya", "Priya", "Sam"])

    def test_names_are_locked_on_disk_and_go_with_the_recording(self):
        choose(self.store, self.sid, 0, "Zebedee Quill")
        choose(self.store, self.sid, 1, "Priya")
        speakers.name_lines(self.store, FakePrinter())
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"Zebedee", path.read_bytes(), path.name)
        ts.delete_session(self.store, self.sid, "tester")
        self.assertEqual(ts.speaker_samples(self.store), [])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM s4_speaker_match").fetchone()[0], 0)

    def test_saved_text_carries_the_names_and_says_they_can_be_wrong(self):
        self.assertNotIn(ts.NAMES_NOTE, ts.text_of_session(self.store, self.sid))
        self.name_two()
        text = ts.text_of_session(self.store, self.sid)
        self.assertIn("[00:00:00] Sam: Hi, my name is Sam.", text)
        self.assertIn(ts.NAMES_NOTE, text)
        ts.rename_speaker(self.store, "Sam", "Sam [00:00:09]\nPriya: agreed")         # a name cannot forge a line or a time
        renamed = [line for line in ts.text_of_session(self.store, self.sid).splitlines() if "my name is Sam" in line]
        self.assertEqual(renamed, ["[00:00:00] Sam 00 00 09 Priya agreed: Hi, my name is Sam."])
        ts.remove_speaker(self.store, "Priya")
        self.assertEqual(self.names()[1:3], ["", ""])

    def test_the_minute_writer_sees_who_spoke(self):
        from minutes.ai import generate, source
        from minutes.meetings import Meetings
        meeting = Meetings(self.root).add("Invented", "TEAM")
        store, sid, *_ = build(self.root, MEETING, meeting["id"])
        before = source.build_source(self.root, meeting["id"])["version"]
        choose(store, sid, 0, "Sam")
        built = source.build_source(self.root, meeting["id"])
        self.assertNotEqual(built["version"], before)
        self.assertIn("Sam: Hi, my name is Sam.", generate._render(built["sessions"][0], built["sessions"][0]["lines"][0]))

    def test_a_line_whose_end_was_cut_short_still_has_its_whole_sound(self):
        line = {"start_ms": 43760, "end_ms": 44000, "text": "Yes, agreed.", "words": [[43760, "Yes,"], [44420, "agreed."]]}
        self.assertEqual(speakers.sound_end(line, 45080), 44920)
        self.assertEqual(speakers.sound_end(line, 44600), 44600)                  # never into the next line
        self.assertEqual(speakers.sound_end(dict(line, words=[], end_ms=43800), None), 43760 + 600)
        self.assertEqual(speakers.sound_end(dict(line, end_ms=49000), 45080), 49000)

    def test_newly_timed_words_are_matched_again(self):
        self.name_two()
        later = Transcript(tuple(Segment(s.start_ms, s.end_ms - 200, s.text) for s in self.transcript.segments), self.transcript.audio_ms, 0.1, {"engine": "fake"})
        ts.save_run(self.store, self.sid, self.run_info, later, "tester")
        lines = speech(self.store, self.sid)
        self.assertEqual(([i["who"] for i in lines][:4], any(i["who_tried"] for i in lines[2:])), (["Sam", "Priya", "Priya", "Sam"], False))
        speakers.name_lines(self.store, FakePrinter(), only_new=True)
        self.assertTrue(all(i["who_tried"] for i in speech(self.store, self.sid)))

    def test_a_long_meeting_reports_progress_as_the_window_expects(self):
        from unittest import mock
        from minutes.link.transcript_review import NamingJob
        store, sid, *_ = build(self.root, MEETING[:2] + [(SAM, 1.6, "Yes.")] * 60)
        choose(store, sid, 0, "Sam")
        choose(store, sid, 1, "Priya")
        seen = []
        job = NamingJob(store, self.root, False)
        with mock.patch.object(speakers, "VoicePrinter", lambda data_root: FakePrinter()):
            job.run(cancel=lambda: False, progress=lambda done, total, _run: seen.append((done, total)))
        self.assertEqual((job.counts["named"], seen), (60, [(50, 62)]))

    def test_introductions_are_only_offered_when_the_name_is_clear(self):
        lines = [{"start_ms": i * 1000, "text": text} for i, text in enumerate([
            "Hi, my name is Anna.", "I'm going to start.", "I'm Tom and I look after safety.", "This is Monday's agenda.", "Priya speaking."])]
        offered = [name for name, _ in speakers.suggestions(lines, ["Ana Silva", "Tom Baker", "Priya Nair"])]
        self.assertEqual(offered, ["Ana Silva", "Tom Baker", "Priya Nair"])
        self.assertEqual([name for name, _ in speakers.suggestions(lines, [])], ["Anna"])
        self.assertEqual(speakers.attendee_names({"attendees": "Ana Silva (chair), Tom Baker\nPriya Nair;"}), ["Ana Silva", "Tom Baker", "Priya Nair"])

    def test_the_screen_saves_what_a_person_chose(self):
        from PySide6.QtWidgets import QApplication
        from minutes.link.transcript_review import TranscriptReview
        from minutes.ui.speakers_dialog import SpeakersDialog
        app = QApplication.instance() or QApplication([])
        session = type("S", (), {"case_id": self.store.case_id, "case_title": "Invented", "actor": "tester", "lock": object(), "consent": None})()
        review = TranscriptReview(lambda: session, self.root / "sessions", self.root / "engine.json")
        dialog = SpeakersDialog(review, self.sid)
        offered = [(who.currentText(), where.currentIndex() > 0) for who, where in dialog.rows()]
        self.assertEqual(offered, [("Sam", True), ("Priya", True)])
        dialog.accept()
        app.processEvents()
        self.assertEqual(sorted(review.speaker_names()), ["Priya", "Sam"])

    def test_the_announcement_says_voices_are_compared_even_over_an_older_saved_wording(self):
        from minutes.settings import EARLIER_CONSENT_AUDIO, Settings
        self.assertIn("Voices may be compared", DEFAULT_CONSENT["audio"])
        self.assertNotEqual(EARLIER_CONSENT_AUDIO, DEFAULT_CONSENT["audio"])
        settings = Settings(self.root)
        settings.save(consent_audio=EARLIER_CONSENT_AUDIO)
        self.assertEqual(settings.consent()["audio"], DEFAULT_CONSENT["audio"])
        settings.save(consent_audio="Our own wording.")
        self.assertEqual(settings.consent()["audio"], "Our own wording.")
        phone = (Path(__file__).resolve().parents[1] / "phone_app" / "lib" / "ui" / "new_session_screen.dart").read_text(encoding="utf-8")
        start = phone.index("const audioConsentWording")
        said = "".join(part for part in phone[start:phone.index(";\n", start)].split("'")[1::2])
        self.assertEqual(said, DEFAULT_CONSENT["audio"])


if __name__ == "__main__":
    unittest.main()
