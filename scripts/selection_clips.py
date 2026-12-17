"""Run the rule and deep selectors on the local evaluation records.

Writes one clips file per selector path and sensitivity, in the format that
``scripts/eval_selection.py --clips`` scores, plus a timing/memory summary.

Usage:
    KLIPPER_EVAL_DATA=/path/to/eval uv run python scripts/selection_clips.py \\
        --out /tmp/clips --cache /tmp/deep-cache [--path rules|deep|both]

Model outputs are cached in ``--cache``: a second run takes no model time.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
from pathlib import Path
from time import perf_counter

from klipper.domain import Transcript
from klipper.selection import SENSITIVITIES, select_candidates
from klipper.selection.deep import DeepSelector
from klipper.selection.models import (
    EMBEDDING,
    LLM_LARGE,
    LLM_SMALL,
    MLXEmbedder,
    MLXGenerator,
    ModelSpec,
)


def _peak_gb() -> float:
    try:
        import mlx.core as mx

        return mx.get_peak_memory() / 1024**3
    except (ImportError, AttributeError):
        return 0.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=os.getenv("KLIPPER_EVAL_DATA"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--path", choices=("rules", "deep", "both"), default="both")
    parser.add_argument("--llm", choices=("8b", "4b"), default="8b")
    parser.add_argument("--no-embedding", action="store_true")
    parser.add_argument("--record", action="append")
    args = parser.parse_args(argv)
    if args.data is None:
        parser.error("set --data or KLIPPER_EVAL_DATA")
    manifest = json.loads((args.data / "manifest.json").read_text("utf-8"))
    records = [r["id"] for r in manifest["records"]]
    if args.record:
        records = [r for r in records if r in args.record]
    args.out.mkdir(parents=True, exist_ok=True)
    paths = ("rules", "deep") if args.path == "both" else (args.path,)
    clips: dict[str, dict[str, dict[str, list[dict[str, int]]]]] = {
        p: {s: {} for s in SENSITIVITIES} for p in paths
    }
    summary: dict[str, dict[str, object]] = {}
    spec: ModelSpec = LLM_LARGE if args.llm == "8b" else LLM_SMALL
    generator = MLXGenerator(spec) if "deep" in paths else None
    embedder = (
        None if args.no_embedding or "deep" not in paths else MLXEmbedder(EMBEDDING)
    )
    for record in records:
        transcript = Transcript.model_validate_json(
            (args.data / "records" / record / "transcript.json").read_text("utf-8")
        )
        row: dict[str, object] = {"sentences": len(transcript.sentences)}
        if "rules" in paths:
            start = perf_counter()
            for sensitivity in SENSITIVITIES:
                result = select_candidates(transcript, sensitivity=sensitivity)
                clips["rules"][sensitivity][record] = [
                    c.range.model_dump() for c in result.candidates
                ]
            row["rules_s"] = round((perf_counter() - start) / 3, 2)
        if "deep" in paths:
            assert generator is not None
            try:
                import mlx.core as mx

                mx.reset_peak_memory()
            except (ImportError, AttributeError):
                pass
            selector = DeepSelector(
                generator,
                embedder,
                cache_dir=args.cache / record,
                progress=lambda m: print(f"  {record}: {m}", file=sys.stderr),
            )
            start = perf_counter()
            cached = None
            for sensitivity in SENSITIVITIES:
                result = selector.select(transcript, sensitivity=sensitivity)
                clips["deep"][sensitivity][record] = [
                    c.range.model_dump() for c in result.candidates
                ]
                if cached is None:
                    cached = selector.timings.llm_cached
                    first_s = perf_counter() - start
            row.update(
                deep_s=round(first_s, 1),
                repeat_s=round((perf_counter() - start - first_s) / 2, 2),
                embedding_s=round(selector.timings.embedding_s, 1),
                llm_s=round(selector.timings.llm_s, 1),
                cached=cached,
                peak_gb=round(_peak_gb(), 2),
                arguments=len(selector.parsed.arguments) if selector.parsed else 0,
                problems=selector.parsed.problems if selector.parsed else [],
                repaired=selector.parsed.repaired if selector.parsed else False,
            )
        summary[record] = row
        print(record, json.dumps(row, ensure_ascii=False), file=sys.stderr)
    for path in paths:
        for sensitivity in SENSITIVITIES:
            target = args.out / f"{path}-{sensitivity}.json"
            target.write_text(json.dumps(clips[path][sensitivity], indent=1), "utf-8")
    divisor = 1024**3 if sys.platform == "darwin" else 1024**2
    summary["_process"] = {
        "max_rss_gb": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor, 2
        )
    }
    (args.out / "summary.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False), "utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
