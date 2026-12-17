"""Locate and invoke the system FFmpeg tools."""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

Tool = Literal["ffmpeg", "ffprobe"]
INSTALL_HINT = (
    "Install or update FFmpeg, then make sure ffmpeg and ffprobe are on PATH."
)


class MediaError(Exception):
    """A media operation failed; ``code`` selects the Turkish catalogue text.

    The message keeps the technical detail (paths, FFmpeg output) for logs.
    """

    code = "media_failed"

    def __init__(self, *args: object, code: str | None = None, **params: object):
        super().__init__(*args)
        if code is not None:
            self.code = code
        self.params = params


class MediaToolError(MediaError):
    """A required system executable is missing or cannot be started."""

    code = "ffmpeg_missing"


def find_tool(name: Tool) -> Path:
    """Return the path to an executable on PATH."""
    executable = shutil.which(name)
    if executable is None:
        raise MediaToolError(f"{name} was not found. {INSTALL_HINT}")
    return Path(executable).absolute()


def run_tool(
    executable: Path, arguments: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run a media command with explicit arguments and no standard input."""
    try:
        return subprocess.run(
            [str(executable), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
        )
    except OSError as exc:
        raise MediaToolError(
            f"Could not start {executable.name}: {exc}. {INSTALL_HINT}"
        ) from exc


def tool_version(name: Tool, executable: Path | None = None) -> str:
    """Return the version reported by ffmpeg or ffprobe."""
    executable = executable if executable is not None else find_tool(name)
    result = run_tool(executable, ["-version"])
    match = re.match(rf"{name} version (\S+)", result.stdout)
    if result.returncode or match is None:
        raise MediaToolError(f"Could not read the {name} version. {INSTALL_HINT}")
    return match[1]


def ffmpeg_capabilities(
    executable: Path, listing: Literal["encoders", "filters"]
) -> set[str]:
    """Read exact encoder or filter names from FFmpeg's capability table."""
    result = run_tool(executable, ["-hide_banner", f"-{listing}"])
    if result.returncode:
        raise MediaToolError(f"Could not list FFmpeg {listing}. {INSTALL_HINT}")
    return set(re.findall(r"^\s*[A-Z.]{2,6}\s+([\w-]+)\s", result.stdout, re.MULTILINE))
