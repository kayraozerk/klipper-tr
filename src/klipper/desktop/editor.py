"""Correct the time, captions and framing of one candidate through `klipper edit`."""

import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QShortcut,
    QStandardItemModel,
    QTextCharFormat,
    QTextCursor,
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
from klipper.captions import load_style
from klipper.captions.style import BOTTOM, HEIGHT, LEFT, RIGHT, TOP, WIDTH
from klipper.domain import Range, Word
from klipper.media import MediaError

from . import strings as tr
from .forms import choose_path
from .player import Player, clock
from .review import media_format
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


class Frame(QWidget):
    """Fit layout on the 9:16 canvas with the Reels safe area and caption line."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(180, 320)
        self.source = (16, 9)
        self.anchor = HEIGHT * 3 // 4

    def show_source(self, width: int, height: int, rotation: int, anchor: int) -> None:
        self.source = (height, width) if rotation % 180 else (width, height)
        self.anchor = anchor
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
        fit = min(WIDTH / width, HEIGHT / high)
        w, h = width * fit, high * fit
        painter.fillRect(box((WIDTH - w) / 2, (HEIGHT - h) / 2, w, h), "#36557a")
        painter.setPen(QColor("#d7e5f5"))
        painter.drawText(
            box((WIDTH - w) / 2, (HEIGHT - h) / 2, w, h),
            Qt.AlignmentFlag.AlignCenter,
            tr.FIT,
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
        for key in ("reels", "sade"):
            self.template.addItem(tr.CHOICES[key], key)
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
        self.layout_box.addItem(tr.CROP_LATER, "crop")
        model = self.layout_box.model()
        if isinstance(model, QStandardItemModel):
            model.item(1).setEnabled(False)
        row.addWidget(self.layout_box, 1)
        layout.addLayout(row)
        self.frame = Frame()
        layout.addWidget(self.frame, 1)
        layout.addWidget(label(tr.FRAMING_NOTE, "quiet"))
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
        self.revision.setText(tr.REVISION.format(project.revision))
        self.badge.setText(tr.APPROVED if state.approved else tr.APPROVAL)
        self.export.setEnabled(state.approved)
        self.format.setText(media_format(edit.style_id))
        self.start_label.setText(tr.START_AT.format(precise(edit.range.start_ms)))
        self.end_label.setText(tr.END_AT.format(precise(edit.range.end_ms)))
        self.duration.setText(
            tr.DURATION.format(
                state.duration_ms / 1000, "✓" if state.duration_ok else "✗"
            )
        )
        self.warnings.setText(
            "\n".join(f"⚠  {w}" for w in state.warnings()) or tr.NO_WARNINGS
        )
        transcript = state.transcript
        ends = {s.word_ids[-1] for s in transcript.sentences if s.word_ids}
        self.words.show_words(transcript.words, edit.range, ends)
        self.template.setCurrentIndex(max(0, self.template.findData(edit.style_id)))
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
        source = project.source
        self.frame.show_source(
            source.width,
            source.height,
            source.rotation_deg,
            load_style(edit.style_id).anchor_y,
        )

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
            self.edit("--cue", cue, f"--text={self.text.toPlainText()}")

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
            self.edit("--replace", self.find.text(), self.replacement.text())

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
        for key in ("reels", "sade"):
            template.addItem(tr.CHOICES[key], key)
        template.setCurrentIndex(max(0, template.findData(self.state.edit.style_id)))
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
            if not self.state.approved:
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
