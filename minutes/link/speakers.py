"""Who is speaking. Lines that sound alike are grouped by themselves and labelled "Speaker 1", "Speaker 2" and so on. A person can name a
stretch of the recording for a speaker (usually the line where they introduce themselves), and then every line that sounds like that sample
carries the name instead. It runs on this PC only, and nothing here uses the network.

A voice print is a list of numbers that describes a voice. It is worked out from the recording when needed and never written anywhere: what is
kept (transcript_store) is only the stretch of time a person chose and the names given to lines. A match is a guess, so it can always be changed.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import re
import wave
from collections import Counter, OrderedDict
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
# Grouping voices nobody has named (figures: docs/SPEAKER_TRIAL.md). Groups are made from the longer lines; shorter ones then join the nearest.
GROUP_ALIKE, GROUP_LINE_MS, GROUP_MIN_MS, MAX_GROUPED_LINES = 0.45, 1500, 4000, 1500
KEEP_NAME = 0.30                                  # a line keeps a name it already has while it still sounds this much like that person
_LABEL = re.compile(r'Speaker \d{1,3}')


def is_label(name: str) -> bool:
    """"Speaker 2" stands for a voice whose name is not known."""
    return bool(_LABEL.fullmatch(name or ''))


def number_of(label: str) -> int:
    return int(label.split()[1])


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


def _print(printer, audio_of, cache, sid: str, start: int, end: int):
    """(voice print, how much sound) of a stretch, or None. Prints are remembered in memory only, while the window is open."""
    key = (sid, start, end)
    if key not in cache:
        sound = audio_of(sid).samples(start, end)
        if sound is None:
            return None                           # not remembered: the sound may arrive yet
        cache[key] = (printer.print_of(sound), len(sound))
    return cache[key]


def voice_prints(store, printer, audio_of, lines_of, cache) -> dict:
    """name -> voice print, from the stretches people chose. A short chosen line ("Hi, I'm Sam") is joined by the lines straight after it
    for as long as they sound like the same voice. "Speaker 2" is not a name: such choices make no voice print."""
    samples = [s for s in ts.speaker_samples(store) if s['name'] and not is_label(s['name'])]
    taken = {(s['session_id'], s['start_ms']) for s in samples}
    totals: dict = {}
    for s in samples:
        chosen = next((line for line in lines_of(s['session_id']) if line['start_ms'] == s['start_ms']), None)
        end = max(s['end_ms'], chosen['sound_end_ms']) if chosen else s['end_ms']
        found = _print(printer, audio_of, cache, s['session_id'], s['start_ms'], end)
        if found is None:
            continue
        first = found[0]
        total = first * found[1]
        length = end - s['start_ms']
        for line in lines_of(s['session_id']):
            if line['start_ms'] < end:
                continue
            if line['start_ms'] - end > MAX_SAMPLE_PAUSE_MS or length >= MAX_SAMPLE_MS or (s['session_id'], line['start_ms']) in taken:
                break
            more = _print(printer, audio_of, cache, s['session_id'], line['start_ms'], line['sound_end_ms'])
            if more is None:
                break
            if float(first @ more[0]) < SAME_VOICE:
                break
            total = total + more[0] * more[1]
            length, end = length + line['sound_end_ms'] - line['start_ms'], line['sound_end_ms']
        totals[s['name']] = totals.get(s['name'], 0) + total
    return {name: total / (float((total @ total) ** 0.5) or 1.0) for name, total in totals.items()}


def closest(vector, people: dict) -> str:
    """The name of the person this voice belongs to, or '' when that is not clear."""
    scores = sorted(((float(vector @ print_), name) for name, print_ in people.items()), key=lambda pair: -pair[0])
    if scores[0][0] < FLOOR or (len(scores) > 1 and scores[0][0] - scores[1][0] < MARGIN):
        return ''
    return scores[0][1]


def _alike_groups(vectors, alike: float) -> list[list[int]]:
    """Join the two most alike groups of lines, again and again, until no two groups sound alike enough."""
    import numpy as np
    count = len(vectors)
    if count < 2:
        return [[0]] if count else []
    same = vectors @ vectors.T
    np.fill_diagonal(same, -np.inf)
    size, members, alive = np.ones(count), [[i] for i in range(count)], np.ones(count, bool)
    while alive.sum() > 1:
        i, j = divmod(int(np.argmax(same)), count)
        if same[i, j] < alike:
            break
        joined = (size[i] * same[i] + size[j] * same[j]) / (size[i] + size[j])     # average likeness of all the pairs of lines
        joined[~alive] = -np.inf
        joined[i] = joined[j] = -np.inf
        same[i, :] = joined
        same[:, i] = joined
        same[j, :] = -np.inf
        same[:, j] = -np.inf
        size[i] += size[j]
        members[i] += members[j]
        alive[j] = False
    return [members[i] for i in range(count) if alive[i]]


def group_voices(found: list, people: dict) -> list[list[int]]:
    """found: [(voice print, length in ms)] of the lines nobody is named for. Returns groups of their positions, one per unnamed voice."""
    import numpy as np
    core = [i for i, (_, length) in enumerate(found) if length >= GROUP_LINE_MS]
    core = sorted(sorted(core, key=lambda i: -found[i][1])[:MAX_GROUPED_LINES])
    if not core:
        return []
    groups = [[core[k] for k in g] for g in _alike_groups(np.stack([found[i][0] for i in core]), GROUP_ALIKE)]
    kept, centres = [], []
    for group in groups:
        total = sum(found[i][0] * found[i][1] for i in group)
        centre = total / (float(np.linalg.norm(total)) or 1.0)
        if sum(found[i][1] for i in group) < GROUP_MIN_MS:
            continue                                             # too little said to call it a voice of its own
        if people and max(float(centre @ p) for p in people.values()) >= FLOOR:
            continue                                             # sounds like somebody named: unclear lines of theirs, not a new voice
        kept.append(list(group))
        centres.append(centre)
    grouped = {i for group in kept for i in group}
    voices = dict(enumerate(centres))
    for i, (vector, _) in enumerate(found):
        if i not in grouped and voices:
            nearest = closest(vector, voices)
            if nearest != '':
                kept[nearest].append(i)
    return kept


def _numbers(groups: list, before: list[str], taken: set) -> list[str]:
    """A "Speaker N" for each group. A group keeps the number most of its lines had, so numbers do not jump about as words arrive;
    new ones are numbered in the order they first speak."""
    labels: list = [None] * len(groups)
    used = set(taken)
    for n in sorted(range(len(groups)), key=lambda n: -len(groups[n])):
        for label, _ in Counter(before[i] for i in groups[n] if is_label(before[i])).most_common():
            if label not in used:
                labels[n] = label
                used.add(label)
                break
    number = 1
    for n in sorted(range(len(groups)), key=lambda n: min(groups[n])):
        if labels[n] is None:
            while f'Speaker {number}' in used:
                number += 1
            labels[n] = f'Speaker {number}'
            used.add(labels[n])
    return labels


def name_lines(store, printer, *, only_new: bool = False, cancel=None, progress=None, cache: dict | None = None) -> dict:
    """Puts a name, or "Speaker N", on the lines of every recording of this meeting. Lines a person has decided are never touched; a line whose
    sound was removed keeps what it had. `only_new` does nothing unless some line has not been looked at yet (all are then worked through
    again, because a voice that has only just said enough changes the groups)."""
    cache = {} if cache is None else cache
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

    every = [(sid, line) for sid in sids for line in lines_of(sid)]
    counts = {'named': 0, 'not_sure': 0, 'lines': 0, 'speakers': 0}
    if only_new and all(line['who_by'] == 'person' or line['who_tried'] for _, line in every):
        return counts
    people = voice_prints(store, printer, audio_of, lines_of, cache)
    chosen = set(ts.speaker_names(store))
    wanted, heard, taken = [], [], set()
    for number, (sid, line) in enumerate(every, 1):
        if cancel is not None and cancel():
            return counts
        if progress is not None and number % 50 == 0:
            progress(number, len(every))
        by_person = line['who_by'] == 'person'
        if by_person and not is_label(line['who']):
            continue
        start, heard_to = line['start_ms'], line['sound_end_ms']
        found = _print(printer, audio_of, cache, sid, start, heard_to) if heard_to - start >= MIN_LINE_MS else None
        if found is None and line['who'] and audio_of(sid).samples(start, heard_to) is None and heard_to - start >= MIN_LINE_MS:
            taken.add(line['who'])                               # its sound is gone: keep what it was given while it was there
            continue
        wanted.append((sid, line))
        heard.append(None if found is None else (found[0], heard_to - start))

    names = [''] * len(wanted)
    for i, (_, line) in enumerate(wanted):
        if heard[i] is None:
            continue
        names[i] = closest(heard[i][0], people) if people else ''
        had = line['who']
        if not names[i] and had in people and float(heard[i][0] @ people[had]) >= KEEP_NAME:
            names[i] = had
    rest = [i for i in range(len(wanted)) if heard[i] is not None and not names[i]]
    groups = group_voices([heard[i] for i in rest], people)
    before = [wanted[i][1]['who'] for i in rest]
    taken |= {line['who'] for _, line in every if line['who_by'] == 'person' and line['who'] in chosen and not is_label(line['who'])}
    for group, label in zip(groups, _numbers(groups, before, {x for x in taken if is_label(x)})):
        for position in group:
            names[rest[position]] = label

    rows: dict = {}
    for (sid, line), name in zip(wanted, names):
        if line['who_by'] == 'person':
            continue
        rows.setdefault(sid, []).append((line['start_ms'], max(line['end_ms'], line['start_ms'] + 1), name))
        counts['named' if name else 'not_sure'] += 1
    for sid, found_rows in rows.items():
        ts.save_matches(store, sid, found_rows)
    counts['lines'] = counts['named'] + counts['not_sure']
    counts['speakers'] = len({name for name in names if name})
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
