"""Correct a clip through the CLI: range, captions, approval and export names."""

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from klipper import application, asr, store
from klipper.asr.adapters import DEFAULT_MODEL, Model, Token
from klipper.cli import main
from klipper.domain import Range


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
def project(
    recording: Path,
    calls: list[str],
    tmp_path: Path,
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> Path:
    assert run_cli("init", str(recording), "--out", str(tmp_path / "out")) == 0
    folder = Path(capsys.readouterr().out.strip())
    assert run_cli("transcribe", str(folder)) == 0
    assert run_cli("suggest", str(folder)) == 0
    capsys.readouterr()
    return folder


def _json(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_range_edits_snap_and_drop_approval(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = str(project)
    assert run_cli("edit", folder, "1") == 0
    view = capsys.readouterr().out
    assert "00:00:05.000–00:00:46.000" in view and "Onay gerekli" in view
    assert store.open_project(project).edit is None  # viewing never saves

    assert run_cli("review", folder, "1", "--select-only") == 0
    proof = application.proof(project)
    application.approve(project, proof.revision)
    assert run_cli("edit", folder, "--json-progress") == 0
    assert _json(capsys)["approved"] is True

    assert run_cli("edit", folder, "--start-word", "1", "--json-progress") == 0
    data = _json(capsys)
    assert data["range"] == {"start_ms": 11000, "end_ms": 46000}
    assert data["revision"] == proof.revision + 1 and data["approved"] is False
    assert "Başlangıç cümle ortasında." in data["warnings"]
    assert store.open_project(project).edit.approved_revision is None

    for args, expected in [
        (("--start", "13.2"), 14000),  # nearest word start
        (("--start", "14.25"), 14000),  # inside a word
        (("--start", "6", "--snap", "sentence"), 5000),
        (("--start", "14.25", "--snap", "free"), 14250),
    ]:
        assert run_cli("edit", folder, *args, "--json-progress") == 0
        assert _json(capsys)["range"]["start_ms"] == expected
    assert run_cli("edit", folder, "--end-word", "-1", "--json-progress") == 0
    data = _json(capsys)
    assert data["range"]["end_ms"] == 27400
    assert any("Süre" in w for w in data["warnings"])  # 13.15 s is too short

    assert run_cli("edit", folder, "--start", "40") == 1
    assert "önce" in capsys.readouterr().err
    assert run_cli("edit", folder, "--end-word", "9", "--start-word", "-9") == 0


def test_caption_corrections_keep_the_transcript(
    project: Path,
    calls: list[str],
    run_cli: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = str(project)
    transcript = (project / "transcript.json").read_bytes()
    recognized = len(calls)
    assert recognized
    key = store.open_project(project).cache_key
    assert run_cli("review", folder, "1", "--select-only") == 0
    revision = store.open_project(project).revision

    assert run_cli("edit", folder, "--replace", "Atölyeyi", "Dükkânı") == 0
    edit = store.open_project(project).edit
    assert edit.cues and any("DÜKKÂNI" in cue.text for cue in edit.cues)
    assert run_cli("edit", folder, "--replace", "yokyok", "x") == 1
    assert "bulunamadı" in capsys.readouterr().err

    count = len(store.open_project(project).edit.cues)
    assert run_cli("edit", folder, "--cue", "1", "--merge") == 0
    cues = store.open_project(project).edit.cues
    assert len(cues) == count - 1 and cues[0].text == "NASIL BAŞLADINIZ?"
    assert run_cli("edit", folder, "--cue", "1", "--split") == 0
    cues = store.open_project(project).edit.cues
    assert (cues[0].text, cues[1].text) == ("NASIL", "BAŞLADINIZ?")
    assert cues[0].range.end_ms == cues[1].range.start_ms == 11000  # word onset
    assert run_cli("edit", folder, "--cue", "1", "--merge") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "Nasıl başladınız") == 0
    assert store.open_project(project).edit.cues[0].text == "Nasıl başladınız"
    assert run_cli("edit", folder, "--text", "x") == 1
    capsys.readouterr()

    # Captions follow a later range change without losing corrections.
    assert run_cli("edit", folder, "--end-word", "-1") == 0
    edit = store.open_project(project).edit
    assert edit.cues[0].text == "Nasıl başladınız"
    assert all(cue.range.end_ms <= 27400 for cue in edit.cues)

    assert run_cli("edit", folder, "--add-term", "Dükkân") == 0
    names = asr._user_home() / "names.txt"
    assert names.read_text(encoding="utf-8") == "Dükkân\n"
    assert run_cli("edit", folder, "--add-term", "Dükkân") == 0
    assert names.read_text(encoding="utf-8") == "Dükkân\n"

    assert run_cli("edit", folder, "--reset-captions") == 0
    final = store.open_project(project)
    assert final.edit.cues == [] and final.revision > revision
    assert (project / "transcript.json").read_bytes() == transcript
    assert final.cache_key == key
    assert len(calls) == recognized


def test_export_name_suggestion_matches_export(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = str(project)
    assert run_cli("review", folder, "1", "--select-only", "--style", "sade") == 0
    capsys.readouterr()
    assert run_cli("export", folder, "--dry-run") == 0
    first = Path(capsys.readouterr().out.strip())
    assert first.name == "c1.mp4" and first.parent == project.parent
    proof = application.proof(project)
    application.approve(project, proof.revision)
    exported = application.export(project)
    assert Path(exported.path) == first
    assert hashlib.sha256(first.read_bytes()).hexdigest() == proof.sha256
    assert run_cli("export", folder, "--dry-run") == 0
    assert Path(capsys.readouterr().out.strip()).name == "c1_2.mp4"


def test_trimmed_and_hidden_corrections_return(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    """Moving a boundary never loses corrected text; moving it back restores it."""
    folder = str(project)
    assert run_cli("review", folder, "1", "--select-only") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "Elle düzeltildi") == 0
    original = store.open_project(project).edit
    first = original.cues[0]
    assert first.text == "Elle düzeltildi" and first.range.start_ms == 5000

    raw = (project / "project.json").read_text(encoding="utf-8")
    assert "hidden_cues" not in raw  # Klipper 0.4.0 can still open this file.

    assert run_cli("edit", folder, "--start", "5.15", "--snap", "free") == 0
    trimmed = store.open_project(project).edit
    assert trimmed.cues[0].text == "Elle düzeltildi"
    assert trimmed.cues[0].range.start_ms == 5150
    assert trimmed.cues[0].range.end_ms == first.range.end_ms
    assert trimmed.hidden_cues == [first]
    assert "hidden_cues" in (project / "project.json").read_text(encoding="utf-8")

    # An untouched trimmed cue comes back whole.
    assert run_cli("edit", folder, "--start", "5", "--snap", "free") == 0
    restored = store.open_project(project).edit
    assert restored.cues == original.cues and restored.hidden_cues == []

    # Cues fully outside the range are stored, not deleted.
    assert run_cli("edit", folder, "--start", "14") == 0
    hidden = store.open_project(project).edit
    assert all(cue.range.start_ms >= 14000 for cue in hidden.cues)
    assert [cue.text for cue in hidden.hidden_cues][:1] == ["Elle düzeltildi"]
    assert run_cli("edit", folder, "--start", "5") == 0
    back = store.open_project(project).edit
    assert back.cues == original.cues and back.hidden_cues == []

    # Editing a trimmed cue makes the current text the truth: nothing is restored
    # over it and no automatic caption repeats its words.
    assert run_cli("edit", folder, "--start", "5.15", "--snap", "free") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "Kırpıkken düzeltildi") == 0
    assert store.open_project(project).edit.hidden_cues == []
    assert run_cli("edit", folder, "--start", "5", "--snap", "free") == 0
    edited = store.open_project(project).edit
    assert edited.cues[0].text == "Kırpıkken düzeltildi"
    assert edited.cues[0].range == Range(start_ms=5150, end_ms=first.range.end_ms)
    assert edited.cues[1:] == original.cues[1:] and edited.hidden_cues == []

    # Saving the same text is not a correction.
    revision = store.open_project(project).revision
    assert (
        run_cli(
            "edit",
            folder,
            "--cue",
            "1",
            "--text",
            "Kırpıkken düzeltildi",
            "--json-progress",
        )
        == 0
    )
    data = _json(capsys)
    assert data["changed"] is False and data["revision"] == revision
    assert store.open_project(project).revision == revision


def test_commands_pinned_to_candidate_and_revision(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    """A screen showing an older revision or another candidate is rejected."""
    folder = str(project)
    current = store.open_project(project)
    answer = current.candidates[0].model_copy(
        update={
            "id": "answer",
            "origin": "manuel",
            "range": Range(start_ms=14000, end_ms=46000),
        }
    )
    current.candidates.append(answer)
    store.save_project(project, current)
    assert run_cli("review", folder, "1", "--select-only") == 0
    first = store.open_project(project)
    candidate = first.candidates[0].id
    proof = application.proof(
        project, candidate=candidate, expected_revision=first.revision
    )
    application.approve(project, proof.revision, candidate=candidate)
    stale = str(first.revision)

    # Someone selects and approves another candidate elsewhere.
    assert run_cli("review", folder, "answer", "--select-only") == 0
    other = application.proof(project)
    application.approve(project, other.revision)
    capsys.readouterr()

    for args in (
        ("export", folder, "--candidate", candidate),
        ("export", folder, "--expect-revision", stale),
        ("proof", folder, "--quick", "--candidate", candidate),
        (
            "approve",
            folder,
            "--candidate",
            candidate,
            "--revision",
            str(other.revision),
        ),
        ("edit", folder, "1", "--cue", "1", "--text", "x", "--expect-revision", stale),
    ):
        assert run_cli(*args) == 1, args
        assert "başka yerde değişti" in capsys.readouterr().err
    assert store.open_project(project).revision == other.revision
    assert not store.open_project(project).exports

    revision = str(other.revision)
    assert (
        run_cli(
            "export", folder, "--candidate", "answer", "--expect-revision", revision
        )
        == 0
    )
    assert store.open_project(project).exports


def test_merge_after_trim_is_kept_when_the_boundary_returns(
    project: Path, run_cli: Callable[..., int]
) -> None:
    """The reviewer's case: trim, merge with the next cue, then move back."""
    folder = str(project)
    assert run_cli("review", folder, "1", "--select-only") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "Elle düzeltildi") == 0
    original = store.open_project(project).edit.cues
    assert run_cli("edit", folder, "--start", "5.15", "--snap", "free") == 0
    assert run_cli("edit", folder, "--cue", "1", "--merge") == 0
    merged = store.open_project(project).edit
    assert merged.cues[0].text.split() == [
        "Elle",
        "düzeltildi",
        *original[1].text.split(),
    ]
    assert merged.hidden_cues == []
    assert run_cli("edit", folder, "--start", "5", "--snap", "free") == 0
    back = store.open_project(project).edit
    assert back.cues[0] == merged.cues[0]
    assert back.cues[0].range == Range(start_ms=5150, end_ms=original[1].range.end_ms)
    assert back.cues[1:] == original[2:]


def test_unchanged_automatic_caption_is_not_a_correction(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = str(project)
    assert run_cli("review", folder, "1", "--select-only") == 0
    proof = application.proof(project)
    application.approve(project, proof.revision)
    capsys.readouterr()
    assert run_cli("edit", folder, "--json-progress") == 0
    text = _json(capsys)["cues"][0]["text"]
    assert run_cli("edit", folder, "--cue", "1", "--text", text, "--json-progress") == 0
    data = _json(capsys)
    assert data["changed"] is False and data["approved"] is True
    current = store.open_project(project)
    assert current.revision == proof.revision and current.edit.cues == []


def test_review_selection_pinned_to_revision(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = str(project)
    assert run_cli("review", folder, "1", "--select-only", "--json-progress") == 0
    revision = _json(capsys)["revision"]
    assert run_cli("edit", folder, "--style", "sade") == 0
    capsys.readouterr()
    args = ("review", folder, "1", "--select-only", "--expect-revision", str(revision))
    assert run_cli(*args) == 1
    assert "başka yerde değişti" in capsys.readouterr().err
    assert run_cli(*args[:-1], str(revision + 1)) == 0


def test_question_toggle_keeps_corrections(
    project: Path, run_cli: Callable[..., int]
) -> None:
    """Including or dropping the question moves the range like a boundary edit."""
    folder = str(project)
    current = store.open_project(project)
    answer = current.candidates[0].model_copy(
        update={
            "id": "answer",
            "origin": "manuel",
            "range": Range(start_ms=14000, end_ms=46000),
            "sentence_ids": ["s2"],
        }
    )
    current.candidates.append(answer)
    store.save_project(project, current)
    assert run_cli("review", folder, "answer", "--select-only") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "Elle") == 0
    assert run_cli("edit", folder, "--start", "18") == 0
    assert run_cli("edit", folder, "--cue", "1", "--text", "İkinci elle") == 0
    stored = store.open_project(project).edit
    assert [cue.text for cue in stored.hidden_cues] == ["Elle"]

    assert (
        run_cli("review", folder, "answer", "--select-only", "--include-question") == 0
    )
    wide = store.open_project(project).edit
    assert wide.range == Range(start_ms=5000, end_ms=46000)
    texts = [cue.text for cue in wide.cues]
    assert "Elle" in texts and "İkinci elle" in texts
    assert texts.index("Elle") < texts.index("İkinci elle")

    assert (
        run_cli("review", folder, "answer", "--select-only", "--no-include-question")
        == 0
    )
    narrow = store.open_project(project).edit
    assert narrow.range == answer.range
    assert [cue.text for cue in narrow.cues][:2] == ["Elle", "İkinci elle"]


def test_legacy_edited_candidate_survives_repeated_selection(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    before = store.open_project(project)
    legacy = before.candidates[0].model_copy(update={"id": "legacy-candidate"})
    store.save_project(project, before.model_copy(update={"candidates": [legacy]}))
    folder = str(project)
    assert run_cli("edit", folder, legacy.id, "--start", "6", "--snap", "free") == 0
    for _ in range(2):
        assert run_cli("suggest", folder, "--max", "1") == 0
        assert legacy.id in capsys.readouterr().out
        assert run_cli("review", folder, "1", "--select-only") == 0
    assert run_cli("review", folder, legacy.id, "--select-only") == 0
    resumed = store.open_project(project)
    assert resumed.edit.candidate_id == legacy.id
    assert resumed.edit.range.start_ms == 6000


def test_hard_duration_limit_on_edit_restore_and_render(
    project: Path, run_cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    from klipper.application import session

    before = store.open_project(project)
    source = before.source.model_copy(
        update={"duration_ms": 200_000, "section": Range(start_ms=0, end_ms=200_000)}
    )
    store.save_project(project, before.model_copy(update={"source": source}))
    candidate = before.candidates[0]
    folder = str(project)
    assert run_cli("edit", folder, candidate.id, "--end", "185", "--snap", "free") == 0
    at_limit = store.open_project(project)
    assert at_limit.edit.range == Range(start_ms=5_000, end_ms=185_000)
    assert run_cli("edit", folder, "--end", "185.001", "--snap", "free") == 1
    assert "180 saniye" in capsys.readouterr().err
    assert store.open_project(project) == at_limit

    invalid = at_limit.edit.model_copy(
        update={"range": Range(start_ms=5_000, end_ms=185_001)}
    )
    store.save_project(project, at_limit.model_copy(update={"edit": invalid}))
    with pytest.raises(ValueError, match="180 saniye"):
        application.proof(project, quick=True)
    with pytest.raises(ValueError, match="180 saniye"):
        application.proof(project)
    with pytest.raises(ValueError, match="180 saniye"):
        application.export(project)

    current = store.open_project(project)
    store.save_project(project, current.model_copy(update={"edit": None}))
    parked = session._parked(project, candidate.id)
    parked.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(parked, invalid)
    assert run_cli("review", folder, candidate.id, "--select-only") == 1
    assert "180 saniye" in capsys.readouterr().err
    with pytest.raises(ValueError, match="180 saniye"):
        session.select_edit(project, candidate)
    assert store.open_project(project).edit is None
    assert run_cli("edit", folder, candidate.id, "--end", "185", "--snap", "free") == 0
