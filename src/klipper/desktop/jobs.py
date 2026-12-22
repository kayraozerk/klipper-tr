"""Non-blocking CLI execution with line framing and process-tree cancellation."""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
from contextlib import suppress

from PySide6.QtCore import QObject, QTimer, Signal

from klipper.cli.failure import EVENTS

# Cancel: SIGINT to the group, SIGKILL to what is left after the grace period.
GRACE_MS = 1500
WATCH_FAILURE_WAIT_SECONDS = 0.1


def _watch_leader(pid: int) -> select.kqueue | None:
    if not hasattr(select, "kqueue"):
        return None
    event = select.kevent(
        pid,
        filter=select.KQ_FILTER_PROC,
        flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
        fflags=select.KQ_NOTE_EXIT,
    )
    queue = select.kqueue()
    try:
        queue.control([event], 0, 0)
    except OSError as error:
        with suppress(OSError):
            queue.close()
        if isinstance(error, ProcessLookupError):
            # The leader exited before registration. Let polling drain and reap it.
            return None
        raise
    return queue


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
        self._reap_timer = QTimer(self, interval=100)
        self._reap_timer.timeout.connect(self._reap_failed_processes)
        self._pending_reap: list[subprocess.Popen[bytes]] = []
        self._queue: select.kqueue | None = None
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
        try:
            for pipe in (self.process.stdout, self.process.stderr):
                assert pipe is not None
                os.set_blocking(pipe.fileno(), False)
            self._queue = _watch_leader(self.process.pid)
        except OSError as error:
            self._watch_failed(self.process, error)
            return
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
        self._signal(process, signal.SIGINT)
        self.cancel_timer.start(GRACE_MS)

    @staticmethod
    def _signal(process: subprocess.Popen[bytes], sig: signal.Signals) -> None:
        # start_new_session makes the leader PID the PGID. Keep the leader
        # unreaped until after signaling so the kernel cannot reuse that ID.
        if process.returncode is None:
            try:
                os.killpg(process.pid, sig)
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

    def _close_watcher(self) -> None:
        queue, self._queue = self._queue, None
        if queue is not None:
            queue.close()

    def _watch_failed(self, process: subprocess.Popen[bytes], error: OSError) -> None:
        self.output_timer.stop()
        self.cancel_timer.stop()
        with suppress(OSError):
            self._close_watcher()
        with suppress(OSError):
            self._signal(process, signal.SIGKILL)
        try:
            process.wait(timeout=WATCH_FAILURE_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            self._pending_reap.append(process)
            self._reap_timer.start()
        self.process = None
        for pipe in (process.stdout, process.stderr):
            assert pipe is not None
            pipe.close()
        self.cancelled = False
        self.failure = None
        self.buffers = [b"", b""]
        self.error = str(error)
        self.line.emit(self.error)
        self._finish(1)

    def _reap_failed_processes(self) -> None:
        self._pending_reap = [
            process for process in self._pending_reap if process.poll() is None
        ]
        if not self._pending_reap:
            self._reap_timer.stop()

    def _exited(self, pid: int) -> bool:
        if self._queue is not None:
            if not self._queue.control(None, 1, 0):
                return False
            self._close_watcher()
        elif not hasattr(select, "kqueue"):
            return (
                os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                is not None
            )
        return True

    def _poll(self) -> None:
        process = self.process
        assert process is not None
        try:
            exited = self._exited(process.pid)
        except OSError as error:
            self._watch_failed(process, error)
            return
        for channel, pipe in enumerate((process.stdout, process.stderr)):
            assert pipe is not None
            # Bound the final drain even when a descendant keeps writing.
            for _ in range(16 if exited else 1):
                try:
                    chunk = os.read(pipe.fileno(), 65536)
                except BlockingIOError:
                    break
                if not chunk:
                    break
                self._read(channel, chunk)
        # Output callbacks can request cancellation during the final drain.
        if not exited or self.cancel_timer.isActive():
            return
        code = process.poll()
        if code is not None:
            for pipe in (process.stdout, process.stderr):
                assert pipe is not None
                pipe.close()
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
        self.running = False
        for channel in (0, 1):
            self._read(channel, b"\n")
        self.finished.emit(130 if self.cancelled else code)
