"""Check output root precedence and the checkout's ignore rule."""

import subprocess
from pathlib import Path

import pytest

from klipper.application import layout


def test_output_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").touch()  # Worktrees use a file here.
    (checkout / "pyproject.toml").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", checkout)
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    assert layout.output_root() == checkout / "çıktılar"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", "~/environment")
    assert layout.output_root() == tmp_path / "environment"
    assert layout.output_root(Path("explicit")) == tmp_path / "explicit"

    monkeypatch.delenv("KLIPPER_OUTPUT_DIR")
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", tmp_path)
    assert layout.output_root() == tmp_path / "Movies" / "Klipper"


def test_ignore_output_at_checkout_root() -> None:
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-v", "çıktılar/Video/c1.json"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert ":/çıktılar/\t" in result.stdout
