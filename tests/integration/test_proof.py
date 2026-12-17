"""Exercise proof approval and export on local media."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from klipper import application, asr, store
from klipper.application import layout
from klipper.cli import main
from klipper.domain import (
    Candidate,
    Cue,
    Edit,
    Permission,
    Project,
    Range,
    Source,
    Transcript,
)
from klipper.errors import KlipperError
from klipper.media import probe

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required"
)


def _project(folder: Path, video: Path) -> Project:
    info = probe(video)
    return store.save_project(
        folder,
        Project(
            schema_version=1,
            project_id=uuid4(),
            source_sha256=hashlib.sha256(video.read_bytes()).hexdigest(),
            source=Source(
                path=str(video),
                duration_ms=info.duration_ms,
                width=info.width,
                height=info.height,
                rotation_deg=info.rotation,
                video_index=info.video_stream_indices[0],
                audio_index=info.audio_index,
                section=Range(start_ms=0, end_ms=info.duration_ms),
            ),
            permission=Permission(use=True, demo=False),
        ),
    )


def _edit(folder: Path, clip: Range) -> Project:
    project = store.open_project(folder)
    project.candidates = [
        Candidate(
            id="c1",
            range=clip,
            sentence_ids=[],
            first_sentence="",
            score=0.0,
            reasons=[],
            flags=[],
            origin="manuel",
        )
    ]
    project.edit = Edit(
        candidate_id="c1",
        range=clip,
        layout="fit",
        protected_regions=[],
        style_id="reels",
        cues=[],
    )
    return store.save_project(folder, project)


def _visible(video: Path, seconds: float) -> None:
    info = probe(video)
    assert (info.width, info.height) == (1080, 1920)
    frame = video.with_suffix(".png")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            str(seconds),
            "-i",
            str(video),
            "-frames:v",
            "1",
            str(frame),
        ],
        check=True,
    )
    with Image.open(frame) as image:
        # In a landscape fit this strip is black padding before libass runs.
        strip = image.crop((90, 1270, 940, 1400)).convert("L")
        assert sum(strip.histogram()[170:]) > 300


@pytest.mark.m2
def test_interview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    video = Path(
        os.getenv(
            "KLIPPER_INTERVIEW",
            str(Path.home() / "Desktop/MyCodes/klipper-ops/ornek/roportaj.mp4"),
        )
    )
    if not video.is_file():
        pytest.skip("Set KLIPPER_INTERVIEW to the local Turkish interview")
    _project(tmp_path, video)
    doc = asr.transcribe(tmp_path)
    assert doc.model_id == "mlx-community/whisper-large-v3-turbo"
    clip = Range(start_ms=23000, end_ms=60000)
    project = _edit(tmp_path, clip)
    full = application.proof(tmp_path)
    application.approve(tmp_path, project.revision)
    exported = Path(application.export(tmp_path, tmp_path / "out").path)
    assert hashlib.sha256(exported.read_bytes()).hexdigest() == full.sha256
    assert abs(probe(exported).duration_ms - 37000) <= 100
    word = next(
        w
        for w in doc.words
        if 24000 <= w.range.start_ms < 59000 and w.range.end_ms - w.range.start_ms > 150
    )
    _visible(exported, (word.range.start_ms + word.range.end_ms) / 2000 - 23)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "Kayra's [test], 01:23"
    folder.mkdir()
    video = folder / "synthetic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:r=10:d=4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
    )
    project = _project(folder, video)
    fixture = Path(__file__).parents[1] / "fixtures" / "transcript.json"
    transcript = Transcript.model_validate_json(fixture.read_bytes())
    transcript.project_id = project.project_id
    transcript.source_sha256 = project.source_sha256
    store.save_transcript(folder, transcript)
    project.cache_key = transcript.cache_key
    store.save_project(folder, project)
    _edit(folder, Range(start_ms=100, end_ms=2000))
    return folder


def test_cli_export(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(command: str, *args: str) -> dict:
        monkeypatch.setattr(sys, "argv", ["klipper", command, str(folder), *args])
        assert main() == 0
        return json.loads(capsys.readouterr().out)

    quick = run("proof", "--quick")
    assert probe(quick["path"]).width == 540
    revision = quick["revision"]
    with pytest.raises(KlipperError) as error:
        application.approve(folder, revision)
    assert error.value.code == "proof_missing"
    full = run("proof")
    assert quick["render_key"] == full["render_key"]
    with pytest.raises(KlipperError) as error:
        application.export(folder, folder)
    assert error.value.code == "approval_required"
    run("approve", "--revision", str(revision))
    result = run("export", "-o", str(folder))
    video = Path(result["path"])
    _visible(video, 0.4)
    assert video.name == "c1.mp4"
    assert video.read_bytes() == Path(full["path"]).read_bytes()
    assert (
        hashlib.sha256(video.read_bytes()).hexdigest()
        == result["sha256"]
        == full["sha256"]
    )
    assert "00:00:00,000 -->" in video.with_suffix(".srt").read_text()
    receipt = json.loads(video.with_suffix(".json").read_text())
    project = store.open_project(folder)
    assert receipt == {
        **result,
        "model_id": "synthetic-model",
        "model_sha256": "b" * 64,
        "candidate_id": "c1",
        "approval": "manual",
        "permission": project.permission.model_dump(),
        "range": project.edit.range.model_dump(),
        "source_sha256": project.source_sha256,
        "framing": {
            "requested": "fit",
            "layout": "fit",
            "crop_rect": None,
            "protected_regions": [],
            "lower_third": receipt["framing"]["lower_third"],
            "caption_y": receipt["framing"]["caption_y"],
        },
    }
    assert result == project.exports[0].model_dump(mode="json")
    second = application.export(folder, folder)
    assert Path(second.path) == video.with_stem(video.stem + "_2")
    orphan = video.with_stem(video.stem + "_3").with_suffix(".srt")
    orphan.write_text("keep")
    assert Path(application.export(folder, folder).path).stem == video.stem + "_4"
    assert orphan.read_text() == "keep"
    assert video.read_bytes() == Path(full["path"]).read_bytes()
    Path(full["path"]).write_bytes(b"changed")
    with pytest.raises(KlipperError) as error:
        application.export(folder, folder)
    assert error.value.code == "proof_corrupt"


def test_revision_and_corrected_cue(folder: Path) -> None:
    full = application.proof(folder)
    application.approve(folder, full.revision)
    project = store.open_project(folder)
    project.edit.cues = [
        Cue(range=project.edit.range, text="Düzeltilmiş", sentence_ids=["s1"])
    ]
    current = store.save_project(folder, project)
    assert current.edit.approved_revision is None
    for revision in (full.revision, current.revision):
        with pytest.raises(KlipperError) as error:
            application.approve(folder, revision)
        assert error.value.code in {"approve_revision", "proof_outdated"}
    updated = application.proof(folder)
    assert updated.render_key != full.render_key
    application.approve(folder, updated.revision)
    video = Path(application.export(folder, folder).path)
    assert "Düzeltilmiş" in video.with_suffix(".srt").read_text()


def test_export_rolls_back_on_save_conflict(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = application.proof(folder)
    application.approve(folder, full.revision)
    output = folder / "output"

    def conflict(folder: Path, project: Project) -> Project:
        raise store.ProjectConflictError("Changed while copying")

    monkeypatch.setattr(store, "save_project", conflict)
    with pytest.raises(store.ProjectConflictError):
        application.export(folder, output)
    assert not list(output.iterdir())
    assert not store.open_project(folder).exports


def test_preview_preserves_approval_but_new_full_proof_clears_it(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", folder)
    full = application.proof(folder)
    application.approve(folder, full.revision)
    preview = application.proof(folder, quick=True)
    assert preview.render_key == full.render_key
    result = application.export(folder)
    assert Path(result.path) == folder / "Movies" / "Klipper" / "synthetic" / "c1.mp4"
    assert result.sha256 == full.sha256

    replacement = application.proof(folder)
    assert replacement.path != full.path
    assert replacement.render_key == full.render_key
    with pytest.raises(KlipperError) as error:
        application.export(folder)
    assert error.value.code == "approval_required"
    replacement.path.write_bytes(b"corrupt")
    with pytest.raises(KlipperError) as error:
        application.approve(folder, replacement.revision)
    assert error.value.code == "proof_corrupt"
