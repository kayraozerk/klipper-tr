"""Recording intake and project discovery without opening large transcripts."""

from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from klipper.application.layout import PROJECT_FOLDER, output_root
from klipper.domain import Project

from . import strings as tr
from .player import SectionBar
from .theme import button, label


def title(folder: Path) -> str:
    """Name a project after its recording folder, not the hidden .klipper folder."""
    return folder.parent.name if folder.name == PROJECT_FOLDER else folder.name


def read_project(folder: Path) -> Project:
    """Read lightweight display metadata. The CLI validates transcript links."""
    return Project.model_validate_json((folder / "project.json").read_bytes())


class Home(QWidget):
    """Choose a recording or resume a local project."""

    requested = Signal(list)
    open_file = Signal()
    open_folder = Signal()
    resume = Signal(Path)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self.source: Path | None = None
        layout = QHBoxLayout(self)
        layout.setSpacing(28)
        drop = QFrame()
        drop.setObjectName("drop")
        layout.addWidget(drop, 3)
        box = QVBoxLayout(drop)
        box.setContentsMargins(38, 18, 38, 18)
        box.setSpacing(14)
        box.addStretch()
        self.name = label(tr.DROP, "title")
        box.addWidget(self.name)
        box.addWidget(label(tr.INTRO, "quiet"))
        box.addWidget(button(tr.OPEN, self.open_file.emit))
        self.use = QCheckBox(tr.USE)
        self.demo = QCheckBox(tr.DEMO)
        box.addWidget(self.use)
        box.addWidget(self.demo)
        self.auto = button(tr.AUTO, lambda: self.submit(True), "hero")
        self.step = button(tr.STEP, lambda: self.submit(False))
        self.section = QLineEdit()
        self.section.setPlaceholderText(tr.SECTION)
        self.section.setToolTip(tr.SECTION_NOTE)
        self.bar = SectionBar()
        self.bar.changed.connect(self.section.setText)
        self.section.textEdited.connect(self.bar.sync_text)
        self.note = label(tr.SECTION_NOTE, "quiet")
        for widget in (self.auto, self.note, self.bar, self.section, self.step):
            box.addWidget(widget)
            widget.hide()
        box.addStretch()
        recent = QVBoxLayout()
        layout.addLayout(recent, 2)
        recent.addWidget(label(tr.RECENT, "title"))
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemClicked.connect(
            lambda item: self.resume.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        self.list.itemActivated.connect(
            lambda item: self.resume.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        recent.addWidget(self.list)
        recent.addWidget(button(tr.OPEN_PROJECT, self.open_folder.emit))
        self.refresh()

    def choose(self, path: Path) -> None:
        if self.source is not None and path != self.source:
            self.use.setChecked(False)
            self.demo.setChecked(False)
        self.source = path.absolute()
        self.name.setText(path.name)
        self.name.setToolTip(str(path))
        self.section.clear()
        self.bar.inspect(self.source)
        for widget in (self.auto, self.note, self.step, self.section):
            widget.show()
        self.refresh()

    def submit(self, automatic: bool) -> None:
        args = [
            "auto" if automatic else "init",
            str(self.source),
            "--use-permission" if self.use.isChecked() else "--no-use-permission",
            "--demo-permission" if self.demo.isChecked() else "--no-demo-permission",
        ]
        if not automatic and (section := self.section.text().strip()):
            args.extend(["--section", section])
        self.requested.emit(args)

    def remember(self, folder: Path) -> None:
        paths = self.settings.value("recent", [], type=list)
        self.settings.setValue(
            "recent", [str(folder), *(p for p in paths if p != str(folder))][:20]
        )

    def refresh(self) -> None:
        """Scan known roots only, never traverse an entire video library."""
        folders = {Path(p) for p in self.settings.value("recent", [], type=list)}
        roots = {output_root(), Path.cwd()}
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
        for _, folder in sorted(entries.values(), reverse=True)[:20]:
            try:
                project = read_project(folder)
            except (OSError, ValueError):
                continue
            item = QListWidgetItem(
                tr.RECENT_ROW.format(
                    title(folder), len(project.candidates), len(project.exports)
                )
            )
            item.setData(Qt.ItemDataRole.UserRole, folder)
            item.setToolTip(str(folder))
            self.list.addItem(item)
        if not self.list.count():
            item = QListWidgetItem(tr.RECENT_NONE)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
