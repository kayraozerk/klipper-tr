"""Render source intervals as verified, ready-to-open clips."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from ..domain import Range
from ..media import MediaError, MissingAudioError, probe
from ..media._cut import encode_fit, verify_fit

__all__ = ["cut"]


def _publish(temporary: Path, destination: Path) -> Path:
    # Linking makes the verified file visible atomically and fails on collisions.
    candidate = destination
    index = 2
    while True:
        try:
            candidate.hardlink_to(temporary)
        except FileExistsError:
            candidate = destination.with_stem(f"{destination.stem}_{index}")
            index += 1
        else:
            return candidate


def cut(source: str | Path, interval: Range, output: str | Path) -> Path:
    """Render a vertical fit MP4 and return its collision-free path."""
    source, output = Path(source).absolute(), Path(output).absolute()
    interval = Range.model_validate(interval)
    info = probe(source)
    if interval.end_ms > info.duration_ms:
        raise MediaError(
            f"The end time exceeds the source duration ({info.duration_ms} ms)."
        )
    audio_index = info.audio_index
    if audio_index is None:
        raise MissingAudioError(f"'{source}' has no audio stream.")

    temporary = None
    try:
        with NamedTemporaryFile(
            dir=output.parent, prefix=".klipper-cut-", suffix=".mp4", delete=False
        ) as handle:
            temporary = Path(handle.name)
        encode_fit(source, info, audio_index, interval, temporary)
        verify_fit(temporary, interval.end_ms - interval.start_ms)
        return _publish(temporary, output)
    except OSError as exc:
        raise MediaError(f"Could not save cut to '{output}': {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
