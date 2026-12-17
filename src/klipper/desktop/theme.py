"""Shared dark palette and small layout helpers."""

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy

STYLE = """
QWidget {background:#12161e;color:#e5eaf3;font-size:14px;}
QLabel {background:transparent;}
QLabel#title {font-size:23px;font-weight:700;}
QLabel#brand {font-size:26px;font-weight:800;color:#68e3c1;}
QLabel#quiet {color:#a1b2c8;}
QLabel#alert {color:#ffbd80;}
QPushButton, QComboBox, QLineEdit, QPlainTextEdit, QListWidget {
  border:1px solid #343f50;background:#1c2330;border-radius:7px;padding:7px 12px;
}
QPushButton {font-weight:600;min-height:18px;}
QPushButton:hover, QPushButton:focus, QLineEdit:focus, QComboBox:focus {border-color:#68e3c1;}
QPushButton:checked, QListWidget::item:selected {background:#24453f;color:#82ffda;}
QPushButton#primary {background:#68e3c1;color:#0c2923;border:0;}
QPushButton#hero {background:#68e3c1;color:#0c2923;font-size:19px;min-height:42px;}
QPushButton#hero:hover, QPushButton#primary:hover {background:#9ff5de;}
QPushButton:disabled, QPushButton#primary:disabled {color:#717e94;background:#1a202b;}
QListWidget::item {padding:12px 5px;border-bottom:1px solid #323c4c;}
QListWidget::item:hover {background:#263244;}
QFrame#drop {border:2px dashed #415672;border-radius:14px;background:#171e29;}
QPlainTextEdit {font-size:12px;padding:4px;color:#b7c6d9;}
QProgressBar {border:none;background:#253041;border-radius:4px;max-height:8px;}
QProgressBar::chunk {background:#68e3c1;border-radius:4px;}
QScrollArea {border:0;}
QPlainTextEdit#details {font-size:14px;padding:10px;color:#e5eaf3;}
QCheckBox {spacing:9px;background:transparent;}
QCheckBox::indicator:unchecked {background:#242d3c;border:1px solid #8493aa;border-radius:4px;}
QCheckBox::indicator:checked {background:#249373;border:1px solid #68e3c1;border-radius:4px;}
QCheckBox::indicator:indeterminate {background:#91a7cc;border:3px solid #38445b;border-radius:4px;}
QCheckBox::indicator {width:17px;height:17px;}
QToolTip {background:#243140;color:white;}
QPushButton#brand {font-size:26px;font-weight:800;color:#68e3c1;border:0;background:transparent;padding:0 14px 0 0;}
QLabel#crumb {color:#a1b2c8;font-size:15px;}
QPushButton#tab {border:0;background:transparent;padding:7px 14px;color:#a1b2c8;}
QPushButton#tab:checked {background:#24453f;color:#82ffda;}
QPushButton#tab:hover {color:#e5eaf3;}
QPushButton#link, QPushButton#badge {border:0;background:transparent;color:#68e3c1;font-weight:600;padding:4px 6px;}
QPushButton#link:hover, QPushButton#badge:hover {color:#9ff5de;text-decoration:underline;}
QPushButton#alertbadge {border:0;background:transparent;color:#ffbd80;font-weight:600;padding:4px 6px;}
QPushButton#gear {font-size:18px;padding:4px 10px;}
QToolButton#more {border:1px solid #343f50;background:#1c2330;border-radius:7px;padding:5px 12px;font-size:16px;}
QToolButton#more::menu-indicator {image:none;}
QLabel#path {color:#e5eaf3;font-family:Menlo,monospace;font-size:12px;}
QSpinBox {border:1px solid #343f50;background:#1c2330;border-radius:7px;padding:6px 10px;}
QMenu {background:#1c2330;border:1px solid #343f50;}
QMenu::item {padding:7px 22px;}
QMenu::item:selected {background:#24453f;color:#82ffda;}
QPushButton#hero:disabled {background:#2a4a43;color:#7fa69b;}
QWidget#pane, QStackedWidget#panes {background:transparent;}
QScrollBar:vertical {background:#171e29;width:10px;margin:0;}
QScrollBar::handle:vertical {background:#343f50;border-radius:5px;min-height:30px;}
QScrollBar::add-line, QScrollBar::sub-line {height:0;width:0;}
QScrollBar:horizontal {background:#171e29;height:10px;margin:0;}
QScrollBar::handle:horizontal {background:#343f50;border-radius:5px;min-width:30px;}
QLabel#stages {font-size:15px;line-height:150%;}
"""


def label(text: str, kind: str = "") -> QLabel:
    """Keep user content out of rich text rendering."""
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(kind)
    widget.setWordWrap(True)
    return widget


def button(text: str, callback: Callable, kind: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(kind)
    widget.clicked.connect(callback)
    return widget


class Elided(QLabel):
    """One line that shortens in the middle instead of widening its parent.

    ``text()`` keeps the full value; the tooltip shows it when shortened.
    """

    def __init__(
        self, text: str = "", kind: str = "", mode=Qt.TextElideMode.ElideMiddle
    ):
        super().__init__(text)
        self.setObjectName(kind)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(60)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        rect = self.contentsRect()
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        shown = self.fontMetrics().elidedText(self.text(), self.mode, rect.width())
        painter.drawText(
            rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown
        )
