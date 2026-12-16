"""Exercise offline transcription with synthetic audio and deterministic words."""

import json
import os
import socket
import subprocess
import sys
import wave
from array import array
from pathlib import Path
from types import SimpleNamespace

import pytest

from klipper import asr, store
from klipper.asr import adapters
from klipper.asr.adapters import MLXWhisper, Model, Token
from klipper.cli import main
from klipper.domain import Annotation, Project, Range


def token(start: int, end: int, text: str) -> Token:
    return Token(range=Range(start_ms=start, end_ms=end), text=text)


class FakeAdapter:
    """Replay one list of relative timestamps per recognition call."""

    model = Model("fake", "fixture", {"weights": "a" * 64})
    engine_version = "1"
    adapter_version = "fake/1"

    def __init__(self, *responses: list[Token]) -> None:
        self.responses = iter(responses)
        self.prompts: list[str] = []

    def detect_language(self, wav: Path) -> tuple[str, float]:
        return "tr", 0.99

    def recognize(
        self, wav: Path, *, language: str, initial_prompt: str
    ) -> list[Token]:
        assert language == "tr"
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        self.prompts.append(initial_prompt)
        return next(self.responses)


@pytest.fixture(autouse=True)
def no_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    def forbidden(*args: object) -> None:
        pytest.fail("Unexpected network attempt")

    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "user"))
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    if not request.node.get_closest_marker("m2"):
        monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(key, "0")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    data = json.loads((Path(__file__).parents[1] / "fixtures/project.json").read_text())
    data.update(cache_key=None, annotations=[], candidates=[], edit=None)
    store.save_project(tmp_path, Project.model_validate_json(json.dumps(data)))
    return tmp_path


def test_resume_and_boundaries(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = store.open_project(folder)
    project.source.duration_ms = 650000
    project.source.section = Range(start_ms=1000, end_ms=611000)
    store.save_project(folder, project)
    (folder / "names.txt").write_text("İpek\nAnkara\nİpek\n")
    calls = []

    def extract(source: Path, track: int, window: Range, wav: Path) -> None:
        assert track == 1 and source == folder / "synthetic.mp4"
        calls.append((window.start_ms, window.end_ms))

    monkeypatch.setattr(asr, "_check_language", lambda *args: None)
    monkeypatch.setattr(asr, "_extract", extract)
    first = FakeAdapter([token(299000, 299500, "Bugün"), token(299800, 300100, "İpek")])
    with pytest.raises(asr.Cancelled):
        asr.transcribe(folder, first, cancelled=lambda: bool(first.prompts))
    assert not (folder / "transcript.json").exists()
    second = FakeAdapter(
        [
            token(4000, 4500, "Bugün"),
            token(4900, 5200, "İpek"),
            token(5300, 5500, "geldi."),
            token(304900, 305100, "Tam"),
            token(305200, 305400, "zamanında!"),
        ],
        [
            token(4900, 5100, "Tam"),
            token(5200, 5400, "zamanında!"),
            token(5600, 5700, "Ama"),
        ],
    )
    events = []
    doc = asr.transcribe(folder, second, progress=events.append)
    assert calls == [(1000, 306000), (296000, 606000), (596000, 611000)]
    assert first.prompts + second.prompts == ["İpek, Ankara"] * 3
    assert [e.cached for e in events] == [True, False, False]
    assert [w.text for w in doc.words] == [
        "Bugün",
        "İpek",
        "geldi.",
        "Tam",
        "zamanında!",
        "Ama",
    ]
    assert doc.words[3].range.start_ms == 600900
    assert doc.sentences[0].text == "Bugün İpek geldi."
    assert doc.sentences[0].word_ids == ["w1", "w2", "w3"]
    assert [s.complete for s in doc.sentences] == [True, True, False]
    assert store.load_transcript(folder) == doc
    assert asr.transcribe(folder, FakeAdapter()) == doc
    assert len(calls) == 3
    (folder / "names.txt").write_text("Yeni")
    with pytest.raises(store.ImmutableTranscriptError):
        asr.transcribe(folder, FakeAdapter())
    assert store.load_transcript(folder) == doc


def test_drift_into_opposite_cores() -> None:
    chunks = [
        (Range(start_ms=0, end_ms=300000), [token(299900, 300200, "evet")]),
        (
            Range(start_ms=300000, end_ms=310000),
            [token(299800, 300100, "evet"), token(300300, 300500, "evet")],
        ),
    ]
    assert [w.text for w in asr.merge(chunks)] == ["evet", "evet"]


def test_missing_model(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["klipper", "transcribe", str(folder), "--json-progress"]
    )
    assert main() == 1
    captured = capsys.readouterr()
    assert "hf download mlx-community/whisper-large-v3-turbo" in captured.err
    assert not captured.out
    assert os.environ["HF_HUB_OFFLINE"] == "1"


def test_cli_snapshot_and_audio(
    folder: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = store.open_project(folder)
    project.source.path = str(sample_video)
    store.save_project(folder, project)
    repo = folder / "hub/models--mlx-community--whisper-large-v3-turbo"
    revision = "b" * 40
    snapshot = repo / "snapshots" / revision
    snapshot.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs/main").write_text(revision)
    (snapshot / "config.json").write_text("{}")
    (snapshot / "weights.safetensors").write_bytes(b"fixture")
    monkeypatch.setattr(adapters, "version", lambda package: "0.4")
    calls = []

    def decode(wav: str, **options: object) -> dict:
        calls.append(options)
        assert options["path_or_hf_repo"] == str(snapshot)
        assert options["task"] == "transcribe"
        assert options["condition_on_previous_text"] is False
        assert options["compression_ratio_threshold"] == 2.4
        assert options["logprob_threshold"] == -1.0
        assert options["no_speech_threshold"] == 0.6
        assert options["hallucination_silence_threshold"] == 2.0
        assert options["language"] == "tr" and options["word_timestamps"] is True
        with wave.open(wav) as audio:
            assert audio.getframerate() == 16000
            assert audio.getnchannels() == 1
            assert audio.getsampwidth() == 2
            assert audio.getnframes() == 64000
        return {
            "segments": [{"words": [{"start": 0.12, "end": 0.56, "word": " Merhaba!"}]}]
        }

    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=decode))
    monkeypatch.setattr(MLXWhisper, "detect_language", lambda self, wav: ("tr", 0.95))
    monkeypatch.setattr(
        sys, "argv", ["klipper", "transcribe", str(folder), "--json-progress"]
    )
    for cached in (False, True):
        assert main() == 0
        assert json.loads(capsys.readouterr().out) == dict(
            completed=1, total=1, cached=cached
        )
    assert len(calls) == 1
    doc = store.load_transcript(folder)
    assert doc and doc.words[0].range == Range(start_ms=120, end_ms=560)
    manifest = json.loads(
        (folder / "cache" / doc.cache_key / "manifest.json").read_text()
    )
    assert manifest["revision"] == revision
    assert adapters.digest(manifest) == doc.model_sha256


@pytest.mark.m2
def test_real_mlx(folder: Path, sample_video: Path) -> None:
    project = store.open_project(folder)
    project.source.path = str(sample_video)
    store.save_project(folder, project)
    doc = asr.transcribe(folder, MLXWhisper(), allow_language_mismatch=True)
    assert doc.model_id == adapters.DEFAULT_MODEL
    assert store.load_transcript(folder) == doc


def test_multiple_overlapping_words() -> None:
    chunks = [
        (
            Range(start_ms=0, end_ms=300000),
            [token(299650, 300050, "bir"), token(299850, 300100, "iki")],
        ),
        (
            Range(start_ms=300000, end_ms=310000),
            [token(299900, 300150, "bir"), token(299950, 300350, "iki.")],
        ),
    ]
    assert [w.text for w in asr.merge(chunks)] == ["bir", "iki."]


def test_cache_inputs(folder: Path) -> None:
    project = store.open_project(folder)
    adapter = FakeAdapter()

    def key() -> str:
        return asr.cache_key(project, adapter, "tr", "")

    base = key()
    project.revision += 1
    project.permission.note = "Edited"
    assert key() == base
    assert asr.cache_key(project, adapter, "en", "") != base
    assert asr.cache_key(project, adapter, "tr", "Name") != base
    keys = {base}
    project.source.audio_index += 1
    keys.add(key())
    project.source.section.start_ms += 1
    keys.add(key())
    project.source_sha256 = "b" * 64
    keys.add(key())
    adapter.adapter_version = "fake/2"
    keys.add(key())
    adapter.engine_version = "2"
    keys.add(key())
    adapter.model = Model("fake", "new", {"weights": "b" * 64})
    keys.add(key())
    assert len(keys) == 7


@pytest.mark.parametrize("start", [0, 200, 700])
def test_delayed_audio_clock(folder: Path, ffmpeg: Path, start: int) -> None:
    """Measure real PCM onsets both before and after the audio stream starts."""
    project = store.open_project(folder)
    project.source.path = "delayed.mkv"
    project.source.section = Range(start_ms=start, end_ms=2000)
    store.save_project(folder, project)
    subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=64x64:d=2",
            "-itsoffset",
            "0.480",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=1.5:sample_rate=48000,volume=0:enable='between(t,0.1,0.9)'",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(folder / project.source.path),
        ],
        check=True,
    )

    class BeepAdapter(FakeAdapter):
        def recognize(
            self, wav: Path, *, language: str, initial_prompt: str
        ) -> list[Token]:
            with wave.open(str(wav)) as audio:
                samples = array("h", audio.readframes(audio.getnframes()))
                first = next(i for i, v in enumerate(samples) if abs(v) > 1000)
                ms = round(first * 1000 / audio.getframerate())
                return [token(ms, ms + 50, "Beep.")]

    doc = asr.transcribe(folder, BeepAdapter())
    assert doc.words[0].range.start_ms == pytest.approx(
        480 if start < 480 else 1380, abs=40
    )


def test_force_dictionary(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path(os.environ["KLIPPER_HOME"])
    home.mkdir()
    names = home / "names.txt"
    names.write_text("İpek\nOrtak\n")
    (folder / "names.txt").write_text("Ortak\nProje\n")
    monkeypatch.setattr(asr, "_check_language", lambda *args: None)
    monkeypatch.setattr(asr, "_extract", lambda *args: None)
    fake = FakeAdapter([token(0, 100, "Old.")], [token(0, 120, "New.")])
    monkeypatch.setattr(asr, "MLXWhisper", lambda: fake)
    old = asr.transcribe(folder)
    project = store.open_project(folder)

    project.annotations.append(Annotation(sentence_id="s1", speaker="konuk", topics=[]))
    project = store.save_project(folder, project)
    names.write_text("Kayra\nOrtak\n")
    monkeypatch.setattr(sys, "argv", ["klipper", "transcribe", str(folder)])
    assert main() == 1
    assert store.load_transcript(folder) == old
    monkeypatch.setattr(sys, "argv", ["klipper", "transcribe", "--force", str(folder)])
    assert main() == 0
    new = store.load_transcript(folder)
    assert new and new.cache_key != old.cache_key and new.words[0].text == "New."
    assert asr.transcribe(folder) == new
    assert fake.prompts == ["İpek, Ortak, Proje", "Kayra, Ortak, Proje"]
    archive = folder / "history" / f"revision-{project.revision}"
    assert store.open_project(archive) == project
    assert store.load_transcript(archive) == old
    updated = store.open_project(folder)
    assert not updated.annotations and updated.revision == project.revision + 1


def test_force_failure_keeps_project(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(asr, "_check_language", lambda *args: None)
    monkeypatch.setattr(asr, "_extract", lambda *args: None)
    old = asr.transcribe(folder, FakeAdapter([token(0, 100, "Old.")]))
    project = store.open_project(folder)
    write = store._write_atomic

    def fail_project(path: Path, document: object) -> None:
        if path.name == "project.json":
            raise OSError("Disk full")
        write(path, document)

    monkeypatch.setattr(store, "_write_atomic", fail_project)
    with pytest.raises(OSError, match="Disk full"):
        asr.transcribe(folder, FakeAdapter([token(0, 100, "New.")]), force=True)
    assert store.open_project(folder) == project
    assert store.load_transcript(folder) == old


def test_user_dictionary_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("KLIPPER_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert asr._user_home() == tmp_path / "Library/Application Support/Klipper"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert asr._user_home() == tmp_path / "xdg/klipper"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert asr._user_home() == tmp_path / ".config/klipper"


def test_language_gate_skips_leading_silence_and_keeps_cache_identity(
    folder: Path, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = store.open_project(folder)
    project.source.path = str(sample_video)
    store.save_project(folder, project)
    adapter = FakeAdapter([token(2000, 2150, "Ses.")])
    probability = 0.5

    def detect(wav: Path) -> tuple[str, float]:
        with wave.open(str(wav)) as audio:
            # The first beep starts at 2 s, and the project ends at 4 s.
            assert audio.getnframes() / audio.getframerate() == pytest.approx(
                2, abs=0.15
            )
            assert max(array("h", audio.readframes(3200))) > 1000
        return "en", probability

    monkeypatch.setattr(adapter, "detect_language", detect)
    with pytest.raises(ValueError, match="algılanan: en, %50"):
        asr.transcribe(folder, adapter)
    assert not adapter.prompts and not (folder / "cache").exists()
    probability = 0.49
    doc = asr.transcribe(folder, adapter)
    assert doc == asr.transcribe(folder, adapter, allow_language_mismatch=True)
    assert len(adapter.prompts) == 1


def test_mlx_detection_and_adapter_cache_version(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise MLX integration without importing the optional native package."""
    model = SimpleNamespace(
        is_multilingual=True,
        dims=SimpleNamespace(n_mels=128),
        detect_language=lambda mel: (None, {"tr": 0.07, "en": 0.93}),
    )

    def load(path: str, dtype: str) -> object:
        assert path == str(folder) and dtype == "fp16"
        return model

    core = SimpleNamespace(float16="fp16")
    monkeypatch.setitem(sys.modules, "mlx", SimpleNamespace(core=core))
    monkeypatch.setitem(sys.modules, "mlx.core", core)
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace())
    monkeypatch.setitem(
        sys.modules,
        "mlx_whisper.transcribe",
        SimpleNamespace(ModelHolder=SimpleNamespace(get_model=load)),
    )
    monkeypatch.setitem(
        sys.modules,
        "mlx_whisper.audio",
        SimpleNamespace(
            N_FRAMES=3000,
            N_SAMPLES=480000,
            log_mel_spectrogram=lambda wav, n_mels, padding: object(),
            pad_or_trim=lambda mel, size, axis: SimpleNamespace(
                astype=lambda dtype: mel
            ),
        ),
    )
    monkeypatch.setattr(adapters, "_snapshot", lambda name: (folder, FakeAdapter.model))
    monkeypatch.setattr(adapters, "version", lambda name: "fixture")
    adapter = MLXWhisper()
    assert adapter.detect_language(folder / "input.wav") == ("en", 0.93)
    project = store.open_project(folder)
    key = asr.cache_key(project, adapter, "tr", "")
    adapter.adapter_version = "mlx-whisper/1"
    assert key != asr.cache_key(project, adapter, "tr", "")
