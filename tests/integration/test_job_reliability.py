"""Concurrent transcription, crash-safe transcript linking and lock messages."""

import errno
import fcntl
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


@pytest.fixture
def contended(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set once some caller has found the ASR lock taken (it is now waiting)."""
    event = threading.Event()
    flock = fcntl.flock

    def spy(file: object, operation: int) -> None:
        try:
            flock(file, operation)
        except BlockingIOError:
            if str(getattr(file, "name", "")).endswith(".asr.lock"):
                event.set()
            raise

    monkeypatch.setattr(fcntl, "flock", spy)
    return event


def test_concurrent_transcription_runs_one_recognition(
    folder: Path, contended: threading.Event
) -> None:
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
    contended.clear()
    # Waiting callers must not race the running job: another model fails,
    # an overlapping --force with the same inputs reuses the result.
    other = Adapter(model="other")
    forced = Adapter()
    failures: list[BaseException] = []

    def run(adapter: Adapter, **options: object) -> None:
        try:
            asr.transcribe(folder, adapter, wait=10, **options)  # type: ignore[arg-type]
        except BaseException as error:  # noqa: BLE001 - collected for the assert
            failures.append(error)

    waiters = []
    for adapter, options in ((other, {}), (forced, {"force": True})):
        contended.clear()
        waiters.append(threading.Thread(target=run, args=(adapter,), kwargs=options))
        waiters[-1].start()
        assert contended.wait(5)  # the waiter reached the held lock
    first.release.set()
    worker.join(10)
    for waiter in waiters:
        waiter.join(10)

    assert (first.calls, second.calls, other.calls, forced.calls) == (1, 0, 0, 0)
    assert [type(error) for error in failures] == [store.ImmutableTranscriptError]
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
    if sys.argv[4] == "archive":
        store._archive = lambda *args: os._exit(9)  # before any old file is copied
    else:
        store._write_atomic = crash
    asr.transcribe(Path(sys.argv[1]), Adapter(), force=sys.argv[3] == "force")
    """
)


def _crash_between_writes(
    folder: Path, text: str, mode: str, where: str = "project"
) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _CRASH, str(folder), text, mode, where],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 9, result.stderr
    assert (folder / ".publish-pending.json").exists()


@pytest.mark.parametrize(
    ("mode", "where"),
    [("first", "project"), ("force", "project"), ("force", "archive")],
)
def test_crash_between_transcript_and_project_is_rolled_forward(
    folder: Path, mode: str, where: str
) -> None:
    before = store.open_project(folder)
    if mode == "force":
        asr.transcribe(folder, Adapter("Eski."))
        before = store.open_project(folder)
        old = (folder / "transcript.json").read_bytes()

    _crash_between_writes(folder, "Yeni.", mode, where)

    project = store.open_project(folder)
    transcript = store.load_transcript(folder)
    assert transcript is not None and transcript.words[0].text == "Yeni."
    assert project.cache_key == transcript.cache_key
    assert project.revision == before.revision + 1
    assert not (folder / ".publish-pending.json").exists()
    if mode == "force":
        archive = folder / "history" / f"revision-{before.revision}"
        assert store.open_project(archive) == before
        assert (archive / "transcript.json").read_bytes() == old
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
    held, released = threading.Event(), threading.Event()

    def hold() -> None:
        with store.file_lock(folder / ".klipper.lock"):
            held.set()
            released.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    assert held.wait(5)
    threading.Timer(0.3, released.set).start()
    project = store.open_project(folder)  # waits, then sets the junk record aside
    holder.join(5)
    assert project.cache_key is None
    assert not (folder / ".publish-pending.json").exists()


def test_reader_never_sees_half_of_a_publish(folder: Path) -> None:
    """A writer holding the lock may leave the pair inconsistent for a moment."""
    asr.transcribe(folder, Adapter("Eski."))
    project = store.open_project(folder)
    new = store.load_transcript(folder)
    assert new is not None
    new = new.model_copy(update={"cache_key": "yeni"})
    linked = project.model_copy(
        update={"cache_key": "yeni", "revision": project.revision + 1}
    )
    half, done = threading.Event(), threading.Event()

    def publish() -> None:
        with store.file_lock(folder / ".klipper.lock"):
            store.atomic_write_json(folder / "transcript.json", new)
            half.set()
            done.wait(5)
            store.atomic_write_json(folder / "project.json", linked)

    writer = threading.Thread(target=publish)
    writer.start()
    assert half.wait(5)
    threading.Timer(0.2, done.set).start()
    assert store.open_project(folder) == linked  # waited for the whole pair
    writer.join(5)


def test_auto_does_not_open_a_second_project_beside_a_broken_one(
    folder: Path,
) -> None:
    from klipper.application import session

    project = store.open_project(folder)
    broken = project.model_copy(update={"cache_key": "kayıp"})
    (folder / "project.json").write_text(broken.model_dump_json())
    with pytest.raises(store.TranscriptLinkError):
        session._find_project(
            [folder], project.source_sha256, None, project.source.audio_index
        )
    assert (
        session._find_project([folder], "f" * 64, None, project.source.audio_index)
        is None
    )


def test_force_keeps_a_conflicting_archive(folder: Path) -> None:
    asr.transcribe(folder, Adapter("Eski."))
    before = store.open_project(folder)
    occupied = folder / "history" / f"revision-{before.revision}"
    occupied.mkdir(parents=True)
    (occupied / "project.json").write_text('{"başka": true}')

    asr.transcribe(folder, Adapter("Yeni."), force=True)

    assert (occupied / "project.json").read_text() == '{"başka": true}'
    (archive,) = (folder / "history").glob(f"revision-{before.revision}-*")
    assert store.open_project(archive) == before
    assert store.load_transcript(folder).words[0].text == "Yeni."  # type: ignore[union-attr]


def test_interrupted_v1_force_is_repaired_from_archive(folder: Path) -> None:
    old = asr.transcribe(folder, Adapter("Eski."))
    project = store.open_project(folder)
    # v1.0 archived the pair, wrote the new transcript and died before the project.
    archive = folder / "history" / f"revision-{project.revision}"
    archive.mkdir(parents=True)
    for name in ("project.json", "transcript.json"):
        (archive / name).write_bytes((folder / name).read_bytes())
    stray = old.model_copy(update={"cache_key": "v1-yeni"})
    store.atomic_write_json(folder / "transcript.json", stray)

    assert store.open_project(folder) == project
    assert store.load_transcript(folder) == old
    (orphan,) = (folder / "history").glob("orphan-*/transcript.json")
    assert Transcript.model_validate_json(orphan.read_bytes()) == stray
