"""Before anything goes to OpenAI: what will be sent, to which model, about how much, and the person's agreement."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from ..ai import keys
from ..ai.client import AIError, OpenAIClient
from ..ai.generate import Plan, generate
from ..ai.source import build_source
from ..meetings import Meetings
from ..minutes_store import MinutesStore
from ..settings import Settings
from .common import Task, apply_style, note, primary, styled
from .meeting_dialog import MeetingDialog


class GenerateDialog(QDialog):
    def __init__(self, data_root, meeting_id: str, parent=None, client_factory=None) -> None:
        super().__init__(parent)
        self.data_root = Path(data_root)
        self.meetings = Meetings(self.data_root)
        self.meeting_id = meeting_id
        self.settings = Settings(self.data_root)
        self.store = MinutesStore(self.data_root, meeting_id)
        self.client_factory = client_factory or OpenAIClient
        self.task = None
        self.plan = None
        self.draft_id = None
        self.setWindowTitle('Write minutes with AI')
        apply_style()
        self.resize(820, 760)
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        self.heading = note('', bold=True)
        self.details_btn = QPushButton('Meeting details…')
        row.addWidget(self.heading, 1)
        row.addWidget(self.details_btn)
        root.addLayout(row)
        self.warnings = note()
        styled(self.warnings, strip='warn')
        root.addWidget(self.warnings)
        root.addWidget(note('Words to replace before sending, one per line (Real name = Stand-in). The real words are put back in the minutes on this PC.'))
        self.replacements = QPlainTextEdit(self.settings.load()['replacements'])
        self.replacements.setMaximumHeight(80)
        self.replacements.setPlaceholderText('Leave empty to send the words as they are. Example:  Acme Mining = Client A')
        root.addWidget(self.replacements)
        self.summary = note()
        root.addWidget(self.summary)
        root.addWidget(QLabel('This is the text that will be sent:'))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        root.addWidget(self.preview, 1)
        self.agree = QCheckBox('I agree to send this text to OpenAI using my key, and to pay what OpenAI charges for it')
        root.addWidget(self.agree)
        self.status = note()
        root.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.generate_btn = primary(QPushButton('Generate'))
        self.stop_btn = QPushButton('Stop')
        self.close_btn = QPushButton('Close')
        for b in (self.generate_btn, self.stop_btn, self.close_btn):
            row.addWidget(b)
        root.addLayout(row)

        self.details_btn.clicked.connect(self.edit_details)
        self.replacements.textChanged.connect(self.rebuild)
        self.agree.toggled.connect(self.update_buttons)
        self.generate_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.stop)
        self.close_btn.clicked.connect(self.reject)
        self.source = build_source(self.data_root, meeting_id)
        self.rebuild()

    def rebuild(self) -> None:
        self.agree.setChecked(False)          # agreement is for exactly the text shown
        settings = self.settings.load()
        meeting = self.meetings.get(self.meeting_id)
        self.model = settings['model']
        self.heading.setText(meeting['title'])
        try:
            self.plan = Plan(meeting, self.source, self.replacements.toPlainText(), settings['part_tokens'])
        except AIError as exc:
            self.plan = None
            self.preview.setPlainText('')
            self.summary.setText(str(exc))
            self.warnings.setText('\n'.join(self.source['warnings']))
            self.warnings.setVisible(bool(self.source['warnings']))
            self.update_buttons()
            return
        self.warnings.setText('\n'.join(self.plan.warnings))
        self.warnings.setVisible(bool(self.plan.warnings))
        self.preview.setPlainText(self.plan.preview())
        parts = len(self.plan.inputs)
        self.summary.setText(f"Model: {self.model or 'none chosen (open Settings)'}.  About {self.plan.tokens:,} tokens of text to send, in {self.plan.requests} request(s)"
                             + (f' ({parts} parts and one to combine them)' if parts > 1 else '')
                             + ', plus the reply. OpenAI charges your account; the price depends on the model, so check it on the OpenAI website. '
                             'Audio is not sent.\n' + keys.describe())
        self.update_buttons()

    def update_buttons(self) -> None:
        busy = self.task is not None and not self.task.finished
        ready = self.plan is not None and bool(self.model) and bool(keys.get_key()[0])
        self.generate_btn.setEnabled(not busy and ready and self.agree.isChecked())
        self.stop_btn.setEnabled(busy)
        for widget in (self.replacements, self.details_btn, self.agree, self.close_btn):
            widget.setEnabled(not busy)

    def edit_details(self) -> None:
        dialog = MeetingDialog(self, self.meetings.get(self.meeting_id))
        if dialog.exec():
            values = dialog.values()
            self.meetings.update(self.meeting_id, title=values['title'], kind=values['kind'], details=values['details'])
            self.rebuild()

    def start(self) -> None:
        if self.plan is None or not self.agree.isChecked():
            return
        plan, model, store = self.plan, self.model, self.store
        key, _ = keys.get_key()

        def work(task):
            def progress(step, total):
                task.progress = f'Request {step} of {total}: waiting for OpenAI… (this can take several minutes)'
            draft = generate(self.client_factory(key), model, plan, cache=store.parts(), save_cache=store.save_parts,
                             progress=progress, cancel=lambda: task.cancelled)
            return store.add_draft(draft)

        def done(draft_id, error) -> None:
            self.update_buttons()
            if error is None:
                self.draft_id = draft_id
                self.accept()
                return
            self.status.setText((str(error) if isinstance(error, AIError) else f'Could not write the minutes ({type(error).__name__}).')
                                + ('' if getattr(error, 'kind', '') == 'cancelled' else ' Finished parts are kept: press Generate to retry.'))

        self.status.setText('Sending…')
        self.task = Task(self, work, done, self.status.setText)
        self.update_buttons()

    def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            self.status.setText('Stopping after the request now in progress…')

    def done(self, result: int) -> None:
        if self.task is not None and not self.task.finished:
            self.task.cancel()
            self.status.setText('Stopping after the request now in progress…')
            return
        super().done(result)
