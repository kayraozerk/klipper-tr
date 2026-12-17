"""Single-window navigation and asynchronous CLI workflows."""

import json
import math
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import (
    QAction,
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
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QStackedWidget,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from klipper import errors
from klipper.application.layout import project_folder
from klipper.cli import build_parser

from . import preferences as prefs
from . import strings as tr
from .editor import Editor
from .forms import Form, Tools, choose_path, registry
from .home import Home, read_project, title
from .jobs import Job
from .review import Results, Review
from .settings import Settings
from .theme import STYLE, Elided, button, label

# Commands whose progress events carry no stage of their own.
_STAGE_OF = {"transcribe": "transcribe", "suggest": "suggest", "init": "project"}


def remaining(seconds: float) -> str:
    """A rounded, human estimate: '40 sn', '3 dk'."""
    if seconds < 60:
        return f"{max(5, round(seconds / 5) * 5)} sn"
    return f"{math.ceil(seconds / 60)} dk"


class Window(QMainWindow):
    """Coordinate the focused workflow and generated tools with one job queue."""

    def __init__(
        self, *, settings: QSettings | None = None, check: bool = True
    ) -> None:
        super().__init__()
        self.setMinimumSize(1180, 760)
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
        brand = button(tr.TITLE, lambda: self.show_page(self.home), "brand")
        brand.setFlat(True)
        top.addWidget(brand)
        self.crumb = label("", "crumb")
        top.addWidget(self.crumb, 1)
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
        for page, name in (
            (self.home, tr.HOME),
            (self.review, tr.REVIEW),
            (self.editor, tr.EDIT),
            (self.results, tr.RESULTS),
        ):
            self.pages.addWidget(page)
            tab = button(
                name, lambda checked=False, target=page: self.show_page(target), "tab"
            )
            tab.setCheckable(True)
            top.addWidget(tab)
            self.nav[page] = tab
        self.pages.addWidget(self.tools)
        self.more = QToolButton()
        self.more.setObjectName("more")
        self.more.setText(tr.MORE)
        self.more.setToolTip(tr.MORE_TIP)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.more)
        self.advanced = QAction(tr.TOOLS_MENU, self)
        self.advanced.setShortcut(QKeySequence("Ctrl+Shift+G"))
        self.advanced.triggered.connect(lambda: self.show_page(self.tools))
        menu.addAction(self.advanced)
        self.measure_action = QAction(tr.MEASURE, self)
        self.measure_action.triggered.connect(lambda: self.action("measure"))
        menu.addAction(self.measure_action)
        menu.addSeparator()
        self.settings_action = QAction(tr.SETTINGS, self)
        self.settings_action.setShortcut(QKeySequence.StandardKey.Preferences)
        self.settings_action.triggered.connect(self.open_settings)
        menu.addAction(self.settings_action)
        self.more.setMenu(menu)
        self.addActions([self.advanced, self.settings_action])
        top.addWidget(self.more)
        gear = button(tr.GEAR, self.open_settings, "gear")
        gear.setToolTip(tr.SETTINGS_TIP)
        gear.setAccessibleName(tr.SETTINGS)
        top.addWidget(gear)
        self.nav[self.home].setChecked(True)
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
        self.results.message.connect(self.report)
        self.job = Job(self)
        self.job.line.connect(self.log_line)
        self.job.event.connect(self.event_data)
        self.job.finished.connect(self.finished)
        self.doctor = Job(self)
        self.doctor.event.connect(self.status)
        self.doctor.finished.connect(self.checked)
        self.closing = False
        self.queue: list[list[str]] = []
        self.last_code: int | None = None
        self.raw = False
        self.data: dict = {}
        self.paths: list[Path] = []
        self.budget: dict | None = None
        self.deep_notice: str | None = None
        self.phase = ""
        self.mark: tuple[float, int] | None = None
        row = QHBoxLayout()
        layout.addLayout(row)
        self.state = Elided(tr.READY, "", Qt.TextElideMode.ElideRight)
        row.addWidget(self.state, 3)
        self.progress = QProgressBar(textVisible=False)
        row.addWidget(self.progress, 1)
        self.cancel = button(tr.CANCEL, self.job.cancel)
        self.cancel.setEnabled(False)
        self.cancel.hide()
        row.addWidget(self.cancel)
        self.retry = button(tr.RETRY, self.restart)
        self.retry.hide()
        row.addWidget(self.retry)
        self.details = button(tr.DETAILS, self.toggle_log, "link")
        row.addWidget(self.details)
        self.environment = button(tr.CHECKING, self.show_system, "badge")
        self.environment.setFlat(True)
        row.addWidget(self.environment)
        self.system = ""
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(1000)
        self.log.setFixedHeight(110)
        self.log.hide()
        layout.addWidget(self.log)
        self.set_project(None)
        self.shortcuts()
        if check:
            self.doctor.start(["doctor", "--json-progress"])

    # --- navigation ----------------------------------------------------------

    def shortcuts(self) -> None:
        """Use Qt's platform mapping for Command on macOS."""
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_file)
        QShortcut(QKeySequence("Ctrl+E"), self, activated=self.export)
        QShortcut(
            QKeySequence("Ctrl+1"), self, activated=lambda: self.show_page(self.home)
        )
        for page in (self.review, self.results, self.editor):
            player = page.player
            for key, callback in [
                ("Space", player.toggle),
                ("J", lambda p=player: p.jump(-5000)),
                ("K", player.pause),
                ("L", lambda p=player: p.jump(5000)),
            ]:
                QShortcut(QKeySequence(key), page, activated=callback)
        for i in range(9):
            QShortcut(
                QKeySequence(str(i + 1)),
                self.review,
                activated=lambda index=i: self.review.go(index),
            )
        QShortcut(QKeySequence("R"), self.review, activated=self.review.reject.click)

    def set_project(self, folder: Path | None) -> None:
        """Project tabs exist only while a project is open."""
        for page in (self.review, self.editor, self.results):
            self.nav[page].setVisible(folder is not None)
        self.measure_action.setEnabled(folder is not None)
        name = title(folder) if folder is not None else ""
        self.crumb.setText(name)
        self.setWindowTitle(tr.TITLE_PROJECT.format(project=name) if name else tr.TITLE)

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

    def open_settings(self) -> None:
        dialog = Settings(
            self.settings, self, deep="deep_analysis" in self.home.options
        )
        if dialog.exec():
            self.home.refresh()
        dialog.deleteLater()

    def toggle_log(self, visible: bool | None = None) -> None:
        show = not self.log.isVisible() if visible is None else visible
        self.log.setVisible(show)
        self.details.setText(tr.DETAILS_OPEN if show else tr.DETAILS)

    def show_system(self) -> None:
        if self.system:
            QToolTip.showText(
                self.environment.mapToGlobal(QPoint(0, -110)),
                self.system,
                self.environment,
            )
        else:
            self.tools.combo.setCurrentIndex(self.tools.combo.findData("doctor"))
            self.show_page(self.tools)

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
        folder = project_folder(folder)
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
        self.set_project(folder)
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
        self.nav[self.results].setEnabled(True)
        self.results.open(paths, folder.parent)
        return True

    # --- workflows -----------------------------------------------------------

    def action(self, command: str) -> None:
        """Compose explicit review, proof and approval steps without blocking."""
        if not hasattr(self.review, "folder"):
            return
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
        elif command == "transcribe":
            self.run([command, folder])
        elif command == "suggest":
            deep = "deep_analysis" in self.home.options
            fast = deep and not prefs.deep_analysis(self.settings)
            self.run([command, folder, *(["--fast"] if fast else [])])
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
        self.budget: dict | None = None
        self.deep_notice: str | None = None
        self.phase = ""
        self.mark = None
        self.review.player.pause()
        self.results.player.pause()
        self.editor.player.pause()
        self.pages.setEnabled(False)
        for tab in self.nav.values():
            tab.setDisabled(True)
        self.more.setEnabled(False)
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.retry.hide()
        self.progress.setRange(0, 0)
        self.state.setText(tr.STAGES.get(args[0], tr.RUNNING))
        self.job.start(args)

    def restart(self) -> None:
        self.launch(self.job.args)

    def stage_text(self, data: dict) -> str | None:
        """Phase, counts and a remaining-time estimate from one progress event."""
        stage = data.get("stage") or _STAGE_OF.get(self.job.args[0], "")
        if stage != self.phase:
            self.phase, self.mark = stage, None
        phase = tr.PHASES.get(stage)
        total, done = data.get("total"), data.get("completed")
        if phase is None:
            return None
        if not total or done is None:
            return f"{phase}…"
        unit = tr.UNIT_CLIPS if stage == "render" else tr.UNIT_PARTS
        text = tr.PROGRESS.format(stage=phase, done=done, total=total, unit=unit)
        now = time.monotonic()
        if self.mark is None or done < self.mark[1]:
            self.mark = (now, done)
        elif done > self.mark[1] and done < total:
            rate = (now - self.mark[0]) / (done - self.mark[1])
            text = tr.PROGRESS_LEFT.format(
                text=text, left=remaining(rate * (total - done))
            )
        return text

    def event_data(self, data: dict) -> None:
        self.data.update(data)
        if path := data.get("path"):
            self.paths.append(Path(path))
        if data.get("code") == "render_budget":
            self.budget = data
        if data.get("code") == "deep_fallback":
            # Kayra's rule: the fast path is shown, not hidden in the log.
            self.deep_notice = errors.message(
                "deep_fallback", reason=data.get("fallback_reason") or ""
            )
        if data.get("total"):
            self.progress.setRange(0, data["total"])
            self.progress.setValue(data["completed"])
        if "checks" in data:
            self.status(data)
        message = self.stage_text(data) or data.get("message")
        if self.job.args[0] == "auto" and self.phase:
            self.home.show_stages(self.phase)
        if not message and "completed" in data and "total" in data:
            message = tr.TRANSCRIBED.format(data["completed"], data["total"])
        if message:
            self.state.setText(message[:140])
        log = data.get("message") or ""
        if self.raw or not log:
            log = json.dumps(data, ensure_ascii=False)
        self.log.appendPlainText(log)

    def log_line(self, text: str) -> None:
        self.last_line = text
        self.log.appendPlainText(text)

    def report(self, text: str) -> None:
        self.log.appendPlainText(text)
        self.state.setText(text[:180])

    def failure_text(self, command: str) -> tuple[str | None, str]:
        """Resolve the CLI's error code through the shared catalogue."""
        failure = self.job.failure
        if failure:
            code = failure.get("error")
            params = failure.get("params") or {}
            text = (
                failure.get("message", "")
                if code in ("invalid_input", "language_mismatch")
                else errors.message(code, **params)
            )
            return code, text
        return None, self.job.error or command

    def ask_budget(self, message: str) -> bool:
        """Confirm a long render; tests replace this method."""
        box = QMessageBox(self)
        box.setWindowTitle(tr.BUDGET_TITLE)
        box.setText(tr.BUDGET_ASK.format(message=message))
        yes = box.addButton(tr.BUDGET_YES, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr.BUDGET_NO, QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def budget_message(self) -> str:
        data = self.budget or {}
        return errors.message(
            "render_budget",
            clips=data.get("clips", "?"),
            minutes=math.ceil(int(data.get("estimate_s", 0)) / 60),
            limit=data.get("limit_min", 10),
        )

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
        self.last_code = code
        self.pages.setEnabled(True)
        self.more.setEnabled(True)
        self.nav[self.home].setEnabled(True)
        self.nav[self.review].setEnabled(hasattr(self.review, "folder"))
        self.nav[self.results].setEnabled(hasattr(self.review, "folder"))
        self.nav[self.editor].setEnabled(
            self.editor.folder is not None
            and self.editor.folder == getattr(self.review, "folder", None)
        )
        self.cancel.setEnabled(False)
        self.cancel.hide()
        self.home.show_stages(None)
        self.progress.setRange(0, 100)
        self.progress.setValue(0 if code else 100)
        self.retry.setVisible(bool(code))
        self.state.setText(tr.DONE)
        if "--help" in args:
            return
        if code and self.budget is not None and not self.job.cancelled:
            self.retry.hide()
            if self.ask_budget(self.budget_message()):
                self.launch([*args, "--yes"])
                return
            self.last_code = 0
            if "project" in self.data:
                self.open_project(Path(self.data["project"]), self.data.get("reasons"))
            self.report(tr.BUDGET_SKIPPED)
            return
        if code:
            error_code, error = self.failure_text(command)
            self.report(tr.STOPPED if self.job.cancelled else f"{tr.FAIL} · {error}")
            if not self.job.cancelled:
                self.toggle_log(True)
            if command == "review" and self.pages.currentWidget() is self.review:
                row = self.review.items.currentRow()
                # A selection rejected as stale shows the project as it is now.
                if error_code == "project_stale":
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
            if not code:
                self.state.setText(
                    tr.CLIPS_READY.format(count=len(self.paths))
                    if self.paths
                    else tr.NO_CLIPS
                )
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
        if command in ("auto", "suggest") and self.deep_notice and not code:
            self.state.setText(f"{self.state.text()} · {self.deep_notice}"[:240])
            self.state.setToolTip(self.deep_notice)
        if command in ("auto", "export") and self.paths:
            folder = getattr(self.review, "folder", None)
            self.results.open(self.paths, folder.parent if folder else None)
            self.nav[self.results].setEnabled(True)
            self.show_page(self.results)
            if command == "export" and editing:
                # Ask for the pilot measurement right after an edited export.
                edits, active = self.editor.edits, self.editor.minutes()
                QTimer.singleShot(0, lambda: self.measure(edits, active))

    # --- system status -------------------------------------------------------

    def status(self, data: dict) -> None:
        checks = {c["name"]: c["status"] == "ok" for c in data["checks"]}
        marks = {
            "model_ok": not data["model_error"],
            "offline": data["offline"],
            "ffmpeg": all(
                checks.get(k) for k in ("ffmpeg", "ffprobe", "libass/subtitles")
            ),
            "font": data["font"],
        }
        self.system = tr.STATUS_ITEMS.format(
            model=data["model"], **{k: "✓" if v else "✗" for k, v in marks.items()}
        )
        if data["model_error"]:
            self.system += f"\n\n{data['model_error']}"
        issues = sum(not ok for ok in marks.values())
        self.environment.setText(
            tr.SYSTEM_ISSUES.format(count=issues) if issues else tr.SYSTEM_OK
        )
        self.environment.setObjectName("alertbadge" if issues else "badge")
        self.environment.style().polish(self.environment)
        self.environment.setToolTip(self.system)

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
            self.job.flush()
            self.doctor.flush()
            event.accept()
