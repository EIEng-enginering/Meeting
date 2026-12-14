"""The whole program in one run: a stand-in phone over the real secure link, the real speech engine, the real voice model, the program's own
buttons, a stand-in AI, and Word and PDF export. The meeting is invented and spoken by computer voices; the data is in a throwaway folder.

    D:\\EIE_Minutes\\venv\\Scripts\\python.exe -B tools\\checks\\full_check.py [light|dark]

Needs the speech engine and voice model set up, and the invented meetings made by speaker_trial.py. Takes about five minutes.
"""
import faulthandler, hashlib, io, json, os, shutil, sys, time, traceback, uuid, wave
faulthandler.dump_traceback_later(900, repeat=False, exit=True)      # a message box nobody can see must not hang the run
from pathlib import Path
PROJECT, ROOT = Path(__file__).resolve().parents[2], Path(r'D:\EIE_Minutes\build\full_check')
SCHEME = sys.argv[1] if len(sys.argv) > 1 else 'light'
sys.path[:0] = [str(PROJECT), str(PROJECT / 'tests')]
os.environ['OPENAI_API_KEY'] = ''
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog, QDialog
app = QApplication([])
app.styleHints().setColorScheme(Qt.ColorScheme.Dark if SCHEME == 'dark' else Qt.ColorScheme.Light)
import fake_openai, test_end_to_end as e2e
from minutes import app as main_app
from minutes.ai import keys
from minutes.ai.client import OpenAIClient
from minutes.link import audio_chunks as ac, transcript_store as ts, typed_notes
from minutes.link.server import SessionStore
from minutes.meetings import Meetings
from minutes.minutes_store import MinutesStore
from minutes.ui import speakers_dialog as sd, generate_dialog as gd, review_dialog as rd, meeting_dialog as md

shutil.rmtree(ROOT, ignore_errors=True)
data, out = ROOT / 'data', ROOT / 'out'
(data / 'engine' / 'speaker').mkdir(parents=True); out.mkdir(parents=True)
shutil.copy(r'D:\EIE_Minutes\data\engine.json', data / 'engine.json')
model = 'wespeaker_en_voxceleb_resnet34_LM.onnx'
shutil.copy(Path(r'D:\EIE_Minutes\data\engine\speaker') / model, data / 'engine' / 'speaker' / model)

passed, failed = [], []
def check(name, condition, extra=''):
    (passed if condition else failed).append(name)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{extra}]' if extra else ''), flush=True)

def pump(until=lambda: False, seconds=0.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.03)
    return bool(until())

def shot(widget, name):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen); widget.show(); pump(); widget.grab().save(str(out / f'{name}-{SCHEME}.png'))

told, save_to = [], {}
from minutes.ui import common
common.ask = lambda *a, **k: True
common.tell = lambda parent, title, text, **k: told.append((title, text))
main_app.ask, main_app.tell = common.ask, common.tell
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (save_to['path'], ''))

window = main_app.make_window(data)
window.resize(1100, 720); window.show(); pump()

# ---------------- 1 meetings
def fill(dialog, title, attendees):
    dialog.values = lambda: {'title': title, 'kind': 'PROJECT', 'details': {'place': 'Site office', 'chair': 'Sam Fuller', 'attendees': attendees}}
    return 1
md.MeetingDialog.exec = lambda self: fill(self, 'Weekly project meeting', 'Sam Fuller, Priya Nair, Tom Baker')
window.new_btn.click(); pump()
check('new meeting from the button', window.session is not None and window.session.case_title == 'Weekly project meeting')
md.MeetingDialog.exec = lambda self: fill(self, 'Weekly project meeting (edited)', 'Sam Fuller, Priya Nair, Tom Baker')
window.edit_btn.click(); pump()
check('edit meeting details', window.session.case_title.endswith('(edited)'))
mid = window.session.case_id
store = SessionStore(data / 'sessions', mid)

# ---------------- 2 phone link
window.link_btn.click(); pump()
panel = window.panel
panel.iface.setCurrentText('127.0.0.1'); panel.port.setValue(0); panel.start(); pump()
check('phone link starts and shows a QR code', window.link.link is not None and window.link.link.active and bool(panel.qr_payload))
phone = e2e.StandInPhone(panel.qr_payload)
check('phone pairs with the QR details', phone.pair() == 200)
second = e2e.StandInPhone(panel.qr_payload)
check('the same QR code cannot be used twice', second.pair() != 200)
status, sid_early = phone.new_recording()
check('sound refused until audio is allowed on the PC', status != 201, status)
panel.audio.click(); pump()
check('allow audio from phones', panel.audio.isChecked())

# typed notes from the phone
note_sid = str(uuid.uuid4())
status, reply = phone.call('POST', '/session', {'schema': 'eie.wlink.session_request/1', 'session_id': note_sid, 'case_id': mid, 'workshop_type': 'PROJECT', 'capture_source': 'TYPED_NOTE',
                                                'consent': {'announced_utc': '2026-12-14T00:00:00Z', 'announced_by': 'Sam Fuller', 'text_version': 'notes-v1', 'participants_informed': True, 'audio_allowed': False}})
note = {'schema': 'eie.wlink.note/1', 'note_id': str(uuid.uuid4()), 'session_id': note_sid, 'offset_ms': 1000, 'text': 'Crane quote still to come.', 'marks': ['NONE']}
s1, _ = phone.call('POST', '/note', note); s2, _ = phone.call('POST', '/note', note)
check('typed note arrives, and sending it twice keeps one', status == 201 and s1 == 201 and s2 == 200 and len(typed_notes.list_notes(store, note_sid)) == 1, (status, s1, s2))

# ---------------- 3 recording: sound arrives piece by piece while the meeting "runs"
with wave.open(r'D:\EIE_Minutes\trial\speakers\work\three_room.wav', 'rb') as f:
    pcm = f.readframes(f.getnframes())
status, sid = phone.new_recording()
check('phone starts an audio recording', status == 201)
step = 10000 * 32
pieces = [pcm[i:i + step] for i in range(0, len(pcm), step)]
def post(seq, offset, raw_pcm, damage=False):
    raw = ac.wav_header(len(raw_pcm)) + raw_pcm
    digest = hashlib.sha256(raw).hexdigest()
    if damage:
        raw = raw[:-2] + b'\x01\x02'
    return phone.call('POST', f'/audio?session_id={sid}&seq={seq}&start_offset_ms={offset}&duration_ms={ac.duration_ms_of(len(raw_pcm))}&sha256={digest}', raw, 'audio/wav')[0]
started, offset, sent, first_words = time.time(), 0, [], None
for seq, piece in enumerate(pieces):
    if seq == len(pieces) - 2:                      # a phone call interrupts: the phone reports the missing 15 seconds
        g, _ = phone.call('POST', '/audio/gap', {'schema': 'eie.wlink.audio_gap/1', 'session_id': sid, 'start_offset_ms': offset, 'end_offset_ms': offset + 15000, 'reason': 'INTERRUPTED_BY_CALL'})
        check('a declared interruption is accepted', g == 201, g)
        offset += 15000
    sent.append(post(seq, offset, piece))
    if seq == len(pieces) // 2:
        window.transcript_btn.click()
    offset += len(piece) // 32
    pump(seconds=1.5)
    if first_words is None and any(i['kind'] == 'SEGMENT' for i in ts.timeline(store, sid)):
        first_words = time.time() - started
check('all sound pieces accepted', all(s == 201 for s in sent), f'{len(sent)} pieces; answers {sent}; last piece {len(pieces[-1])} bytes')
check('a repeated piece is not stored twice', post(0, 0, pieces[0]) == 200)
check('a damaged piece is refused', post(len(pieces) + 5, offset + 1000, pieces[0], damage=True) >= 400)
ok = pump(lambda: not [i for i in ts.timeline(store, sid) if i['kind'] == 'UNTRANSCRIBED'], 420)
items = ts.timeline(store, sid)
segs = [i for i in items if i['kind'] == 'SEGMENT']
check('words appear by themselves while recording (real speech engine)', ok and len(segs) > 30, f'first words after {first_words and round(first_words)} s, {len(segs)} lines')
check('the interruption is shown, not filled in', any(i['kind'] == 'GAP' and i['gap_kind'] != 'BEFORE_START' for i in items))
heard = ' '.join(i['text'].lower() for i in segs)
check('the words are the ones spoken', all(w in heard for w in ('concrete', 'drawings', 'budget', 'access road')), heard[:600])

# ---------------- 4 transcript window
dlg = window.transcript_dialog
pump(lambda: dlg.naming_thread is None and all(i['who_tried'] for i in ts.timeline(store, sid) if i['kind'] == 'SEGMENT' and i['text'].strip()), 120)
def voices():
    return sorted({i['who'] for i in ts.timeline(store, sid) if i['kind'] == 'SEGMENT' and i['who']})
check('speakers are numbered by themselves, with nothing pressed', voices() == ['Speaker 1', 'Speaker 2', 'Speaker 3'], (voices(), dlg.who_text.text()))
shot(dlg, 'numbered')
dlg.resize(1150, 760)
check('transcript window opens with the lines', dlg is not None and dlg.table.rowCount() >= len(segs))
dlg.transcribe_btn.click()
ok = pump(lambda: dlg.thread is None and dlg.naming_thread is None, 600)
segs = [i for i in ts.timeline(store, sid) if i['kind'] == 'SEGMENT']
check('careful second pass runs from its button', ok and len(segs) > 30, dlg.message.text() if hasattr(dlg, 'message') else '')

# who is speaking
seen = {}
def run_speakers(self):
    seen['offered'] = [(w.currentText(), b.currentData() is not None) for w, b in self.rows()]
    seen['problem'] = self.problem_text.text() if not self.ok_btn.isEnabled() else ''
    shot(self, 'speakers')
    self.accept()
    return self.result()
sd.SpeakersDialog.exec = run_speakers
dlg.speakers_btn.click()
ok = pump(lambda: dlg.thread is None and dlg.naming_thread is None, 200)
segs = [i for i in ts.timeline(store, sid) if i['kind'] == 'SEGMENT']
named = [i for i in segs if i['who']]
check('introductions are offered as names for all three voices', [n for n, has in seen['offered'] if has] == ['Sam Fuller', 'Priya Nair', 'Tom Baker'] and len(seen['offered']) == 3 and not seen['problem'], seen)
check('Name the speakers runs and reports (real voice model)', ok and bool(named), f'{len(named)} of {len(segs)}; {dlg.who_text.text()}')
# score against who really spoke
saved_argv = sys.argv; sys.argv = ['x', r'D:\EIE_Minutes\trial\speakers', r'D:\EIE_Minutes\data\engine']
sys.path.insert(0, str(PROJECT / 'tools' / 'checks'))
import speaker_trial as trial
from minutes.link import speakers
trial.say = lambda jobs: None; trial.write_wav = lambda p, s: None
_, _, truth = trial.build_meeting('three_room', ['Sam', 'Priya', 'Tom'], True, 45, 2)
sys.argv = saved_argv
def score(label):
    from collections import Counter
    c = Counter()
    for i in ts.timeline(store, sid):
        if i['kind'] != 'SEGMENT': continue
        a, b = i['start_ms'] / 1000, max(i['end_ms'], i['start_ms'] + 600) / 1000
        if a >= 160: a, b = a - 15, b - 15                       # after the invented 15 s interruption
        overlap = Counter()
        for s, e, n, _ in truth: overlap[n] += max(0, min(b, e) - max(a, s))
        real = overlap.most_common(1)[0][0]
        c['blank' if not i['who'] else 'right' if i['who'].split()[0] == real else 'wrong'] += 1
    print(f'   SCORE {label}: ' + ', '.join(f'{k} {c[k]}' for k in ('right', 'wrong', 'blank')))
    return c
result = score('per line')
check('names are right far more often than wrong', result['wrong'] <= 0.05 * sum(result.values()), dict(result))
check('no numbered speaker is left once all three are named', not [i['who'] for i in ts.timeline(store, sid) if i.get('who', '').startswith('Speaker ')], voices())
check('only the lines shown to the person count as their choice', sum(i.get('who_by') == 'person' for i in ts.timeline(store, sid)) == 3)
check('each introduction carries the right name', all(i['who'].split()[0] in i['text'] for i in segs if 'my name is' in i['text'].lower()))
shot(dlg, 'transcript')

# correct a line, undo, change a speaker
row = next(r for r in range(dlg.table.rowCount()) if 'concrete' in dlg.table.item(r, 2).text().lower())
dlg.table.selectRow(row); pump()
original = dlg.table.item(row, 2).text()
dlg.corrected.setPlainText(original + ' Checked by Sam.'); pump()
dlg.save_btn.click(); pump()
check('correct a line', dlg.table.item(row, 2).text().endswith('Checked by Sam.') and '(corrected)' in dlg.table.item(row, 1).text())
dlg.table.selectRow(row); dlg.revert_btn.click(); pump()
check("go back to the engine's wording", dlg.table.item(row, 2).text() == original)
dlg.table.selectRow(row); dlg.corrected.setPlainText(original + ' Checked by Sam.'); pump(); dlg.save_btn.click(); pump()
dlg.table.selectRow(row)
index = dlg.line_who.findText('Priya Nair'); dlg.line_who.setCurrentIndex(index); dlg.line_named(); pump()
check('change who one line is by', dlg.table.item(row, 1).text().startswith('Priya Nair'), dlg.table.item(row, 1).text())
dlg.table.selectRow(row); dlg.line_who.setCurrentIndex(0); dlg.line_named(); pump(lambda: dlg.thread is None and dlg.naming_thread is None, 60)
check('hand the line back to the program', dlg.table.item(row, 1).text().split()[0] in ('Sam', 'Priya', 'Tom'), dlg.table.item(row, 1).text())

# playback, silent
from minutes.ui.player import QtPlayer
player = QtPlayer(); player.output.setVolume(0.0); dlg.player = player
dlg.table.selectRow(row); dlg.play_btn.click()
pump(seconds=3)
check('Play from here plays the recording', player.player.error().name == 'NoError' and player.player.position() > 0, player.player.playbackState().name)
dlg.stop_btn.click(); pump()
check('Stop playing', player.player.playbackState().name == 'StoppedState')

# saving as text, three ways
save_to['path'] = str(out / 'session.txt'); dlg.export_btn.click(); pump()
save_to['path'] = str(out / 'all.txt'); dlg.export_all_btn.click(); pump()
dlg.close(); pump()
save_to['path'] = str(out / 'main.txt'); window.download_btn.click(); pump()
texts = {n: (out / n).read_text(encoding='utf-8') if (out / n).exists() else '' for n in ('session.txt', 'all.txt', 'main.txt')}
check('save this recording as text', 'Sam Fuller:' in texts['session.txt'] and 'Checked by Sam.' in texts['session.txt'])
check('download the whole transcript (both buttons)', all('Priya Nair:' in texts[n] and 'NO AUDIO' in texts[n] and ts.NAMES_NOTE in texts[n] for n in ('all.txt', 'main.txt')))

# search
window.search_edit.setText('access road'); pump(seconds=1.5)
found = window.meeting_list.count() if hasattr(window, 'meeting_list') else None
check('search finds words that were said', window.session is not None and window.session.case_id == mid, found)
window.search_edit.setText(''); pump(seconds=1)

# ---------------- 5 minutes with the stand-in AI
def responder(body):
    text = body['input']
    line = next(l for l in text.splitlines() if 'access road' in l.lower())
    quote = line.split(': ', 1)[-1][:60].rsplit(' ', 1)[0]
    return fake_openai.reply_text({'summary': 'Progress on the job was discussed.', 'topics': [{'title': 'Access road', 'summary': 'It floods after rain.'}],
        'decisions': [{'text': 'Note the access road risk.', 'quote': quote, 'time': line[1:12]}],
        'actions': [{'what': 'Order new hard hats.', 'who': 'Tom Baker', 'due': '', 'quote': 'we need to order new hard hats', 'time': line[1:12]}],
        'questions': [], 'checks': []})
fake = fake_openai.FakeOpenAI(responder)
keys.get_key = lambda: (fake_openai.GOOD_KEY, 'test'); keys.describe = lambda: 'OpenAI key: a test key.'
window.settings.save(model='text-model-new')
real_init = gd.GenerateDialog.__init__
gd.GenerateDialog.__init__ = lambda self, *a, **k: real_init(self, *a, client_factory=lambda key: OpenAIClient(key, base_url=fake.url, timeout=20), **k)
def run_generate(self):
    seen['send_off'] = not self.generate_btn.isEnabled()
    self.replacements.setPlainText('Priya Nair = Person B'); pump(seconds=1.5)
    seen['preview'] = self.preview.toPlainText()
    seen['sent_before'] = len(fake.requests)
    self.agree.setChecked(True); pump()
    shot(self, 'generate')
    self.generate_btn.click()
    pump(lambda: self.draft_id is not None, 40)
    seen['draft'] = self.draft_id
    return 1 if self.draft_id else 0
gd.GenerateDialog.exec = run_generate
def run_review(self):
    self.ask = lambda *a: True
    actions = self.content['actions']
    seen['actions'] = [(a['what'], a['supported']) for a in actions]
    seen['decisions'] = [(d['text'], d['supported']) for d in self.content['decisions']]
    self.approve_btn.click() if hasattr(self, 'approve_btn') else self.approve()
    seen['refused'] = self.status.text()
    from minutes.ui.review_dialog import SECTIONS
    self.tabs.setCurrentIndex(list(SECTIONS).index('decisions') + 1); self.tables['decisions'].selectRow(0); pump()
    seen['context'] = self.context.toPlainText()
    shot(self, 'review')
    player = QtPlayer(); player.output.setVolume(0.0); self.player = player
    self.play(); pump(seconds=2)
    seen['quote_play'] = (player.player.error().name, player.player.position())
    self.stop_playing()
    self.export_to('docx', out / 'draft.docx')
    self.tabs.setCurrentIndex(list(SECTIONS).index('actions') + 1); self.tables['actions'].selectRow(0); self.delete_item()
    self.accept_all(); self.approve(); seen['approved'] = self.status.text()
    self.export_to('pdf', out / 'approved.pdf'); self.export_to('docx', out / 'approved.docx')
    return 0
rd.ReviewDialog.exec = run_review
window.generate_btn.click(); pump(seconds=1)
check('nothing can be sent before agreeing', seen.get('send_off') is True and seen.get('sent_before') == 0)
check('the preview shows names on lines, with the replacement applied', 'Sam Fuller:' in seen.get('preview', '') and 'Person B:' in seen.get('preview', '') and 'Priya Nair' not in seen.get('preview', ''))
check('the AI draft is made and opens for checking', bool(seen.get('draft')), told[-1:] if not seen.get('draft') else '')
sent = json.dumps([r[3] for r in fake.requests if r[0] == 'POST'])
check('only what was previewed is sent (replaced name not sent)', 'Sam Fuller:' in sent and 'Priya Nair' not in sent)
check('a quote that was really said is marked found; an invented one is not', seen.get('decisions', [(0, False)])[0][1] is True and seen.get('actions', [(0, True)])[0][1] is False, (seen.get('decisions'), seen.get('actions')))
check('approval is refused until items are dealt with', 'not accepted' in seen.get('refused', ''), seen.get('refused'))
check('the quote is shown in place with the speaker', 'access road' in seen.get('context', '') and ': ' in seen.get('context', ''))
check('the quote can be played', seen.get('quote_play', ('', 0))[0] == 'NoError' and seen.get('quote_play', ('', 0))[1] > 0, seen.get('quote_play'))
check('approve, then export', 'Approved' in seen.get('approved', ''), seen.get('approved'))
from docx import Document
def docx_text(p):
    d = Document(str(p))
    return '\n'.join([x.text for x in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells] + [x.text for s in d.sections for x in s.header.paragraphs + s.footer.paragraphs])
check('draft export says DRAFT, approved does not', 'DRAFT' in docx_text(out / 'draft.docx') and 'DRAFT' not in docx_text(out / 'approved.docx'))
check('PDF export written', (out / 'approved.pdf').read_bytes()[:4] == b'%PDF')
window.blank_btn.click(); pump()
check('write minutes by hand', len(MinutesStore(data, mid).drafts()) == 2)

# ---------------- 6 settings, help
from minutes.ui.settings_dialog import SettingsDialog
settings = SettingsDialog(data, window)
shot(settings, 'settings')
check('settings open and show the new recording notice', 'Voices may be compared' in settings.consent_audio.toPlainText())
settings.reject()

# ---------------- 7 nothing readable on disk, restart, delete
words = (b'concrete', b'access road', b'Priya Nair', b'Sam Fuller', b'Weekly project', b'Crane quote', fake_openai.GOOD_KEY.encode())
leaks = [str(f.relative_to(data)) for f in data.rglob('*') if f.is_file() and f.stat().st_size < 5_000_000 and f.name != 'settings.dat' and any(w in f.read_bytes() for w in words)]
check('no words, names or key readable in the data folder', not leaks, leaks)
window.close(); pump()
window = main_app.make_window(data); window.show(); pump()
check('after closing and reopening, the meeting, words and names are still there', window.session is not None and window.session.case_id == mid and any(i.get('who') for i in ts.timeline(store, sid)))
window.transcript_btn.click(); pump(seconds=1)
dlg = window.transcript_dialog
dlg.choose_removal = lambda text: 'audio'
for i in range(dlg.sessions.count()):
    dlg.sessions.setCurrentIndex(i); pump()
dlg.delete_btn.click(); pump(seconds=2)
left = ts.timeline(store, sid)
audio_files = [f for f in (data / 'sessions').rglob('*.wav')]
check('remove audio, keep transcript', not audio_files and any(i['kind'] == 'SEGMENT' and i['who'] for i in left), f'{len(audio_files)} sound files left')
dlg.close(); pump()
window.delete_btn.click(); pump()
check('delete the meeting removes it and its data', Meetings(data).get(mid) is None and not list((data / 'sessions').rglob(f'{mid}*')), [p.name for p in (data / 'sessions').rglob(f'{mid}*')])
window.close(); fake.close(); pump()
print(f'\n{len(passed)} passed, {len(failed)} failed')
for f in failed: print('  FAILED:', f)
raise SystemExit(1 if failed else 0)
