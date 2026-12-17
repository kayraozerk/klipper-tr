"""Non-blocking CLI execution with line framing and process-tree cancellation."""

import json
import os
import signal
import subprocess
import sys

from PySide6.QtCore import QObject, QTimer, Signal

from klipper.cli.failure import EVENTS

# Cancel: SIGINT to the group, SIGKILL to what is left after the grace period.
GRACE_MS = 1500


def _in_session(pid: int, session: int) -> bool:
    try:
        return os.getsid(pid) == session
    except (ProcessLookupError, PermissionError):
        return False


def _group_members(group: int) -> dict[int, str]:
    """Capture other members of the group and their process start times."""
    try:
        listing = subprocess.run(
            ["ps", "-axo", "pid=,pgid=,lstart="],
            capture_output=True,
            text=True,
            check=True,
            timeout=0.2,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    members = {}
    for line in listing.stdout.splitlines():
        fields = line.split(maxsplit=2)
        if len(fields) == 3 and fields[1] == str(group) and fields[0] != str(group):
            members[int(fields[0])] = fields[2]
    return members


class Job(QObject):
    """Run one CLI invocation at a time, retaining arguments for retry."""

    line = Signal(str)
    event = Signal(dict)
    finished = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process: subprocess.Popen[bytes] | None = None
        self.output_timer = QTimer(self, interval=20)
        self.output_timer.timeout.connect(self._poll)
        self.cancel_timer = QTimer(self, singleShot=True)
        self.cancel_timer.timeout.connect(self._sweep)
        self.members: dict[int, str] = {}
        self.args: list[str] = []
        self.running = False
        self.cancelled = False
        self.error = ""
        # The CLI's coded failure: {"error": code, "message", "params", "detail"}.
        self.failure: dict | None = None

    def start(self, args: list[str]) -> None:
        """Invoke the installed interpreter directly in its own session."""
        if self.running:
            return
        self.flush()
        self.args = args.copy()
        self.running = True
        self.cancelled = False
        self.error = ""
        self.failure = None
        self.buffers = [b"", b""]
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "klipper", *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={**os.environ, "PYTHONUNBUFFERED": "1", EVENTS: "1"},
                start_new_session=True,
            )
        except OSError as error:
            self.process = None
            self.error = str(error)
            self.line.emit(self.error)
            self._finish(1)
            return
        for pipe in (self.process.stdout, self.process.stderr):
            assert pipe is not None
            os.set_blocking(pipe.fileno(), False)
        self.output_timer.start()

    def restart(self) -> None:
        if self.args:
            self.start(self.args)

    def cancel(self) -> None:
        """Give Python and its FFmpeg children a chance to clean up."""
        if not self.running or self.cancelled:
            return
        self.cancelled = True
        process = self.process
        if process is None:
            return
        # Record the session's members even when the CLI leader has already
        # exited: its FFmpeg or Python children may still be running and must
        # get the same grace period and forced stop.
        self.members = {
            pid: started
            for pid, started in _group_members(process.pid).items()
            if _in_session(pid, process.pid)
        }
        if not self.members and not self._live_leader(process):
            return
        self._signal(process, signal.SIGINT)
        self.cancel_timer.start(GRACE_MS)

    @staticmethod
    def _live_leader(process: subprocess.Popen[bytes]) -> bool:
        # This thread alone polls the child. If it exits just after poll(),
        # its unreaped PID cannot be reassigned before the group signal.
        return process.poll() is None and _in_session(process.pid, process.pid)

    def _signal(self, process: subprocess.Popen[bytes], sig: signal.Signals) -> None:
        if self._live_leader(process):
            try:
                os.killpg(process.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        elif self.members:
            for pid, started in _group_members(process.pid).items():
                if self.members.get(pid) == started and _in_session(pid, process.pid):
                    try:
                        os.kill(pid, sig)
                    except (ProcessLookupError, PermissionError):
                        pass

    def flush(self) -> None:
        """Run a pending post-cancel sweep now, e.g. before the app quits."""
        if self.cancel_timer.isActive():
            self.cancel_timer.stop()
            self._sweep()

    def _sweep(self) -> None:
        if self.process is not None:
            self._signal(self.process, signal.SIGKILL)
        self.members.clear()

    def _poll(self) -> None:
        process = self.process
        assert process is not None
        code = process.poll()
        for channel, pipe in enumerate((process.stdout, process.stderr)):
            assert pipe is not None
            # Bound the final drain even when a descendant keeps writing.
            for _ in range(16 if code is not None else 1):
                try:
                    chunk = os.read(pipe.fileno(), 65536)
                except BlockingIOError:
                    break
                if not chunk:
                    break
                self._read(channel, chunk)
            if code is not None:
                pipe.close()
        if code is not None:
            self._finish(code if code >= 0 else 1)

    def _read(self, channel: int, chunk: bytes) -> None:
        lines = (self.buffers[channel] + chunk).split(b"\n")
        self.buffers[channel] = lines.pop()
        for raw in lines:
            text = raw.decode("utf-8", "replace").rstrip("\r")
            if not text:
                continue
            if channel and text.startswith('{"error"'):
                try:
                    failure = json.loads(text)
                except ValueError:
                    pass
                else:
                    self.failure = failure
                    self.error = str(failure.get("message", ""))
                    if detail := failure.get("detail"):
                        self.line.emit(detail)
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

    def _finish(self, code: int) -> None:
        self.output_timer.stop()
        for channel in (0, 1):
            self._read(channel, b"\n")
        self.running = False
        self.finished.emit(130 if self.cancelled else code)
