"""Read and write a local Klipper project directory."""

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


@contextmanager
def file_lock(path: Path, timeout: float = 0.0) -> Iterator[None]:
    """Exclusively lock a stable lock file, waiting up to ``timeout`` seconds.

    Raises ``BlockingIOError`` when another writer still holds the lock.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with path.open("ab") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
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
def _writer_lock(folder: Path) -> Iterator[None]:
    try:
        with file_lock(folder / ".klipper.lock"):
            yield
    except BlockingIOError as error:
        raise ProjectLockedError(f"project folder is locked: {folder}") from error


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


def open_project(folder: Path) -> Project:
    """Open a project and verify its declared transcript and references."""
    project = _read_document(folder / _PROJECT, Project)
    _linked_transcript(folder, project)
    return project


def load_transcript(folder: Path) -> Transcript | None:
    """Load the project's validated transcript when a link is present."""
    project = _read_document(folder / _PROJECT, Project)
    return _linked_transcript(folder, project)


def save_transcript(folder: Path, transcript: Transcript) -> Transcript:
    """Store the transcript once, before setting the project's cache_key."""
    path = folder / _TRANSCRIPT
    # Inspect existing versions before creating the lock file.
    _read_optional(folder / _PROJECT, Project)
    _read_optional(path, Transcript)
    transcript = Transcript.model_validate(transcript)
    with _writer_lock(folder):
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


def replace_transcript(folder: Path, expected: Project, transcript: Transcript) -> None:
    """Archive the linked pair before publishing a replacement under one lock."""
    transcript = Transcript.model_validate(transcript)
    with _writer_lock(folder):
        current = open_project(folder)
        if current != expected:
            raise ProjectConflictError("Project changed during transcription. Retry.")
        if current.cache_key is None:
            raise TranscriptLinkError("No linked transcript to replace")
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
        updated.validate_transcript(transcript)
        archive = folder / "history" / f"revision-{current.revision}"
        archive.mkdir(parents=True, exist_ok=True)
        old = (folder / _TRANSCRIPT).read_bytes()
        for name, data in (
            (_PROJECT, (folder / _PROJECT).read_bytes()),
            (_TRANSCRIPT, old),
        ):
            target = archive / name
            if target.exists():
                if target.read_bytes() != data:
                    raise ProjectConflictError(
                        f"Conflicting project archive: {archive}"
                    )
            else:
                atomic_write_bytes(target, data)
        try:
            _write_atomic(folder / _TRANSCRIPT, transcript)
            _write_atomic(folder / _PROJECT, updated)
        except BaseException:
            # A directory sync can fail after the rename already succeeded.
            if _read_document(folder / _PROJECT, Project) == current:
                atomic_write_bytes(folder / _TRANSCRIPT, old)
            raise
