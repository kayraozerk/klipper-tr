"""Score a clip selector against locally kept gold sets (see eval/README.md).

Usage:
    uv run python scripts/eval_selection.py --baseline            # v1.0 selector
    uv run python scripts/eval_selection.py --clips clips.json    # any selector
    uv run python scripts/eval_selection.py --baseline --json out.json

A clips file maps a record id to a list of ``{"start_ms": int, "end_ms": int}``
objects (a bare list is accepted when ``--record`` selects a single record).

Metric definitions (frozen with eval/ schema_version 1):

* A clip is a *hit* when at least one key sentence of a gold argument lies in
  it (300 ms tolerance) and at least 60 % of the clip lies inside that
  argument's range. Each clip is matched to its best argument.
* precision          = hit clips / clips.
* weighted coverage  = importance of hit arguments / importance of all.
* truncated rate     = hit clips missing at least one key sentence / clips.
* repeat rate        = hit clips for an argument already hit / clips.
* confirmed subset   = arguments marked by two readers (gold "agreement":
  "confirmed"); reported next to the full list (confirmed + single reader).
* argument-free      = number of clips produced on a record with no arguments.
* count error        = |clips - arguments| when the cap is not binding.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
TOLERANCE_MS = 300
MIN_INSIDE = 0.6
DATA_ENV = "KLIPPER_EVAL_DATA"


@dataclass
class Argument:
    """One gold argument (or story) with its key sentence spans."""

    id: str
    importance: int
    start_ms: int
    end_ms: int
    keys: list[tuple[int, int]]
    agreement: str = "single"  # "confirmed" (two readers) or "single"


@dataclass
class Gold:
    """Gold list of one record."""

    record_id: str
    expects_arguments: bool
    arguments: list[Argument]


@dataclass
class Metrics:
    """Selection quality of one record or of an aggregate."""

    clips: int = 0
    arguments: int = 0
    hits: int = 0
    precision: float | None = None
    coverage: float | None = None
    weighted_coverage: float | None = None
    truncated_rate: float | None = None
    repeat_rate: float | None = None
    argument_free_clips: int | None = None
    count_error: int | None = None
    details: list[str] = field(default_factory=list)


def load_gold(record_dir: Path) -> Gold:
    """Read gold.json and resolve key sentence ids against transcript.json."""
    gold = json.loads((record_dir / "gold.json").read_text(encoding="utf-8"))
    if gold.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{record_dir.name}: unsupported gold schema version")
    transcript = json.loads((record_dir / "transcript.json").read_text("utf-8"))
    spans = {
        s["id"]: (s["range"]["start_ms"], s["range"]["end_ms"])
        for s in transcript["sentences"]
    }
    arguments = []
    for item in gold["arguments"]:
        first, last = spans[item["first_sentence"]], spans[item["last_sentence"]]
        arguments.append(
            Argument(
                id=item["id"],
                importance=item["importance"],
                start_ms=first[0],
                end_ms=last[1],
                keys=[spans[key] for key in item["key_sentences"]],
                agreement=item.get("agreement", "single"),
            )
        )
    return Gold(gold["record_id"], gold["expects_arguments"], arguments)


def confirmed_only(gold: Gold) -> Gold:
    """Keep only arguments marked by two independent readers."""
    kept = [a for a in gold.arguments if a.agreement == "confirmed"]
    return Gold(gold.record_id, gold.expects_arguments, kept)


def _match(clip: tuple[int, int], gold: Gold) -> tuple[Argument, bool] | None:
    """Return the best argument for a clip and whether all keys are inside."""
    start, end = clip
    length = max(end - start, 1)
    best: tuple[tuple[float, float], Argument, bool] | None = None
    for arg in gold.arguments:
        inside = max(0, min(end, arg.end_ms) - max(start, arg.start_ms)) / length
        held = [
            k
            for k in arg.keys
            if k[0] >= start - TOLERANCE_MS and k[1] <= end + TOLERANCE_MS
        ]
        if inside < MIN_INSIDE or not held:
            continue
        rank = (len(held) / len(arg.keys), inside)
        if best is None or rank > best[0]:
            best = (rank, arg, len(held) == len(arg.keys))
    return None if best is None else (best[1], best[2])


def score(gold: Gold, clips: list[tuple[int, int]], cap: int | None = None) -> Metrics:
    """Score the clips of one record against its gold list."""
    metrics = Metrics(clips=len(clips), arguments=len(gold.arguments))
    if not gold.expects_arguments or not gold.arguments:
        metrics.argument_free_clips = len(clips)
        metrics.details.append(f"clips on argument-free record: {len(clips)}")
        return metrics
    seen: set[str] = set()
    repeats = truncated = 0
    for clip in clips:
        found = _match(clip, gold)
        if found is None:
            metrics.details.append(f"{clip[0]}-{clip[1]} ms: no hit")
            continue
        arg, complete = found
        metrics.hits += 1
        truncated += not complete
        repeated = arg.id in seen
        repeats += repeated
        seen.add(arg.id)
        metrics.details.append(
            f"{clip[0]}-{clip[1]} ms: {arg.id}"
            f"{'' if complete else ' (truncated)'}{' (repeat)' if repeated else ''}"
        )
    total = sum(a.importance for a in gold.arguments)
    hit_weight = sum(a.importance for a in gold.arguments if a.id in seen)
    metrics.coverage = len(seen) / len(gold.arguments)
    metrics.weighted_coverage = hit_weight / total
    if clips:
        metrics.precision = metrics.hits / len(clips)
        metrics.truncated_rate = truncated / len(clips)
        metrics.repeat_rate = repeats / len(clips)
    if cap is None or cap >= len(gold.arguments):
        metrics.count_error = abs(len(clips) - len(gold.arguments))
    return metrics


def aggregate(results: dict[str, tuple[Gold, Metrics]]) -> Metrics:
    """Micro-average over records that expect arguments; sum argument-free clips."""
    total = Metrics()
    weight_hit = weight_all = covered = truncated = repeats = 0.0
    free = 0
    for gold, m in results.values():
        if not gold.expects_arguments or not gold.arguments:
            free += m.clips
            continue
        total.clips += m.clips
        total.arguments += m.arguments
        total.hits += m.hits
        weight_all += sum(a.importance for a in gold.arguments)
        weight_hit += (m.weighted_coverage or 0) * sum(
            a.importance for a in gold.arguments
        )
        covered += (m.coverage or 0) * m.arguments
        truncated += (m.truncated_rate or 0) * m.clips
        repeats += (m.repeat_rate or 0) * m.clips
    if total.clips:
        total.precision = total.hits / total.clips
        total.truncated_rate = truncated / total.clips
        total.repeat_rate = repeats / total.clips
    if total.arguments:
        total.coverage = covered / total.arguments
        total.weighted_coverage = weight_hit / weight_all
    total.argument_free_clips = free
    return total


def baseline_clips(record_dir: Path) -> list[tuple[int, int]]:
    """Run the v1.0 rule selector on the stored transcript."""
    from klipper.domain import Transcript
    from klipper.selection import select_candidates

    transcript = Transcript.model_validate_json(
        (record_dir / "transcript.json").read_text(encoding="utf-8")
    )
    result = select_candidates(transcript)
    return [(c.range.start_ms, c.range.end_ms) for c in result.candidates]


def _fmt(value: float | int | None) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def render(results: dict[str, tuple[Gold, Metrics]], total: Metrics) -> str:
    """Format a plain-text table."""
    head = (
        f"{'record':<24}{'clips':>6}{'args':>6}{'prec':>7}{'wcov':>7}"
        f"{'trunc':>7}{'repeat':>8}{'free':>6}"
    )
    rows = [head, "-" * len(head)]
    for name, (_, m) in [*results.items(), ("TOTAL", (None, total))]:  # type: ignore[list-item]
        rows.append(
            f"{name:<24}{m.clips:>6}{m.arguments:>6}{_fmt(m.precision):>7}"
            f"{_fmt(m.weighted_coverage):>7}{_fmt(m.truncated_rate):>7}"
            f"{_fmt(m.repeat_rate):>8}{_fmt(m.argument_free_clips):>6}"
        )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--data",
        type=Path,
        default=Path(os.environ[DATA_ENV]) if os.environ.get(DATA_ENV) else None,
        help=f"folder with manifest.json and records/ (default: ${DATA_ENV})",
    )
    parser.add_argument("--baseline", action="store_true", help="v1.0 selector")
    parser.add_argument("--clips", type=Path, help="selector output JSON")
    parser.add_argument("--record", help="only this record id")
    parser.add_argument("--cap", type=int, help="user cap used for the run")
    parser.add_argument("--json", type=Path, help="write metrics as JSON")
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args(argv)
    if bool(args.baseline) == bool(args.clips):
        parser.error("give exactly one of --baseline or --clips")
    if args.data is None:
        parser.error(f"give --data or set {DATA_ENV} (the eval data is kept locally)")
    manifest = json.loads((args.data / "manifest.json").read_text("utf-8"))
    supplied: dict[str, Any] = {}
    if args.clips:
        supplied = json.loads(args.clips.read_text(encoding="utf-8"))
        if isinstance(supplied, list):
            if not args.record:
                parser.error("a bare clip list needs --record")
            supplied = {args.record: supplied}
    results: dict[str, tuple[Gold, Metrics]] = {}
    confirmed: dict[str, tuple[Gold, Metrics]] = {}
    for entry in manifest["records"]:
        rid = entry["id"]
        if args.record and rid != args.record:
            continue
        folder = args.data / "records" / rid
        gold = load_gold(folder)
        if args.baseline:
            clips = baseline_clips(folder)
        else:
            clips = [(c["start_ms"], c["end_ms"]) for c in supplied.get(rid, [])]
        results[rid] = (gold, score(gold, clips, args.cap))
        strict = confirmed_only(gold)
        if strict.arguments or not gold.expects_arguments:
            confirmed[rid] = (strict, score(strict, clips, args.cap))
    total = aggregate(results)
    strict_total = aggregate(confirmed)
    print("All arguments (confirmed + single reader)")
    print(render(results, total))
    print("\nConfirmed arguments only (two readers)")
    print(render(confirmed, strict_total))
    if args.details:
        for rid, (_, m) in results.items():
            print(f"\n{rid}")
            for line in m.details:
                print(f"  {line}")
    if args.json:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "records": {rid: asdict(m) for rid, (_, m) in results.items()},
            "total": asdict(total),
            "confirmed_records": {r: asdict(m) for r, (_, m) in confirmed.items()},
            "confirmed_total": asdict(strict_total),
        }
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
