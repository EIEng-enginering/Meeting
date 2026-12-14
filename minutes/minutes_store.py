"""The minutes of one meeting: every AI draft as it came (never changed), beside each the person's working copy and approval.
Regenerating adds a draft; it never touches an earlier one or anything a person typed. Encrypted on disk."""
from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import vault

ITEM_SECTIONS = ('decisions', 'actions', 'questions')
_lock = threading.RLock()


class MinutesError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MinutesStore:
    def __init__(self, data_root, meeting_id: str) -> None:
        sessions = Path(data_root) / 'sessions'
        self.vault_folder = sessions
        self.path = sessions / f'{uuid.UUID(meeting_id)}.minutes' / 'minutes.dat'

    def load(self) -> dict:
        with _lock:
            if not self.path.exists():
                return {'drafts': [], 'work': {}, 'parts': {}}
            try:
                return json.loads(vault.for_folder(self.vault_folder).read_file(self.path).decode('utf-8'))
            except (OSError, ValueError) as exc:
                raise MinutesError('The minutes of this meeting could not be read.') from exc

    def _save(self, data: dict) -> None:
        vault.for_folder(self.vault_folder).write_file(self.path, json.dumps(data, ensure_ascii=False).encode('utf-8'))

    # ---- finished parts of a long meeting, so a failure can be retried alone
    def parts(self) -> dict:
        return self.load()['parts']

    def save_parts(self, parts: dict) -> None:
        with _lock:
            data = self.load()
            data['parts'] = parts
            self._save(data)

    # ---- drafts and working copies
    def add_draft(self, draft: dict) -> str:
        with _lock:
            data = self.load()
            data['drafts'].append(draft)
            data['work'][draft['id']] = {'content': copy.deepcopy(draft['content']), 'approved': None, 'updated_utc': _now(), 'updated_by': ''}
            data['parts'] = {}
            self._save(data)
        return draft['id']

    def add_blank(self) -> str:
        """Minutes written by hand, without AI."""
        content = {'summary': '', 'topics': [], 'decisions': [], 'actions': [], 'questions': [], 'checks': []}
        return self.add_draft({'id': uuid.uuid4().hex, 'created_utc': _now(), 'model': '', 'transcript_version': '', 'usage': {}, 'parts': 0,
                               'requests': 0, 'words_replaced': 0, 'warnings': [], 'content': content})

    def drafts(self) -> list[dict]:
        return self.load()['drafts']

    def work(self, draft_id: str) -> dict:
        try:
            return self.load()['work'][draft_id]
        except KeyError:
            raise MinutesError('That draft is not there any more.') from None

    def save_work(self, draft_id: str, content: dict, by: str) -> dict:
        """Saves the person's wording. Any change takes away the approval."""
        with _lock:
            data = self.load()
            work = data['work'].get(draft_id)
            if work is None:
                raise MinutesError('That draft is not there any more.')
            if work['content'] != content:
                work.update(content=copy.deepcopy(content), approved=None, updated_utc=_now(), updated_by=by)
                self._save(data)
            return work

    def approve(self, draft_id: str, by: str) -> dict:
        with _lock:
            data = self.load()
            work = data['work'].get(draft_id)
            if work is None:
                raise MinutesError('That draft is not there any more.')
            waiting = sum(1 for s in ITEM_SECTIONS for item in work['content'][s] if not item.get('accepted'))
            if waiting:
                raise MinutesError(f'{waiting} decision(s), action(s) or question(s) are not accepted yet. Accept or delete each one first.')
            work['approved'] = {'utc': _now(), 'by': by}
            self._save(data)
            return work

    def search_text(self) -> str:
        try:
            data = self.load()
        except (MinutesError, vault.VaultError):
            return ''
        out = []

        def walk(value):
            if isinstance(value, str):
                out.append(value)
            elif isinstance(value, list):
                for v in value:
                    walk(v)
            elif isinstance(value, dict):
                for k, v in value.items():
                    if k not in ('id', 'session_id', 'source'):
                        walk(v)

        walk([w['content'] for w in data['work'].values()])
        return ' '.join(out)
