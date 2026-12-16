"""Read and write a local Klipper project directory."""

import errno
import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypeVar

from pydantic import BaseModel

from klipper.domain import SCHEMA_VERSION, Project, Transcript

_PROJECT = "project.json"
_TRANSCRIPT = "transcript.json"
# Redo record for publishing a transcript and its project link as one unit.
_PENDING = ".publish-pending.json"
_WRITER_LOCK = ".klipper.lock"
RECOVERY_WAIT_S = 5.0
_Document = TypeVar("_Document", Project, Transcript)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically replace a file and sync both its contents and directory entry."""
    path = Path(path)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as file:
            temporary_path = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def atomic_write_text(path: Path, data: str, *, encoding: str = "utf-8") -> None:
    """Atomically write encoded text."""
    atomic_write_bytes(path, data.encode(encoding))


def atomic_write_json(path: Path, data: object) -> None:
    """Atomically write a JSON value as indented UTF-8 text."""
    if isinstance(data, BaseModel):
        text = data.model_dump_json(indent=2)
    else:
        text = json.dumps(data, ensure_ascii=False, indent=2)
    atomic_write_text(path, f"{text}\n")


class LockBusyError(BlockingIOError):
    """Another Klipper process holds a lock; the message is user-facing Turkish."""

    def __init__(self, path: Path) -> None:
        super().__init__(errno.EAGAIN, busy_message(path))
        self.filename = str(path)

    def __str__(self) -> str:
        return str(self.strerror)


def busy_message(path: Path | str | None = None) -> str:
    """Explain a held lock (EAGAIN/EWOULDBLOCK, errno 35 on macOS) in Turkish."""
    where = f" ({Path(path).parent})" if path else ""
    return (
        f"Başka bir Klipper işi bu projeyi kullanıyor{where}. "
        "O iş bitince aynı komutu tekrar çalıştırın."
    )


@contextmanager
def file_lock(path: Path, timeout: float = 0.0) -> Iterator[None]:
    """Exclusively lock a stable lock file, waiting up to ``timeout`` seconds.

    Raises ``LockBusyError`` (a ``BlockingIOError``) when another writer still
    holds the lock.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with path.open("ab") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                if time.monotonic() >= deadline:
                    raise LockBusyError(path) from error
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class UnsupportedSchemaVersionError(ValueError):
    """The document declares a schema version this app cannot read."""

    def __init__(self, path: Path, version: object) -> None:
        self.path = path
        self.version = version
        super().__init__(f"{path}: unsupported schema_version {version!r}")


class ProjectLockedError(RuntimeError):
    """Another writer holds the project directory lock."""


class ProjectConflictError(ValueError):
    """The project on disk has a different identity or revision."""


class TranscriptLinkError(ValueError):
    """The project cannot use the requested transcript."""


class ImmutableTranscriptError(ValueError):
    """A different transcript already occupies the transcript file."""


def _check_schema_version(path: Path, data: bytes) -> None:
    document = json.loads(data)
    version = document.get("schema_version") if isinstance(document, dict) else None
    if type(version) is not int or version != SCHEMA_VERSION:
        raise UnsupportedSchemaVersionError(path, version)


def _read_document(path: Path, model: type[_Document]) -> _Document:
    data = path.read_bytes()
    _check_schema_version(path, data)
    return model.model_validate_json(data)


def _read_optional(path: Path, model: type[_Document]) -> _Document | None:
    try:
        return _read_document(path, model)
    except FileNotFoundError:
        return None


@contextmanager
def _writer_lock(folder: Path, timeout: float = 0.0) -> Iterator[None]:
    try:
        with file_lock(folder / _WRITER_LOCK, timeout):
            yield
    except BlockingIOError as error:
        raise ProjectLockedError(
            f"Proje klasörü kilitli, başka bir Klipper işi yazıyor: {folder}. "
            "O iş bitince aynı komutu tekrar çalıştırın."
        ) from error


def _write_atomic(path: Path, document: Project | Transcript) -> None:
    atomic_write_json(path, document)


def _linked_transcript(folder: Path, project: Project) -> Transcript | None:
    transcript = None
    if project.cache_key is not None:
        transcript = _read_optional(folder / _TRANSCRIPT, Transcript)
        if transcript is None:
            raise TranscriptLinkError("project references a missing transcript.json")
    try:
        project.validate_transcript(transcript)
    except ValueError as error:
        raise TranscriptLinkError(str(error)) from error
    return transcript


def _read_pair(folder: Path) -> tuple[Project, Transcript | None]:
    """Read a linked pair, finishing an interrupted publish first."""
    _recover(folder)
    try:
        project = _read_document(folder / _PROJECT, Project)
        return project, _linked_transcript(folder, project)
    except TranscriptLinkError:
        # A publish may have started between the check and the two reads.
        if not (folder / _PENDING).exists():
            raise
    _recover(folder)
    project = _read_document(folder / _PROJECT, Project)
    return project, _linked_transcript(folder, project)


def open_project(folder: Path) -> Project:
    """Open a project and verify its declared transcript and references."""
    return _read_pair(folder)[0]


def load_transcript(folder: Path) -> Transcript | None:
    """Load the project's validated transcript when a link is present."""
    return _read_pair(folder)[1]


def _recover(folder: Path) -> None:
    """Wait for a live publisher or roll a crashed one forward."""
    if not (folder / _PENDING).exists():
        return
    with _writer_lock(folder, RECOVERY_WAIT_S):
        _recover_locked(folder)


def _sync_directory(folder: Path) -> None:
    directory_fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _recover_locked(folder: Path) -> None:
    """Redo a publish recorded in the pending file; the writer lock is held."""
    pending = folder / _PENDING
    try:
        record = json.loads(pending.read_bytes())
        # Strict models round-trip through JSON text, not Python dicts.
        project = Project.model_validate_json(record["project"])
        transcript = Transcript.model_validate_json(record["transcript"])
        base = record["base"]
    except FileNotFoundError:
        return
    except (ValueError, KeyError, TypeError):
        # A torn record cannot exist (atomic write); anything else is foreign.
        _set_aside(folder, pending, "invalid")
        return
    current = _read_optional(folder / _PROJECT, Project)
    if current == project:
        if _read_optional(folder / _TRANSCRIPT, Transcript) != transcript:
            _write_atomic(folder / _TRANSCRIPT, transcript)
    elif (
        current is not None
        and current.project_id == project.project_id
        and current.revision == base["revision"]
        and current.cache_key == base["cache_key"]
    ):
        _write_atomic(folder / _TRANSCRIPT, transcript)
        _write_atomic(folder / _PROJECT, project)
    else:
        _set_aside(folder, pending, "stale")
        return
    pending.unlink()
    _sync_directory(folder)


def _set_aside(folder: Path, path: Path, reason: str) -> None:
    archive = folder / "history"
    archive.mkdir(parents=True, exist_ok=True)
    os.replace(path, archive / f"{reason}-{time.time_ns()}{path.suffix}")
    _sync_directory(folder)


def save_transcript(folder: Path, transcript: Transcript) -> Transcript:
    """Store the transcript once, before setting the project's cache_key."""
    path = folder / _TRANSCRIPT
    # Inspect existing versions before creating the lock file.
    _read_optional(folder / _PROJECT, Project)
    _read_optional(path, Transcript)
    transcript = Transcript.model_validate(transcript)
    with _writer_lock(folder):
        _recover_locked(folder)
        project = _read_optional(folder / _PROJECT, Project)
        current = _read_optional(path, Transcript)
        if current is not None and current != transcript:
            raise ImmutableTranscriptError(
                "transcript.json already contains a transcript"
            )
        if project is not None:
            try:
                if project.cache_key is None:
                    transcript.validate_source(
                        project.source_sha256, project.source.duration_ms
                    )
                else:
                    project.validate_transcript(transcript)
            except ValueError as error:
                raise TranscriptLinkError(str(error)) from error
        if current is None:
            _write_atomic(path, transcript)
        return transcript


def _content(project: Project) -> dict[str, object]:
    # Approval and export receipts describe a revision of the editable content.
    return project.model_dump(
        exclude={
            "revision": True,
            "exports": True,
            "edit": {"approved_revision"},
            "ui_state": True,
        }
    )


def save_project(
    folder: Path, project: Project, *, expected: Project | None = None
) -> Project:
    """Validate and atomically save a project, returning its persisted revision."""
    path = folder / _PROJECT
    # Inspect existing versions before creating the lock file.
    _read_optional(path, Project)
    project = Project.model_validate(project)
    _linked_transcript(folder, project)
    with _writer_lock(folder):
        _recover_locked(folder)
        current = _read_optional(path, Project)
        if expected is not None and current != expected:
            raise ProjectConflictError("Project changed on disk. Retry.")
        if current is not None:
            if (
                project.project_id != current.project_id
                or project.revision != current.revision
            ):
                raise ProjectConflictError(
                    "project identity or revision has changed on disk"
                )
            if project == current:
                return current
            if _content(project) != _content(current):
                edit = project.edit
                if edit is not None:
                    edit = edit.model_copy(update={"approved_revision": None})
                project = project.model_copy(
                    update={"revision": current.revision + 1, "edit": edit}
                )
        _linked_transcript(folder, project)
        _write_atomic(path, project)
        return project


def publish_transcript(
    folder: Path, expected: Project, transcript: Transcript
) -> Project:
    """Link a transcript to the project as one crash-recoverable unit.

    Handles the first link and a ``--force`` replacement. Both documents are
    first recorded in a redo file; a process killed between the two writes is
    rolled forward by the next ``open_project`` or writer.
    """
    transcript = Transcript.model_validate(transcript)
    with _writer_lock(folder):
        _recover_locked(folder)
        current = _read_document(folder / _PROJECT, Project)
        _linked_transcript(folder, current)
        if current != expected:
            raise ProjectConflictError("Project changed during transcription. Retry.")
        path = folder / _TRANSCRIPT
        old = path.read_bytes() if path.exists() else None
        if current.cache_key is None:
            updated = current.model_copy(
                update={
                    "cache_key": transcript.cache_key,
                    "revision": current.revision + 1,
                }
            )
            if old is not None:
                # An unlinked file is a leftover of an interrupted v1.0 link.
                orphan = _read_optional(path, Transcript)
                if orphan != transcript:
                    _archive(
                        folder / "history",
                        f"orphan-{time.time_ns()}",
                        {_TRANSCRIPT: old},
                    )
                old = None
        else:
            updated = current.model_copy(
                update={
                    "cache_key": transcript.cache_key,
                    "revision": current.revision + 1,
                    "annotations": [],
                    "candidates": [],
                    "edit": None,
                    "ui_state": None,
                }
            )
            assert old is not None  # guaranteed by _linked_transcript above
            _archive(
                folder / "history",
                f"revision-{current.revision}",
                {_PROJECT: (folder / _PROJECT).read_bytes(), _TRANSCRIPT: old},
            )
        try:
            updated.validate_transcript(transcript)
        except ValueError as error:
            raise TranscriptLinkError(str(error)) from error
        record = dict(
            base=dict(revision=current.revision, cache_key=current.cache_key),
            project=updated.model_dump_json(),
            transcript=transcript.model_dump_json(),
        )
        atomic_write_json(folder / _PENDING, record)
        try:
            _write_atomic(path, transcript)
            _write_atomic(folder / _PROJECT, updated)
        except Exception:
            # An ordinary failure is rolled back; a killed process is rolled forward.
            if _read_document(folder / _PROJECT, Project) == current:
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write_bytes(path, old)
                (folder / _PENDING).unlink(missing_ok=True)
            raise
        (folder / _PENDING).unlink()
        _sync_directory(folder)
        return updated


def _archive(archive: Path, name: str, files: dict[str, bytes]) -> None:
    target_dir = archive / name
    target_dir.mkdir(parents=True, exist_ok=True)
    for filename, data in files.items():
        target = target_dir / filename
        if target.exists():
            if target.read_bytes() != data:
                raise ProjectConflictError(f"Conflicting project archive: {target_dir}")
        else:
            atomic_write_bytes(target, data)


def replace_transcript(folder: Path, expected: Project, transcript: Transcript) -> None:
    """Archive the linked pair before publishing a replacement under one lock."""
    if expected.cache_key is None:
        raise TranscriptLinkError("No linked transcript to replace")
    publish_transcript(folder, expected, transcript)
