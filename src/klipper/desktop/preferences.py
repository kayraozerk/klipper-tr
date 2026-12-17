"""Saved desktop preferences and their CLI equivalents.

Every preference maps to a CLI argument, so the Ana Menü, the Gelişmiş
screen and the terminal produce the same run for the same input.
"""

import os
from pathlib import Path

from PySide6.QtCore import QSettings

from klipper.application.layout import output_root

OUTPUT = "prefs/output_dir"
LIMIT = "prefs/limit"
SENSITIVITY = "prefs/sensitivity"
DEEP = "prefs/deep_analysis"
PERMISSION = "prefs/use_permission"
SENSITIVITIES = ("selective", "balanced", "generous")
DEFAULT_SENSITIVITY = "balanced"


def saved_output(settings: QSettings) -> Path | None:
    value = settings.value(OUTPUT, "", type=str)
    return Path(value) if value else None


def limit(settings: QSettings) -> int:
    """Default clip limit; 0 means automatic (no limit, threshold only)."""
    value = settings.value(LIMIT, 0, type=int)
    return max(0, value)


def sensitivity(settings: QSettings) -> str:
    value = settings.value(SENSITIVITY, DEFAULT_SENSITIVITY, type=str)
    return value if value in SENSITIVITIES else DEFAULT_SENSITIVITY


def deep_analysis(settings: QSettings) -> bool:
    """Kayra's decision: on by default. Wired to the selector in package 17."""
    return settings.value(DEEP, True, type=bool)


def permission(settings: QSettings) -> bool:
    """Off by default on every surface (plan §5b)."""
    return settings.value(PERMISSION, False, type=bool)


def output(settings: QSettings, explicit: Path | None = None) -> tuple[Path, str]:
    """Resolve the output root and name the rule that chose it.

    Order: explicit choice → KLIPPER_OUTPUT_DIR → saved preference → the
    CLI's own default (the checkout's ``çıktılar/`` or ``~/Movies/Klipper``).
    """
    if explicit is not None:
        return output_root(explicit), "explicit"
    if os.getenv("KLIPPER_OUTPUT_DIR"):
        return output_root(), "environment"
    if (saved := saved_output(settings)) is not None:
        return output_root(saved), "saved"
    return output_root(), "default"


def out_args(settings: QSettings, explicit: Path | None = None) -> list[str]:
    """The ``--out`` argument that reproduces :func:`output` in the CLI."""
    root, rule = output(settings, explicit)
    return ["--out", str(root)] if rule in ("explicit", "saved") else []


def nearest_folder(path: Path) -> Path:
    """The folder itself, or its closest existing parent, for Finder."""
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return Path.home()
