"""Reconcile recognition windows before assigning word and sentence IDs."""

from collections.abc import Iterator

from klipper.domain import Range, Sentence, Word

from .adapters import Token
from .reliability import flag_unreliable

CORE = 300_000
CONTEXT = 5_000


def windows(section: Range) -> Iterator[tuple[Range, Range]]:
    """Yield each half-open core and its bounded audio interval."""
    for start in range(section.start_ms, section.end_ms, CORE):
        end = min(start + CORE, section.end_ms)
        yield (
            Range(start_ms=start, end_ms=end),
            Range(
                start_ms=max(section.start_ms, start - CONTEXT),
                end_ms=min(section.end_ms, end + CONTEXT),
            ),
        )


def _midpoint(word: Token) -> int:
    return (word.range.start_ms + word.range.end_ms) // 2


def _same(a: Token, b: Token) -> bool:
    return (
        a.range.start_ms < b.range.end_ms
        and b.range.start_ms < a.range.end_ms
        and a.text.casefold().rstrip(".,?!…") == b.text.casefold().rstrip(".,?!…")
    )


def merge(chunks: list[tuple[Range, list[Token]]]) -> list[Word]:
    """Select by midpoint, reconciling timestamp drift across adjacent cores."""
    result: list[Token] = []
    previous: list[Token] = []
    for core, tokens in chunks:
        boundary = core.start_ms
        owned = [t for t in tokens if boundary <= _midpoint(t) < core.end_ms]
        # Match each context word at most once. Matching the nearest timestamp
        # first protects genuine repeated words in the same utterance.
        left = [t for t in previous if t.range.end_ms > boundary - CONTEXT]
        right = [t for t in tokens if t.range.start_ms < boundary + CONTEXT]
        pairs = sorted(
            (abs(_midpoint(a) - _midpoint(b)), i, j)
            for i, a in enumerate(left)
            for j, b in enumerate(right)
            if _same(a, b)
        )
        used_left: set[int] = set()
        used_right: set[int] = set()
        for _, i, j in pairs:
            if i in used_left or j in used_right:
                continue
            used_left.add(i)
            used_right.add(j)
            a, b = left[i], right[j]
            # Drift can assign a word to both cores or neither. Keep a single
            # interval in either case, preserving terminal punctuation.
            if (_midpoint(a) < boundary) == (_midpoint(b) < boundary):
                continue
            if _midpoint(a) < boundary:
                result.remove(a)
                owned.remove(b)
            owned.append(
                Token(
                    text=max((a.text, b.text), key=len),
                    range=Range(
                        start_ms=min(a.range.start_ms, b.range.start_ms),
                        end_ms=max(a.range.end_ms, b.range.end_ms),
                    ),
                )
            )
        result.extend(owned)
        previous = tokens
    result.sort(key=lambda t: t.range.start_ms)
    return [
        Word(id=f"w{i}", range=t.range, text=t.text) for i, t in enumerate(result, 1)
    ]


def sentences(words: list[Word]) -> list[Sentence]:
    """Close sentences on terminal punctuation and retain unfinished speech."""
    output = []
    group: list[Word] = []
    for word in words:
        group.append(word)
        complete = word.text.rstrip("”\"’')]").endswith((".", "!", "?", "…"))
        if complete or word is words[-1]:
            output.append(
                Sentence(
                    id=f"s{len(output) + 1}",
                    range=Range(
                        start_ms=group[0].range.start_ms,
                        end_ms=max(w.range.end_ms for w in group),
                    ),
                    word_ids=[w.id for w in group],
                    text=" ".join(w.text for w in group),
                    complete=complete,
                    flags=[],
                )
            )
            group = []
    flag_unreliable(output)
    return output
