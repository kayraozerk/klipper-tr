"""Single-window navigation and asynchronous CLI workflows."""

import json
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import (
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from klipper.application.layout import PROJECT_FOLDER
from klipper.cli import build_parser

from . import strings as tr
from .editor import Editor
from .forms import Form, Tools, choose_path, registry
from .home import Home, read_project
from .jobs import Job
from .review import Results, Review
from .theme import STYLE, button, label


class Window(QMainWindow):
    """Coordinate the focused workflow and generated tools with one job queue."""

    def __init__(
        self, *, settings: QSettings | None = None, check: bool = True
    ) -> None:
        super().__init__()
        self.setMinimumSize(1280, 800)
        self.setWindowTitle(tr.TITLE)
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)
        self.settings = settings or QSettings("Klipper", "Klipper")
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(24, 12, 24, 12)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(label(tr.TITLE, "brand"), 1)
        layout.addLayout(top)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.home = Home(self.settings)
        self.review = Review(self.settings)
        self.results = Results()
        self.tools = Tools()
        self.editor = Editor(self.settings)
        self.pending_edit = False
        self.nav = {}
        for page, title in (
            (self.home, tr.HOME),
            (self.review, tr.REVIEW),
            (self.editor, tr.EDIT),
            (self.results, tr.RESULTS),
            (self.tools, tr.TOOLS),
        ):
            self.pages.addWidget(page)
            tab = button(
                title, lambda checked=False, target=page: self.show_page(target)
            )
            tab.setCheckable(True)
            top.addWidget(tab)
            self.nav[page] = tab
        self.nav[self.home].setChecked(True)
        self.nav[self.review].setEnabled(False)
        self.nav[self.results].setEnabled(False)
        self.nav[self.editor].setEnabled(False)
        self.editor.run.connect(self.run)
        self.editor.message.connect(self.report)
        self.editor.back.connect(lambda: self.show_page(self.review))
        self.home.open_file.connect(self.open_file)
        self.home.open_folder.connect(self.open_folder)
        self.home.resume.connect(self.open_project)
        self.home.requested.connect(self.run)
        self.tools.requested.connect(self.run)
        self.tools.invalid.connect(self.report)
        self.review.command.connect(self.action)
        self.review.message.connect(self.report)
        self.job = Job(self)
        self.job.line.connect(self.log_line)
        self.job.event.connect(self.event_data)
        self.job.finished.connect(self.finished)
        self.doctor = Job(self)
        self.doctor.event.connect(self.status)
        self.doctor.finished.connect(self.checked)
        self.closing = False
        self.queue: list[list[str]] = []
        row = QHBoxLayout()
        layout.addLayout(row)
        self.state = label(tr.READY)
        row.addWidget(self.state, 2)
        self.progress = QProgressBar(textVisible=False)
        row.addWidget(self.progress, 1)
        self.cancel = button(tr.CANCEL, self.job.cancel)
        self.cancel.setEnabled(False)
        row.addWidget(self.cancel)
        self.retry = button(tr.RETRY, self.restart)
        self.retry.hide()
        row.addWidget(self.retry)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(1000)
        self.log.setFixedHeight(78)
        layout.addWidget(self.log)
        self.environment = label(tr.CHECKING, "quiet")
        layout.addWidget(self.environment)
        self.shortcuts()
        if check:
            self.doctor.start(["doctor", "--json-progress"])

    def shortcuts(self) -> None:
        """Use Qt's platform mapping for Command on macOS."""
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_file)
        QShortcut(QKeySequence("Ctrl+E"), self, activated=self.export)
        for page in (self.review, self.results, self.editor):
            player = page.player
            for key, callback in [
                ("Space", player.toggle),
                ("J", lambda p=player: p.jump(-5000)),
                ("K", player.pause),
                ("L", lambda p=player: p.jump(5000)),
            ]:
                QShortcut(QKeySequence(key), page, activated=callback)
        for i in range(3):
            QShortcut(
                QKeySequence(str(i + 1)),
                self.review,
                activated=lambda index=i: self.review.go(index),
            )
        QShortcut(QKeySequence("R"), self.review, activated=self.review.reject.click)

    def export(self) -> None:
        if self.pages.currentWidget() is self.review:
            self.review.export.click()
        elif self.pages.currentWidget() is self.editor and not self.job.running:
            self.editor.export_dialog()

    def show_page(self, page: QWidget) -> None:
        self.review.player.pause()
        self.results.player.pause()
        self.editor.player.pause()
        self.pages.setCurrentWidget(page)
        for target, tab in self.nav.items():
            tab.setChecked(page is target)
        if page is self.home:
            self.home.refresh()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if not self.job.running and urls and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if not self.job.running:
            self.choose(Path(event.mimeData().urls()[0].toLocalFile()))
            event.acceptProposedAction()

    def open_file(self) -> None:
        if not self.job.running and (path := choose_path(self, "source")):
            self.choose(Path(path))

    def open_folder(self) -> None:
        if path := choose_path(self, "project"):
            self.open_project(Path(path))

    def choose(self, path: Path) -> None:
        if path.is_dir() or path.name == "project.json":
            self.open_project(path if path.is_dir() else path.parent)
        else:
            self.show_page(self.home)
            self.home.choose(path)
            for form in self.tools.forms.values():
                if "source" in form.fields:
                    form.fields["source"].setText(str(path))

    def open_project(
        self, folder: Path, reasons: list[str] | None = None, *, show: bool = True
    ) -> bool:
        """Restore a project independent of its original output layout."""
        folder = folder.expanduser().absolute()
        if (folder / PROJECT_FOLDER / "project.json").is_file():
            folder /= PROJECT_FOLDER
        try:
            project = read_project(folder)
        except (ValueError, OSError) as exc:
            self.report(f"{tr.OPEN_ERROR} · {exc}")
            return False
        key = f"reasons/{project.project_id}/{project.revision}"
        if reasons is not None:
            self.settings.setValue(key, reasons)
        self.home.remember(folder)
        self.review.open(folder, project, self.settings.value(key, [], type=list))
        self.nav[self.review].setEnabled(True)
        self.nav[self.editor].setEnabled(self.editor.folder == folder)
        if show:
            self.show_page(self.review)
        for form in self.tools.forms.values():
            if "project" in form.fields:
                form.fields["project"].setText(str(folder))
        paths = [
            Path(e.path) for e in reversed(project.exports) if Path(e.path).is_file()
        ]
        self.nav[self.results].setEnabled(bool(paths))
        self.results.open(paths)
        return True

    def action(self, command: str) -> None:
        """Compose explicit review, proof and approval steps without blocking."""
        folder = str(self.review.folder)
        if command == "measure":
            self.measure()
        elif command == "edit":
            # Save the reviewed selection first, then correct that edit.
            self.pending_edit = True
            self.run(self.review.selection())
        elif command == "export":
            candidate = self.review.candidate.id
            revision = str(self.review.project.revision)
            self.run(
                [
                    "export",
                    folder,
                    "--candidate",
                    candidate,
                    "--expect-revision",
                    revision,
                ]
            )
        elif command in ("transcribe", "suggest"):
            self.run([command, folder])
        else:
            queue = []
            # Each step expects the revision the previous step printed.
            candidate = ["--candidate", self.review.candidate.id]
            if command == "proof":
                queue.append(
                    ["proof", folder, "--quick", *candidate, "--expect-revision"]
                )
            elif command == "approve":
                queue.extend(
                    [
                        ["proof", folder, *candidate, "--expect-revision"],
                        ["approve", folder, *candidate, "--revision"],
                    ]
                )
            self.run(self.review.selection(), queue)

    def open_editor(self) -> None:
        if self.review.candidate and self.editor.open(
            self.review.folder, self.review.candidate.id
        ):
            self.nav[self.editor].setEnabled(True)
            self.show_page(self.editor)

    def measure(self, edits: int | None = None, active: float | None = None) -> None:
        """Reuse the live measure schema in a project-specific dialog."""
        dialog = QDialog(self)
        dialog.setWindowTitle(tr.MEASURE)
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        form = Form("measure", registry(build_parser())["measure"])
        form.setObjectName("measurement")
        form.fields["project"].setText(str(self.review.folder))
        form.layout().setRowVisible(0, False)
        if self.review.candidate:
            form.fields["candidate"].setText(self.review.candidate.id)
        if edits is not None:
            form.fields["edits"].setText(str(edits))
        if active is not None:
            form.fields["active_min"].setText(f"{active:g}")
        layout.addWidget(form)
        error = label("", "alert")
        layout.addWidget(error)

        def save() -> None:
            try:
                args = form.arguments()
            except ValueError as exc:
                error.setText(str(exc))
                return
            dialog.accept()
            self.run(args)

        layout.addWidget(button(tr.SAVE_MEASURE, save, "primary"))
        layout.addWidget(button(tr.CLOSE, dialog.reject))
        dialog.exec()
        dialog.deleteLater()

    def run(self, args: list[str], queue: list[list[str]] | None = None) -> None:
        if self.job.running:
            return
        if args == ["gui"]:
            self.show_page(self.home)
            return
        self.queue = queue or []
        self.log.clear()
        self.raw = "--json-progress" in args
        self.launch(args)

    def launch(self, args: list[str]) -> None:
        if (
            args[0] in ("auto", "suggest", "transcribe")
            and "--json-progress" not in args
            and "--help" not in args
        ):
            args = [*args, "--json-progress"]
        self.data: dict = {}
        self.paths: list[Path] = []
        self.last_line = ""
        self.review.player.pause()
        self.results.player.pause()
        self.editor.player.pause()
        self.pages.setEnabled(False)
        for tab in self.nav.values():
            tab.setDisabled(True)
        self.cancel.setEnabled(True)
        self.retry.hide()
        self.progress.setRange(0, 0)
        self.state.setText(tr.RUNNING.format(args[0]))
        self.job.start(args)

    def restart(self) -> None:
        self.launch(self.job.args)

    def event_data(self, data: dict) -> None:
        self.data.update(data)
        if path := data.get("path"):
            self.paths.append(Path(path))
        if data.get("total"):
            self.progress.setRange(0, data["total"])
            self.progress.setValue(data["completed"])
        if "checks" in data:
            self.status(data)
        message = data.get("message")
        if not message and "completed" in data and "total" in data:
            message = tr.TRANSCRIBED.format(data["completed"], data["total"])
        if not message and "path" in data:
            message = f"{tr.COMMANDS.get(self.job.args[0], self.job.args[0])} · {data['path']}"
        if message:
            self.state.setText(message[:110])
        if self.raw or not message:
            message = json.dumps(data, ensure_ascii=False)
        self.log.appendPlainText(message)

    def log_line(self, text: str) -> None:
        self.last_line = text
        self.log.appendPlainText(text)

    def report(self, text: str) -> None:
        self.log.appendPlainText(text)
        self.state.setText(text[:150])

    def finished(self, code: int) -> None:
        """Route structured results only after all output has been drained."""
        if self.closing:
            self.close()
            return
        args = self.job.args
        command = args[0]
        editing = self.pages.currentWidget() is self.editor
        if not code and command == "edit" and editing:
            self.editor.edits += bool(self.data.get("changed"))
        if code and command == "review":
            self.pending_edit = False
        if not code and self.queue:
            next_args = self.queue.pop(0)
            if next_args[-1] in ("--revision", "--expect-revision"):
                next_args.append(str(self.data["revision"]))
            self.launch(next_args)
            return
        self.pages.setEnabled(True)
        self.nav[self.home].setEnabled(True)
        self.nav[self.tools].setEnabled(True)
        self.nav[self.review].setEnabled(hasattr(self.review, "folder"))
        self.nav[self.results].setEnabled(bool(self.results.paths))
        self.nav[self.editor].setEnabled(
            self.editor.folder is not None
            and self.editor.folder == getattr(self.review, "folder", None)
        )
        self.cancel.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0 if code else 100)
        self.retry.setVisible(bool(code))
        self.state.setText(tr.DONE)
        if "--help" in args:
            return
        if code:
            error = self.job.error
            if "Candidate eliminated" in error:
                error = tr.QUESTION_LIMIT
            elif "No associated question" in error:
                error = tr.NO_QUESTION
            elif "Missing or incomplete local model" in error:
                error = tr.NO_MODEL
            elif "Total minutes must" in error:
                error = tr.MINUTES_ERROR
            self.report(
                tr.STOPPED if self.job.cancelled else f"{tr.FAIL} · {error or command}"
            )
            if command == "review" and self.pages.currentWidget() is self.review:
                row = self.review.items.currentRow()
                # A selection rejected as stale shows the project as it is now.
                if "başka yerde değişti" in error:
                    self.open_project(Path(args[1]))
                self.review.go(row)
            if (
                command in ("approve", "proof", "export")
                and self.pages.currentWidget() is self.review
            ):
                # A completed selection or full proof can invalidate an earlier approval.
                self.open_project(Path(args[1]))
            if editing and command in ("edit", "approve", "proof", "export"):
                # A failed quick proof still follows a saved correction.
                if self.open_project(Path(args[1]), show=False):
                    self.editor.reload()
            if command != "auto" or not self.paths:
                return
        if command == "init":
            self.open_project(Path(self.last_line))
        elif command == "auto" and "project" in self.data:
            self.open_project(Path(self.data["project"]), self.data.get("reasons"))
        elif command in (
            "review",
            "suggest",
            "proof",
            "approve",
            "export",
            "transcribe",
            "edit",
        ):
            if not self.open_project(
                Path(args[1]), self.data.get("reasons"), show=not editing
            ):
                return
            player = self.editor.player if editing else self.review.player
            if editing:
                self.editor.reload()
            if command in ("proof", "approve") and self.paths:
                player.load(self.paths[-1])
            if command == "review" and self.pending_edit:
                self.pending_edit = False
                self.open_editor()
        if command in ("auto", "export") and self.paths:
            self.results.open(self.paths)
            self.nav[self.results].setEnabled(True)
            self.show_page(self.results)
            if command == "export" and editing:
                # Ask for the pilot measurement right after an edited export.
                edits, active = self.editor.edits, self.editor.minutes()
                QTimer.singleShot(0, lambda: self.measure(edits, active))

    def status(self, data: dict) -> None:
        checks = {c["name"]: c["status"] == "ok" for c in data["checks"]}

        def mark(ok: bool) -> str:
            return "✓" if ok else "✗"

        self.environment.setText(
            tr.STATUS.format(
                data["model"],
                mark(not data["model_error"]),
                mark(data["offline"]),
                mark(
                    all(
                        checks.get(k) for k in ("ffmpeg", "ffprobe", "libass/subtitles")
                    )
                ),
                mark(data["font"]),
            )
        )
        self.environment.setToolTip(data["model_error"])

    def checked(self, code: int) -> None:
        if self.closing:
            self.close()
        elif self.environment.text() == tr.CHECKING:
            self.environment.setText(tr.CHECK_FAILED)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closing = True
        self.editor.player.pause()
        self.review.player.pause()
        self.results.player.pause()
        if self.job.running or self.doctor.running:
            event.ignore()
            self.job.cancel()
            self.doctor.cancel()
        else:
            event.accept()
