from pathlib import Path

import pytest

from klipper.media import MediaFileNotFoundError, probe


def test_probe_reports_missing_file(tmp_path: Path) -> None:
    with pytest.raises(
        MediaFileNotFoundError, match="Video file not found.*missing.mp4"
    ):
        probe(tmp_path / "missing.mp4")
