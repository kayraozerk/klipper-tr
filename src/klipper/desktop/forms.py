"""Generate widgets and argv directly from the live argparse tree."""

import argparse
import shlex
from html import escape
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, Signal
from PySide6.QtGui import QDoubleValidator, QGuiApplication, QIntValidator, QValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from klipper.cli import build_parser
from klipper.cli.session import _limit, project, replace_arguments

from . import strings as tr
from .theme import label as label_widget

FLAG_STYLE = "color:#8493aa;font-family:Menlo,monospace;font-size:12px"


def registry(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """Keep argparse introspection in one place, including future commands."""
    return {
        name: sub
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for name, sub in action.choices.items()
    }


def _is_path(action: argparse.Action) -> bool:
    """Treat plain paths and resolved project folders alike."""
    return action.type is Path or action.type is project


def choose_path(parent: QWidget, dest: str) -> str:
    """Pick an input, a destination file or a project/output directory."""
    if dest in {"project", "out"} or dest.endswith(("_dir", "_folder")):
        return QFileDialog.getExistingDirectory(parent, tr.FOLDER)
    if dest == "output":
        return QFileDialog.getSaveFileName(parent, tr.SAVE)[0]
    return QFileDialog.getOpenFileName(parent, tr.FILE)[0]


class _LimitValidator(QValidator):
    def validate(self, text: str, position: int) -> tuple[QValidator.State, str, int]:
        if not text:
            return QValidator.State.Intermediate, text, position
        try:
            _limit(text)
        except argparse.ArgumentTypeError:
            return QValidator.State.Invalid, text, position
        return QValidator.State.Acceptable, text, position


class Form(QWidget):
    """Represent one command without requiring CLI quoting for single values."""

    def __init__(self, name: str, parser: argparse.ArgumentParser) -> None:
        super().__init__()
        self.name = name
        self.fields: dict[str, QLineEdit | QComboBox | QCheckBox] = {}
        self.actions = [
            a
            for a in parser._actions
            if not isinstance(a, argparse._HelpAction) and a.help != argparse.SUPPRESS
        ]
        layout = QFormLayout(self)
        layout.setVerticalSpacing(15)
        layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for action in self.actions:
            dest = action.dest
            title = tr.FIELDS.get(dest, action.help or dest)
            flags = " / ".join(action.option_strings)
            row = QHBoxLayout()
            if action.nargs == 0:
                field = QCheckBox(title)
                if isinstance(action, argparse.BooleanOptionalAction):
                    if action.default is None:
                        field.setTristate(True)
                        field.setCheckState(Qt.CheckState.PartiallyChecked)
                        row.addWidget(QLabel(tr.DEFAULT + "  −"))
                    else:
                        field.setChecked(action.default)
                title = ""
            elif action.choices is not None and action.nargs in (None, "?"):
                field = QComboBox()
                if not action.required:
                    field.addItem(tr.DEFAULT, None)
                for choice in action.choices:
                    field.addItem(tr.CHOICES.get(str(choice), str(choice)), str(choice))
                if action.default is not None:
                    field.setCurrentIndex(max(0, field.findData(str(action.default))))
            else:
                field = QLineEdit()
                if action.type is _limit:
                    field.setValidator(_LimitValidator(field))
                elif (
                    action.type is int
                    or getattr(action.type, "__name__", "") == "_count"
                ):
                    field.setValidator(QIntValidator(field))
                elif action.type is float or getattr(action.type, "__name__", "") in {
                    "_minutes",
                    "_milliseconds",
                }:
                    validator = QDoubleValidator(field)
                    validator.setLocale(QLocale.c())
                    field.setValidator(validator)
                if action.default is not None:
                    field.setPlaceholderText(tr.DEFAULT_HINT.format(action.default))
            field.setObjectName(dest)
            row.addWidget(field, 1)
            if _is_path(action):
                browse = QPushButton(tr.BROWSE)
                browse.clicked.connect(lambda checked=False, key=dest: self.browse(key))
                row.addWidget(browse)
            self.fields[dest] = field
            label = QLabel(
                escape(("* " if action.required else "") + title)
                + ("<br>" if title and flags else "")
                + (
                    f"<span style='{FLAG_STYLE}'>{escape(flags)}</span>"
                    if flags
                    else ""
                )
            )
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setBuddy(field)
            field.setToolTip(tr.FIELDS.get(dest, action.help or dest))
            label.setToolTip(field.toolTip())
            layout.addRow(label, row)
        if any(a.required for a in self.actions):
            layout.addRow(QLabel(tr.REQUIRED))

    def browse(self, dest: str) -> None:
        """Keep an existing value when the chooser is dismissed."""
        if value := choose_path(self, dest):
            self.fields[dest].setText(value)

    def arguments(self) -> list[str]:
        """Return subprocess arguments, preserving optional and negative flags."""
        argv = [self.name]
        for action in self.actions:
            field = self.fields[action.dest]
            options = action.option_strings
            if isinstance(field, QCheckBox):
                if isinstance(action, argparse.BooleanOptionalAction):
                    if field.checkState() != Qt.CheckState.PartiallyChecked:
                        argv.append(
                            next(
                                flag
                                for flag in options
                                if flag.startswith("--no-") != field.isChecked()
                            )
                        )
                elif field.isChecked():
                    argv.append(options[-1])
                continue
            value = (
                field.currentData() if isinstance(field, QComboBox) else field.text()
            )
            title = tr.FIELDS.get(action.dest, action.dest)
            if not value:
                if action.required:
                    raise ValueError(tr.MISSING.format(title))
                continue
            if _is_path(action):
                value = str(Path(value).expanduser())
                if not options and value.startswith("-"):
                    value = f"./{value}"
            repeated = isinstance(action, argparse._AppendAction)
            values = (
                shlex.split(value)
                if repeated or action.nargs not in (None, "?")
                else [value]
            )
            if "--replace" in options:
                if len(values) != action.nargs:
                    raise ValueError(tr.INVALID.format(title))
                argv.extend(replace_arguments(*values))
                continue
            if options and "--" in values:
                raise ValueError(tr.DASH_SEPARATOR.format(field=title))
            if action.type:
                try:
                    for item in values:
                        action.type(item)
                except (ValueError, argparse.ArgumentTypeError) as exc:
                    raise ValueError(tr.INVALID.format(title)) from exc
            if options and action.nargs in (None, "?"):
                # Bind each value to its flag so argparse accepts a leading dash.
                argv.extend(f"{options[-1]}={item}" for item in values)
                continue
            if options:
                argv.append(options[-1])
            argv.extend(values)
        return argv


class Tools(QWidget):
    """Gelişmiş: a form for each command and access to the CLI's own help."""

    requested = Signal(list)
    invalid = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(label_widget(tr.TOOLS_MENU, "title"))
        top = QHBoxLayout()
        self.combo = QComboBox()
        top.addWidget(self.combo, 1)
        help_button = QPushButton(tr.HELP)
        help_button.clicked.connect(
            lambda: self.requested.emit([self.combo.currentData(), "--help"])
        )
        top.addWidget(help_button)
        general = QPushButton(tr.GENERAL_HELP)
        general.clicked.connect(lambda: self.requested.emit(["--help"]))
        top.addWidget(general)
        version = QPushButton(tr.VERSION)
        version.clicked.connect(lambda: self.requested.emit(["--version"]))
        top.addWidget(version)
        layout.addLayout(top)
        layout.addWidget(label_widget(tr.ADVANCED_NOTE, "quiet"))
        stack = QStackedWidget()
        self.forms = {}
        for name, parser in registry(build_parser()).items():
            self.combo.addItem(
                tr.COMMAND_ROW.format(
                    title=tr.COMMANDS.get(name, parser.description or name), name=name
                ),
                name,
            )
            self.forms[name] = Form(name, parser)
            stack.addWidget(self.forms[name])
        self.combo.currentIndexChanged.connect(stack.setCurrentIndex)
        self.combo.setCurrentIndex(max(0, self.combo.findData("auto")))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(stack)
        layout.addWidget(scroll)
        row = QHBoxLayout()
        row.addStretch()
        copy = QPushButton(tr.COPY_COMMAND)
        copy.clicked.connect(self.copy)
        row.addWidget(copy)
        run = QPushButton(tr.START)
        run.setObjectName("primary")
        run.clicked.connect(self.submit)
        row.addWidget(run)
        layout.addLayout(row)

    def command_line(self) -> str:
        """The same call as a terminal command, quoted for the shell."""
        args = self.forms[self.combo.currentData()].arguments()
        return shlex.join(["klipper", *args])

    def copy(self) -> None:
        try:
            QGuiApplication.clipboard().setText(self.command_line())
        except ValueError as exc:
            self.invalid.emit(str(exc))
        else:
            self.invalid.emit(tr.COPIED)

    def submit(self) -> None:
        """Validate required entries before dispatch."""
        try:
            self.requested.emit(self.forms[self.combo.currentData()].arguments())
        except ValueError as exc:
            self.invalid.emit(str(exc))
