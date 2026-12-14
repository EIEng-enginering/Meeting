"""The name, type and details of a meeting. Every detail is optional; nothing is filled in by guessing."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QPlainTextEdit, QVBoxLayout

from ..meetings import MAX_TITLE, TYPES
from .common import apply_style, note, primary


class MeetingDialog(QDialog):
    def __init__(self, parent=None, meeting: dict | None = None) -> None:
        super().__init__(parent)
        meeting = meeting or {}
        details = meeting.get('details') or {}
        self.setWindowTitle('Meeting details' if meeting else 'New meeting')
        apply_style()
        self.resize(600, 660)
        root = QVBoxLayout(self)
        root.addWidget(note('Only the name is needed. The other details go into the minutes. Attendee names are offered when you say '
                            'who is speaking in the transcript.'))
        form = QFormLayout()
        root.addLayout(form)
        self.title = QLineEdit(meeting.get('title', ''))
        self.title.setMaxLength(MAX_TITLE)
        form.addRow('Name of the meeting', self.title)
        self.kind = QComboBox()
        for key, label in TYPES.items():
            self.kind.addItem(label, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(meeting.get('type', 'TEAM'))))
        form.addRow('Type', self.kind)
        self.fields = {}
        hints = {'date': 'for example 2026-12-13 or 13 December 2026', 'place': 'room, site or online', 'attendees': 'Names, separated by commas or one per line',
                 'interests': 'Anyone with a conflict of interest, and what was done (leave empty if not asked)', 'next_meeting': 'date and place, if set',
                 'agenda': 'One item per line'}
        for key, label, long in (('date', 'Date', False), ('place', 'Place', False), ('chair', 'Chair', False), ('minute_taker', 'Minute taker', False),
                                 ('attendees', 'Attendees', True), ('apologies', 'Apologies', True), ('interests', 'Declarations of interest', True),
                                 ('agenda', 'Agenda', True), ('next_meeting', 'Next meeting', False)):
            if long:
                widget = QPlainTextEdit(details.get(key, ''))
                widget.setTabChangesFocus(True)
                widget.setMaximumHeight(120 if key == 'agenda' else 60)
            else:
                widget = QLineEdit(details.get(key, ''))
            widget.setPlaceholderText(hints.get(key, ''))
            self.fields[key] = widget
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.save_button = primary(buttons.button(QDialogButtonBox.StandardButton.Save))
        self.title.textChanged.connect(lambda text: self.save_button.setEnabled(bool(text.strip())))
        self.save_button.setEnabled(bool(self.title.text().strip()))

    def values(self) -> dict:
        details = {k: (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()) for k, w in self.fields.items()}
        return {'title': self.title.text(), 'kind': self.kind.currentData(), 'details': details}
