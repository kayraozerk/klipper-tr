import errno
import os
from dataclasses import replace
from pathlib import Path

import pytest

from klipper.domain import Range
from klipper.render import RenderSpec, _publish


@pytest.mark.parametrize("code", sorted({errno.EXDEV, errno.ENOTSUP, errno.EPERM, 45}))
def test_publish_without_hardlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    def unsupported(*args: object, **kwargs: object) -> None:
        raise OSError(code, "Cannot link")

    monkeypatch.setattr(os, "link", unsupported)
    temporary = tmp_path / "temporary.mp4"
    temporary.write_bytes(b"verified")
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"original")
    result = _publish(temporary, target)
    assert result == tmp_path / "clip_2.mp4"
    assert result.read_bytes() == b"verified"
    assert target.read_bytes() == b"original"
    assert not temporary.exists()


def test_replace_failure_removes_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unsupported(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EXDEV, "Cannot link")

    def fail_replace(source: Path, destination: Path) -> None:
        assert destination.read_bytes() == b""
        raise OSError(errno.EIO, "Cannot move")

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(os, "replace", fail_replace)
    temporary = tmp_path / "temporary.mp4"
    temporary.write_bytes(b"verified")
    target = tmp_path / "clip.mp4"
    with pytest.raises(OSError, match="Cannot move"):
        _publish(temporary, target)
    assert not target.exists()
    assert temporary.read_bytes() == b"verified"


def test_render_key_covers_recipe(tmp_path: Path) -> None:
    source = tmp_path / "input.mp4"
    interval = Range(start_ms=200, end_ms=1500)
    spec = RenderSpec(source, interval)
    assert len(bytes.fromhex(spec.render_key)) == 32
    assert spec.render_key == RenderSpec(str(source), interval).render_key
    variants = [
        replace(spec, source=tmp_path / "other.mp4"),
        replace(spec, range=Range(start_ms=201, end_ms=1500)),
        replace(spec, audio_index=1),
        replace(spec, video_index=1),
        replace(spec, size=(540, 960)),
        replace(spec, preset="ultrafast"),
        replace(spec, crf=28),
        replace(spec, vf_extra="ass=clip.ass:fontsdir=fonts"),
    ]
    assert len({item.render_key for item in [spec, *variants]}) == len(variants) + 1
