"""Correct the time, captions and framing of one candidate through `klipper edit`."""

import time
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from klipper import application
from klipper.application import editing
from klipper.application.framing import snapped
from klipper.application.framing import still as source_still
from klipper.captions.style import BOTTOM, HEIGHT, LEFT, RIGHT, TOP, WIDTH
from klipper.cli.session import replace_arguments
from klipper.domain import NormalizedRect, Range, Word
from klipper.media import MediaError

from . import strings as tr
from .forms import choose_path
from .player import Player, clock
from .review import fill_templates, media_format, proof_ok
from .theme import button, label

_CONTEXT_MS = 30_000
_ERRORS = (OSError, ValueError, RuntimeError, MediaError)


def precise(ms: int) -> str:
    """Show a boundary with milliseconds."""
    return f"{clock(ms)}.{ms % 1000:03}"


def seconds(ms: int) -> str:
    """Format a source time exactly as the CLI's clock parser expects."""
    return f"{ms // 1000}.{ms % 1000:03}"


class Words(QPlainTextEdit):
    """Transcript around the clip. A click reports a word and where it was hit."""

    picked = Signal(int, float, bool)

    def __init__(self) -> None:
        super().__init__(readOnly=True)
        self.setObjectName("words")
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.spans: list[tuple[int, int, int]] = []

    def show_words(
        self, words: list[Word], inside: Range, sentence_ends: set[str]
    ) -> None:
        """Lay out nearby words with sentence breaks and highlight the clip."""
        parts: list[str] = []
        self.spans = []
        offset = 0
        for index, word in enumerate(words):
            if word.range.end_ms < inside.start_ms - _CONTEXT_MS:
                continue
            if word.range.start_ms > inside.end_ms + _CONTEXT_MS:
                break
            text = word.text.strip() or "…"
            self.spans.append((offset, offset + len(text), index))
            separator = "\n" if word.id in sentence_ends else " "
            parts.append(text + separator)
            offset += len(text) + 1
        self.setPlainText("".join(parts))
        marked = QTextCharFormat()
        marked.setBackground(QColor("#24453f"))
        marked.setForeground(QColor("#d7fff4"))
        first = None
        for begin, end, index in self.spans:
            span = words[index].range
            if inside.start_ms <= span.start_ms and span.end_ms <= inside.end_ms:
                cursor = QTextCursor(self.document())
                cursor.setPosition(begin)
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(marked)
                first = begin if first is None else first
        if first is not None:
            cursor = QTextCursor(self.document())
            cursor.setPosition(first)
            self.setTextCursor(cursor)
            self.centerCursor()

    def point(self, index: int, fraction: float = 0.5) -> QPoint:
        """Return the viewport position of a word, for keyboard-free testing."""
        for begin, end, word in self.spans:
            if word == index:
                cursor = QTextCursor(self.document())
                cursor.setPosition(begin + round((end - begin) * fraction))
                return self.cursorRect(cursor).center()
        raise ValueError(index)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = self.cursorForPosition(event.position().toPoint()).position()
        for begin, end, index in self.spans:
            if begin <= position <= end:
                alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
                self.picked.emit(index, (position - begin) / max(1, end - begin), alt)
                return


Rect = tuple[float, float, float, float]


def rect_text(rect: Rect) -> str:
    """Format a normalized rectangle exactly as `klipper edit` parses it."""
    x, y, w, h = (round(v, 6) for v in rect)
    w, h = min(w, 1.0), min(h, 1.0)
    return f"{min(x, 1 - w):.6f},{min(y, 1 - h):.6f},{w:.6f},{h:.6f}"


def snap_crop(rect: NormalizedRect, width: int, height: int) -> Rect:
    """Round a crop exactly as the render does (framing.snap)."""
    shown = snapped(rect, width, height)
    return shown.x, shown.y, shown.width, shown.height


def _contains(outer: Rect, inner: Rect) -> bool:
    e = 1e-6
    return (
        outer[0] - e <= inner[0]
        and outer[1] - e <= inner[1]
        and inner[0] + inner[2] <= outer[0] + outer[2] + e
        and inner[1] + inner[3] <= outer[1] + outer[3] + e
    )


class SourceView(QWidget):
    """A source frame with a draggable 9:16 crop and drawn protected regions."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(320, 180)
        self.setMouseTracking(True)
        self.pixmap: QPixmap | None = None
        self.source = (16, 9)
        self.crop: Rect | None = None
        self.regions: list[Rect] = []
        self.band: float | None = None
        self.drawing = False
        self._grab: tuple[float, float] | None = None
        self._start: tuple[float, float] | None = None
        self._draft: Rect | None = None

    def image(self) -> QRectF:
        """Return the widget rectangle the oriented source is drawn into."""
        width, height = self.source
        scale = min(self.width() / width, self.height() / height)
        w, h = width * scale, height * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def norm(self, point: QPointF) -> tuple[float, float]:
        area = self.image()
        x = (point.x() - area.left()) / max(1.0, area.width())
        y = (point.y() - area.top()) / max(1.0, area.height())
        return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))

    def at(self, x: float, y: float) -> QPointF:
        """Return the widget position of a normalized source point."""
        area = self.image()
        return QPointF(area.left() + x * area.width(), area.top() + y * area.height())

    def box(self, rect: Rect) -> QRectF:
        area = self.image()
        x, y, w, h = rect
        return QRectF(
            area.left() + x * area.width(),
            area.top() + y * area.height(),
            w * area.width(),
            h * area.height(),
        )

    def resize_crop(self, factor: float) -> None:
        """Scale the crop around its centre on the render's even-pixel grid."""
        if self.crop is None:
            return
        x, y, w, h = self.crop
        width, height = self.source
        new_h = min(1.0, h * factor)
        new_w = min(1.0, new_h * height * 9 / 16 / width)
        cx, cy = x + w / 2, y + h / 2
        rect = NormalizedRect(
            x=min(1 - new_w, max(0.0, cx - new_w / 2)),
            y=min(1 - new_h, max(0.0, cy - new_h / 2)),
            width=new_w,
            height=new_h,
        )
        self.crop = snap_crop(rect, width, height)
        self.update()
        self.changed.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.image()
        if self.pixmap is not None:
            painter.drawPixmap(area, self.pixmap, QRectF(self.pixmap.rect()))
        else:
            painter.fillRect(area, QColor("#36557a"))
        if self.band is not None:
            painter.setPen(QPen(QColor("#ffbd80"), 1.5, Qt.PenStyle.DashLine))
            top = self.at(0, self.band)
            painter.drawLine(top, self.at(1, self.band))
            painter.drawText(top + QPointF(6, -4), tr.LOWER_THIRD)
        if self.crop is not None:
            shade = QColor(0, 0, 0, 150)
            inside = self.box(self.crop)
            for part in (
                QRectF(
                    area.left(), area.top(), inside.left() - area.left(), area.height()
                ),
                QRectF(
                    inside.right(),
                    area.top(),
                    area.right() - inside.right(),
                    area.height(),
                ),
            ):
                painter.fillRect(part, shade)
            painter.setPen(QPen(QColor("#68e3c1"), 2))
            painter.drawRect(inside)
        for rect in [*self.regions, *([self._draft] if self._draft else [])]:
            cut = self.crop is not None and not _contains(self.crop, rect)
            color = QColor("#ff6b6b" if cut else "#ffd166")
            fill = QColor(color)
            fill.setAlpha(60)
            painter.fillRect(self.box(rect), fill)
            painter.setPen(QPen(color, 2))
            painter.drawRect(self.box(rect))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        x, y = self.norm(event.position())
        if self.drawing:
            self._start = (x, y)
        elif self.crop is not None and self.box(self.crop).contains(event.position()):
            self._grab = (x - self.crop[0], y - self.crop[1])

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x, y = self.norm(event.position())
        if self._start is not None:
            sx, sy = self._start
            self._draft = (min(sx, x), min(sy, y), abs(x - sx), abs(y - sy))
            self.update()
        elif self._grab is not None and self.crop is not None:
            _, _, w, h = self.crop
            gx, gy = self._grab
            self.crop = (
                min(1 - w, max(0.0, x - gx)),
                min(1 - h, max(0.0, y - gy)),
                w,
                h,
            )
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._start is not None:
            self.mouseMoveEvent(event)
            draft, self._draft, self._start = self._draft, None, None
            if draft is not None and draft[2] > 0.01 and draft[3] > 0.01:
                self.regions.append(draft)
                self.changed.emit()
            self.update()
        elif self._grab is not None:
            self.mouseMoveEvent(event)
            self._grab = None
            self.changed.emit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.resize_crop(1.05 if event.angleDelta().y() > 0 else 1 / 1.05)


class Frame(QWidget):
    """The 9:16 canvas with the picture, Reels safe area and caption line."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(180, 320)
        self.source = (16, 9)
        self.anchor = HEIGHT * 3 // 4
        self.pixmap: QPixmap | None = None
        self.crop: Rect | None = None
        self.regions: list[Rect] = []
        self.fallback = False

    def show_source(self, width: int, height: int, anchor: int) -> None:
        """Use the display size (square pixels, autorotated) the render uses."""
        self.source = (width, height)
        self.anchor = anchor
        self.update()

    def show_framing(
        self, pixmap: QPixmap | None, crop: Rect | None, regions: list[Rect]
    ) -> None:
        """Show the picture as it will be rendered; a cut region forces fit."""
        self.pixmap = pixmap
        self.fallback = crop is not None and not all(
            _contains(crop, region) for region in regions
        )
        self.crop = None if self.fallback else crop
        self.regions = regions
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        height = min(self.height(), self.width() * 16 / 9)
        scale = height / HEIGHT
        left = (self.width() - WIDTH * scale) / 2
        top = (self.height() - height) / 2

        def box(x: float, y: float, w: float, h: float) -> QRectF:
            return QRectF(left + x * scale, top + y * scale, w * scale, h * scale)

        painter.fillRect(box(0, 0, WIDTH, HEIGHT), QColor("#000000"))
        width, high = self.source
        cx, cy, cw, ch = self.crop or (0.0, 0.0, 1.0, 1.0)
        if self.crop is not None:
            target = box(0, 0, WIDTH, HEIGHT)  # the render scales a crop to fill
        else:
            fit = min(WIDTH / width, HEIGHT / high)
            w, h = width * fit, high * fit
            target = box((WIDTH - w) / 2, (HEIGHT - h) / 2, w, h)
        if self.pixmap is not None:
            pw, ph = self.pixmap.width(), self.pixmap.height()
            painter.drawPixmap(
                target, self.pixmap, QRectF(cx * pw, cy * ph, cw * pw, ch * ph)
            )
        else:
            painter.fillRect(target, "#36557a")
        painter.setPen(QColor("#d7e5f5"))
        if self.pixmap is None or self.fallback:
            painter.drawText(
                target,
                Qt.AlignmentFlag.AlignCenter,
                tr.FALLBACK_PREVIEW if self.fallback else tr.FIT,
            )
        for x, y, rw, rh in self.regions:
            painter.setPen(QPen(QColor("#ffd166"), 1.5))
            painter.drawRect(
                QRectF(
                    target.left() + (x - cx) / cw * target.width(),
                    target.top() + (y - cy) / ch * target.height(),
                    rw / cw * target.width(),
                    rh / ch * target.height(),
                ).intersected(box(0, 0, WIDTH, HEIGHT))
            )
        pen = QPen(QColor("#68e3c1"), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRect(box(LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP))
        painter.setPen(QPen(QColor("#ffbd80"), 2))
        y = top + self.anchor * scale
        painter.drawLine(
            int(left + LEFT * scale), int(y), int(left + RIGHT * scale), int(y)
        )
        painter.drawText(
            box(LEFT, self.anchor - 90, RIGHT - LEFT, 80),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
            tr.CAPTIONS,
        )


class Editor(QWidget):
    """Every control runs a CLI command; this page only reads project state."""

    run = Signal(list, list)
    message = Signal(str)
    back = Signal()

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self.folder: Path | None = None
        self.candidate_id = ""
        self.state: editing.State | None = None
        self.stale = False
        self.edits = 0
        self.opened = time.monotonic()
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.heading = label(tr.EDIT, "title")
        top.addWidget(self.heading, 1)
        self.revision = label("", "quiet")
        top.addWidget(self.revision)
        self.badge = label("", "alert")
        top.addWidget(self.badge)
        layout.addLayout(top)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._time_tab(), tr.TIME)
        self.tabs.addTab(self._caption_tab(), tr.CAPTIONS)
        self.tabs.addTab(self._frame_tab(), tr.FRAMING)
        body.addWidget(self.tabs, 3)
        right = QVBoxLayout()
        body.addLayout(right, 2)
        right.addWidget(label(tr.PREVIEW, "quiet"))
        self.player = Player()
        right.addWidget(self.player, 1)
        row = QHBoxLayout()
        self.quick = button(tr.QUICK, self.quick_proof)
        self.approve = button(tr.APPROVE, self.full_proof)
        row.addWidget(self.quick)
        row.addWidget(self.approve)
        right.addLayout(row)
        self.quick_auto = QCheckBox(tr.QUICK_AUTO)
        self.quick_auto.setChecked(self.settings.value("editor/quick", True, type=bool))
        self.quick_auto.toggled.connect(
            lambda on: self.settings.setValue("editor/quick", on)
        )
        right.addWidget(self.quick_auto)
        self.format = label("", "quiet")
        right.addWidget(self.format)
        self.export = button(tr.EXPORT_E, self.export_dialog, "primary")
        self.export.setToolTip(tr.EXPORT_TIP)
        right.addWidget(self.export)
        right.addWidget(button(tr.BACK_TO_REVIEW, self.back.emit))
        for key, flag, delta in (
            ("[", "--start-word", "-1"),
            ("]", "--start-word", "1"),
            ("{", "--end-word", "-1"),
            ("}", "--end-word", "1"),
        ):
            QShortcut(
                QKeySequence(key),
                self,
                activated=lambda f=flag, d=delta: self.edit(f, d),
            )

    def _time_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.start_label = label("")
        self.end_label = label("")
        for title, flag in (
            (self.start_label, "--start-word"),
            (self.end_label, "--end-word"),
        ):
            row = QHBoxLayout()
            row.addWidget(title, 1)
            row.addWidget(
                button(tr.LESS_WORD, lambda checked=False, f=flag: self.edit(f, "-1"))
            )
            row.addWidget(
                button(tr.MORE_WORD, lambda checked=False, f=flag: self.edit(f, "1"))
            )
            layout.addLayout(row)
        self.less_start, self.more_start = (
            layout.itemAt(0).layout().itemAt(i).widget() for i in (1, 2)
        )
        self.less_end, self.more_end = (
            layout.itemAt(1).layout().itemAt(i).widget() for i in (1, 2)
        )
        self.duration = label("")
        layout.addWidget(self.duration)
        self.warnings = label("", "alert")
        layout.addWidget(self.warnings)
        choice = QHBoxLayout()
        choice.addWidget(label(tr.CLICK_SETS, "quiet"))
        self.click_start = QRadioButton(tr.CLICK_START)
        self.click_end = QRadioButton(tr.CLICK_END)
        self.click_start.setChecked(True)
        group = QButtonGroup(page)
        for radio in (self.click_start, self.click_end):
            group.addButton(radio)
            choice.addWidget(radio)
        self.sentence = QCheckBox(tr.SENTENCE_SNAP)
        choice.addWidget(self.sentence)
        choice.addStretch()
        layout.addLayout(choice)
        layout.addWidget(label(tr.CLICK_HINT, "quiet"))
        self.words = Words()
        self.words.picked.connect(self.pick)
        layout.addWidget(self.words, 1)
        return page

    def _caption_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        row.addWidget(label(tr.TEMPLATE, "quiet"))
        self.template = QComboBox()
        fill_templates(self.template)
        self.template.activated.connect(self.choose_template)
        row.addWidget(self.template)
        self.mode = label("", "quiet")
        row.addWidget(self.mode, 1)
        layout.addLayout(row)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(tr.CUE_HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.currentCellChanged.connect(self.pick_cue)
        layout.addWidget(self.table, 1)
        self.text = QPlainTextEdit()
        self.text.setObjectName("cue")
        self.text.setFixedHeight(70)
        layout.addWidget(self.text)
        actions = QHBoxLayout()
        self.save_text = button(tr.SAVE_TEXT, self.set_text, "primary")
        self.split = button(tr.SPLIT, self.split_cue)
        self.merge = button(tr.MERGE, self.merge_cue)
        self.reset = button(tr.RESET, lambda: self.edit("--reset-captions"))
        for widget in (self.save_text, self.split, self.merge, self.reset):
            actions.addWidget(widget)
        layout.addLayout(actions)
        find = QHBoxLayout()
        self.find = QLineEdit(placeholderText=tr.FIND)
        self.replacement = QLineEdit(placeholderText=tr.REPLACE)
        find.addWidget(self.find)
        find.addWidget(self.replacement)
        find.addWidget(button(tr.REPLACE_ALL, self.replace_all))
        self.add_term = button(tr.ADD_TERM, self.add_to_vocabulary)
        self.add_term.setToolTip(tr.TERM_HINT)
        find.addWidget(self.add_term)
        layout.addLayout(find)
        layout.addWidget(label(tr.CAPTION_NOTE, "quiet"))
        return page

    def _frame_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        row.addWidget(label(tr.MODE, "quiet"))
        self.layout_box = QComboBox()
        self.layout_box.addItem(tr.FIT, "fit")
        self.layout_box.addItem(tr.CROP, "crop")
        self.layout_box.activated.connect(self.choose_layout)
        row.addWidget(self.layout_box, 1)
        self.region_count = label("", "quiet")
        row.addWidget(self.region_count)
        layout.addLayout(row)
        views = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(label(tr.SOURCE_FRAME, "quiet"))
        self.source_view = SourceView()
        self.source_view.changed.connect(self.preview_framing)
        left.addWidget(self.source_view, 1)
        views.addLayout(left, 3)
        right = QVBoxLayout()
        right.addWidget(label(tr.RESULT_FRAME, "quiet"))
        self.frame = Frame()
        right.addWidget(self.frame, 1)
        views.addLayout(right, 2)
        layout.addLayout(views, 1)
        actions = QHBoxLayout()
        self.draw_region = button(tr.DRAW_REGION, self.toggle_drawing)
        self.draw_region.setCheckable(True)
        self.undo_region = button(tr.UNDO_REGION, self.remove_region)
        self.clear_regions = button(tr.CLEAR_REGIONS, self.remove_regions)
        self.save_frame = button(tr.SAVE_FRAME, self.apply_framing, "primary")
        for widget in (
            self.draw_region,
            self.undo_region,
            self.clear_regions,
            self.save_frame,
        ):
            actions.addWidget(widget)
        layout.addLayout(actions)
        self.frame_warnings = label("", "alert")
        layout.addWidget(self.frame_warnings)
        layout.addWidget(label(tr.FRAMING_NOTE, "quiet"))
        self.still: Path | None = None
        return page

    def open(self, folder: Path, candidate_id: str) -> bool:
        """Show a candidate. Counters restart when the clip changes."""
        if (folder, candidate_id) != (self.folder, self.candidate_id):
            self.edits = 0
            self.opened = time.monotonic()
            self.player.pause()
        try:
            state = editing.state(folder, candidate_id)
        except _ERRORS as exc:
            self.message.emit(f"{tr.EDIT_ERROR} · {exc}")
            return False
        self.folder, self.candidate_id, self.state = folder, candidate_id, state
        self.refresh()
        return True

    def reload(self) -> bool:
        return bool(self.folder) and self.open(self.folder, self.candidate_id)

    def minutes(self) -> float:
        return round((time.monotonic() - self.opened) / 60, 1)

    def refresh(self) -> None:
        state = self.state
        edit, project = state.edit, state.project
        number = next(
            (
                i
                for i, c in enumerate(project.candidates, 1)
                if c.id == state.candidate.id
            ),
            1,
        )
        self.heading.setText(
            tr.EDIT_TITLE.format(
                number, clock(edit.range.start_ms), clock(edit.range.end_ms)
            )
        )
        # The revision is a detail: kept off screen, available as a tooltip.
        self.revision.setText("")
        self.badge.setToolTip(tr.REVISION.format(project.revision))
        self.stale = state.approved and not proof_ok(self.folder, project.revision)
        approved = state.approved and not self.stale
        self.badge.setText(
            tr.REPROOF if self.stale else (tr.APPROVED if approved else tr.APPROVAL)
        )
        self.export.setEnabled(approved)
        self.format.setText(tr.FORMAT)
        self.format.setToolTip(media_format(edit.style_id))
        self.start_label.setText(tr.START_AT.format(precise(edit.range.start_ms)))
        self.end_label.setText(tr.END_AT.format(precise(edit.range.end_ms)))
        self.duration.setText(
            tr.DURATION.format(
                f"{state.duration_ms / 1000:.1f}".replace(".", ","),
                "✓" if state.duration_ok else "✗",
            )
        )
        self.warnings.setText(
            "\n".join(f"⚠  {w}" for w in state.warnings()) or tr.NO_WARNINGS
        )
        transcript = state.transcript
        ends = {s.word_ids[-1] for s in transcript.sentences if s.word_ids}
        self.words.show_words(transcript.words, edit.range, ends)
        fill_templates(self.template, edit.style_id)
        self.mode.setText(tr.MANUAL if state.manual else tr.AUTOMATIC)
        row = self.table.currentRow()
        self.table.blockSignals(True)
        self.table.setRowCount(len(state.cues))
        for i, cue in enumerate(state.cues):
            status = (
                tr.CUE_OVERFLOW
                if cue.overflow
                else (
                    tr.CUE_FAST.format(cue.characters_per_second)
                    if cue.fast
                    else tr.CUE_OK
                )
            )
            for column, value in enumerate(
                (
                    f"{precise(cue.range.start_ms)} – {precise(cue.range.end_ms)}",
                    cue.text.replace("\n", "  /  "),
                    status,
                )
            ):
                self.table.setItem(i, column, QTableWidgetItem(value))
        self.table.blockSignals(False)
        if state.cues:
            self.table.setCurrentCell(min(max(row, 0), len(state.cues) - 1), 1)
            self.pick_cue(self.table.currentRow())
        self.reset.setEnabled(state.manual)
        self.refresh_framing()

    def refresh_framing(self) -> None:
        """Load the saved framing and a source still into the Kadraj tab."""
        state = self.state
        edit, framing = state.edit, state.framing
        self.frame.show_source(*framing.source_size, framing.anchor_y)
        middle = (edit.range.start_ms + edit.range.end_ms) // 2
        try:
            still = source_still(self.folder, state.project, middle)
        except _ERRORS:
            still = None
        if still != self.still:
            self.still = still
            pixmap = QPixmap(str(still)) if still else None
            self.source_view.pixmap = pixmap if pixmap and not pixmap.isNull() else None
        view = self.source_view
        view.source = framing.source_size
        view.band = framing.lower_third
        view.crop = (
            tuple(edit.crop_rect.model_dump().values()) if edit.crop_rect else None
        )
        view.regions = [tuple(r.model_dump().values()) for r in edit.protected_regions]
        self.layout_box.setCurrentIndex(max(0, self.layout_box.findData(edit.layout)))
        messages = [w for w in state.framing.warnings()]
        if view.pixmap is None:
            messages.append(tr.NO_STILL)
        self.frame_warnings.setText("\n".join(f"⚠  {m}" for m in messages))
        self.preview_framing()

    def preview_framing(self) -> None:
        """Redraw both views with the unsaved crop and regions."""
        view = self.source_view
        if view.crop is not None:
            # Show and send the even-pixel crop the render will really cut.
            x, y, w, h = view.crop
            w, h = min(w, 1.0), min(h, 1.0)
            shown = NormalizedRect(x=min(x, 1 - w), y=min(y, 1 - h), width=w, height=h)
            view.crop = snap_crop(shown, *view.source)
        crop = view.crop if self.layout_box.currentData() == "crop" else None
        self.frame.show_framing(view.pixmap, crop, list(view.regions))
        self.region_count.setText(tr.REGIONS.format(len(view.regions)))
        view.update()

    def toggle_drawing(self) -> None:
        self.source_view.drawing = self.draw_region.isChecked()

    def remove_region(self) -> None:
        if self.source_view.regions:
            self.source_view.regions.pop()
            self.preview_framing()

    def remove_regions(self) -> None:
        self.source_view.regions.clear()
        self.preview_framing()

    def framing_args(self, layout: str) -> list[str]:
        """Describe the shown framing as `klipper edit` options."""
        args = ["--frame", layout]
        if layout == "crop" and self.source_view.crop is not None:
            args += ["--crop", rect_text(self.source_view.crop)]
        regions = self.source_view.regions
        if regions:
            for region in regions:
                args += ["--protect", rect_text(region)]
        else:
            args.append("--clear-protect")
        return args

    def choose_layout(self) -> None:
        key = self.layout_box.currentData()
        if self.state and key != self.state.edit.layout:
            self.edit(*self.framing_args(key))

    def apply_framing(self) -> None:
        """Save the crop and protected regions as one revision."""
        if self.state:
            self.edit(*self.framing_args(self.layout_box.currentData()))

    def edit(self, *args: str, preview: bool = True) -> None:
        """Run one `klipper edit` correction, then an optional quick proof."""
        if not self.state:
            return
        folder = str(self.folder)
        candidate = self.state.candidate.id
        # The window fills in the revision the edit printed, so the preview
        # renders exactly the corrected revision of this candidate.
        queue = (
            [["proof", folder, "--quick", *self.target(revision=False)]]
            if preview and self.quick_auto.isChecked()
            else []
        )
        self.run.emit(
            ["edit", folder, candidate, *args, *self.target()[2:], "--json-progress"],
            queue,
        )

    def target(self, *, revision: bool = True) -> list[str]:
        """Tie a command to the candidate and revision shown on screen."""
        args = ["--candidate", self.state.candidate.id, "--expect-revision"]
        return [*args, str(self.state.project.revision)] if revision else args

    def pick(self, index: int, fraction: float, alt: bool) -> None:
        """Seat a clicked boundary on the word, its sentence, or exactly (Alt)."""
        word = self.state.transcript.words[index].range
        side = "start" if self.click_start.isChecked() else "end"
        if alt:
            ms = word.start_ms + round((word.end_ms - word.start_ms) * fraction)
            snap = "free"
        else:
            ms = word.start_ms if side == "start" else word.end_ms
            snap = "sentence" if self.sentence.isChecked() else "word"
        self.edit(f"--{side}", seconds(ms), "--snap", snap)

    def pick_cue(self, row: int, *rest: int) -> None:
        if self.state and 0 <= row < len(self.state.cues):
            self.text.setPlainText(self.state.cues[row].text)

    def _cue(self) -> str | None:
        row = self.table.currentRow()
        if not self.state or not 0 <= row < len(self.state.cues):
            self.message.emit(tr.SELECT_CUE)
            return None
        return str(row + 1)

    def set_text(self) -> None:
        if cue := self._cue():
            text = self.text.toPlainText()
            if text == "--":
                self.message.emit(tr.DASH_SEPARATOR.format(field=tr.FIELDS["text"]))
                return
            self.edit("--cue", cue, f"--text={text}")

    def split_cue(self) -> None:
        if cue := self._cue():
            text = self.text.toPlainText()
            before = len(text[: self.text.textCursor().position()].split())
            args = ["--cue", cue, "--split"]
            if 0 < before < len(text.split()):
                args += ["--split-at", str(before)]
            self.edit(*args)

    def merge_cue(self) -> None:
        if cue := self._cue():
            self.edit("--cue", cue, "--merge")

    def replace_all(self) -> None:
        if self.find.text():
            self.edit(*replace_arguments(self.find.text(), self.replacement.text()))

    def add_to_vocabulary(self) -> None:
        term = self.replacement.text().strip() or self.text.textCursor().selectedText()
        if term.strip():
            self.edit(f"--add-term={term.strip()}", preview=False)

    def choose_template(self) -> None:
        key = self.template.currentData()
        if self.state and key != self.state.edit.style_id:
            self.edit("--style", key)

    def quick_proof(self) -> None:
        if self.state:
            self.run.emit(["proof", str(self.folder), "--quick", *self.target()], [])

    def full_proof(self) -> None:
        """Render at full resolution, then approve exactly that revision."""
        if self.state:
            folder = str(self.folder)
            candidate = ["--candidate", self.state.candidate.id]
            self.run.emit(
                ["proof", folder, *self.target()],
                [["approve", folder, *candidate, "--revision"]],
            )

    def export_dialog(self) -> None:
        """Pick template and folder, preview the collision-free name, then export."""
        if not self.state:
            return
        folder = self.folder
        dialog = QDialog(self)
        dialog.setObjectName("export")
        dialog.setWindowTitle(tr.EXPORT_TITLE)
        dialog.setMinimumWidth(620)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(tr.TEMPLATE, "quiet"))
        template = QComboBox()
        template.setObjectName("template")
        fill_templates(template, self.state.edit.style_id)
        layout.addWidget(template)
        layout.addWidget(label(tr.TEMPLATE_NOTE, "quiet"))
        layout.addWidget(label(tr.FIELDS["output_dir"], "quiet"))
        row = QHBoxLayout()
        directory = QLineEdit()
        directory.setObjectName("directory")
        try:
            directory.setText(str(application.export_target(folder).parent))
        except _ERRORS as exc:
            self.message.emit(str(exc))
            return
        row.addWidget(directory, 1)

        def browse() -> None:
            if path := choose_path(dialog, "output_dir"):
                directory.setText(path)

        row.addWidget(button(tr.BROWSE, browse))
        layout.addLayout(row)
        target = label("", "quiet")
        target.setObjectName("target")
        layout.addWidget(target)
        fmt = label(media_format(template.currentData()), "quiet")
        layout.addWidget(fmt)
        error = label("", "alert")
        layout.addWidget(error)

        def update() -> None:
            fmt.setText(media_format(template.currentData()))
            try:
                path = application.export_target(folder, Path(directory.text() or "."))
            except _ERRORS as exc:
                target.setText(str(exc))
                return
            base, _, number = path.stem.rpartition("_")
            if base and number.isdigit():
                target.setText(tr.TARGET_TAKEN.format(f"{base}.mp4", path.name))
            else:
                target.setText(tr.TARGET.format(path))

        directory.textChanged.connect(update)
        template.currentIndexChanged.connect(update)
        update()

        def accept() -> None:
            key = template.currentData()
            if key != self.state.edit.style_id:
                dialog.accept()
                self.message.emit(tr.TEMPLATE_CHANGED)
                self.edit("--style", key)
                return
            if not self.state.approved or self.stale:
                error.setText(tr.EXPORT_NEEDS_APPROVAL)
                return
            dialog.accept()
            path = Path(directory.text()).expanduser()
            self.run.emit(
                ["export", str(folder), "--output-dir", str(path), *self.target()], []
            )

        go = button(tr.EXPORT, accept, "primary")
        go.setObjectName("primary")
        layout.addWidget(go)
        layout.addWidget(button(tr.CLOSE, dialog.reject))
        dialog.exec()
        dialog.deleteLater()
