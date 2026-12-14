"""Words replaced before anything is sent, and put back in what comes home. All of it happens on this PC."""
from __future__ import annotations

import re


def parse(text: str) -> list[tuple[str, str]]:
    """One per line: `Real name = Stand-in`. A line without `=` gets a numbered stand-in. Longest first."""
    pairs, seen, used = [], set(), set()
    number = 0
    for line in str(text or '').splitlines():
        find, _, replacement = line.partition('=')
        find = ' '.join(find.split())
        replacement = ' '.join(replacement.split()).replace('<', '').replace('>', '')
        if not find or find.casefold() in seen:
            continue
        seen.add(find.casefold())
        while not replacement or replacement.casefold() in used:      # two real names must not share a stand-in
            number += 1
            replacement = f'Name{number}'
        used.add(replacement.casefold())
        pairs.append((find, replacement))
    return sorted(pairs, key=lambda p: -len(p[0]))


def _swap(text: str, pairs: list[tuple[str, str]]) -> str:
    if not pairs or not text:
        return text
    table = {a.casefold(): b for a, b in pairs}
    alternatives = '|'.join(r'\s+'.join(re.escape(w) for w in a.split()) for a, _ in pairs)
    pattern = re.compile(r'(?<!\w)(?:' + alternatives + r')(?!\w)', re.IGNORECASE)
    return pattern.sub(lambda m: table.get(' '.join(m.group(0).split()).casefold(), m.group(0)), text)


def apply(value, pairs):
    """Replaces in every string of a text, list or dictionary (identifiers are left alone)."""
    if isinstance(value, str):
        return _swap(value, pairs)
    if isinstance(value, list):
        return [apply(v, pairs) for v in value]
    if isinstance(value, dict):
        return {k: (v if k in ('session_id', 'label', 'id', 'kind') else apply(v, pairs)) for k, v in value.items()}
    return value


def restore(value, pairs):
    return apply(value, sorted(((b, a) for a, b in pairs), key=lambda p: -len(p[0])))
