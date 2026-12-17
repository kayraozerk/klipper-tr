"""Deep analysis: a local LLM names the arguments, rules cut the clips.

Pipeline (B report): sentence embeddings give topic boundaries, centrality
and restatement checks; one global LLM pass lists the arguments (first,
last and key sentence, title, summary, kind); every argument is cut by the
rule engine around its key sentence; confidence is a composite of rule and
embedding signals plus the LLM's acceptance, never the LLM's own score.
Model outputs are cached under the project's cache folder.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import perf_counter

import numpy as np

from klipper.domain import Annotation, Transcript

from . import (
    DEEP,
    MIN_CLIP_MS,
    SelectionResult,
    Sensitivity,
    _choose,
    _Context,
    _context,
    _key,
    _lines,
    _signals,
    _warnings,
    _Window,
    finish,
    transcript_digest,
    validate_maximum,
)
from .models import DeepUnavailable, Embedder, Generator

PROMPT_VERSION = "deep-1"
EMBED_VERSION = "emb-1"
DEEP_VERSION = "deep-1"
MAX_TOKENS = 2048
MAX_ARGUMENTS = 60
# Sentences per global pass; 0 keeps the whole talk in one pass.
CHUNK_SENTENCES = 0
_PAD = 4
_PAD_BEFORE = 0
_PAD_AFTER = 3
_SEGMENT_WINDOW = 6
_SEGMENT_DEPTH = 0.10
_SEGMENT_GAP = 12

SYSTEM = (
    "Sen bir video editörüsün. Türkçe konuşma dökümlerinden kısa dikey klip "
    "için ana argümanları çıkarırsın. Yalnız geçerli JSON döndür."
)
INSTRUCTIONS = """Aşağıda numaralı cümlelerle bir konuşmanın dökümü var.
Görev: Konuşmacının savunduğu ANA ARGÜMANLARI (tezleri) ve klip olabilecek güçlü hikâye ve anekdotları bul.
Her argüman için o argümanı tek başına anlaşılır biçimde anlatan ardışık cümle aralığını seç (ideal 20-90 saniye, yaklaşık 4-15 cümle).
Giriş, selamlama, salonla konuşma, reklam ve yalnız bağlam olan kısımları alma. Aynı argümanı iki kez yazma. Bulduğun kadar yaz; zorlama. Konuşmada argüman yoksa boş liste döndür.
JSON biçimi:
{"ana_fikir": "konuşmanın tek cümlelik özeti",
 "argumanlar": [{"baslik": "en çok 8 kelimelik kapak metni", "ozet": "tek cümle", "tur": "tez" veya "anekdot",
   "ilk": ilk cümle no, "son": son cümle no, "anahtar": tezin en net söylendiği TEK cümle no}]}

DÖKÜM:
"""


class InvalidOutput(ValueError):
    """The model output holds no recoverable JSON."""


@dataclass(frozen=True)
class Argument:
    """One validated argument; sentence indexes are 0-based, ``last`` inclusive."""

    first: int
    last: int
    key: int | None
    title: str
    summary: str
    kind: str


@dataclass(frozen=True)
class Parsed:
    """Validated model output and what had to be repaired or dropped."""

    main_idea: str | None
    arguments: list[Argument]
    repaired: bool = False
    problems: list[str] = field(default_factory=list)


def build_prompt(texts: Sequence[str], offset: int = 0) -> str:
    """Number the sentences from ``offset + 1`` for the model."""
    numbered = "\n".join(
        f"[{index}] {text}" for index, text in enumerate(texts, offset + 1)
    )
    return INSTRUCTIONS + numbered


def chunks(count: int, size: int, overlap: int = 8) -> list[tuple[int, int]]:
    """Split ``count`` sentences into near-equal overlapping parts of ≤ ``size``."""
    if size <= 0 or count <= size:
        return [(0, count)]
    parts = -(-count // size)
    step = -(-count // parts)
    return [
        (max(0, start - overlap), min(count, start + step))
        for start in range(0, count, step)
    ]


def _strip(raw: str) -> str:
    text = re.sub(r"<think>.*?(?:</think>|$)", "", raw, flags=re.S)
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    if start < 0:
        raise InvalidOutput("JSON bulunamadı")
    return text[start:]


def _close(text: str) -> object:
    """Recover a truncated document by closing it after the last whole object."""
    stack: list[str] = []
    in_string = escaped = False
    closings: list[tuple[int, list[str]]] = []
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if not stack:
                break
            stack.pop()
            if char == "}":
                closings.append((index, list(stack)))
            if not stack:
                break
    for index, rest in reversed(closings):
        suffix = "".join("}" if c == "{" else "]" for c in reversed(rest))
        try:
            return json.loads(text[: index + 1] + suffix)
        except ValueError:
            continue
    raise InvalidOutput("JSON onarılamadı")


def _number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value.strip()):
        return int(value.strip())
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _text(value: object, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


def parse_output(raw: str, count: int) -> Parsed:
    """Validate the model's JSON against a transcript of ``count`` sentences.

    Repairs truncated JSON, drops out-of-range or reversed numbers and
    duplicates, and caps runaway lists. Raises InvalidOutput when nothing
    parseable remains.
    """
    text = _strip(raw)
    repaired = False
    try:
        data, _ = json.JSONDecoder().raw_decode(text)
    except ValueError:
        data = _close(text)
        repaired = True
    if isinstance(data, list):
        data = {"argumanlar": data}
    if not isinstance(data, dict):
        raise InvalidOutput("beklenen JSON nesnesi değil")
    items = data.get("argumanlar", data.get("arguments"))
    if items is None:
        raise InvalidOutput("argüman listesi yok")
    if not isinstance(items, list):
        raise InvalidOutput("argüman listesi bir liste değil")
    problems: list[str] = []
    if len(items) > MAX_ARGUMENTS:
        problems.append(f"{len(items)} madde; ilk {MAX_ARGUMENTS} alındı")
        items = items[:MAX_ARGUMENTS]
    arguments: list[Argument] = []
    seen: set[tuple[int, int]] = set()
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict):
            problems.append(f"{position}. madde nesne değil")
            continue
        first, last = _number(item.get("ilk")), _number(item.get("son"))
        if first is None or last is None or not 1 <= first <= last <= count:
            problems.append(f"{position}. madde: geçersiz aralık")
            continue
        key = _number(item.get("anahtar"))
        if key is not None and not first <= key <= last:
            problems.append(f"{position}. madde: anahtar cümle aralık dışında")
            key = None
        if (first, last) in seen:
            problems.append(f"{position}. madde tekrar")
            continue
        seen.add((first, last))
        kind = _text(item.get("tur"), 20).casefold()
        arguments.append(
            Argument(
                first - 1,
                last - 1,
                None if key is None else key - 1,
                _text(item.get("baslik"), 80),
                _text(item.get("ozet"), 300),
                "anekdot" if kind.startswith(("anekdot", "hik")) else "tez",
            )
        )
    if items and not arguments:
        # An explicit [] means "no arguments"; a list of only broken items
        # is an unusable answer, not an empty talk.
        raise InvalidOutput(f"{len(items)} maddenin hiçbiri geçerli değil")
    main_idea = _text(data.get("ana_fikir"), 300) or None
    return Parsed(main_idea, arguments, repaired, problems)


def segments(vectors: np.ndarray, starts: Sequence[int]) -> list[tuple[int, int]]:
    """Semantic TextTiling: split where neighbouring windows stop resembling."""
    count = len(vectors)
    if count < 2 * _SEGMENT_GAP:
        return [(0, count)]
    similarity = np.ones(count)
    for index in range(1, count):
        left = vectors[max(0, index - _SEGMENT_WINDOW) : index].mean(axis=0)
        right = vectors[index : index + _SEGMENT_WINDOW].mean(axis=0)
        similarity[index] = float(
            left @ right / max(np.linalg.norm(left) * np.linalg.norm(right), 1e-9)
        )
    depth = np.zeros(count)
    for index in range(1, count - 1):
        depth[index] = (
            similarity[max(1, index - 5) : index + 1].max() - similarity[index]
        ) + (similarity[index : index + 6].max() - similarity[index])
    bounds = [0]
    for index in np.argsort(-depth, kind="stable"):
        if depth[index] < _SEGMENT_DEPTH:
            break
        if count - index >= _SEGMENT_GAP // 2 and all(
            abs(int(index) - other) >= _SEGMENT_GAP for other in bounds
        ):
            bounds.append(int(index))
    bounds = [*sorted(bounds), count]
    return list(zip(bounds, bounds[1:], strict=False))


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def _context_texts(texts: Sequence[str]) -> list[str]:
    """Embed each sentence with its neighbours: short sentences are noisy."""
    return [" ".join(texts[max(0, i - 1) : i + 2]) for i in range(len(texts))]


@dataclass
class Timings:
    """Seconds spent per stage (cache hits count as zero)."""

    embedding_s: float = 0.0
    llm_s: float = 0.0
    embedding_cached: bool = False
    llm_cached: bool = False


class DeepSelector:
    """Embeddings + one global LLM pass + rule-cut windows."""

    name = DEEP
    version = DEEP_VERSION

    def __init__(
        self,
        generator: Generator | None,
        embedder: Embedder | None = None,
        cache_dir: Path | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.generator = generator
        self.embedder = embedder
        self.cache_dir = cache_dir
        self.progress = progress or (lambda message: None)
        self.timings = Timings()
        self.parsed: Parsed | None = None
        self.chunk_sentences = CHUNK_SENTENCES

    # Cached model stages -------------------------------------------------

    def _cache(self, name: str) -> Path | None:
        return None if self.cache_dir is None else self.cache_dir / name

    def vectors(self, texts: Sequence[str], content: str) -> np.ndarray | None:
        """Sentence embeddings, cached by content and model identity."""
        if self.embedder is None:
            return None
        path = self._cache(
            f"emb-{_digest(content, self.embedder.model_sha256, EMBED_VERSION)}.npy"
        )
        if path is not None and path.is_file():
            try:
                matrix = np.load(path)
                if matrix.shape[0] == len(texts):
                    self.timings.embedding_cached = True
                    return matrix
            except (OSError, ValueError):
                pass
        self.progress("Derin analiz: konu sınırları bulunuyor…")
        start = perf_counter()
        matrix = self.embedder.embed(_context_texts(texts))
        self.embedder.close()
        self.timings.embedding_s = perf_counter() - start
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp.npy")
            np.save(temporary, matrix)
            temporary.replace(path)
        return matrix

    def raw_output(
        self, texts: Sequence[str], content: str, part: tuple[int, int] | None = None
    ) -> str:
        """The model's raw answer, cached by content, model and prompt version."""
        if self.generator is None:
            raise DeepUnavailable("deep_model_missing", model="dil modeli")
        key = [content, self.generator.model_sha256, PROMPT_VERSION]
        if part is not None and part != (0, len(texts)):
            key.append(list(part))
        else:
            part = (0, len(texts))
        path = self._cache(f"llm-{_digest(*key)}.json")
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text("utf-8"))
                if isinstance(data.get("raw"), str):
                    self.timings.llm_cached = True
                    return data["raw"]
            except (OSError, ValueError, AttributeError):
                pass
        self.progress(
            "Derin analiz: argümanlar çıkarılıyor (yerel dil modeli, birkaç dakika "
            "sürebilir)…"
        )
        start = perf_counter()
        raw = self.generator.generate(
            SYSTEM,
            build_prompt(texts[part[0] : part[1]], part[0]),
            max_tokens=MAX_TOKENS,
        )
        self.timings.llm_s += perf_counter() - start
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "model_id": self.generator.model_id,
                        "model_sha256": self.generator.model_sha256,
                        "prompt_version": PROMPT_VERSION,
                        "seconds": round(perf_counter() - start, 1),
                        "raw": raw,
                    },
                    ensure_ascii=False,
                    indent=1,
                ),
                "utf-8",
            )
            temporary.replace(path)
        return raw

    def sentence_vectors(
        self, transcript: Transcript, annotations: Iterable[Annotation] = ()
    ) -> np.ndarray | None:
        """Embeddings of the (corrected) sentences, for the LLM-free path."""
        texts = [line.text for line in _lines(transcript, annotations, ())]
        if not texts:
            return None
        return self.vectors(texts, _digest(transcript_digest(transcript), texts))

    def arguments(self, texts: Sequence[str], content: str) -> Parsed:
        """Run the global pass (per part on long talks) and merge the answers."""
        parts = chunks(len(texts), self.chunk_sentences)
        main_idea = None
        found: list[Argument] = []
        problems: list[str] = []
        repaired = False
        try:
            for low, high in parts:
                parsed = parse_output(
                    self.raw_output(texts, content, (low, high)), len(texts)
                )
                main_idea = main_idea or parsed.main_idea
                found.extend(a for a in parsed.arguments if low <= a.first < high)
                problems.extend(parsed.problems)
                repaired = repaired or parsed.repaired
        except InvalidOutput as exc:
            raise DeepUnavailable("deep_output_invalid", problem=str(exc)) from exc
        finally:
            if self.generator is not None:
                self.generator.close()
        self.parsed = Parsed(main_idea, found, repaired, problems)
        return self.parsed

    # Selection -----------------------------------------------------------

    def select(
        self,
        transcript: Transcript,
        annotations: Iterable[Annotation] = (),
        topics: Iterable[str] = (),
        *,
        maximum: int | None = None,
        sensitivity: Sensitivity = "balanced",
    ) -> SelectionResult:
        """Select with the model; raises DeepUnavailable for unusable output."""
        maximum = validate_maximum(maximum)
        annotations = tuple(annotations)
        lines = _lines(transcript, annotations, topics)
        if not transcript.sentences:
            return finish(transcript, lines, None, [], DEEP, sensitivity, maximum)
        ctx = _context(transcript, lines)
        texts = [line.text for line in lines]
        content = _digest(transcript_digest(transcript), texts)
        vectors = self.vectors(texts, content)
        parsed = self.arguments(texts, content)
        windows = argument_windows(ctx, parsed.arguments, vectors)
        empty = "Derin analiz konuşmada klip olabilecek bir argüman bulamadı."
        return finish(
            transcript,
            lines,
            ctx,
            windows,
            DEEP,
            sensitivity,
            maximum,
            vectors=vectors,
            main_idea=parsed.main_idea,
            empty_reason=empty,
            disjoint=True,
        )


def _centrality(vectors: np.ndarray | None, first: int, stop: int) -> float:
    """How close a window is to the talk as a whole (0–1)."""
    if vectors is None:
        return 0.0
    document = vectors.mean(axis=0)
    window = vectors[first:stop].mean(axis=0)
    value = float(
        document @ window / max(np.linalg.norm(document) * np.linalg.norm(window), 1e-9)
    )
    return min(1.0, max(0.0, (value - 0.5) / 0.4))


def deep_confidence(
    ctx: _Context,
    window: _Window,
    seg_first: int,
    seg_stop: int,
    vectors: np.ndarray | None,
    accepted: float = 1.0,
) -> tuple[float, list[str]]:
    """B §6 composite: LLM acceptance, argument signal, centrality, boundaries, ASR."""
    parts = _signals(ctx, window.first, window.stop, seg_first, seg_stop)
    centrality = max(parts.centrality, _centrality(vectors, window.first, window.stop))
    boundaries = 0.5 * parts.closure + 0.5 * parts.opening
    neighbours = range(max(0, window.first - 1), min(len(ctx.usable), window.stop + 1))
    asr = 1.0 if all(ctx.usable[i] for i in neighbours) else 0.5
    confidence = (
        0.35 * accepted
        + 0.25 * parts.argument
        + 0.15 * centrality
        + 0.15 * boundaries
        + 0.10 * asr
    )
    return round(min(1.0, confidence), 2), parts.reasons


def argument_windows(
    ctx: _Context, arguments: Sequence[Argument], vectors: np.ndarray | None
) -> list[_Window]:
    """Cut one rule window per model argument, anchored on its key sentence."""
    count = len(ctx.lines)
    keys = []
    for argument in arguments:
        key = argument.key
        if key is None or not ctx.usable[key]:
            key = _key(ctx, argument.first, argument.last + 1)
        keys.append(key)
    windows: list[_Window] = []
    for argument, key in zip(arguments, keys, strict=True):
        if key is None:
            continue
        others = [k for k in keys if k is not None and k != key]
        # The model's range is approximate: let the rule engine look a few
        # sentences around it, but never past another argument's key sentence.
        first = max(
            0, argument.first - _PAD_BEFORE, *(k + 1 for k in others if k < key)
        )
        stop = min(
            count, argument.last + 1 + _PAD_AFTER, *(k for k in others if k > key)
        )
        first, stop = min(first, key), max(stop, key + 1)
        window = _choose(ctx, first, stop, key)
        if window is None:
            # Too short or broken: borrow neighbours, never another key sentence.
            low = max(0, first - _PAD, *(k + 1 for k in others if k < key))
            high = min(count, stop + _PAD, *(k for k in others if k > key))
            if ctx.ends[high - 1] - ctx.starts[low] >= MIN_CLIP_MS:
                first, stop = low, high
                window = _choose(ctx, first, stop, key)
        if window is None:
            continue
        confidence, reasons = deep_confidence(ctx, window, first, stop, vectors)
        label = argument.title or ctx.lines[window.key].text
        story = argument.kind == "anekdot"
        windows.append(
            replace(
                window,
                confidence=confidence,
                kind="anekdot" if story else window.kind,
                reasons=[
                    f"Anahtar cümle: “{ctx.lines[window.key].text}”",
                    f"Derin analiz: “{label}”",
                    *(["Hikâye veya anekdot"] if story else []),
                    *(r for r in reasons if not (story and r == "Hikâye veya anekdot")),
                    *([window.long_reason] if window.long_reason else []),
                    *_warnings(window.flags),
                ],
                summary=argument.summary or None,
                suggested_title=argument.title or None,
            )
        )
    return windows
