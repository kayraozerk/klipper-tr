"""Inspect local video metadata and check for usable audio."""

import json
import re
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any

from ._tools import MediaError, find_tool, run_tool


class MediaFileNotFoundError(MediaError):
    """The requested local media file does not exist."""


class InvalidMediaError(MediaError):
    """The file could not be read as a video."""


class MissingAudioError(MediaError):
    """The video has no audio stream."""


class SilentAudioError(MissingAudioError):
    """The video's audio streams contain no audible signal."""


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """Container duration, coded size, signed display rotation, and stream indices."""

    duration_ms: int
    width: int
    height: int
    rotation: int
    video_stream_indices: tuple[int, ...]
    audio_stream_indices: tuple[int, ...]
    fps: float
    variable_frame_rate: bool


def _probe_json(executable: Path, path: Path, arguments: list[str]) -> dict[str, Any]:
    result = run_tool(
        executable,
        [
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-of",
            "json",
            *arguments,
            str(path),
        ],
    )
    if result.returncode or result.stderr.strip():
        raise InvalidMediaError(
            f"Could not read video '{path}': {result.stderr.strip()}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise InvalidMediaError(f"Could not read video metadata for '{path}'.") from exc


def _positive_fraction(value: str | None) -> Fraction | None:
    try:
        number = Fraction(value or "0")
    except (ValueError, ZeroDivisionError):
        return None
    return number if number > 0 else None


def _rotation(stream: dict[str, Any]) -> int:
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            return round(float(side_data["rotation"]))
    return round(float(stream.get("tags", {}).get("rotate", 0)))


def _variable_frame_rate(
    executable: Path, path: Path, stream_index: int, rate_mismatch: bool
) -> bool:
    data = _probe_json(
        executable,
        path,
        [
            "-select_streams",
            str(stream_index),
            "-show_packets",
            "-show_entries",
            "packet=pts",
        ],
    )
    timestamps = sorted(
        packet["pts"] for packet in data.get("packets", []) if "pts" in packet
    )
    if len(timestamps) < 3:
        return rate_mismatch
    intervals = [end - start for start, end in pairwise(timestamps)]
    # CFR timestamps rounded to the container time base can differ by one tick.
    return max(intervals) - min(intervals) > 1


def _check_audio(path: Path, indices: tuple[int, ...]) -> None:
    executable = find_tool("ffmpeg")
    for index in indices:
        result = run_tool(
            executable,
            [
                "-hide_banner",
                "-loglevel",
                "info",
                "-nostats",
                "-xerror",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path),
                "-map",
                f"0:{index}",
                "-af",
                "astats=measure_perchannel=none:measure_overall=Peak_level",
                "-f",
                "null",
                "-",
            ],
        )
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            raise InvalidMediaError(
                f"Could not decode audio stream {index} in '{path}': "
                f"{detail[-1] if detail else 'FFmpeg failed.'}"
            )
        peaks = re.findall(r"Peak level dB:\s*(\S+)", result.stderr)
        if any(float(peak) > float("-inf") for peak in peaks):
            return
    raise SilentAudioError(
        f"'{path}' contains only silent audio. Choose a video with audible audio."
    )


def probe(path: str | Path) -> MediaInfo:
    """Read local video metadata and require at least one non-silent audio stream."""
    path = Path(path).absolute()
    if not path.exists():
        raise MediaFileNotFoundError(
            f"Video file not found: '{path}'. Check the path and try again."
        )
    if not path.is_file():
        raise InvalidMediaError(f"'{path}' is not a regular video file.")

    executable = find_tool("ffprobe")
    data = _probe_json(executable, path, ["-show_format", "-show_streams"])
    streams = data.get("streams", [])
    videos = [
        stream
        for stream in streams
        if stream.get("codec_type") == "video"
        and not stream.get("disposition", {}).get("attached_pic")
    ]
    if not videos:
        raise InvalidMediaError(f"'{path}' has no video stream. Choose a video file.")
    audio_indices = tuple(
        stream["index"] for stream in streams if stream.get("codec_type") == "audio"
    )
    if not audio_indices:
        raise MissingAudioError(
            f"'{path}' has no audio stream. Choose a video with an audio track."
        )

    video = videos[0]
    nominal_rate = _positive_fraction(video.get("r_frame_rate"))
    average_rate = _positive_fraction(video.get("avg_frame_rate"))
    rate = average_rate or nominal_rate
    duration = _positive_fraction(
        data.get("format", {}).get("duration")
    ) or _positive_fraction(video.get("duration"))
    width, height = video.get("width", 0), video.get("height", 0)
    if duration is None or rate is None or width <= 0 or height <= 0:
        raise InvalidMediaError(
            f"'{path}' has incomplete video metadata (duration, size, or FPS)."
        )

    _check_audio(path, audio_indices)
    rate_mismatch = (
        average_rate is not None
        and nominal_rate is not None
        and average_rate != nominal_rate
    )
    return MediaInfo(
        duration_ms=round(duration * 1000),
        width=width,
        height=height,
        rotation=_rotation(video),
        video_stream_indices=tuple(stream["index"] for stream in videos),
        audio_stream_indices=audio_indices,
        fps=float(rate),
        variable_frame_rate=_variable_frame_rate(
            executable, path, video["index"], rate_mismatch
        ),
    )
