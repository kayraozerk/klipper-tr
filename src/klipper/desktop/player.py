"""Source-relative playback and the candidate strip."""

from argparse import ArgumentTypeError
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from klipper.cli.session import _section
from klipper.domain import Range

from . import strings as tr

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
except ImportError:
    QMediaPlayer = None


def clock(ms: int) -> str:
    """Format a source time, including hours in long recordings."""
    minutes, seconds = divmod(ms // 1000, 60)
    return f"{minutes:02}:{seconds:02}"


class Timeline(QWidget):
    """Scale clickable candidate blocks to the source duration."""

    selected = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.intervals: list[Range] = []
        self.duration = 1
        self.index = -1

    def blocks(self) -> list[QRect]:
        scale = self.width() / self.duration
        return [
            QRect(
                min(int(span.start_ms * scale), self.width() - 24),
                4,
                max(24, int((span.end_ms - span.start_ms) * scale)),
                32,
            )
            for span in self.intervals
        ]

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#242a35"))
        for i, rect in enumerate(self.blocks()):
            painter.fillRect(rect, QColor("#68e3c1" if i == self.index else "#91a7cc"))
            painter.setPen(QColor("#0d1721"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(i + 1))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        for i, rect in enumerate(self.blocks()):
            if rect.contains(event.position().toPoint()):
                self.selected.emit(i)
                break


class Portrait(QWidget):
    """Letterbox source playback on a fixed 9:16 canvas."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(144, 256)
        self.video = QVideoWidget(self) if QMediaPlayer else QLabel(tr.NO_MEDIA, self)
        self.video.setStyleSheet("background: black")

    def resizeEvent(self, event: QResizeEvent) -> None:
        width = min(self.width(), self.height() * 9 // 16)
        height = width * 16 // 9
        self.video.setGeometry(
            (self.width() - width) // 2, (self.height() - height) // 2, width, height
        )


class Player(QWidget):
    """Play only the selected half-open interval, even after an async load."""

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        self.canvas = Portrait()
        layout.addWidget(self.canvas, 1)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.label)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self.seek)
        layout.addWidget(self.slider)
        row = QHBoxLayout()
        for label, tip, callback in [
            (tr.BACK, tr.BACK_TIP, lambda: self.jump(-5000)),
            (tr.PLAY, tr.PLAY_TIP, self.toggle),
            (tr.FORWARD, tr.FORWARD_TIP, lambda: self.jump(5000)),
        ]:
            button = QPushButton(label)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.start = self.end = self.position = 0
        self.pending = False
        self.media = QMediaPlayer(self) if QMediaPlayer else None
        if self.media:
            self.audio = QAudioOutput(self)
            self.media.setAudioOutput(self.audio)
            self.media.setVideoOutput(self.canvas.video)
            self.media.mediaStatusChanged.connect(self._status)
            self.media.positionChanged.connect(self._position)
            self.media.errorOccurred.connect(lambda: self.label.setText(tr.PLAY_ERROR))

    def load(
        self, path: Path, start: int = 0, end: int = 0, *, play: bool = False
    ) -> None:
        """Use an end of zero for a complete rendered file."""
        self.pause()
        self.start, self.end = start, end
        self.position = start
        self.pending = play
        if not self.media:
            return
        url = QUrl.fromLocalFile(str(path.absolute()))
        if url != self.media.source():
            self.media.setSource(url)
        elif self.media.mediaStatus() != QMediaPlayer.MediaStatus.LoadingMedia:
            self._ready()
        self._display()

    def _status(self, status: "QMediaPlayer.MediaStatus") -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._ready()

    def _ready(self) -> None:
        if not self.end:
            self.end = self.media.duration()
        self.media.setPosition(self.position)
        self._display()
        if self.pending:
            self.pending = False
            self.media.play()

    def _display(self) -> None:
        self.slider.setRange(self.start, self.end or self.start)
        self.slider.setValue(self.position)
        self.label.setText(f"{clock(self.position)}   /   {clock(self.end)}")

    def _position(self, ms: int) -> None:
        if self.media.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia:
            return
        if self.end and ms >= self.end:
            self.pause()
            ms = self.end
        self.position = max(self.start, ms)
        self._display()

    def seek(self, ms: int) -> None:
        self.position = max(self.start, min(ms, self.end))
        if self.media:
            self.media.setPosition(self.position)
        self._display()

    def jump(self, delta: int) -> None:
        self.seek(self.position + delta)

    def toggle(self) -> None:
        if self.media and self.media.isPlaying():
            self.pause()
        elif self.media:
            if self.position >= self.end:
                self.seek(self.start)
            if self.media.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia:
                self.pending = True
            else:
                self.media.play()

    def pause(self) -> None:
        self.pending = False
        if self.media:
            self.media.pause()


class SectionBar(QWidget):
    """Pick a guest section before init. The CLI still validates exact bounds."""

    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(26)
        self.setToolTip(tr.SECTION_NOTE)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.hide()
        self.duration = 0
        self.handle = 0
        self.media = QMediaPlayer(self) if QMediaPlayer else None
        if self.media:
            self.media.durationChanged.connect(self.reset)

    def inspect(self, path: Path) -> None:
        """Obtain duration asynchronously without decoding the whole recording."""
        if self.media:
            self.media.setSource(QUrl.fromLocalFile(str(path)))
            self.reset(self.media.duration())

    def sync_text(self, text: str) -> None:
        """Reflect valid typed intervals without rewriting partial input."""
        try:
            section = _section(text)
        except (ValueError, ArgumentTypeError):
            self.reset(self.duration)
        else:
            if section.end_ms <= self.duration:
                self.bounds = [section.start_ms, section.end_ms]
                self.update()

    def reset(self, duration: int) -> None:
        self.duration = duration
        self.bounds = [0, duration]
        self.setVisible(duration > 0)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.duration:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(8, 10, self.width() - 16, 6, QColor("#343f50"))
        lo, hi = [
            8 + round(ms * (self.width() - 16) / self.duration) for ms in self.bounds
        ]
        painter.fillRect(lo, 10, hi - lo, 6, QColor("#68e3c1"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#d7fff4"))
        for x in (lo, hi):
            painter.drawEllipse(x - 7, 4, 14, 18)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        ms = self._time(event)
        self.handle = int(ms > sum(self.bounds) / 2)
        self.mouseMoveEvent(event)

    def _time(self, event: QMouseEvent) -> int:
        return round(
            (event.position().x() - 8) * self.duration / max(1, self.width() - 16)
        )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        ms = self._time(event)
        if self.handle:
            self.bounds[1] = min(self.duration, max(self.bounds[0] + 1, ms))
        else:
            self.bounds[0] = max(0, min(self.bounds[1] - 1, ms))
        self.changed.emit("-".join(f"{clock(t)}.{t % 1000:03}" for t in self.bounds))
        self.update()
