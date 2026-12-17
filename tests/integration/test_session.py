"""Verify the CLI session on synthetic video and locally supplied word timings."""

import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import wave
from collections.abc import Callable
from pathlib import Path

import pytest

from klipper import application, asr, selection, store
from klipper.application import layout
from klipper.application import session as session_module
from klipper.asr.adapters import DEFAULT_MODEL, Model, Token
from klipper.cli import main
from klipper.domain import Range
from klipper.errors import KlipperError, message
from klipper.media import probe


@pytest.fixture
def run_cli(monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
    def run(*args: str) -> int:
        monkeypatch.setattr(sys, "argv", ["klipper", *args])
        return main()

    return run


@pytest.fixture
def mock_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Token]:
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
            with wave.open(str(wav)) as audio:
                assert 0 < audio.getnframes() / audio.getframerate() <= 30.05
            return "tr", 0.97

        def recognize(
            self, wav: Path, *, language: str, initial_prompt: str
        ) -> list[Token]:
            assert wav.is_file() and language == "tr"
            assert os.environ["HF_HUB_OFFLINE"] == "1"
            return words

    monkeypatch.setattr(asr, "MLXWhisper", Adapter)
    monkeypatch.setattr("klipper.cli.session.MLXWhisper", Adapter)
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "settings"))
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.delenv(key, raising=False)
    return words


def test_review_resume_and_measure(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        run_cli(
            "init",
            str(recording),
            "--out",
            str(tmp_path),
            "--section",
            "0:00-1:08",
            "--use-permission",
            "--demo-permission",
        )
        == 0
    )
    project_arg = capsys.readouterr().out.strip()
    folder = Path(project_arg)
    project = store.open_project(folder)
    assert project.source.section.end_ms == 68000
    assert project.permission.use and project.permission.demo
    assert run_cli("suggest", project_arg) == 1
    assert "Konuşma metni yok" in capsys.readouterr().err
    assert run_cli("transcribe", project_arg) == 0
    capsys.readouterr()
    assert run_cli("suggest", project_arg) == 0
    assert "00:00:05.000–00:00:46.000" in capsys.readouterr().out

    project = store.open_project(folder)
    proposal = project.candidates[0]
    answer = proposal.model_copy(
        update={
            "id": "answer",
            "origin": "manuel",
            "range": Range(start_ms=14000, end_ms=46000),
            "sentence_ids": ["s2"],
        }
    )
    # With its question the clip would last 9 s, under the 15-second minimum.
    undersized = answer.model_copy(
        update={
            "id": "undersized",
            "range": Range(start_ms=12500, end_ms=14000),
        }
    )
    project.candidates.extend([answer, undersized])
    store.save_project(folder, project)

    assert (
        run_cli("review", project_arg, "answer", "--include-question", "--at", "15.5")
        == 0
    )
    output = capsys.readouterr().out.splitlines()
    assert "00:00:05.000–00:00:46.000" in output[0]
    assert "00:00:00.000–00:00:56.000" in output[1]
    assert "Konum: 00:00:15.500" in output[2]
    assert abs(probe(output[-1]).duration_ms - 56000) < 250

    reviewed = store.open_project(folder)
    assert reviewed.ui_state and reviewed.ui_state.candidate_id == "answer"
    assert reviewed.ui_state.position_ms == 15500
    assert reviewed.edit and reviewed.edit.range.start_ms == 5000
    assert run_cli("review", project_arg) == 0
    assert "Konum: 00:00:15.500" in capsys.readouterr().out
    assert store.open_project(folder) == reviewed
    assert run_cli("review", project_arg, "undersized", "--include-question") == 1
    assert "Soru eklenince klip 15–180 sn" in capsys.readouterr().err
    assert store.open_project(folder) == reviewed

    assert (
        run_cli(
            "measure", project_arg, "--used", "yes", "--edits", "2", "--active-min", "4"
        )
        == 0
    )
    assert (
        run_cli(
            "measure",
            project_arg,
            "--used",
            "yes",
            "--edits",
            "1",
            "--active-min",
            "6",
            "--total-min",
            "7.5",
            "--method",
            "manual",
        )
        == 0
    )
    with (folder / "olcum.csv").open(newline="", encoding="utf-8") as handle:
        klipper, manual = csv.DictReader(handle)
    assert (klipper["used"], klipper["edits"], klipper["active_min"]) == (
        "yes",
        "2",
        "4.0",
    )
    assert klipper["candidate_id"] == manual["candidate_id"] == "answer"
    assert (manual["method"], manual["total_min"]) == ("manual", "7.5")


def test_auto_exports_and_records_zero_candidates(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    monkeypatch.setattr(layout, "_CODE_DIRECTORY", tmp_path)
    fingerprint = hashlib.sha256(recording.read_bytes()).hexdigest()
    assert (
        run_cli(
            "auto",
            str(recording),
            "--max",
            "1",
            "--use-permission",
            "--model",
            "test/model",
        )
        == 0
    )
    report = capsys.readouterr().out
    assert "Konuşma metne dökülüyor: bölüm 1/1" in report
    assert "Aday" in report and "Çıktı klasörü:" in report
    assert "otomatik onaylandı" in report
    output = tmp_path / "Movies" / "Klipper"
    folder = output / recording.stem / ".klipper"
    project = store.open_project(folder)
    assert len(project.exports) == 1
    video = Path(project.exports[0].path)
    assert video.name in report
    info = probe(video)
    assert (info.width, info.height) == (1080, 1920)
    assert "ATÖLYEYİ" in video.with_suffix(".srt").read_text(encoding="utf-8")
    receipt = json.loads(video.with_suffix(".json").read_bytes())
    assert receipt["source_sha256"] == fingerprint
    assert receipt["model_id"] == "test/model"
    assert receipt["approval"] == "auto"
    assert video == folder.parent / "c1.mp4"
    assert (folder / "transcript.json").is_file()
    assert (folder / "cache" / "proofs" / "full.json").is_file()
    assert receipt["permission"] == {"use": True, "demo": False, "note": None}
    assert hashlib.sha256(video.read_bytes()).hexdigest() == receipt["sha256"]
    assert run_cli("review", str(folder), "--at", "00:00:19.500") == 0
    assert "Konum: 00:00:19.500" in capsys.readouterr().out
    updated = store.open_project(folder)
    assert updated.revision == project.revision
    assert updated.edit and updated.edit.approved_revision == project.revision

    mock_model.clear()
    assert run_cli("auto", str(recording), "--out", str(output), "--fresh") == 0
    report = capsys.readouterr().out
    assert "Uygun aday bulunamadı" in report and "Konuşma metninde cümle yok" in report
    fresh = output / f"{recording.stem} (2)" / ".klipper"
    assert not store.open_project(fresh).exports
    # Permission defaults to "no" in the CLI as in the desktop app.
    assert store.open_project(fresh).permission.use is False
    assert "0 klip üretildi" in report
    assert store.open_project(folder).project_id == project.project_id
    assert video.is_file()
    folder = fresh
    assert (
        run_cli(
            "measure", str(folder), "--used", "no", "--edits", "0", "--active-min", "1"
        )
        == 0
    )
    with (folder / "olcum.csv").open(newline="", encoding="utf-8") as handle:
        (row,) = csv.DictReader(handle)
    assert (row["candidate_count"], row["candidate_id"], row["used"]) == ("0", "", "no")
    assert hashlib.sha256(recording.read_bytes()).hexdigest() == fingerprint


def test_bench_reports_time_and_memory_without_exporting(
    recording: Path,
    mock_model: list[Token],
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_cli("bench", str(recording)) == 0
    report = capsys.readouterr().out
    assert "Süre:" in report and "Tepe RSS:" in report and "Aday: 1" in report


def test_init_reuses_legacy_project_in_output_root(
    recording: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", str(out))
    args = ("init", str(recording), "--use-permission")
    assert run_cli(*args) == 0
    folder = out / recording.stem / ".klipper"
    assert Path(capsys.readouterr().out.strip()) == folder
    project = store.open_project(folder)

    legacy = out / "projeler" / recording.stem
    legacy.parent.mkdir()
    folder.rename(legacy)
    folder.parent.rmdir()

    for _ in range(2):
        assert run_cli(*args) == 0
        assert Path(capsys.readouterr().out.strip()) == folder
        assert store.open_project(folder) == project
    assert store.open_project(legacy) == project


@pytest.fixture
def interview(ffmpeg: Path) -> Path:
    video = Path(os.getenv("KLIPPER_INTERVIEW", "ornek/roportaj.mp4"))
    if not video.is_file():
        pytest.skip("Set KLIPPER_INTERVIEW to the local Turkish interview")
    return video


@pytest.mark.m2
@pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine() != "arm64",
    reason="Apple Silicon required",
)
def test_auto_interview_m2(interview: Path, tmp_path: Path) -> None:
    result = subprocess.run(
        ["klipper", "auto", str(interview), "--out", str(tmp_path), "--max", "1"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    clips = list(tmp_path.glob("*/c1.mp4"))
    assert clips and clips[0].with_suffix(".srt").is_file()
    assert clips[0].with_suffix(".json").is_file()


@pytest.mark.m2
@pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine() != "arm64",
    reason="Apple Silicon required",
)
def test_bench_interview_m2(interview: Path) -> None:
    result = subprocess.run(
        ["klipper", "bench", str(interview)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "Süre:" in result.stdout and "Tepe RSS:" in result.stdout


def test_auto_resumes_and_skips_exported_clips(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "İçerik: Çığ Şöleni.mp4"
    shutil.copyfile(recording, source)
    out = tmp_path / "out"
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", str(tmp_path / "unused"))
    select = selection.select_candidates

    def three_candidates(*args, **kwargs) -> selection.SelectionResult:
        result = select(*args, **kwargs)
        candidate = result.candidates[0]
        # Distinct ranges: identical clips are written once (same render key).
        result.candidates.extend(
            candidate.model_copy(
                update={
                    "id": f"test-{number}",
                    "range": Range(start_ms=start, end_ms=end),
                    "sentence_ids": [sentence],
                }
            )
            for number, start, end, sentence in (
                (2, 14000, 46000, "s2"),
                (3, 5000, 12000, "s1"),
            )
        )
        return result

    def fake_render(spec: application.render.RenderSpec, target: Path) -> Path:
        target.write_bytes(b"synthetic proof")
        return target

    monkeypatch.setattr(selection, "select_candidates", three_candidates)
    monkeypatch.setattr(application.render, "render", fake_render)
    args = ("auto", str(source), "--out", str(out), "--model", "m")
    assert run_cli(*args) == 0
    first = capsys.readouterr().out
    destination = out / "İçerik Çığ Şöleni"
    folder = destination / ".klipper"
    files = {
        f"c{number}.{ext}" for number in (1, 2, 3) for ext in ("mp4", "srt", "json")
    }
    assert {path.name for path in destination.iterdir()} == files | {".klipper"}
    project = store.open_project(folder)
    assert not (tmp_path / "unused").exists()
    assert run_cli(*args) == 0
    second = capsys.readouterr().out
    assert "(devam ediliyor)" not in first
    assert "(devam ediliyor)" in second
    assert "önbellekten" in second
    assert "zaten dışa aktarılmış" in second
    assert {p.name for p in out.iterdir() if p.is_dir()} == {destination.name}
    assert {path.name for path in destination.iterdir()} == files | {".klipper"}
    resumed = store.open_project(folder)
    assert resumed.project_id == project.project_id
    assert resumed.exports == project.exports
    assert all(
        f"c{number}.mp4" in first and f"c{number}.mp4" in second for number in (1, 2, 3)
    )
    assert run_cli(*args, "--fresh") == 0
    assert "(devam ediliyor)" not in capsys.readouterr().out
    fresh = out / "İçerik Çığ Şöleni (2)"
    assert {path.name for path in fresh.iterdir()} == files | {".klipper"}
    assert store.open_project(fresh / ".klipper").project_id != project.project_id


def test_auto_interrupted_resumes_remaining(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out"
    args = ("auto", str(recording), "--out", str(out), "--max", "1", "--model", "m")
    original = application.export
    state = {"n": 0}

    def flaky(*a, **k):
        state["n"] += 1
        if state["n"] == 1:
            raise KeyboardInterrupt
        return original(*a, **k)

    monkeypatch.setattr(application, "export", flaky)
    assert run_cli(*args) == 130
    assert "kaldığı yerden" in capsys.readouterr().err
    assert not list(out.glob("*/*.mp4"))
    monkeypatch.setattr(application, "export", original)
    assert run_cli(*args) == 0
    report = capsys.readouterr().out
    assert "önbellekten" in report
    assert list(out.glob("*/*.mp4")) == [out / recording.stem / "c1.mp4"]
    assert [p.name for p in out.iterdir() if p.is_dir()] == [recording.stem]


def test_suggest_without_transcript_fails_and_silent_init_is_rejected(
    recording: Path,
    ffmpeg: Path,
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    silent = tmp_path / "sessiz.mp4"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x90:r=4:d=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(silent),
        ],
        check=True,
    )
    assert run_cli("init", str(silent), "--out", str(tmp_path / "out")) == 1
    assert "sessiz" in capsys.readouterr().err
    assert run_cli("init", str(recording), "--out", str(tmp_path / "out")) == 0
    folder = capsys.readouterr().out.strip()
    assert run_cli("suggest", folder) == 1


def test_track_selection_language_override_and_resume(
    ffmpeg: Path,
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    run_cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise both CLI entry points with two distinct synthetic tracks."""
    source = tmp_path / "dubbed.mkv"
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(recording),
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:sample_rate=16000:duration=68",
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "1:a",
            "-c",
            "copy",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:0",
            "title=Dub",
            "-disposition:a:0",
            "default",
            "-metadata:s:a:1",
            "language=tur",
            "-metadata:s:a:1",
            "title=Original",
            "-disposition:a:1",
            "0",
            str(source),
        ],
        check=True,
    )

    # The lower tone represents English. Inspect the actual extracted PCM.
    def detect(self: object, wav: Path) -> tuple[str, float]:
        from array import array

        with wave.open(str(wav)) as audio:
            samples = array("h", audio.readframes(16_000))
        crossings = sum(a <= 0 < b for a, b in zip(samples, samples[1:], strict=False))
        return ("en", 0.93) if crossings < 650 else ("tr", 0.95)

    monkeypatch.setattr(asr.MLXWhisper, "detect_language", detect)
    mock_model.clear()
    out = tmp_path / "out"
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", str(out))
    assert run_cli("init", str(source), "--audio-track", "2") == 1
    assert "Geçersiz ses izi" in capsys.readouterr().err
    assert run_cli("init", str(source), "--audio-track", "0") == 0
    captured = capsys.readouterr()
    assert (
        "0 (eng, Dub) [seçildi]" in captured.err and "1 (tur, Original)" in captured.err
    )
    project = captured.out.strip()
    assert store.open_project(Path(project)).source.audio_index == 1
    assert run_cli("transcribe", project) == 1
    assert (
        "Bu ses izi Türkçe görünmüyor (algılanan: en, %93)" in capsys.readouterr().err
    )
    assert store.load_transcript(Path(project)) is None
    assert run_cli("transcribe", project, "--allow-language-mismatch") == 0

    args = ("auto", str(source), "--out", str(out))
    assert run_cli(*args, "--audio-track", "0") == 1
    error = capsys.readouterr().err
    assert "Doğru izi seçin: --audio-track N." in error
    assert "--allow-language-mismatch" in error
    assert "Ses izleri:" in error
    folder = out / source.stem / ".klipper"
    assert Path(project) == folder
    assert store.load_transcript(folder) is not None
    assert not list(out.glob("*/*.mp4"))
    assert run_cli(*args, "--audio-track", "0", "--allow-language-mismatch") == 0
    assert store.load_transcript(folder) is not None
    assert run_cli(*args, "--audio-track", "0") == 1
    capsys.readouterr()
    assert run_cli(*args) == 0
    created = capsys.readouterr()
    assert "1 (tur, Original) [seçildi]" in created.err
    assert "(devam ediliyor)" not in created.out
    other = out / "dubbed (2)" / ".klipper"
    assert store.open_project(other).source.audio_index == 2
    assert run_cli(*args, "--audio-track", "1") == 0
    assert f"Proje (devam ediliyor): {other}" in capsys.readouterr().out
    assert not (out / "dubbed (3)").exists()
    assert (
        store.load_transcript(other).cache_key
        != store.load_transcript(folder).cache_key
    )


@pytest.mark.parametrize("bad", [3, 4])
def test_auto_reliability_threshold(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    bad: int,
) -> None:
    # At 40%, leave a clean 30-second candidate that auto must still refuse.
    duration = 5000 if bad == 4 else 1000
    mock_model[:] = [
        Token(
            text="İzlediğiniz için teşekkürler." if i < bad else f"Yanıt {i} önemli.",
            range=Range(start_ms=i * duration, end_ms=(i + 1) * duration),
        )
        for i in range(10)
    ]
    result = run_cli(
        "auto", str(recording), "--out", str(tmp_path), "--allow-language-mismatch"
    )
    captured = capsys.readouterr()
    if bad == 4:
        assert result == 1
        assert "güvenilmez (4/10 cümle)" in captured.err
        assert "Adaylar değerlendiriliyor" not in captured.out
        doc = store.load_transcript(tmp_path / recording.stem / ".klipper")
        assert doc and selection.select_candidates(doc).candidates
    else:
        assert result == 0
        assert "güvenilmez konuşma metni: 3 cümle" in captured.out
    assert not list(tmp_path.glob("*/*.mp4"))


def test_project_search_skips_hidden_folders(
    recording: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klipper.application import session
    from klipper.domain import Permission

    out = tmp_path / "out"
    permission = Permission(use=True, demo=False)
    first, resumed = session.initialize(recording, permission, output_dir=out)
    assert not resumed
    hidden = out / ".project-leftover"
    first.parent.rename(hidden)
    second, resumed = session.initialize(recording, permission, output_dir=out)
    assert not resumed and second.parent.name == "synthetic"


def test_root_lock_waits_then_explains(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time

    from klipper.application import session

    monkeypatch.setattr(session, "LOCK_WAIT_S", 0.3)
    with store.file_lock(tmp_path / ".projects.lock"):
        with pytest.raises(ValueError, match="başka bir Klipper işi sürüyor"):
            with session._root_lock(tmp_path):
                pass

    holder = store.file_lock(tmp_path / ".projects.lock")
    holder.__enter__()
    timer = threading.Timer(0.1, lambda: holder.__exit__(None, None, None))
    timer.start()
    started = time.monotonic()
    with session._root_lock(tmp_path):
        assert time.monotonic() - started >= 0.05
    timer.join()


@pytest.mark.parametrize(
    ("results", "fails"),
    [
        ([("en", 0.9), ("de", 0.7), ("tr", 0.6)], False),
        ([("en", 0.9), ("en", 0.85), ("tr", 0.4)], True),
        ([("en", 0.9), ("en", 0.8), ("tr", 0.5)], False),
        ([("en", 0.4), ("en", 0.3), ("tr", 0.9)], False),
        ([("en", 0.49), ("en", 0.51), ("tr", 0.99)], False),
        ([("en", 0.9), ("en", 0.8), ("en", 0.7)], True),
    ],
)
def test_language_samples_use_majority(
    recording: Path, results: list[tuple[str, float]], fails: bool
) -> None:
    calls = iter(results)

    class Adapter:
        def detect_language(self, wav: Path) -> tuple[str, float]:
            return next(calls)

    args = (recording, 1, Range(start_ms=0, end_ms=68_000), Adapter())
    if fails:
        with pytest.raises(asr.LanguageMismatchError, match="allow-language-mismatch"):
            asr._check_language(*args)
    else:
        asr._check_language(*args)


def test_language_failure_keeps_project_and_same_track_resumes(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
) -> None:
    source = tmp_path / "video.mp4"
    shutil.copyfile(recording, source)
    out = tmp_path / "out"
    monkeypatch.setattr(
        asr.MLXWhisper, "detect_language", lambda self, wav: ("en", 0.95)
    )
    assert run_cli("auto", str(source), "--out", str(out)) == 1
    folder = out / "video" / ".klipper"
    assert store.open_project(folder).exports == []
    project_id = store.open_project(folder).project_id
    assert (
        run_cli("auto", str(source), "--out", str(out), "--allow-language-mismatch")
        == 0
    )
    assert store.open_project(folder).project_id == project_id
    assert not (out / "video (2)").exists()


def test_auto_explains_old_transcript_settings(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "video.mp4"
    shutil.copyfile(recording, source)
    out = tmp_path / "out"
    monkeypatch.setattr(
        selection,
        "select_candidates",
        lambda *a, **k: selection.SelectionResult([], []),
    )
    run_cli("auto", str(source), "--out", str(out))
    folder = out / "video" / ".klipper"
    assert store.load_transcript(folder) is not None
    capsys.readouterr()
    monkeypatch.setattr(asr.MLXWhisper, "adapter_version", "fixture-old")

    def no_model(*args: object) -> None:
        raise AssertionError("the model must not be touched")

    monkeypatch.setattr(asr.MLXWhisper, "__init__", no_model)
    monkeypatch.setattr(asr, "_check_language", no_model)
    assert run_cli("auto", str(source), "--out", str(out)) == 1
    captured = capsys.readouterr()
    assert "eski bir sürümle hazırlanmış" in captured.err and "--fresh" in captured.err
    assert "devam ediliyor" not in captured.out


def _argument_words(topics: tuple[str, ...]) -> list[Token]:
    """Three short spoken arguments, ~19 s each, on the 68-second recording."""
    words: list[Token] = []
    start = 1000
    for topic in topics:
        for sentence, length in (
            (f"Şimdi {topic} konusuna gelelim.", 3000),
            (f"{topic.capitalize()} için düzen şart.", 7000),
            (f"Bu yüzden {topic} çok önemli.", 7000),
        ):
            tokens = sentence.split()
            step = length // len(tokens)
            for index, text in enumerate(tokens):
                begin = start + index * step
                words.append(
                    Token(text=text, range=Range(start_ms=begin, end_ms=begin + step))
                )
            start += length + 200
        start += 1500
    return words


@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "iki", "1000", "21474836480"])
def test_max_rejects_non_positive_or_fractional_values(
    value: str, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    for command in ("auto", "suggest", "bench"):
        with pytest.raises(SystemExit) as raised:
            run_cli(command, "x", "--max", value)
        assert raised.value.code == 2
        assert "1–999 arasında bir tam sayı" in capsys.readouterr().err


@pytest.mark.parametrize(("value", "expected"), [(None, None), ("1", 1), ("10", 10)])
def test_max_accepts_automatic_and_positive_integers(value, expected) -> None:
    from klipper.cli import build_parser

    parser = build_parser()
    for command in ("auto", "suggest", "bench"):
        argv = [command, "x", *(("--max", value) if value else ())]
        args = parser.parse_args(argv)
        assert args.maximum == expected
        assert args.sensitivity is None


def test_limit_and_order_changes_keep_edits_and_write_no_duplicates(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_model[:] = _argument_words(("uyku", "beslenme", "spor"))

    def fake_render(spec: application.render.RenderSpec, target: Path) -> Path:
        target.write_bytes(f"proof {spec.range}".encode())
        return target

    monkeypatch.setattr(application.render, "render", fake_render)
    out = tmp_path / "out"
    args = ("auto", str(recording), "--out", str(out), "--model", "m")
    assert run_cli(*args) == 0
    first = capsys.readouterr().out
    assert "Klip sayısı: Otomatik" in first
    destination = out / recording.stem
    folder = destination / ".klipper"
    videos = lambda: sorted(p.name for p in destination.glob("*.mp4"))  # noqa: E731
    assert videos() == ["c1.mp4", "c2.mp4", "c3.mp4"]
    cache = session_module.read_selection(folder)
    assert cache and cache["settings"]["maximum"] is None
    assert {entry["status"] for entry in cache["candidates"]} == {"selected"}
    assert all(entry["title"] for entry in cache["candidates"])
    # project.json keeps the v1 shape: no selection metadata in it.
    stored = json.loads((folder / "project.json").read_bytes())
    assert set(stored["candidates"][0]) == {
        "id",
        "range",
        "sentence_ids",
        "first_sentence",
        "score",
        "reasons",
        "flags",
        "origin",
    }

    # Correct a caption of the third clip by hand.
    assert (
        run_cli("edit", str(folder), "3", "--cue", "1", "--text", "Elle düzeltildi")
        == 0
    )
    capsys.readouterr()
    edited = store.open_project(folder)
    third = edited.edit.candidate_id
    assert edited.edit.cues[0].text == "Elle düzeltildi"

    # Lower the limit: the edited candidate stays, no clip is written twice.
    assert run_cli(*args, "--max", "1") == 0
    report = capsys.readouterr().out
    assert "zaten dışa aktarılmış" in report and "1 klip: 0 yeni" in report
    assert "Üst sınır nedeniyle 2 aday otomatik seçimin dışında kaldı." in report
    assert videos() == ["c1.mp4", "c2.mp4", "c3.mp4"]
    lowered = store.open_project(folder)
    assert third in {c.id for c in lowered.candidates}
    assert lowered.edit.candidate_id != third
    assert run_cli(*args, "--max", "1") == 0
    assert third in {c.id for c in store.open_project(folder).candidates}
    assert run_cli("review", str(folder), third, "--select-only") == 0
    capsys.readouterr()
    restored = store.open_project(folder)
    assert restored.edit.candidate_id == third
    assert restored.edit.cues[0].text == "Elle düzeltildi"

    # Reverse the order: matching is by render key, not by c-number.
    select = selection.select_candidates

    def reversed_order(*a, **k) -> selection.SelectionResult:
        result = select(*a, **k)
        result.candidates.reverse()
        return result

    monkeypatch.setattr(selection, "select_candidates", reversed_order)
    assert run_cli(*args) == 0
    report = capsys.readouterr().out
    assert report.count("zaten dışa aktarılmış") == 2
    # The hand-corrected third clip is a different render: one new file only.
    assert "3 klip: 1 yeni, 2 önceden vardı" in report
    assert len(videos()) == 4
    receipts = [
        json.loads(p.with_suffix(".json").read_bytes())
        for p in destination.glob("*.mp4")
    ]
    keys = [r["render_key"] for r in receipts]
    assert len(keys) == len(set(keys))


def test_render_budget_needs_confirmation_when_unattended(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from klipper.cli import session as cli_session

    mock_model[:] = _argument_words(("uyku", "beslenme", "spor"))
    monkeypatch.setattr(cli_session, "RENDER_BUDGET_S", 1)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    out = tmp_path / "out"
    args = ("auto", str(recording), "--out", str(out), "--model", "m")
    assert run_cli(*args, "--json-progress") == 1
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    budget = next(e for e in events if e.get("code") == "render_budget")
    assert budget["clips"] == 3 and "--yes" in budget["message"]
    # The desktop rebuilds the same Turkish text from the event's fields.
    limit = cli_session.RENDER_BUDGET_S // 60
    assert budget["limit_min"] == limit
    assert budget["message"].startswith(
        message("render_budget", clips=3, minutes=budget["minutes"], limit=limit)
    )
    assert not list(out.glob("*/*.mp4"))
    assert store.open_project(out / recording.stem / ".klipper").candidates

    def fake_render(spec: application.render.RenderSpec, target: Path) -> Path:
        target.write_bytes(f"proof {spec.range}".encode())
        return target

    monkeypatch.setattr(application.render, "render", fake_render)
    assert run_cli(*args, "--yes") == 0
    assert len(list(out.glob("*/*.mp4"))) == 3

    # Even with a receipt for each candidate, moving the current edit means
    # one encode is pending. The budget uses the edited interval.
    folder = out / recording.stem / ".klipper"
    edit = store.open_project(folder).edit
    start = edit.range.start_ms + 1000
    assert (
        run_cli("edit", str(folder), "--start", str(start / 1000), "--snap", "free")
        == 0
    )
    capsys.readouterr()
    edited = store.open_project(folder).edit
    assert edited.range.start_ms == start
    assert run_cli(*args, "--json-progress") == 1
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    budget = next(e for e in events if e.get("code") == "render_budget")
    assert budget["clips"] == 1
    assert budget["estimate_s"] == round(
        (edited.range.end_ms - start) / 1000 * cli_session.RENDER_FACTOR
        + cli_session.RENDER_OVERHEAD_S
    )
    destination = folder.parent
    assert len(list(destination.glob("*.mp4"))) == 3
    assert store.open_project(folder).edit == edited

    assert run_cli(*args, "--yes") == 0
    assert "3 klip: 1 yeni, 2 önceden vardı" in capsys.readouterr().out
    receipts = [json.loads(path.read_bytes()) for path in destination.glob("c*.json")]
    assert len(receipts) == 4
    assert any(
        receipt["candidate_id"] == edited.candidate_id
        and receipt["range"] == edited.range.model_dump()
        for receipt in receipts
    )
    assert run_cli(*args) == 0
    assert "3 klip: 0 yeni, 3 önceden vardı" in capsys.readouterr().out
    assert len(list(destination.glob("*.mp4"))) == 4


def test_no_argument_auto_exits_zero_without_rendering(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_model[:] = [
        Token(text=text, range=Range(start_ms=start, end_ms=start + 4000))
        for text, start in (
            ("Bugün", 1000),
            ("yürüdük.", 6000),
            ("Sonra", 12000),
            ("döndük.", 18000),
            ("Akşam", 24000),
            ("yedik.", 30000),
        )
    ]
    out = tmp_path / "out"
    assert run_cli("auto", str(recording), "--out", str(out), "--model", "m") == 0
    report = capsys.readouterr().out
    assert "0 klip üretildi" in report and "argüman bulunamadı" in report
    assert not list(out.glob("*/*.mp4"))
    assert not (out / recording.stem / ".klipper" / "cache" / "proofs").exists()


def test_resume_does_not_reuse_outputs_after_the_source_changes(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from klipper.cli import session as cli_session

    mock_model[:] = _argument_words(("uyku", "beslenme", "spor"))

    def fake_render(spec: application.render.RenderSpec, target: Path) -> Path:
        target.write_bytes(f"proof {spec.range}".encode())
        return target

    monkeypatch.setattr(application.render, "render", fake_render)
    source = tmp_path / "kaynak.mp4"
    shutil.copyfile(recording, source)
    out = tmp_path / "out"
    args = ("auto", str(source), "--out", str(out), "--model", "m", "--yes")
    assert run_cli(*args) == 0
    capsys.readouterr()
    folder = out / source.stem / ".klipper"
    project = store.open_project(folder)
    video = folder / project.source.path
    before = {p.name: p.read_bytes() for p in folder.parent.glob("c*.*")}

    # The plan still sees the original source; it changes right after.
    plan = cli_session._plan_exports

    def change_after_planning(*a, **k):
        jobs = plan(*a, **k)
        assert all(job.done is not None for job in jobs)
        with video.open("ab") as stream:
            stream.write(b"changed")
        return jobs

    monkeypatch.setattr(cli_session, "_plan_exports", change_after_planning)
    assert run_cli(*args) == 1
    captured = capsys.readouterr()
    assert "zaten dışa aktarılmış" not in captured.out
    assert "0 yeni, 0 önceden vardı, 3 başarısız" in captured.out
    assert cli_session.SOURCE_CHANGED in captured.err
    assert {p.name: p.read_bytes() for p in folder.parent.glob("c*.*")} == before


def test_resume_stops_a_clip_whose_receipt_changed_after_planning(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from klipper.cli import session as cli_session

    mock_model[:] = _argument_words(("uyku", "beslenme", "spor"))

    def fake_render(spec: application.render.RenderSpec, target: Path) -> Path:
        target.write_bytes(f"proof {spec.range}".encode())
        return target

    monkeypatch.setattr(application.render, "render", fake_render)
    out = tmp_path / "out"
    args = ("auto", str(recording), "--out", str(out), "--model", "m", "--yes")
    assert run_cli(*args) == 0
    capsys.readouterr()
    destination = out / recording.stem
    plan = cli_session._plan_exports

    def tamper_after_planning(*a, **k):
        jobs = plan(*a, **k)
        receipt = destination / "c1.json"
        data = json.loads(receipt.read_bytes())
        data["render_key"] = "0" * 64
        receipt.write_text(json.dumps(data))
        return jobs

    monkeypatch.setattr(cli_session, "_plan_exports", tamper_after_planning)
    proofs: list[object] = []
    real_proof = application.proof
    monkeypatch.setattr(
        application, "proof", lambda *a, **k: proofs.append(a) or real_proof(*a, **k)
    )
    # The changed clip was not in the confirmed budget: it must not render.
    assert run_cli(*args) == 1
    captured = capsys.readouterr()
    assert "3 klip: 0 yeni, 2 önceden vardı, 1 başarısız" in captured.out
    assert cli_session.OUTPUT_CHANGED in captured.err
    assert proofs == []


def test_reusable_rechecks_the_source_after_computing_the_key(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., int],
) -> None:
    from klipper.cli import session as cli_session

    mock_model[:] = _argument_words(("uyku", "beslenme", "spor"))
    monkeypatch.setattr(
        application.render,
        "render",
        lambda spec, target: target.write_bytes(b"proof") and target,
    )
    source = tmp_path / "kaynak.mp4"
    shutil.copyfile(recording, source)
    out = tmp_path / "out"
    assert run_cli("auto", str(source), "--out", str(out), "--model", "m", "--yes") == 0
    folder = out / source.stem / ".klipper"
    project = store.open_project(folder)
    done = folder.parent / "c1.mp4"
    prepare = application.recipe.prepare

    def change_while_keying(*a, **k):
        result = prepare(*a, **k)
        with (folder / project.source.path).open("ab") as stream:
            stream.write(b"changed")
        return result

    monkeypatch.setattr(application.recipe, "prepare", change_while_keying)
    with pytest.raises(KlipperError) as caught:
        cli_session._reusable(folder, project, done)
    assert caught.value.code == "source_changed_late"


def test_unknown_sensitivity_is_explained_in_turkish(
    run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        run_cli("suggest", "proje", "--sensitivity", "loose")
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "hassasiyet" in err and "invalid choice" not in err


def test_suggest_reports_the_selector_path_and_fallback(
    recording: Path,
    mock_model: list[Token],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deep analysis is the default; without models the CLI names the fallback."""
    from klipper.selection import models
    from klipper.selection.deep import DeepSelector

    args = ["--out", str(tmp_path), "--section", "0:00-1:08", "--use-permission"]
    assert run_cli("init", str(recording), *args) == 0
    folder = capsys.readouterr().out.strip()
    assert run_cli("transcribe", folder) == 0
    capsys.readouterr()

    assert run_cli("suggest", folder) == 0
    out = capsys.readouterr().out
    assert "Yöntem: Hızlı seçim" in out
    assert (
        "Derin analiz kullanılamadı: KLIPPER_DEEP=off ile kapatıldı; "
        "hızlı seçim kullanıldı." in out
    )
    cache = json.loads((Path(folder) / "cache" / "selection.json").read_text())
    assert cache["selector"] == "rules"
    assert cache["fallback_reason"] == "KLIPPER_DEEP=off ile kapatıldı"

    assert run_cli("suggest", folder, "--fast") == 0
    out = capsys.readouterr().out
    assert "Seçim yöntemi: Hızlı seçim." in out and "kullanılamadı" not in out

    assert run_cli("suggest", folder, "--json-progress") == 0
    (line,) = capsys.readouterr().out.splitlines()
    event = json.loads(line)
    assert event["selector"] == "rules" and "path" not in event
    assert event["fallback_reason"] == "KLIPPER_DEEP=off ile kapatıldı"

    # With (recorded) models the same command runs deep analysis.
    calls: list[str] = []

    class Replay:
        model_id = "mlx-community/Qwen3-8B-4bit"
        model_sha256 = "c" * 64

        def generate(self, system: str, user: str, *, max_tokens: int) -> str:
            calls.append(user)
            return (
                '{"ana_fikir": "Atölye için çalışmak şart.", "argumanlar": '
                '[{"baslik": "Çalışmak şart", "ozet": "Kısa.", "tur": "tez", '
                '"ilk": 1, "son": 3, "anahtar": 2}]}'
            )

        def close(self) -> None:
            pass

    monkeypatch.setattr(
        models, "resolve_engines", lambda: models.Engines(generator=Replay())
    )
    assert run_cli("suggest", folder, "--deep") == 0
    out = capsys.readouterr().out
    assert "Seçim yöntemi: Derin analiz (Qwen3-8B-4bit)." in out
    assert "Ana fikir: Atölye için çalışmak şart." in out
    assert run_cli("suggest", folder, "--max", "1") == 0
    capsys.readouterr()
    assert len(calls) == 1  # cached: a new limit does not re-run the model
    cache = json.loads((Path(folder) / "cache" / "selection.json").read_text())
    assert cache["selector"] == "deep" and cache["main_idea"]
    assert list((Path(folder) / "cache" / "deep").glob("llm-*.json"))
    assert DeepSelector.name == "deep"
