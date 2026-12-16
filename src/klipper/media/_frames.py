"""Read single source frames for framing previews and lower-third detection."""

import math
import subprocess
from pathlib import Path

import numpy as np

from ..domain import Range
from ._tools import MediaError, find_tool, run_tool

LOWER_ZONE = 0.75  # Only the bottom quarter of the source is searched.
_EDGE_LEVEL = 24  # Grey-level step that counts as a high-contrast edge.
_EDGE_COVERAGE = 0.6  # Share of the width an edge must span.
_VOTE = 0.6  # Share of sampled frames that must show the same edge.


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds // 1000}.{milliseconds % 1000:03}"


def grab_gray(path: Path, at_ms: int, width: int = 320) -> np.ndarray:
    """Return one autorotated frame as an 8-bit grey image of the given width."""
    arguments = [
        str(find_tool("ffmpeg")),
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file",
        "-ss",
        _seconds(at_ms),
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-2,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    try:
        result = subprocess.run(
            arguments, stdin=subprocess.DEVNULL, capture_output=True, check=False
        )
    except OSError as exc:
        raise MediaError(f"Could not start ffmpeg: {exc}") from exc
    data = result.stdout
    if result.returncode or not data or len(data) % width:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise MediaError(f"Could not read a frame of '{path}': {message}")
    return np.frombuffer(data, dtype=np.uint8).reshape(-1, width)


def save_still(path: Path, at_ms: int, output: Path, width: int = 960) -> Path:
    """Write one autorotated frame as a PNG for the framing preview."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.stem}.tmp.png")
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-protocol_whitelist",
            "file",
            "-ss",
            _seconds(at_ms),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({width},iw)':-2",
            "-f",
            "image2",
            "-c:v",
            "png",
            str(temporary),
        ],
    )
    if result.returncode or not temporary.is_file():
        temporary.unlink(missing_ok=True)
        raise MediaError(f"Could not read a frame of '{path}': {result.stderr.strip()}")
    temporary.replace(output)
    return output


def _edge_rows(frame: np.ndarray) -> set[int]:
    """Rows in the bottom quarter where a horizontal edge spans most of the width."""
    image = frame.astype(np.int16)
    # Compare rows two apart so scaling blur does not hide a sharp band edge.
    step = np.abs(image[2:] - image[:-2]) > _EDGE_LEVEL
    coverage = step.mean(axis=1)
    first = max(1, math.floor(frame.shape[0] * LOWER_ZONE))
    return {
        row + 1
        for row in range(first - 1, len(coverage))
        if coverage[row] >= _EDGE_COVERAGE
    }


def lower_third(frames: list[np.ndarray]) -> float | None:
    """Find the top of a still, high-contrast horizontal band in the bottom quarter.

    Returns the top as a fraction of the frame height; the band is taken to
    reach the bottom of the frame. Uniform frames, such as flashes or fades,
    carry no evidence and do not vote.
    """
    informative = [frame for frame in frames if frame.std() >= 2]
    if not informative:
        return None
    height = informative[0].shape[0]
    votes: dict[int, int] = {}
    for frame in informative:
        rows = _edge_rows(frame)
        # Allow one row of jitter between samples.
        for row in {r + d for r in rows for d in (-1, 0, 1)}:
            votes[row] = votes.get(row, 0) + 1
    needed = math.ceil(_VOTE * len(informative))
    stable = [row for row, count in votes.items() if count >= needed]
    if not stable:
        return None
    # The vote widened each edge by one row on both sides.
    return (min(stable) + 1) / height


def detect_lower_third(path: Path, interval: Range, samples: int = 5) -> float | None:
    """Sample frames across an interval and look for a fixed lower-third band."""
    span = interval.end_ms - interval.start_ms
    times = [
        interval.start_ms + span * (index + 1) // (samples + 1)
        for index in range(samples)
    ]
    return lower_third([grab_gray(path, at) for at in times])
