"""Encode and inspect fit or cropped clips with the system FFmpeg tools."""

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from unicodedata import normalize

from ..domain import Range
from ._probe import _positive_fraction, _probe_json, _rotation
from ._tools import MediaError, find_tool, run_tool

DEFAULT_SIZE = (1080, 1920)
DEFAULT_PRESET = "veryfast"
DEFAULT_CRF = 23
TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11


@dataclass(frozen=True, slots=True)
class RenderSpec:
    """Fit or fixed-crop recipe with zero-based track positions per media type.

    For the crop layout, ``display`` is the stream's square-pixel, oriented size
    and ``crop`` an even ``(x, y, width, height)`` pixel rectangle within it; the
    crop is scaled to fill the whole canvas. ``pad`` fills the fit canvas.
    """

    source: Path | str
    range: Range
    audio_index: int = 0
    layout: Literal["fit", "crop"] = "fit"
    size: tuple[int, int] = DEFAULT_SIZE
    preset: str = DEFAULT_PRESET
    crf: int = DEFAULT_CRF
    vf_extra: str | None = None
    video_index: int = 0
    target_lufs: float | None = None
    crop: tuple[int, int, int, int] | None = None
    pad: str = "#000000"
    display: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", Path(self.source).absolute())
        object.__setattr__(self, "range", Range.model_validate(self.range))
        if self.target_lufs is not None and not -70 <= self.target_lufs <= -5:
            raise MediaError("Loudness target must be between -70 and -5 LUFS.")
        if self.layout not in ("fit", "crop"):
            raise MediaError("Layout must be fit or crop.")
        if (self.layout == "crop") != (self.crop is not None) or (
            (self.crop is None) != (self.display is None)
        ):
            raise MediaError("A crop needs its display size, and only in crop layout.")
        if self.crop is not None:
            x, y, w, h = self.crop
            shown_w, shown_h = self.display
            numbers = (x, y, w, h, shown_w, shown_h)
            if (
                any(type(n) is not int or n < 0 or n % 2 for n in numbers)
                or w < 2
                or h < 2
                or x + w > shown_w
                or y + h > shown_h
            ):
                raise MediaError("The crop must be even pixels inside the frame.")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.pad):
            raise MediaError("Pad color must be #RRGGBB.")
        if len(self.size) != 2 or any(
            type(n) is not int or n < 2 or n % 2 for n in self.size
        ):
            raise MediaError("Width and height must be positive even integers.")
        if type(self.crf) is not int or not 1 <= self.crf <= 51:
            raise MediaError("H.264 High requires a CRF between 1 and 51.")

    @property
    def render_key(self) -> str:
        """Return the SHA-256 of the canonical recipe, excluding the output path."""
        payload = asdict(self)
        # Defaults added after 0.4.0 stay out of the key so old recipes keep it.
        if self.crop is None:
            del payload["crop"]
            del payload["display"]
        if self.pad.lower() == "#000000":
            del payload["pad"]
        if self.target_lufs is None:
            del payload["target_lufs"]
        else:
            payload["normalization"] = f"loudnorm-2pass-checked-v3:TP={TRUE_PEAK}"
        # macOS may hand the same path to another process in decomposed form.
        payload["source"] = normalize("NFC", str(self.source))
        if self.vf_extra is not None:
            payload["vf_extra"] = normalize("NFC", self.vf_extra)
        payload["range"] = self.range.model_dump()
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds // 1000}.{milliseconds % 1000:03}"


def _loudnorm(target: float, ceiling: float = TRUE_PEAK) -> str:
    return f"loudnorm=I={target}:TP={ceiling:.2f}:LRA={LOUDNESS_RANGE}"


def _measure(inputs: list[str], stream: int, chain: str, target: float) -> dict:
    """Run loudnorm's analysis after an audio chain and return its JSON report."""
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-hide_banner",
            "-nostats",
            "-xerror",
            *inputs,
            "-map",
            f"0:{stream}",
            "-af",
            f"{chain},{_loudnorm(target)}:print_format=json",
            "-f",
            "null",
            "-",
        ],
    )
    if result.returncode:
        raise MediaError(f"Could not measure clip loudness: {result.stderr.strip()}")
    try:
        report, _ = json.JSONDecoder().raw_decode(
            result.stderr[result.stderr.rindex("{") :]
        )
        return {
            key: float(report[key])
            for key in (
                "input_i",
                "input_tp",
                "input_lra",
                "input_thresh",
                "target_offset",
            )
        }
    except (ValueError, KeyError, TypeError) as exc:
        raise MediaError("FFmpeg returned no loudness measurement.") from exc


def _normalize(inputs: list[str], stream: int, trim: str, target: float) -> str:
    """Measure the trimmed samples, then apply loudnorm with those measurements.

    The second pass runs in linear mode when the gain keeps the true peak under
    the limit; otherwise FFmpeg falls back to its dynamic mode, whose limiter
    can land about 1 LU low on speech. The limiter runs at 192 kHz, and
    resampling to 48 kHz can raise the true peak. Check the 48 kHz output to
    correct the loudness offset and lower the limiter ceiling as needed.
    """
    measured = _measure(inputs, stream, trim, target)
    # Silence and very short intervals have no finite integrated loudness.
    if not all(map(math.isfinite, measured.values())):
        return trim

    def apply(offset: float, ceiling: float) -> str:
        return (
            f"{trim},{_loudnorm(target, ceiling)}"
            f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}"
            f":measured_thresh={measured['input_thresh']}"
            f":offset={offset:.2f}:linear=true,aresample=48000"
        )

    offset = measured["target_offset"]
    ceiling = TRUE_PEAK
    initial = apply(offset, ceiling)
    checked = _measure(inputs, stream, initial, target)
    peak = checked["input_tp"]
    error = target - checked["input_i"]
    if math.isfinite(error) and abs(error) > 0.2:
        offset += max(-3.0, min(3.0, error))
    if math.isfinite(peak) and peak > TRUE_PEAK:
        ceiling = max(-4.0, ceiling - (peak - TRUE_PEAK) - 0.1)

    corrected = apply(offset, ceiling)
    if corrected == initial:
        return initial

    # The offset can change the peak, and a lower ceiling can cost loudness.
    # Verify once and use gain on the measured 48 kHz signal for any final trim.
    verified = _measure(inputs, stream, corrected, target)
    headroom = TRUE_PEAK - verified["input_tp"]
    if not math.isfinite(headroom):
        return corrected
    error = target - verified["input_i"]
    gain = 0.0
    if math.isfinite(error) and abs(error) > 0.2:
        gain = max(-3.0, min(3.0, error))
    if gain > 0 and gain - headroom > 0.2:
        # Recover loudness by limiting peaks instead of capping gain across
        # the whole clip. Oversample and leave margin for the final resample.
        limit = 10 ** ((TRUE_PEAK - 0.2) / 20)
        return (
            f"{corrected},volume={gain:.2f}dB,aresample=192000"
            f",alimiter=limit={limit:.6f}:release=20:level=false:latency=true"
            ",aresample=48000"
        )
    gain = round(min(gain, headroom), 2)
    if gain:
        return f"{corrected},volume={gain:.2f}dB"
    return corrected


def _picture(spec: "RenderSpec") -> str:
    """Fit the picture on the padded canvas, or crop it to fill the canvas."""
    width, height = spec.size
    if spec.crop is not None:
        shown_w, shown_h = spec.display
        x, y, w, h = spec.crop
        # Crop square display pixels on the 4:2:0 grid, exactly as checked.
        return (
            f"scale={shown_w}:{shown_h},setsar=1,crop={w}:{h}:{x}:{y},"
            f"scale={width}:{height},setsar=1"
        )
    # Autorotation runs before these filters, so DAR includes oriented pixels and SAR.
    return (
        f"scale=w='max(2,trunc(min({width},{height}*dar)/2)*2)'"
        f":h='max(2,trunc(min({height},{width}/dar)/2)*2)',"
        f"setsar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:0x{spec.pad[1:]}"
    )


def encode_fit(
    spec: RenderSpec, video_stream: int, audio_stream: int, temporary: Path
) -> None:
    """Seek near the interval, then trim both streams on the source clock."""
    interval = spec.range
    start, end = _seconds(interval.start_ms), _seconds(interval.end_ms)
    fit = _picture(spec)
    if spec.vf_extra:
        fit = f"{fit},{spec.vf_extra}"
    inputs = [
        # Shift the container origin to zero while preserving stream PTS offsets.
        "-copyts",
        "-start_at_zero",
        "-protocol_whitelist",
        "file",
        "-ss",
        _seconds(max(0, interval.start_ms - 1000)),
        "-noaccurate_seek",
        "-i",
        str(spec.source),
    ]
    audio_filter = f"atrim=start={start}:end={end},asetpts=PTS-{start}/TB"
    if spec.target_lufs is not None:
        audio_filter = _normalize(inputs, audio_stream, audio_filter, spec.target_lufs)
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-y",
            *inputs,
            "-map",
            f"0:{video_stream}",
            "-map",
            f"0:{audio_stream}",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-filter_threads",
            "2",
            "-vf",
            f"trim=start={start}:end={end},setpts=PTS-{start}/TB,{fit}",
            "-af",
            audio_filter,
            "-t",
            _seconds(interval.end_ms - interval.start_ms),
            "-fps_mode:v",
            "passthrough",
            "-enc_time_base:v",
            "1:90000",
            "-c:v",
            "libx264",
            "-preset",
            spec.preset,
            "-crf",
            str(spec.crf),
            # Ultrafast disables the High profile transform by default.
            "-8x8dct",
            "1",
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
        raise MediaError(f"Could not cut '{spec.source}': {result.stderr.strip()}")


def verify_fit(path: Path, spec: RenderSpec) -> None:
    """Require the requested format and duration before publishing a clip."""
    data = _probe_json(find_tool("ffprobe"), path, ["-show_format", "-show_streams"])
    videos = [s for s in data["streams"] if s.get("codec_type") == "video"]
    audios = [s for s in data["streams"] if s.get("codec_type") == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise MediaError("The cut must contain one video stream and one audio stream.")
    video = videos[0]
    if (
        (video.get("width"), video.get("height")) != spec.size
        or video.get("sample_aspect_ratio") != "1:1"
        or _rotation(video) != 0
        or video.get("codec_name") != "h264"
        or video.get("profile") != "High"
        or video.get("pix_fmt") != "yuv420p"
        or audios[0].get("codec_name") != "aac"
    ):
        raise MediaError("The cut does not match the expected video or audio format.")
    duration_ms = spec.range.end_ms - spec.range.start_ms
    duration = _positive_fraction(data.get("format", {}).get("duration"))
    if duration is None or abs(duration * 1000 - duration_ms) > 100:
        raise MediaError("The cut differs from the requested duration by over 100 ms.")
