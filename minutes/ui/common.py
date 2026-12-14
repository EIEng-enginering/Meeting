"""Small things every window uses."""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QMessageBox


def note(text: str = '', *, bold: bool = False) -> QLabel:
    """A wrapping label that always shows its text as plain text."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if bold:
        label.setStyleSheet('font-weight:bold')
    return label


# One look for every window: a single strong button for the next thing to do, cards that group a step, quiet second lines.
# Colours other than the brand blue come from the Windows theme, so light and dark mode both work.
STYLE = """
QPushButton[primary="true"] { background: #0b5394; color: white; border: 1px solid #0b5394; border-radius: 5px; padding: 6px 16px; font-weight: 600; }
QPushButton[primary="true"]:hover { background: #1566b0; }
QPushButton[primary="true"]:pressed { background: #08406f; }
QPushButton[primary="true"]:disabled { background: palette(midlight); border-color: palette(mid); color: palette(placeholder-text); }
QFrame[card="true"] { background: palette(base); border: 1px solid palette(midlight); border-radius: 8px; }
QFrame[card="true"] QLabel { border: none; background: transparent; }
QLabel[heading="page"] { font-size: 20px; font-weight: 600; }
QLabel[heading="card"] { font-size: 14px; font-weight: 600; }
QLabel[muted="true"] { color: palette(placeholder-text); }
QLabel[strip="info"] { background: rgba(11, 83, 148, 40); border-radius: 6px; padding: 8px 10px; }
QLabel[strip="warn"] { background: #fff2cc; color: #3d2f00; border-radius: 6px; padding: 8px 10px; }
QTableView::item:selected { background: palette(highlight); color: palette(highlighted-text); }
QListWidget::item { padding: 6px 8px; border-radius: 6px; }
QListWidget::item:selected { background: rgba(11, 83, 148, 70); color: palette(text); }
"""


def apply_style() -> None:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None and app.styleSheet() != STYLE:
        app.setStyleSheet(STYLE)


def primary(button):
    button.setProperty('primary', True)
    return button


def styled(widget, **properties):
    for name, value in properties.items():
        widget.setProperty(name, value)
    return widget


def ask(parent, title: str, text: str, yes_label: str = 'Yes') -> bool:
    """A question whose buttons say what they do. Enter and Escape choose Cancel."""
    box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    yes = box.addButton(yes_label, QMessageBox.ButtonRole.AcceptRole)
    no = box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(no)
    box.exec()
    return box.clickedButton() is yes


def tell(parent, title: str, text: str, *, warning: bool = False) -> None:
    box = QMessageBox(QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Information, title, text, parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()


class Task:
    """Runs `work(task)` off the window's thread and calls `done(result, error)` back on it.
    `work` may set `task.progress` (any value) and should stop when `task.cancelled` is true."""

    def __init__(self, owner, work, done, on_progress=None) -> None:
        self.progress = None
        self.cancelled = False
        self.finished = False
        self._result, self._error, self._seen = None, None, None
        self._done, self._on_progress = done, on_progress

        def run() -> None:
            try:
                self._result = work(self)
            except Exception as exc:          # a background job must never die silently
                self._error = exc

        self._thread = threading.Thread(target=run, daemon=True)
        self._timer = QTimer(owner)
        self._timer.timeout.connect(self._poll)
        self._thread.start()
        self._timer.start(100)

    def _poll(self) -> None:
        if self._on_progress is not None and self.progress is not None and self.progress != self._seen:
            self._seen = self.progress
            self._on_progress(self._seen)
        if not self._thread.is_alive() and not self.finished:
            self.finished = True
            self._timer.stop()
            self._done(self._result, self._error)

    def cancel(self) -> None:
        self.cancelled = True

    def abandon(self) -> None:
        """The window is closing: stop listening."""
        self.cancelled = True
        self.finished = True
        self._timer.stop()
