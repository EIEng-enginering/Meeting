"""Live transcript: words appear while the meeting is being recorded. This PC only: no network, no AI, never the case file, no Qt.

Two passes over the audio in the session store of ONE case:
* DRAFT: every piece of audio that has no words yet is transcribed as it arrives (the meeting with the newest audio first, its earliest piece first;
  when behind, up to CATCH_UP_CHUNKS pieces at once), with the engine's quick settings.
* IMPROVE: when nothing is waiting and no audio has arrived for QUIET_S, all draft wording is done again with the careful settings, draft runs that touch
  joined into longer stretches (up to IMPROVE_CHUNKS) so that words cut at the joins get a second chance. The drafts are kept. A run a person has
  corrected is never replaced.
The queue is not stored: it is "the audio that has no words", so it survives closing the program. One engine process at a time, at low priority.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from . import audio_chunks as ac
from . import transcript_store as ts
from . import typed_notes
from .server import LinkError, require_stage1
from .transcribe import TranscriptionError, transcribe_run

CATCH_UP_CHUNKS = 2          # about 1 minute: bigger batches save little time and make the words wait longer
IMPROVE_CHUNKS = 10          # about 5 minutes
QUIET_S = 90                 # the phone sends a piece every 30 s; this long without one means a break or the end
MAX_TRIES = 2                # a piece the engine cannot do is left (it stays marked "not transcribed yet") so that the rest still gets done


class LiveTranscriber:
    def __init__(self, store, actor: str, engine_factory, *, quiet_s: float = QUIET_S, poll_s: float = 3.0) -> None:
        """`engine_factory(draft: bool)` returns an Engine, or raises (the message is shown) when none is set up."""
        self.store, self.actor, self.engine_factory = store, actor, engine_factory
        self.quiet_s, self.poll_s = quiet_s, poll_s
        self.case_id = store.case_id
        self.enabled = True
        self._holds = 0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._working = threading.Lock()              # held while one job runs
        self._thread: threading.Thread | None = None
        self._tries: dict[tuple, int] = {}
        self._state, self._error, self._waiting_ms = 'STARTING', '', 0

    # ------------------------------------------------------------------------------------------------ what to do next
    def _sessions(self) -> list[dict]:
        out = []
        for s in typed_notes.list_sessions(self.store):
            if s['capture_source'] != 'AUDIO':
                continue
            sid = s['session_id']
            chunks, declared = ac._read(self.store, sid)
            if not chunks:
                continue
            with self.store.connect() as db:
                receipts = db.execute('SELECT receipt FROM s4_audio_chunk WHERE session_id=?', (sid,)).fetchall()
            latest = max(datetime.fromisoformat(json.loads(r[0])['received_utc'].replace('Z', '+00:00')) for r in receipts)
            out.append({'sid': sid, 'chunks': {c[0]: c for c in chunks}, 'stretches': ac._analyse(chunks, declared)[1], 'removed': ac.removed_seqs(self.store, sid),
                        'runs': [r for r in ts.list_runs(self.store, sid) if r['current']], 'latest': latest})
        out.sort(key=lambda s: s['latest'], reverse=True)
        return out

    def next_job(self) -> dict | None:
        """The next piece of work, or None. Also counts how much audio has no words yet."""
        sessions = self._sessions()
        draft, waiting = None, 0
        for s in sessions:
            covered = {n for r in s['runs'] for n in range(r['first_seq'], r['last_seq'] + 1)}
            for stretch in s['stretches']:
                piece: list[int] = []
                for n in range(stretch['first_seq'], stretch['last_seq'] + 1):
                    wanted = n not in covered and n not in s['removed']
                    if wanted:
                        waiting += s['chunks'][n][2]
                    tries = self._tries.get((s['sid'], n), 0)
                    if draft is not None:
                        continue
                    if wanted and tries < MAX_TRIES and not (tries and piece):
                        piece.append(n)
                        if tries or len(piece) == CATCH_UP_CHUNKS:           # one that failed before is tried alone
                            draft = self._job(s, piece, True)
                    elif piece:
                        draft = self._job(s, piece, True)
                if draft is None and piece:
                    draft = self._job(s, piece, True)
        self._waiting_ms = waiting
        if draft is not None:
            return draft
        for s in sessions:
            if (datetime.now(timezone.utc) - s['latest']).total_seconds() < self.quiet_s:
                continue
            group = self._group_to_improve(s)
            if group:
                return self._job(s, group, False)
        return None

    def _group_to_improve(self, s: dict) -> list[int] | None:
        usable = sorted((r for r in s['runs'] if r['draft'] and not r['corrected'] and not any(n in s['removed'] or self._tries.get((s['sid'], 'improve', n), 0) >= MAX_TRIES
                                                                                             for n in range(r['first_seq'], r['last_seq'] + 1))), key=lambda r: r['first_seq'])
        for stretch in s['stretches']:
            group: list[dict] = []
            for run in [r for r in usable if stretch['first_seq'] <= r['first_seq'] <= stretch['last_seq']] + [None]:
                joins = (run is not None and group and run['first_seq'] == group[-1]['last_seq'] + 1 and run['last_seq'] - group[0]['first_seq'] < IMPROVE_CHUNKS)
                if joins:
                    group.append(run)
                    continue
                if group:                                    # even one run alone: the draft used the quick settings
                    return list(range(group[0]['first_seq'], group[-1]['last_seq'] + 1))
                group = [run] if run is not None else []
        return None

    @staticmethod
    def _job(s: dict, seqs: list[int], draft: bool) -> dict:
        first, last = s['chunks'][seqs[0]], s['chunks'][seqs[-1]]
        return {'sid': s['sid'], 'draft': draft, 'first_seq': seqs[0], 'last_seq': seqs[-1], 'start_offset_ms': first[1], 'end_offset_ms': last[1] + last[2],
                'sha': {n: s['chunks'][n][3] for n in seqs}}

    # ------------------------------------------------------------------------------------------------ doing it
    def _halted(self) -> bool:
        return self._stop.is_set() or self._holds > 0 or not self.enabled

    def step(self) -> bool:
        """One job at most. Returns True when there may be more to do straight away."""
        require_stage1()
        with self._working:
            if self._halted():
                self._state = 'OFF' if not self.enabled else 'PAUSED'
                return False
            job = self.next_job()
            if job is None:
                self._state = 'UP_TO_DATE' if not self._waiting_ms else 'STUCK'
                if not self._waiting_ms:
                    self._error = ''
                return False
            try:
                engine = self.engine_factory(job['draft'])
            except Exception as exc:
                self._state, self._error = 'NO_ENGINE', str(exc)
                return False
            self._state = 'DRAFTING' if job['draft'] else 'IMPROVING'
            self._run(job, engine)
            return True

    def _run(self, job: dict, engine) -> None:
        sid = job['sid']
        keys = [(sid, n) if job['draft'] else (sid, 'improve', n) for n in job['sha']]
        chunks_before = ts.version(self.store)[0]
        looked = [time.monotonic()]

        def cancel() -> bool:
            if self._halted():
                return True
            if not job['draft'] and time.monotonic() - looked[0] > 3:             # new audio matters more than polishing old words
                looked[0] = time.monotonic()
                return ts.version(self.store)[0] != chunks_before
            return False

        work = None
        try:
            files = [ac.chunk_path(self.store, sid, n) for n in job['sha']]
            if not all(ac._file_matches(self.store, p, sha) for p, sha in zip(files, job['sha'].values())):
                raise LinkError(409, 'AUDIO_FILE_DAMAGED')
            work = Path(tempfile.mkdtemp(prefix=f'wlink-live-{self.case_id}-', dir=self.store.path.parent))
            run = {k: job[k] for k in ('first_seq', 'last_seq', 'start_offset_ms', 'end_offset_ms')}
            transcript = transcribe_run(engine, {**run, 'files': files, 'read': self.store.vault.read_file}, work, cancel=cancel)
            transcript = replace(transcript, engine={**transcript.engine, 'pass': 'draft' if job['draft'] else 'improved'})
            ts.save_run(self.store, sid, run, transcript, self.actor, only_if='uncovered' if job['draft'] else 'uncorrected')
        except TranscriptionError as exc:
            if exc.code != 'ENGINE_CANCELLED':
                self._failed(keys, exc.code)
        except LinkError as exc:
            # someone got there first, corrected a line, or deleted the recording: the next look at the store sorts it out
            if exc.code not in ('ALREADY_TRANSCRIBED', 'HAS_CORRECTIONS', 'SESSION_NOT_FOUND', 'AUDIO_NOT_FOUND'):
                self._failed(keys, exc.code)
        except Exception as exc:                                  # the worker must not die silently
            self._failed(keys, type(exc).__name__)
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)

    def _failed(self, keys: list[tuple], code: str) -> None:
        for key in keys:
            self._tries[key] = self._tries.get(key, 0) + 1
        self._error = code

    # ------------------------------------------------------------------------------------------------ the thread and its controls
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name='wlink-live-transcript', daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        for leftover in self.store.path.parent.glob(f'wlink-live-{self.case_id}-*'):       # stitched audio left behind if the program was killed
            shutil.rmtree(leftover, ignore_errors=True)
        while not self._stop.is_set():
            try:
                more = self.step()
            except Exception as exc:
                self._state, self._error, more = 'ERROR', type(exc).__name__, False
            if not more:
                self._wake.wait(self.poll_s)
                self._wake.clear()

    def stop(self, timeout: float = 20.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def pause(self) -> None:
        """Returns once no engine of ours is running (used while a person transcribes a whole session, or removes audio)."""
        self._holds += 1
        with self._working:
            pass

    def resume(self) -> None:
        self._holds = max(0, self._holds - 1)
        self._wake.set()

    def set_enabled(self, flag: bool) -> None:
        self.enabled = bool(flag)
        self._wake.set()

    def status(self) -> dict:
        return {'state': self._state if self.enabled else 'OFF', 'waiting_ms': self._waiting_ms, 'error': self._error}


def status_text(status: dict | None) -> str:
    """Plain words for the transcript window."""
    if status is None:
        return 'Automatic transcript: not running.'
    waiting = status['waiting_ms'] / 60000
    return {
        'OFF': 'Automatic transcript: OFF. New audio is kept but gets no words until you switch this on or press "Transcribe this session".',
        'PAUSED': 'Automatic transcript: paused for a moment.',
        'DRAFTING': f'Automatic transcript: working. {waiting:.1f} min of audio is waiting for words.',
        'IMPROVING': 'Automatic transcript: up to date; now going over the quick draft again, more carefully.',
        'UP_TO_DATE': 'Automatic transcript: up to date.',
        'STUCK': f'Automatic transcript: {waiting:.1f} min could not be transcribed ({status["error"]}). The audio is kept. Press "Transcribe this session" to try again.',
        'NO_ENGINE': f'Automatic transcript: the speech engine is not ready. {status["error"]}',
        'STARTING': 'Automatic transcript: starting…',
        'ERROR': f'Automatic transcript: stopped by a fault ({status["error"]}). The audio is kept.',
    }[status['state']]
