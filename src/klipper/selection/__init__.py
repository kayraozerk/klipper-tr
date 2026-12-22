"""Find the main arguments of a recording and propose one clip per argument.

The rule path (this module) segments the transcript by lexical cohesion and
spoken transitions, anchors each segment on its key sentence, picks complete
sentence boundaries and scores every proposal with a composite confidence.
The number of clips is decided here: every proposal above the sensitivity
threshold is returned, capped only by an explicit user maximum.
"""

import hashlib
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol
from unicodedata import normalize
from uuid import uuid5

from klipper.desktop import strings as tr
from klipper.domain import Annotation, Candidate, CandidateFlag, Range, Transcript
from klipper.errors import KlipperError

from ._text import (
    closes_argument,
    context_flags,
    continues_topic,
    discourse_cue,
    enumerates,
    has_number,
    is_bookend,
    is_question,
    narrates,
    opening_context_cue,
    opens_example,
    opens_story,
    starts_with_connector,
    stems,
    thesis_strength,
    tokens,
)

MIN_CLIP_MS = 15_000
PREFERRED_MAX_MS = 90_000
MAX_CLIP_MS = 180_000
MAX_CANDIDATES = 999

Sensitivity = Literal["selective", "balanced", "generous"]
Kind = Literal["tez", "anekdot", "soru-cevap"]
SENSITIVITIES: tuple[Sensitivity, ...] = ("selective", "balanced", "generous")
SENSITIVITY_LABELS = {
    "selective": "Seçici",
    "balanced": "Dengeli",
    "generous": "Cömert",
}
RULES = "rules"
DEEP = "deep"
PATH_LABELS = {RULES: "Hızlı seçim", DEEP: "Derin analiz"}
# Thresholds are calibrated per selector path: each path reaches 1.0 with the
# signals it actually has, so a missing model signal never caps the score.
THRESHOLDS: dict[str, dict[str, float]] = {
    RULES: {"selective": 0.7, "balanced": 0.55, "generous": 0.4},
    DEEP: {"selective": 0.75, "balanced": 0.6, "generous": 0.45},
}
SELECTOR_VERSION = "rules-3"
_RESTATEMENT = 0.8
_SEGMENT_DEPTH = 0.3
_SEGMENT_SENTENCES = 3
_CLAIM_GAP_MS = 40_000
_BLOCK_MS = 20_000
_CLOSE_SCORE = 0.7
_NEAR_MS = 15_000

_WARNING_LABELS = {
    "soru_eksik": "Soru eksik",
    "olumsuzluk": "Olumsuzluk",
    "kisi_kurum_adi": "Kişi veya kurum adı",
    "tavsiye": "Tavsiye",
}


@dataclass(frozen=True)
class Detail:
    """Argument metadata kept outside the v1 project document."""

    title: str
    key_sentence: str
    key_sentence_id: str
    confidence: float
    kind: Kind
    path: str
    long_reason: str | None = None
    summary: str | None = None
    suggested_title: str | None = None


@dataclass(frozen=True)
class SelectionResult:
    """Return chosen candidates or Turkish explanations for an empty result.

    ``candidates`` are the clips to produce, in chronological order.
    ``below_threshold`` and ``over_limit`` stay available for review only.
    """

    candidates: list[Candidate]
    elimination_reasons: list[str]
    details: dict[str, Detail] = field(default_factory=dict)
    below_threshold: list[Candidate] = field(default_factory=list)
    over_limit: list[Candidate] = field(default_factory=list)
    path: str = RULES
    sensitivity: Sensitivity = "balanced"
    threshold: float = THRESHOLDS[RULES]["balanced"]
    maximum: int | None = None
    main_idea: str | None = None
    fallback_reason: str | None = None
    engines: tuple[str, ...] = ()
    fallback_code: str | None = None


@dataclass(frozen=True)
class _Line:
    text: str
    words: tuple[str, ...]
    stems: tuple[str, ...]
    topic: bool
    speaker: str | None
    flags: tuple[tuple[str, str], ...]
    question: bool
    cue: bool
    thesis: float
    closing: bool
    narrative: bool
    story_opening: bool
    enumeration: bool
    number: bool
    bookend: bool

    @property
    def claim(self) -> bool:
        """A sentence that states or concludes a point."""
        return self.thesis >= 1 or self.closing


@dataclass
class _Window:
    first: int
    stop: int
    start_ms: int
    end_ms: int
    key: int
    confidence: float
    kind: Kind
    reasons: list[str]
    flags: list[tuple[str, str]]
    long_reason: str | None = None
    summary: str | None = None
    suggested_title: str | None = None


@dataclass(frozen=True)
class _Context:
    lines: list[_Line]
    starts: list[int]
    ends: list[int]
    usable: list[bool]
    clean_start: list[bool]
    clean_end: list[bool]
    repetition: list[float]


def _decimal(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def confidence_text(
    score: float, path: str | None = RULES, *, dots: bool = False
) -> tuple[str, str]:
    """Return the strength label and tooltip text for a stored candidate score."""
    if not math.isfinite(score):
        return tr.CONFIDENCE_UNAVAILABLE, tr.CONFIDENCE_INVALID
    if path is None or score > 1:
        return tr.CONFIDENCE_UNAVAILABLE, tr.CONFIDENCE_LEGACY
    thresholds = THRESHOLDS.get(path, THRESHOLDS[RULES])
    if score >= thresholds["selective"]:
        label = tr.CONFIDENCE_STRONG
    elif score >= thresholds["balanced"]:
        label = tr.CONFIDENCE_MEDIUM
    else:
        label = tr.CONFIDENCE_WEAK
    if dots:
        filled = round(max(0.0, score) * 5)
        label = tr.CONFIDENCE_DOTS.format(
            label=label, filled="●" * filled, empty="○" * (5 - filled)
        )
    shown = (
        _decimal(score) if round(score, 2) == score else str(score).replace(".", ",")
    )
    return label, tr.CONFIDENCE_SCORE.format(score=shown)


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.0f} sn"


def _clock(milliseconds: int) -> str:
    seconds = milliseconds // 1000
    return f"{seconds // 60:02}:{seconds % 60:02}"


def _contains_topic(words: tuple[str, ...], topics: set[tuple[str, ...]]) -> bool:
    return any(
        words[start : start + len(topic)] == topic
        for topic in topics
        for start in range(len(words) - len(topic) + 1)
    )


def _lines(
    transcript: Transcript,
    annotations: Iterable[Annotation],
    topics: Iterable[str],
) -> list[_Line]:
    annotations_by_id = {item.sentence_id: item for item in annotations}
    topic_words = {words for topic in topics if (words := tokens(topic))}
    lines: list[_Line] = []
    for sentence in transcript.sentences:
        annotation = annotations_by_id.get(sentence.id)
        text = sentence.text
        if annotation is not None and annotation.corrected_text is not None:
            text = annotation.corrected_text
        text = normalize("NFC", text).strip()
        words = tokens(text)
        question = is_question(text)
        labels = {tokens(topic) for topic in annotation.topics} if annotation else set()
        speaker = (
            annotation.speaker
            if annotation and annotation.speaker != "bilinmiyor"
            else None
        )
        lines.append(
            _Line(
                text=text,
                words=words,
                stems=stems(words),
                topic=bool(labels & topic_words) or _contains_topic(words, topic_words),
                speaker=speaker,
                flags=tuple(context_flags(text)),
                question=question,
                cue=question or discourse_cue(words),
                thesis=0.0 if question else thesis_strength(text),
                closing=not question and closes_argument(words),
                narrative=not question and narrates(words),
                story_opening=opens_story(words),
                enumeration=enumerates(text),
                number=has_number(words),
                bookend=is_bookend(words),
            )
        )
    return lines


def _cosine(left: Counter[str], right: Counter[str]) -> float:
    numerator = sum(count * right[word] for word, count in left.items())
    if not numerator:
        return 0.0
    norm = math.sqrt(sum(v * v for v in left.values())) * math.sqrt(
        sum(v * v for v in right.values())
    )
    return numerator / norm


def _segments(lines: list[_Line], starts: list[int]) -> list[tuple[int, int]]:
    """Split at lexical cohesion valleys and spoken transitions (TextTiling)."""
    count = len(lines)
    if count < 4:
        return [(0, count)]
    gap = [1.0] * count
    for index in range(1, count):
        start = starts[index]
        before = Counter(
            s
            for other in range(index - 1, -1, -1)
            if start - starts[other] <= _BLOCK_MS or other == index - 1
            for s in lines[other].stems
        )
        after = Counter(
            s
            for other in range(index, count)
            if starts[other] - start < _BLOCK_MS or other == index
            for s in lines[other].stems
        )
        gap[index] = _cosine(before, after)
    depth = [0.0] * count
    for index in range(1, count - 1):
        left = max(gap[max(1, index - 6) : index + 1])
        right = max(gap[index : index + 7])
        depth[index] = (left - gap[index]) + (right - gap[index])
    strength = [
        depth[index]
        + (0.1 if lines[index].question else 0.3 if lines[index].cue else 0.0)
        + (0.2 if lines[index].story_opening else 0.0)
        for index in range(count)
    ]

    def transition(index: int) -> bool:
        return 0 < index < count and lines[index].cue and not lines[index].question

    bounds = [0]
    for index in sorted(range(1, count), key=lambda i: (-strength[i], i)):
        if strength[index] < _SEGMENT_DEPTH:
            break
        # A cohesion valley next to a spoken transition belongs on the transition.
        if not transition(index):
            index = next((i for i in (index + 1, index - 1) if transition(i)), index)
        if count - index >= _SEGMENT_SENTENCES and all(
            abs(index - other) >= _SEGMENT_SENTENCES
            and abs(starts[index] - starts[other]) >= MIN_CLIP_MS
            for other in bounds
        ):
            bounds.append(index)
    bounds = [*sorted(bounds), count]
    return list(zip(bounds, bounds[1:], strict=False))


def _repetition(lines: list[_Line]) -> list[float]:
    """How closely the speaker restates each sentence elsewhere (0–1).

    Repeating a claim several sentences apart (e.g. a closing refrain) is a
    strong sign that it is a main argument. Neighbours do not count.
    """
    sets = [set(line.stems) for line in lines]
    scores = []
    for index, own in enumerate(sets):
        best = 0.0
        if len(own) >= 2:
            for other_index, other in enumerate(sets):
                if abs(other_index - index) < 4 or len(other) < 2:
                    continue
                shared = len(own & other)
                if shared >= 2:
                    best = max(best, shared / len(own | other))
        scores.append(min(1.0, best * 1.5))
    return scores


def _context(transcript: Transcript, lines: list[_Line]) -> _Context:
    sentences = transcript.sentences
    starts = [s.range.start_ms for s in sentences]
    ends = [s.range.end_ms for s in sentences]
    # Check time overlap too: adjacent sentences can have overlapping timestamps.
    unreliable = [s.range for s in sentences if s.unreliable]
    usable = [
        sentence.complete
        and bool(line.words)
        and not any(
            r.start_ms < sentence.range.end_ms and r.end_ms > sentence.range.start_ms
            for r in unreliable
        )
        for sentence, line in zip(sentences, lines, strict=True)
    ]
    clean_start = []
    previous_end = 0
    for index, start in enumerate(starts):
        clean_start.append(previous_end <= start)
        previous_end = max(previous_end, ends[index])
    clean_end = [
        index + 1 == len(starts) or end <= starts[index + 1]
        for index, end in enumerate(ends)
    ]
    return _Context(
        lines,
        starts,
        ends,
        usable,
        clean_start,
        clean_end,
        _repetition(lines),
    )


def _boundary_score(
    ctx: _Context, first: int, stop: int, seg_first: int, seg_stop: int
) -> float:
    """Prefer dense claims, a closing sentence and a clean opening."""
    lines = ctx.lines
    duration = (ctx.ends[stop - 1] - ctx.starts[first]) / 1000
    total = sum(lines[i].thesis + 0.4 * ctx.repetition[i] for i in range(first, stop))
    last = lines[stop - 1]
    total += 1.5 if last.claim else -1.0
    if last.question:
        total -= 2.0
    if starts_with_connector(lines[first].text):
        total -= 1.0
    if first == seg_first or lines[first].cue or lines[first].story_opening:
        total += 1.0
    if stop == seg_stop:
        total += 0.5
    if lines[first].bookend or last.bookend:
        total -= 1.0
    return total / math.sqrt(max(duration, 1.0))


def _windows_in(
    ctx: _Context, seg_first: int, seg_stop: int, key: int, limit_ms: int
) -> list[tuple[float, int, int]]:
    """Enumerate clean whole-sentence windows that contain the key sentence."""
    found = []
    for first in range(key, seg_first - 1, -1):
        if not ctx.usable[first]:
            break
        if not ctx.clean_start[first]:
            continue
        for last in range(key, seg_stop):
            if not ctx.usable[last]:
                break
            duration = ctx.ends[last] - ctx.starts[first]
            if duration > limit_ms:
                break
            if duration < MIN_CLIP_MS or not ctx.clean_end[last]:
                continue
            stop = last + 1
            found.append(
                (_boundary_score(ctx, first, stop, seg_first, seg_stop), first, stop)
            )
    return found


def _key(ctx: _Context, seg_first: int, seg_stop: int) -> int | None:
    """Pick the sentence that best states the segment's point."""
    best = None
    for index in range(seg_first, seg_stop):
        if not ctx.usable[index] or ctx.ends[index] - ctx.starts[index] > MAX_CLIP_MS:
            continue
        line = ctx.lines[index]
        value = (
            line.thesis
            + 0.6 * ctx.repetition[index]
            + (0.5 if line.closing else 0.0)
            + (0.3 if line.topic else 0.0)
            - (0.5 if line.number else 0.0)
        )
        if best is None or value > best[0]:
            best = (value, index)
    return None if best is None else best[1]


@dataclass(frozen=True)
class Signals:
    """Rule signals of one window, shared by every selector path (0–1 each)."""

    argument: float
    closure: float
    opening: float
    centrality: float
    topic: bool
    kind: Kind
    reasons: list[str]


def _confidence(
    ctx: _Context, first: int, stop: int, seg_first: int, seg_stop: int
) -> tuple[float, Kind, list[str]]:
    """Combine rule signals into a 0–1 confidence the rule path can reach.

    The argument signal gates the score: clean boundaries alone never make
    a window an argument.
    """
    parts = _signals(ctx, first, stop, seg_first, seg_stop)
    reasons = list(parts.reasons)
    quality = 0.4 * parts.closure + 0.3 * parts.opening + 0.2 * parts.centrality + 0.1
    confidence = parts.argument * (0.6 + 0.4 * quality)
    if parts.topic:
        confidence = min(1.0, confidence + 0.15)
        reasons.append("Konu eşleşmesi")
    return round(confidence, 2), parts.kind, reasons


def _signals(
    ctx: _Context, first: int, stop: int, seg_first: int, seg_stop: int
) -> Signals:
    """Measure argument strength, boundary quality and centrality."""
    lines = ctx.lines[first:stop]
    reasons = []
    claims = sum(line.claim for line in lines)
    strong = sum(line.thesis >= 2 for line in lines)
    enumeration = sum(line.enumeration for line in lines)
    thesis_part = 0.0
    if claims:
        thesis_part = min(
            1.0,
            0.4
            + 0.2 * (claims - 1)
            + 0.1 * min(strong, 2)
            + 0.1 * min(enumeration, 2)
            + (0.15 if lines[0].cue and not lines[0].question else 0.0),
        )
    narrative = sum(line.narrative for line in lines)
    story_part = 0.0
    if narrative >= 4 and narrative >= 0.4 * len(lines):
        story_part = 0.5
        if any(line.claim for line in lines[-3:]):
            story_part += 0.2
        if any(line.story_opening for line in lines[:3]):
            story_part += 0.1
    exchange_part = 0.0
    if (
        lines[0].question
        and lines[0].speaker == "sunucu"
        and not lines[-1].question
        and any(line.speaker == "konuk" and not line.question for line in lines[1:])
    ):
        exchange_part = 0.9
    argument = max(thesis_part, story_part, exchange_part)
    kind: Kind = "tez"
    if story_part > thesis_part and story_part >= exchange_part:
        kind = "anekdot"
    elif exchange_part > thesis_part:
        kind = "soru-cevap"
    if sum(line.number for line in lines) > 0.5 * len(lines) and claims <= 1:
        argument *= 0.7
        reasons.append("Sayı listesi ağırlıklı (güven düşürüldü)")
    if claims:
        reasons.append(f"Tez veya sonuç cümlesi: {claims}")
    if kind == "anekdot":
        reasons.append("Hikâye veya anekdot")
    elif kind == "soru-cevap":
        reasons.append("Soru ve cevabı tam")

    last = lines[-1]
    if last.question:
        closure = 0.0
    elif last.claim:
        closure = 1.0
        reasons.append("Tez veya sonuç cümlesiyle bitiyor")
    elif stop == seg_stop:
        closure = 0.7
        reasons.append("Konu bitiminde bitiyor")
    else:
        closure = 0.3
    if last.bookend:
        closure = min(closure, 0.3)

    head = lines[0]
    if starts_with_connector(head.text) or opening_context_cue(head.text):
        opening = 0.2
    elif first == seg_first or head.cue or head.story_opening:
        opening = 1.0
        reasons.append("Konu başından başlıyor")
    else:
        opening = 0.6
    if head.bookend:
        opening = min(opening, 0.3)
    if first > 0 and ctx.lines[first - 1].question and not head.question:
        opening = min(opening, 0.4)

    centrality = max(ctx.repetition[first:stop])
    if centrality >= 0.6:
        reasons.append("Konuşmacı bu fikri başka yerde de tekrarlıyor")
    return Signals(
        argument,
        closure,
        opening,
        centrality,
        any(line.topic for line in lines),
        kind,
        reasons,
    )


def _flags(ctx: _Context, first: int, stop: int) -> list[tuple[str, str]]:
    lines = ctx.lines
    flags: list[tuple[str, str]] = []
    if first > 0 and lines[first - 1].question and not lines[first].question:
        flags.append(("soru_eksik", lines[first - 1].text))
    elif cue := opening_context_cue(lines[first].text):
        flags.append(("soru_eksik", cue))
    flags.extend(flag for line in lines[first:stop] for flag in line.flags)
    return flags


def _warnings(flags: list[tuple[str, str]]) -> list[str]:
    matches: dict[str, list[str]] = {}
    for name, match in flags:
        matches.setdefault(name, []).append(match)
    return [
        f"{_WARNING_LABELS[name]} ({', '.join(items)})"
        for name, items in matches.items()
    ]


def _long_window(
    ctx: _Context,
    seg_first: int,
    seg_stop: int,
    key: int,
    best: tuple[float, int, int] | None,
) -> tuple[tuple[float, int, int], str | None] | None:
    """Keep the setup and conclusion together within the hard limit."""
    lines = ctx.lines
    claims = [i for i in range(seg_first, seg_stop) if ctx.usable[i] and lines[i].claim]
    overlong = ctx.ends[seg_stop - 1] - ctx.starts[seg_first] > MAX_CLIP_MS
    if len(claims) < 2 and not overlong:
        return None
    first_claim, last_claim = (claims[0], claims[-1]) if claims else (key, key)
    if (
        not overlong
        and ctx.ends[last_claim] - ctx.starts[first_claim] <= PREFERRED_MAX_MS
    ):
        return None
    if best is not None and best[1] <= first_claim and last_claim < best[2]:
        return None
    anchors = (key, last_claim) if overlong and key != last_claim else (key,)
    windows = [
        window
        for anchor in anchors
        for window in _windows_in(ctx, seg_first, seg_stop, anchor, MAX_CLIP_MS)
    ]
    if not windows:
        return None

    def completeness(
        window: tuple[float, int, int],
    ) -> tuple[bool, bool, bool, bool, bool, float]:
        score, first, stop = window
        # When the whole point will not fit, prefer a thesis with supporting
        # material and a conclusion within the same sentence-aligned excerpt.
        return (
            first <= first_claim and last_claim < stop,
            last_claim < stop,
            lines[stop - 1].closing,
            any(
                not (line.question or line.claim or line.bookend)
                for line in lines[first:stop]
            ),
            first <= first_claim,
            score,
        )

    window = max(windows, key=completeness)
    _, first, stop = window
    duration = ctx.ends[stop - 1] - ctx.starts[first]
    if duration <= PREFERRED_MAX_MS:
        return (window, None) if overlong else None
    reason = (
        f"Uzun ({_seconds(duration)}): argümanın kurulumu ve sonucu 90 sn'ye "
        f"sığmıyor ({_clock(ctx.starts[first_claim])}–{_clock(ctx.starts[last_claim])})."
    )
    return window, reason


def _choose(ctx: _Context, seg_first: int, seg_stop: int, key: int) -> _Window | None:
    windows = _windows_in(ctx, seg_first, seg_stop, key, PREFERRED_MAX_MS)
    best = max(windows, default=None)
    if best is not None:
        # Among windows with nearly the best boundaries, keep the one that
        # carries the argument best (e.g. the whole anecdote, not its moral).
        floor = best[0] - (1 - _CLOSE_SCORE) * abs(best[0])
        close = [w for w in windows if w[0] >= floor]
        best = max(
            close,
            key=lambda w: (
                _confidence(ctx, w[1], w[2], seg_first, seg_stop)[0],
                w[1] == seg_first and w[2] == seg_stop,
                w[0],
            ),
        )
    long_reason = None
    if extended := _long_window(ctx, seg_first, seg_stop, key, best):
        best, long_reason = extended
    if best is None:
        return None
    _, first, stop = best
    if not first <= key < stop:
        key = _key(ctx, first, stop)
        assert key is not None
    confidence, kind, reasons = _confidence(ctx, first, stop, seg_first, seg_stop)
    flags = _flags(ctx, first, stop)
    warnings = _warnings(flags)
    if long_reason:
        reasons.append(long_reason)
    return _Window(
        first,
        stop,
        ctx.starts[first],
        ctx.ends[stop - 1],
        key,
        confidence,
        kind,
        [f"Anahtar cümle: “{ctx.lines[key].text}”", *reasons, *warnings],
        flags,
        long_reason,
    )


def _topic_segments(ctx: _Context) -> list[tuple[int, int]]:
    """Join connected subtopics before choosing any clip boundaries."""
    merged: list[tuple[int, int]] = []
    last_first = 0
    for first, stop in _segments(ctx.lines, ctx.starts):
        if merged and _continues_segment(ctx, merged[-1][0], last_first, first, stop):
            merged[-1] = (merged[-1][0], stop)
        else:
            merged.append((first, stop))
        last_first = first
    return _attach_conclusions(ctx, merged)


def _concludes(ctx: _Context, index: int, first: int, rest_stop: int) -> bool:
    """Whether the sentence at ``index`` concludes the claims in ``first:index``.

    A conclusion that names the subject of the preceding claims belongs to
    that argument even when a cohesion valley falls right before it (long
    sentences leave the cohesion blocks with a single sentence each).
    """
    line = ctx.lines[index]
    if not line.closing or line.cue or line.question:
        return False
    if ctx.starts[index] - ctx.ends[index - 1] > _CLAIM_GAP_MS:
        return False
    own = set(line.stems)
    claimed = {
        s for other in ctx.lines[first:index] if other.claim for s in other.stems
    }
    back = len(own & claimed)
    ahead = len(
        own & {s for other in ctx.lines[index + 1 : rest_stop] for s in other.stems}
    )
    return back > 0 and back >= ahead


def _attach_conclusions(
    ctx: _Context, segments: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Move each boundary past the conclusions of the segment before it.

    Without this, a closing sentence cut off from its thesis would open a
    second segment and so a second clip for one argument.
    """
    adjusted: list[tuple[int, int]] = []
    for first, stop in segments:
        if adjusted:
            previous_first, boundary = adjusted[-1]
            while boundary < stop and _concludes(ctx, boundary, previous_first, stop):
                boundary += 1
            adjusted[-1] = (previous_first, boundary)
            first = boundary
            if first == stop:
                continue
        adjusted.append((first, stop))
    return adjusted


def _continues_segment(
    ctx: _Context, first: int, last_first: int, boundary: int, stop: int
) -> bool:
    lines = ctx.lines
    previous = lines[last_first:boundary]
    following = lines[boundary:stop]
    head = following[0]
    if ctx.starts[boundary] - ctx.ends[boundary - 1] > _CLAIM_GAP_MS:
        return False
    if head.speaker and previous[-1].speaker and head.speaker != previous[-1].speaker:
        return previous[-1].question and not head.question
    left = Counter(stem for line in lines[first:boundary] for stem in line.stems)
    right = Counter(stem for line in following for stem in line.stems)
    shared = left.keys() & right.keys()
    # An explicit transition starts a new point unless it refers back.
    linked = continues_topic(head.words) or opens_example(head.words)
    similarity = _cosine(left, right)
    if head.cue and not head.question and not linked:
        # A renewed introduction can name the same recurring subject.
        opening_subject = set(lines[first].stems).intersection(head.stems)
        return similarity >= _SEGMENT_DEPTH and any(
            left[term] > 1 and right[term] > 1 for term in opening_subject
        )
    if head.question:
        return (
            similarity >= _SEGMENT_DEPTH
            or bool(shared)
            and (previous[-1].question or not any(line.claim for line in following))
        )
    if head.enumeration and any(line.enumeration for line in previous):
        return True
    if linked and (not head.cue or not head.closing or shared):
        return True
    # An introduced story or example stays together through its scene changes.
    if not any(line.closing for line in previous) and (
        lines[first].story_opening
        or any(opens_example(line.words) for line in lines[first:boundary])
    ):
        return True
    if similarity >= _SEGMENT_DEPTH:
        return True
    # A conclusion can return to its thesis after an example shifts the
    # local vocabulary. Look for the recurring subject in both claims.
    subjects = {
        term
        for line in lines[first:boundary]
        if line.claim
        for term in line.stems
        if left[term] > 1
    }
    return any(subjects.intersection(line.stems) for line in following if line.closing)


def _argument_windows(ctx: _Context, segments: list[tuple[int, int]]) -> list[_Window]:
    """Choose at most one window per argument segment.

    A short point may borrow nearby sentences to make a usable excerpt, but
    never from a segment that has its own clip: that would cut a second clip
    out of the neighbouring argument.
    """
    keys = [_key(ctx, first, stop) for first, stop in segments]
    windows = [
        None if key is None else _choose(ctx, first, stop, key)
        for (first, stop), key in zip(segments, keys, strict=True)
    ]
    for index, ((first, stop), key) in enumerate(zip(segments, keys, strict=True)):
        if windows[index] is not None or key is None:
            continue
        if ctx.ends[stop - 1] - ctx.starts[first] >= MIN_CLIP_MS:
            continue
        low = max(0, first - 4)
        high = min(len(ctx.lines), stop + 4)
        for (other_first, other_stop), other in zip(segments, windows, strict=True):
            if other is None:
                continue
            if other_stop <= first:
                low = max(low, other_stop)
            elif other_first >= stop:
                high = min(high, other_first)
        windows[index] = _choose(ctx, low, high, key)
    return [window for window in windows if window is not None]


def _duplicate(window: _Window, other: _Window, ctx: _Context) -> bool:
    """Same stretch of time, or the speaker restating the same key sentence."""
    overlap = min(window.end_ms, other.end_ms) - max(window.start_ms, other.start_ms)
    shorter = min(window.end_ms - window.start_ms, other.end_ms - other.start_ms)
    if overlap > 0.2 * shorter:
        return True
    left = set(ctx.lines[window.key].stems)
    right = set(ctx.lines[other.key].stems)
    union = left | right
    return len(union) >= 2 and len(left & right) >= 0.75 * len(union)


def _spread(passed: list[Candidate], maximum: int) -> list[Candidate]:
    """Cut to the maximum by confidence, preferring different parts of the talk.

    Neighbouring clips often carry two halves of one argument; under a cap
    the first pass skips a clip that touches one already chosen.
    """
    chosen: list[Candidate] = []
    for relaxed in (False, True):
        for candidate in passed:
            if len(chosen) == maximum:
                return chosen
            if candidate in chosen:
                continue
            near = any(
                candidate.range.start_ms - other.range.end_ms < _NEAR_MS
                and other.range.start_ms - candidate.range.end_ms < _NEAR_MS
                for other in chosen
            )
            if relaxed or not near:
                chosen.append(candidate)
    return chosen


def transcript_digest(transcript: Transcript) -> str:
    """Hash what selection reads, so candidate IDs follow content, not order."""
    digest = hashlib.sha256()
    for sentence in transcript.sentences:
        digest.update(
            f"{sentence.id}\t{sentence.range.start_ms}\t{sentence.range.end_ms}\t"
            f"{sentence.text}\t{int(sentence.complete)}\t"
            f"{','.join(sentence.flags)}\n".encode()
        )
    return digest.hexdigest()


def validate_clip_duration(interval: Range) -> None:
    """Reject a clip that exceeds the hard duration limit."""
    if interval.end_ms - interval.start_ms > MAX_CLIP_MS:
        raise KlipperError("clip_too_long", seconds=MAX_CLIP_MS // 1000)


def range_with_question(
    candidate: Candidate, transcript: Transcript, annotations: Iterable[Annotation]
) -> Range:
    """Extend a candidate to the question just before it, within clip limits."""
    sentences = transcript.sentences
    lines = _lines(transcript, annotations, ())
    first = next(
        (
            i
            for i, sentence in enumerate(sentences)
            if sentence.id in candidate.sentence_ids
        ),
        None,
    )
    question = None
    if first is not None:
        question = first if lines[first].question else first - 1
        if question < 0 or not lines[question].question:
            question = None
    if question is None:
        raise KlipperError("question_missing")
    while question > 0 and lines[question - 1].question:
        question -= 1
    start = min(candidate.range.start_ms, sentences[question].range.start_ms)
    end = candidate.range.end_ms
    interval = Range(start_ms=start, end_ms=end)
    validate_clip_duration(interval)
    if end - start < MIN_CLIP_MS:
        raise KlipperError(
            "question_limit", low=MIN_CLIP_MS // 1000, high=MAX_CLIP_MS // 1000
        )
    if any(
        s.unreliable and s.range.start_ms < end and s.range.end_ms > start
        for s in sentences
    ):
        raise KlipperError("question_unreliable")
    return interval


def validate_maximum(value: int | None) -> int | None:
    """Accept automatic (None) or a whole number within the clip limit."""
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MAX_CANDIDATES:
        raise KlipperError("max_invalid", high=MAX_CANDIDATES)
    return value


def _threshold(path: str, sensitivity: str) -> float:
    if sensitivity not in THRESHOLDS[path]:
        raise KlipperError("sensitivity_unknown", value=sensitivity)
    return THRESHOLDS[path][sensitivity]


def _vector(vectors: object, first: int, stop: int) -> object:
    mean = vectors[first:stop].mean(axis=0)  # type: ignore[index]
    norm = float((mean * mean).sum()) ** 0.5
    return mean / max(norm, 1e-9)


def _restates(window: _Window, other: _Window, vectors: object | None) -> bool:
    """Embedding check: the two windows say nearly the same thing."""
    if vectors is None:
        return False
    left = _vector(vectors, window.first, window.stop)
    right = _vector(vectors, other.first, other.stop)
    return float((left * right).sum()) > _RESTATEMENT  # type: ignore[operator]


def select_candidates(
    transcript: Transcript,
    annotations: Iterable[Annotation] = (),
    topics: Iterable[str] = (),
    *,
    maximum: int | None = None,
    sensitivity: Sensitivity = "balanced",
    vectors: object | None = None,
) -> SelectionResult:
    """Choose one clip per argument above the threshold, at most ``maximum``.

    ``maximum=None`` is automatic: every distinct argument above the
    threshold. Fewer clips, including none, are a valid result; the
    selector never pads the list with weak windows. ``vectors`` (one
    normalized sentence embedding per row) also removes restatements.
    """
    maximum = validate_maximum(maximum)
    _threshold(RULES, sensitivity)
    lines = _lines(transcript, annotations, topics)
    if not transcript.sentences:
        return finish(transcript, lines, None, [], RULES, sensitivity, maximum)
    ctx = _context(transcript, lines)
    windows = _argument_windows(ctx, _topic_segments(ctx))
    return finish(
        transcript, lines, ctx, windows, RULES, sensitivity, maximum, vectors=vectors
    )


def finish(
    transcript: Transcript,
    lines: list[_Line],
    ctx: _Context | None,
    windows: list[_Window],
    path: str,
    sensitivity: Sensitivity,
    maximum: int | None,
    *,
    vectors: object | None = None,
    main_idea: str | None = None,
    empty_reason: str | None = None,
    disjoint: bool = False,
) -> SelectionResult:
    """Remove duplicates, apply the threshold and the maximum, build candidates.

    ``disjoint`` also treats windows that share a sentence as duplicates.
    """
    threshold = _threshold(path, sensitivity)

    def result(
        chosen: list[Candidate],
        reasons: list[str],
        details: dict[str, Detail] | None = None,
        below: Sequence[Candidate] = (),
        over: Sequence[Candidate] = (),
    ) -> SelectionResult:
        return SelectionResult(
            chosen,
            reasons,
            details or {},
            list(below),
            list(over),
            path,
            sensitivity,
            threshold,
            maximum,
            main_idea,
        )

    sentences = transcript.sentences
    if not sentences or ctx is None:
        return result([], ["Konuşma metninde cümle yok."])

    problems = []
    unreliable = sum(sentence.unreliable for sentence in sentences)
    if unreliable:
        problems.append(f"güvenilmez konuşma metni: {unreliable} cümle.")
    if not all(
        sentence.complete and line.words
        for sentence, line in zip(sentences, lines, strict=True)
    ):
        problems.append("Konuşma metninde eksik veya boş cümle var.")
    if not windows:
        reasons = list(problems)
        reasons.append(
            empty_reason
            or "Tam cümlelerden oluşan 15–180 saniyelik uygun pencere bulunamadı."
        )
        return result([], reasons)

    kept: list[_Window] = []
    for window in sorted(windows, key=lambda w: (-w.confidence, w.start_ms)):
        if not any(
            _duplicate(window, other, ctx)
            or _restates(window, other, vectors)
            or (disjoint and window.first < other.stop and other.first < window.stop)
            for other in kept
        ):
            kept.append(window)
    digest = transcript_digest(transcript)
    details: dict[str, Detail] = {}
    passed: list[Candidate] = []
    below: list[Candidate] = []
    for window in kept:
        candidate = Candidate(
            id=str(
                uuid5(
                    transcript.project_id,
                    f"{digest}:{window.start_ms}:{window.end_ms}",
                )
            ),
            range=Range(start_ms=window.start_ms, end_ms=window.end_ms),
            sentence_ids=[s.id for s in sentences[window.first : window.stop]],
            first_sentence=lines[window.first].text,
            score=window.confidence,
            reasons=[f"Güven {_decimal(window.confidence)}", *window.reasons],
            flags=[
                CandidateFlag(kind=kind, match=match) for kind, match in window.flags
            ],
            origin="öneri",
        )
        key_line = lines[window.key]
        details[candidate.id] = Detail(
            title=_title(key_line.text),
            key_sentence=key_line.text,
            key_sentence_id=sentences[window.key].id,
            confidence=window.confidence,
            kind=window.kind,
            path=path,
            long_reason=window.long_reason,
            summary=window.summary,
            suggested_title=window.suggested_title,
        )
        (passed if window.confidence >= threshold else below).append(candidate)
    chosen = passed if maximum is None else _spread(passed, maximum)
    over = [c for c in passed if c not in chosen]
    chosen = sorted(chosen, key=lambda c: (c.range.start_ms, c.range.end_ms))
    if chosen:
        return result(chosen, [], details, below, over)
    reasons = [
        "Konuşmada tek başına anlaşılabilen bir argüman bulunamadı "
        f"(en yüksek güven {_decimal(max(w.confidence for w in kept))}; "
        f"{SENSITIVITY_LABELS[sensitivity]} eşiği {_decimal(threshold)})."
    ]
    if below:
        reasons.append(f"Eşik altında {len(below)} aday incelemeye açık.")
    return result([], [*reasons, *problems], details, below, over)


class Selector(Protocol):
    """A selector path. Both paths share candidates, limits and thresholds.

    Every path applies the same contract: one argument, one clip; 15–180 s
    windows on whole sentences; ``maximum`` as a hard upper limit; the
    sensitivity threshold of its own path.
    """

    name: str
    version: str

    def select(
        self,
        transcript: Transcript,
        annotations: Iterable[Annotation] = (),
        topics: Iterable[str] = (),
        *,
        maximum: int | None = None,
        sensitivity: Sensitivity = "balanced",
    ) -> SelectionResult: ...


class RuleSelector:
    """The rule engine (package 14) as a selector; optional embedding dedup."""

    name = RULES
    version = SELECTOR_VERSION

    def __init__(self, vectors: object | None = None) -> None:
        self.vectors = vectors

    def select(
        self,
        transcript: Transcript,
        annotations: Iterable[Annotation] = (),
        topics: Iterable[str] = (),
        *,
        maximum: int | None = None,
        sensitivity: Sensitivity = "balanced",
    ) -> SelectionResult:
        return select_candidates(
            transcript,
            annotations,
            topics,
            maximum=maximum,
            sensitivity=sensitivity,
            vectors=self.vectors,
        )


def _title(text: str, limit: int = 42) -> str:
    """Use the speaker's own key sentence as the title, shortened on a word."""
    text = " ".join(text.split()).rstrip(".!…")
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1].rsplit(' ', 1)[0]}…"
