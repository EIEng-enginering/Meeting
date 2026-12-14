"""EIE Minutes: the main window.

One meeting = one id. The phone link, the audio, the transcripts, the corrections and the minutes of that meeting live, encrypted,
in the data folder. Audio stays on this PC. Text goes to OpenAI only when a person presses Generate and agrees.
"""
from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime
from types import SimpleNamespace
from pathlib import Path

from . import vault
from .link.integration import WorkshopLinkController
from .link.transcript_review import EngineSettings, ReviewError, TranscriptReview
from .meetings import MeetingError, Meetings, TYPES
from .paths import APP_NAME, RESOURCES, default_data_root, program_folder
from .settings import Settings


def clean_leftovers(sessions: Path) -> None:
    """Decrypted working copies left behind if the program was stopped in the middle of transcribing."""
    for pattern in ('wlink-live-*', 'wlink-stt-*'):
        for folder in sessions.glob(pattern):
            if folder.is_dir() and not folder.is_symlink():
                shutil.rmtree(folder, ignore_errors=True)


def make_window(data_root: Path | None = None):
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
    from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSplitter,
                                   QStackedWidget, QVBoxLayout, QWidget)
    from .link.live_transcript import status_text
    from .link.qt_panel import make_panel
    from .link.transcript_dialog import make_transcript_dialog
    from .minutes_store import MinutesStore
    from .ui.common import apply_style, ask, note, primary, styled, tell
    from .ui.generate_dialog import GenerateDialog
    from .ui.meeting_dialog import MeetingDialog
    from .ui.review_dialog import ReviewDialog
    from .ui.settings_dialog import SettingsDialog

    root = Path(data_root) if data_root else default_data_root()
    (root / 'sessions').mkdir(parents=True, exist_ok=True)
    vault.for_folder(root / 'sessions')          # fails here, loudly, if the data cannot be opened
    apply_style()

    class MainWindow(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.data_root = root
            self.meetings = Meetings(root)
            self.settings = Settings(root)
            self.session = None                  # the open meeting, in the shape the link code expects
            self.link = WorkshopLinkController()
            self.panel = None
            self.transcript_dialog = None
            self.live = None                     # the automatic transcript of the open meeting
            self.live_enabled = True
            self.setWindowTitle(APP_NAME)
            self.setWindowIcon(QIcon(str(RESOURCES / 'icon.ico')))
            self.resize(1040, 700)
            self.setMinimumSize(860, 620)
            self.search_texts: dict = {}         # meeting id -> (what the files looked like, the words in them)
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            splitter = QSplitter()
            splitter.setChildrenCollapsible(False)
            outer.addWidget(splitter)

            # left: the meetings
            left = QWidget()
            col = QVBoxLayout(left)
            col.setContentsMargins(12, 12, 8, 12)
            col.setSpacing(8)
            self.new_btn = primary(QPushButton('+  New meeting'))
            self.new_btn.setToolTip('Ctrl+N')
            col.addWidget(self.new_btn)
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText('Search all meetings…')
            self.search_edit.setClearButtonEnabled(True)
            self.search_edit.setToolTip('Looks in names, details, transcripts and minutes (Ctrl+F)')
            col.addWidget(self.search_edit)
            self.meeting_list = QListWidget()
            self.meeting_list.setSpacing(2)
            self.meeting_list.setTextElideMode(Qt.TextElideMode.ElideRight)
            self.meeting_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            col.addWidget(self.meeting_list, 1)
            row = QHBoxLayout()
            self.settings_btn = QPushButton('Settings')
            self.help_btn = QPushButton('Help')
            self.help_btn.setToolTip('F1')
            row.addWidget(self.settings_btn)
            row.addWidget(self.help_btn)
            col.addLayout(row)
            splitter.addWidget(left)

            # right: the chosen meeting, or how to begin
            self.pages = QStackedWidget()
            splitter.addWidget(self.pages)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([320, 720])

            empty = QWidget()
            col = QVBoxLayout(empty)
            col.setContentsMargins(48, 24, 48, 24)
            col.addStretch(1)
            self.empty_title = styled(note(), heading='page')
            self.empty_text = styled(note(), muted=True)
            col.addWidget(self.empty_title)
            col.addWidget(self.empty_text)
            row = QHBoxLayout()
            self.first_btn = primary(QPushButton('New meeting'))
            row.addWidget(self.first_btn)
            row.addStretch(1)
            col.addLayout(row)
            col.addStretch(2)
            self.pages.addWidget(empty)

            detail = QWidget()
            col = QVBoxLayout(detail)
            col.setContentsMargins(20, 16, 20, 12)
            col.setSpacing(12)
            row = QHBoxLayout()
            self.title_label = styled(note(), heading='page')
            row.addWidget(self.title_label, 1)
            self.edit_btn = QPushButton('Edit details')
            self.delete_btn = QPushButton('Delete…')
            row.addWidget(self.edit_btn, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(self.delete_btn, 0, Qt.AlignmentFlag.AlignTop)
            col.addLayout(row)
            self.facts_label = styled(note(), muted=True)
            col.addWidget(self.facts_label)

            def card(number, title):
                frame = styled(QFrame(), card=True)
                inner = QVBoxLayout(frame)
                inner.setContentsMargins(16, 12, 16, 14)
                inner.setSpacing(8)
                inner.addWidget(styled(QLabel(f'{number}.  {title}'), heading='card'))
                status = note()
                inner.addWidget(status)
                buttons = QHBoxLayout()
                buttons.setSpacing(8)
                inner.addLayout(buttons)
                col.addWidget(frame)
                return status, buttons

            self.record_status, row = card(1, 'Record')
            self.link_btn = QPushButton('Record with phone…')
            row.addWidget(self.link_btn)
            row.addStretch(1)
            self.transcript_status, row = card(2, 'Transcript')
            self.transcript_btn = QPushButton('Open transcript…')
            self.download_btn = QPushButton('Save as text…')
            row.addWidget(self.transcript_btn)
            row.addWidget(self.download_btn)
            row.addStretch(1)
            self.minutes_status, row = card(3, 'Minutes')
            self.generate_btn = QPushButton('Write with AI…')
            self.review_btn = QPushButton('Check and export…')
            self.blank_btn = QPushButton('Write by hand')
            row.addWidget(self.generate_btn)
            row.addWidget(self.review_btn)
            row.addWidget(self.blank_btn)
            row.addStretch(1)
            col.addStretch(1)
            self.live_label = styled(note(), muted=True)
            col.addWidget(self.live_label)
            row = QHBoxLayout()
            row.addWidget(styled(QLabel('Your name, recorded with corrections and approval'), muted=True))
            self.name_edit = QLineEdit(self.settings.load()['your_name'] or os.environ.get('USERNAME', ''))
            self.name_edit.setMaxLength(120)
            row.addWidget(self.name_edit, 1)
            col.addLayout(row)
            self.pages.addWidget(detail)

            self.meeting_list.currentItemChanged.connect(self.meeting_chosen)
            self.search_edit.textChanged.connect(lambda _: self.search_timer.start())
            self.new_btn.clicked.connect(self.ask_new_meeting)
            self.first_btn.clicked.connect(self.ask_new_meeting)
            self.meeting_list.itemDoubleClicked.connect(lambda _: self.edit_meeting())
            for keys, action in (('Ctrl+N', self.ask_new_meeting), ('Ctrl+F', self.search_edit.setFocus), ('F1', self.show_help)):
                QShortcut(QKeySequence(keys), self, activated=action)
            self.edit_btn.clicked.connect(self.edit_meeting)
            self.delete_btn.clicked.connect(self.delete_meeting)
            self.settings_btn.clicked.connect(self.show_settings)
            self.help_btn.clicked.connect(self.show_help)
            self.link_btn.clicked.connect(self.show_link)
            self.transcript_btn.clicked.connect(self.show_transcript)
            self.download_btn.clicked.connect(self.download)
            self.generate_btn.clicked.connect(self.write_minutes)
            self.review_btn.clicked.connect(lambda: self.show_minutes())
            self.blank_btn.clicked.connect(self.write_by_hand)
            self.name_edit.editingFinished.connect(self.name_changed)
            self.search_timer = QTimer(self)
            self.search_timer.setSingleShot(True)
            self.search_timer.setInterval(300)
            self.search_timer.timeout.connect(lambda: self.fill_meetings())
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.timer.start(2000)
            self.fill_meetings()

        # ------------------------------------------------------------------------------------------- meetings
        def meeting_text(self, meeting_id: str) -> str:
            """The words of one meeting, for searching."""
            try:
                words = ' '.join(line['text'] for s in self.source_of(meeting_id)['sessions'] for line in s['lines'])
                store = MinutesStore(root, meeting_id)
                if store.path.exists():
                    stamp = store.path.stat().st_mtime_ns
                    held = self.search_texts.get(('minutes', meeting_id))
                    if held is None or held[0] != stamp:
                        held = self.search_texts[('minutes', meeting_id)] = (stamp, store.search_text())
                    words += ' ' + held[1]
                return words
            except Exception:
                return ''

        def when(self, meeting: dict) -> str:
            """The date the person typed, otherwise the day the meeting was added."""
            typed = str((meeting.get('details') or {}).get('date') or '').strip()
            if typed:
                try:
                    return f"{datetime.fromisoformat(typed):%d %b %Y}"
                except ValueError:
                    return typed
            return f"{datetime.fromisoformat(meeting['created']):%d %b %Y}"

        def minutes_state(self, meeting_id: str) -> tuple[str, str]:
            """(one or two words for the list, a sentence for the meeting page)"""
            store = MinutesStore(root, meeting_id)
            if not store.path.exists():
                return '', 'Not written yet. Use your own OpenAI account, or write them yourself.'
            try:
                data = store.load()
                if not data['drafts']:
                    return '', 'Not written yet.'
                work = data['work'][data['drafts'][-1]['id']]
            except Exception:
                return '', 'The minutes could not be read.'
            if work['approved']:
                return 'Minutes approved', f"Approved by {work['approved']['by'] or 'not stated'} on {work['approved']['utc'][:10]}. Ready to export."
            items = [i for name in ('decisions', 'actions', 'questions') for i in work['content'].get(name, [])]
            accepted = sum(1 for i in items if i.get('accepted'))
            progress = f' {accepted} of {len(items)} decisions, actions and questions accepted.' if items else ''
            return 'Draft minutes', 'A draft is waiting to be checked.' + progress

        def describe_meeting(self) -> None:
            """Fills the meeting page: what there is, and which step comes next."""
            if self.session is None or self.current_meeting_id() != self.session.case_id:
                return
            meeting = self.meetings.get(self.session.case_id)
            if not meeting:
                return
            details = meeting.get('details') or {}
            self.title_label.setText(meeting['title'])
            facts = [TYPES.get(meeting.get('type'), 'Other'), self.when(meeting)] + [details[k] for k in ('place',) if details.get(k)]
            people = ' '.join(str(details.get('attendees') or '').replace('\n', ', ').split())
            self.facts_label.setText('  ·  '.join(facts) + (f'\nAttendees: {people}' if people else '\nNo attendees entered yet.'))
            lines, sessions, heard = 0, 0, False
            try:
                review = self.review()
                recordings = review.audio_sessions()
                sessions = len(recordings)
                milliseconds = sum(s['audio_ms'] for s in recordings)
                heard = any(s['transcribed'] for s in recordings)
                source = self.source_of(meeting['id'])
                lines = sum(len(s['lines']) for s in source['sessions'])
            except Exception:
                milliseconds, source = 0, None
            running = bool(self.link.link is not None and self.link.link.active)
            minutes = f'{milliseconds / 60000:.0f} min' if milliseconds >= 60000 else f'{milliseconds // 1000} s'
            many = f'{sessions} recordings' if sessions > 1 else '1 recording'
            self.record_status.setText(('The phone link is running. ' if running else '')
                                       + (f'{many}, {minutes} of audio.' if sessions else 'No recording yet. Your phone records and sends it to this PC.'))
            ready = EngineSettings(self.data_root / 'engine.json').load() is not None
            words = (f'{lines} lines of words and notes.' if lines > 1 else '1 line of words and notes.') if lines else ('Recorded, but no words yet.' if sessions and not heard else 'No words yet.')
            self.transcript_status.setText(words + ('' if ready else '\nThe speech engine is not set up: open Settings, “Speech engine and data”.'))
            self.minutes_status.setText(self.minutes_state(meeting['id'])[1])
            written = MinutesStore(root, meeting['id']).path.exists()
            next_button = self.review_btn if written else self.generate_btn if lines else self.transcript_btn if sessions else self.link_btn
            for button in (self.link_btn, self.transcript_btn, self.generate_btn, self.review_btn):
                if bool(button.property('primary')) != (button is next_button):
                    button.setProperty('primary', button is next_button)
                    button.style().unpolish(button)
                    button.style().polish(button)
            self.download_btn.setEnabled(sessions > 0)
            self.review_btn.setEnabled(written)

        def source_of(self, meeting_id: str) -> dict:
            """The words of a meeting, read again only when its files have changed."""
            from .ai.source import build_source
            database = root / 'sessions' / f'{meeting_id}.wlink.sqlite'
            if not database.exists():
                return {'sessions': [], 'warnings': [], 'version': ''}
            stamp = (database.stat().st_mtime_ns, database.stat().st_size)
            held = self.search_texts.get(('source', meeting_id))
            if held is None or held[0] != stamp:
                held = self.search_texts[('source', meeting_id)] = (stamp, build_source(root, meeting_id))
            return held[1]

        def current_meeting_id(self) -> str | None:
            item = self.meeting_list.currentItem()
            return item.data(Qt.ItemDataRole.UserRole) if item else None

        def fill_meetings(self, select: str | None = None) -> None:
            select = select or (self.session.case_id if self.session else None)
            query = self.search_edit.text().strip()
            try:
                meetings = self.meetings.search(query, self.meeting_text) if query else self.meetings.all()
            except (MeetingError, vault.VaultError) as exc:
                self.live_label.setText(str(exc))
                return
            self.meeting_list.blockSignals(True)
            self.meeting_list.clear()
            chosen = None
            for m in reversed(meetings):
                minutes_word = self.minutes_state(m['id'])[0]
                item = QListWidgetItem(f"{m['title']}\n{TYPES.get(m.get('type'), 'Other')}  ·  {self.when(m)}" + (f'  ·  {minutes_word}' if minutes_word else ''))
                item.setData(Qt.ItemDataRole.UserRole, m['id'])
                item.setToolTip(m['title'])
                self.meeting_list.addItem(item)
                if m['id'] == select:
                    chosen = item
            if chosen is None and self.meeting_list.count() and not self.session and not query:
                chosen = self.meeting_list.item(0)
            if chosen is not None:
                self.meeting_list.setCurrentItem(chosen)
            self.meeting_list.blockSignals(False)
            if chosen is not None:
                self.meeting_chosen()
            self.update_buttons()

        def ask_new_meeting(self) -> None:
            dialog = MeetingDialog(self)
            if dialog.exec():
                values = dialog.values()
                self.new_meeting(values['title'], values['kind'], values['details'])

        def new_meeting(self, title: str, kind: str = 'TEAM', details: dict | None = None) -> None:
            meeting = self.meetings.add(title, kind)
            if details:
                self.meetings.update(meeting['id'], details=details)
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self.fill_meetings(select=meeting['id'])

        def edit_meeting(self) -> None:
            if self.session is None:
                return
            dialog = MeetingDialog(self, self.meetings.get(self.session.case_id))
            if dialog.exec():
                values = dialog.values()
                self.meetings.update(self.session.case_id, title=values['title'], kind=values['kind'], details=values['details'])
                self.session.case_title = self.meetings.get(self.session.case_id)['title']
                self.fill_meetings()

        def delete_meeting(self) -> None:
            if self.session is None:
                return
            meeting_id, title = self.session.case_id, self.session.case_title
            if not ask(self, 'Delete meeting', f'Delete "{title}" with its recordings, transcripts and minutes?\n\nThis cannot be undone. '
                                               'Files you have exported or downloaded are not touched.', 'Delete meeting'):
                return
            self.close_meeting()
            try:
                self.meetings.delete(meeting_id)
            except (MeetingError, OSError) as exc:
                tell(self, 'Delete meeting', str(exc), warning=True)
            self.fill_meetings()

        def meeting_chosen(self, *_) -> None:
            meeting_id = self.current_meeting_id()
            if meeting_id is None or (self.session and meeting_id == self.session.case_id):
                self.update_buttons()
                return
            meeting = self.meetings.get(meeting_id)
            self.close_meeting()
            if meeting:
                self.session = SimpleNamespace(case_id=meeting['id'], case_title=meeting['title'], actor=self.name_edit.text().strip() or 'Note taker',
                                               lock=object(), consent=None)
            self.update_buttons()

        def name_changed(self) -> None:
            self.settings.save(your_name=self.name_edit.text().strip())
            if self.session is not None:
                self.session.actor = self.name_edit.text().strip() or 'Note taker'

        def update_buttons(self) -> None:
            """Nothing can be done to a meeting that is not the one selected in the list (for example one a search has hidden)."""
            shown = self.session is not None and self.current_meeting_id() == self.session.case_id
            for button in (self.link_btn, self.transcript_btn, self.download_btn, self.edit_btn, self.delete_btn,
                           self.generate_btn, self.review_btn, self.blank_btn):
                button.setEnabled(shown)
            self.pages.setCurrentIndex(1 if shown else 0)
            if shown:
                self.describe_meeting()      # switches off what there is nothing for yet, and marks the next step
                return
            searching = bool(self.search_edit.text().strip())
            if searching and not self.meeting_list.count():
                self.empty_title.setText('Nothing found')
                self.empty_text.setText('No meeting has all of those words in its name, details, transcript or minutes.')
            elif self.meeting_list.count():
                self.empty_title.setText('Choose a meeting')
                self.empty_text.setText('Pick one in the list on the left.')
            else:
                self.empty_title.setText('Welcome to EIE Minutes')
                self.empty_text.setText('1.  Add a meeting and say who is there.\n2.  Record it with your phone; the words appear on this PC.\n'
                                        '3.  Draft the minutes, check them, approve and export.\n\nBefore the first recording, open Settings once to set up the speech engine.')
            self.first_btn.setVisible(not searching)

        def close_meeting(self) -> None:
            """Stops the link, the windows and the speech program of the open meeting. Audio and words stay."""
            self.link.stop()
            for name in ('panel', 'transcript_dialog'):
                window = getattr(self, name)
                if window is not None:
                    window.close()
                    setattr(self, name, None)
            self.stop_live()
            self.session = None

        # ------------------------------------------------------------------------------------------- phone link
        def show_link(self) -> None:
            if self.session is None:
                return
            self.session.consent = self.settings.consent()        # read when the link starts
            if self.panel is None:
                self.panel = make_panel(self.link, lambda: self.session, self.data_root / 'sessions', cert_root=self.data_root)
                self.panel.setWindowIcon(self.windowIcon())
                screen = self.panel.screen()
                self.panel.resize(900, min(760, screen.availableGeometry().height() - 48) if screen is not None else 760)
            self.panel.show()
            self.panel.raise_()

        # ------------------------------------------------------------------------------------------- transcript
        def review(self) -> TranscriptReview:
            return TranscriptReview(lambda: self.session, self.data_root / 'sessions', self.data_root / 'engine.json')

        def tick(self) -> None:
            """The automatic transcript starts once the link runs or the transcript window is open, and then keeps going."""
            running = bool(self.link.link is not None and self.link.link.active)
            showing = self.transcript_dialog is not None and self.transcript_dialog.isVisible()
            if self.live is None and self.session is not None and (running or showing):
                try:
                    self.live = self.review().live_transcriber()
                except Exception:
                    return
                self.live.set_enabled(self.live_enabled)
                self.live.start()
            if self.session is not None:
                self.live_label.setText(status_text(self.live.status()) if self.live is not None else '')
                if running or self.live is not None:
                    self.describe_meeting()

        def stop_live(self) -> None:
            if self.live is not None:
                self.live.stop()
                self.live = None

        def set_live_enabled(self, flag: bool) -> None:
            self.live_enabled = bool(flag)
            if self.live is not None:
                self.live.set_enabled(flag)

        def show_transcript(self) -> None:
            if self.session is None:
                return
            if self.transcript_dialog is None or not self.transcript_dialog.isVisible():
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)        # a long meeting's sound files are all checked first
                try:
                    self.transcript_dialog = make_transcript_dialog(self.review(), live=self)
                finally:
                    QApplication.restoreOverrideCursor()
                self.transcript_dialog.setWindowIcon(self.windowIcon())
            self.transcript_dialog.show()
            self.transcript_dialog.raise_()
            self.tick()

        def download(self) -> None:
            if self.session is None:
                return
            try:
                result = self.review().export_all()
            except ReviewError as exc:
                tell(self, 'Save the transcript', str(exc))
                return
            path, _ = QFileDialog.getSaveFileName(self, 'Download the transcript', 'meeting_transcript.txt', 'Text (*.txt)')
            if not path:
                return
            try:
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(result['text'] + '\n')
            except OSError:
                tell(self, 'Save the transcript', 'Could not save that file.', warning=True)
                return
            tell(self, 'Save the transcript', f"Saved {result['sessions']} recording(s).\n\n{result['state']}")

        # ------------------------------------------------------------------------------------------- minutes
        def write_minutes(self) -> None:
            if self.session is None:
                return
            try:
                dialog = GenerateDialog(self.data_root, self.session.case_id, self)
                if dialog.exec() and dialog.draft_id:
                    self.show_minutes(dialog.draft_id)
                self.fill_meetings()
            except Exception as exc:
                tell(self, 'Write minutes', str(exc) or type(exc).__name__, warning=True)

        def write_by_hand(self) -> None:
            if self.session is None:
                return
            store = MinutesStore(self.data_root, self.session.case_id)
            drafts = store.drafts()
            if drafts and not ask(self, 'Write by hand', 'This meeting already has minutes. Start another, empty, set? The others are kept.', 'Start another'):
                return
            self.show_minutes(store.add_blank())

        def show_minutes(self, draft_id: str | None = None) -> None:
            if self.session is None:
                return
            try:
                if not MinutesStore(self.data_root, self.session.case_id).drafts():
                    tell(self, 'Minutes', 'There are no minutes yet. Press "Write with AI…" or "Write by hand".')
                    return
                dialog = ReviewDialog(self.data_root, self.session.case_id, self, actor=lambda: self.name_edit.text().strip(),
                                      review=self.review(), draft_id=draft_id)
                dialog.exec()
                self.fill_meetings()
            except Exception as exc:
                tell(self, 'Minutes', str(exc) or type(exc).__name__, warning=True)

        # ------------------------------------------------------------------------------------------- the rest
        def show_settings(self) -> None:
            SettingsDialog(self.data_root, self).exec()
            if self.session is not None:
                self.session.consent = self.settings.consent()
                self.describe_meeting()

        def changeEvent(self, event) -> None:
            from PySide6.QtCore import QEvent
            if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and hasattr(self, 'timer'):
                self.describe_meeting()          # a recording or a correction may have been made in another window
            super().changeEvent(event)

        def show_help(self) -> None:
            for guide in (program_folder() / 'docs' / 'USER_GUIDE.html', Path(__file__).resolve().parent / 'resources' / 'USER_GUIDE.html'):
                if guide.is_file():
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
                    return
            tell(self, 'Help', 'The user guide is missing.')

        def closeEvent(self, event) -> None:
            self.timer.stop()
            self.close_meeting()
            super().closeEvent(event)

    clean_leftovers(root / 'sessions')
    return MainWindow()


def main() -> int:
    from PySide6.QtCore import QLockFile
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(RESOURCES / 'icon.ico')))
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('au.com.eieng.minutes')
    root = default_data_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(root / 'running.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(100):
            QMessageBox.information(None, APP_NAME, f'{APP_NAME} is already open.')
            return 0
        window = make_window(root)
    except (vault.VaultError, OSError) as exc:
        QMessageBox.critical(None, APP_NAME, f'{APP_NAME} cannot start.\n\n{exc}\n\nData folder: {root}')
        return 1
    window.show()
    return app.exec()
