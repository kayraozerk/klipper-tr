"""Process-group cancellation and the single desktop instance."""

import errno
import fcntl
import os
import signal
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from unittest.mock import Mock, call

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from klipper import desktop
from klipper.desktop import jobs
from klipper.desktop.instance import (
    Instance,
    bring_to_front,
    claim,
    notify,
    server_name,
)
from klipper.desktop.jobs import Job

_HELPER = """
import os, signal, subprocess, sys, time
from pathlib import Path

if Path("ready").exists():
    print("done", end="")
    sys.exit(0)
Path("ready").touch()
# Stand-in for FFmpeg: ignores SIGINT and outlives its parent.
worker = (
    "import fcntl, os, signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
    "lease = open('child.lock', 'w'); fcntl.flock(lease, fcntl.LOCK_EX); "
    "open('child.pid', 'w').write(str(os.getpid())); time.sleep(60)"
)
if MODE == "grandchild":
    worker = "import subprocess, sys; subprocess.run([sys.executable, '-c', " + repr(worker) + "])"
subprocess.Popen([sys.executable, "-c", worker])
deadline = time.monotonic() + 5
while not Path("child.pid").exists() or not Path("child.pid").read_text():
    if time.monotonic() >= deadline:
        os.killpg(os.getpgrp(), signal.SIGKILL)
    time.sleep(0.01)
if MODE == "early":
    os._exit(0)
if MODE == "ignore":
    signal.signal(signal.SIGINT, signal.SIG_IGN)
print('{"completed":1,"total":2}', flush=True)
time.sleep(60)
"""


def _alive(lock: Path) -> bool:
    """The kernel releases the child's lock on exit, even before it is reaped."""
    with lock.open("rb") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


@pytest.fixture
def process_job(qtbot: QtBot) -> Iterator[Job]:
    killpg = os.killpg
    job = Job()
    try:
        yield job
    finally:
        job.output_timer.stop()
        job.cancel_timer.stop()
        process = job.process
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
            for pipe in (process.stdout, process.stderr):
                assert pipe is not None
                pipe.close()
        job._close_watcher()


@pytest.mark.parametrize("mode", ["normal", "ignore", "grandchild", "early"])
def test_cancel_stops_whole_process_group(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_job: Job,
    mode: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "klipper.py").write_text(_HELPER.replace("MODE", repr(mode)))
    job = process_job
    lines: list[str] = []
    job.line.connect(lines.append)
    if mode == "early":
        # Hold off the normal reap until cancellation has been requested.
        job.start(["auto", "s"])
        job.output_timer.stop()
        assert job.process is not None
        pid = job.process.pid
        qtbot.waitUntil(lambda: job._exited(pid), timeout=10000)
        assert job.process.returncode is None
        job.output_timer.start()
    else:
        with qtbot.waitSignal(job.event, timeout=10000):
            job.start(["auto", "s"])
    lease = tmp_path / "child.lock"
    assert _alive(lease)
    pid_signal = Mock()
    monkeypatch.setattr(jobs.os, "kill", pid_signal)

    started = time.monotonic()
    with qtbot.waitSignal(job.finished, timeout=3000) as stopped:
        job.cancel()
    remaining_ms = int(3000 - (time.monotonic() - started) * 1000)
    qtbot.waitUntil(lambda: not _alive(lease), timeout=max(1, remaining_ms))
    elapsed = time.monotonic() - started
    pid_signal.assert_not_called()
    assert elapsed < 3
    assert stopped.args == [130]

    with qtbot.waitSignal(job.finished, timeout=10000) as restarted:
        job.restart()
    assert restarted.args == [0] and lines[-1] == "done"


def test_normal_finish_sends_no_signal(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_job: Job
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "klipper.py").write_text("print('done', end='')")
    signals: list[tuple[int, int]] = []
    monkeypatch.setattr(jobs.os, "killpg", lambda *args: signals.append(args))
    job = process_job
    with qtbot.waitSignal(job.finished, timeout=10000) as finished:
        job.start(["auto", "s"])
    assert finished.args == [0]
    job.flush()
    assert signals == [] and not job.cancel_timer.isActive()


def _mock_kqueue(monkeypatch: pytest.MonkeyPatch) -> Mock:
    queue = Mock()
    monkeypatch.setattr(jobs.select, "kqueue", Mock(return_value=queue), raising=False)
    monkeypatch.setattr(jobs.select, "kevent", Mock(), raising=False)
    for flag in ("KQ_FILTER_PROC", "KQ_EV_ADD", "KQ_EV_ONESHOT", "KQ_NOTE_EXIT"):
        monkeypatch.setattr(jobs.select, flag, 1, raising=False)
    return queue


def test_leader_exit_before_kqueue_registration_finishes_normally(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue = _mock_kqueue(monkeypatch)
    queue.control.side_effect = ProcessLookupError(errno.ESRCH, "leader exited")
    process = Mock(pid=42, poll=Mock(return_value=0))
    monkeypatch.setattr(jobs.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(jobs.os, "set_blocking", Mock())
    monkeypatch.setattr(jobs.os, "read", Mock(side_effect=[b"done\n", b"", b""]))
    killpg = Mock()
    monkeypatch.setattr(jobs.os, "killpg", killpg)

    job = Job()
    lines: list[str] = []
    job.line.connect(lines.append)
    with qtbot.waitSignal(job.finished, timeout=1000) as finished:
        job.start(["auto", "s"])

    assert finished.args == [0] and lines == ["done"]
    assert not job.error
    queue.close.assert_called_once_with()
    process.poll.assert_called_once_with()
    killpg.assert_not_called()


@pytest.mark.parametrize(
    ("operation", "kill_error"),
    [
        ("kqueue", None),
        ("register", None),
        ("read", None),
        ("waitid", None),
        ("register", PermissionError(errno.EPERM, "kill denied")),
        ("register", OSError(errno.EIO, "kill failed")),
    ],
)
def test_watcher_error_reports_failure_after_bounded_cleanup(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    kill_error: OSError | None,
) -> None:
    error = OSError(errno.EIO, "watcher failed")
    process = Mock(pid=42, returncode=None)
    killpg = Mock(side_effect=kill_error)
    if kill_error is not None:
        process.wait.side_effect = jobs.subprocess.TimeoutExpired("klipper", 0.1)
        process.poll.side_effect = [None, 0]
    cleanup = Mock()
    cleanup.attach_mock(killpg, "killpg")
    cleanup.attach_mock(process.wait, "wait")
    monkeypatch.setattr(jobs.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(jobs.os, "set_blocking", Mock())
    monkeypatch.setattr(jobs.os, "killpg", killpg)
    queue = None
    if operation == "waitid":
        monkeypatch.delattr(jobs.select, "kqueue", raising=False)
        monkeypatch.setattr(jobs.os, "P_PID", 1, raising=False)
        for flag in ("WEXITED", "WNOHANG", "WNOWAIT"):
            monkeypatch.setattr(jobs.os, flag, 1, raising=False)
        monkeypatch.setattr(jobs.os, "waitid", Mock(side_effect=error), raising=False)
    else:
        queue = _mock_kqueue(monkeypatch)
        if operation == "kqueue":
            jobs.select.kqueue.side_effect = error
        elif operation == "register":
            queue.control.side_effect = error
        else:
            queue.control.side_effect = [None, error]

    job = Job()
    lines: list[str] = []
    job.line.connect(lines.append)
    with qtbot.waitSignal(job.finished, timeout=1000) as finished:
        job.start(["auto", "s"])

    assert finished.args == [1]
    assert job.error == str(error) and lines == [str(error)]
    assert not job.running and not job.output_timer.isActive()
    assert not job.cancel_timer.isActive() and job._queue is None
    assert cleanup.mock_calls == [
        call.killpg(42, signal.SIGKILL),
        call.wait(timeout=jobs.WATCH_FAILURE_WAIT_SECONDS),
    ]
    process.stdout.close.assert_called_once_with()
    process.stderr.close.assert_called_once_with()
    if queue is not None:
        assert queue.close.call_count == (1 if operation in ("register", "read") else 0)
    process.poll.assert_not_called()
    if kill_error is not None:
        assert job.process is None
        assert job._pending_reap == [process] and job._reap_timer.isActive()
        qtbot.waitUntil(lambda: not job._reap_timer.isActive(), timeout=1000)
        assert process.poll.call_args_list == [call(), call()]
        assert not job._pending_reap


def test_cancel_signals_only_unreaped_group(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_signal, pid_signal = Mock(), Mock()
    monkeypatch.setattr(jobs.os, "killpg", group_signal)
    monkeypatch.setattr(jobs.os, "kill", pid_signal)
    job = Job()
    process = Mock(pid=10, returncode=None)
    job.process = process
    job.running = True
    job.cancel()
    job.flush()
    process.poll.assert_not_called()
    process.returncode = 0
    job._sweep()
    assert group_signal.call_args_list == [
        call(10, signal.SIGINT),
        call(10, signal.SIGKILL),
    ]
    pid_signal.assert_not_called()


@pytest.fixture
def name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "settings"))
    return server_name()


def test_second_launch_raises_first_window(qtbot: QtBot, name: str) -> None:
    first = Instance(name)
    assert first.primary
    window = QWidget()
    qtbot.addWidget(window)
    window.showMinimized()
    first.activated.connect(lambda: bring_to_front(window))

    with qtbot.waitSignal(first.activated, timeout=3000):
        assert desktop.main() == 0  # returns before creating a second window
    assert window.isVisible() and not window.isMinimized()

    second = Instance(name)
    assert not second.primary
    first.close()
    assert Instance(name).primary  # ownership returns once the first one quits


def test_stale_socket_is_reclaimed(qtbot: QtBot, name: str) -> None:
    assert not notify(name)
    crashed = Instance(name)
    crashed._lock.close()  # the OS drops the lock of a crashed process
    fresh = Instance(name)
    assert fresh.primary and fresh.server.isListening()
    with qtbot.waitSignal(fresh.activated, timeout=3000):
        assert notify(name)
    fresh.close()
    crashed.close()


def test_unreachable_owner_does_not_block_a_launch(
    qtbot: QtBot, name: str, capsys: pytest.CaptureFixture
) -> None:
    owner = Instance(name)
    owner.server.close()  # holds the lock but nobody can reach it
    launched = claim(name, attempts=2, wait=0.1)
    assert launched is not None  # opens its own window instead
    assert "yeni pencere" in capsys.readouterr().err
    owner.close()
    assert (fresh := claim(name)) is not None and fresh.primary
    fresh.close()


def test_listen_failure_releases_the_lock(
    qtbot: QtBot, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtNetwork import QLocalServer

    with monkeypatch.context() as patch:
        patch.setattr(QLocalServer, "listen", lambda self, name: False)
        broken = Instance(name)
    assert broken._lock.closed
    other = Instance(name)
    assert other.primary and other.server.isListening()
    other.close()


def test_instance_name_depends_on_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "a"))
    first = server_name()
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "b"))
    assert server_name() != first and first.startswith("klipper-")
