"""Single desktop instance: a second launch raises the first window."""

import fcntl
import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_MESSAGE = b"raise\n"
TIMEOUT_MS = 500


def server_name() -> str:
    """Name one instance per user settings directory (and per OS user)."""
    if home := os.environ.get("KLIPPER_HOME"):
        settings = Path(home).expanduser()
    else:
        settings = Path.home()
    user = f"{os.getuid() if hasattr(os, 'getuid') else ''}:{settings.resolve()}"
    return "klipper-" + hashlib.sha256(user.encode()).hexdigest()[:16]


def notify(name: str, wait: float = 0.0) -> bool:
    """Ask a running instance to come to the front; False when none answers.

    ``wait`` covers a first instance that holds the lock but is still starting.
    """
    deadline = time.monotonic() + wait
    while not _notify(name):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _notify(name: str) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(TIMEOUT_MS):
        return False
    socket.write(_MESSAGE)
    socket.flush()
    socket.waitForBytesWritten(TIMEOUT_MS)
    socket.disconnectFromServer()
    return True


def claim(
    name: str, parent: QObject | None = None, attempts: int = 3, wait: float = 2.0
) -> "Instance | None":
    """Become the primary instance, or raise the existing one and return None.

    When the owner cannot be reached (it is still starting, or it died right
    after we saw its lock) the lock is tried again; failing that, this launch
    opens its own window rather than claiming a window came to the front.
    """
    instance = Instance(name, parent)
    for _ in range(attempts):
        if instance.primary:
            return instance
        if notify(name, wait=wait):
            instance.deleteLater()
            return None
        instance.deleteLater()
        instance = Instance(name, parent)
    if not instance.primary:
        print(
            "Açık Klipper penceresine ulaşılamadı; yeni pencere açılıyor.",
            file=sys.stderr,
        )
    return instance


class Instance(QObject):
    """Listen for later launches and emit ``activated`` for each of them."""

    activated = Signal()

    def __init__(self, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connection)
        # An advisory lock, released by the OS even after a crash, decides
        # ownership; Qt's listen() may silently take over an existing name.
        self._lock = (Path(tempfile.gettempdir()) / f"{name}.lock").open("ab")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            self.primary = False
            return
        self.primary = True
        # A crashed instance leaves its socket file behind on Unix.
        QLocalServer.removeServer(name)
        if not self.server.listen(name):
            # Nobody could reach this window; do not make later launches
            # believe it exists. They will open their own window instead.
            self._lock.close()
            print(
                f"Tek pencere koruması kurulamadı: {self.server.errorString()}",
                file=sys.stderr,
            )

    def close(self) -> None:
        """Stop listening and give up ownership."""
        self.server.close()
        if self.primary and not self._lock.closed:
            self._lock.close()

    def _connection(self) -> None:
        while socket := self.server.nextPendingConnection():
            # The message is one short line; read it synchronously so no
            # callbacks outlive this object.
            if socket.bytesAvailable() or socket.waitForReadyRead(TIMEOUT_MS):
                if bytes(socket.readAll()).startswith(_MESSAGE.strip()):
                    self.activated.emit()
            socket.disconnectFromServer()
            socket.deleteLater()


def bring_to_front(window: object) -> None:
    """Restore, raise and focus the existing main window."""
    window.showNormal()  # type: ignore[attr-defined]
    window.raise_()  # type: ignore[attr-defined]
    window.activateWindow()  # type: ignore[attr-defined]
