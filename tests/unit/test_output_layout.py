"""Check output root precedence and the checkout's ignore rule."""

import subprocess
from pathlib import Path

import pytest

from klipper.application import layout


def test_output_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").touch()  # Worktrees use a file here.
    (checkout / "pyproject.toml").write_text('[project]\nname = "klipper-tr"\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", checkout)
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    assert layout.output_root() == checkout / "çıktılar"
    assert layout.output_root() / layout.video_name(Path("Şehir Röportajı.mp4")) == (
        checkout / "çıktılar" / "Şehir Röportajı"
    )

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", "~/environment")
    assert layout.output_root() == tmp_path / "environment"
    assert layout.output_root(Path("explicit")) == tmp_path / "explicit"

    monkeypatch.delenv("KLIPPER_OUTPUT_DIR")
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", tmp_path)
    assert layout.output_root() == tmp_path / "Movies" / "Klipper"


def test_usage_guide_describes_checkout_output() -> None:
    guide = Path(__file__).resolve().parents[2] / "docs" / "kullanim.md"
    assert "Klipper kod klasöründeki `çıktılar/<video adı>/`" in guide.read_text(
        encoding="utf-8"
    )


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


def test_checkout_requires_project_name(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / ".git").touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "other"\n')
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", tmp_path)
    assert layout.output_root() == Path.home() / "Movies" / "Klipper"


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        (".gizli", "gizli"),
        ("deneme. ", "deneme"),
        ("a:b?c", "abc"),
        ("...", "video"),
        ("Cafe\u0301", "Caf\u00e9"),
        ("İçerik Çığ", "İçerik Çığ"),
    ],
)
def test_video_name(stem: str, expected: str) -> None:
    assert layout.video_name(Path(stem + ".mp4")) == expected


def test_checkout_tolerates_non_table_project(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / ".git").touch()
    (tmp_path / "pyproject.toml").write_text('project = "other"\n')
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", tmp_path)
    assert layout.output_root() == Path.home() / "Movies" / "Klipper"
