"""Initialize projects, select clips, and record review sessions."""

import csv
import shutil
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from klipper import render, selection, store
from klipper.domain import (
    SCHEMA_VERSION,
    Candidate,
    Edit,
    Permission,
    Project,
    Range,
    Source,
    UIState,
)
from klipper.media import (
    MediaError,
    MediaInfo,
    MissingAudioError,
    SilentAudioError,
    check_audio,
    probe,
)

from .layout import PROJECT_FOLDER, output_root, video_name
from .recipe import digest

LOCK_WAIT_S = 30.0


def initialize(
    video: Path,
    permission: Permission,
    *,
    section: Range | None = None,
    output_dir: Path | None = None,
    fresh: bool = False,
    info: MediaInfo | None = None,
    audio_index: int | None = None,
) -> tuple[Path, bool]:
    """Return the project folder and whether a previous project was resumed."""
    video = video.expanduser().absolute()
    info = info or probe(video)
    if audio_index is None:
        audio_index = info.audio_index
    root = output_root(output_dir)
    fingerprint = digest(video)
    name = video_name(video)
    with _root_lock(root):
        legacy = None
        if not fresh:
            directories = sorted(
                (
                    path
                    for path in root.iterdir()
                    if not path.name.startswith(".") and path.is_dir()
                ),
                key=lambda path: (path.name != name, path.name),
            )
            folder = _find_project(
                (path / PROJECT_FOLDER for path in directories),
                fingerprint,
                section,
                audio_index,
            )
            if folder is not None:
                return folder, True
            old_root = root / "projeler"
            if old_root.is_dir():
                legacy = _find_project(
                    sorted(
                        path
                        for path in old_root.iterdir()
                        if not path.name.startswith(".")
                    ),
                    fingerprint,
                    section,
                    audio_index,
                )
        with TemporaryDirectory(prefix=".project-", dir=root) as staging:
            project = Path(staging) / PROJECT_FOLDER
            if legacy is None:
                store.save_project(
                    project,
                    _new_project(
                        video, permission, fingerprint, section, info, audio_index
                    ),
                )
            else:
                with store.file_lock(legacy / ".klipper.lock"):
                    shutil.copytree(legacy, project)
            for number in count(1):
                destination = root / (name if number == 1 else f"{name} ({number})")
                try:
                    destination.mkdir()
                except FileExistsError:
                    continue
                break
            try:
                project.rename(destination / PROJECT_FOLDER)
            except OSError:
                destination.rmdir()
                raise
            return destination / PROJECT_FOLDER, legacy is not None


@contextmanager
def _root_lock(root: Path) -> Iterator[None]:
    """Wait briefly for a parallel job in the same output root."""
    try:
        with store.file_lock(root / ".projects.lock", timeout=LOCK_WAIT_S):
            yield
    except BlockingIOError:
        raise ValueError(
            "Bu klasörde başka bir Klipper işi sürüyor. "
            "O iş bitince aynı komutu tekrar çalıştırın."
        ) from None


def _new_project(
    video: Path,
    permission: Permission,
    fingerprint: str,
    section: Range | None,
    info: MediaInfo,
    audio_index: int | None,
) -> Project:
    try:
        check_audio(video, info, audio_index=audio_index)
    except SilentAudioError as exc:
        raise ValueError(
            f"'{video.name}' dosyasında seçilen ses izi tamamen sessiz. Sesi duyulan bir iz seçin."
        ) from exc
    except MissingAudioError as exc:
        raise ValueError(
            f"'{video.name}' dosyasında ses izi yok. Sesli bir video seçin."
        ) from exc
    return Project(
        schema_version=SCHEMA_VERSION,
        project_id=uuid4(),
        source_sha256=fingerprint,
        source=Source(
            path=str(video),
            duration_ms=info.duration_ms,
            width=info.width,
            height=info.height,
            rotation_deg=info.rotation,
            video_index=info.video_stream_indices[0],
            audio_index=audio_index,
            section=section or Range(start_ms=0, end_ms=info.duration_ms),
        ),
        permission=permission,
    )


def _find_project(
    folders: Iterable[Path],
    fingerprint: str,
    section: Range | None,
    audio_index: int | None,
) -> Path | None:
    for folder in folders:
        try:
            project = store.open_project(folder)
        except (OSError, ValueError, RuntimeError) as error:
            # A busy or damaged project for this same video must surface,
            # not silently start a second project beside it.
            if (peek := store.peek_project(folder)) is not None and _matches(
                peek, fingerprint, section, audio_index
            ):
                raise error
            continue
        if _matches(project, fingerprint, section, audio_index):
            return folder
    return None


def _matches(
    project: Project, fingerprint: str, section: Range | None, audio_index: int | None
) -> bool:
    expected = section or Range(start_ms=0, end_ms=project.source.duration_ms)
    return (
        project.source_sha256 == fingerprint
        and project.source.section == expected
        and project.source.audio_index == audio_index
    )


def suggest(folder: Path) -> selection.SelectionResult | None:
    """Persist current proposals, preserving manually created candidates."""
    before = store.open_project(folder)
    transcript = store.load_transcript(folder)
    if transcript is None:
        return None
    result = selection.select_candidates(transcript, before.annotations)
    candidates = [
        *result.candidates,
        *(c for c in before.candidates if c.origin == "manuel"),
    ]
    ids = {candidate.id for candidate in candidates}
    project = before.model_copy(update={"candidates": candidates})
    if project.edit and project.edit.candidate_id not in ids:
        project.edit = None
    if project.ui_state and project.ui_state.candidate_id not in ids:
        project.ui_state = None
    store.save_project(folder, project, expected=before)
    return result


def _with_edit(
    project: Project, candidate: Candidate, interval: Range, folder: Path
) -> Project:
    edit = project.edit
    if edit is not None and edit.candidate_id == candidate.id:
        if edit.range == interval:
            return project.model_copy()
        # Same clip, new range: keep corrections exactly as the edit view does.
        from .editing import move_range

        return project.model_copy(
            update={"edit": move_range(folder, project, edit, interval)}
        )
    return project.model_copy(
        update={
            "edit": Edit(
                candidate_id=candidate.id,
                range=interval,
                layout="fit",
                protected_regions=[],
                style_id="reels",
                cues=[],
            )
        }
    )


def select_edit(folder: Path, candidate: Candidate) -> Project:
    """Set a candidate as the current fit edit for full proof rendering."""
    before = store.open_project(folder)
    if candidate not in before.candidates:
        raise ValueError("The candidate changed. Run suggest again.")
    project = _with_edit(before, candidate, candidate.range, folder)
    project.ui_state = UIState(
        candidate_id=candidate.id, position_ms=candidate.range.start_ms
    )
    return store.save_project(folder, project, expected=before)


def _candidate(project: Project, reference: str | None) -> Candidate:
    if reference is None:
        if project.ui_state is None:
            raise ValueError(
                "Choose a candidate first. Run klipper suggest to list candidates."
            )
        reference = project.ui_state.candidate_id
    for number, candidate in enumerate(project.candidates, 1):
        if reference in (candidate.id, str(number)):
            return candidate
    raise ValueError(
        f"Unknown candidate: {reference}. Run klipper suggest to list candidates."
    )


STALE = "Proje başka yerde değişti, yeniden yükleyin."


def ensure_current(
    project: Project, reference: str | None, revision: int | None
) -> None:
    """Reject a command aimed at a candidate or revision no longer on disk."""
    if revision is not None and project.revision != revision:
        raise ValueError(STALE)
    if reference is not None:
        try:
            candidate = _candidate(project, reference)
        except ValueError as exc:
            raise ValueError(STALE) from exc
        if project.edit is None or project.edit.candidate_id != candidate.id:
            raise ValueError(STALE)


@dataclass(frozen=True)
class Review:
    """Context preview with both source and preview-relative playhead positions."""

    path: Path
    candidate: Candidate
    interval: Range
    context: Range
    position_ms: int
    revision: int = 0


def review(
    folder: Path,
    reference: str | None,
    *,
    include_question: bool | None = None,
    context_ms: int | None = None,
    position_ms: int | None = None,
    select_only: bool = False,
    style: str | None = None,
    expected_revision: int | None = None,
) -> Review:
    """Render a context clip and persist its selected source position."""
    before = store.open_project(folder)
    if expected_revision is not None and before.revision != expected_revision:
        raise ValueError(STALE)
    candidate = _candidate(before, reference)
    state = before.ui_state
    if state is not None and state.candidate_id != candidate.id:
        state = None
    if include_question is None:
        include_question = state.include_question if state else False
    if context_ms is None:
        context_ms = state.context_ms if state else 10_000
    interval = candidate.range
    if include_question:
        transcript = store.load_transcript(folder)
        if transcript is None:
            raise ValueError("Transcribe the project before including a question.")
        interval = selection.range_with_question(
            candidate, transcript, before.annotations
        )
    if (
        not include_question
        and before.edit
        and before.edit.candidate_id == candidate.id
        and (state is None or not state.include_question)
    ):
        interval = before.edit.range

    source = before.source
    context = Range(
        start_ms=max(0, interval.start_ms - context_ms),
        end_ms=min(source.duration_ms, interval.end_ms + context_ms),
    )
    if position_ms is None:
        position_ms = state.position_ms if state else interval.start_ms
        if not context.start_ms <= position_ms < context.end_ms:
            position_ms = interval.start_ms
    elif not context.start_ms <= position_ms < context.end_ms:
        raise ValueError("Resume position must be inside the context preview.")

    project = _with_edit(before, candidate, interval, folder)
    project.ui_state = UIState(
        candidate_id=candidate.id,
        position_ms=position_ms,
        include_question=include_question,
        context_ms=context_ms,
    )
    if style and project.edit and style != project.edit.style_id:
        project.edit = project.edit.model_copy(update={"style_id": style})
    video = folder / source.path
    if select_only:
        saved = store.save_project(folder, project, expected=before)
        return Review(video, candidate, interval, context, position_ms, saved.revision)
    info = probe(video)
    if source.audio_index is None:
        raise MediaError("The project has no selected audio stream.")
    if digest(video) != before.source_sha256:
        raise ValueError("Source SHA-256 mismatch.")
    previews = folder / "cache" / "reviews"
    previews.mkdir(parents=True, exist_ok=True)
    path = render.cut(
        video,
        context,
        previews / "context.mp4",
        video_index=info.video_stream_indices.index(source.video_index),
        audio_index=info.audio_stream_indices.index(source.audio_index),
        size=(540, 960),
        preset="ultrafast",
    )
    try:
        saved = store.save_project(folder, project, expected=before)
    except (OSError, ValueError, RuntimeError):
        path.unlink(missing_ok=True)
        raise
    return Review(path, candidate, interval, context, position_ms, saved.revision)


def measure(
    folder: Path,
    *,
    used: bool,
    edits: int,
    active_min: float,
    total_min: float | None,
    method: str,
    reference: str | None = None,
) -> Path:
    """Append one pilot measurement, including projects with zero proposals."""
    path = folder / "olcum.csv"
    with store.file_lock(folder / ".measure.lock"):
        project = store.open_project(folder)
        try:
            previous = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            previous = ""
        with StringIO(newline="") as buffer:
            writer = csv.writer(buffer, lineterminator="\n")
            if not previous:
                writer.writerow(
                    (
                        "timestamp_utc",
                        "project_id",
                        "candidate_id",
                        "candidate_count",
                        "method",
                        "used",
                        "edits",
                        "active_min",
                        "total_min",
                    )
                )
            candidate_id = (
                project.ui_state.candidate_id
                if project.ui_state
                else (project.edit.candidate_id if project.edit else "")
            )
            if reference is not None:
                candidate_id = _candidate(project, reference).id
            writer.writerow(
                (
                    datetime.now(UTC).isoformat(),
                    project.project_id,
                    candidate_id,
                    len(project.candidates),
                    method,
                    "yes" if used else "no",
                    edits,
                    active_min,
                    total_min,
                )
            )
            store.atomic_write_text(path, previous + buffer.getvalue())
    return path
