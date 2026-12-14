"""Stage 4.1: durable audio chunks, the gap model and phone-declared gaps. No transcription here.

The phone sends 16 kHz, mono, 16-bit PCM WAV chunks (about 30 s each), numbered from 0, each with its SHA-256.
The PC checks the bytes, writes the file atomically next to the session store (never in the case file), records it in
the same `.wlink.sqlite` store and returns a receipt that repeats the hash. The phone may delete its copy only after it
holds that receipt. Nothing is ever overwritten: the same number with a different hash is a conflict.
"""
from __future__ import annotations
import hashlib, json, os, shutil, struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from .server import LinkError, canonical, now, uid, require_stage1
from ..vault import VaultError

CODEC = 'audio/wav'
SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2
HEADER_BYTES = 44
BYTES_PER_MS = SAMPLE_RATE * BYTES_PER_SAMPLE // 1000          # 32
MAX_CHUNK_BYTES = 2 * 1024 * 1024                              # 60 s of this format is 1,920,044 bytes; the contract allows 16 MiB, this prototype link does not
MAX_CHUNK_MS = 60000
MAX_SESSION_CHUNKS = 2000                                      # seq is 0 .. 1999 (about 16 hours of 30 s chunks)
MAX_SESSION_BYTES = 1024 ** 3
MIN_FREE_BYTES = 2 * 1024 ** 3                                 # leave this much free on the disk
TOLERANCE_MS = 20                                              # rounding allowed when joining chunks in time
MAX_GAPS = 500
MAX_LISTED_MISSING = 200
GAP_REASONS = ('INTERRUPTED_BY_CALL', 'MICROPHONE_UNAVAILABLE', 'APP_RESTARTED', 'USER_PAUSED', 'PERMISSION_REVOKED', 'STORAGE_FULL', 'OTHER')
OPEN_AUDIO_MODE = 'A_RECORD_THEN_GENERATE'


def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS s4_audio_chunk(
      session_id TEXT NOT NULL, seq INTEGER NOT NULL, start_offset_ms INTEGER NOT NULL, duration_ms INTEGER NOT NULL,
      codec TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(session_id,seq))''')
    db.execute('''CREATE TABLE IF NOT EXISTS s4_audio_gap(
      gap_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, start_offset_ms INTEGER NOT NULL, end_offset_ms INTEGER NOT NULL,
      reason TEXT NOT NULL, received_utc TEXT NOT NULL, received_by_device TEXT NOT NULL, UNIQUE(session_id,start_offset_ms,end_offset_ms,reason))''')
    db.execute('''CREATE TABLE IF NOT EXISTS s4_audio_removed(
      session_id TEXT NOT NULL, seq INTEGER NOT NULL, removed_utc TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(session_id,seq))''')   # the owner removed the sound and kept the words
    db.execute('''CREATE TRIGGER IF NOT EXISTS s4_audio_chunk_no_update BEFORE UPDATE ON s4_audio_chunk
      BEGIN SELECT RAISE(ABORT,'audio chunks are immutable'); END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS s4_audio_gap_no_update BEFORE UPDATE ON s4_audio_gap
      BEGIN SELECT RAISE(ABORT,'audio gaps are immutable'); END''')


# ------------------------------------------------------------------------------------------------ checking one chunk
def _number(query, name, low, high):
    values = query.get(name, [])
    if len(values) != 1 or not values[0].isascii() or not values[0].isdigit() or len(values[0]) > 16:
        raise LinkError(400, 'INVALID_AUDIO_META')
    value = int(values[0])
    if not low <= value <= high:
        raise LinkError(400, 'INVALID_AUDIO_META')
    return value


def parse_meta(query, content_length):
    """The chunk's description comes in the query string (the body is the raw WAV); returns the `eie.wlink.audio/1` object."""
    sid = query.get('session_id', [])
    sha = query.get('sha256', [])
    if len(sid) != 1 or len(sha) != 1:
        raise LinkError(400, 'INVALID_AUDIO_META')
    if uid(sid[0]) != sid[0]:
        raise LinkError(400, 'INVALID_UUID')
    if len(sha[0]) != 64 or any(c not in '0123456789abcdef' for c in sha[0]):
        raise LinkError(400, 'INVALID_AUDIO_META')
    return {'schema': 'eie.wlink.audio/1', 'session_id': sid[0], 'seq': _number(query, 'seq', 0, MAX_SESSION_CHUNKS - 1),
            'start_offset_ms': _number(query, 'start_offset_ms', 0, 9007199254740991), 'duration_ms': _number(query, 'duration_ms', 1, MAX_CHUNK_MS),
            'codec': CODEC, 'sha256': sha[0], 'bytes': content_length}


def wav_header(data_size):
    """The canonical 44-byte header of a 16 kHz mono 16-bit PCM WAV holding `data_size` bytes of samples."""
    return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36 + data_size, b'WAVE', b'fmt ', 16, 1, 1, SAMPLE_RATE, SAMPLE_RATE * BYTES_PER_SAMPLE, BYTES_PER_SAMPLE, 16, b'data', data_size)


def check_wav(raw):
    """Canonical header, exactly 16 kHz / mono / 16-bit, sizes consistent with the bytes held. Returns the sample bytes' length."""
    if len(raw) < HEADER_BYTES:
        raise LinkError(400, 'INVALID_AUDIO_WAV')
    riff, size, wave, fmt, fmt_size, tag, channels, rate, byte_rate, align, bits, data, data_size = struct.unpack('<4sI4s4sIHHIIHH4sI', raw[:HEADER_BYTES])
    if (riff, wave, fmt, data) != (b'RIFF', b'WAVE', b'fmt ', b'data') or size != len(raw) - 8 or data_size != len(raw) - HEADER_BYTES:
        raise LinkError(400, 'INVALID_AUDIO_WAV')
    if (fmt_size, tag, channels, rate, byte_rate, align, bits) != (16, 1, 1, SAMPLE_RATE, SAMPLE_RATE * BYTES_PER_SAMPLE, BYTES_PER_SAMPLE, 16):
        raise LinkError(400, 'INVALID_AUDIO_FORMAT')
    return data_size


def duration_ms_of(data_size):
    return (data_size + BYTES_PER_MS // 2) // BYTES_PER_MS


def check_chunk(meta, raw):
    """The bytes must be exactly what was announced: size, hash, canonical 44-byte WAV header, format, and length matching duration_ms."""
    if len(raw) != meta['bytes'] or not HEADER_BYTES < len(raw) <= MAX_CHUNK_BYTES:
        raise LinkError(400, 'INVALID_AUDIO_BYTES')
    if hashlib.sha256(raw).hexdigest() != meta['sha256']:
        raise LinkError(400, 'AUDIO_HASH_MISMATCH')
    data_size = check_wav(raw)
    if data_size % BYTES_PER_SAMPLE or duration_ms_of(data_size) != meta['duration_ms']:
        raise LinkError(400, 'INVALID_AUDIO_DURATION')


# ------------------------------------------------------------------------------------------------ files
def audio_dir(store):
    folder = store.path.with_name(store.path.name[:-len('.sqlite')] + '.audio')
    if folder.is_symlink():
        raise LinkError(400, 'INVALID_STORE')
    return folder


def chunk_path(store, sid, seq):
    return audio_dir(store) / uid(sid) / f'{seq:05d}.wav'


def _write_atomic(store, path, raw):
    if path.parent.is_symlink() or path.is_symlink():
        raise LinkError(400, 'INVALID_STORE')
    store.vault.write_file(path, raw)          # encrypted on disk; the recorded fingerprint is of the sound itself


def _file_matches(store, path, sha):
    try:
        return hashlib.sha256(store.vault.read_file(path)).hexdigest() == sha
    except (OSError, VaultError):
        return False


def _session(db, store, sid):
    row = db.execute('SELECT body FROM capture_session WHERE id=?', (sid,)).fetchone()
    if row is None:
        raise LinkError(404, 'SESSION_NOT_FOUND')
    session = store.read_session(row[0])
    consent = session['consent']
    if (session['case_id'] != store.case_id or session['status'] != 'OPEN' or session['capture_source'] != 'AUDIO' or session['mode_profile']['id'] != OPEN_AUDIO_MODE
            or consent['participants_informed'] is not True or consent['audio_allowed'] is not True):
        raise LinkError(409, 'AUDIO_SESSION_MISMATCH')
    return session


# ------------------------------------------------------------------------------------------------ store a chunk
def add_chunk(store, meta, raw, device):
    """Returns (receipt, created). Exact replay returns the original receipt (and repairs a missing or damaged file)."""
    require_stage1()
    sid, seq = meta['session_id'], meta['seq']
    path = chunk_path(store, sid, seq)
    wrote = False
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE'); init(db)
        _session(db, store, sid)
        old = db.execute('SELECT sha256,receipt FROM s4_audio_chunk WHERE session_id=? AND seq=?', (sid, seq)).fetchone()
        if old:
            if old[0] != meta['sha256']:
                raise LinkError(409, 'AUDIO_CONFLICT')
            removed = db.execute('SELECT 1 FROM s4_audio_removed WHERE session_id=? AND seq=?', (sid, seq)).fetchone()
            if not removed and not _file_matches(store, path, old[0]):           # a phone sending again must not bring back sound the owner removed
                _write_atomic(store, path, raw)
            return json.loads(old[1]), False
        count, used = db.execute('SELECT count(*),coalesce(sum(bytes),0) FROM s4_audio_chunk WHERE session_id=?', (sid,)).fetchone()
        if count >= MAX_SESSION_CHUNKS or used + len(raw) > MAX_SESSION_BYTES:
            raise LinkError(409, 'AUDIO_STORE_LIMIT')
        start, end = meta['start_offset_ms'], meta['start_offset_ms'] + meta['duration_ms']
        others = db.execute('SELECT seq,start_offset_ms,duration_ms FROM s4_audio_chunk WHERE session_id=?', (sid,)).fetchall()
        if any((other_seq < seq) != (other_start < start) for other_seq, other_start, _ in others):
            raise LinkError(409, 'AUDIO_ORDER')                                       # a later number must start later in time, an earlier number earlier
        if any(start < other_start + other_duration - TOLERANCE_MS and other_start < end - TOLERANCE_MS for _, other_start, other_duration in others):
            raise LinkError(409, 'AUDIO_OVERLAP')
        audio_dir(store).mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(audio_dir(store)).free - len(raw) < MIN_FREE_BYTES:
            raise LinkError(507, 'DISK_LOW')
        _write_atomic(store, path, raw); wrote = True
        receipt = {'schema': 'eie.wlink.audio_receipt/1', 'session_id': sid, 'case_id': store.case_id, 'seq': seq, 'sha256': meta['sha256'], 'bytes': len(raw),
                   'start_offset_ms': start, 'duration_ms': meta['duration_ms'], 'codec': CODEC, 'received_utc': now(), 'received_by_device': device,
                   'status': 'STORED', 'synthetic_only': store.synthetic}
        try:
            db.execute('INSERT INTO s4_audio_chunk VALUES(?,?,?,?,?,?,?,?)', (sid, seq, start, meta['duration_ms'], CODEC, meta['sha256'], len(raw), canonical(receipt)))
            store.event('audio_chunk', {'session_id': sid, 'seq': seq, 'bytes': len(raw), 'start_offset_ms': start, 'duration_ms': meta['duration_ms'], 'status': 'STORED'}, db)   # no audio, no text
        except BaseException:
            if wrote:
                path.unlink(missing_ok=True)
            raise
        return receipt, True


# ------------------------------------------------------------------------------------------------ declared gaps
def add_gap(store, body, device):
    """The phone says why it was not recording between two offsets (call, microphone taken, app restarted ...). Reasons are a fixed list, never free text."""
    require_stage1()
    if not isinstance(body, dict) or body.get('schema') != 'eie.wlink.audio_gap/1':
        raise LinkError(400, 'INVALID_AUDIO_GAP')
    sid = uid(body.get('session_id'))
    start, end, reason = body.get('start_offset_ms'), body.get('end_offset_ms'), body.get('reason')
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 9007199254740991 or reason not in GAP_REASONS:
        raise LinkError(400, 'INVALID_AUDIO_GAP')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE'); init(db)
        _session(db, store, sid)
        row = db.execute('SELECT gap_id,received_utc,received_by_device FROM s4_audio_gap WHERE session_id=? AND start_offset_ms=? AND end_offset_ms=? AND reason=?', (sid, start, end, reason)).fetchone()
        created = row is None
        if created:
            if db.execute('SELECT count(*) FROM s4_audio_gap WHERE session_id=?', (sid,)).fetchone()[0] >= MAX_GAPS:
                raise LinkError(409, 'AUDIO_GAP_LIMIT')
            stamp = now()
            gap_id = db.execute('INSERT INTO s4_audio_gap(session_id,start_offset_ms,end_offset_ms,reason,received_utc,received_by_device) VALUES(?,?,?,?,?,?)', (sid, start, end, reason, stamp, device)).lastrowid
            store.event('audio_gap', {'session_id': sid, 'start_offset_ms': start, 'end_offset_ms': end, 'reason': reason}, db)
            row = (gap_id, stamp, device)
        return {'schema': 'eie.wlink.audio_gap/1', 'session_id': sid, 'start_offset_ms': start, 'end_offset_ms': end, 'reason': reason, 'gap_id': row[0],
                'received_utc': row[1], 'received_by_device': row[2], 'status': 'STORED', 'synthetic_only': store.synthetic}, created


# ------------------------------------------------------------------------------------------------ reading: status, gaps, runs
def _read(store, sid):
    sid = uid(sid)
    with store.connect() as db:
        init(db)
        chunks = db.execute('SELECT seq,start_offset_ms,duration_ms,sha256,bytes FROM s4_audio_chunk WHERE session_id=? ORDER BY seq', (sid,)).fetchall()
        declared = db.execute('SELECT gap_id,start_offset_ms,end_offset_ms,reason FROM s4_audio_gap WHERE session_id=? ORDER BY start_offset_ms,gap_id', (sid,)).fetchall()
    return chunks, declared


def _analyse(chunks, declared):
    """Derives the time gaps from what is actually stored. A gap is DECLARED when the phone said why, otherwise UNDECLARED."""
    gaps, runs = [], []
    previous = None
    for seq, start, duration, sha, size in chunks:
        end = start + duration
        if previous is None:
            gap = (0, start) if start > TOLERANCE_MS else None
        else:
            gap = (previous[1], start) if start - previous[1] > TOLERANCE_MS else None
        if gap:
            reason = next((d[3] for d in declared if d[1] <= gap[0] + TOLERANCE_MS and d[2] >= gap[1] - TOLERANCE_MS), None)
            gaps.append({'start_offset_ms': gap[0], 'end_offset_ms': gap[1], 'duration_ms': gap[1] - gap[0], 'kind': 'DECLARED' if reason else 'UNDECLARED', 'reason': reason})
        if previous is None or gap or seq != previous[2] + 1:
            runs.append({'first_seq': seq, 'last_seq': seq, 'start_offset_ms': start, 'end_offset_ms': end, 'chunks': 1})
        else:
            runs[-1].update(last_seq=seq, end_offset_ms=end, chunks=runs[-1]['chunks'] + 1)
        previous = (start, end, seq)
    return gaps, runs


def before_start(gap, chunks) -> bool:
    """The time between opening a session and pressing Start recording: nothing is lost, so it is not a fault.
    True only for silence before the very first piece the phone numbered, with no reason given. A lost first piece has a later number."""
    return gap['start_offset_ms'] == 0 and gap['kind'] == 'UNDECLARED' and bool(chunks) and chunks[0][0] == 0


def status(store, sid):
    """What the PC holds for a session: counts, which numbers are missing, the runs of unbroken audio and every gap."""
    require_stage1()
    session = store.get(sid)
    if session['capture_source'] != 'AUDIO':
        raise LinkError(409, 'AUDIO_SESSION_MISMATCH')
    chunks, declared = _read(store, session['session_id'])
    gaps, runs = _analyse(chunks, declared)
    held = {c[0] for c in chunks}
    last = max(held) if held else -1
    missing = [n for n in range(last + 1) if n not in held]
    return {'schema': 'eie.wlink.audio_status/1', 'session_id': session['session_id'], 'case_id': store.case_id, 'chunk_count': len(chunks),
            'total_bytes': sum(c[4] for c in chunks), 'total_ms': sum(c[2] for c in chunks), 'last_seq': last, 'missing_seq_count': len(missing),
            'missing_seqs': missing[:MAX_LISTED_MISSING], 'runs': runs, 'gaps': gaps,
            'declared_gaps': [{'gap_id': g[0], 'start_offset_ms': g[1], 'end_offset_ms': g[2], 'reason': g[3]} for g in declared], 'synthetic_only': store.synthetic}


def removed_seqs(store, sid):
    """Chunk numbers whose sound the owner removed (their record stays, so times and gaps are still right)."""
    with store.connect() as db:
        init(db)
        return {r[0] for r in db.execute('SELECT seq FROM s4_audio_removed WHERE session_id=?', (uid(sid),)).fetchall()}


def runs_with_files(store, sid):
    """PC only (Stage 4.2 input): the unbroken runs of the sound still held, each with its chunk files in order. Hashes are re-checked here, so damaged audio is never handed on."""
    require_stage1()
    chunks, declared = _read(store, sid)
    removed = removed_seqs(store, sid)
    chunks = [c for c in chunks if c[0] not in removed]
    _, runs = _analyse(chunks, declared)
    by_seq = {c[0]: c for c in chunks}
    out = []
    for run in runs:
        files = []
        for seq in range(run['first_seq'], run['last_seq'] + 1):
            path = chunk_path(store, sid, seq)
            if not _file_matches(store, path, by_seq[seq][3]):
                raise LinkError(409, 'AUDIO_FILE_DAMAGED')
            files.append(path)
        out.append({**run, 'files': files, 'read': store.vault.read_file})
    return out


def verify(store, sid):
    """Integrity check of the files against the store: missing, damaged and stray files."""
    require_stage1()
    chunks, _ = _read(store, sid)
    missing, present = [], []
    removed = removed_seqs(store, sid)
    for seq, _, _, sha, _ in chunks:
        if seq in removed:
            continue                                      # removed on purpose: not a problem (a file still there is reported as unexpected below)
        path = chunk_path(store, sid, seq)
        if not path.is_file():
            missing.append(seq)
        else:
            present.append((seq, path, sha))
    with ThreadPoolExecutor(8) as pool:          # several files at once: a long meeting has hundreds, and each is read and fingerprinted
        sound = list(pool.map(lambda c: _file_matches(store, c[1], c[2]), present))
    damaged = [c[0] for c, ok in zip(present, sound) if not ok]
    folder = audio_dir(store) / uid(sid)
    known = {f'{c[0]:05d}.wav' for c in chunks if c[0] not in removed}
    stray = sorted(p.name for p in folder.iterdir() if p.name not in known) if folder.is_dir() else []
    return {'ok': not (missing or damaged or stray), 'missing': missing, 'damaged': damaged, 'stray': stray}
