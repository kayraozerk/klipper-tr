"""Process-group cancellation and the single desktop instance."""

import fcntl
import os
import signal
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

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
child = subprocess.Popen([sys.executable, "-c", (
    "import fcntl, os, signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
    "lease = open('child.lock', 'w'); fcntl.flock(lease, fcntl.LOCK_EX); "
    "open('child.pid', 'w').write(str(os.getpid())); time.sleep(60)"
)])
while not Path("child.pid").exists() or not Path("child.pid").read_text():
    time.sleep(0.01)
if IGNORE_PARENT:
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


@pytest.mark.parametrize("ignore_parent", [False, True])
def test_cancel_stops_whole_process_group(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ignore_parent: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "klipper.py").write_text(
        _HELPER.replace("IGNORE_PARENT", str(ignore_parent))
    )
    job = Job()
    lines: list[str] = []
    job.line.connect(lines.append)
    with qtbot.waitSignal(job.event, timeout=10000):
        job.start(["auto", "s"])
    child = int((tmp_path / "child.pid").read_text())
    lease = tmp_path / "child.lock"
    assert _alive(lease)
    try:
        subprocess.run(["ps", "-p", str(child)], capture_output=True, check=True)
    except PermissionError:
        # Restricted runners may prohibit ps. Supply the known fixture member
        # so the real Popen, session checks, signals and deadline still run.
        monkeypatch.setattr(jobs, "_group_members", lambda _: {child: "fixture"})

    started = time.monotonic()
    with qtbot.waitSignal(job.finished, timeout=3000) as stopped:
        job.cancel()
    remaining_ms = int(3000 - (time.monotonic() - started) * 1000)
    qtbot.waitUntil(lambda: not _alive(lease), timeout=max(1, remaining_ms))
    elapsed = time.monotonic() - started
    print(f"cancel -> no child: {elapsed:.2f} s (ignore_parent={ignore_parent})")
    assert elapsed < 3
    assert stopped.args == [130]

    with qtbot.waitSignal(job.finished, timeout=10000) as restarted:
        job.restart()
    assert restarted.args == [0] and lines[-1] == "done"


def test_normal_finish_sends_no_signal(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "klipper.py").write_text("print('done', end='')")
    signals: list[tuple[int, int]] = []
    monkeypatch.setattr(jobs.os, "killpg", lambda *args: signals.append(args))
    job = Job()
    with qtbot.waitSignal(job.finished, timeout=10000) as finished:
        job.start(["auto", "s"])
    assert finished.args == [0]
    job.flush()
    assert signals == [] and not job.cancel_timer.isActive()


def test_sweep_signals_only_recorded_members_of_original_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_signal, pid_signal = Mock(), Mock()
    monkeypatch.setattr(jobs.os, "killpg", group_signal)
    monkeypatch.setattr(jobs.os, "kill", pid_signal)
    monkeypatch.setattr(
        jobs, "_group_members", lambda _: {11: "a", 12: "b", 13: "new", 14: "d"}
    )
    monkeypatch.setattr(jobs.os, "getsid", lambda pid: 10 if pid != 12 else 99)
    job = Job()
    # Even if the leader PID looks like a session leader, Popen has reaped
    # our child and a different process could own that PID now.
    job.process = Mock(pid=10)
    job.process.poll.return_value = 0
    job.members = {11: "a", 12: "b", 13: "old"}
    job._sweep()
    group_signal.assert_not_called()
    pid_signal.assert_called_once_with(11, signal.SIGKILL)


def test_live_leader_with_wrong_session_is_not_signalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_signal = Mock()
    monkeypatch.setattr(jobs.os, "killpg", group_signal)
    monkeypatch.setattr(jobs.os, "getsid", lambda _: 99)
    job = Job()
    job.process = Mock(pid=10)
    job.process.poll.return_value = None
    job._sweep()
    group_signal.assert_not_called()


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


def test_cancel_after_leader_exit_still_stops_children(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the CLI leader has just exited, its surviving children still get
    SIGINT and the forced-stop timer (cancel must not return early)."""
    job = Job()
    process = Mock(pid=4242)
    process.poll.return_value = 0  # leader already exited, not yet reported
    job.process = process
    job.running = True
    monkeypatch.setattr(jobs, "_group_members", lambda _: {4343: "t0"})
    monkeypatch.setattr(jobs, "_in_session", lambda pid, sid: pid == 4343)
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(jobs.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    job.cancel()
    assert sent == [(4343, signal.SIGINT)]
    assert job.cancel_timer.isActive()
    job.cancel_timer.stop()
