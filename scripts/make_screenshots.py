"""Capture the README screenshots from a synthetic project (offscreen Qt).

Usage: QT_QPA_PLATFORM=offscreen uv run --group gui python scripts/make_screenshots.py PROJECT_DIR
PROJECT_DIR is the video folder written by `scripts/make_demo.sh`.
"""

import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from klipper.desktop.window import Window

OUT = Path(__file__).resolve().parent.parent / "docs" / "assets"


def main(project: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    settings = QSettings(
        str(Path(tempfile.mkdtemp()) / "ui.ini"), QSettings.Format.IniFormat
    )
    window = Window(settings=settings, check=False)
    window.resize(1280, 800)
    window.show()
    app.processEvents()

    def shot(name: str) -> None:
        app.processEvents()
        window.grab().save(str(OUT / name))
        print("wrote", OUT / name)

    window.home.remember(project / ".klipper")
    window.home.refresh()
    shot("screen-home.png")
    window.open_project(project / ".klipper")
    shot("screen-candidates.png")
    window.open_editor()
    shot("screen-edit.png")
    window.editor.tabs.setCurrentIndex(2)
    shot("screen-framing.png")
    window.show_page(window.tools)
    shot("screen-tools.png")
    window.closing = True


if __name__ == "__main__":
    main(Path(sys.argv[1]))
