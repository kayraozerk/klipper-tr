"""Prepare a full-resolution recipe shared by both proof sizes."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from klipper import captions, store
from klipper.captions.layout import Layout, Token
from klipper.captions.track import _overlaps_protected_region
from klipper.domain import Edit, Project, Transcript
from klipper.media import probe
from klipper.render import RenderSpec
from klipper.selection import validate_clip_duration

from . import framing as framing_


def digest(path: Path) -> str:
    """Hash a file without buffering the entire recording."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _filter_path(path: Path) -> str:
    """Escape the option value, then the surrounding FFmpeg filter graph."""
    value = str(path.absolute())
    for special in ("\\':", "\\'[],;"):
        value = "".join(("\\" if c in special else "") + c for c in value)
    return value


def _track(
    edit: Edit,
    transcript: Transcript,
    fps: float,
    framing: "framing_.Framing | None" = None,
) -> captions.CaptionTrack:
    """Build the caption track at the anchor and canvas regions of a framing."""
    style = captions.load_style(edit.style_id)
    regions: tuple = ()
    if framing is not None:
        style = framing.styled(style)
        regions = framing.regions
    if not edit.cues:
        return captions.build_cues(
            transcript.words,
            edit.range,
            style,
            fps=fps,
            protected_regions=regions,
        )

    # Manual lines and times take precedence. Never invent word timings for corrections.
    colors = style.renk.model_copy(update={"vurgu": None})
    style = style.model_copy(update={"renk": colors})
    cues = []
    for cue in edit.cues:
        lines = tuple((Token(line, cue.range, False),) for line in cue.text.split("\n"))
        cues.append(
            captions.CaptionCue(
                cue.range,
                lines,
                style.font.boyut,
                len(cue.text) * 1000 / (cue.range.end_ms - cue.range.start_ms),
                ("protected_region",)
                if _overlaps_protected_region(
                    Layout(lines, style.font.boyut), style, regions
                )
                else (),
            )
        )
    return captions.CaptionTrack(edit.range, style, tuple(cues))


@dataclass(frozen=True)
class Recipe:
    """Full encode settings and their corresponding subtitle track."""

    spec: RenderSpec
    track: captions.CaptionTrack
    transcript: Transcript
    render_key: str
    framing: "framing_.Framing"


def prepare(folder: Path, project: Project, *, verify_source: bool = True) -> Recipe:
    """Resolve absolute project stream indices to render's per-type positions."""
    edit = project.edit
    if edit is None:
        raise ValueError("An edit is required for proof rendering.")
    validate_clip_duration(edit.range)
    transcript = store.load_transcript(folder)
    if transcript is None:
        raise ValueError("Transcribe the project before rendering.")
    project.validate_transcript(transcript)
    source = project.source
    path = folder / source.path
    if source.audio_index is None:
        raise ValueError("Select an audio stream first.")
    info = probe(path)
    # Skipping the hash only serves a cheap key comparison, never a render.
    if verify_source and digest(path) != project.source_sha256:
        raise ValueError("Source SHA-256 mismatch.")
    style = captions.load_style(edit.style_id)
    framing = framing_.resolve(folder, project, edit, style)
    track = _track(edit, transcript, info.fps, framing)
    if not any(cue.text.strip() for cue in track.cues):
        raise ValueError("No captions in the selected range.")
    ass = captions.render_ass(track)
    ass_hash = hashlib.sha256(ass.encode()).hexdigest()
    subtitle = folder / "cache" / "proofs" / f"{ass_hash}.ass"
    subtitle.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_text(subtitle, ass)
    spec = RenderSpec(
        source=path,
        range=edit.range,
        audio_index=info.audio_stream_indices.index(source.audio_index),
        video_index=info.video_stream_indices.index(source.video_index),
        vf_extra=f"ass=filename={_filter_path(subtitle)}:fontsdir={_filter_path(track.style.fontsdir)}",
        target_lufs=track.style.ses.lufs,
        layout=framing.layout,
        crop=framing.pixels,
        display=None if framing.pixels is None else framing.source_size,
        pad=track.style.renk.dolgu,
    )
    identity = spec.render_key + project.source_sha256 + digest(track.style.font.path)
    return Recipe(
        spec,
        track,
        transcript,
        hashlib.sha256(identity.encode()).hexdigest(),
        framing,
    )
