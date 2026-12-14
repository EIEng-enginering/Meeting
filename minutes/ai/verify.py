"""The program, not the model, checks that every quote was really said or typed."""
from __future__ import annotations

import bisect
import re

from .source import stamp

NOT_STATED = 'Not stated'
MIN_WORDS = 3
MIN_CHARS = 10
_WORD = re.compile(r'\w+')


def words(text: str) -> list[str]:
    return _WORD.findall(str(text or '').casefold())


class QuoteIndex:
    """A quote counts only when its words appear in the same order, with nothing between, in one audio session or one note."""

    def __init__(self, source: dict) -> None:
        self.blocks = []       # (session, ' a b c ', [character position of each line], [ms of each line])
        for session in source['sessions']:
            groups = [session['lines']] if session['kind'] == 'audio' else [[line] for line in session['lines']]
            for lines in groups:
                text, starts, times = ' ', [], []
                for line in lines:
                    tokens = words(line['text'])
                    if tokens:
                        starts.append(len(text))
                        times.append(line['ms'])
                        text += ' '.join(tokens) + ' '
                if times:
                    self.blocks.append((session, text, starts, times))

    def find(self, quote: str, hint: str = '') -> dict | None:
        tokens = words(quote)
        if not tokens:
            return None
        needle = ' ' + ' '.join(tokens) + ' '
        short = len(tokens) < MIN_WORDS or len(needle.strip()) < MIN_CHARS
        hits = []
        for session, text, starts, times in self.blocks:
            at = text.find(needle)
            while at != -1:
                line = bisect.bisect_right(starts, at + 1) - 1
                end_of_line = starts[line + 1] if line + 1 < len(starts) else len(text)
                # a very short quote proves little: accept it only when it is a whole line or a whole note
                if not short or (starts[line] == at + 1 and at + len(needle) == end_of_line):
                    hits.append({'label': session['label'], 'session_id': session['session_id'], 'kind': session['kind'], 'ms': times[line],
                                 'from': at, 'to': at + len(needle)})
                at = text.find(needle, at + 1)
        if not hits:
            return None
        match = re.match(r'\s*\[?([AN]\d+)\s+(\d+):(\d\d):(\d\d)', str(hint or ''))
        if match:
            label, ms = match.group(1), (int(match.group(2)) * 3600 + int(match.group(3)) * 60 + int(match.group(4))) * 1000
            hits.sort(key=lambda h: (h['label'] != label, abs(h['ms'] - ms)))
        return hits[0]


def when(hit: dict) -> str:
    return f"{hit['label']} {stamp(hit['ms'])}"


def check_items(items: list[dict], index: QuoteIndex, known_text: str) -> list[dict]:
    """Adds `supported`, `source`, `time` (where the quote really is) and `flags` to decisions, actions and questions.
    `known_text` is everything that was sent: owners and due dates must appear in it."""
    known = ' ' + ' '.join(words(known_text)) + ' '
    out = []
    for item in items:
        hit = index.find(item.get('quote', ''), item.get('time', ''))
        flags = []
        for field, label in (('who', 'Owner'), ('due', 'Due date')):
            if field in item:
                value = (item[field] or '').strip() or NOT_STATED
                item[field] = value
                if value.casefold() != NOT_STATED.casefold() and ' ' + ' '.join(words(value)) + ' ' not in known:
                    flags.append(f'{label} "{value}" does not appear in the meeting text: check.')
        out.append({**item, 'supported': hit is not None, 'source': hit, 'time': when(hit) if hit else '', 'flags': flags})
    return out
