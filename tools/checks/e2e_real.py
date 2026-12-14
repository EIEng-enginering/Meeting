"""Whole chain on this PC with the real speech engine and a stand-in AI. Usage: e2e_real.py PROJECT"""
import json
import os
import shutil
import struct
import sys
import threading
import time
import uuid
from pathlib import Path

PROJECT = Path(sys.argv[1])
sys.path[:0] = [str(PROJECT), str(PROJECT / 'tests')]
os.environ['OPENAI_API_KEY'] = ''

from PySide6.QtWidgets import QApplication

app = QApplication([])

import helpers
import fake_openai
from minutes import export
from minutes.ai.client import OpenAIClient
from minutes.ai.generate import Plan, generate
from minutes.ai.source import build_source
from minutes.link import audio_chunks as ac
from minutes.link.server import SessionStore
from minutes.link.transcript_review import EngineSettings, TranscriptReview
from minutes.meetings import Meetings
from minutes.minutes_store import MinutesStore

root = Path('D:/EIE_Minutes/e2e/data')
shutil.rmtree(root, ignore_errors=True)
(root / 'sessions').mkdir(parents=True)
shutil.copy('D:/EIE_Minutes/data/engine.json', root / 'engine.json')

meeting = Meetings(root).add('Weekly project meeting (test)', 'PROJECT')
Meetings(root).update(meeting['id'], details={'place': 'Site office', 'chair': 'Alex Example', 'attendees': 'Alex Example, Sam Example'})
mid = meeting['id']
store = SessionStore(root / 'sessions', mid)
sid = helpers.session(store)
raw = Path('D:/EIE_Minutes/e2e/speech.wav').read_bytes()
data = raw[raw.index(b'data') + 8:]
CHUNK = 16000 * 2 * 10
for seq, start in enumerate(range(0, len(data), CHUNK)):
    piece = data[start:start + CHUNK]
    wav = ac.wav_header(len(piece)) + piece
    meta = ac.parse_meta({'session_id': [sid], 'seq': [str(seq)], 'start_offset_ms': [str(seq * 10000)], 'duration_ms': [str(ac.duration_ms_of(len(piece)))],
                          'sha256': [__import__('hashlib').sha256(wav).hexdigest()]}, len(wav))
    ac.check_chunk(meta, wav)
    ac.add_chunk(store, meta, wav, str(uuid.uuid4()))
print('audio seconds', round(len(data) / 32000, 1))

session = type('S', (), {'case_id': mid, 'case_title': meeting['title'], 'actor': 'Alex Example'})()
review = TranscriptReview(lambda: session, root / 'sessions', root / 'engine.json')
t = time.time()
review.transcribe(sid)
text = review.export_text(sid)
print('transcribed in', round(time.time() - t, 1), 's')
print(text)



def responder(body):
    heard = 'move the concrete port to Monday' if 'concrete port' in body['input'] else 'move the concrete pour to Monday'
    return fake_openai.reply_text({
        'summary': 'The meeting covered the site schedule.',
        'topics': [{'title': 'Site schedule', 'summary': 'The concrete pour was discussed.'}],
        'decisions': [{'text': 'Move the concrete pour to Monday.', 'quote': heard, 'time': 'A1 00:00:05'}],
        'actions': [{'what': 'Send the revised drawings to the client.', 'who': 'Sam', 'due': 'Friday', 'quote': 'Sam will send the revised drawings to the client by Friday', 'time': 'A1 00:00:09'},
                    {'what': 'Order new hard hats.', 'who': 'Alex', 'due': '', 'quote': 'we need to order new hard hats', 'time': 'A1 00:00:13'}],
        'questions': [{'text': 'Crane hire is not settled.', 'quote': 'open question about the crane hire', 'time': 'A1 00:00:13'}],
        'checks': []})

from minutes.ai import keys
from minutes.app import make_window
from minutes.settings import Settings
from minutes.ui.generate_dialog import GenerateDialog
from minutes.ui.review_dialog import ReviewDialog, SECTIONS
from minutes.ui.settings_dialog import SettingsDialog

shots = Path('D:/EIE_Minutes/e2e/shots')
shots.mkdir(parents=True, exist_ok=True)


def pump(until=lambda: False, seconds=0.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        app.processEvents()
        time.sleep(0.02)


def shot(widget, name):
    from PySide6.QtCore import Qt
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.show()
    pump()
    widget.grab().save(str(shots / f'{name}.png'))


fake = fake_openai.FakeOpenAI(responder)
keys.get_key = lambda: (fake_openai.GOOD_KEY, 'test')
keys.describe = lambda: 'OpenAI key: a test key.'
Settings(root).save(model='text-model-new')
window = make_window(root)
shot(window, '1_main')

gen = GenerateDialog(root, mid, window, client_factory=lambda key: OpenAIClient(key, base_url=fake.url, timeout=20))
assert not gen.generate_btn.isEnabled(), 'must not send before the person agrees'
gen.agree.setChecked(True)
shot(gen, '2_generate')
gen.generate_btn.click()
pump(lambda: gen.draft_id is not None, 30)
assert gen.draft_id, gen.status.text()
print('requests to the stand-in AI:', len(fake.requests))

rev = ReviewDialog(root, mid, window, actor=lambda: 'Alex Example', review=review, draft_id=gen.draft_id)
rev.ask = lambda *a: True
rev.tabs.setCurrentIndex(list(SECTIONS).index('actions') + 1)
rev.tables['actions'].selectRow(0)
shot(rev, '3_review_actions')
for item in rev.content['actions']:
    print('action:', item['what'], '| owner', item['who'], '| due', item['due'], '| supported', item['supported'], '| flags', item['flags'])
print('decisions supported:', [d['supported'] for d in rev.content['decisions']], 'questions:', [d['supported'] for d in rev.content['questions']])
rev.export_to('pdf', shots / 'draft.pdf')
rev.tables['actions'].selectRow(1)
rev.delete_item()
rev.accept_all()
rev.approve()
print('after approve:', rev.status.text())
rev.export_to('pdf', shots / 'approved.pdf')
rev.export_to('docx', shots / 'approved.docx')
shot(SettingsDialog(root, window), '4_settings')

from PySide6.QtCore import QSize
from PySide6.QtPdf import QPdfDocument
for name in ('draft', 'approved'):
    doc = QPdfDocument()
    doc.load(str(shots / f'{name}.pdf'))
    print(name, 'pdf pages:', doc.pageCount())
    for n in range(doc.pageCount()):
        image = doc.render(n, QSize(827, 1170))
        from PySide6.QtGui import QImage, QPainter, QColor
        page = QImage(image.size(), QImage.Format.Format_RGB32)
        page.fill(QColor('white'))
        painter = QPainter(page)
        painter.drawImage(0, 0, image)
        painter.end()
        page.save(str(shots / f'{name}_p{n + 1}.png'))
from docx import Document
d = Document(str(shots / 'approved.docx'))
print('--- docx ---')
print('\n'.join(p.text for p in d.paragraphs if p.text.strip()))
for table in d.tables:
    for row in table.rows:
        print(' | '.join(c.text for c in row.cells))
leaks = [str(f.relative_to(root)) for f in root.rglob('*') if f.is_file() and any(w in f.read_bytes() for w in (b'concrete', b'Weekly project', b'Sam Example'))]
print('files with readable meeting words on disk:', leaks or 'none')
window.close()
fake.close()
print('DONE')
