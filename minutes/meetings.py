"""The list of meetings and the details a person typed about each one. One encrypted file beside the recordings."""
from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from . import vault

TYPES = {'BOARD': 'Board', 'TEAM': 'Team', 'PROJECT': 'Project', 'CLIENT': 'Client', 'OTHER': 'Other'}
# The details sent with the transcript. All optional; `agenda` is one item per line.
DETAIL_FIELDS = ('date', 'place', 'chair', 'minute_taker', 'attendees', 'apologies', 'interests', 'agenda', 'next_meeting')
MAX_TITLE = 120
MAX_DETAIL = 4000


class MeetingError(RuntimeError):
    pass


class Meetings:
    def __init__(self, root) -> None:
        self.root = Path(root)
        self.sessions = self.root / 'sessions'
        self.path = self.root / 'meetings.dat'

    def all(self) -> list[dict]:
        """Oldest first. A file that cannot be read is an error, never an empty list (which would then be saved over it)."""
        if not self.path.exists():
            return []
        try:
            return json.loads(vault.for_folder(self.sessions).read_file(self.path).decode('utf-8'))
        except (OSError, ValueError) as exc:
            raise MeetingError(f'The list of meetings could not be read ({self.path}).') from exc

    def _save(self, meetings: list[dict]) -> None:
        vault.for_folder(self.sessions).write_file(self.path, json.dumps(meetings, indent=1).encode('utf-8'))

    def get(self, meeting_id: str) -> dict | None:
        return next((m for m in self.all() if m['id'] == meeting_id), None)

    def add(self, title: str, kind: str = 'TEAM') -> dict:
        meeting = {'id': str(uuid.uuid4()), 'title': _title(title), 'type': kind if kind in TYPES else 'OTHER',
                   'created': datetime.now().isoformat(timespec='minutes'), 'details': {}}
        self._save(self.all() + [meeting])
        return meeting

    def update(self, meeting_id: str, *, title: str | None = None, kind: str | None = None, details: dict | None = None) -> dict:
        meetings = self.all()
        for m in meetings:
            if m['id'] == meeting_id:
                if title is not None:
                    m['title'] = _title(title)
                if kind in TYPES:
                    m['type'] = kind
                if details is not None:
                    m['details'] = {k: str(details.get(k) or '').strip()[:MAX_DETAIL] for k in DETAIL_FIELDS}
                self._save(meetings)
                return m
        raise MeetingError('That meeting is no longer in the list.')

    def delete(self, meeting_id: str) -> None:
        """Removes the meeting and everything kept for it. The caller must have closed it (link, player, transcriber) first."""
        meeting_id = str(uuid.UUID(meeting_id))
        targets = [self.sessions / f'{meeting_id}{suffix}' for suffix in ('.wlink.audio', '.wlink.sqlite', '.minutes')]
        try:
            for target in targets:
                if target.is_symlink():
                    raise MeetingError('Refusing to delete through a link in the data folder.')
                if target.is_dir():
                    parked = target.with_name(target.name + '.deleting')
                    os.rename(target, parked)          # Windows refuses while a file inside is open
                    shutil.rmtree(parked)
                elif target.exists():
                    target.unlink()
        except OSError as exc:
            raise MeetingError('A file of this meeting is in use. Close other windows and try again.') from exc
        self._save([m for m in self.all() if m['id'] != meeting_id])

    def search(self, query: str, more_text=None) -> list[dict]:
        """Meetings whose title, type, date or details hold every word of `query`. `more_text(meeting_id)` adds transcript and minutes text."""
        words = query.casefold().split()
        meetings = self.all()
        if not words:
            return meetings
        found = []
        for m in meetings:
            text = ' '.join([m['title'], TYPES.get(m.get('type'), ''), m['created'], *map(str, m.get('details', {}).values())]).casefold()
            if not all(w in text for w in words) and more_text is not None:
                text += ' ' + more_text(m['id']).casefold()
            if all(w in text for w in words):
                found.append(m)
        return found


def _title(text: str) -> str:
    return ' '.join(str(text).split())[:MAX_TITLE] or 'Meeting'
