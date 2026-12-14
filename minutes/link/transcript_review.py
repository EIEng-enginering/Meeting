"""Stage 4.4: PC side of reading, transcribing and correcting phone audio. Owner thread logic only: no Qt, no network, no AI, never writes the case.

`EngineSettings` remembers WHICH speech program and model file the person chose (and their SHA-256 at that moment). Every run refuses a file that has changed since.
`TranscriptReview` is bound to the case that was open when it was made (like CaptureReview): if the case is closed or switched, every call refuses.
Transcripts are machine drafts: not verbatim, times approximate, text untrusted (plain text only).
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .. import edition
from . import audio_chunks, speakers, transcript_store as ts
from .server import LinkError, SessionStore, canonical, now
from .transcribe import DTW_PRESETS, TranscriptionError, WhisperCppEngine, file_sha256, transcribe_run

NOTICE = ('A transcript is a computer\'s draft of what it heard: it is not a verbatim record, it can miss or invent words, and names, '
          'numbers and codes are where it goes wrong most. Times are approximate (a segment usually starts within a second of where it is shown).')
ENGINE_BINARY_NAMES = ('whisper-cli.exe', 'whisper-cli')
ERROR_TEXT = {
    'ENGINE_FILE_MISSING': 'The speech program or model file is missing. Set up the engine again.',
    'ENGINE_HASH_MISMATCH': 'The speech program or model file is not the one that was set up (its fingerprint changed). It was not run. Set up the engine again only if you changed it on purpose.',
    'ENGINE_TIMEOUT': 'The speech program took far too long and was stopped.',
    'ENGINE_CANCELLED': 'Stopped. Nothing from the unfinished part was kept.',
    'ENGINE_FAILED': 'The speech program failed.',
    'ENGINE_BAD_OUTPUT': 'The speech program gave output that could not be read.',
    'INVALID_AUDIO_WAV': 'A stored audio file is not a valid recording.',
    'AUDIO_FILE_DAMAGED': 'A stored audio file no longer matches its recorded fingerprint. It was not used.',
}


class ReviewError(RuntimeError):
    """A plain-language refusal for the window (the text is shown to the person)."""


def _explain(exc: Exception) -> str:
    code = getattr(exc, 'code', None)
    return ERROR_TEXT.get(code, f'Could not do that ({code or type(exc).__name__}).')


class EngineSettings:
    """Which whisper-cli program and model file the person approved. A small JSON file in the data folder."""

    def __init__(self, path) -> None:
        self.path = Path(path)

    def load(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        keys = ('binary', 'model', 'binary_sha256', 'model_sha256', 'threads', 'confirmed_utc')
        return data if isinstance(data, dict) and all(k in data for k in keys) else None

    def configure(self, binary, model, *, threads: int | None = None) -> dict:
        binary, model = Path(binary), Path(model)
        if not binary.is_file() or binary.name.lower() not in ENGINE_BINARY_NAMES:
            raise ReviewError('Choose the file named whisper-cli.exe.')
        if not model.is_file() or model.suffix.lower() != '.bin' or model.stat().st_size < 10_000_000:
            raise ReviewError('Choose a Whisper model file (a .bin file, ggml-small.en.bin for example).')
        cpus = os.cpu_count() or 2
        threads = threads if threads is not None else max(1, min(4, cpus // 2))
        data = {'binary': str(binary.resolve()), 'model': str(model.resolve()), 'binary_sha256': file_sha256(binary), 'model_sha256': file_sha256(model), 'threads': threads, 'confirmed_utc': now()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
        os.replace(tmp, self.path)
        return data

    def describe(self) -> str:
        s = self.load()
        if s is None:
            return 'Not set up. In Settings, on the tab “Speech engine and data”, press Download, or choose files you already have.'
        return f"Ready (model {Path(s['model']).name})."

    def build(self, *, word_times: bool = True, quick: bool = False) -> WhisperCppEngine:
        """`quick`: greedy decoding (about a quarter faster on the test laptop, slightly rougher: a tag may lose its hyphen)."""
        s = self.load()
        if s is None:
            raise ReviewError('Set up the speech engine first.')
        try:
            return WhisperCppEngine(s['binary'], s['model'], threads=int(s['threads']), extra_args=('-l', 'en', '-bs', '1', '-bo', '1') if quick else ('-l', 'en'), expected_binary_sha256=s['binary_sha256'], expected_model_sha256=s['model_sha256'], word_times=next((p for p in DTW_PRESETS if p in Path(s['model']).name), None) if word_times else None)
        except TranscriptionError as exc:
            raise ReviewError(_explain(exc)) from exc


class TranscribeJob:
    """One transcription of a session, safe to run on a worker thread (it uses its own database connections and never sees the case)."""

    def __init__(self, store, session_id, actor, engine, runs) -> None:
        self.store, self.session_id, self.actor, self.engine, self.runs = store, session_id, actor, engine, runs

    def run(self, *, cancel=None, progress=None) -> list[str]:
        work = Path(tempfile.mkdtemp(prefix='wlink-stt-', dir=self.store.path.parent))
        done: list[str] = []
        try:
            for i, run in enumerate(self.runs, 1):
                if cancel is not None and cancel():
                    raise ReviewError(ERROR_TEXT['ENGINE_CANCELLED'])
                if progress is not None:
                    progress(i, len(self.runs), run)
                try:
                    transcript = transcribe_run(self.engine, run, work, cancel=cancel)
                except TranscriptionError as exc:
                    raise ReviewError(_explain(exc)) from exc
                done.append(ts.save_run(self.store, self.session_id, run, transcript, self.actor))
            return done
        finally:
            shutil.rmtree(work, ignore_errors=True)


class NamingJob:
    """Matches voices to names; safe to run on a worker thread, like TranscribeJob."""

    def __init__(self, store, data_root, only_new: bool, cache: dict | None = None) -> None:
        self.store, self.data_root, self.only_new, self.cache = store, data_root, only_new, cache
        self.counts: dict = {}

    def run(self, *, cancel=None, progress=None) -> list:
        report = None if progress is None else (lambda done, total: progress(done, total, None))   # the same shape as transcribing
        try:
            printer = speakers.VoicePrinter(self.data_root)
            self.counts = speakers.name_lines(self.store, printer, only_new=self.only_new, cancel=cancel, progress=report, cache=self.cache)
        except speakers.SpeakerError as exc:
            raise ReviewError(str(exc)) from exc
        except Exception as exc:                     # say what failed, in the words of this job
            raise ReviewError(f'Could not match the voices ({type(exc).__name__}).') from exc
        return [self.counts]


class TranscriptReview:
    def __init__(self, session_getter, store_root, settings_path) -> None:
        if edition.is_demo():
            raise ReviewError('Not available.')
        self._get = session_getter
        self._bound = session_getter()
        if self._bound is None:
            raise ReviewError('Open a meeting first.')
        self._root = store_root
        self.settings = EngineSettings(settings_path)

    # ------------------------------------------------------------------------------------------------ plumbing
    def session(self):
        if edition.is_demo():
            raise ReviewError('Not available.')
        current = self._get()
        if current is None or current is not self._bound or getattr(current, 'lock', True) is None:
            raise ReviewError('The meeting was closed or changed. Close this window and open it again.')
        return current

    def store(self) -> SessionStore:
        return SessionStore(self._root, self.session().case_id)

    def _actor(self) -> str:
        from ..common import CaseError, person_actor
        try:
            return person_actor(self.session().actor)
        except CaseError as exc:
            raise ReviewError(str(exc)) from exc

    # ------------------------------------------------------------------------------------------------ reading
    def audio_sessions(self) -> list[dict]:
        """Audio sessions held for the open case, newest last, each with what the PC holds."""
        from . import typed_notes
        store = self.store()
        out = []
        for s in typed_notes.list_sessions(store):
            if s['capture_source'] != 'AUDIO':
                continue
            try:
                st = audio_chunks.status(store, s['session_id'])
            except LinkError:
                continue
            removed = audio_chunks.removed_seqs(store, s['session_id'])
            out.append({**s, 'chunks': st['chunk_count'], 'audio_ms': st['total_ms'], 'gaps': len(st['gaps']), 'undeclared_gaps': sum(1 for g in st['gaps'] if g['kind'] == 'UNDECLARED'),
                        'transcribed': bool(ts.list_runs(store, s['session_id'])), 'audio_removed': bool(removed) and len(removed) >= st['chunk_count']})
        return out

    def overview(self, session_id: str) -> dict:
        store = self.store()
        try:
            st = audio_chunks.status(store, session_id)
        except LinkError as exc:
            raise ReviewError(f'That is not a recording of this meeting ({exc.code}).') from exc
        integrity = audio_chunks.verify(store, session_id)
        return {'status': st, 'runs': ts.list_runs(store, session_id), 'integrity': integrity}

    def timeline(self, session_id: str) -> list[dict]:
        return ts.timeline(self.store(), session_id)

    def delete(self, session_id: str, *, keep_transcript: bool = False) -> dict:
        """Remove one recording (the window asks the person first): all of it, or only the sound, keeping the words."""
        store, actor = self.store(), self._actor()
        try:
            return (ts.delete_audio if keep_transcript else ts.delete_session)(store, session_id, actor)
        except LinkError as exc:
            raise ReviewError({'AUDIO_IN_USE': 'A file of this recording is in use, so nothing was deleted. Stop playback, close other programs using it, and try again.'}.get(
                exc.code, f'Could not delete ({exc.code}).')) from exc
        except OSError as exc:
            raise ReviewError('Could not delete the files, so nothing was deleted.') from exc

    def seconds_since_audio(self, session_id: str) -> float | None:
        """How long ago the latest audio of this session reached the PC (to warn before deleting a recording still being made)."""
        with self.store().connect() as db:
            audio_chunks.init(db)
            rows = db.execute('SELECT receipt FROM s4_audio_chunk WHERE session_id=?', (session_id,)).fetchall()
        if not rows:
            return None
        latest = max(datetime.fromisoformat(json.loads(r[0])['received_utc'].replace('Z', '+00:00')) for r in rows)
        return (datetime.now(timezone.utc) - latest).total_seconds()

    def without_words_ms(self, session_id: str) -> int:
        """Audio still held that has no words yet (it would be lost by removing the audio now)."""
        return sum(i['end_ms'] - i['start_ms'] for i in ts.timeline(self.store(), session_id) if i['kind'] == 'UNTRANSCRIBED')

    def has_corrections(self, session_id: str) -> bool:
        return any(r['current'] and r['corrected'] for r in ts.list_runs(self.store(), session_id))

    def version(self) -> tuple:
        return ts.version(self.store())

    def live_transcriber(self):
        """A background transcriber for the open case (not started). It holds only the session store, the person's name and the engine settings."""
        from .live_transcript import LiveTranscriber
        # While people are talking the draft takes every short cut; the second pass is careful and adds word-by-word timing.
        return LiveTranscriber(self.store(), self._actor(), lambda draft: self.settings.build(word_times=not draft, quick=draft))

    def engine_state(self) -> dict:
        s = self.settings.load()
        return {'configured': s is not None, 'text': self.settings.describe()}

    def export_text(self, session_id: str) -> str:
        self.name_new_lines()
        return ts.text_of_session(self.store(), session_id)

    # ------------------------------------------------------------------------------------------------ who is speaking
    def data_root(self) -> Path:
        return Path(self._root).parent

    def speaker_problem(self) -> str | None:
        return speakers.problem(self.data_root())

    def speaker_names(self) -> list[str]:
        return ts.speaker_names(self.store())

    def speaker_samples(self) -> list[dict]:
        return ts.speaker_samples(self.store())

    def attendee_names(self) -> list[str]:
        from ..meetings import MeetingError, Meetings
        try:
            meeting = Meetings(self.data_root()).get(self.session().case_id)
        except (MeetingError, OSError):
            meeting = None
        return speakers.attendee_names((meeting or {}).get('details'))

    def set_speaker(self, session_id: str, start_ms: int, end_ms: int, name) -> None:
        try:
            ts.set_speaker(self.store(), session_id, start_ms, end_ms, name, self._actor())
        except LinkError as exc:
            raise ReviewError(f'Could not save the name ({exc.code}).') from exc

    def learn_voice(self, session_id: str, spans, name: str) -> None:
        try:
            ts.learn_voice(self.store(), session_id, spans, name, self._actor())
        except LinkError as exc:
            raise ReviewError(f'Could not save the name ({exc.code}).') from exc

    def rename_speaker(self, old: str, new: str) -> None:
        try:
            ts.rename_speaker(self.store(), old, new)
        except LinkError as exc:
            raise ReviewError(f'Could not rename ({exc.code}).') from exc

    def remove_speaker(self, name: str) -> None:
        ts.remove_speaker(self.store(), name)

    def naming_job(self, *, only_new: bool = False) -> NamingJob:
        why = self.speaker_problem()
        if why:
            raise ReviewError(why)
        if not hasattr(self, 'voice_cache'):
            self.voice_cache: dict = {}                  # voice prints, in memory only, so lines are not listened to twice
        return NamingJob(self.store(), self.data_root(), only_new, self.voice_cache)

    def names_waiting(self, items) -> bool:
        """Are there lines that have not been listened to for who is speaking yet?"""
        return any(i['kind'] == 'SEGMENT' and not i['who_tried'] and not i.get('stale') and i['text'].strip() and 'NON_SPEECH_MARKER' not in i['flags'] for i in items)

    def name_new_lines(self) -> None:
        """Before the transcript is saved: label any lines that arrived since. Saving never fails because of this."""
        try:
            if self.speaker_problem() is None:
                self.naming_job(only_new=True).run()
        except (ReviewError, LinkError, OSError):
            pass

    def export_all(self) -> dict:
        """All audio sessions of the open case as one text (`text`), with how complete it is (`state`, `untranscribed_ms`, `stale`)."""
        session = self.session()
        sessions = self.audio_sessions()
        if not sessions:
            raise ReviewError('There are no audio sessions to save.')
        from ..common import get_case_info
        try:
            title = get_case_info(session)['title']
        except Exception:
            title = 'title not available'
        self.name_new_lines()
        return ts.text_of_sessions(self.store(), sessions, title, session.case_id)

    # ------------------------------------------------------------------------------------------------ transcribing
    def prepare(self, session_id: str) -> 'TranscribeJob':
        """Owner thread: checks the case binding, the person, the engine files and the audio, and returns a job that a worker thread can run.
        The job holds only the session-store location, the person's name, the engine and file paths: no case handle."""
        store = self.store()
        actor = self._actor()
        engine = self.settings.build()
        try:
            runs = audio_chunks.runs_with_files(store, session_id)
        except LinkError as exc:
            raise ReviewError(ERROR_TEXT.get(exc.code, f'The audio cannot be used ({exc.code}).')) from exc
        if not runs:
            raise ReviewError('The audio of this recording was removed; its transcript is kept.' if audio_chunks.removed_seqs(store, session_id) else 'This session has no audio yet.')
        return TranscribeJob(store, session_id, actor, engine, runs)

    def transcribe(self, session_id: str, *, cancel=None, progress=None) -> list[str]:
        """Runs the engine over every unbroken stretch of the session's audio (re-checking each file's fingerprint first) and stores each finished run.
        A cancel or an error keeps the runs already finished and nothing from the unfinished one. Takes about 0.6 of the audio's length on a laptop like the test PC."""
        return self.prepare(session_id).run(cancel=cancel, progress=progress)

    # ------------------------------------------------------------------------------------------------ corrections
    def correct(self, run_id: str, idx: int, text: str, reason: str = '') -> dict:
        try:
            return ts.add_correction(self.store(), run_id, idx, text, reason, self._actor())
        except LinkError as exc:
            raise ReviewError({'INVALID_CORRECTION': f'Enter the corrected wording (1 to {ts.MAX_CORRECTION_CHARS} characters; reason up to {ts.MAX_REASON_CHARS}).'}.get(exc.code, f'Could not save ({exc.code}).')) from exc

    def revert(self, run_id: str, idx: int, reason: str = 'Reverted to the engine\'s wording') -> dict:
        """Back to what the engine said, recorded as a correction like any other (nothing is erased)."""
        for seg in ts.segments(self.store(), run_id):
            if seg['idx'] == idx:
                return self.correct(run_id, idx, seg['original'], reason)
        raise ReviewError('That segment is not in the store.')

    # ------------------------------------------------------------------------------------------------ playback
    def locate(self, session_id: str, offset_ms: int) -> dict | None:
        """The chunk file that holds session time `offset_ms` and where to start in it, plus the files that follow without a gap. None when that moment is in a gap.
        The file is re-checked against its recorded fingerprint first; a changed or missing file is refused, never played."""
        store = self.store()
        chunks, _ = audio_chunks._read(store, session_id)
        hit = next((c for c in chunks if c[1] <= offset_ms < c[1] + c[2]), None)
        if hit is None:
            return None
        if hit[0] in audio_chunks.removed_seqs(store, session_id):
            raise ReviewError('The audio of this recording was removed; only the transcript is kept.')
        files, end, previous = [], hit[1] + hit[2], hit
        for c in chunks:
            if c[0] < hit[0]:
                continue
            if c[0] > previous[0] and c[1] - (previous[1] + previous[2]) > audio_chunks.TOLERANCE_MS:
                break
            path = audio_chunks.chunk_path(store, session_id, c[0])
            if not audio_chunks._file_matches(store, path, c[3]):
                if c[0] == hit[0]:
                    raise ReviewError(ERROR_TEXT['AUDIO_FILE_DAMAGED'])
                break
            files.append(str(path))
            end = c[1] + c[2]
            previous = c
        return {'seq': hit[0], 'position_ms': offset_ms - hit[1], 'chunk_start_ms': hit[1], 'files': files, 'play_until_ms': end, 'read': store.vault.read_file}
