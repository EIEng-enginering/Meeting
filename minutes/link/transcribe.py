"""Stage 4.2: local transcription behind one interface. No network, no store writes, no AI.

* `stitch_wavs` joins the chunks of one unbroken run into a single WAV (so words are not cut at chunk edges).
* `Engine` is the interface; `FakeEngine` is for tests; `WhisperCppEngine` runs `whisper-cli.exe` as a SUBPROCESS (killed on timeout or cancel,
  low priority, no console window, its output read from a temp file, nothing sent anywhere).
* `shift_segments` turns engine times (relative to the stitched file) into session audio offsets.
* `find_tags` marks instrument-tag-like words so a person checks them: tag numbers are where transcription errors matter most.
A transcript is the engine's guess at the audio. It is not a verbatim record and it is untrusted text, never instructions.
"""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from dataclasses import dataclass, field, replace
from pathlib import Path
from .audio_chunks import HEADER_BYTES, check_wav, duration_ms_of, runs_with_files, wav_header
from .server import require_stage1

NON_SPEECH_MARKER = re.compile(r'^\s*[\[\(\*].*[\]\)\*]\s*$')
TAG = re.compile(r'\b[A-Z]{1,5}[- ]?\d{1,4}[A-Z]?\b')
TIMING = re.compile(r'total time\s*=\s*([0-9.]+)\s*ms')
WORD_END_BOUND_MS = 2000
DTW_PRESETS = ('tiny.en', 'base.en', 'small.en', 'medium.en')   # model-specific alignment data built into whisper.cpp; no extra file


class TranscriptionError(RuntimeError):
    def __init__(self, code, detail=''):
        super().__init__(code + (': ' + detail if detail else ''))
        self.code = code


@dataclass(frozen=True)
class Word:
    start_ms: int          # when the engine places the word (alignment-based, about 0.3 s typical error, under 2 s worst case on the Stage 4.2 benchmark)
    text: str


@dataclass(frozen=True)
class Segment:
    """end_ms is the engine's end, but when word times exist it is never later than the last word's time plus WORD_END_BOUND_MS: an upper bound, not a measurement."""
    start_ms: int
    end_ms: int
    text: str
    flags: tuple = ()
    words: tuple = ()


@dataclass(frozen=True)
class Transcript:
    segments: tuple
    audio_ms: int
    wall_s: float
    engine: dict = field(default_factory=dict)
    engine_s: float | None = None          # the engine's own "total time", when it reports one

    @property
    def rtf(self):
        """Real-time factor: seconds of work per second of audio (below 1.0 means faster than real time)."""
        return self.wall_s / (self.audio_ms / 1000) if self.audio_ms else float('inf')

    @property
    def text(self):
        return ' '.join(s.text for s in self.segments)


# ------------------------------------------------------------------------------------------------ audio
def stitch_wavs(paths, out_path, read=Path.read_bytes):
    """Joins canonical 16 kHz mono 16-bit WAV chunks, in the order given, into one WAV. Every input is checked; nothing is resampled or padded.
    `read` turns a stored chunk file into its sound (it decrypts)."""
    paths = [Path(p) for p in paths]
    if not paths:
        raise TranscriptionError('NO_AUDIO')
    total = 0
    for p in paths:
        total += check_wav(read(p))
    part = Path(str(out_path) + '.part')
    with open(part, 'wb') as out:
        out.write(wav_header(total))
        for p in paths:
            out.write(read(p)[HEADER_BYTES:])
        out.flush(); os.fsync(out.fileno())
    os.replace(part, out_path)
    return duration_ms_of(total)


def wav_ms(path):
    return duration_ms_of(check_wav(Path(path).read_bytes()))


# ------------------------------------------------------------------------------------------------ text helpers
def flags_for(text):
    return ('NON_SPEECH_MARKER',) if NON_SPEECH_MARKER.match(text) else ()


def find_tags(text):
    """Tag-like words (LAH-101, V-1, P-102A ...) for the person to check against the drawings. A highlighting aid, not a parser."""
    return [m.group(0) for m in TAG.finditer(text)]


def shift_segments(transcript, offset_ms):
    """Engine times are relative to the stitched file; session offsets add the run's start."""
    return replace(transcript, segments=tuple(replace(s, start_ms=s.start_ms + offset_ms, end_ms=s.end_ms + offset_ms,
                                                      words=tuple(replace(w, start_ms=w.start_ms + offset_ms) for w in s.words)) for s in transcript.segments))


# ------------------------------------------------------------------------------------------------ engines
class Engine:
    name = 'engine'

    def info(self):
        return {'engine': self.name}

    def transcribe(self, wav_path, *, cancel=None):
        raise NotImplementedError


class FakeEngine(Engine):
    """Scripted engine for tests: returns the given (start_ms, end_ms, text) triples for every file it is shown."""
    name = 'fake'

    def __init__(self, segments=(), wall_s=0.0):
        self.segments, self.wall_s, self.calls = tuple(segments), wall_s, []

    def transcribe(self, wav_path, *, cancel=None):
        self.calls.append(Path(wav_path))
        ms = wav_ms(wav_path)
        return Transcript(tuple(Segment(a, min(b, ms), t, flags_for(t)) for a, b, t in self.segments), ms, self.wall_s, self.info())


_HASHES = {}


def file_sha256(path):
    path = Path(path)
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _HASHES:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for block in iter(lambda: f.read(1 << 20), b''):
                h.update(block)
        _HASHES[key] = h.hexdigest()
    return _HASHES[key]


class WhisperCppEngine(Engine):
    """whisper.cpp's `whisper-cli.exe` as a subprocess. The binary and the model are hashed once and the hashes travel with every transcript,
    so a run can be reproduced; pass the expected hashes to refuse an unexpected file."""
    name = 'whisper.cpp'

    def __init__(self, binary, model, *, threads=4, extra_args=('-l', 'en'), command_prefix=None, expected_binary_sha256=None, expected_model_sha256=None,
                 timeout_s=None, timeout_factor=8.0, min_timeout_s=120.0, word_times=None):
        """word_times: a DTW preset name ('small.en' ...) to get per-word times from the model's alignment heads (needs flash attention off; a little slower).
        Without it, segment times are the engine's heuristic ones, which can be many seconds off around silences."""
        if word_times is not None and word_times not in DTW_PRESETS:
            raise TranscriptionError('INVALID_WORD_TIMES', str(word_times))
        self.word_times = word_times
        self.binary, self.model = Path(binary), Path(model)
        for p in (self.binary, self.model):
            if not p.is_file():
                raise TranscriptionError('ENGINE_FILE_MISSING', p.name)
        if type(threads) is not int or not 1 <= threads <= 64:
            raise TranscriptionError('INVALID_THREADS')
        self.threads, self.extra_args, self.prefix = threads, tuple(extra_args), list(command_prefix) if command_prefix else [str(self.binary)]
        self.binary_sha256, self.model_sha256 = file_sha256(self.binary), file_sha256(self.model)
        for label, got, want in (('binary', self.binary_sha256, expected_binary_sha256), ('model', self.model_sha256, expected_model_sha256)):
            if want is not None and got != want:
                raise TranscriptionError('ENGINE_HASH_MISMATCH', label)
        self.timeout_s, self.timeout_factor, self.min_timeout_s = timeout_s, timeout_factor, min_timeout_s

    def info(self):
        return {'engine': self.name, 'binary': self.binary.name, 'binary_sha256': self.binary_sha256, 'model': self.model.name, 'model_sha256': self.model_sha256,
                'threads': self.threads, 'args': list(self.extra_args), 'word_times': self.word_times}

    def transcribe(self, wav_path, *, cancel=None):
        require_stage1()
        wav_path = Path(wav_path)
        audio_ms = wav_ms(wav_path)
        deadline_s = self.timeout_s if self.timeout_s is not None else max(self.min_timeout_s, self.timeout_factor * audio_ms / 1000)
        with tempfile.TemporaryDirectory(prefix='wl-stt-', dir=wav_path.parent) as work:
            work = Path(work)
            base = work / 'out'
            timed = ['-dtw', self.word_times, '-nfa', '-ojf'] if self.word_times else ['-oj']
            cmd = [*self.prefix, '-m', str(self.model), '-f', str(wav_path), '-t', str(self.threads), *self.extra_args, *timed, '-of', str(base)]
            flags = (getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)) if sys.platform == 'win32' else 0
            started = time.monotonic()
            with open(work / 'stdout.txt', 'wb') as out, open(work / 'stderr.txt', 'wb') as err:
                proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=out, stderr=err, creationflags=flags)
                try:
                    while True:
                        try:
                            proc.wait(timeout=0.2)
                            break
                        except subprocess.TimeoutExpired:
                            pass
                        if cancel is not None and cancel():
                            raise TranscriptionError('ENGINE_CANCELLED')
                        if time.monotonic() - started > deadline_s:
                            raise TranscriptionError('ENGINE_TIMEOUT', f'{deadline_s:.0f} s')
                except BaseException:
                    _kill(proc)
                    raise
            wall = time.monotonic() - started
            stderr = (work / 'stderr.txt').read_text(encoding='utf-8', errors='replace')
            if proc.returncode != 0:
                raise TranscriptionError('ENGINE_FAILED', f'exit {proc.returncode}')
            segments = _parse(work / 'out.json', audio_ms, with_words=bool(self.word_times))
            found = TIMING.findall(stderr)
            return Transcript(segments, audio_ms, wall, self.info(), float(found[-1]) / 1000 if found else None)


def _kill(proc):
    if proc.poll() is None:
        if sys.platform == 'win32':
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))   # no black window flashing during a meeting
        proc.kill()
    proc.wait()


def _words(tokens, audio_ms):
    """Merges sub-word tokens into words. t_dtw is in 10 ms units and -1 when the engine could not align a token."""
    words, cur = [], None
    for t in tokens:
        text = t['text']
        if text.startswith('[_') or text.startswith('<|'):
            continue
        dtw = t['t_dtw']
        if type(dtw) is not int:
            raise ValueError
        if text.startswith(' ') or cur is None:
            if cur:
                words.append(cur)
            cur = [text.strip(), dtw]
        else:
            cur[0] += text
    if cur:
        words.append(cur)
    if not words or any(d < 0 or d * 10 > audio_ms + 2000 for _, d in words):
        return ()
    return tuple(Word(min(d * 10, audio_ms), w) for w, d in words if w)


def _parse(path, audio_ms, with_words=False):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = data['transcription']
        segments = []
        for row in rows:
            start, end, text = row['offsets']['from'], row['offsets']['to'], row['text']
            if type(start) is not int or type(end) is not int or not isinstance(text, str) or not 0 <= start <= end <= audio_ms + 2000:
                raise ValueError
            text = ' '.join(text.split())
            if not text:
                continue
            end, flags, words = min(end, audio_ms), flags_for(text), ()
            if with_words:
                words = _words(row['tokens'], audio_ms)
                if words:
                    start = words[0].start_ms
                    end = max(start, min(end, words[-1].start_ms + WORD_END_BOUND_MS))
                else:
                    flags += ('NO_WORD_TIMES',)
            segments.append(Segment(start, end, text, flags, words))
        return tuple(segments)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError):
        raise TranscriptionError('ENGINE_BAD_OUTPUT') from None


# ------------------------------------------------------------------------------------------------ a session's runs
def transcribe_run(engine, run, work_dir, *, cancel=None):
    """One unbroken run: stitch, transcribe, shift to session offsets. The stitched copy of the audio is deleted afterwards."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    stitched = work_dir / f'run-{run["first_seq"]:05d}-{run["last_seq"]:05d}.wav'
    try:
        stitch_wavs(run['files'], stitched, run.get('read', Path.read_bytes))
        return shift_segments(engine.transcribe(stitched, cancel=cancel), run['start_offset_ms'])
    finally:
        stitched.unlink(missing_ok=True)
        Path(str(stitched) + '.part').unlink(missing_ok=True)


def transcribe_session(store, sid, engine, work_dir, *, cancel=None):
    """Every unbroken run of a session, in time order. Gaps are NOT filled: each run is its own transcript, so nothing is invented across a gap.
    Returns [(run, transcript)]; the audio files are re-hashed first and damaged audio stops the job."""
    require_stage1()
    return [(run, transcribe_run(engine, run, work_dir, cancel=cancel)) for run in runs_with_files(store, sid)]
