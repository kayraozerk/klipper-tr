"""Optional PySide6 desktop entry point."""

import sys

ALREADY_OPEN = "Klipper zaten açık; mevcut pencere öne getirildi."


def main() -> int:
    """Start a single-window application without importing Qt in CLI mode.

    A second launch does not open another window; it raises the first one.
    """
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        from .strings import MISSING_GUI

        print(MISSING_GUI, file=sys.stderr)
        return 1
    from .instance import Instance, bring_to_front, notify, server_name

    app = QApplication.instance() or QApplication([sys.argv[0]])
    name = server_name()
    instance = Instance(name, app)
    if not instance.primary:
        notify(name, wait=2.0)
        print(ALREADY_OPEN, file=sys.stderr)
        return 0
    from .window import Window

    app.setStyle("Fusion")
    window = Window()
    instance.activated.connect(lambda: bring_to_front(window))
    window.show()
    return app.exec()
