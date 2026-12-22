"""Check the local media environment and report actionable results."""

import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from klipper.errors import DOCTOR_TEXT, message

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
    except MediaToolError:
        return CheckResult(
            name,
            "error",
            message("doctor_tool_unavailable", tool=name),
            message("doctor_ffmpeg_install"),
        ), None
    return CheckResult(name, "ok", f"{version} ({executable})"), executable


def _ffmpeg_features(executable: Path | None) -> list[CheckResult]:
    required = (
        ("libx264", "encoders", "libx264"),
        ("aac", "encoders", "aac"),
        ("libass/subtitles", "filters", "subtitles"),
        ("loudnorm", "filters", "loudnorm"),
    )
    listings: dict[str, set[str]] = {}
    for listing in ("encoders", "filters"):
        if executable is None:
            continue
        try:
            listings[listing] = ffmpeg_capabilities(executable, listing)
        except MediaToolError:
            continue

    checks = []
    for name, listing, feature in required:
        if listing not in listings:
            checks.append(
                CheckResult(
                    name,
                    "error",
                    message("doctor_feature_unchecked"),
                    message("doctor_ffmpeg_check"),
                )
            )
        elif feature in listings[listing]:
            checks.append(CheckResult(name, "ok", message("doctor_feature_available")))
        else:
            checks.append(
                CheckResult(
                    name,
                    "error",
                    message("doctor_feature_missing"),
                    message("doctor_feature_install", name=name),
                )
            )
    return checks


def _disk_check(path: Path) -> CheckResult:
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        return CheckResult(
            "Free disk",
            "error",
            message("doctor_disk_unavailable", path=path),
            message("doctor_disk_retry"),
        )
    amount = f"{free / MIN_FREE_BYTES:.2f}".replace(".", ",")
    detail = message("doctor_disk_free", amount=amount)
    if free < MIN_FREE_BYTES:
        return CheckResult("Free disk", "error", detail, message("doctor_disk_cleanup"))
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
            "Python", "error", python_detail, message("doctor_python_required")
        )
    apple_silicon = CheckResult("Apple Silicon", "ok", f"{system} {machine}")
    if (system, machine) != ("Darwin", "arm64"):
        apple_silicon = CheckResult(
            "Apple Silicon",
            "warning",
            f"{system} {machine}",
            message("doctor_arm64_required"),
        )
    return [
        ffmpeg,
        ffprobe,
        *_ffmpeg_features(executable),
        python_check,
        apple_silicon,
        _disk_check(Path(path).absolute()),
    ]
