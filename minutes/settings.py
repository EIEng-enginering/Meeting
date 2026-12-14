"""Choices the person made. No key and no password is ever kept here (the OpenAI key lives in Windows Credential Manager)."""
from __future__ import annotations

import json
from pathlib import Path

from . import vault
from .link.server import DEFAULT_CONSENT

DEFAULTS = {
    'model': '',                  # chosen from the list read for the person's own key; never built in
    'part_tokens': 30000,         # a longer meeting is summarised in parts of about this size
    'replacements': '',           # "Real name = Stand-in", one per line, applied before anything is sent
    'consent_audio': DEFAULT_CONSENT['audio'],
    'consent_notes': DEFAULT_CONSENT['notes'],
    'hide_non_text_models': True,
    'your_name': '',              # recorded beside corrections and approvals; empty means the Windows account name
}
PART_TOKENS_RANGE = (2000, 200000)
# The recording wording before voices were told apart: a saved copy of it is replaced, so the announcement stays true.
EARLIER_CONSENT_AUDIO = DEFAULT_CONSENT['audio'].replace('Voices may be compared on that PC to note who is speaking. ', '')


class Settings:
    def __init__(self, root) -> None:
        self.root = Path(root)
        self.path = self.root / 'settings.dat'

    def load(self) -> dict:
        data = dict(DEFAULTS)
        if self.path.exists():
            try:
                stored = json.loads(vault.for_folder(self.root / 'sessions').read_file(self.path).decode('utf-8'))
                data.update({k: v for k, v in stored.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
            except (OSError, ValueError):
                pass
        if data['consent_audio'] == EARLIER_CONSENT_AUDIO:
            data['consent_audio'] = DEFAULT_CONSENT['audio']
        low, high = PART_TOKENS_RANGE
        data['part_tokens'] = max(low, min(high, data['part_tokens']))
        return data

    def save(self, **changes) -> dict:
        data = self.load()
        data.update({k: v for k, v in changes.items() if k in DEFAULTS})
        vault.for_folder(self.root / 'sessions').write_file(self.path, json.dumps(data, indent=1).encode('utf-8'))
        return data

    def consent(self) -> dict:
        data = self.load()
        return {'audio': data['consent_audio'], 'notes': data['consent_notes']}
