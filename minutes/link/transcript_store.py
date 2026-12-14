"""Stage 4.4: where transcripts live. No network, no AI, never the case file.

Transcripts are kept in the SEPARATE phone-session store (`<case_id>.wlink.sqlite`), in insert-only tables:
* `s4_transcript_run`: one engine run over one unbroken stretch of audio (engine, program and model hashes, audio length, wall time, who started it,
  and a hash of the exact chunks it listened to, so a later change to the audio can be shown as STALE);
* `s4_transcript_segment`: what the engine said, exactly as it said it (never edited);
* `s4_transcript_correction`: a person's corrected wording for one segment, who and when and an optional reason. The latest correction is what is
  shown; every earlier one and the engine's original stay readable. Reverting is itself a recorded correction.
Who is speaking (see speakers.py) is kept beside the words, by stretch of time, so it survives a new transcription:
* `s4_speaker_sample`: what a PERSON decided about a stretch: this is Sam (which also serves as a sample of Sam's voice), or nobody in particular; rows marked `learnt:` are
  further lines of a voice just named, used only to recognise it;
* `s4_speaker_match`: the name the program matched to a line by its voice ('' when it was not sure). No voice print is ever stored.

A new transcription of the same audio is a NEW run; the older run is kept but no longer shown: a run is current until a later run covers any of the same
chunks. The live transcript writes many short DRAFT runs while a meeting is recorded and replaces them with longer ones afterwards (see live_transcript).
`delete_audio` removes the sound and keeps the words. The one exception to insert-only is `delete_session`: the owner removing a whole recording.
Text read from here is untrusted data: display it as plain text only.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from bisect import bisect_left
from datetime import datetime

from .. import edition
from .audio_chunks import _analyse, _read, audio_dir, before_start, init as audio_init, removed_seqs
from .server import LinkError, canonical, now, uid
from .transcribe import Segment, Transcript, find_tags

MAX_CORRECTION_CHARS = 4000
MAX_REASON_CHARS = 200
MAX_RUNS_PER_SESSION = 5000   # a live draft is one run per piece of about 30 s; 16 hours is about 2000 pieces, plus the longer runs that replace them
MAX_CORRECTIONS_PER_SEGMENT = 200
MAX_NAME_CHARS = 60
MIN_MS_PER_WORD = 120          # nobody speaks faster; a line with less time than this is often a repeat the engine made at a cut
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def init(db) -> None:
    audio_init(db)
    db.executescript("""
      CREATE TABLE IF NOT EXISTS s4_transcript_run(
        run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, created_utc TEXT NOT NULL, actor TEXT NOT NULL,
        first_seq INTEGER NOT NULL, last_seq INTEGER NOT NULL, start_offset_ms INTEGER NOT NULL, end_offset_ms INTEGER NOT NULL,
        chunks_sha256 TEXT NOT NULL, audio_ms INTEGER NOT NULL, wall_s REAL NOT NULL, engine TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS s4_transcript_segment(
        run_id TEXT NOT NULL REFERENCES s4_transcript_run(run_id), idx INTEGER NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
        text TEXT NOT NULL, flags TEXT NOT NULL, words TEXT NOT NULL, PRIMARY KEY(run_id, idx));
      CREATE TABLE IF NOT EXISTS s4_transcript_correction(
        correction_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, idx INTEGER NOT NULL, text TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL, occurred_utc TEXT NOT NULL,
        FOREIGN KEY(run_id, idx) REFERENCES s4_transcript_segment(run_id, idx));
      CREATE TABLE IF NOT EXISTS s4_speaker_sample(
        session_id TEXT NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, name TEXT NOT NULL, actor TEXT NOT NULL, occurred_utc TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS s4_speaker_match(
        session_id TEXT NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, name TEXT NOT NULL, PRIMARY KEY(session_id, start_ms, end_ms));
      CREATE TRIGGER IF NOT EXISTS s4_transcript_run_no_update BEFORE UPDATE ON s4_transcript_run BEGIN SELECT RAISE(ABORT, 'transcript runs are insert-only'); END;
      CREATE TRIGGER IF NOT EXISTS s4_transcript_run_no_delete BEFORE DELETE ON s4_transcript_run BEGIN SELECT RAISE(ABORT, 'transcript runs are insert-only'); END;
      CREATE TRIGGER IF NOT EXISTS s4_transcript_segment_no_update BEFORE UPDATE ON s4_transcript_segment BEGIN SELECT RAISE(ABORT, 'transcript segments are insert-only'); END;
      CREATE TRIGGER IF NOT EXISTS s4_transcript_segment_no_delete BEFORE DELETE ON s4_transcript_segment BEGIN SELECT RAISE(ABORT, 'transcript segments are insert-only'); END;
      CREATE TRIGGER IF NOT EXISTS s4_transcript_correction_no_update BEFORE UPDATE ON s4_transcript_correction BEGIN SELECT RAISE(ABORT, 'corrections are insert-only'); END;
      CREATE TRIGGER IF NOT EXISTS s4_transcript_correction_no_delete BEFORE DELETE ON s4_transcript_correction BEGIN SELECT RAISE(ABORT, 'corrections are insert-only'); END;
    """)


def _guard() -> None:
    if edition.is_demo():
        raise LinkError(403, 'DEMO_EDITION')


def delete_session(store, sid: str, actor: str) -> dict:
    """Remove one audio session for good, at the owner's request: audio files, transcripts, corrections, gaps and the session record with the names in it.
    Only a note that this id was deleted (when, by whom, how long) is kept, so that the phone cannot put it back. All or nothing: if a file is in use,
    nothing is removed."""
    _guard()
    session = store.get(sid)
    sid = session['session_id']
    if session['capture_source'] != 'AUDIO':
        raise LinkError(409, 'AUDIO_SESSION_MISMATCH')
    folder = audio_dir(store) / sid
    parked = folder.with_name(sid + '.deleting')
    if folder.is_symlink() or parked.is_symlink():
        raise LinkError(400, 'INVALID_STORE')
    with store.connect() as db:
        init(db)                                     # executescript commits, so the tables are made before the transaction below
    moved = False
    try:
        with store.connect() as db:
            db.execute('PRAGMA secure_delete=ON')    # overwrite removed rows rather than only forgetting where they are
            db.execute('BEGIN IMMEDIATE')            # a chunk arriving from the phone waits, then finds no session
            if folder.exists():
                os.rename(folder, parked)            # Windows refuses while a file inside is open
                moved = True
            chunks, audio_ms = db.execute('SELECT count(*),coalesce(sum(duration_ms),0) FROM s4_audio_chunk WHERE session_id=?', (sid,)).fetchone()
            guards = db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name LIKE 's4_transcript_%_no_delete'").fetchall()
            for name, _ in guards:
                db.execute(f'DROP TRIGGER {name}')
            for table in ('s4_transcript_correction', 's4_transcript_segment'):
                db.execute(f'DELETE FROM {table} WHERE run_id IN (SELECT run_id FROM s4_transcript_run WHERE session_id=?)', (sid,))
            for table in ('s4_transcript_run', 's4_audio_chunk', 's4_audio_gap', 's4_audio_removed', 's4_speaker_sample', 's4_speaker_match'):
                db.execute(f'DELETE FROM {table} WHERE session_id=?', (sid,))
            for _, sql in guards:
                db.execute(sql)                      # the insert-only protection is back before anything is committed
            db.execute('DELETE FROM capture_session WHERE id=?', (sid,))
            db.execute("DELETE FROM link_event WHERE json_extract(payload,'$.session_id')=?", (sid,))
            db.execute('INSERT INTO deleted_session VALUES(?,?,?,?,?)', (sid, now(), actor, chunks, audio_ms))
    except BaseException as exc:
        if moved:
            os.rename(parked, folder)
        if isinstance(exc, PermissionError):
            raise LinkError(409, 'AUDIO_IN_USE') from exc
        raise
    if moved:
        shutil.rmtree(parked, ignore_errors=True)
    return {'chunks': chunks, 'audio_ms': audio_ms, 'files_left': str(parked) if parked.exists() else None}


def delete_audio(store, sid: str, actor: str) -> dict:
    """Remove the SOUND of one recording and keep its words: transcripts, corrections, times and gaps stay. Chunks that never got words are lost
    (the window says how much before it asks). All or nothing: if a file is in use, nothing is removed."""
    _guard()
    session = store.get(sid)
    sid = session['session_id']
    if session['capture_source'] != 'AUDIO':
        raise LinkError(409, 'AUDIO_SESSION_MISMATCH')
    folder = audio_dir(store) / sid
    parked = folder.with_name(sid + '.deleting')
    if folder.is_symlink() or parked.is_symlink():
        raise LinkError(400, 'INVALID_STORE')
    moved = False
    with store.connect() as db:
        init(db)
    try:
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if folder.exists():
                shutil.rmtree(parked, ignore_errors=True)
                os.rename(folder, parked)
                moved = True
            rows = db.execute('SELECT seq,duration_ms FROM s4_audio_chunk WHERE session_id=? AND seq NOT IN (SELECT seq FROM s4_audio_removed WHERE session_id=?)', (sid, sid)).fetchall()
            stamp = now()
            db.executemany('INSERT INTO s4_audio_removed VALUES(?,?,?,?)', [(sid, seq, stamp, actor) for seq, _ in rows])
            store.event('audio_removed', {'session_id': sid, 'chunks': len(rows)}, db)
    except BaseException as exc:
        if moved:
            os.rename(parked, folder)
        if isinstance(exc, PermissionError):
            raise LinkError(409, 'AUDIO_IN_USE') from exc
        raise
    if moved:
        shutil.rmtree(parked, ignore_errors=True)
    return {'chunks': len(rows), 'audio_ms': sum(ms for _, ms in rows), 'files_left': str(parked) if parked.exists() else None}


def clean_display(text: str) -> str:
    """Engine and person text is untrusted: drop control characters (keeps tab and newlines) before it reaches a widget or a file."""
    return _CONTROL.sub('', text if isinstance(text, str) else '')


def chunks_fingerprint(chunks) -> str:
    """Hash of exactly which chunks (number and content hash) an engine run listened to."""
    return hashlib.sha256(canonical([[c[0], c[3]] for c in chunks]).encode('utf-8')).hexdigest()


def _run_chunks(store, sid, first_seq, last_seq):
    chunks, _ = _read(store, sid)
    return [c for c in chunks if first_seq <= c[0] <= last_seq]


# ------------------------------------------------------------------------------------------------ writing
def _current_ids(rows) -> set:
    """`rows` are (run_id, first_seq, last_seq) in the order the runs were made. A run is current unless a later current run covers any of its chunks."""
    claimed, current = set(), set()
    for run_id, first, last in reversed(rows):
        seqs = range(first, last + 1)
        if not any(s in claimed for s in seqs):
            current.add(run_id)
            claimed.update(seqs)
    return current


def save_run(store, sid: str, run: dict, transcript: Transcript, actor: str, *, only_if: str = '') -> str:
    """Stores one finished engine run (all segments, or none). `run` is an item of audio_chunks.runs_with_files; `actor` is the person who started it.
    `only_if` protects what is already there from an automatic run: 'uncovered' refuses if any of these chunks already has words;
    'uncorrected' refuses if it would hide a line a person has corrected."""
    _guard()
    sid = uid(sid)
    if not isinstance(actor, str) or not actor.strip():
        raise LinkError(400, 'INVALID_ACTOR')
    run_id = str(uuid.uuid4())
    with store.connect() as db:
        init(db)                                         # before BEGIN: executescript commits any open transaction
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM capture_session WHERE id=?', (sid,)).fetchone() is None:
            raise LinkError(404, 'SESSION_NOT_FOUND')
        if only_if:
            rows = db.execute('SELECT run_id,first_seq,last_seq FROM s4_transcript_run WHERE session_id=? ORDER BY created_utc,rowid', (sid,)).fetchall()
            current = _current_ids(rows)
            hit = [r[0] for r in rows if r[0] in current and r[1] <= run['last_seq'] and run['first_seq'] <= r[2]]
            if only_if == 'uncovered' and hit:
                raise LinkError(409, 'ALREADY_TRANSCRIBED')
            if only_if == 'uncorrected' and any(db.execute('SELECT 1 FROM s4_transcript_correction WHERE run_id=?', (h,)).fetchone() for h in hit):
                raise LinkError(409, 'HAS_CORRECTIONS')
        if db.execute('SELECT count(*) FROM s4_transcript_run WHERE session_id=?', (sid,)).fetchone()[0] >= MAX_RUNS_PER_SESSION:
            raise LinkError(409, 'TRANSCRIPT_RUN_LIMIT')
        chunks = [c for c in db.execute('SELECT seq,start_offset_ms,duration_ms,sha256,bytes FROM s4_audio_chunk WHERE session_id=? ORDER BY seq', (sid,)).fetchall()
                  if run['first_seq'] <= c[0] <= run['last_seq']]
        if not chunks:
            raise LinkError(409, 'AUDIO_NOT_FOUND')
        db.execute('INSERT INTO s4_transcript_run VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (run_id, sid, now(), actor.strip(), run['first_seq'], run['last_seq'], run['start_offset_ms'], run['end_offset_ms'], chunks_fingerprint(chunks),
                    int(transcript.audio_ms), float(transcript.wall_s), canonical(transcript.engine)))
        for i, seg in enumerate(transcript.segments):
            db.execute('INSERT INTO s4_transcript_segment VALUES(?,?,?,?,?,?,?)',
                       (run_id, i, int(seg.start_ms), int(seg.end_ms), store.vault.seal_text(clean_display(seg.text)), canonical(list(seg.flags)),
                        store.vault.seal_text(canonical([[w.start_ms, clean_display(w.text)] for w in seg.words]))))
        store.event('transcript_run', {'session_id': sid, 'run_id': run_id, 'segments': len(transcript.segments)}, db)
    return run_id


def add_correction(store, run_id: str, idx: int, text: str, reason: str, actor: str) -> dict:
    """A person's wording for one segment. The engine's text is never changed; this is added beside it."""
    _guard()
    if not isinstance(text, str):
        raise LinkError(400, 'INVALID_CORRECTION')
    text = clean_display(text).strip()
    reason = clean_display(reason if isinstance(reason, str) else '').strip()
    if not text or len(text) > MAX_CORRECTION_CHARS or len(reason) > MAX_REASON_CHARS or type(idx) is not int:
        raise LinkError(400, 'INVALID_CORRECTION')
    if not isinstance(actor, str) or not actor.strip():
        raise LinkError(400, 'INVALID_ACTOR')
    row = {'correction_id': str(uuid.uuid4()), 'run_id': run_id, 'idx': idx, 'text': text, 'reason': reason, 'actor': actor.strip(), 'occurred_utc': now()}
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM s4_transcript_segment WHERE run_id=? AND idx=?', (run_id, idx)).fetchone() is None:
            raise LinkError(404, 'SEGMENT_NOT_FOUND')
        if db.execute('SELECT count(*) FROM s4_transcript_correction WHERE run_id=? AND idx=?', (run_id, idx)).fetchone()[0] >= MAX_CORRECTIONS_PER_SEGMENT:
            raise LinkError(409, 'CORRECTION_LIMIT')
        db.execute('INSERT INTO s4_transcript_correction VALUES(?,?,?,?,?,?,?)', tuple({**row, 'text': store.vault.seal_text(text), 'reason': store.vault.seal_text(reason)}.values()))
        store.event('transcript_correction', {'run_id': run_id, 'idx': idx, 'correction_id': row['correction_id']}, db)
    return row


# ------------------------------------------------------------------------------------------------ reading
def list_runs(store, sid: str) -> list[dict]:
    """Every run of the session, oldest first. `stale` means the audio now held for that stretch is not what the engine listened to; `current` means no later run covers any of its chunks;
    `draft` marks a quick run made while the meeting was being recorded; `corrected` means a person has corrected a line of it."""
    import json
    sid = uid(sid)
    with store.connect() as db:
        init(db)
        rows = db.execute('SELECT run_id,created_utc,actor,first_seq,last_seq,start_offset_ms,end_offset_ms,chunks_sha256,audio_ms,wall_s,engine FROM s4_transcript_run '
                          'WHERE session_id=? ORDER BY created_utc,rowid', (sid,)).fetchall()
        counts = dict(db.execute('SELECT run_id,count(*) FROM s4_transcript_segment WHERE run_id IN (SELECT run_id FROM s4_transcript_run WHERE session_id=?) GROUP BY run_id', (sid,)).fetchall())
        corrected = {r[0] for r in db.execute('SELECT DISTINCT run_id FROM s4_transcript_correction')}
    chunks, _ = _read(store, sid)
    by_seq = {c[0]: c for c in chunks}
    current = _current_ids([(r[0], r[3], r[4]) for r in rows])
    out = []
    for r in rows:
        held = [by_seq[s] for s in range(r[3], r[4] + 1) if s in by_seq]
        engine = json.loads(r[10])
        out.append({'run_id': r[0], 'created_utc': r[1], 'actor': r[2], 'first_seq': r[3], 'last_seq': r[4], 'start_offset_ms': r[5], 'end_offset_ms': r[6], 'audio_ms': r[8], 'wall_s': r[9],
                    'rtf': (r[9] / (r[8] / 1000)) if r[8] else None, 'segments': counts.get(r[0], 0), 'engine': engine, 'current': r[0] in current,
                    'draft': engine.get('pass') == 'draft', 'corrected': r[0] in corrected,
                    'stale': chunks_fingerprint(held) != r[7] or len(held) != (r[4] - r[3] + 1)})
    return out


def _segments(store, db, run_id: str) -> list[dict]:
    import json
    segs = db.execute('SELECT idx,start_ms,end_ms,text,flags,words FROM s4_transcript_segment WHERE run_id=? ORDER BY idx', (run_id,)).fetchall()
    corr: dict[int, list] = {}
    for c in db.execute('SELECT idx,correction_id,text,reason,actor,occurred_utc FROM s4_transcript_correction WHERE run_id=? ORDER BY rowid', (run_id,)):
        corr.setdefault(c[0], []).append({'correction_id': c[1], 'text': store.vault.open_text(c[2]), 'reason': store.vault.open_text(c[3]), 'actor': c[4], 'occurred_utc': c[5]})
    out = []
    for idx, start, end, text, flags, words in segs:
        text, words = store.vault.open_text(text), store.vault.open_text(words)
        history = corr.get(idx, [])
        current = history[-1]['text'] if history else text
        marks = json.loads(flags)
        if len(text.split()) >= 3 and end - start < MIN_MS_PER_WORD * len(text.split()):          # D-20: flagged for a person, never removed
            marks.append('TOO_SHORT_FOR_WORDS')
        out.append({'run_id': run_id, 'idx': idx, 'start_ms': start, 'end_ms': end, 'original': text, 'text': current, 'corrected': bool(history) and current != text, 'corrections': history,
                    'flags': marks, 'words': json.loads(words), 'tags': find_tags(current)})
    return out


def segments(store, run_id: str) -> list[dict]:
    """Segments of one run in order, each with the engine's original text, the text now in force, how many corrections exist, and the tags found in the current text."""
    with store.connect() as db:
        init(db)
        return _segments(store, db, run_id)


def timeline(store, sid: str) -> list[dict]:
    """One time-ordered list for a session: transcript segments of the CURRENT runs, every gap (DECLARED with its reason, UNDECLARED without), any stretch of audio nobody has
    transcribed yet, and any stretch whose audio was removed before it got words. Nothing is filled in across a gap."""
    sid = uid(sid)
    chunks, declared = _read(store, sid)
    gaps, audio_runs = _analyse(chunks, declared)
    removed = removed_seqs(store, sid)
    runs = [r for r in list_runs(store, sid) if r['current']]
    items = []
    for g in gaps:
        items.append({'kind': 'GAP', 'start_ms': g['start_offset_ms'], 'end_ms': g['end_offset_ms'],
                      'gap_kind': 'BEFORE_START' if before_start(g, chunks) else g['kind'], 'reason': g['reason']})
    with store.connect() as db:
        init(db)
        for run in runs:
            if run['stale']:
                items.append({'kind': 'STALE', 'start_ms': run['start_offset_ms'], 'end_ms': run['end_offset_ms'], 'run_id': run['run_id']})
            for seg in _segments(store, db, run['run_id']):
                items.append({'kind': 'SEGMENT', **seg, 'stale': run['stale'], 'draft': run['draft']})
    covered = {seq for r in runs for seq in range(r['first_seq'], r['last_seq'] + 1)}
    by_seq = {c[0]: c for c in chunks}
    for ar in audio_runs:
        piece = None
        for seq in range(ar['first_seq'], ar['last_seq'] + 1):
            if seq in covered:
                piece = None
                continue
            kind = 'AUDIO_REMOVED' if seq in removed else 'UNTRANSCRIBED'
            _, start, duration, _, _ = by_seq[seq]
            if piece is not None and piece['kind'] == kind:
                piece.update(end_ms=start + duration, last_seq=seq)
            else:
                piece = {'kind': kind, 'start_ms': start, 'end_ms': start + duration, 'first_seq': seq, 'last_seq': seq}
                items.append(piece)
    items.sort(key=lambda i: (i['start_ms'], 0 if i['kind'] == 'GAP' else 1))
    _add_speakers(store, sid, items)
    return items


def version(store) -> tuple:
    """Changes whenever audio, words or sessions change: lets a window know it is worth reading again."""
    with store.connect() as db:
        init(db)
        return tuple(db.execute('SELECT (SELECT count(*) FROM s4_audio_chunk),(SELECT count(*) FROM s4_transcript_run),(SELECT count(*) FROM s4_audio_removed),'
                                '(SELECT count(*) FROM capture_session),(SELECT count(*) FROM s4_audio_gap),'
                                '(SELECT coalesce(max(rowid),0) FROM s4_speaker_sample),(SELECT coalesce(max(rowid),0) FROM s4_speaker_match)').fetchone())


# ------------------------------------------------------------------------------------------------ who is speaking
def clean_name(text) -> str:
    """A speaker's name as it may appear in a transcript: one short line, nothing that could pass for a time stamp or a marker."""
    return ' '.join(re.sub(r'[\[\]<>:;]', ' ', clean_display(text)).split())[:MAX_NAME_CHARS].strip()


def _same_stretch(start: int, end: int, other_start: int, other_end: int) -> bool:
    """Two stretches of time that cover at least half of the shorter one."""
    both = min(end, other_end) - max(start, other_start)
    return both > 0 and both * 2 >= min(end - start, other_end - other_start)


_OVERLAPS = 'session_id=? AND start_ms<? AND end_ms>? AND (min(end_ms,?)-max(start_ms,?))*2>=min(end_ms-start_ms,?)'


def _overlap_values(sid: str, start: int, end: int) -> tuple:
    return (sid, end, start, end, start, end - start)


def set_speaker(store, sid: str, start_ms: int, end_ms: int, name, actor: str) -> None:
    """A person's decision about one stretch: a name, '' for "not sure", or None to leave it to the program again."""
    _guard()
    sid = uid(sid)
    if type(start_ms) is not int or type(end_ms) is not int or end_ms <= start_ms:
        raise LinkError(400, 'INVALID_SPEAKER')
    if not isinstance(actor, str) or not actor.strip():
        raise LinkError(400, 'INVALID_ACTOR')
    if name is not None:
        given, name = str(name).strip(), clean_name(name)
        if given and not name:
            raise LinkError(400, 'INVALID_SPEAKER')
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM capture_session WHERE id=?', (sid,)).fetchone() is None:
            raise LinkError(404, 'SESSION_NOT_FOUND')
        db.execute(f'DELETE FROM s4_speaker_sample WHERE {_OVERLAPS}', _overlap_values(sid, start_ms, end_ms))
        if name is None:
            db.execute(f'DELETE FROM s4_speaker_match WHERE {_OVERLAPS}', _overlap_values(sid, start_ms, end_ms))
        else:
            db.execute('INSERT INTO s4_speaker_sample VALUES(?,?,?,?,?,?)', (sid, start_ms, end_ms, store.vault.seal_text(name), actor.strip(), now()))
        store.event('speaker_set', {'session_id': sid, 'start_ms': start_ms}, db)


_LEARNT = 'learnt:'      # marks a line used to learn a named voice, which nobody checked one by one: it is not a person's choice for that line


def learn_voice(store, sid: str, spans, name: str, actor: str) -> None:
    """More lines of a voice a person has just named, so that it is recognised better. They are still labelled by voice, not by the person."""
    _guard()
    sid, name = uid(sid), clean_name(name)
    if not name or not isinstance(actor, str) or not actor.strip():
        raise LinkError(400, 'INVALID_SPEAKER')
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM capture_session WHERE id=?', (sid,)).fetchone() is None:
            return
        for start, end in spans:
            db.execute('INSERT INTO s4_speaker_sample VALUES(?,?,?,?,?,?)', (sid, int(start), int(end), store.vault.seal_text(name), _LEARNT + actor.strip(), now()))


def speaker_samples(store) -> list[dict]:
    """The lines voices are learnt from, in the order given: those a person chose, and others of the same voice (see learn_voice)."""
    with store.connect() as db:
        init(db)
        rows = db.execute('SELECT session_id,start_ms,end_ms,name FROM s4_speaker_sample ORDER BY rowid').fetchall()
    return [{'session_id': r[0], 'start_ms': r[1], 'end_ms': r[2], 'name': store.vault.open_text(r[3])} for r in rows]


def speaker_names(store) -> list[str]:
    return list(dict.fromkeys(s['name'] for s in speaker_samples(store) if s['name']))


def save_matches(store, sid: str, rows) -> None:
    """rows: [(start_ms, end_ms, name)] as matched by voice; each replaces what was matched for the same stretch before."""
    _guard()
    sid = uid(sid)
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM capture_session WHERE id=?', (sid,)).fetchone() is None:
            return                                            # the recording was deleted while its voices were being matched
        for start, end, name in rows:
            db.execute(f'DELETE FROM s4_speaker_match WHERE {_OVERLAPS}', _overlap_values(sid, start, end))
            db.execute('INSERT OR REPLACE INTO s4_speaker_match VALUES(?,?,?,?)', (sid, int(start), int(end), store.vault.seal_text(clean_name(name))))


def rename_speaker(store, old: str, new: str) -> None:
    _guard()
    new = clean_name(new)
    if not new:
        raise LinkError(400, 'INVALID_SPEAKER')
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        for table in ('s4_speaker_sample', 's4_speaker_match'):
            for rowid, name in db.execute(f'SELECT rowid,name FROM {table}').fetchall():
                if store.vault.open_text(name) == old:
                    db.execute(f'UPDATE {table} SET name=? WHERE rowid=?', (store.vault.seal_text(new), rowid))
        store.event('speaker_renamed', {}, db)


def remove_speaker(store, name: str) -> None:
    """Forget a person in this meeting: their samples and the lines matched to them."""
    _guard()
    with store.connect() as db:
        init(db)
        db.execute('BEGIN IMMEDIATE')
        for table in ('s4_speaker_sample', 's4_speaker_match'):
            for rowid, held in db.execute(f'SELECT rowid,name FROM {table}').fetchall():
                if store.vault.open_text(held) == name:
                    db.execute(f'DELETE FROM {table} WHERE rowid=?', (rowid,))
        store.event('speaker_removed', {}, db)


def _add_speakers(store, sid: str, items: list[dict]) -> None:
    """Puts `who` (name or ''), `who_by` ('person', 'voice' or '') and `who_tried` on every transcript line."""
    with store.connect() as db:
        init(db)
        person = db.execute('SELECT start_ms,end_ms,name FROM s4_speaker_sample WHERE session_id=? AND actor NOT LIKE ? ORDER BY rowid',
                            (sid, _LEARNT + '%')).fetchall()
        voice = db.execute('SELECT start_ms,end_ms,name FROM s4_speaker_match WHERE session_id=? ORDER BY start_ms', (sid,)).fetchall()
    starts = [v[0] for v in voice]
    longest = max((v[1] - v[0] for v in voice), default=0)
    names: dict[str, str] = {}

    def opened(sealed: str) -> str:
        if sealed not in names:
            names[sealed] = store.vault.open_text(sealed)
        return names[sealed]

    for it in items:
        if it['kind'] != 'SEGMENT':
            continue
        start, end = it['start_ms'], max(it['end_ms'], it['start_ms'] + 1)
        it.update(who='', who_by='', who_tried=False)
        chosen = next((p for p in reversed(person) if _same_stretch(start, end, p[0], p[1])), None)
        if chosen is not None:
            it.update(who=opened(chosen[2]), who_by='person', who_tried=True)
            continue
        near = [v for v in voice[bisect_left(starts, start - longest):bisect_left(starts, end)] if _same_stretch(start, end, v[0], v[1])]
        if near:
            best = max(near, key=lambda v: (v[0] == start and v[1] == end, min(end, v[1]) - max(start, v[0])))
            name = opened(best[2])
            # looked at only if exactly this stretch was: after a new transcription the old name shows until the line is matched afresh
            it.update(who=name, who_by='voice' if name else '', who_tried=best[0] == start and best[1] == end)


def corrections_of(store, run_id: str, idx: int) -> list[dict]:
    for seg in segments(store, run_id):
        if seg['idx'] == idx:
            return seg['corrections']
    return []


def _stamp(ms: int) -> str:
    s = ms // 1000
    return f'{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}'


def _one_line(text) -> str:
    """Untrusted wording inside a text file: it must not be able to start a line of its own (and so look like a time stamp or a gap marker)."""
    return ' '.join(clean_display(text).split())


def _session_lines(store, sid: str) -> tuple[list[str], int, int, int, bool]:
    """The lines of one session, how much audio nobody has transcribed (ms), how many stretches are out of date, how much was removed before it got words (ms),
    and whether any line says who was speaking."""
    lines, untranscribed, stale, lost, named = [], 0, 0, 0, False
    for it in timeline(store, sid):
        if it['kind'] == 'SEGMENT':
            who = clean_name(it['who'])
            named = named or bool(who)
            lines.append(f"[{_stamp(it['start_ms'])}] " + (f'{who}: ' if who else '') + _one_line(it['text']) + ('  (corrected)' if it['corrected'] else '')
                         + ('  (CHECK: more words than the time allows)' if 'TOO_SHORT_FOR_WORDS' in it['flags'] else ''))
        elif it['kind'] == 'GAP':
            why = 'recording had not started' if it['gap_kind'] == 'BEFORE_START' else it['gap_kind'].lower() + (': ' + it['reason'] if it['reason'] else '')
            lines.append(f"[{_stamp(it['start_ms'])}-{_stamp(it['end_ms'])}] -- NO AUDIO ({why}) --")
        elif it['kind'] == 'UNTRANSCRIBED':
            untranscribed += it['end_ms'] - it['start_ms']
            lines.append(f"[{_stamp(it['start_ms'])}-{_stamp(it['end_ms'])}] -- audio not transcribed yet --")
        elif it['kind'] == 'AUDIO_REMOVED':
            lost += it['end_ms'] - it['start_ms']
            lines.append(f"[{_stamp(it['start_ms'])}-{_stamp(it['end_ms'])}] -- audio was removed before it was transcribed: no words --")
        elif it['kind'] == 'STALE':
            stale += 1
            lines.append(f"[{_stamp(it['start_ms'])}-{_stamp(it['end_ms'])}] -- OUT OF DATE: the audio changed after the words below were made; some of it may be missing --")
    return lines, untranscribed, stale, lost, named


def _local(utc: str) -> str:
    """This PC's local time, as a person reads it (D-31)."""
    try:
        return datetime.fromisoformat(str(utc).replace('Z', '+00:00')).astimezone().strftime('%d %b %Y %I:%M %p')
    except ValueError:
        return str(utc)[:19]


NAMES_NOTE = 'The name or speaker number before a line says who was speaking, as worked out by voice on this PC. It can be wrong.'


def _state(untranscribed: int, stale: int, lost: int) -> str:
    removed = f' {lost / 60000:.1f} min was removed before it was transcribed and has no words.' if lost else ''
    if untranscribed or stale:
        return ('INCOMPLETE: ' + '; '.join(([f'{untranscribed / 60000:.1f} min of audio is not transcribed yet'] if untranscribed else [])
                                           + ([f'{stale} stretch(es) are out of date'] if stale else []))
                + '. Save again when the transcript has caught up.' + removed)
    return ('COMPLETE: all the audio held on this PC has been transcribed.' + removed) if not lost else ('INCOMPLETE:' + removed)


def text_of_session(store, sid: str) -> str:
    """The transcript as plain lines `[hh:mm:ss] text` (current wording), with gaps marked, for a person to read or save. Not written anywhere by this module."""
    lines, untranscribed, stale, lost, named = _session_lines(store, sid)
    note = [NAMES_NOTE] if named else []
    return '\n'.join(['MACHINE-DRAFT TRANSCRIPT. Not a verbatim record. Times are approximate.', _state(untranscribed, stale, lost)] + note + lines)


def text_of_sessions(store, sessions: list[dict], case_title: str, case_id: str) -> dict:
    """Every given audio session of one case in one text, saying at the top whether any of the audio held here is still without words."""
    blocks, untranscribed, stale, lost, named = [], 0, 0, 0, False
    for number, s in enumerate(sessions, 1):
        lines, missing, old, gone, has_names = _session_lines(store, s['session_id'])
        named = named or has_names
        untranscribed += missing
        stale += old
        lost += gone
        blocks += ['', f"==== Session {number} of {len(sessions)}: {_one_line(s['workshop_type']).replace('CUSTOM', 'OTHER').title()} meeting audio, announced by {_one_line(s['announced_by']) or 'not stated'}, "
                       f"started {_local(s['created_utc'])} ===="] + (lines or ['-- no audio held for this session --'])
    state = _state(untranscribed, stale, lost)
    head = ['MACHINE-DRAFT TRANSCRIPTS. Not a verbatim record. Check names, numbers and codes against the audio.',
            f'Meeting: {_one_line(case_title)}', f'Saved: {_local(now())}', f'Audio sessions: {len(sessions)}',
            'Times in square brackets are approximate and count from the consent announcement of each session.',
            'Only audio that has reached this PC is covered: check that the phone shows 0 waiting.', state]
    if named:
        head.append(NAMES_NOTE)
    return {'text': '\n'.join(head + blocks), 'sessions': len(sessions), 'untranscribed_ms': untranscribed, 'stale': stale, 'lost_ms': lost, 'state': state}


def audio_activity(store) -> dict:
    """For the PC panel's recording indicator: the newest chunk the PC stored in ANY session of this case (time received, session, seq) and the count of chunks held."""
    import json
    with store.connect() as db:
        init(db)
        rows = db.execute('SELECT session_id,seq,receipt FROM s4_audio_chunk').fetchall()
    latest = None
    for sid, seq, receipt in rows:
        try:
            when = json.loads(receipt)['received_utc']
        except (ValueError, KeyError, TypeError):
            continue
        if latest is None or when > latest['received_utc']:
            latest = {'received_utc': when, 'session_id': sid, 'seq': seq}
    return {'chunks': len(rows), 'latest': latest}
