import errno
import hashlib
import json
import os
from dataclasses import asdict, replace
from pathlib import Path
from unicodedata import normalize

import pytest

from klipper.domain import Range
from klipper.media import _cut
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


@pytest.mark.parametrize("version", [2])
def test_render_key_invalidates_old_loudnorm_receipts(
    tmp_path: Path, version: int
) -> None:
    spec = RenderSpec(
        tmp_path / "input.mp4", Range(start_ms=200, end_ms=1500), target_lufs=-14
    )
    old_recipe = asdict(spec)
    del old_recipe["crop"], old_recipe["display"], old_recipe["pad"]
    old_recipe["source"] = normalize("NFC", str(spec.source))
    old_recipe["range"] = spec.range.model_dump()
    old_recipe["normalization"] = f"loudnorm-2pass-checked-v{version}:TP=-1.5"
    encoded = json.dumps(old_recipe, sort_keys=True, separators=(",", ":")).encode()
    assert spec.render_key != hashlib.sha256(encoded).hexdigest()
    current = encoded.replace(
        f"loudnorm-2pass-checked-v{version}".encode(), b"loudnorm-2pass-checked-v3"
    )
    assert spec.render_key == hashlib.sha256(current).hexdigest()


@pytest.mark.parametrize(
    (
        "checked_lufs",
        "checked_peak",
        "verified_lufs",
        "verified_peak",
        "ceiling",
        "offset",
        "passes",
        "gain",
    ),
    [
        (-14.0, -1.6, -14.0, -1.6, -1.5, 0.0, 2, ""),
        (-15.0, -1.0, -14.25, -1.6, -2.1, 1.0, 3, ",volume=0.10dB"),
        (-14.0, -1.0, -14.0, -1.6, -2.1, 0.0, 3, ""),
        (-14.0, -1.0, -14.0, -1.49, -2.1, 0.0, 3, ",volume=-0.01dB"),
        (-15.0, -1.6, -14.0, -1.2, -1.5, 1.0, 3, ",volume=-0.30dB"),
        (-14.0, 1.5, -14.0, -1.2, -4.0, 0.0, 3, ",volume=-0.30dB"),
        pytest.param(
            float("nan"),
            -1.0,
            float("inf"),
            -1.2,
            -2.1,
            0.0,
            3,
            ",volume=-0.30dB",
            id="nonfinite-loudness",
        ),
        pytest.param(
            float("-inf"),
            float("nan"),
            -14.0,
            -1.6,
            -1.5,
            0.0,
            2,
            "",
            id="nonfinite-check",
        ),
        pytest.param(
            -15.0,
            float("inf"),
            -15.0,
            float("nan"),
            -1.5,
            1.0,
            3,
            "",
            id="nonfinite-peaks",
        ),
        pytest.param(
            -15.0,
            -1.0,
            -15.0,
            float("-inf"),
            -2.1,
            1.0,
            3,
            "",
            id="nonfinite-verified-peak",
        ),
        pytest.param(
            -17.0,
            -1.0,
            -17.0,
            -5.0,
            -2.1,
            3.0,
            3,
            ",volume=3.00dB",
            id="positive-boundary",
        ),
        pytest.param(
            -18.0,
            -1.0,
            -18.0,
            -5.0,
            -2.1,
            3.0,
            3,
            ",volume=3.00dB",
            id="positive-clamp",
        ),
        pytest.param(
            -11.0,
            -1.0,
            -11.0,
            -2.0,
            -2.1,
            -3.0,
            3,
            ",volume=-3.00dB",
            id="negative-boundary",
        ),
        pytest.param(
            -10.0,
            -1.0,
            -10.0,
            -2.0,
            -2.1,
            -3.0,
            3,
            ",volume=-3.00dB",
            id="negative-clamp",
        ),
        pytest.param(
            -14.0,
            -1.0,
            -14.0,
            2.0,
            -2.1,
            0.0,
            3,
            ",volume=-3.50dB",
            id="peak-trim-beyond-clamp",
        ),
        pytest.param(
            -15.0,
            -1.0,
            -15.1,
            -1.6,
            -2.1,
            1.0,
            3,
            ",volume=1.10dB,aresample=192000"
            ",alimiter=limit=0.822243:release=20:level=false:latency=true"
            ",aresample=48000",
            id="limit-peaks-to-recover-loudness",
        ),
    ],
)
def test_normalize_corrects_true_peak(
    monkeypatch: pytest.MonkeyPatch,
    checked_lufs: float,
    checked_peak: float,
    verified_lufs: float,
    verified_peak: float,
    ceiling: float,
    offset: float,
    passes: int,
    gain: str,
) -> None:
    trim = "atrim=start=1:end=13"
    reports = iter(
        [
            {
                "input_i": -25.0,
                "input_tp": -10.0,
                "input_lra": 3.0,
                "input_thresh": -35.0,
                "target_offset": 0.0,
            },
            {"input_i": checked_lufs, "input_tp": checked_peak},
            {"input_i": verified_lufs, "input_tp": verified_peak},
        ]
    )
    chains = []

    def measure(inputs: list[str], stream: int, chain: str, target: float) -> dict:
        chains.append(chain)
        return next(reports)

    monkeypatch.setattr(_cut, "_measure", measure)
    chain = _cut._normalize([], 0, trim, -14)

    assert len(chains) == passes
    assert chains[0] == trim
    assert chains[1].startswith(f"{trim},loudnorm=I=-14:TP=-1.50:")
    assert chains[1].endswith(",aresample=48000")
    assert chain.startswith(f"{trim},loudnorm=I=-14:TP={ceiling:.2f}:")
    assert chain.endswith(f":offset={offset:.2f}:linear=true,aresample=48000{gain}")
    if passes == 3:
        assert chains[2] + gain == chain
