import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import pytest

from klipper.cli import _deep_checks, main
from klipper.cli.session import _auto_row, _row
from klipper.domain import Candidate, Range
from klipper.media._tools import ffmpeg_capabilities
from klipper.selection import models


def test_version_matches_distribution_metadata() -> None:
    result = subprocess.run(
        ["klipper", "--version"], capture_output=True, text=True, check=True
    )

    assert result.stdout == f"klipper {version('klipper-tr')}\n"
    assert result.stderr == ""


@pytest.fixture(
    params=[
        """Filters:
 T.. = Timeline support
 ... subtitles         V->V       Render text subtitles using libass.
 ... loudnorm          A->A       EBU R128 loudness normalization
 T.C drawtext          V->V       Draw text on top of video frames.
""",
        """Filters:
 T. = Timeline support
 .. subtitles         V->V       Render text subtitles using libass.
 .. loudnorm          A->A       EBU R128 loudness normalization
 TC drawtext          V->V       Draw text on top of video frames.
""",
    ],
    ids=["ffmpeg7", "ffmpeg8"],
)
def listings(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    """Feed recorded table formats through the production parser."""
    outputs = {
        "-filters": request.param,
        "-encoders": """Encoders:
 V..... = Video
 V....D libx264              libx264 H.264 / AVC
 A....D aac                  AAC (Advanced Audio Coding)
""",
    }

    def run_tool(
        executable: Path, arguments: list[str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(arguments, 0, outputs[arguments[-1]], "")

    monkeypatch.setattr("klipper.media._tools.run_tool", run_tool)
    return outputs


def test_capability_tables(listings: dict[str, str]) -> None:
    assert ffmpeg_capabilities(Path("ffmpeg"), "filters") == {
        "drawtext",
        "loudnorm",
        "subtitles",
    }
    assert ffmpeg_capabilities(Path("ffmpeg"), "encoders") == {"libx264", "aac"}


@pytest.mark.parametrize("has_subtitles", [True, False])
def test_doctor_lists_checks_and_exits_for_missing_libass(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    has_subtitles: bool,
    listings: dict[str, str],
) -> None:
    if not has_subtitles:
        listings["-filters"] = listings["-filters"].replace("subtitles", "ass")

    monkeypatch.setattr(sys, "argv", ["klipper", "doctor"])
    monkeypatch.setattr("klipper.media.doctor.find_tool", Path)
    monkeypatch.setattr(
        "klipper.media.doctor.tool_version", lambda name, executable: "7.0"
    )
    monkeypatch.setattr(
        "klipper.media.doctor.shutil.disk_usage",
        lambda path: SimpleNamespace(free=(2 if has_subtitles else 0) * 1024**3),
    )
    monkeypatch.setattr("klipper.media.doctor.platform.system", lambda: "Linux")
    monkeypatch.setattr(models, "disabled_reason", lambda: None)
    monkeypatch.setattr(
        models, "platform_reason", lambda: "bu bilgisayarda MLX çalışmıyor"
    )
    monkeypatch.setattr(models, "status", list)
    monkeypatch.setattr(models, "memory_gb", lambda: 16)

    assert main() == (0 if has_subtitles else 1)

    output = capsys.readouterr()
    assert not output.err
    rows = output.out.splitlines()
    assert rows[0].split() == ["Kontrol", "Durum", "Ayrıntı", "Çözüm"]
    assert [row.split("  ", 1)[0] for row in rows[1:]] == [
        "ffmpeg",
        "ffprobe",
        "libx264",
        "aac",
        "Altyazı (libass)",
        "loudnorm",
        "Python",
        "Apple Silicon",
        "Boş disk alanı",
        "Derin analiz",
    ]
    assert "TAMAM" in rows[1]
    assert "Kullanılabilir" in rows[3]
    assert "UYARI" in rows[8]
    assert "Apple Silicon Mac'te arm64 Python kullanın." in rows[8]
    # Deep analysis is optional: a warning that names the fallback.
    assert "UYARI" in rows[10]
    assert "Kullanılamıyor: bu bilgisayarda MLX çalışmıyor" in rows[10]
    assert "Bunun yerine hızlı seçim kullanılır." in rows[10]
    if not has_subtitles:
        assert "HATA" in rows[5] and "Gerekli FFmpeg özelliği eksik." in rows[5]
        assert "libass/subtitles desteği olan bir FFmpeg sürümü kurun." in rows[5]
        assert "0,00 GiB boş" in rows[9]
        assert "En az 1 GiB yer açıp yeniden deneyin." in rows[9]

    monkeypatch.setattr(sys, "argv", ["klipper", "doctor", "--json-progress"])
    monkeypatch.setattr("klipper.asr.adapters.offline", lambda: None)
    monkeypatch.setattr("klipper.asr.adapters.MLXWhisper", lambda: None)
    assert main() == (0 if has_subtitles else 1)
    report = json.loads(capsys.readouterr().out)
    names = [
        "ffmpeg",
        "ffprobe",
        "libx264",
        "aac",
        "libass/subtitles",
        "loudnorm",
        "Python",
        "Apple Silicon",
        "Free disk",
        "Deep analysis",
    ]
    checks = report["checks"] + report["deep_checks"]
    assert [check["name"] for check in checks] == names
    assert [check["id"] for check in checks] == names
    assert report["checks"][4]["label"] == "Altyazı (libass)"
    assert report["checks"][4]["status"] == ("ok" if has_subtitles else "error")
    assert report["checks"][4]["detail"] == (
        "Kullanılabilir" if has_subtitles else "Gerekli FFmpeg özelliği eksik."
    )


@pytest.mark.parametrize("installed", [False, True])
def test_doctor_localizes_model_checks(
    monkeypatch: pytest.MonkeyPatch, installed: bool
) -> None:
    spec = models.EMBEDDING
    row = models.ModelStatus(spec, installed, True, "/fake/model")
    monkeypatch.setattr(models, "disabled_reason", lambda: None)
    monkeypatch.setattr(models, "platform_reason", lambda: None)
    monkeypatch.setattr(models, "status", lambda: [row])
    monkeypatch.setattr(models, "memory_gb", lambda: 16)
    (model, deep), report = _deep_checks()
    assert model.id == model.name == f"Model: {spec.label}"
    assert report["available"] is installed
    if installed:
        assert model.detail == "/fake/model"
        assert deep.detail == "Hazır (çevrimdışı)"
    else:
        assert model.detail.startswith("İndirilmemiş (~")
        assert "klipper doctor --download-models komutunu çalıştırın." in model.solution
        assert deep.detail.startswith("Kullanılamıyor: modeller indirilmemiş")


@pytest.mark.parametrize(("score", "expected"), [(7, "—"), (0.72, "Orta")])
def test_candidate_tables_use_shared_strength(score: float, expected: str) -> None:
    candidate = Candidate(
        id="c1",
        range=Range(start_ms=0, end_ms=15000),
        sentence_ids=[],
        first_sentence="Örnek.",
        score=score,
        reasons=[],
        flags=[],
        origin="öneri",
    )
    assert _row(1, candidate, "deep")[2] == expected
    assert _auto_row(1, candidate, None, "deep")[2] == expected
    assert candidate.score == score


def test_doctor_reports_missing_tools() -> None:
    result = subprocess.run(
        ["klipper", "doctor"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": ""},
        executable=str(Path(sys.executable).with_name("klipper")),
    )

    assert result.returncode == 1
    for name in ("ffmpeg", "ffprobe"):
        assert f"{name} bulunamadı veya çalışmıyor." in result.stdout
    assert "FFmpeg özelliği denetlenemedi." in result.stdout
    assert "FFmpeg'i kurun veya güncelleyin" in result.stdout
