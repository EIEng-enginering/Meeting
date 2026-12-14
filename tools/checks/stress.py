"""Hard cases for the PC program, with invented data in temporary folders. Prints PASS or FAIL per check, then a summary.

    python tools/checks/stress.py [OUTPUT_FOLDER_FOR_SAMPLE_EXPORTS]

Nothing is sent anywhere. The "AI" is a stand-in and the phone link listens only on this PC.
"""
import json
import os
import socket
import ssl
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'                # nothing appears on the desktop
os.environ['QT_QPA_FONTDIR'] = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT), str(PROJECT / 'tests')]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix='eie-stress-out-'))
OUT.mkdir(parents=True, exist_ok=True)

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

app = QApplication([])

import helpers
from minutes import export, vault
from minutes.ai.generate import Plan
from minutes.ai.source import build_source
from minutes.ai.verify import QuoteIndex, check_items
from minutes.ai import redact
from minutes.app import make_window
from minutes.link import audio_chunks as ac, certs, transcript_store as ts
from minutes.link.server import SessionStore, WorkshopLink
from minutes.meetings import Meetings
from minutes.minutes_store import MinutesStore
from minutes.settings import Settings
from minutes.ui.review_dialog import ReviewDialog, SECTIONS

results = []


def check(name, condition, detail=''):
    results.append((name, bool(condition), str(detail)))
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail else ''), flush=True)


def section(name, work):
    print(f'\n== {name}', flush=True)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            work(Path(tmp))
    except Exception:
        check(f'{name}: ran to the end', False, traceback.format_exc(limit=4).replace('\n', ' | '))


def timed(call):
    start = time.perf_counter()
    value = call()
    return value, time.perf_counter() - start


def item(**fields):
    return {'id': uuid.uuid4().hex, 'accepted': False, 'origin': 'ai', 'edited': False, 'supported': True, 'source': None, 'time': '', 'quote': '', 'flags': [], **fields}


def draft_with(root, meeting_id, content):
    store = MinutesStore(root, meeting_id)
    return store.add_draft({'id': uuid.uuid4().hex, 'created_utc': '2026-12-13T00:00:00+00:00', 'model': '', 'transcript_version': '', 'usage': {},
                            'parts': 0, 'requests': 0, 'words_replaced': 0, 'warnings': [], 'content': content})


def empty_content(**extra):
    return {'summary': '', 'topics': [], 'decisions': [], 'actions': [], 'questions': [], 'checks': [], **extra}


# ---------------------------------------------------------------------------------------------------------------- meetings
def meetings_and_search(root):
    meetings = Meetings(root)
    odd = 'Whānau hui – 会議 – naïve café 🎉 <b>bold</b> "quotes" \\ / : * ?'
    m = meetings.add(odd, 'TEAM')
    check('unusual characters in a name are kept exactly', meetings.get(m['id'])['title'] == odd)
    check('a blank name gets a plain one', meetings.add('   ', 'TEAM')['title'] == 'Meeting')
    check('a very long name is cut to 120', len(meetings.add('x' * 500)['title']) == 120)
    check('an unknown type becomes Other', meetings.add('t', 'HAZOP')['type'] == 'OTHER')
    meetings.update(m['id'], details={'attendees': 'Zoë Example', 'agenda': 'a\nb'})
    check('search finds a detail with accents', [x['id'] for x in meetings.search('zoë')] == [m['id']])
    check('search needs every word', meetings.search('zoë zebra') == [])
    for n in range(150):
        meetings.add(f'Routine meeting {n}', 'TEAM')
    ids = [x['id'] for x in meetings.all()][-40:]
    for i, mid in enumerate(ids):
        helpers.add_note(root, mid, f'budget item number {i} discussed at length', 1000)
    window = make_window(root)
    _, seconds = timed(lambda: (window.search_edit.setText('budget item 39'), window.fill_meetings()))
    check('search across 150 meetings answers within 2 s', seconds < 2, f'{seconds:.2f} s')
    _, seconds = timed(lambda: (window.search_edit.setText('budget item 38'), window.fill_meetings()))
    check('a second search answers within 0.5 s', seconds < 0.5, f'{seconds:.2f} s')
    window.search_edit.setText('no-such-words-anywhere')
    window.fill_meetings()
    check('when nothing is found, no hidden meeting can be deleted or changed', window.meeting_list.count() == 0 and not window.delete_btn.isEnabled()
          and not window.link_btn.isEnabled(), f'delete enabled={window.delete_btn.isEnabled()}')
    window.search_edit.setText('')
    window.fill_meetings()
    check('clearing the search brings the list back', window.meeting_list.count() == 154, window.meeting_list.count())
    window.name_edit.setText('Alex Example')
    window.name_edit.editingFinished.emit()
    window.close()
    again = make_window(root)
    check('the person\'s name is remembered after restarting', again.name_edit.text() == 'Alex Example', again.name_edit.text())
    again.close()


# ---------------------------------------------------------------------------------------------------------------- long meeting
def long_meeting(root):
    meetings = Meetings(root)
    mid = meetings.add('Three hour board meeting', 'BOARD')['id']
    store = SessionStore(root / 'sessions', mid)
    sid = helpers.session(store)
    raw = ac.wav_header(32000 * 30) + bytes(32000 * 30)
    import hashlib
    digest = hashlib.sha256(raw).hexdigest()
    chunks = 360                                                         # 3 hours in 30 s pieces
    start = time.perf_counter()
    for seq in range(chunks):
        ac.add_chunk(store, {'schema': 'eie.wlink.audio/1', 'session_id': sid, 'seq': seq, 'start_offset_ms': seq * 30000, 'duration_ms': 30000,
                             'codec': 'audio/wav', 'sha256': digest, 'bytes': len(raw)}, raw, str(uuid.uuid4()))
    per_piece = (time.perf_counter() - start) / chunks
    check('each arriving 30 s piece is stored within 0.5 s, even the 360th', per_piece < 0.5, f'average {per_piece * 1000:.0f} ms')
    from minutes.link.transcribe import Segment, Transcript
    lines = [Segment(i * 4000, i * 4000 + 3800, f'Line {i}: we talked about the programme, the budget and item number {i} in some detail.') for i in range(2700)]
    ts.save_run(store, sid, {'first_seq': 0, 'last_seq': chunks - 1, 'start_offset_ms': 0, 'end_offset_ms': chunks * 30000},
                Transcript(tuple(lines), chunks * 30000, 0.1, {'engine': 'fake'}), 'tester')
    _, seconds = timed(lambda: ts.timeline(store, sid))
    check('the transcript of a 3 hour meeting loads within 1 s', seconds < 1, f'{seconds:.2f} s')
    window = make_window(root)
    window.live_enabled = False
    _, seconds = timed(window.show_transcript)
    check('the transcript window opens within 5 s', seconds < 5, f'{seconds:.2f} s, {window.transcript_dialog.table.rowCount()} rows')
    dialog = window.transcript_dialog
    dialog.seen_version = None
    _, seconds = timed(dialog.follow)
    check('refreshing it while words arrive takes under 1 s', seconds < 1, f'{seconds:.2f} s')
    dialog.close()
    source, seconds = timed(lambda: build_source(root, mid))
    plan, seconds2 = timed(lambda: Plan(meetings.get(mid), source, 'budget = money', 30000))
    check('preparing what would be sent takes under 2 s', seconds + seconds2 < 2, f'{seconds + seconds2:.2f} s, {plan.requests} requests, about {plan.tokens:,} tokens')
    check('nothing of a long meeting is left out of what is sent', all(f'item number {i} ' in '\n'.join(plan.inputs) for i in (0, 1349, 2699)))
    index = QuoteIndex(source)
    items = [{'text': 'x', 'quote': f'item number {i} in some detail', 'time': ''} for i in range(0, 2700, 27)]
    checked, seconds = timed(lambda: check_items(items, index, ''))
    check('checking 100 quotes against 3 hours takes under 3 s', seconds < 3 and all(c['supported'] for c in checked), f'{seconds:.2f} s')
    window.close()


# ---------------------------------------------------------------------------------------------------------------- editing minutes
def editing(root):
    mid = Meetings(root).add('Editing', 'TEAM')['id']
    content = empty_content(actions=[item(what='Send drawings', who='Sam', due='Friday'), item(what='Book crane', who='Jo', due='Monday')],
                            decisions=[item(text='Pour on Monday')], topics=[{'id': 't1', 'title': 'Schedule', 'summary': 'Talked'}])
    draft = draft_with(root, mid, content)
    review = ReviewDialog(root, mid, actor=lambda: 'Alex', draft_id=draft)
    review.ask = lambda *a: True
    review.show()
    actions = review.tables['actions']
    review.tabs.setCurrentIndex(list(SECTIONS).index('actions') + 1)

    def type_in_box(row, column, text):
        actions.setCurrentCell(row, column)
        app.processEvents()
        review.cell_text.setFocus()
        review.cell_text.selectAll()
        QTest.keyClicks(review.cell_text, text)
        app.processEvents()

    type_in_box(1, 2, 'Priya')
    row = review.content['actions'][1]
    check('typing an owner in the big box gives exactly what was typed', row['who'] == 'Priya', f"owner={row['who']!r} action={row['what']!r}")
    check('typing an owner does not change the action wording', row['what'] == 'Book crane', repr(row['what']))
    check('the other row is untouched', review.content['actions'][0] == content['actions'][0] or review.content['actions'][0]['what'] == 'Send drawings')
    type_in_box(0, 1, 'Send the final drawings')
    check('typing the action in the big box gives exactly what was typed', review.content['actions'][0]['what'] == 'Send the final drawings', repr(review.content['actions'][0]['what']))
    actions.item(0, 3).setText('31 March')
    app.processEvents()
    review.save()
    check('a change typed straight into the table is saved', MinutesStore(root, mid).work(draft)['content']['actions'][0]['due'] == '31 March')
    review.summary.setPlainText('New summary')
    review.done(0)
    check('a summary typed just before closing is not lost', MinutesStore(root, mid).work(draft)['content']['summary'] == 'New summary')

    big = empty_content(actions=[item(what=f'Action {i} ' + 'with quite a lot of words ' * 4, who='Sam', due='Friday') for i in range(150)])
    draft = draft_with(root, mid, big)
    review, seconds = timed(lambda: ReviewDialog(root, mid, actor=lambda: 'Alex', draft_id=draft))
    check('150 actions open within 3 s', seconds < 3, f'{seconds:.2f} s')
    review.show()
    review.tabs.setCurrentIndex(list(SECTIONS).index('actions') + 1)
    review.tables['actions'].setCurrentCell(5, 1)
    app.processEvents()
    review.cell_text.setFocus()
    _, seconds = timed(lambda: (QTest.keyClicks(review.cell_text, 'typing speed'), app.processEvents()))
    check('typing in a long list keeps up (12 letters under 0.6 s)', seconds < 0.6, f'{seconds:.2f} s')
    review.done(0)


# ---------------------------------------------------------------------------------------------------------------- export
def exporting(root):
    from docx import Document
    from PySide6.QtPdf import QPdfDocument
    meetings = Meetings(root)
    mid = meetings.add('Export <script> & "quotes" meeting', 'CLIENT')['id']
    meetings.update(mid, details={'attendees': 'Alex Example\nSam Example\nJordan Example', 'apologies': 'Robin Example\n\n', 'agenda': 'One\nTwo',
                                  'place': 'Room <3> & annex', 'date': '11 December 2026'})
    nasty = 'Costs <img src="file:///C:/Windows/win.ini"> & "quotes" {{summary}} \x00\x07 end'
    content = empty_content(summary=nasty + '\nSecond line.', topics=[{'title': 'Long ' * 30, 'summary': 'w' * 600}],
                            decisions=[item(text=f'Decision {i}: ' + nasty, accepted=True) for i in range(5)],
                            actions=[item(what=f'Action number {i} ' + 'and more words ' * 8, who='Sam', due='Friday', accepted=True) for i in range(80)],
                            questions=[item(text='Open one?', accepted=True)])
    model = export.document_model(meetings.get(mid), content, {'by': 'Alex', 'utc': '2026-12-13T00:00:00'})
    check('names typed one per line are listed with commas', model['fields']['attendees'] == 'Alex Example, Sam Example, Jordan Example', model['fields']['attendees'])
    folder = export.templates_folder(root)
    _, seconds = timed(lambda: (export.to_docx(model, folder / export.DOCX_TEMPLATE, OUT / 'long.docx'), export.to_pdf(model, folder / export.HTML_TEMPLATE, OUT / 'long.pdf')))
    check('a long set of minutes exports within 5 s', seconds < 5, f'{seconds:.2f} s')
    document = Document(str(OUT / 'long.docx'))
    text = '\n'.join(p.text for p in document.paragraphs) + '\n' + '\n'.join(c.text for t in document.tables for r in t.rows for c in r.cells)
    check('Word keeps odd characters as text, and no placeholder is filled twice', '<img src=' in text and '{{summary}}' in text)
    check('Word has every one of the 80 actions', all(f'Action number {i} ' in text for i in (0, 40, 79)))
    pdf = QPdfDocument()
    pdf.load(str(OUT / 'long.pdf'))
    words = ''.join(pdf.getAllText(p).text() for p in range(pdf.pageCount())).replace('\r', ' ').replace('\n', ' ')
    check('PDF has several pages and every action', pdf.pageCount() >= 3 and all(f'Action number {i} ' in words for i in range(80)),
          f'{pdf.pageCount()} pages, missing {[i for i in range(80) if f"Action number {i} " not in words][:6]}')
    check('PDF shows odd characters as text and reads no other file', '<img src=' in words and 'for 16-bit app support' not in words)
    (folder / export.DOCX_TEMPLATE).write_bytes(b'not a word file')
    try:
        export.to_docx(model, folder / export.DOCX_TEMPLATE, OUT / 'broken.docx')
        check('a damaged template gives a plain message', False, 'no error')
    except export.ExportError as exc:
        check('a damaged template gives a plain message', 'template' in str(exc))
    (folder / export.HTML_TEMPLATE).write_text('<p>{{title}} {{nonsense}}</p>', encoding='utf-8')
    export.to_pdf(model, folder / export.HTML_TEMPLATE, OUT / 'custom.pdf')
    check('a customer template with an unknown word still exports', (OUT / 'custom.pdf').stat().st_size > 1000)
    export.reset_templates(root)
    locked = OUT / 'locked.docx'
    export.to_docx(model, folder / export.DOCX_TEMPLATE, locked)
    with open(locked, 'r+b') as handle:
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1000)
        try:
            export.to_docx(model, folder / export.DOCX_TEMPLATE, locked)
            check('saving over a file that is open elsewhere is handled', True, 'saved')
        except export.ExportError as exc:
            check('saving over a file that is open elsewhere is handled', True, str(exc))
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1000)


# ---------------------------------------------------------------------------------------------------------------- data safety
def data_safety(root):
    mid = Meetings(root).add('Keep me', 'TEAM')['id']
    helpers.add_note(root, mid, 'secret words about the tender', 1000)
    Settings(root).save(replacements='Acme = Client A')
    key = vault.for_folder(root / 'sessions').recovery_key()
    check('the recovery key is readable in groups', len(key) > 50 and '-' in key)
    on_disk = b''.join(f.read_bytes() for f in root.rglob('*') if f.is_file())
    check('no meeting words can be read on disk', b'secret words' not in on_disk and b'Keep me' not in on_disk and b'Acme' not in on_disk)
    key_file = root / 'sessions' / 'data.key'
    saved = key_file.read_bytes()
    key_file.unlink()
    vault._cache.clear()
    try:
        make_window(root)
        check('a missing key stops the program with a message, not a new key', False, 'it started')
    except vault.VaultError as exc:
        check('a missing key stops the program with a message, not a new key', not key_file.exists(), str(exc)[:80])
    vault.restore_key(root / 'sessions', key)
    check('the recovery key opens the meetings again', Meetings(root).get(mid)['title'] == 'Keep me')
    try:
        vault.restore_key(root / 'sessions', key[:-1] + ('A' if key[-1] != 'A' else 'B'))
        check('a mistyped recovery key is refused', False)
    except vault.VaultError:
        check('a mistyped recovery key is refused', True)
    (root / 'settings.dat').write_bytes(b'garbage')
    check('a damaged settings file falls back to the standard settings', Settings(root).load()['part_tokens'] == 30000)
    Meetings(root).delete(mid)
    left = [f.name for f in (root / 'sessions').iterdir() if mid in f.name]
    check('deleting a meeting removes all its files', not left, left)


# ---------------------------------------------------------------------------------------------------------------- redaction and quotes
def words_and_quotes(root):
    pairs = redact.parse('Acme Mining = Client A\nAcme = Company\nSam\nC++ (beta) = Tool')
    text = redact.apply('ACME  mining and acme met Sam; Samantha stayed. C++ (beta) works.', pairs)
    check('replacements take the longest match, ignore case and whole words only', text == 'Client A and Company met Name1; Samantha stayed. Tool works.', text)
    check('replacements can be put back', redact.restore(text, pairs).lower() == 'acme mining and acme met sam; samantha stayed. c++ (beta) works.', redact.restore(text, pairs))
    source = {'sessions': [{'kind': 'audio', 'label': 'A1', 'session_id': 's', 'lines': [{'ms': 0, 'text': "We can't move the pour, it's fixed."},
                                                                                       {'ms': 5000, 'text': 'Budget is $1,250,000 by 3.5 weeks.'}]}]}
    index = QuoteIndex(source)
    check('a quote with apostrophes and figures is found', bool(index.find("we can't move the pour it's fixed")) and bool(index.find('budget is $1,250,000 by 3.5 weeks')))
    check('a quote with a changed figure is not accepted', index.find('budget is $1,520,000 by 3.5 weeks') is None)
    check('a quote with a dropped "not" is not accepted', index.find('we can move the pour it is fixed') is None)


# ---------------------------------------------------------------------------------------------------------------- phone link abuse
def link_abuse(root):
    mid = str(uuid.uuid4())
    cert, key, pin = certs.generate(root / 'tls')
    link = WorkshopLink(mid, root / 'sessions', 'Abuse test')
    host, port = link.start('127.0.0.1', 0, cert, key, synthetic_only=True)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE

    def send(raw: bytes, timeout=12) -> bytes:
        try:
            with socket.create_connection((host, port), timeout=timeout) as plain, context.wrap_socket(plain) as tls:
                tls.sendall(raw)
                out = b''
                while chunk := tls.recv(4096):
                    out += chunk
                    if len(out) > 20000:
                        break
                return out
        except OSError as exc:
            return f'closed: {type(exc).__name__}'.encode()

    def request(method, path, body=b'', headers=()):
        head = f'{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n' + ''.join(f'{h}\r\n' for h in headers)
        return send(head.encode() + f'Content-Length: {len(body)}\r\n\r\n'.encode() + body)

    def refused(reply):
        return reply.startswith((b'closed', b'<!DOCTYPE HTML>')) or reply.split(b' ', 2)[1][:1] in (b'4', b'5')

    attacks = {
        'unknown address': request('GET', '/../../data.key'),
        'notes without a token': request('POST', '/note', b'{}', ['Content-Type: application/json']),
        'a made-up token': request('POST', '/note', b'{}', ['Content-Type: application/json', 'Authorization: Bearer ' + 'A' * 43]),
        'pairing with a wrong code': request('POST', '/pair', json.dumps({'schema': 'eie.wlink.pair_request/1', 'case_id': mid, 'pair_token': 'x' * 43, 'device_name': 'x'}).encode(), ['Content-Type: application/json']),
        'broken JSON': request('POST', '/pair', b'{"a":', ['Content-Type: application/json']),
        'deeply nested JSON': request('POST', '/pair', b'[' * 8000 + b']' * 8000, ['Content-Type: application/json']),
        'an oversize message': request('POST', '/pair', b'x' * 200000, ['Content-Type: application/json']),
        'a lying length': send(b'POST /pair HTTP/1.1\r\nHost: x\r\nContent-Length: 999999999\r\n\r\n'),
        'a negative length': send(b'POST /pair HTTP/1.1\r\nHost: x\r\nContent-Length: -5\r\n\r\n'),
        'rubbish instead of HTTP': send(b'\x00\x01\x02 nonsense\r\n\r\n'),
        'a huge header': request('GET', '/health', headers=['X-Big: ' + 'a' * 100000]),
    }
    for name, reply in attacks.items():
        check(f'the link refuses {name}', refused(reply), reply[:60])
    check('the link still answers afterwards', b' 200 ' in request('GET', '/health')[:20])
    with socket.create_connection((host, port), timeout=15) as idle:
        _, seconds = timed(lambda: request('GET', '/health'))
        check('a silent connection does not delay others', seconds < 2, f'{seconds:.2f} s')
    for n in range(40):
        request('POST', '/pair', json.dumps({'schema': 'eie.wlink.pair_request/1', 'case_id': mid, 'pair_token': 'x' * 43, 'device_name': 'x'}).encode(), ['Content-Type: application/json'])
    reply = request('POST', '/pair', json.dumps({'schema': 'eie.wlink.pair_request/1', 'case_id': mid, 'pair_token': 'x' * 43, 'device_name': 'x'}).encode(), ['Content-Type: application/json'])
    check('repeated wrong pairing is slowed down', b' 429 ' in reply[:20], reply[:40])
    link.stop()
    check('after Stop nothing answers', request('GET', '/health').startswith(b'closed'))


for name, work in (('meetings and search', meetings_and_search), ('a three hour meeting', long_meeting), ('editing minutes', editing),
                   ('export', exporting), ('data safety', data_safety), ('names and quotes', words_and_quotes), ('phone link abuse', link_abuse)):
    section(name, work)

failed = [r for r in results if not r[1]]
print(f'\n{len(results) - len(failed)} passed, {len(failed)} failed')
(OUT / 'stress-results.json').write_text(json.dumps(results, indent=1), encoding='utf-8')
sys.exit(1 if failed else 0)
