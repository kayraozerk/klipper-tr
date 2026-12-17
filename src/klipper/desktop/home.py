"""Ana Menü: pick a video, prepare it, or resume a local project.

Large transcripts are never opened here; only project metadata is read.
"""

import time
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from klipper.application.layout import PROJECT_FOLDER, output_root, video_name
from klipper.cli import build_parser
from klipper.cli.session import _limit
from klipper.domain import Project
from klipper.selection import MAX_CANDIDATES

from . import preferences as prefs
from . import strings as tr
from .forms import registry
from .player import SectionBar, clock
from .theme import Elided, button, label

MAX_LIMIT = MAX_CANDIDATES


def title(folder: Path) -> str:
    """Name a project after its video folder, not the hidden .klipper folder."""
    return folder.parent.name if folder.name == PROJECT_FOLDER else folder.name


def read_project(folder: Path) -> Project:
    """Read lightweight display metadata. The CLI validates transcript links."""
    return Project.model_validate_json((folder / "project.json").read_bytes())


def ago(seconds: float) -> str:
    """Say how long ago something changed, in plain Turkish."""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "az önce"
    if minutes < 60:
        return f"{minutes} dk önce"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} sa önce"
    days = hours // 24
    return "dün" if days == 1 else f"{days} gün önce"


def project_state(project: Project) -> str:
    if project.exports:
        return tr.STATE_DONE
    if project.candidates:
        return tr.STATE_REVIEW
    return tr.STATE_NEW


def run_options(command: str) -> set[str]:
    """Options the live CLI offers for ``command`` (argparse ``dest`` names)."""
    parser = registry(build_parser())[command]
    return {action.dest for action in parser._actions}


class Home(QWidget):
    """Choose a video, set this run's limits and start, or resume a project."""

    requested = Signal(list)
    open_file = Signal()
    open_folder = Signal()
    resume = Signal(Path)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self.source: Path | None = None
        self.explicit_output: Path | None = None
        self.options = run_options("auto")
        layout = QHBoxLayout(self)
        layout.setSpacing(28)
        drop = QFrame()
        drop.setObjectName("drop")
        layout.addWidget(drop, 3)
        frame = QVBoxLayout(drop)
        frame.setContentsMargins(38, 22, 38, 22)
        self.stack = QStackedWidget()
        self.stack.setObjectName("panes")
        frame.addWidget(self.stack)
        self.stack.addWidget(self._empty_page())
        self.stack.addWidget(self._prepare_page())
        recent = QVBoxLayout()
        layout.addLayout(recent, 2)
        recent.addWidget(label(tr.RECENT, "title"))
        self.list = QListWidget()
        self.list.setObjectName("recent")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._resume)
        self.list.itemActivated.connect(self._resume)
        recent.addWidget(self.list)
        recent.addWidget(button(tr.OPEN_PROJECT, self.open_folder.emit))
        self.refresh()

    # --- pages -------------------------------------------------------------

    def _empty_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("pane")
        box = QVBoxLayout(page)
        box.setSpacing(16)
        box.addStretch()
        box.addWidget(label(tr.DROP, "title"))
        box.addWidget(label(tr.INTRO, "quiet"))
        choose = button(tr.OPEN, self.open_file.emit, "primary")
        choose.setToolTip(tr.OPEN_TIP)
        box.addWidget(choose, 0, Qt.AlignmentFlag.AlignLeft)
        box.addSpacing(18)
        self.empty_output = Elided("", "quiet")
        box.addWidget(self.empty_output)
        box.addStretch()
        return page

    def _prepare_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("pane")
        box = QVBoxLayout(page)
        box.setSpacing(12)
        head = QHBoxLayout()
        self.name = label(tr.DROP, "title")
        head.addWidget(self.name, 1)
        head.addWidget(button(tr.CHANGE_VIDEO, self.open_file.emit))
        box.addLayout(head)
        self.info = Elided("", "quiet")
        box.addWidget(self.info)

        count = QHBoxLayout()
        count.addWidget(label(tr.LIMIT))
        self.limit = QSpinBox()
        self.limit.setObjectName("limit")
        self.limit.setRange(0, MAX_LIMIT)
        self.limit.setSpecialValueText(tr.LIMIT_AUTO)
        self.limit.setSuffix(tr.LIMIT_SUFFIX)
        self.limit.setMinimumWidth(130)
        self.limit.valueChanged.connect(self._limit_note)
        count.addWidget(self.limit)
        count.addSpacing(18)
        self.sensitivity_label = label(tr.SENSITIVITY)
        count.addWidget(self.sensitivity_label)
        self.sensitivity = QComboBox()
        self.sensitivity.setObjectName("sensitivity")
        self.sensitivity.setToolTip(tr.SENSITIVITY_TIP)
        for key, text in tr.SENSITIVITIES.items():
            self.sensitivity.addItem(text, key)
        count.addWidget(self.sensitivity)
        count.addStretch()
        box.addLayout(count)
        # Package 17 wires the selector; until the CLI offers the option the
        # switch stays hidden instead of promising something it cannot do.
        self.deep = QCheckBox(tr.DEEP)
        self.deep.setToolTip(tr.DEEP_TIP)
        self.deep.setVisible("deep_analysis" in self.options)
        box.addWidget(self.deep)
        self.note = label("", "quiet")
        box.addWidget(self.note)

        box.addSpacing(6)
        box.addWidget(label(tr.SECTION))
        self.bar = SectionBar()
        if self.bar.media:
            self.bar.media.durationChanged.connect(self._duration)
        box.addWidget(self.bar)
        self.section = QLineEdit()
        self.section.setPlaceholderText(tr.SECTION_HINT)
        self.section.setToolTip(tr.SECTION_NOTE)
        self.bar.changed.connect(self.section.setText)
        self.section.textEdited.connect(self.bar.sync_text)
        box.addWidget(self.section)

        box.addSpacing(6)
        self.use = QCheckBox(tr.USE)
        self.demo = QCheckBox(tr.DEMO)
        self.demo.setToolTip(tr.DEMO_TIP)
        box.addWidget(self.use)
        box.addWidget(self.demo)

        where = QHBoxLayout()
        place = label(tr.OUTPUT, "quiet")
        place.setWordWrap(False)
        where.addWidget(place)
        self.output = Elided("", "path")
        where.addWidget(self.output, 1)
        where.addWidget(button(tr.OUTPUT_CHANGE, self.choose_output))
        where.addWidget(button(tr.OUTPUT_SHOW, self.reveal_output))
        box.addLayout(where)

        box.addStretch()
        # Shown while the automatic run works through its phases (W4).
        self.stages = label("", "stages")
        self.stages.hide()
        box.addWidget(self.stages)
        self.auto = button(tr.AUTO, lambda: self.submit(True), "hero")
        box.addWidget(self.auto)
        self.step = button(tr.STEP, lambda: self.submit(False), "link")
        self.step.setToolTip(tr.STEP_TIP)
        box.addWidget(self.step, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    # --- state -------------------------------------------------------------

    def choose(self, path: Path) -> None:
        """Show the Hazırla panel for a video, with this run's defaults."""
        if path.absolute() != self.source:
            self.use.setChecked(prefs.permission(self.settings))
            self.demo.setChecked(False)
            self.explicit_output = None
            self.limit.setValue(prefs.limit(self.settings))
            index = self.sensitivity.findData(prefs.sensitivity(self.settings))
            self.sensitivity.setCurrentIndex(max(0, index))
            self.deep.setChecked(prefs.deep_analysis(self.settings))
        self.source = path.absolute()
        self.name.setText(path.name)
        self.name.setToolTip(str(path))
        self.info.setText(str(path.parent))
        self.section.clear()
        self.bar.inspect(self.source)
        selection = "sensitivity" in self.options
        self.sensitivity.setVisible(selection)
        self.sensitivity_label.setVisible(selection)
        self._limit_note()
        self.stack.setCurrentIndex(1)
        self.refresh()

    def show_stages(self, current: str | None) -> None:
        """✓ done, ● current, ○ next; None hides the list."""
        self.stages.setVisible(current is not None)
        if current is None:
            return
        order = list(tr.PHASES)
        now = order.index(current) if current in order else 0
        self.stages.setText(
            "\n".join(
                f"✓  {tr.PHASES_DONE[key]}"
                if i < now
                else f"{'●' if i == now else '○'}  {tr.PHASES[key]}"
                for i, key in enumerate(order)
            )
        )

    def _duration(self, duration: int) -> None:
        if self.source and duration > 0:
            self.info.setText(f"{clock(duration)} · {self.source.parent}")

    def _limit_note(self) -> None:
        count = self.limit.value()
        self.note.setText(
            tr.LIMIT_NOTE.format(count=count) if count else tr.LIMIT_NOTE_AUTO
        )

    def output_root(self) -> tuple[Path, str]:
        return prefs.output(self.settings, self.explicit_output)

    def output_target(self) -> Path:
        """Where this video's clips go: ``<root>/<video name>/``."""
        root, _ = self.output_root()
        return root / video_name(self.source) if self.source else root

    def show_output(self) -> None:
        root, rule = self.output_root()
        target = self.output_target()
        tip = f"{target}\n{tr.OUTPUT_ENV}" if rule == "environment" else str(target)
        self.output.setText(str(target))
        self.empty_output.setText(f"{tr.OUTPUT}: {root}")
        for widget in (self.output, self.empty_output):
            widget.setToolTip(tip)

    def choose_output(self) -> None:
        root, _ = self.output_root()
        if folder := QFileDialog.getExistingDirectory(self, tr.FOLDER, str(root)):
            self.explicit_output = Path(folder)
            self.show_output()

    def reveal_output(self) -> None:
        QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(prefs.nearest_folder(self.output_target())))
        )

    def arguments(self, automatic: bool) -> list[str]:
        """This panel as a CLI call; Gelişmiş and the terminal accept it as is."""
        args = ["auto" if automatic else "init", str(self.source)]
        section = self.section.text().strip()
        if section and (not automatic or "section" in self.options):
            args.extend(["--section", section])
        args.extend(prefs.out_args(self.settings, self.explicit_output))
        args.append(
            "--use-permission" if self.use.isChecked() else "--no-use-permission"
        )
        args.append(
            "--demo-permission" if self.demo.isChecked() else "--no-demo-permission"
        )
        if automatic:
            args.extend(self.selection_arguments())
        return args

    def selection_arguments(self) -> list[str]:
        """--max, --sensitivity and --fast, omitted when they equal the CLI defaults."""
        if "sensitivity" not in self.options:
            return []
        args = []
        if self.limit.value():
            # The CLI's own --max parser: Ana Menü accepts exactly what it does.
            args.extend(["--max", str(_limit(str(self.limit.value())))])
        if (choice := self.sensitivity.currentData()) != prefs.DEFAULT_SENSITIVITY:
            args.extend(["--sensitivity", choice])
        if "deep_analysis" in self.options and not self.deep.isChecked():
            args.append("--fast")  # deep analysis is the CLI default
        return args

    def submit(self, automatic: bool) -> None:
        self.requested.emit(self.arguments(automatic))

    def _resume(self, item: QListWidgetItem) -> None:
        if (folder := item.data(Qt.ItemDataRole.UserRole)) is not None:
            self.resume.emit(folder)

    def remember(self, folder: Path) -> None:
        paths = self.settings.value("recent", [], type=list)
        self.settings.setValue(
            "recent", [str(folder), *(p for p in paths if p != str(folder))][:20]
        )

    def refresh(self) -> None:
        """Scan known roots only, never traverse an entire video library."""
        self.show_output()
        folders = {Path(p) for p in self.settings.value("recent", [], type=list)}
        roots = {output_root(), self.output_root()[0], Path.cwd()}
        if self.source:
            roots.add(self.source.parent)
        roots.update(p.parent.parent for p in folders)
        entries = {}
        for root in roots:
            folders.update(
                p.parent for p in root.glob(f"*/{PROJECT_FOLDER}/project.json")
            )
            folders.update(p.parent for p in root.glob("projeler/*/project.json"))
        for folder in folders:
            try:
                info = (folder / "project.json").stat()
                # macOS may spell the same path in composed and decomposed Unicode.
                entries[info.st_dev, info.st_ino] = info.st_mtime, folder
            except OSError:
                continue
        self.list.clear()
        now = time.time()
        for mtime, folder in sorted(entries.values(), reverse=True)[:20]:
            try:
                project = read_project(folder)
            except (OSError, ValueError):
                continue
            item = QListWidgetItem(
                tr.RECENT_ROW.format(
                    name=title(folder),
                    candidates=len(project.candidates),
                    clips=len(project.exports),
                    when=ago(now - mtime),
                    state=project_state(project),
                )
            )
            item.setData(Qt.ItemDataRole.UserRole, folder)
            item.setToolTip(str(folder))
            self.list.addItem(item)
        if not self.list.count():
            item = QListWidgetItem(tr.RECENT_NONE)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
