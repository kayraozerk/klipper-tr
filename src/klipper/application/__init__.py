"""Render, approve and publish the current edit of a local project."""

import shutil
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel

from klipper import captions, render, store
from klipper.domain import SHA256, Export, Project
from klipper.media import MediaError
from klipper.selection import validate_clip_duration

from .layout import PROJECT_FOLDER, output_root, video_name
from .recipe import Recipe, digest, prepare
from .session import ensure_current


class Proof(BaseModel):
    """Identity of a rendered artifact, persisted only for full proofs."""

    revision: int
    path: Path
    render_key: SHA256
    sha256: SHA256
    quick: bool
    approved_at: datetime | None = None
    approval: Literal["manual", "auto"] = "manual"


def _manifest(folder: Path) -> Path:
    return folder / "cache" / "proofs" / "full.json"


def proof(
    folder: Path,
    *,
    quick: bool = False,
    candidate: str | None = None,
    expected_revision: int | None = None,
) -> Proof:
    """Render a preview or a full proof without granting approval."""
    folder = folder.absolute()
    with store.file_lock(folder / ".proof.lock"):
        project = store.open_project(folder)
        ensure_current(project, candidate, expected_revision)
        recipe = prepare(folder, project)
        spec = recipe.spec
        if quick:
            spec = replace(spec, size=(540, 960), preset="ultrafast")
        manifest = _manifest(folder)
        kind = "quick" if quick else "full"
        path = render.render(spec, manifest.with_name(f"{kind}-{project.revision}.mp4"))
        artifact = Proof(
            revision=project.revision,
            path=path,
            quick=quick,
            render_key=recipe.render_key,
            sha256=digest(path),
        )
        current = store.open_project(folder)
        if current != project:
            raise ValueError("Project changed while rendering.")
        if not quick:
            if current.edit and current.edit.approved_revision is not None:
                current.edit.approved_revision = None
                store.save_project(folder, current)
            store.atomic_write_json(manifest, artifact)
        return artifact


def proof_current(folder: Path) -> bool:
    """Report whether the saved full proof still matches the current recipe.

    An approval made before a recipe change (e.g. a new loudness method) keeps
    its revision but needs a new full proof. The source file is not hashed.
    """
    folder = folder.absolute()
    manifest = _manifest(folder)
    try:
        artifact = Proof.model_validate_json(manifest.read_bytes())
        project = store.open_project(folder)
        if artifact.quick or artifact.revision != project.revision:
            return False
        key = prepare(folder, project, verify_source=False).render_key
    except (OSError, ValueError, RuntimeError, MediaError):
        return False
    return key == artifact.render_key


def _verified(folder: Path, project: Project) -> tuple[Proof, Recipe]:
    manifest = _manifest(folder)
    if not manifest.is_file():
        raise ValueError("Render a full proof first.")
    artifact = Proof.model_validate_json(manifest.read_bytes())
    if artifact.quick or artifact.revision != project.revision:
        raise ValueError("A full proof of the current revision is required.")
    recipe = prepare(folder, project)
    if artifact.render_key != recipe.render_key:
        raise ValueError("Render recipe changed. Render a new full proof.")
    if digest(artifact.path) != artifact.sha256:
        raise ValueError("Full proof SHA-256 mismatch.")
    return artifact, recipe


def approve(
    folder: Path,
    revision: int,
    *,
    mode: Literal["manual", "auto"] = "manual",
    candidate: str | None = None,
) -> Proof:
    """Approve only the verified full proof of the requested current revision."""
    folder = folder.absolute()
    with store.file_lock(folder / ".proof.lock"):
        project = store.open_project(folder)
        ensure_current(project, candidate, None)
        if project.revision != revision or project.edit is None:
            raise ValueError("Only the current edit revision may be approved.")
        artifact, _ = _verified(folder, project)
        artifact.approved_at = datetime.now(UTC)
        artifact.approval = mode
        store.atomic_write_json(_manifest(folder), artifact)
        project.edit.approved_revision = revision
        store.save_project(folder, project)
        return artifact


_SIDECARS = (".mp4", ".srt", ".json")


def _name(directory: Path, stem: str, index: int) -> Path:
    return directory / f"{stem if index == 1 else f'{stem}_{index}'}.mp4"


def _reserve(directory: Path, stem: str, cleanup: ExitStack) -> Path:
    """Claim all three names exclusively, including on non-hardlink volumes."""
    index = 1
    while True:
        video = _name(directory, stem, index)
        with ExitStack() as attempt:
            try:
                for path in (
                    video,
                    video.with_suffix(".srt"),
                    video.with_suffix(".json"),
                ):
                    path.touch(exist_ok=False)
                    attempt.callback(path.unlink, missing_ok=True)
            except FileExistsError:
                index += 1
                continue
            cleanup.enter_context(attempt.pop_all())
            return video


def _directory(folder: Path, project: Project, output_dir: Path | None) -> Path:
    if output_dir is not None:
        return output_dir.expanduser().absolute()
    if folder.name == PROJECT_FOLDER:
        return folder.parent
    return output_root() / video_name(Path(project.source.path))


def _stem(project: Project) -> str:
    edit = project.edit
    order = next(
        (
            number
            for number, candidate in enumerate(project.candidates, 1)
            if edit is not None and candidate.id == edit.candidate_id
        ),
        1,
    )
    return f"c{order}"


def export_target(folder: Path, output_dir: Path | None = None) -> Path:
    """Predict the MP4 name export would use now, with a _2 suffix when taken."""
    folder = folder.absolute()
    project = store.open_project(folder)
    directory = _directory(folder, project, output_dir)
    stem = _stem(project)
    index = 1
    while any(
        _name(directory, stem, index).with_suffix(suffix).exists()
        for suffix in _SIDECARS
    ):
        index += 1
    return _name(directory, stem, index)


def export(
    folder: Path,
    output_dir: Path | None = None,
    *,
    candidate: str | None = None,
    expected_revision: int | None = None,
) -> Export:
    """Copy the approved bytes and publish matching sidecars without overwriting."""
    folder = folder.absolute()
    with store.file_lock(folder / ".proof.lock"), ExitStack() as cleanup:
        project = store.open_project(folder)
        ensure_current(project, candidate, expected_revision)
        edit = project.edit
        if edit is not None:
            validate_clip_duration(edit.range)
        if edit is None or edit.approved_revision != project.revision:
            raise ValueError("Approve the current revision first.")
        artifact, recipe = _verified(folder, project)
        if artifact.approved_at is None:
            raise ValueError("Approve the full proof first.")
        directory = _directory(folder, project, output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        stem = _stem(project)
        with TemporaryDirectory(dir=directory) as staging:
            copy = Path(staging) / "proof.mp4"
            shutil.copyfile(artifact.path, copy)
            if digest(copy) != artifact.sha256:
                raise ValueError("Copied proof SHA-256 mismatch.")
            video = _reserve(directory, stem, cleanup)
            record = Export(
                edit_revision=project.revision,
                path=str(video),
                sha256=artifact.sha256,
                render_key=artifact.render_key,
                approved_at=artifact.approved_at,
                app_version=version("klipper-tr"),
                verified=True,
            )
            receipt = {
                **record.model_dump(mode="json"),
                "source_sha256": project.source_sha256,
                "range": edit.range.model_dump(),
                "candidate_id": edit.candidate_id,
                "approval": artifact.approval,
                "permission": project.permission.model_dump(),
                "model_id": recipe.transcript.model_id,
                "model_sha256": recipe.transcript.model_sha256,
                "framing": {
                    "requested": recipe.framing.requested,
                    "layout": recipe.framing.layout,
                    "crop_rect": (
                        recipe.framing.crop.model_dump()
                        if recipe.framing.crop
                        else None
                    ),
                    "protected_regions": [
                        region.model_dump() for region in edit.protected_regions
                    ],
                    "lower_third": recipe.framing.lower_third,
                    "caption_y": recipe.framing.anchor_y,
                },
            }
            captions.write_srt(recipe.track, video.with_suffix(".srt"))
            store.atomic_write_json(video.with_suffix(".json"), receipt)
            copy.replace(video)
        project.exports.append(record)
        store.save_project(folder, project)
        cleanup.pop_all()
        return record
