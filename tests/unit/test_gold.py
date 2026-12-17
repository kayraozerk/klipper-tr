"""Measure the rule selector against a hand-made gold list when available.

The transcript is a third-party talk and is not part of the repository:
point ``KLIPPER_GOLD_DEMIRTAS`` at its ``transcript.json`` to run this.
"""

import json
import os
from pathlib import Path

import pytest

from klipper.domain import Candidate, Range, Sentence, Transcript
from klipper.selection import MAX_CLIP_MS, SENSITIVITIES, Sensitivity, select_candidates

GOLD = Path(__file__).parents[1] / "fixtures" / "gold" / "demirtas_gelecek_kaygisi.json"
TRANSCRIPT = os.environ.get("KLIPPER_GOLD_DEMIRTAS", "")


def score(transcript: Transcript, candidates: list[Candidate]) -> dict[str, object]:
    """Precision, coverage and weighted coverage (B report definitions).

    A clip hits an argument when it contains at least one key sentence and
    at least 60 % of the clip lies inside the argument.
    """
    sentences = transcript.sentences
    gold = json.loads(GOLD.read_bytes())["arguments"]
    hits: dict[str, int] = {}
    precise = 0
    for candidate in candidates:
        start, end = candidate.range.start_ms, candidate.range.end_ms
        best = None
        for argument in gold:
            first = sentences[argument["first"] - 1].range.start_ms
            last = sentences[argument["last"] - 1].range.end_ms
            inside = max(0, min(end, last) - max(start, first)) / (end - start)
            keys = [
                k
                for k in argument["keys"]
                if sentences[k - 1].range.start_ms >= start - 300
                and sentences[k - 1].range.end_ms <= end + 300
            ]
            if inside >= 0.6 and keys:
                rank = (len(keys) / len(argument["keys"]), inside)
                if best is None or rank > best[0]:
                    best = (rank, argument["id"])
        if best:
            precise += 1
            hits[best[1]] = hits.get(best[1], 0) + 1
    weight = sum(a["weight"] for a in gold)
    return {
        "clips": len(candidates),
        "precision": precise / max(1, len(candidates)),
        "coverage": len(hits) / len(gold),
        "weighted": sum(a["weight"] for a in gold if a["id"] in hits) / weight,
        "repeats": sum(count - 1 for count in hits.values()),
    }


@pytest.mark.skipif(
    not TRANSCRIPT or not Path(TRANSCRIPT).is_file(),
    reason="set KLIPPER_GOLD_DEMIRTAS to the transcript.json",
)
@pytest.mark.parametrize("sensitivity", SENSITIVITIES)
def test_rule_selector_on_demirtas_development_sample(sensitivity: Sensitivity) -> None:
    transcript = Transcript.model_validate_json(Path(TRANSCRIPT).read_bytes())
    result = select_candidates(transcript, sensitivity=sensitivity)
    metrics = score(transcript, result.candidates)
    print(sensitivity, metrics)
    assert metrics["repeats"] == 0
    if sensitivity == "balanced":
        # v1.0 reached 2/12 arguments (6/29 weighted) with three fixed clips.
        assert metrics["coverage"] >= 9 / 12
        assert metrics["weighted"] >= 0.75
        assert metrics["precision"] >= 0.65
    assert all(
        c.range.end_ms - c.range.start_ms <= MAX_CLIP_MS for c in result.candidates
    )


WATER_ARGUMENT = (
    "Şimdi suyu neden korumamız gerektiğini anlatalım.",
    "Su tasarrufu şart, kuraklığa hazırlık çok önemli.",
    "Çünkü yağış azaldığında barajlarda su birikmiyor.",
    "Su kaybı azaldığında barajlar daha uzun süre dayanır.",
    "Bu yüzden şebekede su kaybını önlemek şart.",
    "Sonuç olarak şehirler su tasarrufu yapmalı.",
)


@pytest.mark.skipif(
    not TRANSCRIPT or not Path(TRANSCRIPT).is_file(),
    reason="set KLIPPER_GOLD_DEMIRTAS to the transcript.json",
)
@pytest.mark.parametrize("duration", [180_000, 180_001])
@pytest.mark.parametrize("position", [0, 64, 136, 295, 356])
def test_inserted_argument_yields_one_clip_in_demirtas(
    position: int, duration: int
) -> None:
    """A six-sentence argument spliced into the talk is never split in two."""
    transcript = Transcript.model_validate_json(Path(TRANSCRIPT).read_bytes())
    sentences = list(transcript.sentences)
    at = sentences[position].range.start_ms
    inserted = [
        Sentence(
            id=f"water{index}",
            range=Range(
                start_ms=at + index * 30_000,
                end_ms=at + ((index + 1) * 30_000 if index < 5 else duration),
            ),
            text=text,
            word_ids=[],
            complete=True,
            flags=[],
        )
        for index, text in enumerate(WATER_ARGUMENT)
    ]
    shift = duration + 2_000
    later = [
        s.model_copy(
            update={
                "range": Range(
                    start_ms=s.range.start_ms + shift, end_ms=s.range.end_ms + shift
                )
            }
        )
        for s in sentences[position:]
    ]
    spliced = transcript.model_copy(
        update={"sentences": [*sentences[:position], *inserted, *later]}
    )
    result = select_candidates(spliced, sensitivity="balanced")
    clips = [
        c
        for c in [*result.candidates, *result.below_threshold]
        if any(i.startswith("water") for i in c.sentence_ids)
    ]
    assert len(clips) == 1
    assert {"water1", "water5"} <= set(clips[0].sentence_ids)
    assert clips[0].range.end_ms - clips[0].range.start_ms <= MAX_CLIP_MS
