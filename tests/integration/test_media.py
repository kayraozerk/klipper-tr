import subprocess
from pathlib import Path
from typing import Literal

import pytest

from klipper.media import (
    AudioTrack,
    InvalidMediaError,
    MediaInfo,
    MissingAudioError,
    SilentAudioError,
    check_audio,
    probe,
)
from klipper.media.synthetic import make_sample


def test_probe_sample(sample_video: Path) -> None:
    check_audio(sample_video)
    assert probe(sample_video) == MediaInfo(
        duration_ms=12000,
        width=1920,
        height=1080,
        rotation=0,
        video_stream_indices=(0,),
        audio_tracks=(AudioTrack(1, "und", "SoundHandler", 1, True, False),),
        fps=12,
        variable_frame_rate=False,
    )


def test_sample_without_drawtext(
    ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("klipper.media.synthetic.ffmpeg_capabilities", lambda *_: set())

    info = probe(make_sample(tmp_path / "testsrc2.mp4"))

    assert (info.width, info.height, info.duration_ms) == (1920, 1080, 12000)


def test_probe_rotated_variable_rate_sample(
    ffmpeg: Path, sample_video: Path, tmp_path: Path
) -> None:
    variable = tmp_path / "variable.mp4"
    rotated = tmp_path / "rotated.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(sample_video),
            "-vf",
            "scale=320:180,select='not(eq(mod(n,4),2))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "copy",
            str(variable),
        ],
        check=True,
        shell=False,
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
            "-c",
            "copy",
            str(rotated),
        ],
        check=True,
        shell=False,
    )

    info = probe(rotated)
    assert (info.width, info.height, info.rotation) == (320, 180, 90)
    assert info.variable_frame_rate
    assert info.fps == pytest.approx(9)


@pytest.mark.parametrize(
    ("audio", "error", "message"),
    [
        ("silent", SilentAudioError, "silent audio"),
        ("missing", MissingAudioError, "no audio stream"),
    ],
)
def test_check_audio_rejects_unusable_audio(
    ffmpeg: Path,
    tmp_path: Path,
    audio: Literal["silent", "missing"],
    error: type[MissingAudioError],
    message: str,
) -> None:
    sample = make_sample(tmp_path / f"{audio}.mp4", audio=audio)

    info = probe(sample)
    assert info.audio_index == (None if audio == "missing" else 1)
    with pytest.raises(error, match=message):
        check_audio(sample, info)


def test_probe_reports_corrupt_file(ffmpeg: Path, tmp_path: Path) -> None:
    corrupt = tmp_path / "broken.mp4"
    corrupt.write_bytes(b"Definitely not a video")

    with pytest.raises(InvalidMediaError, match="Could not read video.*broken.mp4"):
        probe(corrupt)


def test_sample_flash_and_beep_timing(ffmpeg: Path, sample_video: Path) -> None:
    """Compare full-frame brightness and audio peaks in 1/12 second windows."""
    from array import array

    command = [str(ffmpeg), "-v", "error", "-i", str(sample_video)]
    brightness = subprocess.check_output(
        [*command, "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-"], shell=False
    )
    pcm = array(
        "h",
        subprocess.check_output(
            [*command, "-ar", "48000", "-ac", "1", "-f", "s16le", "-"], shell=False
        ),
    )
    for second in (2, 6, 10):
        frame = second * 12
        assert brightness[frame - 1] < 220 < brightness[frame]
        start = second * 48000
        assert max(map(abs, pcm[start - 4000 : start])) < 1000
        assert max(map(abs, pcm[start : start + 4000])) > 2000
