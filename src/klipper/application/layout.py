"""Resolve the output root and video folder names."""

import os
import re
from pathlib import Path

PROJECT_FOLDER = ".klipper"
_CODE_DIRECTORY = Path(__file__).resolve().parents[3]


def output_root(override: Path | None = None) -> Path:
    """Resolve the CLI, environment, checkout and installed defaults in order."""
    if override is None:
        configured = os.getenv("KLIPPER_OUTPUT_DIR")
        if configured:
            override = Path(configured)
        elif (_CODE_DIRECTORY / ".git").exists() and (
            _CODE_DIRECTORY / "pyproject.toml"
        ).is_file():
            override = _CODE_DIRECTORY / "çıktılar"
        else:
            override = Path.home() / "Movies" / "Klipper"
    return override.expanduser().absolute()


def video_name(video: Path) -> str:
    """Keep the video stem and remove characters unsafe in a directory name."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", video.stem)
    return name if name.strip(" .") else "video"
