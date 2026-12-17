"""A 180 s dense-speech clip renders like a 60 s one (D report, package 15).

Opt-in (``-m render``): two 1080×1920 renders take tens of seconds.
"""

import hashlib
import re
import shutil
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest

from klipper import application, store
from klipper.application import editing
from klipper.domain import (
    Candidate,
    Edit,
    Permission,
    Project,
    Range,
    Sentence,
    Source,
    Transcript,
    Word,
)
from klipper.media import probe

pytestmark = [
    pytest.mark.render,
    pytest.mark.skipif(
        not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
        reason="FFmpeg required",
    ),
]

WORDS = (
    "Bugün size gelecek kaygısının aslında nereden geldiğini ve onunla nasıl "
    "baş edebileceğimizi anlatmak istiyorum çünkü bence en önemli mesele budur"
).split()
SECONDS = 200
WORD_MS = 350  # about 2.9 words per second: dense, fast speech


def _transcript(project: Project) -> Transcript:
    words, sentences = [], []
    start = 0
    for number in range(SECONDS * 1000 // WORD_MS - 2):
        text = WORDS[number % len(WORDS)]
        if number % 9 == 8:
            text += "."
        words.append(
            Word(
                id=f"w{number}",
                range=Range(start_ms=start, end_ms=start + WORD_MS - 30),
                text=text,
            )
        )
        start += WORD_MS
    group: list[Word] = []
    for word in words:
        group.append(word)
        if word.text.endswith(".") or word is words[-1]:
            sentences.append(
                Sentence(
                    id=f"s{len(sentences)}",
                    range=Range(
                        start_ms=group[0].range.start_ms, end_ms=group[-1].range.end_ms
                    ),
                    text=" ".join(w.text for w in group),
                    word_ids=[w.id for w in group],
                    complete=True,
                    flags=[],
                )
            )
            group = []
    return Transcript(
        schema_version=1,
        project_id=project.project_id,
        source_sha256=project.source_sha256,
        model_id="synthetic-model",
        model_sha256="b" * 64,
        engine_version="0.0.0",
        language="tr",
        cache_key="dense-speech",
        words=words,
        sentences=sentences,
    )


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    video = tmp_path / "dense.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=0x335577:s=640x360:r=25:d={SECONDS}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=330:duration={SECONDS}",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
    )
    info = probe(video)
    project = store.save_project(
        tmp_path,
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
    transcript = _transcript(project)
    store.save_transcript(tmp_path, transcript)
    project.cache_key = transcript.cache_key
    store.save_project(tmp_path, project)
    return tmp_path


def _clip(folder: Path, clip: Range) -> float:
    """Select ``clip`` and return the full proof's render time in seconds."""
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
    store.save_project(folder, project)
    started = time.perf_counter()
    application.proof(folder)
    return time.perf_counter() - started


def _srt(path: Path) -> list[tuple[int, int, list[str]]]:
    def ms(stamp: str) -> int:
        h, m, rest = stamp.split(":")
        s, milli = rest.split(",")
        return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(milli)

    cues = []
    for block in path.read_text("utf-8").strip().split("\n\n"):
        lines = block.splitlines()
        start, end = re.findall(r"\d\d:\d\d:\d\d,\d\d\d", lines[1])
        cues.append((ms(start), ms(end), lines[2:]))
    return cues


def test_dense_180_second_clip(folder: Path) -> None:
    short = _clip(folder, Range(start_ms=10_000, end_ms=70_000))
    long = _clip(folder, Range(start_ms=10_000, end_ms=190_000))
    state = editing.state(folder)
    assert state.cues and not any(cue.overflow for cue in state.cues)
    project = store.open_project(folder)
    application.approve(folder, project.revision)
    exported = Path(application.export(folder, folder / "out").path)
    info = probe(exported)
    assert (info.width, info.height) == (1080, 1920)
    assert abs(info.duration_ms - 180_000) <= 150
    cues = _srt(exported.with_suffix(".srt"))
    assert cues
    assert all(len(text) <= 2 for _, _, text in cues)
    assert all(
        a_end <= b_start for (_, a_end, _), (b_start, _, _) in zip(cues, cues[1:])
    )
    print(f"render 60 s: {short:.1f} s, 180 s: {long:.1f} s, ratio {long / short:.2f}")
    assert long <= 3.5 * short, (long, short)
