"""Fixed 9:16 crop, protected regions, lower thirds and two-pass loudness."""

import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from klipper import application, asr, render, store
from klipper.application.recipe import prepare
from klipper.asr.adapters import DEFAULT_MODEL, Model, Token
from klipper.captions import load_style
from klipper.cli import main
from klipper.domain import Range
from klipper.media import find_tool, probe
from klipper.media._frames import detect_lower_third, display
from klipper.render import RenderSpec

ZOOM = "0.4,0.4,0.1898,0.6"  # 9:16 on 320x180, low enough to lift the band


@pytest.fixture(scope="module")
def banded(ffmpeg: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A 50 s 16:9 recording with a fixed light band at 80–95 % of the height."""
    path = tmp_path_factory.mktemp("banded") / "bantli kayit.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x203040:s=320x180:r=4:d=50",
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=color=pink:amplitude=0.05:sample_rate=48000:duration=50",
            "-vf",
            "drawbox=x=40:y=30:w=100:h=90:color=0x8090a0:t=fill,"
            "drawbox=x=0:y=144:w=iw:h=27:color=0xd0d0d0:t=fill",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-ac",
            "1",
            str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture
def run_cli(monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
    def run(*args: str) -> int:
        monkeypatch.setattr(sys, "argv", ["klipper", *args])
        return main()

    return run


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Count recognition calls made by a local fake model."""
    recognized: list[str] = []
    words = [
        Token(text=text, range=Range(start_ms=start, end_ms=end))
        for text, start, end in [
            ("Nasıl", 5000, 5400),
            ("başladınız?", 11000, 12000),
            ("Atölyeyi", 14000, 14400),
            ("açmak", 18000, 18400),
            ("şart.", 27000, 27400),
            ("Çalışmalıyız.", 45400, 46000),
        ]
    ]

    class Adapter:
        engine_version = "test"
        adapter_version = "fixture"

        def __init__(self, model_id: str = DEFAULT_MODEL) -> None:
            self.model = Model(model_id, "local", {"weights": "a" * 64})

        def detect_language(self, wav: Path) -> tuple[str, float]:
            return "tr", 0.97

        def recognize(
            self, wav: Path, *, language: str, initial_prompt: str
        ) -> list[Token]:
            recognized.append(str(wav))
            return words

    monkeypatch.setattr(asr, "MLXWhisper", Adapter)
    monkeypatch.setattr("klipper.cli.session.MLXWhisper", Adapter)
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "settings"))
    return recognized


@pytest.fixture
def output(
    banded: Path,
    calls: list[str],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Return the recording's output folder, which holds `.klipper/`."""
    assert run_cli("init", str(banded), "--out", str(tmp_path / "out")) == 0
    folder = Path(capsys.readouterr().out.strip())
    assert folder.name == ".klipper"
    # Every project command accepts the output folder itself.
    assert run_cli("transcribe", str(folder.parent)) == 0
    assert run_cli("suggest", str(folder.parent)) == 0
    assert run_cli("review", str(folder.parent), "1", "--select-only") == 0
    capsys.readouterr()
    return folder.parent


def _edit(
    run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str], *args: str
) -> dict:
    assert run_cli("edit", *args, "--json-progress") == 0, capsys.readouterr().err
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_crop_skips_asr_and_drops_approval(
    output: Path,
    calls: list[str],
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = output / ".klipper"
    transcript = (folder / "transcript.json").read_bytes()
    recognized = len(calls)
    proof = application.proof(folder)
    application.approve(folder, proof.revision)
    key = store.open_project(folder).cache_key

    data = _edit(run_cli, capsys, str(output), "--frame", "crop")
    assert data["revision"] == proof.revision + 1 and data["approved"] is False
    frame = data["frame"]
    assert frame["requested"] == frame["layout"] == "crop"
    assert frame["crop_rect"]["height"] == 1  # the centered default crop
    assert len(calls) == recognized
    assert (folder / "transcript.json").read_bytes() == transcript
    assert store.open_project(folder).cache_key == key

    # A rectangle that is not 9:16 is refused without saving.
    assert run_cli("edit", str(output), "--crop", "0,0,0.5,1") == 1
    assert "9:16" in capsys.readouterr().err
    assert store.open_project(folder).revision == data["revision"]

    full = application.proof(folder)
    assert full.revision == data["revision"]
    info = probe(full.path)
    assert (info.width, info.height) == (1080, 1920)
    recipe = prepare(folder, store.open_project(folder))
    assert recipe.spec.layout == "crop" and recipe.spec.crop is not None
    assert len(calls) == recognized

    assert run_cli("edit", str(output)) == 0
    assert "Kadraj: Sabit kırpma" in capsys.readouterr().out


def test_cut_protected_region_falls_back_to_fit(
    output: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = output / ".klipper"
    logo = "0.05,0.05,0.2,0.2"
    data = _edit(run_cli, capsys, str(output), "--crop", ZOOM, "--protect", logo)
    frame = data["frame"]
    assert frame["requested"] == "crop" and frame["layout"] == "fit"
    assert frame["fallback"] is True and len(frame["protected_regions"]) == 1
    assert any("fit" in warning for warning in data["warnings"])
    assert prepare(folder, store.open_project(folder)).spec.layout == "fit"

    inside = "0.45,0.5,0.05,0.1"
    data = _edit(run_cli, capsys, str(output), "--protect", inside)
    assert data["frame"]["layout"] == "crop" and not data["frame"]["fallback"]
    assert prepare(folder, store.open_project(folder)).spec.layout == "crop"

    data = _edit(run_cli, capsys, str(output), "--clear-protect", "--frame", "fit")
    assert data["frame"]["protected_regions"] == []
    assert data["frame"]["crop_rect"] is None and data["frame"]["layout"] == "fit"
    assert run_cli("edit", str(output), "--frame", "fit", "--crop", ZOOM) == 1


def test_lower_third_lifts_captions(
    banded: Path,
    output: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    interval = Range(start_ms=5000, end_ms=46000)
    top = detect_lower_third(banded, interval, 0, display(banded, 0))
    assert top == pytest.approx(0.8, abs=0.02)
    folder = output / ".klipper"
    data = _edit(run_cli, capsys, str(output), "--crop", ZOOM)
    anchor = data["frame"]["caption_y"]
    assert data["frame"]["lower_third"] == pytest.approx(0.8, abs=0.02)
    assert anchor < 1382  # the reels template sits at y=0.72
    assert any("yukarı" in warning for warning in data["warnings"])
    recipe = prepare(folder, store.open_project(folder))
    ass = re.search(r"ass=filename=(.+?\.ass)", recipe.spec.vf_extra)[1]
    text = Path(ass.replace("\\", "")).read_text()
    assert re.search(rf"\\pos\(\d+,{anchor}\)", text)


def test_captions_stay_without_a_lower_third(
    recording: Path, calls: list[str], tmp_path: Path, run_cli: Callable[..., int]
) -> None:
    folder, _ = application.session.initialize(
        recording,
        application.session.Permission(use=True, demo=False),
        output_dir=tmp_path / "out",
    )
    assert run_cli("transcribe", str(folder)) == 0
    assert run_cli("suggest", str(folder)) == 0
    application.session.select_edit(folder, store.open_project(folder).candidates[0])
    recipe = prepare(folder, store.open_project(folder))
    assert recipe.framing.lower_third is None
    assert recipe.framing.anchor_y == 1382


def _loudness(path: Path) -> tuple[float, float]:
    result = subprocess.run(
        [
            str(find_tool("ffmpeg")),
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    summary = result.stderr[result.stderr.rindex("Summary:") :]
    integrated = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary)[1])
    peak = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)[1])
    return integrated, peak


@pytest.mark.parametrize("amplitude", [0.01, 0.6])
@pytest.mark.parametrize("seed", [1, 2, 6])
def test_two_pass_loudnorm_reaches_minus_14(
    ffmpeg: Path, tmp_path: Path, amplitude: float, seed: int
) -> None:
    source = tmp_path / "speech.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=4:d=14",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=color=pink:amplitude={amplitude}:sample_rate=48000"
            f":duration=14:seed={seed}",
            "-af",
            "volume='0.7+0.3*sin(2*PI*0.7*t)':eval=frame",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
    )
    spec = RenderSpec(
        source,
        Range(start_ms=1000, end_ms=13000),
        size=(180, 320),
        preset="ultrafast",
        target_lufs=-14,
    )
    clip = render.render(spec, tmp_path / "clip.mp4")
    integrated, peak = _loudness(clip)
    assert integrated == pytest.approx(-14, abs=1)
    # The -1.5 dBTP target leaves AAC headroom below the -1 dBTP platform recommendation.
    assert peak <= -1.0


def test_user_and_file_templates(
    output: Path,
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from klipper.captions.style import available_styles

    bundled = (Path(load_style.__code__.co_filename).parent / "sablonlar").glob(
        "reels.yaml"
    )
    text = next(bundled).read_text().replace("ad: reels", "ad: ulke-tv")
    user = tmp_path / "settings" / "sablonlar"
    user.mkdir(parents=True)
    (user / "ulke-tv.yaml").write_text(text)
    assert {"reels", "sade", "ulke-tv"} <= set(available_styles())
    assert _edit(run_cli, capsys, str(output), "--style", "ulke-tv")["style"] == (
        "ulke-tv"
    )
    custom = tmp_path / "marka.yaml"
    custom.write_text(text.replace("y_konum: 0.72", "y_konum: 0.7"))
    data = _edit(run_cli, capsys, str(output), "--style", str(custom))
    assert data["style"] == str(custom)
    assert load_style(data["style"]).altyazi.y_konum == 0.7
    with pytest.raises(SystemExit):
        run_cli("edit", str(output), "--style", "yok")
    assert "Şablon bulunamadı" in capsys.readouterr().err
