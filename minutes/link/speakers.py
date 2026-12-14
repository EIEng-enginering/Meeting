"""Who is speaking. A person names a stretch of the recording for each speaker (usually the line where they introduce themselves); the program
then compares every other transcript line with those voice samples. It runs on this PC only, and nothing here uses the network.

A voice print is a list of numbers that describes a voice. It is worked out from the recording when needed and never written anywhere: what is
kept (transcript_store) is only the stretch of time a person chose and the names given to lines. A match is a guess, so it can always be changed.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import re
import wave
from collections import OrderedDict
from difflib import get_close_matches

from .. import engine_setup
from . import audio_chunks as ac
from . import transcript_store as ts
from . import typed_notes

RATE = 16000
PER_MS = RATE // 1000
# A line is named only when one voice is close enough AND clearly closer than any other (figures: docs/SPEAKER_TRIAL.md).
FLOOR, MARGIN = 0.40, 0.05
MIN_LINE_MS = 1000                                # less sound than this says too little about a voice: the line is left unnamed
SAME_VOICE, MAX_SAMPLE_MS, MAX_SAMPLE_PAUSE_MS = 0.45, 12000, 1000
LAST_WORD_MS, MS_PER_WORD = 500, 300              # how long the last word lasts; an ordinary speaking pace
INTRODUCTIONS_WITHIN_MS = 15 * 60 * 1000


class SpeakerError(RuntimeError):
    """A plain-language refusal (the text is shown to the person)."""


def problem(data_root) -> str | None:
    """Why voices cannot be matched on this PC, or None."""
    if importlib.util.find_spec('sherpa_onnx') is None or importlib.util.find_spec('numpy') is None:
        return 'The speaker tools are not installed with this copy of the program.'
    path = engine_setup.speaker_model(data_root)
    if not path.is_file() or path.stat().st_size != engine_setup.SPEAKER['size']:
        return f"The voice model is not downloaded yet ({engine_setup.SPEAKER['size'] / 1e6:.0f} MB)."
    return None


class VoicePrinter:
    def __init__(self, data_root, threads: int = 4) -> None:
        why = problem(data_root)
        if why:
            raise SpeakerError(why)
        import sherpa_onnx
        path = engine_setup.speaker_model(data_root)
        if hashlib.sha256(path.read_bytes()).hexdigest() != engine_setup.SPEAKER['sha256']:
            raise SpeakerError('The voice model file has changed since it was downloaded. It was not used.')
        try:
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=threads))
        except (RuntimeError, ValueError) as exc:
            raise SpeakerError('The voice model could not be opened.') from exc

    def print_of(self, samples):
        """samples: float32 sound at 16 kHz. Returns a vector of length 1."""
        import numpy as np
        stream = self._extractor.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        vector = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        return vector / (float(np.linalg.norm(vector)) or 1.0)


class SessionAudio:
    """The sound of one recording, decrypted in memory piece by piece. A piece that no longer matches its fingerprint is not used."""

    def __init__(self, store, sid: str) -> None:
        self.store, self.sid = store, sid
        chunks, _ = ac._read(store, sid)
        removed = ac.removed_seqs(store, sid)
        self.chunks = [c for c in chunks if c[0] not in removed]
        self._cache: OrderedDict = OrderedDict()

    def _piece(self, seq: int, sha: str):
        import numpy as np
        if seq not in self._cache:
            sound = None
            try:
                raw = self.store.vault.read_file(ac.chunk_path(self.store, self.sid, seq))
                if hashlib.sha256(raw).hexdigest() == sha:
                    with wave.open(io.BytesIO(raw), 'rb') as f:
                        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (RATE, 1, 2):
                            sound = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            except (OSError, EOFError, wave.Error, ac.VaultError):
                sound = None
            self._cache[seq] = sound
            while len(self._cache) > 4:
                self._cache.popitem(last=False)
        return self._cache[seq]

    def samples(self, start_ms: int, end_ms: int):
        """The sound between two session times, or None when (nearly) none of it is held."""
        import numpy as np
        parts = []
        for seq, chunk_start, duration, sha, _ in self.chunks:
            a, b = max(start_ms, chunk_start), min(end_ms, chunk_start + duration)
            if b > a:
                sound = self._piece(seq, sha)
                if sound is not None:
                    parts.append(sound[(a - chunk_start) * PER_MS:(b - chunk_start) * PER_MS])
        joined = np.concatenate(parts) if parts else None
        return joined if joined is not None and len(joined) >= RATE // 2 else None


def sound_end(line: dict, next_start: int | None) -> int:
    """Where the sound of a line really ends. The engine gets starts right but often cuts an end down to the whole second, which can lose half of a
    short line. So: at least to just after the last word starts (or, without word times, long enough to say the words), never into the next line."""
    words = line.get('words') or []
    said_by = words[-1][0] + LAST_WORD_MS if words else line['start_ms'] + MS_PER_WORD * len(line['text'].split())
    if next_start is not None:
        said_by = min(said_by, next_start)
    return max(line['end_ms'], said_by, line['start_ms'] + 1)


def _speech(store, sid: str) -> list[dict]:
    every = [it for it in ts.timeline(store, sid) if it['kind'] == 'SEGMENT']
    for number, line in enumerate(every):
        line['sound_end_ms'] = sound_end(line, every[number + 1]['start_ms'] if number + 1 < len(every) else None)
    return [it for it in every if 'NON_SPEECH_MARKER' not in it['flags'] and it['text'].strip()]


def voice_prints(store, printer, audio_of, lines_of) -> dict:
    """name -> voice print, from the stretches people chose. A short chosen line ("Hi, I'm Sam") is joined by the lines straight after it
    for as long as they sound like the same voice."""
    samples = [s for s in ts.speaker_samples(store) if s['name']]
    taken = {(s['session_id'], s['start_ms']) for s in samples}
    totals: dict = {}
    for s in samples:
        chosen = next((line for line in lines_of(s['session_id']) if line['start_ms'] == s['start_ms']), None)
        end = max(s['end_ms'], chosen['sound_end_ms']) if chosen else s['end_ms']
        sound = audio_of(s['session_id']).samples(s['start_ms'], end)
        if sound is None:
            continue
        first = printer.print_of(sound)
        total = first * len(sound)
        length = end - s['start_ms']
        for line in lines_of(s['session_id']):
            if line['start_ms'] < end:
                continue
            if line['start_ms'] - end > MAX_SAMPLE_PAUSE_MS or length >= MAX_SAMPLE_MS or (s['session_id'], line['start_ms']) in taken:
                break
            more = audio_of(s['session_id']).samples(line['start_ms'], line['sound_end_ms'])
            if more is None:
                break
            vector = printer.print_of(more)
            if float(first @ vector) < SAME_VOICE:
                break
            total = total + vector * len(more)
            length, end = length + line['sound_end_ms'] - line['start_ms'], line['sound_end_ms']
        totals[s['name']] = totals.get(s['name'], 0) + total
    return {name: total / (float((total @ total) ** 0.5) or 1.0) for name, total in totals.items()}


def closest(vector, people: dict) -> str:
    """The name of the person this voice belongs to, or '' when that is not clear."""
    scores = sorted(((float(vector @ print_), name) for name, print_ in people.items()), reverse=True)
    if scores[0][0] < FLOOR or (len(scores) > 1 and scores[0][0] - scores[1][0] < MARGIN):
        return ''
    return scores[0][1]


def name_lines(store, printer, *, only_new: bool = False, cancel=None, progress=None) -> dict:
    """Matches the lines of every recording of this meeting to the people who have been named. `only_new` leaves lines already looked at.
    Lines a person has decided are never touched; a line whose sound was removed keeps the name it had."""
    sids = [s['session_id'] for s in typed_notes.list_sessions(store) if s['capture_source'] == 'AUDIO']
    audio, lines = {}, {}

    def audio_of(sid):
        if sid not in audio:
            audio[sid] = SessionAudio(store, sid)
        return audio[sid]

    def lines_of(sid):
        if sid not in lines:
            lines[sid] = _speech(store, sid)
        return lines[sid]

    people = voice_prints(store, printer, audio_of, lines_of)
    if len(people) < 2:
        raise SpeakerError('Name at least two people, each with a line where they are speaking, and keep their recording.')
    wanted = [(sid, line) for sid in sids for line in lines_of(sid) if line['who_by'] != 'person' and not (only_new and line['who_tried'])]
    counts = {'named': 0, 'not_sure': 0, 'lines': len(wanted)}
    rows: dict = {}

    def keep():
        for sid, found in rows.items():
            ts.save_matches(store, sid, found)
        rows.clear()

    try:
        for number, (sid, line) in enumerate(wanted, 1):
            if cancel is not None and cancel():
                break
            start, end = line['start_ms'], max(line['end_ms'], line['start_ms'] + 1)
            heard_to = line['sound_end_ms']
            sound = audio_of(sid).samples(start, heard_to) if heard_to - start >= MIN_LINE_MS else None
            if sound is None and line['who']:
                continue                                                  # its sound is gone: keep what was matched while it was there
            name = closest(printer.print_of(sound), people) if sound is not None else ''
            rows.setdefault(sid, []).append((start, end, name))
            counts['named' if name else 'not_sure'] += 1
            if number % 50 == 0:
                keep()
                if progress is not None:
                    progress(number, len(wanted))
    finally:
        keep()
    return counts


# ------------------------------------------------------------------------------------------------ finding introductions
_NAME = r"([A-Z][A-Za-z'’\-]+(?:[ ][A-Z][A-Za-z'’\-]+)?)"
_PLAIN = re.compile(r"(?i:\bmy name(?: is|['’]s))[ ,]+" + _NAME)                       # says it outright: any name is offered
_LOOSE = [re.compile(r"(?i:\b(?:i am|i['’]m|this is))[ ]+" + _NAME),                   # "I'm Sam": only if Sam is on the attendee list
          re.compile(r'\b' + _NAME + r"[ ,]+(?i:speaking|here)\b")]
_NOT_NAMES = {'the', 'a', 'an', 'and', 'so', 'just', 'going', 'here', 'not', 'from', 'with', 'also', 'still', 'really', 'very'}


def attendee_names(details) -> list[str]:
    text = str((details or {}).get('attendees') or '')
    names = (ts.clean_name(re.sub(r'\(.*?\)', ' ', part)) for part in re.split(r'[\n,;]+', text))
    return list(dict.fromkeys(n for n in names if n))


def suggestions(lines: list[dict], attendees: list[str]) -> list[tuple[str, dict]]:
    """[(name, line)] for lines near the start where somebody seems to say who they are. Only suggestions: a person confirms each."""
    by_first: dict = {}
    for name in attendees:
        by_first.setdefault(name.split()[0].lower(), []).append(name)
    found: dict = {}
    for line in lines:
        if line['start_ms'] > INTRODUCTIONS_WITHIN_MS:
            break
        for pattern, outright in [(_PLAIN, True)] + [(p, False) for p in _LOOSE]:
            match = pattern.search(line['text'])
            if not match:
                continue
            said = match.group(1)
            first = said.split()[0].lower()
            known = by_first.get(first) or [n for key in get_close_matches(first, by_first, 1, 0.8) for n in by_first[key]]   # "Anna" heard for "Ana"
            if first in _NOT_NAMES or (not outright and not known):
                continue
            name = known[0] if len(known) == 1 else ts.clean_name(said)
            found.setdefault(name, line)
            break
    return list(found.items())
