"""Settings: the OpenAI key and model, the recording consent wording, the speech engine and the data folder."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout, QInputDialog, QLineEdit,
                               QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from .. import engine_setup, export, vault
from ..ai import keys
from ..ai.client import AIError, OpenAIClient
from ..link.server import DEFAULT_CONSENT, MAX_CONSENT_CHARS
from ..link.transcript_review import EngineSettings, ReviewError
from ..settings import PART_TOKENS_RANGE, Settings
from .common import Task, apply_style, ask, note, primary, tell


class SettingsDialog(QDialog):
    def __init__(self, data_root, parent=None, client_factory=None) -> None:
        super().__init__(parent)
        self.data_root = Path(data_root)
        self.settings = Settings(self.data_root)
        self.client_factory = client_factory or OpenAIClient
        self.task = None
        apply_style()
        self.setWindowTitle('Settings')
        self.resize(640, 620)
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)
        current = self.settings.load()

        # ------------------------------------------------------------------ AI
        page = QWidget()
        col = QVBoxLayout(page)
        col.addWidget(note('Minutes are written with your own OpenAI account. OpenAI charges your account for each request. '
                           'Your key is kept in Windows Credential Manager, never in a file. Nothing from a meeting is sent until you press '
                           'Generate and agree.'))
        self.key_state = note('', bold=True)
        col.addWidget(self.key_state)
        row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText('Paste a new API key here')
        self.save_key_btn = QPushButton('Save key')
        self.remove_key_btn = QPushButton('Remove key')
        row.addWidget(self.key_edit, 1)
        row.addWidget(self.save_key_btn)
        row.addWidget(self.remove_key_btn)
        col.addLayout(row)
        row = QHBoxLayout()
        self.model = QComboBox()
        self.model.setEditable(False)
        self.refresh_btn = QPushButton('Refresh list')
        row.addWidget(note('Model'))
        row.addWidget(self.model, 1)
        row.addWidget(self.refresh_btn)
        col.addLayout(row)
        if current['model']:
            self.model.addItem(current['model'])
        self.hide_other = QCheckBox('Hide models that are not for writing text')
        self.hide_other.setChecked(current['hide_non_text_models'])
        col.addWidget(self.hide_other)
        row = QHBoxLayout()
        self.test_btn = QPushButton('Test key')
        row.addWidget(self.test_btn)
        row.addWidget(note('Checks the key and sends the chosen model a two-word test (a tiny charge). No meeting data.'), 1)
        col.addLayout(row)
        self.ai_status = note()
        col.addWidget(self.ai_status)
        row = QHBoxLayout()
        row.addWidget(note('Summarise long meetings in parts of about this many tokens'), 1)
        self.part_tokens = QSpinBox()
        self.part_tokens.setRange(*PART_TOKENS_RANGE)
        self.part_tokens.setSingleStep(5000)
        self.part_tokens.setValue(current['part_tokens'])
        row.addWidget(self.part_tokens)
        col.addLayout(row)
        col.addWidget(note('Words to replace before anything is sent, one per line, for example:  Acme Mining = Client A'))
        self.replacements = QPlainTextEdit(current['replacements'])
        col.addWidget(self.replacements, 1)
        tabs.addTab(page, 'AI')

        # ------------------------------------------------------------------ consent wording
        page = QWidget()
        col = QVBoxLayout(page)
        col.addWidget(note('What the phone asks the person to read to the room. The step cannot be switched off: a recording cannot start until the '
                           'person ticks that everyone was told. A phone gets the new wording the next time it pairs.\n'
                           'Recording laws differ from place to place. Check what applies to you.'))
        col.addWidget(note('Before recording audio', bold=True))
        self.consent_audio = QPlainTextEdit(current['consent_audio'])
        col.addWidget(self.consent_audio, 1)
        col.addWidget(note('Before typed notes', bold=True))
        self.consent_notes = QPlainTextEdit(current['consent_notes'])
        col.addWidget(self.consent_notes, 1)
        self.consent_reset = QPushButton('Put back the standard wording')
        col.addWidget(self.consent_reset)
        tabs.addTab(page, 'Recording consent')

        # ------------------------------------------------------------------ engine and data
        page = QWidget()
        col = QVBoxLayout(page)
        box = QGroupBox('Speech engine (turns sound into words on this PC)')
        inner = QVBoxLayout(box)
        self.engine = EngineSettings(self.data_root / 'engine.json')
        self.engine_state = note(self.describe_engine())
        inner.addWidget(self.engine_state)
        row = QHBoxLayout()
        self.download_btn = QPushButton(f'Download it ({engine_setup.total_bytes() / 1e6:.0f} MB)…')
        self.choose_btn = QPushButton('Use files I already have…')
        self.stop_btn = QPushButton('Stop download')
        self.stop_btn.setEnabled(False)
        row.addWidget(self.download_btn)
        row.addWidget(self.choose_btn)
        row.addWidget(self.stop_btn)
        inner.addLayout(row)
        self.engine_progress = note()
        inner.addWidget(self.engine_progress)
        col.addWidget(box)
        box = QGroupBox('Your data')
        inner = QVBoxLayout(box)
        inner.addWidget(note(f'Meetings are kept, encrypted, in: {self.data_root}'))
        inner.addWidget(note('They can only be opened by your Windows account. Write down the recovery key and keep it somewhere safe: without it, '
                             'a new PC or a reset account cannot open them.'))
        row = QHBoxLayout()
        self.recovery_btn = QPushButton('Show recovery key…')
        self.restore_btn = QPushButton('Restore from recovery key…')
        self.folder_btn = QPushButton('Open data folder')
        for b in (self.recovery_btn, self.restore_btn, self.folder_btn):
            row.addWidget(b)
        inner.addLayout(row)
        col.addWidget(box)
        box = QGroupBox('Minutes templates (Word and PDF)')
        row = QHBoxLayout(box)
        self.templates_btn = QPushButton('Open templates folder')
        self.reset_templates_btn = QPushButton('Put back the standard templates')
        row.addWidget(self.templates_btn)
        row.addWidget(self.reset_templates_btn)
        col.addWidget(box)
        col.addStretch(1)
        tabs.addTab(page, 'Speech engine and data')

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        primary(buttons.button(QDialogButtonBox.StandardButton.Save))
        root.addWidget(buttons)

        self.save_key_btn.clicked.connect(self.save_key)
        self.remove_key_btn.clicked.connect(self.remove_key)
        self.refresh_btn.clicked.connect(self.refresh_models)
        self.test_btn.clicked.connect(self.test_key)
        self.consent_reset.clicked.connect(self.reset_consent)
        self.download_btn.clicked.connect(self.download_engine)
        self.choose_btn.clicked.connect(self.choose_engine)
        self.stop_btn.clicked.connect(lambda: self.task and self.task.cancel())
        self.recovery_btn.clicked.connect(self.show_recovery)
        self.restore_btn.clicked.connect(self.restore_recovery)
        self.folder_btn.clicked.connect(lambda: self.open_folder(self.data_root))
        self.templates_btn.clicked.connect(lambda: self.open_folder(export.templates_folder(self.data_root)))
        self.reset_templates_btn.clicked.connect(self.reset_templates)
        self.show_key_state()

    # ------------------------------------------------------------------ AI
    def describe_engine(self) -> str:
        return self.engine.describe() if self.engine.load() else 'Not set up yet. Press Download, or choose files you already have.'

    def show_key_state(self) -> None:
        self.key_state.setText(keys.describe())

    def save_key(self) -> None:
        try:
            keys.save_key(self.key_edit.text())
        except keys.KeyError_ as exc:
            self.ai_status.setText(str(exc))
            return
        self.key_edit.clear()
        self.show_key_state()
        self.ai_status.setText('Key saved.')
        self.refresh_models()

    def remove_key(self) -> None:
        if not ask(self, 'Remove key', 'Remove the saved API key from this PC?', 'Remove key'):
            return
        keys.remove_key()
        self.show_key_state()
        self.ai_status.setText('Saved key removed.' + (' The OPENAI_API_KEY environment variable is still set.' if keys.get_key()[0] else ''))

    def _busy(self, flag: bool) -> None:
        for b in (self.refresh_btn, self.test_btn, self.save_key_btn, self.remove_key_btn, self.download_btn, self.choose_btn):
            b.setEnabled(not flag)

    def _run(self, work, done, progress=None) -> None:
        self._busy(True)

        def finished(result, error) -> None:
            self._busy(False)
            self.stop_btn.setEnabled(False)
            done(result, error)

        self.task = Task(self, work, finished, progress)

    def _models(self) -> list[str]:
        key, _ = keys.get_key()
        return self.client_factory(key).list_models(text_only=self.hide_other.isChecked())

    def _fill_models(self, models: list[str]) -> None:
        chosen = self.model.currentText()
        self.model.clear()
        self.model.addItem('— choose a model —')
        self.model.addItems(models)
        index = self.model.findText(chosen)
        self.model.setCurrentIndex(index if index >= 0 else 0)

    def chosen_model(self) -> str:
        text = self.model.currentText()
        return '' if text.startswith('—') else text

    def refresh_models(self) -> None:
        self.ai_status.setText('Asking OpenAI for the models this key can use…')

        def done(models, error) -> None:
            if error is not None:
                self.ai_status.setText(str(error) if isinstance(error, AIError) else 'Could not read the list of models.')
                return
            self._fill_models(models)
            self.ai_status.setText(f'{len(models)} models. Choose one that supports structured replies, then press Test key.')

        self._run(lambda task: self._models(), done)

    def test_key(self) -> None:
        model = self.chosen_model()
        self.ai_status.setText('Testing…')

        def work(task):
            models = self._models()
            if model:
                key, _ = keys.get_key()
                self.client_factory(key).test_model(model)
            return models

        def done(models, error) -> None:
            if error is not None:
                self.ai_status.setText(str(error) if isinstance(error, AIError) else 'The test failed.')
                return
            self._fill_models(models)
            self.ai_status.setText(f'The key works and {model} answered.' if model else
                                   'OpenAI accepted the key. Choose a model and press Test key again to check credit and that model.')

        self._run(work, done)

    # ------------------------------------------------------------------ consent
    def reset_consent(self) -> None:
        self.consent_audio.setPlainText(DEFAULT_CONSENT['audio'])
        self.consent_notes.setPlainText(DEFAULT_CONSENT['notes'])

    # ------------------------------------------------------------------ engine
    def download_engine(self) -> None:
        sizes = (f"{engine_setup.ENGINE_ZIP['name']} ({engine_setup.ENGINE_ZIP['size'] / 1e6:.0f} MB, from github.com)\n"
                 f"{engine_setup.MODEL['name']} ({engine_setup.MODEL['size'] / 1e6:.0f} MB, from huggingface.co)")
        if not ask(self, 'Download the speech engine', f'Download these two files now?\n\n{sizes}\n\nBoth are free (MIT licence). Each is checked before use.', 'Download'):
            return

        def work(task):
            def progress(name, done, size):
                task.progress = f'{name}: {done / 1e6:.0f} of {size / 1e6:.0f} MB'
            binary, model = engine_setup.install(self.data_root, progress=progress, cancel=lambda: task.cancelled)
            self.engine.configure(binary, model)

        def done(result, error) -> None:
            self.engine_state.setText(self.describe_engine())
            if error is None:
                self.engine_progress.setText('The speech engine is ready.')
            else:
                expected = isinstance(error, (engine_setup.EngineSetupError, ReviewError))
                self.engine_progress.setText(str(error) if expected else 'The download failed.')

        self._run(work, done, self.engine_progress.setText)
        self.stop_btn.setEnabled(True)

    def choose_engine(self) -> None:
        binary, _ = QFileDialog.getOpenFileName(self, 'Choose the speech program (whisper-cli.exe)', '', 'whisper-cli (whisper-cli*);;All files (*)')
        if not binary:
            return
        model, _ = QFileDialog.getOpenFileName(self, 'Choose the Whisper model file (a .bin file)', '', 'Model (*.bin);;All files (*)')
        if not model:
            return
        try:
            self.engine.configure(binary, model)
        except (ReviewError, OSError) as exc:
            self.engine_progress.setText(str(exc) if isinstance(exc, ReviewError) else 'Could not read those files.')
            return
        self.engine_state.setText(self.describe_engine())
        self.engine_progress.setText('Engine set up. Its fingerprints were recorded; a changed file will be refused.')

    # ------------------------------------------------------------------ data
    def show_recovery(self) -> None:
        try:
            key = vault.for_folder(self.data_root / 'sessions').recovery_key()
        except (vault.VaultError, OSError) as exc:
            tell(self, 'Recovery key', str(exc), warning=True)
            return
        QInputDialog.getText(self, 'Recovery key', 'Write this down and keep it away from this PC.\nAnyone who has it and a copy of the data folder can read your meetings.',
                             QLineEdit.EchoMode.Normal, key)

    def restore_recovery(self) -> None:
        text, ok = QInputDialog.getText(self, 'Restore from recovery key', 'Type the recovery key:')
        if not ok or not text.strip():
            return
        if not ask(self, 'Restore', 'Replace the data key on this PC with this one? Do this only if the meetings here cannot be opened. The old key file is kept.', 'Replace key'):
            return
        try:
            vault.restore_key(self.data_root / 'sessions', text)
        except (vault.VaultError, OSError) as exc:
            tell(self, 'Restore', str(exc), warning=True)
            return
        tell(self, 'Restore', 'The key was restored. Close the program and open it again.')

    def open_folder(self, folder) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def reset_templates(self) -> None:
        if ask(self, 'Templates', 'Put back the standard templates? Your current ones are kept under another name.', 'Put back'):
            export.reset_templates(self.data_root)

    # ------------------------------------------------------------------ closing
    def accept(self) -> None:
        self.settings.save(model=self.chosen_model(), part_tokens=self.part_tokens.value(), replacements=self.replacements.toPlainText(),
                           hide_non_text_models=self.hide_other.isChecked(),
                           consent_audio=self.consent_audio.toPlainText().strip()[:MAX_CONSENT_CHARS] or DEFAULT_CONSENT['audio'],
                           consent_notes=self.consent_notes.toPlainText().strip()[:MAX_CONSENT_CHARS] or DEFAULT_CONSENT['notes'])
        super().accept()

    def done(self, result: int) -> None:
        if self.task is not None and not self.task.finished:
            self.task.abandon()
        super().done(result)
