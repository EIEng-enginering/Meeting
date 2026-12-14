"""Workshop Link: the transcript window (Stage 4.4). A thin Qt layer over `transcript_review.TranscriptReview`; all rules live there.

Read the machine-draft transcript of a phone audio session in time order, see every gap (a gap is never filled in), hear the audio from a segment, correct wording (the engine's original is kept and
every correction is recorded with who and why). While audio arrives the automatic transcript (live_transcript) fills the window by itself; the whole
transcript can be downloaded at any point; audio can be removed while the words are kept. Transcribing runs on a worker thread and can be stopped. Text is shown as PLAIN text only. Nothing here runs AI or uses the network.
"""
from __future__ import annotations

from datetime import datetime

from ..ui.common import apply_style
from .transcript_review import NOTICE, ReviewError

CORRECTION_REASON_MAX = 200
FLAG_TEXT = {'NON_SPEECH_MARKER': 'not speech', 'TOO_SHORT_FOR_WORDS': 'CHECK: more words than the time allows (may be repeated or invented)'}


def stamp(ms: int) -> str:
    s = int(ms) // 1000
    return f'{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}'


def session_label(s: dict) -> str:
    """One line in the session list, in this PC's local time (D-31: it showed UTC, and a short recording as "0 min")."""
    try:
        when = datetime.fromisoformat(str(s['created_utc']).replace('Z', '+00:00')).astimezone().strftime('%d %b %I:%M %p')
    except ValueError:
        when = str(s['created_utc'])[:19]
    seconds = s['audio_ms'] // 1000
    length = f'{seconds} s' if seconds < 60 else f'{seconds // 60} min'
    kind = 'Other' if s['workshop_type'] == 'CUSTOM' else str(s['workshop_type']).title()
    return (f"{when} — {kind} — {s['announced_by'] or 'not stated'} — {length}" + ('' if s['transcribed'] else ' — NOT TRANSCRIBED YET')
            + (' — audio removed, words kept' if s.get('audio_removed') else ''))


def _default_player():
    from ..ui.player import QtPlayer
    return QtPlayer()


def make_transcript_dialog(review, parent=None, session_id: str | None = None, player_factory=None, live=None):
    """`live` is the host (live_enabled, set_live_enabled(), .live) or None."""
    from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QPlainTextEdit,
                                   QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

    class Worker(QObject):
        progress = Signal(int, int)
        finished = Signal(list, str)

        def __init__(self, job) -> None:
            super().__init__()
            self.job = job
            self.stop = False

        def run(self) -> None:
            try:
                done = self.job.run(cancel=lambda: self.stop, progress=lambda i, n, _run: self.progress.emit(i, n))
                self.finished.emit(done, '')
            except ReviewError as exc:
                self.finished.emit([], str(exc))
            except Exception as exc:                     # never let a worker die silently
                self.finished.emit([], f'Could not transcribe ({type(exc).__name__}).')

    class TranscriptDialog(QDialog):
        def __init__(self) -> None:
            super().__init__(parent)
            self.review = review
            self.player = None
            self.player_factory = player_factory or _default_player
            self.thread: QThread | None = None
            self.worker: Worker | None = None
            self.items: list[dict] = []
            self.confirm = self.ask_to_confirm      # tests replace the question
            self.choose_removal = self.ask_what_to_remove
            self.live = live
            self.naming = None
            self.naming_worker = None
            self.naming_thread = None
            self.name_again = False
            self.quiet_naming = False
            self.paused_live = None
            self.seen_version = None
            self.setWindowTitle('Transcript')
            self.resize(1050, 900)
            root = QVBoxLayout(self)
            apply_style()
            banner = QLabel(NOTICE)
            banner.setWordWrap(True)
            banner.setObjectName('banner')
            banner.setProperty('strip', 'warn')
            root.addWidget(banner)
            top = QHBoxLayout()
            top.addWidget(QLabel('Audio session'))
            self.sessions = QComboBox()
            self.sessions.setObjectName('sessions')
            top.addWidget(self.sessions, 1)
            self.refresh_btn = QPushButton('Refresh')
            self.refresh_btn.setObjectName('refresh_btn')
            top.addWidget(self.refresh_btn)
            self.export_all_btn = QPushButton('Download whole transcript…')
            self.export_all_btn.setObjectName('export_all_btn')
            top.addWidget(self.export_all_btn)
            self.delete_btn = QPushButton('Delete recording…')
            self.delete_btn.setObjectName('delete_btn')
            self.delete_btn.setAutoDefault(False)
            top.addWidget(self.delete_btn)
            root.addLayout(top)
            self.overview = QLabel('')
            self.overview.setObjectName('overview')
            self.overview.setWordWrap(True)
            root.addWidget(self.overview)
            box = QGroupBox('Speech engine (runs on this PC only; nothing is sent anywhere)')
            col = QVBoxLayout(box)
            self.engine_text = QLabel('')
            self.engine_text.setObjectName('engine_text')
            self.engine_text.setWordWrap(True)
            col.addWidget(self.engine_text)
            row = QHBoxLayout()
            self.setup_btn = QPushButton('Set up engine…')
            self.setup_btn.setObjectName('setup_btn')
            self.transcribe_btn = QPushButton('Transcribe this session')
            self.transcribe_btn.setObjectName('transcribe_btn')
            self.cancel_btn = QPushButton('Stop')
            self.cancel_btn.setObjectName('cancel_btn')
            self.progress = QLabel('')
            self.progress.setObjectName('progress')
            for w in (self.setup_btn, self.transcribe_btn, self.cancel_btn):
                row.addWidget(w)
            row.addWidget(self.progress, 1)
            col.addLayout(row)
            auto = QHBoxLayout()
            self.auto_box = QCheckBox('Transcribe automatically')
            self.auto_box.setObjectName('auto_box')
            self.auto_box.setChecked(bool(self.live is None or self.live.live_enabled))
            self.auto_box.setVisible(self.live is not None)
            self.live_text = QLabel('')
            self.live_text.setObjectName('live_text')
            self.live_text.setWordWrap(True)
            self.live_text.setTextFormat(Qt.TextFormat.PlainText)
            auto.addWidget(self.auto_box)
            auto.addWidget(self.live_text, 1)
            col.addLayout(auto)
            root.addWidget(box)
            who = QHBoxLayout()
            self.speakers_btn = QPushButton('Who is speaking?…')
            self.speakers_btn.setObjectName('speakers_btn')
            self.speakers_btn.setAutoDefault(False)
            who.addWidget(self.speakers_btn)
            who.addWidget(QLabel('Selected line is:'))
            self.line_who = QComboBox()
            self.line_who.setObjectName('line_who')
            self.line_who.setMinimumWidth(200)
            who.addWidget(self.line_who)
            self.who_text = QLabel('')
            self.who_text.setObjectName('who_text')
            self.who_text.setWordWrap(True)
            self.who_text.setTextFormat(Qt.TextFormat.PlainText)
            who.addWidget(self.who_text, 1)
            root.addLayout(who)
            self.table = QTableWidget(0, 4)
            self.table.setObjectName('table')
            self.table.setHorizontalHeaderLabels(['Time', 'Who', 'Text', 'Things to check'])
            self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            # fixed widths: sizing columns to their contents made every change cost as much as the whole meeting
            header = self.table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            for column, width in ((0, 140), (1, 140), (3, 240)):
                self.table.setColumnWidth(column, width)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            self.table.verticalHeader().setVisible(False)
            self.table.setWordWrap(True)
            root.addWidget(self.table, 3)
            self.detail = QLabel('Select a line to read, play or correct it.')
            self.detail.setObjectName('detail')
            self.detail.setWordWrap(True)
            self.detail.setTextFormat(Qt.TextFormat.PlainText)
            root.addWidget(self.detail)
            self.original = QPlainTextEdit()
            self.original.setObjectName('original')
            self.original.setReadOnly(True)
            self.original.setMaximumHeight(70)
            root.addWidget(QLabel("The engine's wording (never changed):"))
            root.addWidget(self.original)
            self.corrected = QPlainTextEdit()
            self.corrected.setObjectName('corrected')
            self.corrected.setMaximumHeight(90)
            root.addWidget(QLabel('Wording now in force (edit it to correct; the original stays on record):'))
            root.addWidget(self.corrected)
            row = QHBoxLayout()
            self.reason = QLineEdit()
            self.reason.setObjectName('reason')
            self.reason.setMaxLength(CORRECTION_REASON_MAX)
            self.reason.setPlaceholderText('Reason (optional), e.g. misheard name or number')
            self.save_btn = QPushButton('Save correction')
            self.save_btn.setObjectName('save_btn')
            self.revert_btn = QPushButton("Revert to engine's wording")
            self.revert_btn.setObjectName('revert_btn')
            self.play_btn = QPushButton('Play from here')
            self.play_btn.setObjectName('play_btn')
            self.stop_btn = QPushButton('Stop playing')
            self.stop_btn.setObjectName('stop_btn')
            self.export_btn = QPushButton('Download this session…')
            self.export_btn.setObjectName('export_btn')
            row.addWidget(self.reason, 1)
            for b in (self.save_btn, self.revert_btn, self.play_btn, self.stop_btn, self.export_btn):
                row.addWidget(b)
            root.addLayout(row)
            self.history = QLabel('')
            self.history.setObjectName('history')
            self.history.setWordWrap(True)
            self.history.setTextFormat(Qt.TextFormat.PlainText)
            root.addWidget(self.history)
            self.status = QLabel('')
            self.status.setObjectName('status')
            self.status.setWordWrap(True)
            self.status.setTextFormat(Qt.TextFormat.PlainText)
            root.addWidget(self.status)
            for signal, slot in ((self.refresh_btn.clicked, self.reload), (self.sessions.currentIndexChanged, self.load_session), (self.setup_btn.clicked, self.setup_engine),
                                 (self.transcribe_btn.clicked, self.start_transcribe), (self.cancel_btn.clicked, self.cancel_transcribe), (self.table.itemSelectionChanged, self.row_selected),
                                 (self.corrected.textChanged, self.update_buttons), (self.save_btn.clicked, self.save_correction), (self.revert_btn.clicked, self.revert),
                                 (self.play_btn.clicked, self.play), (self.stop_btn.clicked, self.stop_playing), (self.export_btn.clicked, self.export), (self.export_all_btn.clicked, self.export_all), (self.delete_btn.clicked, self.delete_recording)):
                signal.connect(slot)
            self.auto_box.toggled.connect(self.auto_toggled)
            self.speakers_btn.clicked.connect(self.show_speakers)
            self.line_who.activated.connect(self.line_named)
            self.reload()
            QTimer.singleShot(0, self.name_waiting_lines)       # words that are already there are labelled when the window opens
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.follow)
            self.timer.start(2000)

        # ---------------------------------------------------------------------------------------- helpers
        def say(self, text: str, bad: bool = False) -> None:
            self.status.setStyleSheet('color:#b00020;font-weight:bold' if bad else '')
            self.status.setText(text)

        def guard(self, call, *args, **kwargs):
            try:
                return call(*args, **kwargs)
            except ReviewError as exc:
                self.say(str(exc), True)
                return None

        def current_session(self):
            return self.sessions.currentData()

        def current_item(self):
            r = self.table.currentRow()
            return self.items[r] if 0 <= r < len(self.items) else None

        def busy(self) -> bool:
            return self.thread is not None

        # ---------------------------------------------------------------------------------------- following the meeting
        def auto_toggled(self, on: bool) -> None:
            if self.live is not None:
                self.live.set_live_enabled(on)
            self.show_live_state()

        def show_live_state(self) -> None:
            if self.live is None:
                return
            from .live_transcript import status_text
            worker = self.live.live
            self.live_text.setText(status_text(worker.status() if worker is not None else None))

        def editing(self) -> bool:
            it = self.current_item()
            return bool(it) and it['kind'] == 'SEGMENT' and (self.corrected.toPlainText().strip() != it['text'].strip() or bool(self.reason.text().strip()))

        def follow(self) -> None:
            """Every two seconds: show new words as they arrive, without disturbing a correction being typed or losing the place."""
            self.show_live_state()
            if self.busy() or self.editing():
                return
            try:
                now_version = self.review.version()
            except ReviewError:
                return
            if now_version == self.seen_version:
                return
            bar = self.table.verticalScrollBar()
            at_end, position = bar.value() >= bar.maximum(), bar.value()
            it = self.current_item()
            mark = (it['kind'], it.get('run_id'), it.get('idx'), it['start_ms']) if it else None
            on_newest = self.sessions.currentIndex() <= 0
            self.reload(verify=False)
            if on_newest and self.sessions.currentIndex() > 0:
                self.sessions.setCurrentIndex(0)          # a new recording has started: follow it
                return
            if mark:
                for row, other in enumerate(self.items):
                    if (other['kind'], other.get('run_id'), other.get('idx'), other['start_ms']) == mark:
                        self.table.selectRow(row)
                        break
                else:
                    self.table.clearSelection()
                    self.table.setCurrentCell(-1, -1)
                    self.row_selected()
            if at_end:
                self.table.scrollToBottom()
            else:
                bar.setValue(position)
            self.name_waiting_lines()

        def pause_live(self) -> None:
            worker = self.live.live if self.live is not None else None
            if worker is not None and self.paused_live is None:
                worker.pause()
                self.paused_live = worker

        def resume_live(self) -> None:
            if self.paused_live is not None:
                self.paused_live.resume()
                self.paused_live = None

        # ---------------------------------------------------------------------------------------- loading
        def reload(self, *_clicked, verify: bool = True) -> None:
            keep = self.current_session() or session_id
            try:
                self.seen_version = self.review.version()
            except ReviewError:
                self.seen_version = None
            rows = self.guard(self.review.audio_sessions) or []
            self.sessions.blockSignals(True)
            self.sessions.clear()
            for s in reversed(rows):          # D-31: newest first, so the window opens on the recording just made
                self.sessions.addItem(session_label(s), s['session_id'])
            for i in range(self.sessions.count()):
                if self.sessions.itemData(i) == keep:
                    self.sessions.setCurrentIndex(i)
            self.sessions.blockSignals(False)
            self.engine_text.setText(self.review.engine_state()['text'])
            self.show_live_state()
            self.load_session(verify=verify)

        def load_session(self, *_index, verify: bool = True) -> None:
            sid = self.current_session()
            if not sid:
                self.overview.setText('No audio sessions yet. Audio arrives only when you switch phone audio on and a phone records with consent.')
                self.items = []
                self.table.setRowCount(0)
                self.row_selected()               # also empties the wording boxes
                return
            if not verify:                       # following a meeting: do not re-fingerprint every audio file every few seconds
                self.fill_table(self.guard(self.review.timeline, sid) or [])
                return
            info = self.guard(self.review.overview, sid)
            if info is None:
                return
            st, integrity = info['status'], info['integrity']
            bad = list(integrity['missing']) + list(integrity['damaged']) + list(integrity['stray'])
            items = self.guard(self.review.timeline, sid) or []
            silent = [i for i in items if i['kind'] == 'GAP' and i['gap_kind'] != 'BEFORE_START']
            undeclared = sum(1 for i in silent if i['gap_kind'] == 'UNDECLARED')
            runs = info['runs']
            gaps = (f"{len(silent)} gap(s) with no sound" + (f", {undeclared} of them unexplained" if undeclared else '')) if silent else 'no gaps'
            problem = '' if integrity['ok'] and not st['missing_seq_count'] else (
                f"  PROBLEM: {len(bad)} stored file(s) missing, damaged or unexpected; {st['missing_seq_count']} piece(s) never arrived.")
            self.overview.setText(f"{st['total_ms'] / 60000:.1f} min of audio, {gaps}." + (problem or ' All stored pieces checked and undamaged.'))
            self.overview.setToolTip(f"{st['chunk_count']} piece(s) held; {len(runs)} transcript run(s) kept.")
            self.fill_table(items)

        def fill_table(self, items) -> None:
            """Writes only the lines that changed, so that a long meeting stays quick while words arrive."""
            self.items = items
            self.table.blockSignals(True)
            self.table.setUpdatesEnabled(False)
            self.table.setRowCount(len(items))
            changed = []
            for i, it in enumerate(items):
                kind = it['kind']
                if kind == 'SEGMENT':
                    flags = ', '.join(str(t) for t in it['tags'])
                    notes = ([FLAG_TEXT.get(f, str(f)) for f in it['flags']] + (['CHECK CODES: ' + flags] if flags else []) + (['[OLD RUN: audio changed since]'] if it.get('stale') else []))
                    cells = [stamp(it['start_ms']), (it.get('who') or 'Speech') + (' (corrected)' if it['corrected'] else ''), it['text'], '   '.join(notes)]
                elif kind == 'GAP':
                    undeclared = it['gap_kind'] == 'UNDECLARED'
                    cells = [f"{stamp(it['start_ms'])}–{stamp(it['end_ms'])}", 'NO AUDIO' + (' (UNDECLARED)' if undeclared else ''), (it['reason'] or ('Audio is missing here and the phone did not say why.' if undeclared else 'No audio')), '']
                    if it['gap_kind'] == 'BEFORE_START':
                        cells[1:3] = ['Not recording yet', 'The session was open but recording had not been started.']
                elif kind == 'UNTRANSCRIBED':
                    cells = [f"{stamp(it['start_ms'])}–{stamp(it['end_ms'])}", 'Not transcribed yet', 'Audio is held but has not been transcribed.', '']
                elif kind == 'AUDIO_REMOVED':
                    cells = [f"{stamp(it['start_ms'])}–{stamp(it['end_ms'])}", 'Audio removed', 'The audio was removed before it was transcribed: there are no words.', '']
                else:
                    cells = [f"{stamp(it['start_ms'])}–{stamp(it['end_ms'])}", 'STALE', 'The audio changed after this transcript was made. Transcribe again.', '']
                look = repr((kind, cells, it.get('gap_kind'), list(it.get('flags') or ()), list(it.get('tags') or ())))
                first = self.table.item(i, 0)
                if first is not None and first.data(Qt.ItemDataRole.UserRole) == look:
                    continue
                changed.append(i)
                for j, v in enumerate(cells):
                    cell = QTableWidgetItem(v)
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    cell.setToolTip(v)
                    if j == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, look)
                    shade = None
                    if kind == 'GAP':
                        shade = '#f4b6b6' if it['gap_kind'] == 'UNDECLARED' else '#e0e0e0'
                    elif kind in ('UNTRANSCRIBED', 'STALE', 'AUDIO_REMOVED') or (j == 3 and 'TOO_SHORT_FOR_WORDS' in it['flags']):
                        shade = '#fff2cc'
                    elif j == 3 and it['tags']:
                        shade = '#cfe8ff'
                    if shade:                                  # D-18: set the text colour too, or a dark theme writes white on a pale cell
                        cell.setBackground(QColor(shade))
                        cell.setForeground(QColor('#000000'))
                    self.table.setItem(i, j, cell)
            if len(changed) > 100:
                self.table.resizeRowsToContents()
            else:
                for i in changed:
                    self.table.resizeRowToContents(i)
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
            self.row_selected()

        def row_selected(self) -> None:
            it = self.current_item()
            seg = it if it and it['kind'] == 'SEGMENT' else None
            self.original.setPlainText(seg['original'] if seg else '')
            self.corrected.blockSignals(True)
            self.corrected.setPlainText(seg['text'] if seg else '')
            self.corrected.blockSignals(False)
            if seg:
                self.detail.setText(f"Speech at about {stamp(seg['start_ms'])} (approximate; it may begin up to a second or so away from where you hear it)."
                                    + ('  ' + FLAG_TEXT['TOO_SHORT_FOR_WORDS'] + '. Listen before relying on it.' if 'TOO_SHORT_FOR_WORDS' in seg['flags'] else ''))
                self.history.setText('Corrections: ' + ('none.' if not seg['corrections'] else '  |  '.join(f"{c['occurred_utc'][:19]} by {c['actor']}: “{c['text']}”" + (f" ({c['reason']})" if c['reason'] else '') for c in seg['corrections'])))
            else:
                self.detail.setText('Select a line to read, play or correct it.' if it is None else 'This line is not speech: nothing to correct.')
                self.history.setText('')
            self.fill_line_who(seg)
            self.update_buttons()

        # ---------------------------------------------------------------------------------------- who is speaking
        def fill_line_who(self, seg) -> None:
            self.line_who.blockSignals(True)
            self.line_who.clear()
            if seg:
                names = self.guard(self.review.speaker_names) or []
                names += sorted({i['who'] for i in self.items if i['kind'] == 'SEGMENT' and i.get('who')} - set(names))
                self.line_who.addItem('Let the program decide', ('auto', None))
                self.line_who.addItem('Not sure', ('name', ''))
                for name in names:
                    self.line_who.addItem(name, ('name', name))
                self.line_who.addItem('Another person…', ('new', None))
                chosen = 0
                if seg.get('who'):
                    chosen = 2 + names.index(seg['who'])
                elif seg.get('who_by') == 'person':
                    chosen = 1
                self.line_who.setCurrentIndex(chosen)
            self.line_who.blockSignals(False)

        def line_named(self, *_index) -> None:
            it = self.current_item()
            sid = self.current_session()
            data = self.line_who.currentData()
            if not it or it['kind'] != 'SEGMENT' or not sid or not data:
                return
            kind, name = data
            if kind == 'new':
                name = self.ask_name()
                if not name:
                    self.fill_line_who(it)
                    return
            done = self.guard(lambda: self.review.set_speaker(sid, it['start_ms'], max(it['end_ms'], it['start_ms'] + 1), name) or True)
            if done is None:
                return
            self.keep_row(lambda: self.say('Saved. To use this line as a voice sample for the other lines, press Who is speaking? and then Name the speakers.'
                                           if name else 'Saved.'))
            if kind == 'auto':
                self.start_naming(only_new=True)

        def ask_name(self) -> str:
            name, ok = QInputDialog.getText(self, 'Who is speaking?', 'Name of the person speaking in this line:')
            return name.strip() if ok else ''

        def show_speakers(self) -> None:
            sid = self.current_session()
            if not sid or self.busy():
                return
            from ..ui.speakers_dialog import SpeakersDialog
            self.stop_naming()
            dialog = SpeakersDialog(self.review, sid, play=self.play_at, parent=self)
            accepted = dialog.exec()
            self.stop_playing()
            if accepted:
                self.load_session()
                self.start_naming()
            else:
                self.name_waiting_lines()

        def start_naming(self, *, only_new: bool = False) -> None:
            """Labels the lines by voice on its own thread. It only writes speaker labels, so it locks nothing."""
            if self.naming_thread is not None:
                self.name_again = True                # new words or a new choice arrived while it was working
                return
            job = self.guard(self.review.naming_job, only_new=only_new)
            if job is None:
                return
            self.quiet_naming = only_new
            self.naming = job
            self.naming_worker = Worker(job)
            self.naming_thread = QThread(self)
            self.naming_worker.moveToThread(self.naming_thread)
            self.naming_thread.started.connect(self.naming_worker.run)
            self.naming_worker.progress.connect(self.naming_progress)
            self.naming_worker.finished.connect(self.naming_done)
            if not only_new:
                self.who_text.setText('Working out who is speaking…')
            self.naming_thread.start()

        def naming_progress(self, done, total) -> None:
            self.who_text.setText(f'Working out who is speaking: line {done} of {total}…')

        def stop_naming(self) -> None:
            """Stops the labelling and waits, so that it cannot write over a choice about to be made."""
            self.name_again = False
            if self.naming_thread is None:
                return
            self.naming_worker.stop = True
            self.naming_thread.quit()
            self.naming_thread.wait(30000)
            self.naming_thread = None
            self.naming_worker = None

        def naming_done(self, _done, error) -> None:
            if self.naming_worker is None or self.sender() is not self.naming_worker:
                return                                # a run that was stopped
            counts = self.naming.counts
            self.naming_thread.quit()
            self.naming_thread.wait(5000)
            self.naming_thread = None
            self.naming_worker = None
            if not self.busy() and not self.editing():          # do not wipe a correction being typed
                row, bar = self.table.currentRow(), self.table.verticalScrollBar()
                position = bar.value()
                self.load_session(verify=False)
                if 0 <= row < self.table.rowCount():
                    self.table.selectRow(row)
                bar.setValue(position)
            if error:
                self.who_text.setText(error)
            elif counts and counts['lines']:
                self.who_text.setText(f"{counts['speakers']} voice(s) on {counts['named']} line(s); {counts['not_sure']} not clear. Worked out by voice: check before relying on it.")
            elif not self.quiet_naming:
                self.who_text.setText('')
            if self.name_again:
                self.name_again = False
                self.start_naming(only_new=True)

        def end_thread(self) -> None:
            if self.thread is not None:
                self.thread.quit()
                self.thread.wait(5000)
            self.thread = None
            self.worker = None

        def update_buttons(self) -> None:
            it = self.current_item()
            seg = it if it and it['kind'] == 'SEGMENT' else None
            idle = not self.busy()
            changed = bool(seg) and self.corrected.toPlainText().strip() != seg['text'].strip() and bool(self.corrected.toPlainText().strip())
            self.save_btn.setEnabled(idle and changed)
            self.revert_btn.setEnabled(idle and bool(seg) and seg['corrected'])
            self.play_btn.setEnabled(it is not None and it['kind'] in ('SEGMENT', 'UNTRANSCRIBED'))
            self.transcribe_btn.setEnabled(idle and bool(self.current_session()))
            self.setup_btn.setEnabled(idle)
            self.cancel_btn.setEnabled(not idle)
            self.refresh_btn.setEnabled(idle)
            self.sessions.setEnabled(idle)
            self.speakers_btn.setEnabled(idle and bool(self.current_session()))
            self.line_who.setEnabled(idle and bool(seg))
            self.export_all_btn.setEnabled(idle and self.sessions.count() > 0)
            self.delete_btn.setEnabled(idle and bool(self.current_session()))

        # ---------------------------------------------------------------------------------------- corrections
        def keep_row(self, call) -> None:
            row = self.table.currentRow()
            call()
            self.load_session()
            if 0 <= row < self.table.rowCount():
                self.table.selectRow(row)

        def save_correction(self) -> None:
            it = self.current_item()
            if not it or it['kind'] != 'SEGMENT':
                return
            if self.guard(self.review.correct, it['run_id'], it['idx'], self.corrected.toPlainText().strip(), self.reason.text().strip()) is None:
                return
            self.reason.clear()
            self.keep_row(lambda: self.say('Correction saved. The engine\'s original wording is kept.'))

        def revert(self) -> None:
            it = self.current_item()
            if not it or it['kind'] != 'SEGMENT':
                return
            if self.guard(self.review.revert, it['run_id'], it['idx']) is None:
                return
            self.keep_row(lambda: self.say('Back to the engine\'s wording (recorded as a correction; nothing erased).'))

        # ---------------------------------------------------------------------------------------- asking and deleting
        def ask_to_confirm(self, text: str) -> bool:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(QMessageBox.Icon.Warning, 'Transcribe again', text, parent=self)
            box.setTextFormat(Qt.TextFormat.PlainText)
            go = box.addButton('Carry on', QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
            box.exec()
            return box.clickedButton() is go

        def ask_what_to_remove(self, text: str) -> str:
            """'audio' (keep the words), 'all' or '' (nothing). Enter and Escape remove nothing."""
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(QMessageBox.Icon.Warning, 'Delete recording', text, parent=self)
            box.setTextFormat(Qt.TextFormat.PlainText)
            audio = box.addButton('Remove audio, keep transcript', QMessageBox.ButtonRole.AcceptRole)
            everything = box.addButton('Delete audio and transcript', QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
            box.exec()
            return 'audio' if box.clickedButton() is audio else 'all' if box.clickedButton() is everything else ''

        def delete_recording(self) -> None:
            sid = self.current_session()
            if not sid or self.busy():
                return
            question = (f'What should be removed from this recording?\n\n{self.sessions.currentText()}\n\n'
                        'Remove audio, keep transcript: the sound is erased; the words and your corrections stay and can still be downloaded.\n'
                        'Delete audio and transcript: everything about this recording is erased.\n\n'
                        'This cannot be undone, whichever you choose. Text files you have already saved are not touched.')
            missing = self.guard(self.review.without_words_ms, sid)
            if missing:
                question += f'\n\nWARNING: {missing / 60000:.1f} min of this audio has no words yet. Removing the audio now loses it. Wait for the transcript to catch up first.'
            ago = self.guard(self.review.seconds_since_audio, sid)
            if ago is not None and ago < 120:
                question += '\n\nWARNING: audio arrived less than two minutes ago. The phone may still be recording this meeting.'
            choice = self.choose_removal(question)
            if not choice:
                return
            release = getattr(self.player, 'release', None)
            if release is not None:
                release()
            self.pause_live()
            try:
                result = self.guard(self.review.delete, sid, keep_transcript=choice == 'audio')
            finally:
                self.resume_live()
            if result is None:
                return
            self.reload()
            if result['files_left']:
                self.say(f"Done, but some audio files could not be erased. Delete this folder yourself: {result['files_left']}", True)
            else:
                self.say('Audio removed. The transcript is kept.' if choice == 'audio' else 'Recording and transcript deleted.')

        # ---------------------------------------------------------------------------------------- engine and transcribing
        def setup_engine(self) -> None:
            binary, _ = QFileDialog.getOpenFileName(self, 'Choose the speech program (whisper-cli.exe)', '', 'whisper-cli (whisper-cli*);;All files (*)')
            if not binary:
                return
            model, _ = QFileDialog.getOpenFileName(self, 'Choose the Whisper model file (a .bin file)', '', 'Model (*.bin);;All files (*)')
            if not model:
                return
            self.set_engine(binary, model)

        def set_engine(self, binary, model) -> None:
            try:
                self.review.settings.configure(binary, model)
            except ReviewError as exc:
                self.say(str(exc), True)
                return
            except OSError:
                self.say('Could not read those files.', True)
                return
            self.engine_text.setText(self.review.engine_state()['text'])
            self.say('Engine set up. Its fingerprints were recorded; a changed file will be refused.')

        def start_transcribe(self) -> None:
            sid = self.current_session()
            if not sid or self.busy():
                return
            job = self.guard(self.review.prepare, sid)          # first: there is no point asking anything if it cannot run
            if job is None:
                return
            if self.guard(self.review.has_corrections, sid) and not self.confirm('Transcribing this session again replaces what is shown with new machine wording.\n\n'
                                                                                 'Your corrections stay on record but will no longer be shown or downloaded. Carry on?'):
                return
            self.pause_live()                    # one speech program at a time
            self.worker = Worker(job)
            self.thread = QThread(self)
            self.worker.moveToThread(self.thread)
            self.thread.started.connect(self.worker.run)
            self.worker.progress.connect(lambda i, n: self.progress.setText(f'Transcribing stretch {i} of {n}… (on a modest laptop this takes 0.6 to 0.9 of the audio length)'))
            self.worker.finished.connect(self.transcribe_done)
            self.thread.start()
            self.say('Transcribing. You can keep reading, but nothing can be corrected until it ends.')
            self.update_buttons()

        def cancel_transcribe(self) -> None:
            if self.worker is not None:
                self.worker.stop = True
                self.say('Stopping…')

        def transcribe_done(self, done, error) -> None:
            self.end_thread()
            self.resume_live()
            self.progress.setText('')
            self.say((error + (f' ({len(done)} stretch(es) finished and kept.)' if done else '')) if error else f'Done: {len(done)} stretch(es) transcribed. This is a machine draft.', bool(error))
            self.reload()                     # also clears "NOT TRANSCRIBED YET" in the list
            if not error:
                self.name_waiting_lines()

        def name_waiting_lines(self) -> None:
            """New words for a meeting whose speakers are already named get their names by themselves."""
            if not self.review.names_waiting(self.items):
                return
            if self.review.speaker_problem() is None:
                self.start_naming(only_new=True)
            else:
                self.who_text.setText('To label who is speaking, press Who is speaking? and download the voice model.')

        # ---------------------------------------------------------------------------------------- playback and export
        def play(self) -> None:
            it = self.current_item()
            sid = self.current_session()
            if it and sid:
                self.play_at(sid, it['start_ms'])

        def play_at(self, sid: str, start_ms: int) -> None:
            try:
                located = self.review.locate(sid, start_ms)
            except ReviewError as exc:                   # removed or damaged: say that, not "inside a gap"
                self.say(str(exc), True)
                return
            if located is None:
                self.say('There is no audio at that moment (it is inside a gap).', True)
                return
            if self.player is None:
                try:
                    self.player = self.player_factory()
                except Exception:
                    self.say('This computer cannot play audio from here.', True)
                    return
            self.player.read = located.get('read')
            self.player.play(located['files'], located['position_ms'])
            self.say(f"Playing from {stamp(start_ms)}.")

        def stop_playing(self) -> None:
            if self.player is not None:
                self.player.stop()

        def export(self) -> None:
            sid = self.current_session()
            text = self.guard(self.review.export_text, sid) if sid else None
            if not text:
                return
            path, _ = QFileDialog.getSaveFileName(self, 'Save the transcript as text', 'transcript.txt', 'Text (*.txt)')
            if not path:
                return
            try:
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(text + '\n')
            except OSError:
                self.say('Could not save that file.', True)
                return
            self.say('Saved. It is a plain-text copy of a machine draft; check it before relying on it, and store it as carefully as the recording.')

        def export_all(self) -> None:
            result = self.guard(self.review.export_all)
            if not result:
                return
            path, _ = QFileDialog.getSaveFileName(self, 'Save all transcripts as one text file', 'all_transcripts.txt', 'Text (*.txt)')
            if not path:
                return
            try:
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(result['text'] + '\n')
            except OSError:
                self.say('Could not save that file.', True)
                return
            incomplete = bool(result['untranscribed_ms'] or result['stale'])
            self.say(f"Saved {result['sessions']} session(s). {result['state']}", incomplete)

        def done(self, result: int) -> None:
            self.timer.stop()
            self.stop_naming()                    # a thread still running when the window is thrown away would crash the program
            super().done(result)

        def closeEvent(self, event) -> None:
            self.timer.stop()
            self.stop_naming()
            if self.worker is not None:
                self.worker.stop = True
            if self.thread is not None:
                self.thread.quit()
                self.thread.wait(10000)
            self.resume_live()
            if self.player is not None:
                try:
                    self.player.stop()
                except Exception:
                    pass
            super().closeEvent(event)

    return TranscriptDialog()
