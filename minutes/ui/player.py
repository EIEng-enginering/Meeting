"""Plays recorded pieces in order. The pieces are encrypted on disk, so each is decrypted into memory and never written out."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer


class QtPlayer:
    def __init__(self) -> None:
        self.player = QMediaPlayer()
        self.output = QAudioOutput()
        self.player.setAudioOutput(self.output)
        self.read = None                     # turns a stored file into its sound; set by the window before play()
        self.files: list[str] = []
        self.index = 0
        self.buffer: QBuffer | None = None
        self.pending: int | None = None      # D-17: a position set before the file is loaded is silently dropped, so keep it until it is
        self.player.mediaStatusChanged.connect(self._status)

    def _load(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        data = (self.read or (lambda p: Path(p).read_bytes()))(self.files[self.index])
        self.buffer = QBuffer()
        self.buffer.setData(QByteArray(data))
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.buffer, QUrl('piece.wav'))

    def play(self, files, position_ms) -> None:
        self.files, self.index = list(files), 0
        self.pending = int(position_ms)
        self._load()
        self.player.play()

    def _seek(self) -> None:
        if self.pending is not None:
            position, self.pending = self.pending, None
            self.player.setPosition(position)

    def _status(self, status) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferingMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._seek()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self.pending is None and self.index + 1 < len(self.files):
            self.index += 1
            self._load()
            self.player.play()

    def stop(self) -> None:
        self.pending = None
        self.player.stop()

    def release(self) -> None:
        self.stop()
        self.player.setSource(QUrl())
        self.buffer = None
