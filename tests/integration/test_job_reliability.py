"""Concurrent transcription, crash-safe transcript linking and lock messages."""

import errno
import json
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from klipper import asr, store
from klipper.asr.adapters import Model, Token
from klipper.cli import session as cli_session
from klipper.domain import Project, Range, Transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def token(start: int, end: int, text: str) -> Token:
    return Token(range=Range(start_ms=start, end_ms=end), text=text)


class Adapter:
    """Count recognitions; optionally hold the first one until released."""

    engine_version = "1"
    adapter_version = "fake/1"

    def __init__(self, text: str = "Bir.", model: str = "fake") -> None:
        self.model = Model(model, "fixture", {"weights": "a" * 64})
        self.text = text
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def detect_language(self, wav: Path) -> tuple[str, float]:
        return "tr", 0.99

    def recognize(
        self, wav: Path, *, language: str, initial_prompt: str
    ) -> list[Token]:
        self.calls += 1
        self.entered.set()
        assert self.release.wait(10)
        return [token(0, 100, self.text)]


@pytest.fixture(autouse=True)
def offline_asr(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "user"))
    monkeypatch.setattr(asr, "_check_language", lambda *args: None)
    monkeypatch.setattr(asr, "_extract", lambda *args: None)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    data = json.loads((FIXTURES / "project.json").read_text())
    data.update(cache_key=None, annotations=[], candidates=[], edit=None)
    project = tmp_path / "project"
    project.mkdir()
    store.save_project(project, Project.model_validate_json(json.dumps(data)))
    return project


def test_concurrent_transcription_runs_one_recognition(folder: Path) -> None:
    first = Adapter()
    first.release.clear()
    results: list[object] = []
    worker = threading.Thread(
        target=lambda: results.append(asr.transcribe(folder, first))
    )
    worker.start()
    assert first.entered.wait(5)

    second = Adapter()
    with pytest.raises(asr.TranscriptionBusyError, match="zaten çalışıyor"):
        asr.transcribe(folder, second)
    # A waiting caller with another model must not race the running job.
    other = Adapter(model="other")
    failures: list[BaseException] = []

    def wait_other() -> None:
        try:
            asr.transcribe(folder, other, wait=10)
        except BaseException as error:  # noqa: BLE001 - collected for the assert
            failures.append(error)

    waiter = threading.Thread(target=wait_other)
    waiter.start()
    first.release.set()
    worker.join(10)
    waiter.join(10)

    assert first.calls == 1 and second.calls == 0 and other.calls == 0
    assert [type(error) for error in failures] == [store.ImmutableTranscriptError]
    # A same-model caller that waited reuses the winner's transcript.
    again = Adapter()
    assert asr.transcribe(folder, again, wait=1) == results[0]
    assert again.calls == 0
    assert store.load_transcript(folder) == results[0]


_CRASH = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    from klipper import asr, store
    from klipper.asr.adapters import Model, Token
    from klipper.domain import Range

    class Adapter:
        engine_version = "1"
        adapter_version = "fake/1"
        model = Model("fake", "fixture", {"weights": "a" * 64})
        def detect_language(self, wav):
            return "tr", 0.99
        def recognize(self, wav, *, language, initial_prompt):
            return [Token(range=Range(start_ms=0, end_ms=100), text=sys.argv[2])]

    write = store._write_atomic
    def crash(path, document):
        if path.name == "project.json":
            os._exit(9)  # SIGKILL-like: no cleanup, no exception handlers
        write(path, document)

    asr._check_language = lambda *args: None
    asr._extract = lambda *args: None
    store._write_atomic = crash
    asr.transcribe(Path(sys.argv[1]), Adapter(), force=sys.argv[3] == "force")
    """
)


def _crash_between_writes(folder: Path, text: str, mode: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _CRASH, str(folder), text, mode],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 9, result.stderr
    assert (folder / ".publish-pending.json").exists()


@pytest.mark.parametrize("mode", ["first", "force"])
def test_crash_between_transcript_and_project_is_rolled_forward(
    folder: Path, mode: str
) -> None:
    before = store.open_project(folder)
    if mode == "force":
        asr.transcribe(folder, Adapter("Eski."))
        before = store.open_project(folder)

    _crash_between_writes(folder, "Yeni.", mode)

    project = store.open_project(folder)
    transcript = store.load_transcript(folder)
    assert transcript is not None and transcript.words[0].text == "Yeni."
    assert project.cache_key == transcript.cache_key
    assert project.revision == before.revision + 1
    assert not (folder / ".publish-pending.json").exists()
    if mode == "force":
        archive = folder / "history" / f"revision-{before.revision}"
        assert store.open_project(archive) == before
    # The pair stays usable: a later cached run needs no recognition.
    again = Adapter("Yeni.")
    assert asr.transcribe(folder, again) == transcript and again.calls == 0


def test_writer_rolls_forward_before_saving(folder: Path) -> None:
    _crash_between_writes(folder, "Yeni.", "first")
    stale = Project.model_validate_json((folder / "project.json").read_bytes())
    with pytest.raises(store.ProjectConflictError):
        store.save_project(folder, stale)
    assert store.open_project(folder).cache_key is not None


def test_stale_pending_record_is_set_aside(folder: Path) -> None:
    asr.transcribe(folder, Adapter("Bir."))
    project = store.open_project(folder)
    record = dict(
        base=dict(revision=project.revision - 1, cache_key=None),
        project=project.model_copy(update={"cache_key": "x"}).model_dump_json(),
        transcript=(folder / "transcript.json").read_text(),
    )
    (folder / ".publish-pending.json").write_text(json.dumps(record))

    assert store.open_project(folder) == project
    assert not (folder / ".publish-pending.json").exists()
    assert list((folder / "history").glob("stale-*.json"))


def test_unlinked_v1_transcript_is_archived_not_blocking(folder: Path) -> None:
    other = Adapter("Yetim.", model="old")
    project = store.open_project(folder)
    # An unlinked transcript, exactly as a v1.0 crash between writes left it.
    stub = Transcript(
        schema_version=project.schema_version,
        project_id=project.project_id,
        source_sha256=project.source_sha256,
        model_id="old",
        model_sha256=other.model.sha256,
        engine_version="1",
        language="tr",
        cache_key="old-key",
        words=[],
        sentences=[],
    )
    store.save_transcript(folder, stub)

    transcript = asr.transcribe(folder, Adapter("Yeni."))

    assert store.load_transcript(folder) == transcript
    assert list((folder / "history").glob("orphan-*/transcript.json"))


def test_lock_errors_are_turkish(folder: Path) -> None:
    lock = folder / ".asr.lock"
    with store.file_lock(lock):
        with pytest.raises(BlockingIOError) as error:
            with store.file_lock(lock):
                pass
    message = str(error.value)
    assert "Errno" not in message and "başka bir klipper işi" in message.lower()
    raw = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
    explained = cli_session._explain(raw)
    assert "Errno" not in explained and "Klipper işi" in explained
    from klipper.cli import _message

    assert "Resource" not in _message(raw)


def test_cli_transcribe_reports_running_job(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from klipper.cli import main

    monkeypatch.setattr(sys, "argv", ["klipper", "transcribe", str(folder)])
    with store.file_lock(folder / ".asr.lock"):
        assert main() == 1
    err = capsys.readouterr().err
    assert "zaten çalışıyor" in err and "Errno" not in err


def test_project_lock_message_is_turkish(folder: Path) -> None:
    project = store.open_project(folder)
    with store.file_lock(folder / ".klipper.lock"):
        with pytest.raises(store.ProjectLockedError, match="kilitli"):
            store.save_project(folder, project)


def test_missing_project_creates_no_lock(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        asr.transcribe(missing, Adapter())
    assert not missing.exists()


def test_pending_reader_waits_for_live_publisher(folder: Path) -> None:
    (folder / ".publish-pending.json").write_text("{}")
    released = threading.Event()

    def hold() -> None:
        with store.file_lock(folder / ".klipper.lock"):
            released.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    threading.Timer(0.3, released.set).start()
    project = store.open_project(folder)  # waits, then sets the junk record aside
    holder.join(5)
    assert project.cache_key is None
    assert not (folder / ".publish-pending.json").exists()
