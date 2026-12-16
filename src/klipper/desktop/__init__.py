"""Optional PySide6 desktop entry point."""

import sys


def main() -> int:
    """Start a single-window application without importing Qt in CLI mode."""
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        from .strings import MISSING_GUI

        print(MISSING_GUI, file=sys.stderr)
        return 1
    from .window import Window

    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    window = Window()
    window.show()
    return app.exec()
