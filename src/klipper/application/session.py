"""Initialize projects, select clips, and record review sessions."""

import csv
import hashlib
import json
import shutil
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from klipper import errors, render, selection, store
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
from klipper.errors import KlipperError
from klipper.media import (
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
        peek = store.peek_project(folder)
        if peek is None or not _matches(peek, fingerprint, section, audio_index):
            continue
        # Only a matching project may need recovery. Surface its open errors.
        project = store.open_project(folder)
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


SELECTION_CACHE_VERSION = 1


def selection_cache(folder: Path) -> Path:
    """Versioned cache of the last selection's argument metadata.

    Titles, key sentences, confidence and the selector path live here, not
    in project.json: a v1.0 reader rejects unknown project fields.
    """
    return folder / "cache" / "selection.json"


def read_selection(folder: Path) -> dict | None:
    """Return the cached selection metadata, or None when absent or outdated."""
    try:
        data = json.loads(selection_cache(folder).read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != SELECTION_CACHE_VERSION:
        return None
    return data


def _write_selection(
    folder: Path, transcript_digest: str, result: selection.SelectionResult
) -> None:
    def entry(candidate: Candidate, status: str) -> dict[str, object]:
        detail = result.details.get(candidate.id)
        extra = (
            {
                "title": detail.title,
                "key_sentence": detail.key_sentence,
                "key_sentence_id": detail.key_sentence_id,
                "kind": detail.kind,
                "path": detail.path,
                "long_reason": detail.long_reason,
                "summary": detail.summary,
                "suggested_title": detail.suggested_title,
            }
            if detail
            else {}
        )
        return {
            "id": candidate.id,
            "status": status,
            "range": candidate.range.model_dump(),
            "confidence": candidate.score,
            **extra,
            "reasons": candidate.reasons,
        }

    path = selection_cache(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(
        path,
        {
            "version": SELECTION_CACHE_VERSION,
            "selector": result.path,
            "selector_version": selection.SELECTOR_VERSION,
            "fallback_reason": result.fallback_reason,
            "fallback_code": result.fallback_code,
            "engines": list(result.engines),
            "main_idea": result.main_idea,
            "transcript_digest": transcript_digest,
            "settings": {
                "maximum": result.maximum,
                "sensitivity": result.sensitivity,
                "threshold": result.threshold,
            },
            "candidates": [
                *(entry(c, "selected") for c in result.candidates),
                *(entry(c, "over_limit") for c in result.over_limit),
                *(entry(c, "below_threshold") for c in result.below_threshold),
            ],
            "reasons": result.elimination_reasons,
        },
    )


def suggest(
    folder: Path,
    *,
    maximum: int | None = None,
    sensitivity: selection.Sensitivity = "balanced",
    deep: bool = False,
    progress: Callable[[str], None] | None = None,
) -> selection.SelectionResult | None:
    """Persist current proposals, preserving manual and edited candidates.

    ``maximum=None`` keeps every argument above the threshold (automatic).
    Active and parked edits keep their candidates available for review.
    ``deep`` runs deep analysis when its models are available and falls
    back to the rule path otherwise (the result names the reason). Model
    outputs are cached under ``cache/deep``.
    """
    from klipper.selection import pipeline

    before = store.open_project(folder)
    transcript = store.load_transcript(folder)
    if transcript is None:
        return None
    result = pipeline.select(
        transcript,
        before.annotations,
        maximum=maximum,
        sensitivity=sensitivity,
        deep=deep,
        cache_dir=folder / "cache" / "deep",
        progress=progress,
    )
    candidates = {candidate.id: candidate for candidate in result.candidates}
    for candidate in before.candidates:
        if (
            candidate.origin == "manuel"
            or (before.edit and before.edit.candidate_id == candidate.id)
            or _parked(folder, candidate.id).is_file()
        ):
            candidates.setdefault(candidate.id, candidate)
    project = before.model_copy(update={"candidates": list(candidates.values())})
    if project.ui_state and project.ui_state.candidate_id not in candidates:
        project.ui_state = None
    store.save_project(folder, project, expected=before)
    _write_selection(folder, selection.transcript_digest(transcript), result)
    return result


def _parked(folder: Path, candidate_id: str) -> Path:
    name = hashlib.sha256(candidate_id.encode()).hexdigest()[:32]
    return folder / "cache" / "edits" / f"{name}.json"


def _modified(edit: Edit, candidate: Candidate | None) -> bool:
    """Whether the edit holds work beyond the candidate's automatic defaults."""
    return bool(
        edit.cues
        or edit.hidden_cues
        or edit.crop_rect is not None
        or edit.layout != "fit"
        or edit.protected_regions
        or edit.style_id != "reels"
        or candidate is None
        or edit.range != candidate.range
    )


def _park(folder: Path, project: Project) -> None:
    """Keep a corrected edit when another candidate takes the single edit slot."""
    edit = project.edit
    if edit is None:
        return
    candidate = next((c for c in project.candidates if c.id == edit.candidate_id), None)
    path = _parked(folder, edit.candidate_id)
    if _modified(edit, candidate):
        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(
            path, edit.model_copy(update={"approved_revision": None})
        )
    else:
        path.unlink(missing_ok=True)


def _restore(folder: Path, project: Project, candidate: Candidate) -> Edit | None:
    """Bring back a parked edit for this candidate if it still fits the project."""
    try:
        edit = Edit.model_validate_json(_parked(folder, candidate.id).read_bytes())
        if edit.candidate_id != candidate.id:
            return None
        restored = Project.model_validate(
            {**project.model_dump(), "edit": edit.model_dump()}
        )
        restored.validate_transcript(store.load_transcript(folder))
    except (OSError, ValueError):
        return None
    return edit


def candidate_edit(folder: Path, project: Project, candidate: Candidate) -> Edit:
    """Read the current correction or defaults without changing the project."""
    edit = project.edit
    if edit is not None and edit.candidate_id == candidate.id:
        return edit.model_copy(deep=True)
    restored = _restore(folder, project, candidate)
    if restored is not None:
        return restored
    return Edit(
        candidate_id=candidate.id,
        range=candidate.range,
        layout="fit",
        protected_regions=[],
        style_id="reels",
        cues=[],
    )


def _save_edit(folder: Path, before: Project, project: Project) -> Project:
    """Keep the outgoing correction before switching the active edit."""
    with store.file_lock(folder / ".edits.lock"):
        if store.open_project(folder) != before:
            raise KlipperError("project_stale")
        if before.edit and before.edit.candidate_id != project.edit.candidate_id:
            _park(folder, before)
        return store.save_project(folder, project, expected=before)


def select_edit(
    folder: Path, candidate: Candidate, *, expected_edit: Edit | None = None
) -> Project:
    """Select the current correction for full proof rendering."""
    before = store.open_project(folder)
    if candidate not in before.candidates:
        raise KlipperError("candidate_changed")
    edit = candidate_edit(folder, before, candidate)
    selection.validate_clip_duration(edit.range)
    if expected_edit is not None and edit != expected_edit.model_copy(
        update={"approved_revision": edit.approved_revision}
    ):
        raise KlipperError("project_stale")
    project = before.model_copy(
        update={
            "edit": edit,
            "ui_state": UIState(
                candidate_id=candidate.id, position_ms=edit.range.start_ms
            ),
        }
    )
    return _save_edit(folder, before, project)


def _candidate(project: Project, reference: str | None) -> Candidate:
    if reference is None:
        if project.ui_state is None:
            raise KlipperError("candidate_required")
        reference = project.ui_state.candidate_id
    for number, candidate in enumerate(project.candidates, 1):
        if reference in (candidate.id, str(number)):
            return candidate
    raise KlipperError("candidate_unknown", reference=reference)


STALE = errors.message("project_stale")


def ensure_current(
    project: Project, reference: str | None, revision: int | None
) -> None:
    """Reject a command aimed at a candidate or revision no longer on disk."""
    if revision is not None and project.revision != revision:
        raise KlipperError("project_stale")
    if reference is not None:
        try:
            candidate = _candidate(project, reference)
        except ValueError as exc:
            raise KlipperError("project_stale") from exc
        if project.edit is None or project.edit.candidate_id != candidate.id:
            raise KlipperError("project_stale")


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
        raise KlipperError("project_stale")
    candidate = _candidate(before, reference)
    state = before.ui_state
    if state is not None and state.candidate_id != candidate.id:
        state = None
    if include_question is None:
        include_question = state.include_question if state else False
    if context_ms is None:
        context_ms = state.context_ms if state else 10_000
    edit = candidate_edit(folder, before, candidate)
    interval = edit.range
    if include_question:
        transcript = store.load_transcript(folder)
        if transcript is None:
            raise KlipperError("question_transcript")
        interval = selection.range_with_question(
            candidate, transcript, before.annotations
        )
    elif state is not None and state.include_question:
        interval = candidate.range
    selection.validate_clip_duration(interval)
    if interval != edit.range:
        from .editing import move_range

        edit = move_range(folder, before, edit, interval)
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
        raise KlipperError("position_outside")

    project = before.model_copy(update={"edit": edit})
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
        saved = _save_edit(folder, before, project)
        return Review(video, candidate, interval, context, position_ms, saved.revision)
    info = probe(video)
    if source.audio_index is None:
        raise KlipperError("audio_required")
    if digest(video) != before.source_sha256:
        raise KlipperError("source_changed", "Source SHA-256 mismatch.")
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
        saved = _save_edit(folder, before, project)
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
