"""Shared by the tests: invented meetings, put straight into the store (no phone, no speech engine)."""
import hashlib
import math
import os
import struct
import sys
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from minutes.link import audio_chunks as ac
from minutes.link import transcript_store as ts
from minutes.link import typed_notes
from minutes.link.server import SessionStore
from minutes.link.transcribe import Segment, Transcript


def wav(ms=1000):
    data = b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(16 * ms))
    return ac.wav_header(len(data)) + data


def session(store, source="AUDIO"):
    sid = str(uuid.uuid4())
    audio = source == "AUDIO"
    profile = {"id": "A_RECORD_THEN_GENERATE" if audio else "E_TYPED_NOTES"}
    store.create({"session_id": sid, "case_id": store.case_id, "workshop_type": "TEAM", "capture_source": source, "mode_profile": profile,
                  "consent": {"announced_utc": "2026-12-13T00:00:00Z", "announced_by": "Invented Person", "text_version": "v1",
                              "participants_informed": True, "audio_allowed": audio}}, str(uuid.uuid4()))
    return sid


def add_audio(data_root, meeting_id, lines, chunk_ms=10000):
    """lines: [(start_ms, text)] inside one stretch of audio."""
    store = SessionStore(Path(data_root) / "sessions", meeting_id)
    sid = session(store)
    total = max(start for start, _ in lines) + chunk_ms
    count = total // chunk_ms + (1 if total % chunk_ms else 0)
    for seq in range(count):
        raw = wav(chunk_ms)
        meta = {"schema": "eie.wlink.audio/1", "session_id": sid, "seq": seq, "start_offset_ms": seq * chunk_ms, "duration_ms": chunk_ms,
                "codec": "audio/wav", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        ac.add_chunk(store, meta, raw, str(uuid.uuid4()))
    segments = tuple(Segment(start, start + 900, text) for start, text in lines)
    run = {"first_seq": 0, "last_seq": count - 1, "start_offset_ms": 0, "end_offset_ms": count * chunk_ms}
    ts.save_run(store, sid, run, Transcript(segments, count * chunk_ms, 0.1, {"engine": "fake"}), "tester")
    return sid


def add_note(data_root, meeting_id, text, offset=1000, marks=("NONE",)):
    store = SessionStore(Path(data_root) / "sessions", meeting_id)
    sid = session(store, "TYPED_NOTE")
    typed_notes.add(store, {"schema": "eie.wlink.note/1", "note_id": str(uuid.uuid4()), "session_id": sid, "offset_ms": offset,
                            "text": text, "marks": list(marks)}, str(uuid.uuid4()))
    return sid
