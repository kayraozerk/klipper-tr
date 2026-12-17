"""Render source intervals as verified, ready-to-open clips."""

import errno
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..domain import Range
from ..media import MediaError, MissingAudioError, probe
from ..media._cut import (
    DEFAULT_CRF,
    DEFAULT_PRESET,
    DEFAULT_SIZE,
    RenderSpec,
    encode_fit,
    verify_fit,
)

__all__ = ["RenderSpec", "cut", "render"]

_LINK_UNSUPPORTED = {errno.EXDEV, errno.ENOTSUP, errno.EPERM, 45}


def _publish_once(temporary: Path, candidate: Path) -> None:
    """Reserve the name exclusively on volumes without hard links."""
    try:
        candidate.hardlink_to(temporary)
        return
    except OSError as exc:
        if exc.errno not in _LINK_UNSUPPORTED:
            raise

    fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.close(fd)
        os.replace(temporary, candidate)
    except BaseException:
        candidate.unlink(missing_ok=True)
        raise


def _publish(temporary: Path, destination: Path) -> Path:
    # Linking makes the verified file visible atomically and fails on collisions.
    candidate = destination
    index = 2
    while True:
        try:
            _publish_once(temporary, candidate)
        except FileExistsError:
            candidate = destination.with_stem(f"{destination.stem}_{index}")
            index += 1
        else:
            return candidate


def cut(
    source: str | Path,
    interval: Range,
    output: str | Path,
    *,
    audio_index: int = 0,
    video_index: int = 0,
    size: tuple[int, int] = DEFAULT_SIZE,
    preset: str = DEFAULT_PRESET,
    crf: int = DEFAULT_CRF,
    vf_extra: str | None = None,
) -> Path:
    """Cut by zero-based audio and video track number on the container clock."""
    spec = RenderSpec(
        source=source,
        range=interval,
        audio_index=audio_index,
        video_index=video_index,
        size=size,
        preset=preset,
        crf=crf,
        vf_extra=vf_extra,
    )
    return render(spec, output)


def _stream(indices: tuple[int, ...], index: int, kind: str) -> int:
    if type(index) is not int or not 0 <= index < len(indices):
        raise MediaError(
            f"Invalid {kind} track {index}. Choose 0 through {len(indices) - 1}.",
            code="invalid_track",
            track=index,
        )
    return indices[index]


def render(spec: RenderSpec, output: str | Path) -> Path:
    """Encode a recipe and return the verified, collision-free output path."""
    output = Path(output).absolute()
    info = probe(spec.source)
    if spec.range.end_ms > info.duration_ms:
        raise MediaError(
            f"The end time exceeds the source duration ({info.duration_ms} ms).",
            code="end_beyond_source",
            seconds=f"{info.duration_ms / 1000:g}",
        )
    if not info.audio_stream_indices:
        raise MissingAudioError(f"'{spec.source}' has no audio stream.")
    video = _stream(info.video_stream_indices, spec.video_index, "video")
    audio = _stream(info.audio_stream_indices, spec.audio_index, "audio")

    temporary = None
    try:
        with NamedTemporaryFile(
            dir=output.parent, prefix=".klipper-cut-", suffix=".mp4", delete=False
        ) as handle:
            temporary = Path(handle.name)
        encode_fit(spec, video, audio, temporary)
        verify_fit(temporary, spec)
        temporary.chmod(0o644)
        return _publish(temporary, output)
    except OSError as exc:
        raise MediaError(
            f"Could not save cut to '{output}': {exc}", code="save_failed", path=output
        ) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
