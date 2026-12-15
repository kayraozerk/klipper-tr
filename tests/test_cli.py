import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest

from klipper.cli import main


def test_version_matches_distribution_metadata() -> None:
    result = subprocess.run(
        ["klipper", "--version"], capture_output=True, text=True, check=True
    )

    assert result.stdout == f"klipper {version('klipper-tr')}\n"
    assert result.stderr == ""


@pytest.mark.parametrize("has_subtitles", [True, False])
def test_doctor_lists_checks_and_exits_for_missing_libass(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    has_subtitles: bool,
) -> None:
    def capabilities(
        executable: Path, listing: Literal["encoders", "filters"]
    ) -> set[str]:
        if listing == "encoders":
            return {"libx264", "aac"}
        return {"subtitles", "loudnorm"} if has_subtitles else {"loudnorm"}

    monkeypatch.setattr(sys, "argv", ["klipper", "doctor"])
    monkeypatch.setattr("klipper.media.doctor.find_tool", Path)
    monkeypatch.setattr(
        "klipper.media.doctor.tool_version", lambda name, executable: "7.0"
    )
    monkeypatch.setattr("klipper.media.doctor.ffmpeg_capabilities", capabilities)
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
    ]
    assert "WARNING" in rows[8]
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
