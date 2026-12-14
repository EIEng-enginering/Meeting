"""Check, edit and export the minutes. The AI's draft is kept as it came; everything here changes the person's copy,
which is saved as it is typed."""
from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import export
from ..ai.source import build_source, stamp
from ..meetings import Meetings
from ..minutes_store import MinutesError, MinutesStore
from .common import apply_style, ask, note, primary, styled, tell
from .meeting_dialog import MeetingDialog

# section: (tab title, [(field, column title)], has accept box)
SECTIONS = {
    'topics': ('Discussion', [('title', 'Topic'), ('summary', 'What was discussed')], False),
    'decisions': ('Decisions', [('text', 'Decision')], True),
    'actions': ('Actions', [('what', 'Action'), ('who', 'Owner'), ('due', 'Due')], True),
    'questions': ('Open questions', [('text', 'Question')], True),
    'checks': ('Things to check', [('text', 'Check'), ('reason', 'Why')], False),
}
NEW_ITEMS = {'topics': {'title': 'New topic', 'summary': ''}, 'decisions': {'text': 'New decision'},
             'actions': {'what': 'New action', 'who': 'Not stated', 'due': 'Not stated'}, 'questions': {'text': 'New question'},
             'checks': {'text': 'New check', 'reason': ''}}


class ReviewDialog(QDialog):
    def __init__(self, data_root, meeting_id: str, parent=None, *, actor=lambda: '', review=None, player_factory=None, draft_id: str | None = None) -> None:
        super().__init__(parent)
        self.data_root = Path(data_root)
        self.meetings = Meetings(self.data_root)
        self.meeting_id = meeting_id
        self.store = MinutesStore(self.data_root, meeting_id)
        self.actor = actor
        self.review = review                     # a TranscriptReview, for playing the audio
        self.player_factory = player_factory
        self.player = None
        self.source = build_source(self.data_root, meeting_id)
        self.content: dict = {}
        self.work: dict = {}
        self.draft_id = None
        self.filling = False
        self.ask = lambda title, text, yes='Yes': ask(self, title, text, yes)      # tests replace the question
        self.exported = None
        apply_style()
        self.setWindowTitle('Check and export minutes')
        self.resize(1100, 860)
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel('Draft'))
        self.drafts = QComboBox()
        row.addWidget(self.drafts, 1)
        self.details_btn = QPushButton('Meeting details…')
        row.addWidget(self.details_btn)
        self.approve_btn = primary(QPushButton('Approve minutes'))
        row.addWidget(self.approve_btn)
        root.addLayout(row)
        self.info = styled(note(), strip='info')
        root.addWidget(self.info)

        splitter = QSplitter(Qt.Orientation.Vertical)
        root.addWidget(splitter, 1)
        self.tabs = QTabWidget()
        splitter.addWidget(self.tabs)
        summary_page = QWidget()
        col = QVBoxLayout(summary_page)
        self.summary = QPlainTextEdit()
        col.addWidget(self.summary)
        self.tabs.addTab(summary_page, 'Summary')
        self.tables: dict[str, QTableWidget] = {}
        for section, (title, columns, accept) in SECTIONS.items():
            headers = (['Accepted'] if accept else []) + [c[1] for c in columns] + (['Time', 'Quote check'] if accept else [])
            table = QTableWidget(0, len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setWordWrap(True)
            header = table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)      # the person can drag them wider
            for index, name in enumerate(headers):
                table.setColumnWidth(index, {'Accepted': 80, 'Owner': 110, 'Due': 100, 'Time': 100, 'Quote check': 250, 'Topic': 200}.get(name, 140))
            main_column = (1 if accept else 0) + (1 if section == 'topics' else 0)
            header.setSectionResizeMode(main_column, QHeaderView.ResizeMode.Stretch)
            table.itemChanged.connect(self.cell_changed)
            table.itemSelectionChanged.connect(self.row_selected)
            table.currentCellChanged.connect(lambda *_: self.show_cell_text())
            self.tables[section] = table
            self.tabs.addTab(table, title)

        lower = QWidget()
        col = QVBoxLayout(lower)
        col.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.add_btn = QPushButton('Add')
        self.delete_btn = QPushButton('Delete selected')
        self.own_btn = QPushButton('Keep as my own item')
        self.own_btn.setToolTip('For an item the program could not find in the meeting: keep it as your own')
        self.accept_all_btn = QPushButton('Accept all with a found quote')
        for b in (self.add_btn, self.delete_btn, self.own_btn, self.accept_all_btn):
            row.addWidget(b)
        row.addStretch(1)
        col.addLayout(row)
        self.cell_label = QLabel('Selected text')
        col.addWidget(self.cell_label)
        self.cell_text = QPlainTextEdit()
        self.cell_text.setMaximumHeight(70)
        col.addWidget(self.cell_text)
        self.source_box = QWidget()
        inner = QVBoxLayout(self.source_box)
        inner.setContentsMargins(0, 0, 0, 0)
        self.quote = note()
        inner.addWidget(self.quote)
        self.context = QPlainTextEdit()
        self.context.setReadOnly(True)
        inner.addWidget(self.context, 1)
        play_row = QHBoxLayout()
        self.play_btn = QPushButton('▶  Play from here')
        self.stop_btn = QPushButton('Stop playing')
        play_row.addWidget(self.play_btn)
        play_row.addWidget(self.stop_btn)
        play_row.addStretch(1)
        inner.addLayout(play_row)
        col.addWidget(self.source_box, 1)
        row = QHBoxLayout()
        self.status = note()
        row.addWidget(self.status, 1)
        self.open_btn = QPushButton('Open the file')
        self.open_btn.setVisible(False)
        row.addWidget(self.open_btn)
        self.word_btn = QPushButton('Export to Word…')
        self.pdf_btn = QPushButton('Export to PDF…')
        row.addWidget(self.word_btn)
        row.addWidget(self.pdf_btn)
        col.addLayout(row)
        splitter.addWidget(lower)
        splitter.setSizes([480, 340])
        splitter.setChildrenCollapsible(False)
        self.lower = lower

        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(800)
        self.save_timer.timeout.connect(self.save)

        self.drafts.currentIndexChanged.connect(self.load_draft)
        self.summary.textChanged.connect(self.summary_changed)
        self.cell_text.textChanged.connect(self.cell_text_changed)
        self.tabs.currentChanged.connect(lambda _: (self.fit_tab(), self.row_selected(), self.show_cell_text()))
        self.add_btn.clicked.connect(self.add_item)
        self.delete_btn.clicked.connect(self.delete_item)
        self.own_btn.clicked.connect(self.keep_as_own)
        self.accept_all_btn.clicked.connect(self.accept_all)
        self.approve_btn.clicked.connect(self.approve)
        self.play_btn.clicked.connect(self.play)
        self.stop_btn.clicked.connect(self.stop_playing)
        self.word_btn.clicked.connect(lambda: self.export_as('docx'))
        self.pdf_btn.clicked.connect(lambda: self.export_as('pdf'))
        self.details_btn.clicked.connect(self.edit_details)
        self.open_btn.clicked.connect(lambda: self.exported and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.exported))))

        self.fill_drafts(draft_id)
        self.fit_tab()

    # ------------------------------------------------------------------ drafts
    def fill_drafts(self, select: str | None = None) -> None:
        drafts = self.store.drafts()
        self.drafts.blockSignals(True)
        self.drafts.clear()
        for number, d in enumerate(drafts, 1):
            when = datetime.fromisoformat(d['created_utc']).astimezone().strftime('%d %b %Y %I:%M %p')
            self.drafts.addItem(f"{number}. {when} — {d['model'] or 'written by hand'}", d['id'])
        index = self.drafts.findData(select) if select else len(drafts) - 1
        self.drafts.setCurrentIndex(index)
        self.drafts.blockSignals(False)
        self.load_draft()

    def load_draft(self, *_) -> None:
        self.save()
        self.draft_id = self.drafts.currentData()
        if not self.draft_id:
            return
        self.draft = next(d for d in self.store.drafts() if d['id'] == self.draft_id)
        self.work = self.store.work(self.draft_id)
        self.content = copy.deepcopy(self.work['content'])
        self.filling = True
        self.summary.setPlainText(self.content.get('summary', ''))
        for section in SECTIONS:
            self.fill_table(section)
        self.filling = False
        self.show_info()
        self.row_selected()
        self.show_cell_text()

    def show_info(self) -> None:
        d = self.draft
        approved = self.work.get('approved')
        lines = []
        items = [i for section, (_, _c, accept) in SECTIONS.items() if accept for i in self.content.get(section, [])]
        waiting = sum(1 for i in items if not i.get('accepted'))
        if approved:
            lines.append(f"APPROVED by {approved['by'] or 'not stated'} on {approved['utc'][:10]}. Changing anything removes the approval.")
        else:
            lines.append('DRAFT, not approved. ' + (f'{waiting} of {len(items)} decisions, actions and questions still to accept.' if waiting else
                                                    'Everything is accepted: press Approve minutes when you are satisfied.'))
            if d['model']:
                lines.append('Written by AI. The program checked that each quote was said or typed; only you can check it means what the item says.')
        if d['model'] and d['transcript_version'] != self.source['version']:
            lines.append('NOTE: the transcript or notes have changed since this draft was written. Generate again, or check it against them.')
        lines += d.get('warnings', [])
        usage = d.get('usage') or {}
        self.info.setText('\n'.join(lines))
        self.info.setToolTip(f"Model {d['model']}; {usage.get('input_tokens', 0):,} tokens in, {usage.get('output_tokens', 0):,} out." if d['model'] else 'Written by hand.')
        self.approve_btn.setEnabled(not approved)
        for index, (section, (title, _columns, _accept)) in enumerate(SECTIONS.items(), 1):
            count = len(self.content.get(section, []))
            self.tabs.setTabText(index, f'{title} ({count})' if count else title)

    def fit_tab(self) -> None:
        """Shows only what works on the tab in front."""
        section = self.section()
        accept = section is not None and SECTIONS[section][2]
        for widget in (self.add_btn, self.delete_btn, self.cell_label, self.cell_text):
            widget.setVisible(section is not None)
        for widget in (self.own_btn, self.source_box):
            widget.setVisible(accept)
        self.accept_all_btn.setVisible(accept)
        # on the Summary tab only the export row is needed below: give the words the room
        self.lower.setMaximumHeight(16777215 if section is not None else self.lower.sizeHint().height())

    def edit_details(self) -> None:
        dialog = MeetingDialog(self, self.meetings.get(self.meeting_id))
        if dialog.exec():
            values = dialog.values()
            self.meetings.update(self.meeting_id, title=values['title'], kind=values['kind'], details=values['details'])
            self.status.setText('Meeting details saved. They are used in the next export.')

    # ------------------------------------------------------------------ tables
    def fill_table(self, section: str) -> None:
        was, self.filling = self.filling, True
        table = self.tables[section]
        items = self.content.setdefault(section, [])
        row_was = table.currentRow()
        table.setRowCount(len(items))
        for r in range(len(items)):
            self.show_row(section, r)
        table.resizeRowsToContents()
        if 0 <= row_was < len(items):
            table.selectRow(row_was)
        self.filling = was

    def show_row(self, section: str, r: int) -> None:
        was, self.filling = self.filling, True
        _, columns, accept = SECTIONS[section]
        table = self.tables[section]
        item = self.content[section][r]
        own = item.get('origin') == 'person'
        supported = own or bool(item.get('supported'))

        def cell(c: int, text: str) -> QTableWidgetItem:
            existing = table.item(r, c)
            if existing is None:
                existing = QTableWidgetItem(text)
                table.setItem(r, c, existing)
            elif existing.text() != text:
                existing.setText(text)
            return existing

        c = 0
        if accept:
            box = cell(c, '')
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if supported:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            box.setFlags(flags)
            box.setCheckState(Qt.CheckState.Checked if item.get('accepted') else Qt.CheckState.Unchecked)
            c += 1
        for field, _title in columns:
            cell(c, item.get(field, ''))
            c += 1
        if accept:
            if own:
                verdict = 'Added by you'
            elif not item.get('supported'):
                verdict = 'Not supported: check'
            else:
                verdict = 'Quote found' + (' (text edited)' if item.get('edited') else '')
            if item.get('flags'):
                verdict += ' — ' + ' '.join(item['flags'])
            for j, value in enumerate((item.get('time', ''), verdict)):
                shown = cell(c + j, value)
                shown.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                shown.setToolTip(value)
                if j == 1:
                    if not supported or item.get('flags'):
                        shown.setBackground(QColor('#f4b6b6' if not supported else '#fff2cc'))
                        shown.setForeground(QColor('#000000'))
                    else:
                        shown.setData(Qt.ItemDataRole.BackgroundRole, None)
                        shown.setData(Qt.ItemDataRole.ForegroundRole, None)
        self.filling = was

    def section(self) -> str | None:
        index = self.tabs.currentIndex() - 1
        return list(SECTIONS)[index] if index >= 0 else None

    def current_item(self) -> dict | None:
        section = self.section()
        if section is None:
            return None
        r = self.tables[section].currentRow()
        items = self.content.get(section, [])
        return items[r] if 0 <= r < len(items) else None

    def cell_field(self) -> str | None:
        section = self.section()
        if section is None:
            return None
        _, columns, accept = SECTIONS[section]
        c = self.tables[section].currentColumn() - (1 if accept else 0)
        if 0 <= c < len(columns):
            return columns[c][0]
        return columns[-1 if section == 'topics' else 0][0]

    def cell_changed(self, cell: QTableWidgetItem) -> None:
        if self.filling:
            return
        section = next(s for s, t in self.tables.items() if t is cell.tableWidget())
        _, columns, accept = SECTIONS[section]
        items = self.content[section]
        if not 0 <= cell.row() < len(items):
            return
        item = items[cell.row()]
        if accept and cell.column() == 0:
            item['accepted'] = cell.checkState() == Qt.CheckState.Checked
        else:
            c = cell.column() - (1 if accept else 0)
            if not 0 <= c < len(columns):
                return
            field = columns[c][0]
            if item.get(field, '') == cell.text():
                return
            item[field] = cell.text()
            if accept and item.get('origin') != 'person':
                item['edited'] = True
                item['flags'] = []
                item['accepted'] = False       # accept again after changing the words
                QTimer.singleShot(0, lambda: self.fill_table(section))
        self.save()
        self.show_cell_text()

    def show_cell_text(self) -> None:
        item, field = self.current_item(), self.cell_field()
        self.filling_cell = True
        self.cell_text.setPlainText(item.get(field, '') if item and field else '')
        self.cell_text.setEnabled(item is not None)
        self.filling_cell = False

    def cell_text_changed(self) -> None:
        if getattr(self, 'filling_cell', False) or self.filling:
            return
        item, field, section = self.current_item(), self.cell_field(), self.section()
        if not item or not field or item.get(field, '') == self.cell_text.toPlainText():
            return
        item[field] = self.cell_text.toPlainText()
        if SECTIONS[section][2] and item.get('origin') != 'person':
            item.update(edited=True, flags=[], accepted=False)
        self.show_row(section, self.tables[section].currentRow())      # only the cells: the cursor stays where the person is typing
        self.save_timer.start()

    def summary_changed(self) -> None:
        if self.filling or not self.draft_id:
            return
        self.content['summary'] = self.summary.toPlainText()
        self.save_timer.start()

    def save(self) -> None:
        if not self.draft_id or not self.content:
            return
        self.save_timer.stop()
        try:
            self.work = self.store.save_work(self.draft_id, self.content, self.actor())
        except (MinutesError, OSError) as exc:
            self.status.setText(f'NOT SAVED: {exc}')
            return
        self.show_info()

    # ------------------------------------------------------------------ items
    def add_item(self) -> None:
        section = self.section()
        if section is None or not self.draft_id:
            self.status.setText('Open the Discussion, Decisions, Actions, Questions or Checks tab, then press Add.')
            return
        item = {**NEW_ITEMS[section], 'id': uuid.uuid4().hex}
        if SECTIONS[section][2]:
            item.update(origin='person', accepted=True, supported=None, source=None, time='', quote='', flags=[], edited=False)
        self.content[section].append(item)
        self.fill_table(section)
        self.tables[section].selectRow(len(self.content[section]) - 1)
        self.save()

    def delete_item(self) -> None:
        section, item = self.section(), self.current_item()
        if not item:
            return
        if not self.ask('Delete', 'Delete the selected item from your copy? The AI draft as it came is still kept.', 'Delete'):
            return
        self.content[section] = [i for i in self.content[section] if i is not item]
        self.fill_table(section)
        self.save()
        self.row_selected()

    def keep_as_own(self) -> None:
        section, item = self.section(), self.current_item()
        if not item or not SECTIONS[section][2] or item.get('origin') == 'person':
            return
        if not self.ask('Keep as my own item', 'The program could not confirm this from the meeting text, or you want to take it over.\n\n'
                                               'Keep it as an item you added yourself, on your own responsibility?', 'Keep as mine'):
            return
        item.update(origin='person', supported=None, accepted=True, flags=[])
        self.fill_table(section)
        self.save()

    def accept_all(self) -> None:
        for section, (_, _columns, accept) in SECTIONS.items():
            if not accept:
                continue
            for item in self.content.get(section, []):
                if item.get('origin') == 'person' or (item.get('supported') and not item.get('flags')):
                    item['accepted'] = True
            self.fill_table(section)
        self.save()
        self.status.setText('Accepted every item whose quote was found and that has no warning. Items with warnings need you to look.')

    def approve(self) -> None:
        self.save()
        try:
            self.work = self.store.approve(self.draft_id, self.actor())
        except MinutesError as exc:
            self.status.setText(str(exc))
            return
        self.show_info()
        self.status.setText('Approved. Exports of this draft no longer carry the DRAFT mark.')

    # ------------------------------------------------------------------ the source of a quote
    def row_selected(self) -> None:
        if self.filling:
            return
        item = self.current_item()
        hit = (item or {}).get('source')
        self.play_btn.setEnabled(bool(hit) and hit['kind'] == 'audio' and self.review is not None)
        if not item or self.section() not in ('decisions', 'actions', 'questions'):
            self.quote.setText('')
            self.context.setPlainText('')
            return
        if item.get('origin') == 'person' and not hit:
            self.quote.setText('Added by you: there is no quote.')
            self.context.setPlainText('')
            return
        self.quote.setText(f'Quote given: “{item.get("quote", "")}”')
        session = next((s for s in self.source['sessions'] if hit and s['session_id'] == hit['session_id']), None)
        if session is None:
            self.context.setPlainText('Not supported: these words were not found in the transcript or the notes. Check before using this item.')
            return
        lines = session['lines']
        at = next((i for i, line in enumerate(lines) if line['ms'] == hit['ms']), 0)
        shown = lines[max(0, at - 4):at + 6]
        self.context.setPlainText('\n'.join(f"{'▶ ' if line is lines[at] else '   '}[{session['label']} {stamp(line['ms'])}] {line['who'] + ': ' if line.get('who') else ''}{line['text']}" for line in shown))

    def play(self) -> None:
        hit = (self.current_item() or {}).get('source')
        if not hit or self.review is None:
            return
        try:
            located = self.review.locate(hit['session_id'], hit['ms'])
            if located is None:
                self.status.setText('There is no audio at that moment.')
                return
            if self.player is None:
                if self.player_factory is None:
                    from .player import QtPlayer
                    self.player_factory = QtPlayer
                self.player = self.player_factory()
            self.player.read = located.get('read')
            self.player.play(located['files'], located['position_ms'])
            self.status.setText(f"Playing from {stamp(hit['ms'])}.")
        except Exception as exc:
            self.status.setText(str(exc) or 'Could not play that.')

    def stop_playing(self) -> None:
        if self.player is not None:
            self.player.stop()

    # ------------------------------------------------------------------ export
    def export_to(self, kind: str, path: Path) -> None:
        self.save()
        meeting = self.meetings.get(self.meeting_id)
        model = export.document_model(meeting, self.content, self.work.get('approved'))
        folder = export.templates_folder(self.data_root)
        if kind == 'docx':
            export.to_docx(model, folder / export.DOCX_TEMPLATE, Path(path))
        else:
            export.to_pdf(model, folder / export.HTML_TEMPLATE, Path(path))

    def export_as(self, kind: str) -> None:
        if not self.draft_id:
            return
        title = re.sub(r'[^\w \-]', '', self.meetings.get(self.meeting_id)['title']).strip() or 'Meeting'
        suffix = '' if self.work.get('approved') else ' DRAFT'
        label = 'Word document (*.docx)' if kind == 'docx' else 'PDF (*.pdf)'
        path, _ = QFileDialog.getSaveFileName(self, 'Export the minutes', f'{title} minutes{suffix}.{kind}', label)
        if not path:
            return
        try:
            self.export_to(kind, Path(path))
        except (export.ExportError, OSError) as exc:
            tell(self, 'Export', str(exc) if isinstance(exc, export.ExportError) else 'Could not save that file.', warning=True)
            return
        self.exported = Path(path)
        self.open_btn.setVisible(True)
        self.status.setText(f'Saved {Path(path).name}. The exported file is not encrypted: store it with care.')

    def done(self, result: int) -> None:
        self.save()
        if self.player is not None:
            release = getattr(self.player, 'release', self.player.stop)
            release()
        super().done(result)
