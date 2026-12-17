import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import pytest

from klipper.cli import main
from klipper.media._tools import ffmpeg_capabilities


def test_version_matches_distribution_metadata() -> None:
    result = subprocess.run(
        ["klipper", "--version"], capture_output=True, text=True, check=True
    )

    assert result.stdout == f"klipper {version('klipper-tr')}\n"
    assert result.stderr == ""


@pytest.fixture(
    params=[
        """Filters:
 T.. = Timeline support
 ... subtitles         V->V       Render text subtitles using libass.
 ... loudnorm          A->A       EBU R128 loudness normalization
 T.C drawtext          V->V       Draw text on top of video frames.
""",
        """Filters:
 T. = Timeline support
 .. subtitles         V->V       Render text subtitles using libass.
 .. loudnorm          A->A       EBU R128 loudness normalization
 TC drawtext          V->V       Draw text on top of video frames.
""",
    ],
    ids=["ffmpeg7", "ffmpeg8"],
)
def listings(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    """Feed recorded table formats through the production parser."""
    outputs = {
        "-filters": request.param,
        "-encoders": """Encoders:
 V..... = Video
 V....D libx264              libx264 H.264 / AVC
 A....D aac                  AAC (Advanced Audio Coding)
""",
    }

    def run_tool(
        executable: Path, arguments: list[str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(arguments, 0, outputs[arguments[-1]], "")

    monkeypatch.setattr("klipper.media._tools.run_tool", run_tool)
    return outputs


def test_capability_tables(listings: dict[str, str]) -> None:
    assert ffmpeg_capabilities(Path("ffmpeg"), "filters") == {
        "drawtext",
        "loudnorm",
        "subtitles",
    }
    assert ffmpeg_capabilities(Path("ffmpeg"), "encoders") == {"libx264", "aac"}


@pytest.mark.parametrize("has_subtitles", [True, False])
def test_doctor_lists_checks_and_exits_for_missing_libass(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    has_subtitles: bool,
    listings: dict[str, str],
) -> None:
    if not has_subtitles:
        listings["-filters"] = listings["-filters"].replace("subtitles", "ass")

    monkeypatch.setattr(sys, "argv", ["klipper", "doctor"])
    monkeypatch.setattr("klipper.media.doctor.find_tool", Path)
    monkeypatch.setattr(
        "klipper.media.doctor.tool_version", lambda name, executable: "7.0"
    )
    monkeypatch.setattr(
        "klipper.media.doctor.shutil.disk_usage",
        lambda path: SimpleNamespace(free=2 * 1024**3),
    )
    monkeypatch.setattr("klipper.media.doctor.platform.system", lambda: "Linux")

    assert main() == (0 if has_subtitles else 1)

    output = capsys.readouterr()
    assert not output.err
    rows = output.out.splitlines()
    assert rows[0].split() == ["Check", "Status", "Details", "Solution"]
    assert [row.split("  ", 1)[0] for row in rows[1:]] == [
        "ffmpeg",
        "ffprobe",
        "libx264",
        "aac",
        "libass/subtitles",
        "loudnorm",
        "Python",
        "Apple Silicon",
        "Free disk",
        "Deep analysis",
    ]
    assert "WARNING" in rows[8]
    # Deep analysis is optional: a warning that names the fallback.
    assert "WARNING" in rows[10] and "Fast selection is used instead." in rows[10]
    if not has_subtitles:
        assert "ERROR" in rows[5]
        assert "Install an FFmpeg build with libass/subtitles support" in rows[5]


def test_doctor_reports_missing_tools() -> None:
    result = subprocess.run(
        ["klipper", "doctor"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": ""},
        executable=str(Path(sys.executable).with_name("klipper")),
    )

    assert result.returncode == 1
    for name in ("ffmpeg", "ffprobe"):
        assert f"{name} was not found" in result.stdout
