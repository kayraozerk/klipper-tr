"""Choose the selector path and fall back to rules when deep analysis cannot run.

Kayra's decision (v1.1 plan §6): deep analysis is on by default; when the
models are missing, cannot load or produce unusable output, the rule path
runs and the reason is reported to the user.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from klipper.domain import Annotation, Transcript
from klipper.errors import message

from . import (
    PATH_LABELS,
    RULES,
    RuleSelector,
    SelectionResult,
    Selector,
    Sensitivity,
    models,
)
from .models import DeepUnavailable, Engines

Progress = Callable[[str], None]


def fallback_message(reason: str) -> str:
    """The user-facing notice when deep analysis did not run."""
    return message("deep_fallback", reason=reason)


def path_message(result: SelectionResult) -> str:
    """Name the path that produced the result (shown in CLI and GUI)."""
    if result.fallback_reason:
        return fallback_message(result.fallback_reason)
    label = PATH_LABELS.get(result.path, result.path)
    if result.engines:
        return f"Seçim yöntemi: {label} ({', '.join(result.engines)})."
    return f"Seçim yöntemi: {label}."


def select(
    transcript: Transcript,
    annotations: Iterable[Annotation] = (),
    topics: Iterable[str] = (),
    *,
    maximum: int | None = None,
    sensitivity: Sensitivity = "balanced",
    deep: bool = True,
    cache_dir: Path | None = None,
    progress: Progress | None = None,
    engines: Callable[[], Engines] | None = None,
) -> SelectionResult:
    """Run deep analysis when asked and possible, otherwise the rule path."""
    annotations = tuple(annotations)
    topics = tuple(topics)
    if not deep:
        return RuleSelector().select(
            transcript, annotations, topics, maximum=maximum, sensitivity=sensitivity
        )
    from .deep import DeepSelector

    available = (engines or models.resolve_engines)()
    try:
        selector = DeepSelector(
            available.generator, available.embedder, cache_dir, progress
        )
        problem = available.problem
        if available.generator is not None:
            try:
                result = selector.select(
                    transcript,
                    annotations,
                    topics,
                    maximum=maximum,
                    sensitivity=sensitivity,
                )
            except DeepUnavailable as exc:
                problem = exc
            except MemoryError as exc:
                problem = DeepUnavailable("deep_memory_run", repr(exc))
            except (RuntimeError, OSError) as exc:
                problem = DeepUnavailable(
                    "deep_failed", repr(exc), problem=str(exc) or type(exc).__name__
                )
            else:
                names = [available.generator.model_id.rsplit("/", 1)[-1]]
                if available.embedder is not None:
                    names.append(available.embedder.model_id.rsplit("/", 1)[-1])
                return replace(result, engines=tuple(names))
        vectors = None
        used: tuple[str, ...] = ()
        if available.embedder is not None:
            try:
                vectors = selector.sentence_vectors(transcript, annotations)
                used = (available.embedder.model_id.rsplit("/", 1)[-1],)
            except (DeepUnavailable, MemoryError, RuntimeError, OSError):
                vectors = None
        fallback: Selector = RuleSelector(vectors)
        result = fallback.select(
            transcript, annotations, topics, maximum=maximum, sensitivity=sensitivity
        )
        return replace(
            result,
            path=RULES,
            fallback_reason=str(problem or DeepUnavailable("deep_failed")),
            fallback_code=problem.code if problem else "deep_failed",
            engines=used,
        )
    finally:
        available.close()
