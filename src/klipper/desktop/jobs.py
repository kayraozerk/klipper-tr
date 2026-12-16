"""Non-blocking CLI execution with line framing and process-tree cancellation."""

import json
import os
import signal
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

# Cancel: SIGINT to the group, SIGKILL to what is left after the grace period.
GRACE_MS = 1500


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
        self.timer.timeout.connect(self._sweep)
        # The child leads a new session, so its pid is the group id. After a
        # cancel the id is kept (``sweep_group``) until the grace period ends so
        # FFmpeg/Python grandchildren that outlive the CLI can still be stopped.
        self.group = 0
        self.sweep_group = 0
        self.args: list[str] = []
        self.running = False
        self.cancelled = False
        self.error = ""

    def start(self, args: list[str]) -> None:
        """Invoke the installed interpreter directly without a shell."""
        if self.running:
            return
        self.flush()  # finish the previous cancel before a new group exists
        self.args = args.copy()
        self.running = True
        self.cancelled = False
        self.error = ""
        self.group = 0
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
        self.group = self.group or self.process.processId()
        if self.cancelled and self.group and not self.sweep_group:
            self.sweep_group = self.group
            self._signal(self.group, signal.SIGINT)
            self.timer.start(GRACE_MS)

    def _signal(self, group: int, sig: signal.Signals) -> None:
        try:
            os.killpg(group, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def flush(self) -> None:
        """Run a pending post-cancel sweep now, e.g. before the app quits."""
        if self.sweep_group:
            self.timer.stop()
            self._sweep()

    def _sweep(self) -> None:
        """SIGKILL what is left of the cancelled job's group, and nothing else.

        While QProcess still owns the leader, the group id is certainly ours.
        After the leader was reaped its pid can be reused; a live process with
        that pid means the id now belongs to someone else, so it is left alone.
        Otherwise only our orphaned descendants can still carry the id.
        """
        group, self.sweep_group = self.sweep_group, 0
        if not group:
            return
        if self.process.processId() != group:
            try:
                os.kill(group, 0)
            except ProcessLookupError:
                pass
            except PermissionError:
                return
            else:
                return
        self._signal(group, signal.SIGKILL)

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
        if not self.sweep_group:
            self.timer.stop()
        # A cancelled job's sweep still runs when its grace period ends; a job
        # that finished normally is never signalled.
        self.group = 0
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
