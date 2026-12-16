"""Read single source frames for framing previews and lower-third detection."""

import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

from ..domain import Range
from ._probe import _positive_fraction, _probe_json, _rotation
from ._tools import MediaError, find_tool, run_tool

LOWER_ZONE = 0.75  # Only the bottom quarter of the source is searched.
_EDGE_LEVEL = 24  # Grey-level step that counts as a high-contrast edge.
_EDGE_COVERAGE = 0.6  # Share of the width an edge must span.
_VOTE = 0.6  # Share of sampled frames that must show the same edge.


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds // 1000}.{milliseconds % 1000:03}"


def even(value: float) -> int:
    """Round to the nearest even pixel count, at least 2 (4:2:0 chroma grid)."""
    return max(2, 2 * round(value / 2))


@dataclass(frozen=True, slots=True)
class Display:
    """A video stream's displayed size: square pixels, after autorotation.

    ``upright`` is False for rotations that are not a multiple of 90°, which
    FFmpeg does not autorotate; such sources can only be fitted.
    """

    width: int
    height: int
    upright: bool = True

    @property
    def square(self) -> str:
        """Return the filter that turns decoded frames into display pixels."""
        return f"scale={self.width}:{self.height},setsar=1"


def display(path: Path, video_index: int) -> Display:
    """Probe one video stream and return its square-pixel, oriented size."""
    data = _probe_json(find_tool("ffprobe"), Path(path), ["-show_streams"])
    stream = next(
        (s for s in data.get("streams", []) if s.get("index") == video_index), None
    )
    if stream is None or stream.get("codec_type") != "video":
        raise MediaError(f"'{path}' has no video stream {video_index}.")
    width, height = int(stream.get("width", 0)), int(stream.get("height", 0))
    if width <= 0 or height <= 0:
        raise MediaError(f"'{path}' has no frame size for stream {video_index}.")
    ratio = str(stream.get("sample_aspect_ratio") or "1:1").replace(":", "/")
    sar = _positive_fraction(ratio) or Fraction(1)  # "0:1" means unknown
    rotation = _rotation(stream)
    shown_w, shown_h = width * sar, height
    upright = rotation % 90 == 0
    if upright and rotation % 180:
        shown_w, shown_h = shown_h, shown_w
    return Display(even(shown_w), even(shown_h), upright)


def _frame_arguments(path: Path, at_ms: int, video_index: int) -> list[str]:
    return [
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file",
        "-ss",
        _seconds(at_ms),
        "-i",
        str(path),
        "-map",
        f"0:{video_index}",
        "-frames:v",
        "1",
    ]


def grab_gray(
    path: Path, at_ms: int, video_index: int, shown: Display, width: int = 320
) -> np.ndarray:
    """Return one frame of a stream in display proportions as 8-bit grey."""
    height = even(width * shown.height / shown.width)
    arguments = [
        str(find_tool("ffmpeg")),
        *_frame_arguments(path, at_ms, video_index),
        "-vf",
        f"{shown.square},scale={width}:{height},format=gray",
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
    if result.returncode or len(data) != width * height:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise MediaError(f"Could not read a frame of '{path}': {message}")
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width)


def save_still(
    path: Path,
    at_ms: int,
    output: Path,
    video_index: int,
    shown: Display,
    width: int = 960,
) -> Path:
    """Write one frame of a stream in display proportions as a PNG."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.stem}.tmp.png")
    width = min(width, shown.width)
    height = even(width * shown.height / shown.width)
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-y",
            *_frame_arguments(path, at_ms, video_index),
            "-vf",
            f"{shown.square},scale={width}:{height}",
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


def detect_lower_third(
    path: Path, interval: Range, video_index: int, shown: Display, samples: int = 5
) -> float | None:
    """Sample frames of a stream across an interval and look for a lower third."""
    span = interval.end_ms - interval.start_ms
    times = [
        interval.start_ms + span * (index + 1) // (samples + 1)
        for index in range(samples)
    ]
    return lower_third([grab_gray(path, at, video_index, shown) for at in times])
