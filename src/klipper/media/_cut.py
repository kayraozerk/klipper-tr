"""Encode and inspect fit clips with the system FFmpeg tools."""

from pathlib import Path

from ..domain import Range
from ._probe import MediaInfo, _positive_fraction, _probe_json, _rotation
from ._tools import MediaError, find_tool, run_tool

_WIDTH = 1080
_HEIGHT = 1920


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds // 1000}.{milliseconds % 1000:03}"


def encode_fit(
    source: Path, info: MediaInfo, audio_index: int, interval: Range, temporary: Path
) -> None:
    """Seek near the interval, then trim both streams on the source clock."""
    start, end = _seconds(interval.start_ms), _seconds(interval.end_ms)
    # Autorotation runs before these filters, so DAR includes oriented pixels and SAR.
    fit = (
        f"scale=w='max(2,trunc(min({_WIDTH},{_HEIGHT}*dar)/2)*2)'"
        f":h='max(2,trunc(min({_HEIGHT},{_WIDTH}/dar)/2)*2)',"
        f"setsar=1,pad={_WIDTH}:{_HEIGHT}:(ow-iw)/2:(oh-ih)/2:black"
    )
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-y",
            # Shift the container origin to zero while preserving stream PTS offsets.
            "-copyts",
            "-start_at_zero",
            "-protocol_whitelist",
            "file",
            "-ss",
            _seconds(max(0, interval.start_ms - 1000)),
            "-noaccurate_seek",
            "-i",
            str(source),
            "-map",
            f"0:{info.video_stream_indices[0]}",
            "-map",
            f"0:{audio_index}",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-filter_threads",
            "2",
            "-vf",
            f"trim=start={start}:end={end},setpts=PTS-{start}/TB,{fit}",
            "-af",
            f"atrim=start={start}:end={end},asetpts=PTS-{start}/TB",
            "-t",
            _seconds(interval.end_ms - interval.start_ms),
            "-fps_mode:v",
            "passthrough",
            "-enc_time_base:v",
            "1:90000",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-profile:v",
            "high",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            # Keep the edit lists for delayed streams and AAC encoder priming.
            "-avoid_negative_ts",
            "disabled",
            "-use_editlist",
            "1",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(temporary),
        ],
    )
    if result.returncode:
        raise MediaError(f"Could not cut '{source}': {result.stderr.strip()}")


def verify_fit(path: Path, duration_ms: int) -> None:
    """Require the requested format and duration before publishing a clip."""
    data = _probe_json(find_tool("ffprobe"), path, ["-show_format", "-show_streams"])
    videos = [s for s in data["streams"] if s.get("codec_type") == "video"]
    audios = [s for s in data["streams"] if s.get("codec_type") == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise MediaError("The cut must contain one video stream and one audio stream.")
    video = videos[0]
    if (
        (video.get("width"), video.get("height")) != (_WIDTH, _HEIGHT)
        or video.get("sample_aspect_ratio") != "1:1"
        or _rotation(video) != 0
        or video.get("codec_name") != "h264"
        or video.get("profile") != "High"
        or video.get("pix_fmt") != "yuv420p"
        or audios[0].get("codec_name") != "aac"
    ):
        raise MediaError("The cut does not match the expected video or audio format.")
    duration = _positive_fraction(data.get("format", {}).get("duration"))
    if duration is None or abs(duration * 1000 - duration_ms) > 100:
        raise MediaError("The cut differs from the requested duration by over 100 ms.")
