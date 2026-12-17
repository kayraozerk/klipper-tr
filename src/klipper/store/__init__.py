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

from klipper import errors
from klipper.domain import SCHEMA_VERSION, Project, Transcript

_PROJECT = "project.json"
_TRANSCRIPT = "transcript.json"
# Redo record for publishing a transcript and its project link as one unit.
_PENDING = ".publish-pending.json"
_WRITER_LOCK = ".klipper.lock"
RECOVERY_WAIT_S = 5.0
_READ_BACKOFF_S = 0.02
_WRITER_GRACE_S = 0.1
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

    code = "project_busy"

    def __init__(self, path: Path) -> None:
        super().__init__(errno.EAGAIN, busy_message(path))
        self.filename = str(path)
        self.params = {"where": f" ({Path(path).parent})"}

    def __str__(self) -> str:
        return str(self.strerror)


def busy_message(path: Path | str | None = None) -> str:
    """Explain a held lock (EAGAIN/EWOULDBLOCK, errno 35 on macOS) in Turkish."""
    where = f" ({Path(path).parent})" if path else ""
    return errors.message("project_busy", where=where)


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
                time.sleep(min(0.02, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class UnsupportedSchemaVersionError(ValueError):
    """The document declares a schema version this app cannot read."""

    code = "schema_unsupported"

    def __init__(self, path: Path, version: object) -> None:
        self.path = path
        self.version = version
        super().__init__(f"{path}: unsupported schema_version {version!r}")


class _Coded:
    """Mixin: a catalogue ``code`` that an instance may override."""

    code = "unknown"

    def __init__(self, *args: object, code: str | None = None, **params: object):
        super().__init__(*args)
        if code is not None:
            self.code = code
        self.params = params


class ProjectLockedError(_Coded, RuntimeError):
    """Another writer holds the project directory lock (Turkish message)."""

    code = "project_locked"

    def __init__(self, folder: Path, *, unfinished: bool = False) -> None:
        code = "project_unfinished" if unfinished else "project_locked"
        super().__init__(errors.message(code, path=folder), code=code, path=folder)


class ProjectConflictError(_Coded, ValueError):
    """The project on disk has a different identity or revision."""

    code = "project_conflict"


class TranscriptLinkError(_Coded, ValueError):
    """The project cannot use the requested transcript."""

    code = "transcript_link"


class ImmutableTranscriptError(_Coded, ValueError):
    """A different transcript already occupies the transcript file."""

    code = "transcript_old"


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
        with file_lock(folder / _WRITER_LOCK, timeout or _WRITER_GRACE_S):
            yield
    except BlockingIOError as error:
        raise ProjectLockedError(folder) from error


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


@contextmanager
def _reader_lock(folder: Path, timeout: float = RECOVERY_WAIT_S) -> Iterator[bool]:
    """Share the writer lock, or request snapshot validation without access."""
    path = folder / _WRITER_LOCK
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as error:
        if isinstance(error, FileNotFoundError):
            # Preserve a missing or unsupported project without creating files.
            project = _read_document(folder / _PROJECT, Project)
            if project.cache_key is not None:
                _read_optional(folder / _TRANSCRIPT, Transcript)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o666)
        except OSError:
            yield False
            return
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                if time.monotonic() >= deadline:
                    raise ProjectLockedError(folder) from error
                time.sleep(0.02)
        yield True
    finally:
        os.close(fd)


def _read_linked(folder: Path) -> tuple[Project, Transcript | None] | None:
    """Read the pair under a shared lock; None when a crashed publish is pending."""
    pending = folder / _PENDING
    path = folder / _PROJECT
    with _reader_lock(folder) as locked:
        for attempt in range(3):
            if pending.exists():
                return None
            stamp = None if locked else _pair_stamp(folder)
            project = _read_document(path, Project)
            try:
                transcript = _linked_transcript(folder, project)
            except TranscriptLinkError:
                if locked or attempt == 2:
                    raise
            else:
                if locked or (not pending.exists() and _pair_stamp(folder) == stamp):
                    return project, transcript
            if attempt < 2:
                time.sleep(_READ_BACKOFF_S * (attempt + 1))
    raise ProjectLockedError(folder, unfinished=True)


def _pair_stamp(folder: Path) -> tuple[tuple[int, int, int] | None, ...]:
    """Detect atomic replacements, including same-key publishes and rollbacks."""
    versions = []
    for name in (_PROJECT, _TRANSCRIPT):
        try:
            stat = (folder / name).stat()
        except FileNotFoundError:
            versions.append(None)
        else:
            versions.append((stat.st_dev, stat.st_ino, stat.st_ctime_ns))
    return tuple(versions)


def _read_pair(folder: Path) -> tuple[Project, Transcript | None]:
    """Read a consistent linked pair, repairing an interrupted publish first."""
    for attempt in range(3):
        try:
            _recover(folder)
        except OSError as error:
            if (
                error.errno not in (errno.EACCES, errno.EPERM, errno.EROFS)
                or attempt == 2
            ):
                raise
        try:
            pair = _read_linked(folder)
        except TranscriptLinkError:
            if not _repair_v1(folder):
                raise
            continue
        if pair is not None:
            return pair
        if attempt < 2:
            time.sleep(_READ_BACKOFF_S * (attempt + 1))
    raise ProjectLockedError(folder, unfinished=True)


def _repair_v1(folder: Path) -> bool:
    """Undo a v1.0 ``--force`` that died between its two writes.

    v1.0 archived the old pair, wrote the new transcript, then the project.
    When the project still equals an archived project, the archived transcript
    is restored and the unlinked new one is kept under ``history/``.
    """
    history = folder / "history"
    if not history.is_dir():
        return False
    with _writer_lock(folder, RECOVERY_WAIT_S):
        if (folder / _PENDING).exists():
            return True  # a crashed v1.1 publish; _recover handles it
        data = (folder / _PROJECT).read_bytes()
        project = _read_document(folder / _PROJECT, Project)
        try:
            _linked_transcript(folder, project)
            return True  # repaired meanwhile
        except TranscriptLinkError:
            pass
        for archive in sorted(history.glob("revision-*")):
            try:
                if (archive / _PROJECT).read_bytes() != data:
                    continue
                old = (archive / _TRANSCRIPT).read_bytes()
                transcript = Transcript.model_validate_json(old)
                project.validate_transcript(transcript)
            except (OSError, ValueError):
                continue
            _sync_directory(archive)
            current = folder / _TRANSCRIPT
            if current.exists():
                _archive(
                    history,
                    f"orphan-{time.time_ns()}",
                    {_TRANSCRIPT: current.read_bytes()},
                )
            else:
                _sync_directory(history)
                _sync_directory(folder)
            atomic_write_bytes(current, old)
            return True
    return False


def peek_project(folder: Path) -> Project | None:
    """Read project.json alone, without locks or link checks; None if unreadable."""
    try:
        return _read_document(folder / _PROJECT, Project)
    except (OSError, ValueError):
        return None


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
        for name in (record.get("archive"), record.get("orphan")):
            if name and (target := folder / "history" / name).is_dir():
                _sync_directory(target)
    elif (
        current is not None
        and current.project_id == project.project_id
        and current.revision == base["revision"]
        and current.cache_key == base["cache_key"]
    ):
        # Old files are still in place unless the archive already holds them.
        _archive_current(folder, record)
        _write_atomic(folder / _TRANSCRIPT, transcript)
        _write_atomic(folder / _PROJECT, project)
    else:
        _set_aside(folder, pending, "stale")
        return
    history = folder / "history"
    if history.is_dir():
        _sync_directory(history)
    # Persist any earlier renames before discarding the redo record.
    _sync_directory(folder)
    pending.unlink()
    _sync_directory(folder)


def _set_aside(folder: Path, path: Path, reason: str) -> None:
    archive = folder / "history"
    archive.mkdir(parents=True, exist_ok=True)
    os.replace(path, archive / f"{reason}-{time.time_ns()}{path.suffix}")
    _sync_directory(archive)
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
    if project.cache_key is not None:
        _read_optional(folder / _TRANSCRIPT, Transcript)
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

    Handles the first link and a ``--force`` replacement. The redo record is
    written before anything else (archive included); a process killed at any
    later point is rolled forward by the next reader or writer.
    """
    transcript = Transcript.model_validate(transcript)
    with _writer_lock(folder):
        _recover_locked(folder)
        current = _read_document(folder / _PROJECT, Project)
        _linked_transcript(folder, current)
        if current != expected:
            raise ProjectConflictError(
                "Project changed during transcription. Retry.",
                code="transcription_conflict",
            )
        path = folder / _TRANSCRIPT
        old = path.read_bytes() if path.exists() else None
        archive: str | None = None
        orphan: str | None = None
        if current.cache_key is None:
            updated = current.model_copy(
                update={
                    "cache_key": transcript.cache_key,
                    "revision": current.revision + 1,
                }
            )
            # An unlinked file is a leftover of an interrupted v1.0 link.
            if old is not None and _read_optional(path, Transcript) != transcript:
                orphan = f"orphan-{time.time_ns()}"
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
            archive = _archive_name(
                folder / "history",
                f"revision-{current.revision}",
                {_PROJECT: (folder / _PROJECT).read_bytes(), _TRANSCRIPT: old or b""},
            )
        try:
            updated.validate_transcript(transcript)
        except ValueError as error:
            raise TranscriptLinkError(str(error)) from error
        record = dict(
            base=dict(revision=current.revision, cache_key=current.cache_key),
            archive=archive,
            orphan=orphan,
            project=updated.model_dump_json(),
            transcript=transcript.model_dump_json(),
        )
        atomic_write_json(folder / _PENDING, record)
        try:
            _archive_current(folder, record)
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


def _archive_name(history: Path, name: str, files: dict[str, bytes]) -> str:
    """Reuse an identical archive, never overwrite a different one."""
    candidate = name
    while (history / candidate).exists():
        if all(
            (history / candidate / filename).exists()
            and (history / candidate / filename).read_bytes() == data
            for filename, data in files.items()
        ):
            return candidate
        if not any((history / candidate / filename).exists() for filename in files):
            return candidate  # an empty directory from an earlier crash
        candidate = f"{name}-{time.time_ns()}"
    return candidate


def _archive_current(folder: Path, record: dict[str, object]) -> None:
    """Copy the still-unpublished old files into the record's archive."""
    history = folder / "history"
    path = folder / _TRANSCRIPT
    if record.get("orphan"):
        name = str(record["orphan"])
        pending = Transcript.model_validate_json(str(record["transcript"]))
        if path.exists() and _read_optional(path, Transcript) != pending:
            _archive(history, name, {_TRANSCRIPT: path.read_bytes()})
        elif (history / name).is_dir():
            _archive(history, name, {})
    if record.get("archive"):
        target = history / str(record["archive"])
        files = {
            name: (folder / name).read_bytes()
            for name in (_PROJECT, _TRANSCRIPT)
            if not (target / name).exists()
        }
        _archive(history, str(record["archive"]), files)


def _archive(history: Path, name: str, files: dict[str, bytes]) -> None:
    target_dir = history / name
    target_dir.mkdir(parents=True, exist_ok=True)
    for filename, data in files.items():
        target = target_dir / filename
        if target.exists():
            if target.read_bytes() != data:
                raise ProjectConflictError(
                    f"Conflicting project archive: {target_dir}",
                    code="archive_conflict",
                    path=target_dir,
                )
        else:
            atomic_write_bytes(target, data)
    # Make the new directory entries durable before the archived files matter.
    _sync_directory(target_dir)
    _sync_directory(history)
    _sync_directory(history.parent)


def replace_transcript(folder: Path, expected: Project, transcript: Transcript) -> None:
    """Archive the linked pair before publishing a replacement under one lock."""
    if expected.cache_key is None:
        raise TranscriptLinkError("No linked transcript to replace")
    publish_transcript(folder, expected, transcript)
