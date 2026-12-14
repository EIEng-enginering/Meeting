"""What a meeting holds, gathered into one place: transcript lines, typed notes, and what is missing."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..link import transcript_store as ts
from ..link import typed_notes
from ..link.server import SessionStore, canonical


def stamp(ms: int) -> str:
    s = max(0, int(ms)) // 1000
    return f'{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}'


def tidy(text: str) -> str:
    """Untrusted wording: one line, no control characters, and nothing that looks like the tags placed around the data."""
    return ' '.join(ts.clean_display(text).split()).replace('<', '‹').replace('>', '›')


def build_source(data_root, meeting_id: str) -> dict:
    """{'sessions': [{label, session_id, kind, lines: [{ms, text, marks}]}], 'warnings': [...], 'version': sha256}.
    Audio sessions are labelled A1, A2 ...; typed-note sessions N1, N2 ... (each has its own clock)."""
    store = SessionStore(Path(data_root) / 'sessions', meeting_id)
    sessions, warnings = [], []
    counts = {'audio': 0, 'notes': 0}
    for s in sorted(typed_notes.list_sessions(store), key=lambda s: s['created_utc']):
        sid = s['session_id']
        kind = 'audio' if s['capture_source'] == 'AUDIO' else 'notes'
        counts[kind] += 1
        label = ('A' if kind == 'audio' else 'N') + str(counts[kind])
        lines = []
        if kind == 'audio':
            missing = gaps = stale = lost = 0
            for item in ts.timeline(store, sid):
                length = item['end_ms'] - item['start_ms']
                if item['kind'] == 'SEGMENT':
                    if 'NON_SPEECH_MARKER' not in item['flags'] and item['text'].strip():
                        lines.append({'ms': item['start_ms'], 'text': tidy(item['text']), 'marks': [], 'who': tidy(ts.clean_name(item['who']))})
                elif item['kind'] == 'GAP' and item['gap_kind'] != 'BEFORE_START':
                    gaps += 1
                elif item['kind'] == 'UNTRANSCRIBED':
                    missing += length
                elif item['kind'] == 'AUDIO_REMOVED':
                    lost += length
                elif item['kind'] == 'STALE':
                    stale += 1
            if missing:
                warnings.append(f'{label}: {missing / 60000:.1f} min of audio is not transcribed yet and will be left out.')
            if lost:
                warnings.append(f'{label}: {lost / 60000:.1f} min of audio was removed before it was transcribed.')
            if gaps:
                warnings.append(f'{label}: the recording has {gaps} gap(s) where nothing was recorded.')
            if stale:
                warnings.append(f'{label}: {stale} stretch(es) of the transcript are out of date.')
        else:
            for row in typed_notes.list_notes(store, sid, limit=typed_notes.MAX_NOTES):
                note = row['note']
                lines.append({'ms': note['offset_ms'], 'text': tidy(note['text']), 'marks': [typed_notes.MARK_NAMES.get(m, m) for m in note['marks'] if m != 'NONE']})
        if lines:
            sessions.append({'label': label, 'session_id': sid, 'kind': kind, 'lines': lines})
    version = hashlib.sha256(canonical([[s['label'], s['session_id'], [[x['ms'], x['text']] + ([x['who']] if x.get('who') else []) for x in s['lines']]] for s in sessions]).encode('utf-8')).hexdigest()
    return {'sessions': sessions, 'warnings': warnings, 'version': version}
