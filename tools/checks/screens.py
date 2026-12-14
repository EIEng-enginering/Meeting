"""Photographs every PC screen with invented meetings, without showing anything on the desktop.

    python tools/checks/screens.py OUTPUT_FOLDER [light|dark]

Nothing is sent anywhere: the "AI" is a stand-in on this PC and the data is made up, in a temporary folder.
"""
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT), str(PROJECT / 'tests')]

OUT = Path(sys.argv[1])
SCHEME = sys.argv[2] if len(sys.argv) > 2 else 'light'

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication([])
app.styleHints().setColorScheme(Qt.ColorScheme.Dark if SCHEME == 'dark' else Qt.ColorScheme.Light)

import helpers
import fake_openai
from minutes.ai import keys
from minutes.meetings import Meetings

LINES = [
    (0, 'Welcome everyone to the weekly project meeting.'),
    (4000, 'First item is the site schedule.'),
    (9000, 'The concrete supplier can only deliver on Monday, so we have decided to move the concrete pour to Monday.'),
    (17000, 'Sam will send the revised drawings to the client by Friday.'),
    (24000, 'There is one open question about the crane hire.'),
    (30000, 'The safety audit found two items that need attention before the next meeting.'),
    (38000, 'Jordan will update the risk register this week.'),
]
CONTENT = {
    'summary': 'The meeting covered the site schedule, the drawings for the client, crane hire and the findings of the safety audit.',
    'topics': [{'title': 'Site schedule', 'summary': 'The supplier can only deliver on Monday, so the pour moves to Monday.'},
               {'title': 'Safety audit', 'summary': 'Two items need attention before the next meeting.'}],
    'decisions': [{'text': 'Move the concrete pour to Monday.', 'quote': 'we have decided to move the concrete pour to Monday', 'time': 'A1 00:00:09'}],
    'actions': [{'what': 'Send the revised drawings to the client.', 'who': 'Sam', 'due': 'Friday', 'quote': 'Sam will send the revised drawings to the client by Friday', 'time': 'A1 00:00:17'},
                {'what': 'Update the risk register.', 'who': 'Jordan', 'due': 'This week', 'quote': 'Jordan will update the risk register this week', 'time': 'A1 00:00:38'},
                {'what': 'Order new hard hats.', 'who': 'Alex', 'due': '', 'quote': 'we need to order new hard hats', 'time': 'A1 00:00:30'}],
    'questions': [{'text': 'Crane hire is not settled.', 'quote': 'open question about the crane hire', 'time': 'A1 00:00:24'}],
    'checks': [{'text': 'Confirm who is following up the crane hire.', 'reason': 'No owner was named.'}],
}


def pump(seconds=0.3, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        app.processEvents()
        time.sleep(0.02)


def shot(widget, name, size=None):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    if size:
        widget.resize(*size)
    widget.show()
    pump()
    widget.grab().save(str(OUT / f'{SCHEME}-{name}.png'))


def boxes(name, call):
    """Message boxes block; photograph instead of waiting."""
    original = QMessageBox.exec

    def fake(box):
        shot(box, name)
        box.close()
        return 0
    QMessageBox.exec = fake
    try:
        call()
    finally:
        QMessageBox.exec = original


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fake = fake_openai.FakeOpenAI(lambda body: fake_openai.reply_text(CONTENT))
    keys.get_key = lambda: (fake_openai.GOOD_KEY, 'test')
    keys.describe = lambda: 'OpenAI key: ends in WXYZ (saved in Windows Credential Manager).'
    from minutes.ai.client import OpenAIClient
    from minutes.ai.generate import generate
    from minutes.app import make_window
    from minutes.minutes_store import MinutesStore
    from minutes.settings import Settings
    from minutes.ui.generate_dialog import GenerateDialog
    from minutes.ui.meeting_dialog import MeetingDialog
    from minutes.ui.review_dialog import ReviewDialog, SECTIONS
    from minutes.ui.settings_dialog import SettingsDialog

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
        window = make_window(Path(empty))
        shot(window, '01-main-empty')
        window.close()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        meetings = Meetings(root)
        meetings.add('Board meeting, November', 'BOARD')
        meetings.add('Client catch-up about the warehouse extension and its programme', 'CLIENT')
        weekly = meetings.add('Weekly project meeting', 'PROJECT')
        mid = weekly['id']
        meetings.update(mid, details={'date': '2026-12-11', 'place': 'Site office', 'chair': 'Alex Example', 'minute_taker': 'Sam Example',
                                      'attendees': 'Alex Example, Sam Example, Jordan Example', 'apologies': 'Robin Example',
                                      'agenda': 'Site schedule\nDrawings\nSafety audit'})
        helpers.add_audio(root, mid, LINES)
        helpers.add_note(root, mid, 'Crane quote still to come.', 26000, ('PARKING',))
        Settings(root).save(model='text-model-new')

        window = make_window(root)
        window.live_enabled = False
        shot(window, '02-main')
        window.search_edit.setText('zebra')
        pump(0.6)
        shot(window, '03-main-search-nothing')
        window.search_edit.setText('')
        pump(0.6)

        shot(MeetingDialog(window), '04-meeting-new')
        shot(MeetingDialog(window, meetings.get(mid)), '05-meeting-edit')

        window.show_link()
        panel = window.panel
        shot(panel, '06-phone-link-off', (900, 1000))
        panel.iface.setCurrentText('127.0.0.1')
        panel.port.setValue(0)
        panel.start_btn.click()
        pump(1.5)
        shot(panel, '07-phone-link-on', (900, 1000))
        panel.stop_btn.click()
        panel.close()

        window.show_transcript()
        dialog = window.transcript_dialog
        dialog.table.selectRow(2)
        shot(dialog, '08-transcript', (1050, 900))
        dialog.close()

        gen = GenerateDialog(root, mid, window, client_factory=lambda key: OpenAIClient(key, base_url=fake.url, timeout=20))
        gen.agree.setChecked(True)
        shot(gen, '09-generate')
        gen.generate_btn.click()
        pump(30, lambda: gen.draft_id is not None)
        assert gen.draft_id, gen.status.text()

        review = ReviewDialog(root, mid, window, actor=lambda: 'Alex Example', review=window.review(), draft_id=gen.draft_id)
        shot(review, '10-review-summary', (1100, 860))
        for name in ('topics', 'decisions', 'actions', 'questions', 'checks'):
            review.tabs.setCurrentIndex(list(SECTIONS).index(name) + 1)
            review.tables[name].setCurrentCell(2 if name == 'actions' else 0, 1)
            shot(review, f'11-review-{name}', (1100, 860))
        review.ask = lambda *a: True
        review.approve()
        shot(review, '12-review-approve-refused', (1100, 860))
        review.close()

        settings = SettingsDialog(root, window)
        from PySide6.QtWidgets import QTabWidget
        tabs = settings.findChild(QTabWidget)
        for i, name in enumerate(('ai', 'consent', 'engine')):
            tabs.setCurrentIndex(i)
            shot(settings, f'13-settings-{name}')
        boxes('14-delete-meeting-question', window.delete_meeting)
        boxes('15-no-minutes-yet', lambda: (window.meeting_list.setCurrentRow(window.meeting_list.count() - 1), window.show_minutes()))
        window.close()
    fake.close()
    print('screens saved to', OUT)


if __name__ == '__main__':
    main()
