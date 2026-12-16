"""Process-group cancellation and the single desktop instance."""

import os
import subprocess
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from klipper import desktop
from klipper.desktop.instance import Instance, bring_to_front, notify, server_name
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
    "import os, signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
    "open('child.pid', 'w').write(str(os.getpid())); time.sleep(60)"
)])
while not Path("child.pid").exists() or not Path("child.pid").read_text():
    time.sleep(0.01)
if IGNORE_PARENT:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
print('{"completed":1,"total":2}', flush=True)
time.sleep(60)
"""


def _alive(pid: int) -> bool:
    """True for a running process; a zombie awaiting its reaper counts as gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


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
    assert _alive(child)

    started = time.monotonic()
    with qtbot.waitSignal(job.finished, timeout=5000) as stopped:
        job.cancel()
    qtbot.waitUntil(lambda: not _alive(child), timeout=3000)
    assert time.monotonic() - started < 3
    assert stopped.args == [130]

    with qtbot.waitSignal(job.finished, timeout=10000) as restarted:
        job.restart()
    assert restarted.args == [0] and lines[-1] == "done"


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


def test_instance_name_depends_on_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "a"))
    first = server_name()
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "b"))
    assert server_name() != first and first.startswith("klipper-")
