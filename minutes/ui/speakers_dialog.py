"""Who is speaking: choose, for each person, a line where they are talking. Accepting saves those choices; the transcript window then
matches the other lines. Every name is confirmed here by a person: introductions found in the words are only offered."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QVBoxLayout, QWidget)

from .. import engine_setup
from ..link import speakers
from ..link.transcript_review import ReviewError
from ..link.transcript_store import clean_name
from .common import Task, apply_style, ask, note, primary, styled, tell


def _stamp(ms: int) -> str:
    s = int(ms) // 1000
    return f'{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}'


class SpeakersDialog(QDialog):
    def __init__(self, review, session_id: str, play=None, parent=None) -> None:
        super().__init__(parent)
        self.review, self.session_id, self.play = review, session_id, play
        self.task = None
        self.removed: list[str] = []
        apply_style()
        self.setWindowTitle('Who is speaking?')
        self.resize(880, 520)
        root = QVBoxLayout(self)
        root.addWidget(note('At the start of the meeting, ask each person to say their name and a sentence or two. Then, for each person, choose a '
                            'line where they are talking and press Play to make sure it is them. The program finds their other lines by voice. Add everyone who '
                            'speaks: somebody left off this list can be given another person\'s name.'))
        self.problem_row = styled(QWidget(), strip='warn')
        row = QHBoxLayout(self.problem_row)
        self.problem_text = note('')
        self.download_btn = QPushButton('Download the voice model')
        row.addWidget(self.problem_text, 1)
        row.addWidget(self.download_btn)
        root.addWidget(self.problem_row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Name', 'A line where they are talking', '', ''])
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 200), (2, 80), (3, 100)):
            self.table.setColumnWidth(column, width)
        root.addWidget(self.table, 1)
        add_row = QHBoxLayout()
        self.add_btn = QPushButton('Add a person')
        add_row.addWidget(self.add_btn)
        add_row.addStretch(1)
        root.addLayout(add_row)
        root.addWidget(note('Names are matched by voice on this PC only. They can be wrong, and you can change the name on any line. '
                            'No recording of a voice print is kept.'))
        buttons = QDialogButtonBox()
        self.ok_btn = primary(buttons.addButton('Name the speakers', QDialogButtonBox.ButtonRole.AcceptRole))
        buttons.addButton('Cancel', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.add_btn.clicked.connect(lambda: self.add_person())
        self.download_btn.clicked.connect(self.download)
        self.fill()
        self.show_problem()

    # ------------------------------------------------------------------------------------------------ filling
    def fill(self) -> None:
        items = self.review.timeline(self.session_id)
        spoken = [i for i in items if i['kind'] == 'SEGMENT' and i['text'].strip() and 'NON_SPEECH_MARKER' not in i['flags']]
        self.lines = spoken
        self.attendees = self.review.attendee_names()
        chosen: dict = {}
        for sample in self.review.speaker_samples():
            if sample['name']:
                chosen.setdefault(sample['name'], sample)
        for name, sample in chosen.items():
            line = None
            if sample['session_id'] == self.session_id:
                line = next((i for i in spoken if i['start_ms'] == sample['start_ms']), None)
            self.add_person(name, line, original=name)
        used = {name.lower() for name in chosen}
        for name, line in speakers.suggestions(spoken, self.attendees):
            if name.lower() not in used:
                self.add_person(name, line)
                used.add(name.lower())
        while self.table.rowCount() < 2:
            self.add_person()

    def add_person(self, name: str = '', line: dict | None = None, *, original: str = '') -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        who = QComboBox()
        who.setEditable(True)
        who.addItems(self.attendees)
        who.setCurrentText(name)
        who.lineEdit().setPlaceholderText('Name')
        who.setProperty('original', original)
        where = QComboBox()
        where.addItem('Already chosen (keep it)' if original else 'Choose a line…', None)
        early = [i for i in self.lines if i['start_ms'] <= speakers.INTRODUCTIONS_WITHIN_MS]
        if line is not None and line not in early:
            early.append(line)
        for item in early:
            text = ' '.join(item['text'].split())
            where.addItem(f"{_stamp(item['start_ms'])}  {text[:90] + ('…' if len(text) > 90 else '')}", (item['start_ms'], max(item['end_ms'], item['start_ms'] + 1)))
            if item is line:
                where.setCurrentIndex(where.count() - 1)
        where.setProperty('first', where.currentIndex())
        listen = QPushButton('Play')
        listen.setAutoDefault(False)
        remove = QPushButton('Remove')
        remove.setAutoDefault(False)
        listen.clicked.connect(lambda _=False, box=where: self.listen(box))
        remove.clicked.connect(lambda _=False, box=who: self.remove_person(box))
        for column, widget in enumerate((who, where, listen, remove)):
            self.table.setCellWidget(row, column, widget)

    def rows(self):
        return [(self.table.cellWidget(r, 0), self.table.cellWidget(r, 1)) for r in range(self.table.rowCount())]

    def listen(self, where: QComboBox) -> None:
        span = where.currentData()
        if span and self.play is not None:
            self.play(self.session_id, span[0])

    def remove_person(self, who: QComboBox) -> None:
        for row, (box, _) in enumerate(self.rows()):
            if box is who:
                original = box.property('original')
                if original:
                    self.removed.append(original)
                self.table.removeRow(row)
                return

    # ------------------------------------------------------------------------------------------------ the voice model
    def show_problem(self) -> None:
        why = self.review.speaker_problem()
        self.problem_row.setVisible(bool(why))
        self.problem_text.setText(why or '')
        self.download_btn.setVisible(bool(why) and 'downloaded' in why)
        self.ok_btn.setEnabled(not why)

    def download(self) -> None:
        item = engine_setup.SPEAKER
        if not ask(self, 'Download the voice model',
                   f"Download {item['name']} ({item['size'] / 1e6:.0f} MB, from github.com)?\n\nFree (CC BY 4.0). It is checked before use.", 'Download'):
            return
        data_root = self.review.data_root()

        def work(task):
            def progress(_name, done, size):
                task.progress = f'Downloading: {done / 1e6:.0f} of {size / 1e6:.0f} MB'
            engine_setup.install_speaker(data_root, progress=progress, cancel=lambda: task.cancelled)

        def done(_result, error) -> None:
            self.show_problem()
            if error is not None:
                self.problem_text.setText(str(error) if isinstance(error, engine_setup.EngineSetupError) else 'The download failed.')

        self.download_btn.setEnabled(False)
        self.task = Task(self, work, done, self.problem_text.setText)

    # ------------------------------------------------------------------------------------------------ saving
    def accept(self) -> None:
        people, spans = [], []
        for who, where in self.rows():
            name, original, span = clean_name(who.currentText()), who.property('original'), where.currentData()
            changed = span is not None and (not original or where.currentIndex() != where.property('first'))
            if not name:
                if original or span is not None:
                    tell(self, 'Who is speaking?', 'Type a name for each person, or press Remove.')
                    return
                continue
            if not original and span is None:
                tell(self, 'Who is speaking?', f'Choose a line where {name} is talking, or press Remove.')
                return
            if changed:
                spans.append(tuple(span))
            people.append((name, original, tuple(span) if changed else None))
        if len(spans) != len(set(spans)):
            tell(self, 'Who is speaking?', 'Two people have the same line. Choose a different line for one of them.')
            return
        if len({name for name, _, _ in people}) < 2:
            tell(self, 'Who is speaking?', 'Name at least two people, each with a different name.')
            return
        try:
            for name in self.removed:
                self.review.remove_speaker(name)
            for name, original, span in people:
                if original and name != original:
                    self.review.rename_speaker(original, name)
                if span is not None:
                    self.review.set_speaker(self.session_id, span[0], span[1], name)
        except ReviewError as exc:
            tell(self, 'Who is speaking?', str(exc), warning=True)
            return
        super().accept()

    def done(self, result: int) -> None:
        if self.task is not None:
            self.task.abandon()
        super().done(result)
