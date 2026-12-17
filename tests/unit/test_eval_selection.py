"""Tests for the selection evaluation script and the committed gold sets."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "eval_selection", ROOT / "scripts" / "eval_selection.py"
)
assert spec and spec.loader
ev = importlib.util.module_from_spec(spec)
sys.modules["eval_selection"] = ev
spec.loader.exec_module(ev)


def _gold() -> "ev.Gold":
    return ev.Gold(
        "demo",
        True,
        [
            ev.Argument("a1", 3, 0, 60_000, [(10_000, 12_000), (50_000, 55_000)]),
            ev.Argument("a2", 1, 100_000, 140_000, [(120_000, 125_000)]),
            ev.Argument("a3", 2, 200_000, 240_000, [(210_000, 215_000)]),
        ],
    )


def test_perfect_selection() -> None:
    m = ev.score(_gold(), [(0, 60_000), (100_000, 140_000), (200_000, 240_000)])
    assert m.precision == 1.0
    assert m.weighted_coverage == 1.0
    assert m.truncated_rate == 0.0
    assert m.repeat_rate == 0.0
    assert m.count_error == 0


def test_truncated_clip_is_a_hit_but_counted() -> None:
    m = ev.score(_gold(), [(0, 40_000)])
    assert m.hits == 1
    assert m.truncated_rate == 1.0
    assert m.weighted_coverage == pytest.approx(3 / 6)


def test_clip_mostly_outside_range_misses() -> None:
    m = ev.score(_gold(), [(40_000, 130_000)])
    assert m.hits == 0
    assert m.precision == 0.0
    assert m.weighted_coverage == 0.0


def test_repeat_rate_counts_second_clip_on_same_argument() -> None:
    m = ev.score(_gold(), [(0, 60_000), (5_000, 58_000)])
    assert m.hits == 2
    assert m.repeat_rate == 0.5
    assert m.coverage == pytest.approx(1 / 3)


def test_argument_free_record_counts_clips() -> None:
    gold = ev.Gold("vlog", False, [])
    assert ev.score(gold, []).argument_free_clips == 0
    assert ev.score(gold, [(0, 30_000), (40_000, 70_000)]).argument_free_clips == 2


def test_no_clips_leaves_ratios_undefined() -> None:
    m = ev.score(_gold(), [])
    assert m.precision is None
    assert m.weighted_coverage == 0.0
    assert m.count_error == 3


def test_cap_below_gold_count_skips_count_error() -> None:
    assert ev.score(_gold(), [(0, 60_000)], cap=2).count_error is None


def test_aggregate_ignores_argument_free_records_in_ratios() -> None:
    gold = _gold()
    free = ev.Gold("vlog", False, [])
    results = {
        "demo": (gold, ev.score(gold, [(0, 60_000)])),
        "vlog": (free, ev.score(free, [(0, 30_000)])),
    }
    total = ev.aggregate(results)
    assert total.precision == 1.0
    assert total.argument_free_clips == 1
    assert total.weighted_coverage == pytest.approx(3 / 6)


def _fixture(root: Path) -> None:
    """Write a synthetic data folder: one record with arguments, one without."""
    sentences = [
        {
            "id": f"s{i}",
            "range": {"start_ms": (i - 1) * 10_000, "end_ms": i * 10_000 - 500},
            "text": f"Cümle {i}.",
            "word_ids": [f"w{i}"],
            "complete": True,
            "flags": [],
        }
        for i in range(1, 13)
    ]

    def arg(aid: str, first: str, last: str, keys: list[str], agreement: str) -> dict:
        return {
            "id": aid,
            "title": "t",
            "kind": "argument",
            "importance": 3,
            "first_sentence": first,
            "last_sentence": last,
            "key_sentences": keys,
            "agreement": agreement,
        }

    gold = {
        "schema_version": 1,
        "record_id": "syn",
        "expects_arguments": True,
        "arguments": [
            arg("G1", "s1", "s4", ["s2", "s4"], "confirmed"),
            arg("G2", "s7", "s10", ["s8", "s10"], "single"),
        ],
    }
    free = {
        "schema_version": 1,
        "record_id": "empty",
        "expects_arguments": False,
        "arguments": [],
    }
    for rid, data in (("syn", gold), ("empty", free)):
        folder = root / "records" / rid
        folder.mkdir(parents=True)
        (folder / "transcript.json").write_text(json.dumps({"sentences": sentences}))
        (folder / "gold.json").write_text(json.dumps(data))
    manifest = {"schema_version": 1, "records": [{"id": "syn"}, {"id": "empty"}]}
    (root / "manifest.json").write_text(json.dumps(manifest))


def test_main_scores_clips_file_with_confirmed_subset(tmp_path: Path) -> None:
    _fixture(tmp_path)
    clips = tmp_path / "clips.json"
    clips.write_text(
        json.dumps({"syn": [{"start_ms": 0, "end_ms": 40_000}], "empty": []})
    )
    out = tmp_path / "out.json"
    code = ev.main(["--data", str(tmp_path), "--clips", str(clips), "--json", str(out)])
    assert code == 0
    result = json.loads(out.read_text())
    assert result["records"]["syn"]["precision"] == 1.0
    assert result["total"]["weighted_coverage"] == pytest.approx(0.5)
    assert result["confirmed_total"]["weighted_coverage"] == 1.0
    assert result["total"]["argument_free_clips"] == 0


def test_data_folder_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ev.DATA_ENV, raising=False)
    with pytest.raises(SystemExit):
        ev.main(["--baseline"])


def test_bad_gold_sentence_reference_fails(tmp_path: Path) -> None:
    _fixture(tmp_path)
    folder = tmp_path / "records" / "syn"
    gold = json.loads((folder / "gold.json").read_text())
    gold["arguments"][0]["last_sentence"] = "s99"
    (folder / "gold.json").write_text(json.dumps(gold))
    with pytest.raises(KeyError):
        ev.load_gold(folder)


def test_confirmed_only_drops_single_reader_arguments(tmp_path: Path) -> None:
    _fixture(tmp_path)
    gold = ev.load_gold(tmp_path / "records" / "syn")
    assert [a.id for a in ev.confirmed_only(gold).arguments] == ["G1"]
