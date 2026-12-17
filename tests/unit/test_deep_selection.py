"""Deep analysis with recorded model outputs (record/replay; no model in CI).

``tests/fixtures/deep`` holds real Qwen3 outputs for the sleep monologue
fixture: the raw LLM answer and the sentence embeddings. Re-record them on
Apple Silicon with ``KLIPPER_RECORD_DEEP=1 uv run pytest -m m2 -k record``.
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Sequence
from itertools import combinations
from pathlib import Path

import numpy as np
import pytest

from klipper.domain import Annotation, Transcript
from klipper.selection import (
    MAX_CLIP_MS,
    MIN_CLIP_MS,
    THRESHOLDS,
    select_candidates,
)
from klipper.selection import models as deep_models
from klipper.selection.deep import (
    MAX_ARGUMENTS,
    PROMPT_VERSION,
    SYSTEM,
    DeepSelector,
    InvalidOutput,
    build_prompt,
    parse_output,
    segments,
)
from klipper.selection.models import DeepUnavailable, Engines
from klipper.selection.pipeline import fallback_message, path_message, select

FIXTURES = Path(__file__).parents[1] / "fixtures"
DEEP = FIXTURES / "deep"
RECORDED_LLM = DEEP / "uyku_qwen3-8b.json"
RECORDED_EMB = DEEP / "uyku_embedding.npy"


def transcript() -> Transcript:
    return Transcript.model_validate_json(
        (FIXTURES / "monolog_uyku_transcript.json").read_bytes()
    )


class Replay:
    """A generator that returns a recorded answer and counts calls."""

    model_id = "mlx-community/Qwen3-8B-4bit"

    def __init__(self, raw: str, sha: str = "c" * 64) -> None:
        self.raw = raw
        self.model_sha256 = sha
        self.calls = 0
        self.closed = 0

    def generate(self, system: str, user: str, *, max_tokens: int) -> str:
        self.calls += 1
        assert system == SYSTEM and user.startswith(build_prompt([])[:40])
        return self.raw

    def close(self) -> None:
        self.closed += 1


class Failing(Replay):
    def __init__(self, error: BaseException) -> None:
        super().__init__("")
        self.error = error

    def generate(self, system: str, user: str, *, max_tokens: int) -> str:
        self.calls += 1
        raise self.error


class RecordedEmbedder:
    """Replays recorded sentence embeddings (rows follow the transcript)."""

    model_id = "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ"
    model_sha256 = "d" * 64

    def __init__(self) -> None:
        self.matrix = np.load(RECORDED_EMB).astype(np.float32)
        self.calls = 0

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        self.calls += 1
        assert len(texts) == len(self.matrix)
        return self.matrix

    def close(self) -> None:
        pass


def recorded_raw() -> str:
    data = json.loads(RECORDED_LLM.read_text("utf-8"))
    assert data["prompt_version"] == PROMPT_VERSION
    return data["raw"]


# Validation and repair --------------------------------------------------


def test_parse_valid_output_converts_to_zero_based_indexes() -> None:
    raw = json.dumps(
        {
            "ana_fikir": "Uyku telafi edilemez.",
            "argumanlar": [
                {
                    "baslik": "Hafta sonu telafi olmaz",
                    "ozet": "Kısa.",
                    "tur": "tez",
                    "ilk": 2,
                    "son": 6,
                    "anahtar": 4,
                },
                {
                    "baslik": "Hikâye",
                    "tur": "anekdot",
                    "ilk": 8,
                    "son": 12,
                    "anahtar": 9,
                },
            ],
        },
        ensure_ascii=False,
    )
    parsed = parse_output(raw, 20)
    assert parsed.main_idea == "Uyku telafi edilemez."
    assert not parsed.repaired and not parsed.problems
    first, second = parsed.arguments
    assert (first.first, first.last, first.key, first.kind) == (1, 5, 3, "tez")
    assert (second.key, second.kind, second.summary) == (8, "anekdot", "")


def test_parse_strips_thinking_and_fences_and_accepts_numeric_strings() -> None:
    raw = (
        '<think>plan</think>\n```json\n{"argumanlar": [{"ilk": "3", "son": "5",'
        ' "anahtar": "4", "baslik": "x"}]}\n```\nek metin'
    )
    (argument,) = parse_output(raw, 10).arguments
    assert (argument.first, argument.last, argument.key) == (2, 4, 3)


def test_parse_repairs_truncated_json_after_last_whole_argument() -> None:
    raw = (
        '{"ana_fikir": "a", "argumanlar": [{"ilk": 1, "son": 4, "anahtar": 2},'
        ' {"ilk": 6, "son": 9, "anahtar": 7}, {"ilk": 11, "son'
    )
    parsed = parse_output(raw, 20)
    assert parsed.repaired
    assert [(a.first, a.last) for a in parsed.arguments] == [(0, 3), (5, 8)]


def test_parse_drops_invalid_ranges_duplicates_and_bad_keys() -> None:
    items = [
        {"ilk": 0, "son": 3, "anahtar": 1},  # out of range (1-based)
        {"ilk": 5, "son": 2, "anahtar": 3},  # reversed
        {"ilk": 4, "son": 30, "anahtar": 5},  # beyond the transcript
        {"ilk": 2, "son": 6, "anahtar": 9},  # key outside: kept, key dropped
        {"ilk": 2, "son": 6, "anahtar": 3},  # duplicate range
        {"ilk": True, "son": 4},  # booleans are not numbers
        "metin",
    ]
    parsed = parse_output(json.dumps({"argumanlar": items}), 20)
    assert [(a.first, a.last, a.key) for a in parsed.arguments] == [(1, 5, None)]
    assert len(parsed.problems) == 7  # six dropped, one key cleared


def test_parse_caps_runaway_lists() -> None:
    items = [{"ilk": i, "son": i, "anahtar": i} for i in range(1, 200)]
    parsed = parse_output(json.dumps({"argumanlar": items}), 500)
    assert len(parsed.arguments) == MAX_ARGUMENTS
    assert parsed.problems[0].startswith("199 madde")


def test_parse_accepts_an_empty_list_as_no_arguments() -> None:
    parsed = parse_output('{"ana_fikir": "", "argumanlar": []}', 5)
    assert parsed.arguments == [] and parsed.main_idea is None


@pytest.mark.parametrize(
    "raw",
    ["", "Üzgünüm, yardımcı olamam.", '{"ana_fikir": "x"}', '{"argumanlar": 3}', "{{{"],
)
def test_parse_rejects_unrecoverable_output(raw: str) -> None:
    with pytest.raises(InvalidOutput):
        parse_output(raw, 10)


def test_semantic_segments_split_at_topic_changes() -> None:
    rng = np.random.default_rng(0)
    topics = rng.normal(size=(3, 16))
    rows = np.concatenate(
        [topics[t] + 0.05 * rng.normal(size=(20, 16)) for t in range(3)]
    )
    rows /= np.linalg.norm(rows, axis=1, keepdims=True)
    assert segments(rows, list(range(60))) == [(0, 20), (20, 40), (40, 60)]
    assert segments(rows[:10], list(range(10))) == [(0, 10)]


# Replayed selection ------------------------------------------------------


def test_replayed_deep_selection_follows_the_shared_contract(tmp_path: Path) -> None:
    generator, embedder = Replay(recorded_raw()), RecordedEmbedder()
    selector = DeepSelector(generator, embedder, cache_dir=tmp_path)
    result = selector.select(transcript())
    assert result.path == "deep" and result.main_idea
    assert result.candidates, result.elimination_reasons
    assert result.threshold == THRESHOLDS["deep"]["balanced"]
    candidates = result.candidates
    assert candidates == sorted(candidates, key=lambda c: c.range.start_ms)
    for left, right in combinations(candidates, 2):
        assert set(left.sentence_ids).isdisjoint(right.sentence_ids)
    for candidate in candidates:
        assert MIN_CLIP_MS <= candidate.range.end_ms - candidate.range.start_ms
        assert candidate.range.end_ms - candidate.range.start_ms <= MAX_CLIP_MS
        assert candidate.score >= result.threshold
        assert candidate.reasons[1].startswith("Anahtar cümle: “")
        assert candidate.reasons[2].startswith("Derin analiz: “")
        detail = result.details[candidate.id]
        assert detail.path == "deep" and detail.key_sentence
        assert detail.suggested_title and detail.summary
        # The default title is the speaker's own sentence, not the model's.
        assert detail.key_sentence.startswith(detail.title.rstrip("…"))
    assert (generator.calls, embedder.calls) == (1, 1)


def test_maximum_and_sensitivity_apply_to_the_deep_path(tmp_path: Path) -> None:
    selector = DeepSelector(Replay(recorded_raw()), RecordedEmbedder(), tmp_path)
    automatic = selector.select(transcript(), sensitivity="generous")
    capped = selector.select(transcript(), maximum=1, sensitivity="generous")
    assert len(capped.candidates) == 1
    assert len(capped.over_limit) == len(automatic.candidates) - 1
    selective = selector.select(transcript(), sensitivity="selective")
    assert len(selective.candidates) <= len(automatic.candidates)
    assert all(c.score >= THRESHOLDS["deep"]["selective"] for c in selective.candidates)


def test_cache_skips_the_models_until_the_content_changes(tmp_path: Path) -> None:
    generator, embedder = Replay(recorded_raw()), RecordedEmbedder()
    first = DeepSelector(generator, embedder, tmp_path).select(transcript())
    again = DeepSelector(generator, embedder, tmp_path)
    repeated = again.select(transcript(), maximum=2)
    assert (generator.calls, embedder.calls) == (1, 1)
    assert again.timings.llm_cached and again.timings.embedding_cached
    assert again.timings.llm_s == 0
    assert [c.id for c in repeated.candidates] == [
        c.id for c in first.candidates if c in repeated.candidates
    ]
    # A corrected sentence changes what the model reads: run it again.
    source = transcript()
    corrected = [
        Annotation(
            sentence_id=source.sentences[2].id,
            speaker="bilinmiyor",
            corrected_text="Birçok kişi hafta sonu uykusunu telafi edeceğini sanıyor.",
            topics=[],
        )
    ]
    DeepSelector(generator, embedder, tmp_path).select(source, corrected)
    assert (generator.calls, embedder.calls) == (2, 2)
    # Another model revision is a different cache entry too.
    other = Replay(recorded_raw(), sha="e" * 64)
    DeepSelector(other, embedder, tmp_path).select(source)
    assert other.calls == 1


def test_deep_analysis_makes_no_network_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("network access during analysis")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    result = DeepSelector(Replay(recorded_raw()), RecordedEmbedder(), tmp_path).select(
        transcript()
    )
    assert result.candidates


def test_argument_free_answer_produces_no_clips(tmp_path: Path) -> None:
    raw = '{"ana_fikir": "Müzik.", "argumanlar": []}'
    result = DeepSelector(Replay(raw), None, tmp_path).select(transcript())
    assert result.candidates == [] and result.path == "deep"
    assert "argüman bulamadı" in result.elimination_reasons[-1]


# Fallback scenarios (D acceptance for package 17) --------------------------


def engines(**kwargs: object):  # noqa: ANN201
    return lambda: Engines(**kwargs)  # type: ignore[arg-type]


def test_no_models_falls_back_to_rules_and_says_why(tmp_path: Path) -> None:
    result = select(
        transcript(),
        cache_dir=tmp_path,
        engines=engines(
            problem=DeepUnavailable("deep_model_missing", model="Qwen3 8B (4-bit)")
        ),
    )
    expected = select_candidates(transcript())
    assert result.path == "rules" and result.engines == ()
    assert [c.id for c in result.candidates] == [c.id for c in expected.candidates]
    reason = "Qwen3 8B (4-bit) indirilmemiş (`klipper doctor --download-models`)"
    assert path_message(result) == fallback_message(reason)
    assert result.fallback_code == "deep_model_missing"
    assert path_message(result).startswith("Derin analiz kullanılamadı: ")
    assert path_message(result).endswith("; hızlı seçim kullanıldı.")


def test_embedding_only_runs_rules_with_embedding_dedup(tmp_path: Path) -> None:
    embedder = RecordedEmbedder()
    result = select(
        transcript(),
        cache_dir=tmp_path,
        engines=engines(
            embedder=embedder, problem=DeepUnavailable("deep_memory", gb=4)
        ),
    )
    assert result.path == "rules" and embedder.calls == 1
    assert result.engines == ("Qwen3-Embedding-0.6B-4bit-DWQ",)
    assert result.fallback_reason == "bellek yetersiz (4 GB; en az 8 GB gerekir)"
    plain = select_candidates(transcript())
    assert {c.id for c in result.candidates} <= {c.id for c in plain.candidates}


def test_both_models_run_the_deep_path(tmp_path: Path) -> None:
    result = select(
        transcript(),
        cache_dir=tmp_path,
        engines=engines(generator=Replay(recorded_raw()), embedder=RecordedEmbedder()),
    )
    assert result.path == "deep" and result.fallback_reason is None
    assert result.engines == ("Qwen3-8B-4bit", "Qwen3-Embedding-0.6B-4bit-DWQ")
    assert path_message(result).startswith("Seçim yöntemi: Derin analiz (")


def test_deep_off_never_resolves_models(tmp_path: Path) -> None:
    def forbidden() -> Engines:
        raise AssertionError("models resolved with deep analysis off")

    result = select(transcript(), deep=False, cache_dir=tmp_path, engines=forbidden)
    assert result.path == "rules" and result.fallback_reason is None
    assert path_message(result) == "Seçim yöntemi: Hızlı seçim."


@pytest.mark.parametrize(
    ("generator", "reason"),
    [
        (Replay("Bu konuşmada şunlar var: birinci, ikinci"), "çıktısı okunamadı"),
        (Failing(MemoryError()), "bellek yetmedi"),
        (Failing(DeepUnavailable("deep_memory_run")), "bellek yetmedi"),
        (Failing(RuntimeError("Metal")), "beklenmedik biçimde durdu (Metal)"),
    ],
)
def test_broken_model_output_or_failure_falls_back(
    tmp_path: Path, generator: Replay, reason: str
) -> None:
    result = select(
        transcript(), cache_dir=tmp_path, engines=engines(generator=generator)
    )
    assert result.path == "rules"
    assert reason in (result.fallback_reason or "")
    assert result.candidates == select_candidates(transcript()).candidates


def test_engines_are_closed_after_selection(tmp_path: Path) -> None:
    generator = Replay(recorded_raw())
    select(transcript(), cache_dir=tmp_path, engines=engines(generator=generator))
    assert generator.closed >= 1


# Model management -----------------------------------------------------------


def test_memory_picks_the_language_model() -> None:
    assert deep_models.llm_for_memory(16) is deep_models.LLM_LARGE
    assert deep_models.llm_for_memory(15.9) is deep_models.LLM_LARGE  # GiB vs GB
    assert deep_models.llm_for_memory(8) is deep_models.LLM_SMALL
    assert deep_models.llm_for_memory(4) is None


def test_environment_switch_disables_deep_analysis() -> None:
    assert os.environ["KLIPPER_DEEP"] == "off"  # set by tests/conftest.py
    resolved = deep_models.resolve_engines()
    assert resolved.generator is None and resolved.embedder is None
    assert resolved.reason == "KLIPPER_DEEP=off ile kapatıldı"


def test_missing_platform_or_memory_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KLIPPER_DEEP")
    monkeypatch.setattr(
        deep_models, "platform_problem", lambda: DeepUnavailable("deep_platform")
    )
    assert "Apple Silicon" in deep_models.resolve_engines().reason
    monkeypatch.setattr(deep_models, "platform_problem", lambda: None)
    monkeypatch.setattr(deep_models, "memory_gb", lambda: 4.0)
    monkeypatch.setenv("HF_HOME", "/nonexistent-klipper-hub")
    assert deep_models.resolve_engines().reason.startswith("bellek yetersiz")


def _fake_snapshot(home: Path, spec: deep_models.ModelSpec) -> Path:
    path = home / "hub" / ("models--" + spec.model_id.replace("/", "--"))
    path = path / "snapshots" / spec.revision
    path.mkdir(parents=True)
    for name in ("config.json", "tokenizer.json", "model.safetensors"):
        (path / name).write_text(name)
    return path


def test_verify_hashes_pinned_snapshots_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    spec = deep_models.EMBEDDING
    with pytest.raises(DeepUnavailable, match="indirilmemiş"):
        deep_models.verify(spec)
    path = _fake_snapshot(tmp_path / "hf", spec)
    _, first = deep_models.verify(spec)
    manifest = tmp_path / "cache" / "klipper" / "model-hashes.json"
    assert len(json.loads(manifest.read_text())) == 3
    assert deep_models.verify(spec)[1] == first
    (path / "model.safetensors").write_text("changed weights")
    assert deep_models.verify(spec)[1] != first
    (path / "config.json").write_text("")
    with pytest.raises(DeepUnavailable):
        deep_models.verify(spec)


def test_missing_language_model_keeps_the_embedder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KLIPPER_DEEP")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(deep_models, "platform_problem", lambda: None)
    monkeypatch.setattr(deep_models, "memory_gb", lambda: 16.0)
    _fake_snapshot(tmp_path / "hf", deep_models.EMBEDDING)
    resolved = deep_models.resolve_engines()
    assert resolved.embedder is not None and resolved.generator is None
    assert (
        resolved.reason
        == "Qwen3 8B (4-bit) indirilmemiş (`klipper doctor --download-models`)"
    )
    status = {row.spec.role + row.spec.model_id: row for row in deep_models.status()}
    assert status["embedding" + deep_models.EMBEDDING.model_id].installed


# Real models (Apple Silicon, local snapshots) -------------------------------


@pytest.mark.m2
def test_record_real_model_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run Qwen3 on the fixture; re-record when KLIPPER_RECORD_DEEP=1."""
    monkeypatch.delenv("KLIPPER_DEEP")
    embedder = deep_models.MLXEmbedder(deep_models.EMBEDDING)
    generator = deep_models.MLXGenerator(deep_models.LLM_LARGE)
    selector = DeepSelector(generator, embedder, tmp_path)
    result = selector.select(transcript())
    assert selector.parsed is not None and selector.parsed.arguments
    assert result.path == "deep"
    if os.getenv("KLIPPER_RECORD_DEEP") == "1":
        DEEP.mkdir(exist_ok=True)
        raw = next(tmp_path.glob("llm-*.json")).read_text("utf-8")
        data = json.loads(raw)
        RECORDED_LLM.write_text(
            json.dumps(
                {
                    "model_id": data["model_id"],
                    "revision": deep_models.LLM_LARGE.revision,
                    "prompt_version": data["prompt_version"],
                    "seconds": data["seconds"],
                    "raw": data["raw"],
                },
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            "utf-8",
        )
        matrix = np.load(next(tmp_path.glob("emb-*.npy")))
        np.save(RECORDED_EMB, matrix.astype(np.float16))


# Review fixes (17-kontrol) --------------------------------------------------


@pytest.mark.parametrize("value", ["²", "١٢", "1e3", "-3", " ", "9999999", 1.5])
def test_non_ascii_or_odd_numbers_drop_the_item(value: object) -> None:
    items = [{"ilk": value, "son": 4, "anahtar": 2}, {"ilk": 1, "son": 4, "anahtar": 2}]
    parsed = parse_output(json.dumps({"argumanlar": items}), 10)
    assert [(a.first, a.last) for a in parsed.arguments] == [(0, 3)]
    assert parsed.problems == ["1. madde: geçersiz aralık"]


def test_only_invalid_items_is_unusable_but_an_empty_list_is_valid() -> None:
    broken = {"argumanlar": [{"ilk": "²", "son": 4}, {"ilk": 9, "son": 2}]}
    with pytest.raises(InvalidOutput, match="hiçbiri geçerli değil"):
        parse_output(json.dumps(broken), 10)
    assert parse_output('{"argumanlar": []}', 10).arguments == []


def test_all_invalid_ranges_fall_back_instead_of_zero_clips(tmp_path: Path) -> None:
    raw = '{"ana_fikir": "x", "argumanlar": [{"ilk": "²", "son": 3, "anahtar": 2}]}'
    result = select(
        transcript(), cache_dir=tmp_path, engines=engines(generator=Replay(raw))
    )
    assert result.path == "rules" and result.fallback_code == "deep_output_invalid"
    assert result.candidates == select_candidates(transcript()).candidates


@pytest.mark.parametrize(
    ("error", "code", "text"),
    [
        (
            PermissionError(13, "Permission denied", "/hub/model"),
            "deep_permission",
            "model dosyalarına erişim izni yok (/hub/model)",
        ),
        (
            ImportError("No module named 'mlx_lm'"),
            "deep_package",
            "paketi kurulu değil",
        ),
        (KeyError("weights"), "deep_failed", "beklenmedik biçimde durdu"),
    ],
)
def test_unexpected_errors_resolving_models_fall_back(
    tmp_path: Path, error: Exception, code: str, text: str
) -> None:
    def resolve() -> Engines:
        raise error

    result = select(transcript(), cache_dir=tmp_path, engines=resolve)
    assert result.path == "rules" and result.fallback_code == code
    assert text in (result.fallback_reason or "")
    assert path_message(result).startswith("Derin analiz kullanılamadı: ")


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ImportError("mlx_lm"), "deep_package"),
        (PermissionError(13, "Permission denied", "/x"), "deep_permission"),
        (ValueError("bad shape"), "deep_failed"),
        (TypeError("tokenizer"), "deep_failed"),
    ],
)
def test_unexpected_errors_while_generating_fall_back(
    tmp_path: Path, error: Exception, code: str
) -> None:
    result = select(
        transcript(), cache_dir=tmp_path, engines=engines(generator=Failing(error))
    )
    assert result.path == "rules" and result.fallback_code == code


def test_interrupt_and_user_input_errors_are_not_swallowed(tmp_path: Path) -> None:
    from klipper.errors import KlipperError

    with pytest.raises(KeyboardInterrupt):
        select(
            transcript(),
            cache_dir=tmp_path,
            engines=engines(generator=Failing(KeyboardInterrupt())),
        )
    with pytest.raises(KlipperError) as caught:
        select(
            transcript(),
            maximum=0,
            cache_dir=tmp_path,
            engines=engines(generator=Replay(recorded_raw())),
        )
    assert caught.value.code == "max_invalid"


def test_mlx_import_error_while_loading_is_coded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sys

    local = object.__new__(deep_models.MLXGenerator)
    local.spec = deep_models.LLM_LARGE
    local.path = tmp_path
    local._loaded = None
    monkeypatch.setitem(sys.modules, "mlx_lm", None)  # import raises ImportError
    with pytest.raises(DeepUnavailable) as caught:
        local._load()
    assert caught.value.code == "deep_package"
