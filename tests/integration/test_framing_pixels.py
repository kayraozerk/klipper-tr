"""Crop rounding, non-square pixels, stream mapping and saved-crop checks."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from klipper import render
from klipper.application import framing
from klipper.application.layout import project_folder
from klipper.captions import load_style
from klipper.domain import Edit, NormalizedRect, Range
from klipper.media._frames import Display, display, grab_gray
from klipper.render import RenderSpec


def _video(ffmpeg: Path, path: Path, source: str, *extra: str) -> Path:
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            source,
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            *extra,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv444p",  # odd sizes (321x181) are invalid in 4:2:0 on some FFmpeg builds,
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


def _crop(source: Path, shown: Display, pixels: tuple, out: Path) -> np.ndarray:
    spec = RenderSpec(
        source,
        Range(start_ms=500, end_ms=2500),
        size=(180, 320),
        preset="ultrafast",
        layout="crop",
        crop=pixels,
        display=(shown.width, shown.height),
    )
    clip = render.render(spec, out)
    return grab_gray(clip, 1000, 0, display(clip, 0), width=180)


def test_rounded_crop_keeps_the_last_protected_column(
    ffmpeg: Path, tmp_path: Path
) -> None:
    """The checked rectangle is the one FFmpeg cuts: column 209 stays in."""
    source = _video(
        ffmpeg,
        tmp_path / "column.mp4",
        "color=c=black:s=320x180:r=10:d=3",
        "-vf",
        "drawbox=x=209:y=0:w=1:h=ih:color=white:t=fill",
    )
    shown = display(source, 0)
    assert (shown.width, shown.height) == (320, 180)
    crop = framing.default_crop(320, 180)
    pixels = framing.snap(crop, 320, 180)
    assert pixels == (108, 0, 102, 180)
    rect = framing.snapped(crop, 320, 180)
    column = NormalizedRect(x=209 / 320, y=0.2, width=1 / 320, height=0.5)
    assert framing.contains(rect, column)
    outside = NormalizedRect(x=210 / 320, y=0.2, width=1 / 320, height=0.5)
    assert not framing.contains(rect, outside)
    frame = _crop(source, shown, pixels, tmp_path / "clip.mp4")
    # Column 209 is the crop's last column: it lands on the right edge.
    assert frame[:, -1].mean() > 200 and frame[:, :150].mean() < 40


@pytest.mark.parametrize(
    ("size", "sar", "expected"),
    [("720x576", "2/1", (1440, 576)), ("321x181", "1/1", (320, 180))],
)
def test_crop_fills_the_canvas(
    ffmpeg: Path, tmp_path: Path, size: str, sar: str, expected: tuple
) -> None:
    """Non-square or odd sources are cropped in display pixels, without padding."""
    source = _video(
        ffmpeg,
        tmp_path / "sar.mp4",
        f"color=c=0xc0c0c0:s={size}:r=10:d=3,setsar={sar}",
    )
    shown = display(source, 0)
    assert (shown.width, shown.height) == expected
    rect = framing.default_crop(shown.width, shown.height)
    framing.check_crop(rect, shown.width, shown.height)
    pixels = framing.snap(rect, shown.width, shown.height)
    frame = _crop(source, shown, pixels, tmp_path / "clip.mp4")
    assert frame.shape == (320, 180)
    # Every border row and column shows the grey picture, no black padding.
    for edge in (frame[0], frame[-1], frame[:, 0], frame[:, -1]):
        assert edge.min() > 100


def test_still_and_detector_map_the_project_stream(
    ffmpeg: Path, tmp_path: Path
) -> None:
    path = tmp_path / "two.mkv"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=640x480:r=10:d=2",
            "-map",
            "0",
            "-map",
            "1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(path),
        ],
        check=True,
    )
    first, second = display(path, 0), display(path, 1)
    assert (first.width, first.height) == (320, 180)
    assert (second.width, second.height) == (640, 480)
    assert grab_gray(path, 500, 0, first).mean() < 40
    assert grab_gray(path, 500, 1, second).mean() > 200


def test_output_folder_prefers_klipper_project(tmp_path: Path) -> None:
    (tmp_path / "project.json").write_text("{}")
    inner = tmp_path / ".klipper"
    inner.mkdir()
    assert project_folder(tmp_path) == tmp_path  # no inner project yet
    (inner / "project.json").write_text("{}")
    assert project_folder(tmp_path) == inner
    assert project_folder(inner) == inner


def _edit(crop: NormalizedRect) -> Edit:
    return Edit(
        candidate_id="c1",
        range=Range(start_ms=0, end_ms=1000),
        layout="crop",
        crop_rect=crop,
        protected_regions=[],
        style_id="reels",
        cues=[],
    )


class _Project:
    """Only what resolve reads when geometry and detection are stubbed."""

    class source:  # noqa: N801
        video_index = 0


@pytest.mark.parametrize(
    ("shown", "crop", "warning"),
    [
        (Display(1920, 1080), NormalizedRect(x=0, y=0, width=0.5, height=1), "9:16"),
        (
            Display(320, 180, upright=False),
            NormalizedRect(x=0.3, y=0, width=0.3164, height=1),
            "90°",
        ),
    ],
)
def test_invalid_saved_crop_falls_back_to_fit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    shown: Display,
    crop: NormalizedRect,
    warning: str,
) -> None:
    monkeypatch.setattr(framing, "geometry", lambda folder, project: shown)
    result = framing.resolve(
        tmp_path, _Project(), _edit(crop), load_style("reels"), detect=False
    )
    assert result.requested == "crop" and result.layout == "fit"
    assert result.pixels is None
    assert any(warning in item for item in result.warnings())
