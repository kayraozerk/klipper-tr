"""Inspect local video metadata and check for usable audio."""

import json
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from ._tools import MediaError, find_tool, run_tool


class MediaFileNotFoundError(MediaError):
    """The requested local media file does not exist."""

    code = "file_missing"


class InvalidMediaError(MediaError):
    """The file could not be read as a video."""

    code = "invalid_video"


class MissingAudioError(MediaError):
    """The video has no audio stream."""

    code = "no_audio"


class SilentAudioError(MissingAudioError):
    """The video's audio streams contain no audible signal."""

    code = "silent_audio"


@dataclass(frozen=True, slots=True)
class AudioTrack:
    """Audio metadata with the absolute stream index used by FFmpeg."""

    index: int
    language: str | None
    title: str | None
    channels: int | None
    default: bool
    original: bool

    @classmethod
    def from_stream(cls, stream: dict[str, Any]) -> "AudioTrack":
        """Read optional container tags and disposition bits."""
        tags = {key.lower(): value for key, value in stream.get("tags", {}).items()}
        disposition = stream.get("disposition", {})
        return cls(
            index=stream["index"],
            language=tags.get("language"),
            title=tags.get("title") or tags.get("handler_name"),
            channels=stream.get("channels"),
            default=bool(disposition.get("default")),
            original=bool(disposition.get("original")),
        )

    @property
    def priority(self) -> tuple[bool, bool, bool]:
        """Prefer Turkish, then original and default dispositions."""
        return (
            (self.language or "").lower() in {"tur", "tr"},
            self.original,
            self.default,
        )


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """Container duration, coded size, signed display rotation, and stream indices."""

    duration_ms: int
    width: int
    height: int
    rotation: int
    video_stream_indices: tuple[int, ...]
    audio_tracks: tuple[AudioTrack, ...]
    fps: float
    variable_frame_rate: bool

    @property
    def audio_stream_indices(self) -> tuple[int, ...]:
        """Keep the container order for per-type FFmpeg mappings."""
        return tuple(track.index for track in self.audio_tracks)

    @property
    def audio_index(self) -> int | None:
        """Return the preferred stream index, keeping the first tie."""
        track = max(self.audio_tracks, key=lambda item: item.priority, default=None)
        return track.index if track else None

    def audio_summary(self, selected: int | None) -> str:
        """List zero-based track numbers and mark the selected stream."""
        entries = []
        for number, track in enumerate(self.audio_tracks):
            label = f"{number} ({track.language or 'dil bilinmiyor'}, {track.title or 'başlıksız'})"
            entries.append(label + (" [seçildi]" if track.index == selected else ""))
        return "Ses izleri: " + ", ".join(entries)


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
    if result.returncode:
        raise InvalidMediaError(
            f"Could not read video '{path}': {result.stderr.strip()}"
        )
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise InvalidMediaError(f"Could not read video metadata for '{path}'.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
        raise InvalidMediaError(f"Missing stream metadata for '{path}'.")
    return data


def _positive_fraction(value: str | None) -> Fraction | None:
    try:
        number = Fraction(value or "0")
    except (ValueError, ZeroDivisionError):
        return None
    return number if number > 0 else None


def _rotation(stream: dict[str, Any]) -> int:
    try:
        for side_data in stream.get("side_data_list", []):
            if "rotation" in side_data:
                return round(float(side_data["rotation"]))
        # Legacy tags use clockwise degrees, opposite to display matrices.
        return -round(float(stream.get("tags", {}).get("rotate", 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def check_audio(
    path: str | Path, info: MediaInfo | None = None, *, audio_index: int | None = None
) -> None:
    """Check for a non-silent stream, optionally reusing metadata from probe."""
    path = Path(path).absolute()
    if info is None:
        info = probe(path)
    if not info.audio_stream_indices:
        raise MissingAudioError(
            f"'{path}' has no audio stream. Choose a video with an audio track."
        )
    executable = find_tool("ffmpeg")
    indices = info.audio_stream_indices if audio_index is None else (audio_index,)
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
        f"'{path}' contains only silent audio on the checked tracks. Choose a video with audible audio."
    )


def probe(path: str | Path) -> MediaInfo:
    """Read metadata and estimate VFR from nominal and average frame rates."""
    path = Path(path).absolute()
    if not path.exists():
        raise MediaFileNotFoundError(
            f"Video file not found: '{path}'. Check the path and try again.",
            path=path,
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
    audio_tracks = tuple(
        AudioTrack.from_stream(stream)
        for stream in streams
        if stream.get("codec_type") == "audio"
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
        audio_tracks=audio_tracks,
        fps=float(rate),
        variable_frame_rate=rate_mismatch,
    )
