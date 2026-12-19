"""Check the local media environment and report actionable results."""

import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from klipper.errors import DOCTOR_TEXT

from ._tools import MediaToolError, Tool, ffmpeg_capabilities, find_tool, tool_version

Status = Literal["ok", "warning", "error"]
MIN_FREE_BYTES = 1024**3
_LABELS = {
    "Free disk": "disk",
    "Deep analysis": "deep",
    "libass/subtitles": "subtitles",
}


@dataclass(frozen=True, slots=True)
class CheckResult:
    """The outcome and remedy for one environment check."""

    name: str
    status: Status
    detail: str
    solution: str = ""

    @property
    def id(self) -> str:
        """Keep the original name as the stable identifier."""
        return self.name

    @property
    def label(self) -> str:
        """Localize display names without changing their identifiers."""
        key = _LABELS.get(self.id)
        return DOCTOR_TEXT[key] if key else self.name

    def as_json(self) -> dict[str, str]:
        """Expose both identifiers along with the display label."""
        return dict(
            id=self.id,
            name=self.name,
            label=self.label,
            status=self.status,
            detail=self.detail,
            solution=self.solution,
        )


def _tool_check(name: Tool) -> tuple[CheckResult, Path | None]:
    try:
        executable = find_tool(name)
        version = tool_version(name, executable)
    except MediaToolError as exc:
        return CheckResult(name, "error", "Unavailable", str(exc)), None
    return CheckResult(name, "ok", f"{version} ({executable})"), executable


def _ffmpeg_features(executable: Path | None) -> list[CheckResult]:
    required = (
        ("libx264", "encoders", "libx264"),
        ("aac", "encoders", "aac"),
        ("libass/subtitles", "filters", "subtitles"),
        ("loudnorm", "filters", "loudnorm"),
    )
    install = (
        "Install an FFmpeg build with {name} support. On macOS, run brew install ffmpeg-full "
        "and add $(brew --prefix ffmpeg-full)/bin to PATH."
    )
    listings: dict[str, set[str]] = {}
    failures: dict[str, str] = {}
    for listing in ("encoders", "filters"):
        if executable is None:
            failures[listing] = "Install a working FFmpeg build and rerun doctor."
            continue
        try:
            listings[listing] = ffmpeg_capabilities(executable, listing)
        except MediaToolError as exc:
            failures[listing] = str(exc)

    checks = []
    for name, listing, feature in required:
        if listing in failures:
            checks.append(
                CheckResult(name, "error", "Could not check", failures[listing])
            )
        elif feature in listings[listing]:
            checks.append(CheckResult(name, "ok", "Available"))
        else:
            checks.append(
                CheckResult(name, "error", "Missing", install.format(name=name))
            )
    return checks


def _disk_check(path: Path) -> CheckResult:
    try:
        free = shutil.disk_usage(path).free
    except OSError as exc:
        return CheckResult(
            "Free disk", "error", str(exc), "Run doctor from an accessible directory."
        )
    detail = f"{free / MIN_FREE_BYTES:.2f} GiB available"
    if free < MIN_FREE_BYTES:
        return CheckResult(
            "Free disk", "error", detail, "Make at least 1 GiB available and retry."
        )
    return CheckResult("Free disk", "ok", detail)


def doctor(path: str | Path = ".") -> list[CheckResult]:
    """Check media requirements and the volume containing the given path."""
    ffmpeg, executable = _tool_check("ffmpeg")
    ffprobe, _ = _tool_check("ffprobe")
    system, machine = platform.system(), platform.machine()
    python_detail = platform.python_version()
    python_check = CheckResult("Python", "ok", python_detail)
    if sys.version_info[:2] != (3, 11):
        python_check = CheckResult(
            "Python", "error", python_detail, "Run Klipper with Python 3.11."
        )
    apple_silicon = CheckResult("Apple Silicon", "ok", f"{system} {machine}")
    if (system, machine) != ("Darwin", "arm64"):
        apple_silicon = CheckResult(
            "Apple Silicon",
            "warning",
            f"{system} {machine}",
            "Use native arm64 Python on an Apple Silicon Mac for MLX transcription.",
        )
    return [
        ffmpeg,
        ffprobe,
        *_ffmpeg_features(executable),
        python_check,
        apple_silicon,
        _disk_check(Path(path).absolute()),
    ]
