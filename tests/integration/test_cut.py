import hashlib
import json
import re
import shutil
import subprocess
from array import array
from pathlib import Path

import pytest

from klipper.domain import Range
from klipper.media import InvalidMediaError, MediaError, probe
from klipper.render import cut


def _flash_times(ffmpeg: Path, path: Path) -> list[float]:
    measurements = subprocess.check_output(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-copyts",
            "-i",
            str(path),
            "-an",
            "-vf",
            "scale=1:1:flags=area,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
            "-f",
            "null",
            "-",
        ],
        text=True,
    )
    frames = [
        (float(timestamp), float(luma))
        for timestamp, luma in re.findall(
            r"pts_time:(\S+)\s+lavfi\.signalstats\.YAVG=(\S+)", measurements
        )
    ]
    brightness = [luma for _, luma in frames]
    assert max(brightness) - min(brightness) > 15
    threshold = (max(brightness) + min(brightness)) / 2
    times = []
    was_bright = False
    for timestamp, luma in frames:
        is_bright = luma > threshold
        if is_bright and not was_bright:
            times.append(timestamp)
        was_bright = is_bright
    return times


def _beep_times(ffmpeg: Path, path: Path) -> list[float]:
    sample_rate = 48000
    window_size = sample_rate // 200
    samples = array(
        "h",
        subprocess.check_output(
            [
                str(ffmpeg),
                "-v",
                "error",
                "-copyts",
                "-i",
                str(path),
                "-vn",
                "-af",
                f"aresample={sample_rate}:async=1:first_pts=0",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ]
        ),
    )
    times = []
    was_loud = False
    for start in range(0, len(samples) - window_size, window_size):
        energy = sum(sample**2 for sample in samples[start : start + window_size])
        is_loud = energy > window_size * 1500**2
        if is_loud and not was_loud:
            times.append(start / sample_rate)
        was_loud = is_loud
    return times


def _assert_sync(
    ffmpeg: Path, path: Path, expected: list[float], *, audio_delay: float = 0
) -> None:
    flashes = _flash_times(ffmpeg, path)
    beeps = _beep_times(ffmpeg, path)
    assert flashes == pytest.approx(expected, abs=0.025)
    assert beeps == pytest.approx([time + audio_delay for time in expected], abs=0.025)
    for frame_time, audio_time in zip(flashes, beeps, strict=True):
        assert abs(audio_time - frame_time - audio_delay) <= 0.080


def test_cut_cli_fit_and_sync(ffmpeg: Path, sample_video: Path, tmp_path: Path) -> None:
    source = shutil.copyfile(sample_video, tmp_path / "source.mp4")
    original_hash = hashlib.sha256(source.read_bytes()).digest()
    result = subprocess.run(
        [
            "klipper",
            "cut",
            str(source),
            "--start",
            "1.735",
            "--end",
            "10.25",
            "-o",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    output = tmp_path / "source_2.mp4"
    assert result.stdout.strip() == str(output)
    assert hashlib.sha256(source.read_bytes()).digest() == original_hash
    assert not list(tmp_path.glob(".klipper-cut-*"))

    metadata = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)]
        )
    )["streams"]
    video, audio = metadata
    assert (video["width"], video["height"], video["sample_aspect_ratio"]) == (
        1080,
        1920,
        "1:1",
    )
    assert (video["codec_name"], video["profile"], video["pix_fmt"]) == (
        "h264",
        "High",
        "yuv420p",
    )
    assert audio["codec_name"] == "aac"
    assert abs(probe(output).duration_ms - 8515) <= 100
    contents = output.read_bytes()
    assert 0 < contents.find(b"moov") < contents.find(b"mdat")
    _assert_sync(ffmpeg, output, [0.265, 4.265, 8.265])


def test_cut_rotated_anamorphic_vfr(
    ffmpeg: Path, sample_video: Path, tmp_path: Path
) -> None:
    variable = tmp_path / "variable.mp4"
    source = tmp_path / "rotated.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(sample_video),
            "-vf",
            "scale=320:180,setsar=2,select='not(eq(mod(n,4),2))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "5",
            "-c:a",
            "copy",
            str(variable),
        ],
        check=True,
    )
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-display_rotation:v:0",
            "90",
            "-i",
            str(variable),
            "-itsoffset",
            "0.135",
            "-i",
            str(variable),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-output_ts_offset",
            "5",
            "-c",
            "copy",
            str(source),
        ],
        check=True,
    )
    assert probe(source).rotation == 90
    assert probe(source).variable_frame_rate

    output = cut(source, Range(start_ms=1760, end_ms=10400), tmp_path / "fit.mp4")
    info = probe(output)
    assert (info.width, info.height, info.rotation) == (1080, 1920, 0)
    assert info.variable_frame_rate
    assert abs(info.duration_ms - 8640) <= 100
    _assert_sync(ffmpeg, output, [0.24, 4.24, 8.24], audio_delay=0.135)

    # The rotated display aspect ratio is 9:32, so a white flash occupies
    # the central 540 pixels for the full height, with black bars on both sides.
    pixels = subprocess.check_output(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-ss",
            "0.255",
            "-i",
            str(output),
            "-frames:v",
            "1",
            "-vf",
            "scale=8:8:flags=neighbor,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(pixels) == 64
    for start in range(0, 64, 8):
        row = pixels[start : start + 8]
        assert max(row[:2] + row[6:]) < 16
        assert min(row[2:6]) > 230


def test_cut_removes_invalid_temporary_file(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("klipper.render.encode_fit", lambda *_: None)
    with pytest.raises(InvalidMediaError):
        cut(sample_video, Range(start_ms=0, end_ms=1000), tmp_path / "fit.mp4")
    assert not list(tmp_path.iterdir())


def test_preview_and_cli_track_selection(
    ffmpeg: Path, sample_video: Path, tmp_path: Path
) -> None:
    # Interleave streams so track ordinals differ from global stream indices.
    source = tmp_path / "tracks.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(sample_video),
            "-f",
            "lavfi",
            "-i",
            "color=white:s=160x90:r=12",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono",
            "-map",
            "0:v",
            "-map",
            "2:a",
            "-map",
            "1:v",
            "-map",
            "0:a",
            "-c:v:0",
            "copy",
            "-c:v:1",
            "libx264",
            "-c:a:0",
            "aac",
            "-c:a:1",
            "copy",
            "-t",
            "3",
            str(source),
        ],
        check=True,
    )
    output = tmp_path / "cli.mp4"
    subprocess.run(
        [
            "klipper",
            "cut",
            str(source),
            "--audio-track",
            "1",
            "--start",
            "1.5",
            "--end",
            "2.5",
            "-o",
            str(output),
        ],
        check=True,
    )
    _assert_sync(ffmpeg, output, [0.5])
    assert output.stat().st_mode & 0o777 == 0o644

    interval = Range(start_ms=1500, end_ms=2500)
    preview = cut(
        source,
        interval,
        tmp_path / "preview.mp4",
        video_index=1,
        size=(540, 960),
        preset="ultrafast",
        crf=28,
        vf_extra="drawbox=x=0:y=0:w=iw:h=100:color=white:t=fill",
    )
    info = probe(preview)
    assert (info.width, info.height) == (540, 960)
    assert not _beep_times(ffmpeg, preview)
    pixels = subprocess.check_output(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(preview),
            "-frames:v",
            "1",
            "-vf",
            "scale=2:10:flags=neighbor,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert pixels[0] > 230  # Extra filter on the upper black bar.
    assert pixels[4] < 16
    assert pixels[10] > 230  # Solid white second video track.
    for options in ({"audio_index": -1}, {"video_index": 2}):
        with pytest.raises(MediaError, match="track"):
            cut(source, interval, output, **options)
