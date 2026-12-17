"""Resumable, local transcription of a Klipper project."""

import os
import sys
import wave
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from pydantic import TypeAdapter, ValidationError

from klipper import errors, store
from klipper.domain import Project, Range, Transcript
from klipper.media import MediaError, find_tool, probe
from klipper.media._tools import run_tool

from .adapters import Adapter, MLXWhisper, Token, digest, offline
from .timeline import CONTEXT, CORE, merge, sentences, windows

_tokens = TypeAdapter(list[Token])


@dataclass(frozen=True)
class Progress:
    """One completed or reused core."""

    completed: int
    total: int
    cached: bool


class Cancelled(Exception):
    """The caller requested a stop between cores."""


class TranscriptionBusyError(RuntimeError):
    """Another process is already transcribing this project."""

    code = "transcription_busy"


_ASR_LOCK = ".asr.lock"
_ASR_PUBLISHED = ".asr-published"
BUSY = errors.message("transcription_busy")


def _extract(
    source: Path, track: int, window: Range, wav: Path, *, language_sample: bool = False
) -> None:
    """Trim leading silence only for detection, preserving the recognition clock."""
    duration = f"{(window.end_ms - window.start_ms) / 1000:.3f}"
    filters = "aresample=async=1:first_pts=0"
    if language_sample:
        filters += (
            f",atrim=duration={duration},silenceremove=start_periods=1:"
            "start_duration=0.1:start_silence=0.1:start_threshold=-50dB,asetpts=N/SR/TB"
        )
        duration = "30"
    result = run_tool(
        find_tool("ffmpeg"),
        [
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-ss",
            f"{window.start_ms / 1000:.3f}",
            "-i",
            str(source.absolute()),
            "-t",
            duration,
            "-map",
            f"0:{track}",
            "-vn",
            "-af",
            filters,
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(wav),
        ],
    )
    if result.returncode:
        raise MediaError(
            f"Audio extraction failed: {result.stderr.strip()}", code="audio_extract"
        )


class LanguageMismatchError(ValueError):
    """The selected audio track does not sound Turkish."""

    code = "language_mismatch"


LANGUAGE_OFFSETS_MS = (0, 30_000, 60_000)
SLOT_MS = 30_000
MIN_CONFIDENCE = 0.5


def _detect(
    source: Path, track: int, section: Range, adapter: Adapter
) -> list[tuple[str, float]]:
    """Sample three separate 30 s slots from the first 90 s of the section."""
    results = []
    with TemporaryDirectory() as temp:
        for number, offset in enumerate(LANGUAGE_OFFSETS_MS):
            start = section.start_ms + offset
            if number and start >= section.end_ms:
                break
            end = max(min(section.end_ms, start + SLOT_MS), start + 1)
            wav = Path(temp) / f"language{number}.wav"
            _extract(
                source,
                track,
                Range(start_ms=start, end_ms=end),
                wav,
                language_sample=True,
            )
            with wave.open(str(wav)) as sample:
                if not sample.getnframes():
                    continue
            results.append(adapter.detect_language(wav))
    return results


def _check_language(source: Path, track: int, section: Range, adapter: Adapter) -> None:
    """Stop when confident samples mostly agree on a language other than Turkish."""
    votes: dict[str, list[float]] = {}
    for language, probability in _detect(source, track, section, adapter):
        if probability >= MIN_CONFIDENCE:
            votes.setdefault(language, []).append(probability)
    if not votes or "tr" in votes:
        return
    language, probabilities = max(
        votes.items(), key=lambda item: (len(item[1]), max(item[1]))
    )
    if language != "tr":
        raise LanguageMismatchError(
            "Bu ses izi Türkçe görünmüyor "
            f"(algılanan: {language}, %{max(probabilities) * 100:.0f}). "
            "Doğru izi seçin: --audio-track N. Ses izi doğru ve Türkçeyse "
            "--allow-language-mismatch ile devam edebilirsiniz. "
            f"{probe(source).audio_summary(track)}"
        )


def stale_transcript(folder: Path, adapter_type: type, *, language: str = "tr") -> bool:
    """Tell whether the saved transcript predates the current decode settings.

    Computed without loading or hashing the model: the stored model hash stands in
    for the adapter's, so only the version-like inputs can differ.
    """
    existing = store.load_transcript(folder)
    if existing is None:
        return False
    engine = getattr(adapter_type, "engine_version", None)
    if engine is None:
        try:
            engine = version("mlx-whisper")
        except PackageNotFoundError:
            engine = existing.engine_version
    stub = SimpleNamespace(
        model=SimpleNamespace(sha256=existing.model_sha256),
        engine_version=engine,
        adapter_version=adapter_type.adapter_version,
    )
    key = cache_key(store.open_project(folder), stub, language, _prompt(folder))  # type: ignore[arg-type]
    return key != existing.cache_key


def _user_home() -> Path:
    """Locate persistent user settings independently of the project."""
    if home := os.environ.get("KLIPPER_HOME"):
        return Path(home).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Klipper"
    config = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(config).expanduser() / "klipper"


def _prompt(folder: Path) -> str:
    """Keep project names last in Whisper's limited prompt context."""
    names: dict[str, None] = {}
    for directory in (_user_home(), folder):
        try:
            lines = (directory / "names.txt").read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        names.update(dict.fromkeys(line.strip() for line in lines if line.strip()))
    return ", ".join(names)


def cache_key(project: Project, adapter: Adapter, language: str, prompt: str) -> str:
    """Exclude editorial settings from recognition identity."""
    return digest(
        dict(
            source=project.source_sha256,
            track=project.source.audio_index,
            section=project.source.section.model_dump(),
            model=adapter.model.sha256,
            language=language,
            engine=adapter.engine_version,
            adapter=adapter.adapter_version,
            decoding=dict(
                word_timestamps=True,
                core_ms=CORE,
                context_ms=CONTEXT,
                sample_rate=16000,
                channels=1,
                first_pts=0,
            ),
            prompt_sha256=digest(prompt),
        )
    )


def _absolute(tokens: list[Token], window: Range) -> list[Token]:
    words = []
    for token in tokens:
        start = window.start_ms + token.range.start_ms
        end = min(window.end_ms, window.start_ms + token.range.end_ms)
        if start < end:
            words.append(
                Token(text=token.text, range=Range(start_ms=start, end_ms=end))
            )
    return words


def _published_receipt(project: Project) -> bytes:
    return f"{project.project_id}:{project.revision}:{project.cache_key}\n".encode()


def _read_receipt(folder: Path) -> bytes:
    try:
        return (folder / _ASR_PUBLISHED).read_bytes()
    except FileNotFoundError:
        return b""


def transcribe(
    folder: Path,
    adapter: Adapter | None = None,
    *,
    language: str = "tr",
    force: bool = False,
    allow_language_mismatch: bool = False,
    progress: Callable[[Progress], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    wait: float = 0.0,
) -> Transcript:
    """Run at most one recognition job per project, then link its transcript.

    The ASR lock is taken before the project is read. A concurrent call fails
    with ``TranscriptionBusyError`` or, with ``wait``, waits and then rereads
    the transcript. A waiting force can reuse a successful new publication
    with the same recognition inputs.
    """
    offline()
    folder = Path(folder)
    if not (folder / "project.json").is_file():
        # Do not create a lock file (or folder) for a project that is not there.
        raise FileNotFoundError(2, "Proje bulunamadı", str(folder / "project.json"))
    lock = folder / _ASR_LOCK
    before = _read_receipt(folder) if force and wait > 0 else None
    with ExitStack() as stack:
        waited = False
        try:
            stack.enter_context(store.file_lock(lock))
        except store.LockBusyError:
            if wait <= 0:
                raise TranscriptionBusyError(BUSY) from None
            try:
                stack.enter_context(store.file_lock(lock, timeout=wait))
            except store.LockBusyError:
                raise TranscriptionBusyError(BUSY) from None
            waited = True
        return _transcribe(
            folder,
            adapter,
            language=language,
            force=force,
            before=before if waited else None,
            allow_language_mismatch=allow_language_mismatch,
            progress=progress,
            cancelled=cancelled,
        )
    raise AssertionError("unreachable")  # pragma: no cover


def _transcribe(
    folder: Path,
    adapter: Adapter | None,
    *,
    language: str,
    force: bool,
    before: bytes | None,
    allow_language_mismatch: bool,
    progress: Callable[[Progress], None] | None,
    cancelled: Callable[[], bool] | None,
) -> Transcript:
    """Resume saved windows and link the immutable transcript when complete."""
    project = store.open_project(folder)
    track = project.source.audio_index
    if track is None:
        raise MediaError(
            "The project has no selected audio stream.", code="audio_required"
        )
    if adapter is None:
        adapter = MLXWhisper()
    if cancelled and cancelled():
        raise Cancelled()
    prompt = _prompt(folder)
    key = cache_key(project, adapter, language, prompt)
    parts = list(windows(project.source.section))
    existing = store.load_transcript(folder)
    if before is not None and existing is not None and existing.cache_key == key:
        receipt = _read_receipt(folder)
        if receipt != before and receipt == _published_receipt(project):
            force = False
    if existing is not None and not force and existing.cache_key != key:
        raise store.ImmutableTranscriptError(
            "Recognition inputs changed. Run klipper transcribe --force to archive "
            "and replace the transcript.",
            code="recognition_changed",
        )
    # An earlier override must not silently exempt the next run, even on a cache hit.
    if not allow_language_mismatch:
        _check_language(
            folder / project.source.path, track, project.source.section, adapter
        )
    if existing is not None and not force:
        if progress:
            progress(Progress(len(parts), len(parts), True))
        return existing

    cache = folder / "cache" / key
    cache.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(cache / "manifest.json", asdict(adapter.model))
    refresh = force and (
        before is not None or (existing is not None and existing.cache_key == key)
    )
    chunks = []
    for index, (core, window) in enumerate(parts, 1):
        if cancelled and cancelled():
            raise Cancelled()
        path = cache / f"{core.start_ms}.json"
        tokens = None
        if not refresh:
            try:
                tokens = _tokens.validate_json(path.read_bytes())
            except (FileNotFoundError, ValidationError):
                pass
        cached = tokens is not None
        if tokens is None:
            with TemporaryDirectory() as temp:
                wav = Path(temp) / "audio.wav"
                _extract(folder / project.source.path, track, window, wav)
                tokens = adapter.recognize(
                    wav, language=language, initial_prompt=prompt
                )
            store.atomic_write_bytes(path, _tokens.dump_json(tokens))
        chunks.append((core, _absolute(tokens, window)))
        if progress:
            progress(Progress(index, len(parts), cached))

    if cancelled and cancelled():
        raise Cancelled()
    words = merge(chunks)
    transcript = Transcript(
        schema_version=project.schema_version,
        project_id=project.project_id,
        source_sha256=project.source_sha256,
        model_id=adapter.model.model_id,
        model_sha256=adapter.model.sha256,
        engine_version=adapter.engine_version,
        language=language,
        cache_key=key,
        words=words,
        sentences=sentences(words),
    )
    published = store.publish_transcript(folder, project, transcript)
    # A revision recovered from an interrupted publish has no success receipt.
    store.atomic_write_bytes(folder / _ASR_PUBLISHED, _published_receipt(published))
    return transcript
