"""⚙ Ayarlar: defaults for new runs, each with a CLI equivalent."""

from importlib.metadata import version
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from klipper.application.layout import output_root
from klipper.selection import MAX_CANDIDATES

from . import preferences as prefs
from . import strings as tr
from .theme import Elided, button, label


class Settings(QDialog):
    """Edit saved preferences; nothing is written until Kaydet."""

    def __init__(
        self, settings: QSettings, parent: QWidget | None = None, *, deep: bool = False
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("settings")
        self.setWindowTitle(tr.SETTINGS_TITLE)
        self.setMinimumWidth(620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        form = QFormLayout()
        form.setVerticalSpacing(14)
        layout.addLayout(form)

        self.chosen: Path | None = prefs.saved_output(settings)
        where = QHBoxLayout()
        self.output = Elided("", "path")
        where.addWidget(self.output, 1)
        where.addWidget(button(tr.OUTPUT_CHANGE, self.choose_output))
        where.addWidget(button(tr.SET_RESET, self.reset_output))
        form.addRow(tr.SET_OUTPUT, where)
        self.environment = label(tr.OUTPUT_ENV, "quiet")
        form.addRow("", self.environment)

        self.limit = QSpinBox()
        self.limit.setObjectName("limit")
        self.limit.setRange(0, MAX_CANDIDATES)
        self.limit.setSpecialValueText(tr.LIMIT_AUTO)
        self.limit.setSuffix(tr.LIMIT_SUFFIX)
        self.limit.setValue(prefs.limit(settings))
        form.addRow(tr.SET_LIMIT, self.limit)

        self.sensitivity = QComboBox()
        self.sensitivity.setObjectName("sensitivity")
        for key, text in tr.SENSITIVITIES.items():
            self.sensitivity.addItem(text, key)
        self.sensitivity.setCurrentIndex(
            self.sensitivity.findData(prefs.sensitivity(settings))
        )
        form.addRow(tr.SET_SENSITIVITY, self.sensitivity)

        self.deep = QCheckBox(tr.SET_DEEP)
        self.deep.setToolTip(tr.DEEP_TIP)
        self.deep.setChecked(prefs.deep_analysis(settings))
        # Shown once package 17 gives the CLI a --deep-analysis option.
        self.deep.setVisible(deep)
        form.addRow("", self.deep)

        self.permission = QCheckBox(tr.SET_PERMISSION)
        self.permission.setToolTip(tr.SET_PERMISSION_TIP)
        self.permission.setChecked(prefs.permission(settings))
        form.addRow("", self.permission)

        form.addRow(
            "", label(tr.SET_VERSION.format(version=version("klipper-tr")), "quiet")
        )
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button(tr.CLOSE, self.reject))
        row.addWidget(button(tr.SET_SAVE, self.save, "primary"))
        layout.addLayout(row)
        self.show_output()

    def show_output(self) -> None:
        """The saved choice, or the default it would fall back to."""
        _, rule = prefs.output(self.settings, None)
        self.output.setText(str(output_root(self.chosen)))
        # The environment variable outranks the saved choice; say so.
        self.environment.setVisible(rule == "environment")

    def choose_output(self) -> None:
        start = str(self.chosen or output_root())
        if folder := QFileDialog.getExistingDirectory(self, tr.FOLDER, start):
            self.chosen = Path(folder)
            self.show_output()

    def reset_output(self) -> None:
        self.chosen = None
        self.show_output()

    def save(self) -> None:
        if self.chosen is None:
            self.settings.remove(prefs.OUTPUT)
        else:
            self.settings.setValue(prefs.OUTPUT, str(self.chosen))
        self.settings.setValue(prefs.LIMIT, self.limit.value())
        self.settings.setValue(prefs.SENSITIVITY, self.sensitivity.currentData())
        self.settings.setValue(prefs.DEEP, self.deep.isChecked())
        self.settings.setValue(prefs.PERMISSION, self.permission.isChecked())
        self.accept()
