"""Non-blocking CLI execution with line framing and process-tree cancellation."""

import json
import os
import signal
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal


class Job(QObject):
    """Run one CLI invocation at a time, retaining arguments for retry."""

    line = Signal(str)
    event = Signal(dict)
    finished = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.process.readyReadStandardOutput.connect(self._stdout)
        self.process.readyReadStandardError.connect(self._stderr)
        self.process.errorOccurred.connect(self._error)
        self.process.finished.connect(self._finish)
        self.process.started.connect(self._started)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._kill)
        self.args: list[str] = []
        self.running = False
        self.cancelled = False
        self.error = ""

    def start(self, args: list[str]) -> None:
        """Invoke the installed interpreter directly without a shell."""
        if self.running:
            return
        self.args = args.copy()
        self.running = True
        self.cancelled = False
        self.error = ""
        self.buffers = [b"", b""]
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        self.process.setProcessEnvironment(env)
        self.process.start(sys.executable, ["-m", "klipper", *args])

    def restart(self) -> None:
        if self.args:
            self.start(self.args)

    def cancel(self) -> None:
        """Give Python and its FFmpeg children a chance to clean up."""
        if self.running:
            self.cancelled = True
            self._started()

    def _started(self) -> None:
        if self.cancelled and self.process.processId():
            self._signal(signal.SIGINT)
            self.timer.start(2000)

    def _signal(self, sig: signal.Signals) -> None:
        pid = self.process.processId()
        if pid:
            try:
                os.killpg(pid, sig)
            except ProcessLookupError:
                pass

    def _kill(self) -> None:
        self._signal(signal.SIGKILL)

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.error = self.process.errorString()
            self.line.emit(self.error)
            self._finish(1)

    def _stdout(self) -> None:
        self._read(0, bytes(self.process.readAllStandardOutput()))

    def _stderr(self) -> None:
        self._read(1, bytes(self.process.readAllStandardError()))

    def _read(self, channel: int, chunk: bytes) -> None:
        lines = (self.buffers[channel] + chunk).split(b"\n")
        self.buffers[channel] = lines.pop()
        for raw in lines:
            text = raw.decode("utf-8", "replace").rstrip("\r")
            if not text:
                continue
            if channel:
                self.error = text
            elif text.startswith("{"):
                try:
                    data = json.loads(text)
                except ValueError:
                    pass
                else:
                    if isinstance(data, dict):
                        self.event.emit(data)
                        continue
            self.line.emit(text)

    def _finish(
        self, code: int, status: QProcess.ExitStatus = QProcess.ExitStatus.NormalExit
    ) -> None:
        self.timer.stop()
        self._stdout()
        self._stderr()
        for channel in (0, 1):
            self._read(channel, b"\n")
        self.running = False
        self.finished.emit(
            130
            if self.cancelled
            else (code or int(status == QProcess.ExitStatus.CrashExit))
        )
