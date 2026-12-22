"""Candidate navigation, source context, review controls and output playback."""

import re
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QListView,
    QListWidget,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from klipper import application
from klipper.application.session import read_selection
from klipper.captions import load_style
from klipper.captions.style import available_styles
from klipper.domain import Candidate, Project, Range
from klipper.selection import RULES, confidence_text

from . import strings as tr
from .home import title
from .player import Player, Timeline, clock
from .theme import Elided, button, label

_PROOFS: dict[tuple, bool] = {}


def proof_ok(folder: Path, revision: int) -> bool:
    """Cache whether the approved proof still matches the current render recipe."""
    manifest = folder / "cache" / "proofs" / "full.json"
    try:
        stamp = manifest.stat().st_mtime_ns
    except OSError:
        return False
    key = (str(folder), revision, stamp)
    if key not in _PROOFS:
        _PROOFS[key] = application.proof_current(folder)
    return _PROOFS[key]


def fill_templates(box: QComboBox, current: str | None = None) -> None:
    """List bundled and user templates, plus a saved template given by path."""
    previous = box.currentData()
    box.blockSignals(True)
    box.clear()
    for key in available_styles():
        box.addItem(tr.CHOICES.get(key, key), key)
    if current and box.findData(current) < 0:
        box.addItem(Path(current).name, current)
    # Restore the old choice silently so only a real change emits a signal.
    box.setCurrentIndex(max(0, box.findData(previous)))
    box.blockSignals(False)
    box.setCurrentIndex(max(0, box.findData(current or "reels")))


def media_format(style_id: str | None) -> str:
    """Technical details for the tooltip: the template's real loudness target."""
    try:
        lufs = load_style(style_id or "reels").ses.lufs
    except (OSError, ValueError):
        return tr.FORMAT_TIP.format("?")
    return tr.FORMAT_TIP.format(f"{lufs:g}".replace("-", "−"))


def decimal(value: float) -> str:
    """Turkish decimal comma: 35,3."""
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",")


_POINTS = re.compile(r"(?P<label>.+?)\s+(?P<points>[+-]\d+)")
_WARNING_PREFIXES = ("Soru eksik", "Olumsuzluk", "Kişi veya kurum adı", "Tavsiye")


def why(reasons: list[str]) -> list[str]:
    """Plain reasons: drop zero-point and score lines, keep labels only."""
    lines = []
    for reason in reasons:
        if reason.startswith(("Güven ", "Anahtar cümle")) or reason.startswith(
            _WARNING_PREFIXES
        ):
            continue
        if match := _POINTS.fullmatch(reason):
            points = int(match["points"])
            if points:
                lines.append(f"{'✓' if points > 0 else '–'}  {match['label']}")
            continue
        lines.append(f"✓  {reason}")
    return lines


class Review(QWidget):
    """Preview proposals locally. Only explicit review actions change the edit."""

    command = Signal(str)
    message = Signal(str)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.heading = label(tr.REVIEW, "title")
        top.addWidget(self.heading, 1)
        self.transcribe = button(tr.TRANSCRIBE, lambda: self.command.emit("transcribe"))
        self.suggest = button(tr.SUGGEST, lambda: self.command.emit("suggest"))
        top.addWidget(self.transcribe)
        top.addWidget(self.suggest)
        layout.addLayout(top)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        left, middle, right = QVBoxLayout(), QVBoxLayout(), QVBoxLayout()
        body.addLayout(left, 10)
        body.addLayout(middle, 11)
        body.addLayout(right, 10)
        self.count = label(tr.REVIEW, "quiet")
        left.addWidget(self.count)
        self.items = QListWidget()
        self.items.setWordWrap(True)
        # Wrapped rows follow the list width, so a horizontal bar is never useful.
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.items.setResizeMode(QListView.ResizeMode.Adjust)
        self.items.currentRowChanged.connect(self.select)
        self.items.itemClicked.connect(self.replay)
        left.addWidget(self.items)
        self.empty = label("")
        left.addWidget(self.empty)
        self.reject = button(tr.REJECT, self.toggle_reject)
        left.addWidget(self.reject)
        middle.addWidget(label(tr.PREVIEW, "quiet"))
        self.player = Player()
        middle.addWidget(self.player, 1)
        context = QHBoxLayout()
        self.before = button(tr.BEFORE, lambda: self.context(-1))
        self.after = button(tr.AFTER, lambda: self.context(1))
        context.addWidget(self.before)
        context.addWidget(self.after)
        middle.addLayout(context)
        right.addWidget(label(tr.INSPECT, "quiet"))
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setObjectName("details")
        right.addWidget(self.details, 1)
        self.question = QCheckBox(tr.FIELDS["include_question"])
        self.question.clicked.connect(lambda: self.command.emit("review"))
        right.addWidget(self.question)
        self.style_box = QComboBox()
        fill_templates(self.style_box)
        self.style_box.currentIndexChanged.connect(self.controls)
        right.addWidget(self.style_box)
        self.badge = label("", "alert")
        right.addWidget(self.badge)
        self.format = label(tr.FORMAT, "quiet")
        self.format.setToolTip(media_format("reels"))
        right.addWidget(self.format)
        actions = QHBoxLayout()
        self.proof = button(tr.PROOF, lambda: self.command.emit("proof"))
        self.approve = button(tr.APPROVE, lambda: self.command.emit("approve"))
        self.approve.setToolTip(tr.APPROVE_TIP)
        self.edit = button(tr.EDIT, lambda: self.command.emit("edit"))
        actions.addWidget(self.proof)
        actions.addWidget(self.edit)
        actions.addWidget(self.approve)
        right.addLayout(actions)
        self.export = button(tr.EXPORT, lambda: self.command.emit("export"), "primary")
        right.addWidget(self.export)
        self.timeline = Timeline()
        self.timeline.selected.connect(self.go)
        layout.addWidget(self.timeline)
        self.candidate: Candidate | None = None
        self.interval: Range | None = None

    def open(self, folder: Path, project: Project, reasons: list[str]) -> None:
        """Restore the saved selection and a reversible local rejection list."""
        self.folder, self.project = folder, project
        self.source = folder / project.source.path
        self.heading.setText(title(folder))
        self.timeline.duration = project.source.duration_ms
        self.timeline.intervals = [c.range for c in project.candidates]
        selection = read_selection(folder) or {}
        self.selector: str | None = None
        if "selector" in selection:
            selector = selection["selector"]
            self.selector = selector if isinstance(selector, str) else RULES
        self.ideas = {
            str(entry.get("id")): str(entry["title"])
            for entry in selection.get("candidates", [])
            if isinstance(entry, dict) and entry.get("title")
        }
        self.count.setText(tr.REVIEW_COUNT.format(count=len(project.candidates)))
        transcribed = project.cache_key is not None
        self.transcribe.setText(tr.RETRANSCRIBE if transcribed else tr.TRANSCRIBE)
        self.transcribe.setObjectName("" if transcribed else "primary")
        self.suggest.setText(tr.RESUGGEST if project.candidates else tr.SUGGEST)
        self.suggest.setObjectName(
            "primary" if transcribed and not project.candidates else ""
        )
        self.suggest.setEnabled(transcribed)
        for widget in (self.transcribe, self.suggest):
            widget.style().polish(widget)
        self.items.blockSignals(True)
        self.items.clear()
        index = 0
        for i, candidate in enumerate(project.candidates):
            self.items.addItem(self._title(i))
            _, tooltip = confidence_text(candidate.score, self.selector)
            self.items.item(i).setToolTip(tooltip)
            if project.ui_state and project.ui_state.candidate_id == candidate.id:
                index = i
        self.items.blockSignals(False)
        self.items.setVisible(bool(project.candidates))
        self.empty.setVisible(not project.candidates)
        self.empty.setText(
            "\n".join([tr.NONE, *reasons])
            if reasons
            else (tr.NEXT_SUGGEST if project.cache_key else tr.NEXT_TRANSCRIBE)
        )
        if project.candidates:
            self.go(index)
        else:
            self.select(-1)

    def _key(self, c: Candidate) -> str:
        return f"reject/{self.project.project_id}/{c.id}/{c.range.start_ms}-{c.range.end_ms}"

    def _title(self, i: int) -> str:
        c = self.project.candidates[i]
        prefix = (
            tr.REJECTED + "  "
            if self.settings.value(self._key(c), False, type=bool)
            else ""
        )
        strength, _ = confidence_text(c.score, self.selector)
        return prefix + tr.CANDIDATE.format(
            number=i + 1,
            start=clock(c.range.start_ms),
            end=clock(c.range.end_ms),
            seconds=decimal((c.range.end_ms - c.range.start_ms) / 1000),
            idea=self.ideas.get(c.id) or c.first_sentence[:110],
            strength=strength,
        )

    def replay(self) -> None:
        """Return from context playback or proof to the selected source range."""
        if self.candidate:
            self.player.load(self.source, self.interval.start_ms, self.interval.end_ms)

    def go(self, index: int) -> None:
        """Jump by list row, timeline block or keyboard number."""
        if 0 <= index < self.items.count():
            if self.items.currentRow() == index:
                self.select(index)
            else:
                self.items.setCurrentRow(index)

    def select(self, index: int) -> None:
        self.timeline.index = index
        self.timeline.update()
        self.player.pause()
        self.candidate = c = self.project.candidates[index] if index >= 0 else None
        self.details.clear()
        self.details.setToolTip("")
        self.player.setVisible(bool(c))
        if c:
            edit, state = self.project.edit, self.project.ui_state
            edited = edit and edit.candidate_id == c.id
            self.interval = edit.range if edited else c.range
            self.question.setChecked(
                bool(state and state.candidate_id == c.id and state.include_question)
            )
            fill_templates(self.style_box, edit.style_id if edited else "reels")
            flags = [
                f"⚠  {tr.WARNINGS.get(f.kind, f.kind)}: “{f.match}”" for f in c.flags
            ]
            idea = self.ideas.get(c.id)
            strength, tooltip = confidence_text(c.score, self.selector, dots=True)
            self.details.setPlainText(
                "\n".join(
                    [
                        *([idea, ""] if idea else []),
                        tr.STRENGTH.format(strength=strength),
                        "",
                        *why(c.reasons),
                        "",
                        tr.WARNINGS_TITLE,
                        *(flags or [tr.NO_FLAGS]),
                    ]
                )
            )
            self.details.setToolTip(tooltip)
            self.replay()
        self.controls()

    def controls(self) -> None:
        c = self.candidate
        rejected = bool(c and self.settings.value(self._key(c), False, type=bool))
        self.reject.setEnabled(bool(c))
        self.reject.setText(tr.RESTORE if rejected else tr.REJECT)
        self.format.setToolTip(media_format(self.style_box.currentData()))
        for widget in (
            self.question,
            self.proof,
            self.edit,
            self.approve,
            self.style_box,
        ):
            widget.setEnabled(bool(c) and not rejected)
        for widget in (self.before, self.after):
            widget.setEnabled(bool(c))
        edit = self.project.edit
        approved = bool(
            c
            and edit
            and edit.candidate_id == c.id
            and edit.approved_revision == self.project.revision
            and edit.style_id == self.style_box.currentData()
        )
        stale = approved and not proof_ok(self.folder, self.project.revision)
        approved = approved and not stale
        self.badge.setText(
            tr.REPROOF if stale else (tr.APPROVED if approved else tr.APPROVAL)
        )
        self.export.setEnabled(approved and not rejected)

    def toggle_reject(self) -> None:
        if self.candidate:
            key = self._key(self.candidate)
            self.settings.setValue(key, not self.settings.value(key, False, type=bool))
            i = self.items.currentRow()
            self.items.item(i).setText(self._title(i))
            self.controls()

    def context(self, direction: int) -> None:
        """Play the adjacent ten seconds, clipped to real source bounds."""
        if not self.candidate:
            return
        if direction < 0:
            end = self.interval.start_ms
            start = max(0, end - 10_000)
        else:
            start = self.interval.end_ms
            end = min(self.project.source.duration_ms, start + 10_000)
        if start < end:
            self.player.load(self.source, start, end, play=True)
        else:
            self.message.emit(tr.NO_CONTEXT)

    def selection(self) -> list[str]:
        """Use the same question validation and revision logic as CLI review."""
        return [
            "review",
            str(self.folder),
            self.candidate.id,
            "--select-only",
            "--include-question"
            if self.question.isChecked()
            else "--no-include-question",
            "--style",
            self.style_box.currentData(),
            # Pin the selection to the revision on screen; later steps follow it.
            "--expect-revision",
            str(self.project.revision),
            "--json-progress",
        ]


class Results(QWidget):
    """Play generated files and reveal their actual output directory."""

    message = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        layout.addLayout(left, 1)
        self.heading = label(tr.RESULTS, "title")
        left.addWidget(self.heading)
        left.addWidget(label(tr.WATCH, "alert"))
        self.items = QListWidget()
        self.items.currentRowChanged.connect(self.select)
        left.addWidget(self.items)
        self.empty = label(tr.NO_EXPORTS, "quiet")
        left.addWidget(self.empty)
        self.paths: list[Path] = []
        self.folder: Path | None = None
        where = QHBoxLayout()
        where.addWidget(label(tr.OUTPUT, "quiet"))
        self.path = Elided("", "path")
        where.addWidget(self.path, 1)
        left.addLayout(where)
        self.show_button = button(tr.SHOW, self.reveal, "primary")
        left.addWidget(self.show_button)
        self.player = Player()
        layout.addWidget(self.player, 1)

    def open(self, paths: list[Path], folder: Path | None = None) -> None:
        """List clips; the folder is shown even before the first export."""
        self.player.pause()
        self.items.clear()
        self.paths = paths
        self.folder = paths[0].parent if paths else folder
        self.heading.setText(tr.RESULTS_COUNT.format(count=len(paths)))
        self.items.addItems([path.name for path in paths])
        self.items.setVisible(bool(paths))
        self.empty.setVisible(not paths)
        self.path.setText(str(self.folder) if self.folder else "")
        self.show_button.setEnabled(self.folder is not None)
        self.items.setCurrentRow(0)

    def select(self, index: int) -> None:
        if index >= 0:
            path = self.paths[index]
            self.path.setText(str(path.parent))
            self.player.load(path)

    def reveal(self) -> None:
        row = self.items.currentRow()
        target = self.paths[row].parent if 0 <= row < len(self.paths) else self.folder
        if target is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
