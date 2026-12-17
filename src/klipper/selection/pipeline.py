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
from klipper.errors import KlipperError, message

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

    try:
        available = (engines or models.resolve_engines)()
    except Exception as exc:  # noqa: BLE001 - any failure means "use rules"
        problem = _problem(exc)
        available = Engines(problem=problem)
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
            except Exception as exc:  # noqa: BLE001 - KeyboardInterrupt passes
                problem = _problem(exc)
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
            except Exception as exc:  # noqa: BLE001
                _problem(exc)  # re-raises user input errors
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
        try:
            available.close()
        except Exception:  # noqa: BLE001 - freeing memory must not fail the run
            pass


def _problem(exc: Exception) -> DeepUnavailable:
    """Turn any deep-analysis failure into a coded Turkish reason.

    User input errors (an invalid ``--max`` or sensitivity) are re-raised:
    they are not deep-analysis failures and the rule path would fail too.
    """
    if isinstance(exc, DeepUnavailable):
        return exc
    if isinstance(exc, KlipperError):
        raise exc
    if isinstance(exc, MemoryError):
        return DeepUnavailable("deep_memory_run", repr(exc))
    if isinstance(exc, ImportError):
        return DeepUnavailable("deep_package", repr(exc))
    if isinstance(exc, PermissionError):
        return DeepUnavailable(
            "deep_permission", repr(exc), path=exc.filename or str(exc)
        )
    return DeepUnavailable(
        "deep_failed", repr(exc), problem=str(exc) or type(exc).__name__
    )
