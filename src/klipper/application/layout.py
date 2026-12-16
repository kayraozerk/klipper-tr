"""Resolve the output root and video folder names."""

import os
import re
import tomllib
from pathlib import Path
from unicodedata import normalize

PROJECT_FOLDER = ".klipper"
PROJECT_NAME = "klipper-tr"
_CODE_DIRECTORY = Path(__file__).resolve().parents[3]


def _is_checkout(directory: Path) -> bool:
    """Accept only a git checkout whose pyproject names this project."""
    if not (directory / ".git").exists():
        return False
    try:
        data = tomllib.loads((directory / "pyproject.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return False
    project = data.get("project")
    return isinstance(project, dict) and project.get("name") == PROJECT_NAME


def output_root(override: Path | None = None) -> Path:
    """Resolve the CLI, environment, checkout and installed defaults in order."""
    if override is None:
        configured = os.getenv("KLIPPER_OUTPUT_DIR")
        if configured:
            override = Path(configured)
        elif _is_checkout(_CODE_DIRECTORY):
            override = _CODE_DIRECTORY / "çıktılar"
        else:
            override = Path.home() / "Movies" / "Klipper"
    return override.expanduser().absolute()


def video_name(video: Path) -> str:
    """Keep the video stem and remove characters unsafe in a directory name."""
    name = normalize("NFC", video.stem)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = name.lstrip(". ").rstrip(". ")
    return name or "video"


def project_folder(path: Path) -> Path:
    """Resolve a project path the same way in the CLI and the desktop.

    An output folder whose `.klipper/project.json` exists always means that
    project, even if the folder itself also holds a `project.json`.
    """
    path = path.expanduser().absolute()
    inner = path / PROJECT_FOLDER
    if (inner / "project.json").is_file():
        return inner
    return path
