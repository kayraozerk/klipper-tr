from pathlib import Path

import pytest

from klipper.media import MediaToolError, find_tool
from klipper.media.synthetic import make_sample


@pytest.fixture(autouse=True)
def _no_local_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep deep analysis off unless a test injects (recorded) engines.

    Subprocesses inherit the variable, so CLI runs never load a local model.
    """
    monkeypatch.setenv("KLIPPER_DEEP", "off")


@pytest.fixture(scope="session")
def ffmpeg() -> Path:
    """Skip media integration tests when the system tools are missing."""
    try:
        find_tool("ffprobe")
        return find_tool("ffmpeg")
    except MediaToolError as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def sample_video(ffmpeg: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Generate the shared sample in a temporary directory."""
    return make_sample(tmp_path_factory.mktemp("media") / "Kısa örnek.mp4")
