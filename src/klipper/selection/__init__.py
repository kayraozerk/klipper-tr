"""Rank complete transcript windows for editorial review."""

from collections.abc import Iterable
from dataclasses import dataclass
from unicodedata import normalize
from uuid import uuid5

from klipper.domain import Annotation, Candidate, CandidateFlag, Range, Transcript

from ._text import (
    context_flags,
    is_bookend,
    is_informative,
    is_question,
    opening_context_cue,
    signals_conclusion,
    starts_section,
    starts_with_connector,
    tokens,
)

_MIN_DURATION_MS = 30_000
_MAX_DURATION_MS = 60_000
_MAX_CANDIDATES = 3


@dataclass(frozen=True)
class SelectionResult:
    """Return ranked candidates or Turkish explanations for an empty result."""

    candidates: list[Candidate]
    elimination_reasons: list[str]


@dataclass(frozen=True)
class _Line:
    text: str
    words: tuple[str, ...]
    topic: bool
    speaker: str | None
    flags: tuple[tuple[str, str], ...]
    question: bool
    section_start: bool
    conclusion: bool
    bookend: bool
    informative: bool


@dataclass(frozen=True)
class _Exchange:
    question_start: int
    answer_start: int
    end: int
    complete: bool


@dataclass
class _Window:
    first: int
    stop: int
    start_ms: int
    end_ms: int
    score: int
    reasons: list[str]
    flags: list[tuple[str, str]]
    words: set[str]


def _exchanges(lines: list[_Line], complete: list[bool]) -> dict[int, _Exchange]:
    """Map question groups and their answers to an exchange."""
    exchanges: dict[int, _Exchange] = {}
    index = 0
    while index < len(lines):
        if not lines[index].question:
            index += 1
            continue
        start = index
        while index < len(lines) and lines[index].question:
            index += 1
        answer_start = index
        speaker = None
        while index < len(lines) and not lines[index].question:
            next_speaker = lines[index].speaker
            if speaker and next_speaker and speaker != next_speaker:
                break
            speaker = speaker or next_speaker
            index += 1
        exchange = _Exchange(
            start,
            answer_start,
            index,
            answer_start < index and all(complete[answer_start:index]),
        )
        exchanges.update((member, exchange) for member in range(start, index))
    return exchanges


def _contains_topic(words: tuple[str, ...], topics: set[tuple[str, ...]]) -> bool:
    return any(
        words[start : start + len(topic)] == topic
        for topic in topics
        for start in range(len(words) - len(topic) + 1)
    )


def _score_window(
    lines: list[_Line],
    included: set[_Exchange],
    first: int,
    stop: int,
    start_ms: int,
    end_ms: int,
    clean_start: bool,
    clean_end: bool,
) -> _Window:
    window_lines = lines[first:stop]
    components: list[tuple[int, str]] = []
    if any(line.topic for line in window_lines):
        components.append((3, "Konu eşleşmesi"))
    if any(line.speaker == "konuk" for line in window_lines):
        components.append((2, "Konuk etiketi"))
    elif not any(line.speaker for line in window_lines) and any(
        first <= exchange.question_start and stop >= exchange.end and exchange.complete
        for exchange in included
    ):
        components.append((2, "Soru dahil ve cevap tam"))
    if clean_start:
        components.append((1, "Temiz başlangıç"))
    if clean_end:
        components.append((1, "Temiz bitiş"))
    if lines[first].section_start:
        components.append((2, "Bölüm başlangıcı"))
    if lines[stop - 1].conclusion or (
        stop < len(lines) and (lines[stop].section_start or lines[stop].bookend)
    ):
        components.append((1, "Bölüm sonu"))
    if lines[first].bookend or lines[stop - 1].bookend:
        components.append((-1, "Selamlama veya kapanış"))

    density = sum(line.informative for line in window_lines) / len(window_lines)
    if density >= 0.2:
        components.append((2 if density >= 0.4 else 1, "Bilgi yoğunluğu"))

    flags = [
        ("soru_eksik", lines[exchange.question_start].text)
        for exchange in sorted(included, key=lambda item: item.question_start)
        if first > exchange.question_start
    ]
    if not flags and not any(exchange.question_start == first for exchange in included):
        if cue := opening_context_cue(window_lines[0].text):
            flags.append(("soru_eksik", cue))
    flags.extend(flag for line in window_lines for flag in line.flags)

    warning_labels = {
        "soru_eksik": "Soru eksik",
        "olumsuzluk": "Olumsuzluk",
        "kisi_kurum_adi": "Kişi veya kurum adı",
        "tavsiye": "Tavsiye",
    }
    matches: dict[str, list[str]] = {}
    for kind, match in flags:
        matches.setdefault(kind, []).append(match)
    for kind, expressions in matches.items():
        components.append((0, f"{warning_labels[kind]} ({', '.join(expressions)})"))
    return _Window(
        first,
        stop,
        start_ms,
        end_ms,
        sum(points for points, _ in components),
        [f"{label} {points:+d}" for points, label in components],
        flags,
        {word for line in window_lines for word in line.words},
    )


def _is_duplicate(window: _Window, other: _Window) -> bool:
    if window.first < other.stop and other.first < window.stop:
        return True
    overlap = min(window.end_ms, other.end_ms) - max(window.start_ms, other.start_ms)
    shorter = min(window.end_ms - window.start_ms, other.end_ms - other.start_ms)
    if overlap * 100 > 15 * shorter:
        return True
    union = window.words | other.words
    return bool(union) and 5 * len(window.words & other.words) >= 4 * len(union)


def _rank(windows: list[_Window]) -> list[_Window]:
    """Break score ties by the gap to the nearest selected clip, then time."""
    selected: list[_Window] = []

    def priority(window: _Window) -> tuple[int, int, int, int]:
        gap = min(
            (
                max(window.start_ms - other.end_ms, other.start_ms - window.end_ms)
                for other in selected
            ),
            default=0,
        )
        return (-window.score, -gap, window.start_ms, window.end_ms)

    while windows:
        best = min(windows, key=priority)
        selected.append(best)
        if len(selected) == _MAX_CANDIDATES:
            break
        windows = [window for window in windows if not _is_duplicate(window, best)]
    return selected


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
                topic=bool(labels & topic_words) or _contains_topic(words, topic_words),
                speaker=speaker,
                flags=tuple(context_flags(text)),
                question=question,
                section_start=question or starts_section(words),
                conclusion=signals_conclusion(text),
                bookend=is_bookend(words),
                informative=is_informative(words),
            )
        )
    return lines


def range_with_question(
    candidate: Candidate, transcript: Transcript, annotations: Iterable[Annotation]
) -> Range:
    """Extend a candidate to its question and enforce the selection duration."""
    lines = _lines(transcript, annotations, ())
    sentences = transcript.sentences
    first = next(
        (
            i
            for i, sentence in enumerate(sentences)
            if sentence.id in candidate.sentence_ids
        ),
        None,
    )
    exchanges = _exchanges(lines, [sentence.complete for sentence in sentences])
    if first is None or first not in exchanges:
        raise ValueError("No associated question was found for this candidate.")
    start = min(
        candidate.range.start_ms,
        sentences[exchanges[first].question_start].range.start_ms,
    )
    end = candidate.range.end_ms
    if not _MIN_DURATION_MS <= end - start <= _MAX_DURATION_MS:
        raise ValueError(
            "Candidate eliminated: including the question exceeds the 30–60 second duration limits."
        )
    if any(
        s.unreliable and s.range.start_ms < end and s.range.end_ms > start
        for s in sentences
    ):
        raise ValueError("Soru dahil edildiğinde aralık güvenilmez döküm içeriyor.")
    return Range(start_ms=start, end_ms=end)


def select_candidates(
    transcript: Transcript,
    annotations: Iterable[Annotation] = (),
    topics: Iterable[str] = (),
) -> SelectionResult:
    """Choose up to three whole-sentence clips on the source timeline.

    Question punctuation and known speaker changes delimit exchanges. Long
    answers allow excerpts bounded by complete sentences. Topic phrases
    match corrected text or editorial topic labels. Warnings are informational.
    """
    sentences = transcript.sentences
    if not sentences:
        return SelectionResult([], ["Dökümde cümle yok."])
    lines = _lines(transcript, annotations, topics)
    complete = [
        sentence.complete and bool(line.words)
        for sentence, line in zip(sentences, lines, strict=True)
    ]
    exchanges = _exchanges(lines, complete)

    long_answers = {
        exchange
        for exchange in set(exchanges.values())
        if exchange.answer_start < exchange.end
        and max(
            item.range.end_ms
            for item in sentences[exchange.answer_start : exchange.end]
        )
        - sentences[exchange.answer_start].range.start_ms
        > _MAX_DURATION_MS
    }
    # Check time overlap too: adjacent sentences can have overlapping timestamps.
    unreliable = [s.range for s in sentences if s.unreliable]
    blocked = iter(unreliable)
    obstacle = next(blocked, None)
    windows: list[_Window] = []
    partial_answer = False
    previous_end = 0
    for first, sentence in enumerate(sentences):
        start_ms = sentence.range.start_ms
        clean_start = previous_end <= start_ms
        if exchanges.get(first) in long_answers:
            clean_start = not starts_with_connector(lines[first].text)
        previous_end = max(previous_end, sentence.range.end_ms)
        while obstacle is not None and obstacle.end_ms <= start_ms:
            obstacle = next(blocked, None)
        end_ms = start_ms
        included: set[_Exchange] = set()
        for last in range(first, len(sentences)):
            exchange = exchanges.get(last)
            if exchange is not None:
                included.add(exchange)
                if exchange not in long_answers and (
                    not exchange.complete or first > exchange.answer_start
                ):
                    partial_answer = True
                    break
            if not complete[last]:
                break
            end_ms = max(end_ms, sentences[last].range.end_ms)
            if obstacle is not None and obstacle.start_ms < end_ms:
                break
            duration = end_ms - start_ms
            if duration > _MAX_DURATION_MS:
                break
            if duration < _MIN_DURATION_MS:
                continue
            stop = last + 1
            if exchange is not None and (
                stop <= exchange.answer_start
                or (stop < exchange.end and exchange not in long_answers)
            ):
                partial_answer = True
                continue
            clean_end = (
                stop == len(sentences) or end_ms <= sentences[stop].range.start_ms
            )
            if exchange in long_answers:
                clean_end = stop == exchange.end or lines[last].conclusion
            windows.append(
                _score_window(
                    lines,
                    included,
                    first,
                    stop,
                    start_ms,
                    end_ms,
                    clean_start,
                    clean_end,
                )
            )

    if not windows:
        reasons = []
        if unreliable:
            reasons.append(f"güvenilmez döküm: {len(unreliable)} cümle.")
        if partial_answer:
            reasons.append("Soruya verilen cevap eksik veya pencereye tam sığmıyor.")
        if not all(complete):
            reasons.append("Dökümde eksik veya boş cümle var.")
        reasons.append(
            "Tam cümlelerden oluşan 30–60 saniyelik uygun pencere bulunamadı."
        )
        return SelectionResult([], reasons)

    candidates = [
        Candidate(
            id=str(
                uuid5(
                    transcript.project_id,
                    f"{transcript.cache_key}:{window.first}:{window.stop}",
                )
            ),
            range=Range(start_ms=window.start_ms, end_ms=window.end_ms),
            sentence_ids=[
                sentence.id for sentence in sentences[window.first : window.stop]
            ],
            first_sentence=lines[window.first].text,
            score=window.score,
            reasons=window.reasons,
            flags=[
                CandidateFlag(kind=kind, match=match) for kind, match in window.flags
            ],
            origin="öneri",
        )
        for window in _rank(windows)
    ]
    return SelectionResult(candidates, [])
