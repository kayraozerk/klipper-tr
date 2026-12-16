"""Boundary arithmetic for the edit view, without media or recognition."""

from uuid import UUID

import pytest

from klipper.application.editing import shift_end, shift_start, snap
from klipper.domain import Range, Sentence, Transcript, Word

WORDS = [
    Word(id=f"w{i}", range=Range(start_ms=start, end_ms=end), text=text)
    for i, (text, start, end) in enumerate(
        [
            ("Nasıl", 5000, 5400),
            ("başladınız?", 11000, 12000),
            ("Atölyeyi", 14000, 14400),
            ("açtık", 18000, 18400),
            ("ve", 27000, 27400),
            ("çalıştık.", 45400, 46000),
        ]
    )
]
TRANSCRIPT = Transcript(
    schema_version=1,
    project_id=UUID(int=1),
    source_sha256="a" * 64,
    model_id="m",
    model_sha256="b" * 64,
    engine_version="t",
    language="tr",
    cache_key="k",
    words=WORDS,
    sentences=[
        Sentence(
            id="s1",
            range=Range(start_ms=5000, end_ms=12000),
            text="Nasıl başladınız?",
            word_ids=["w0", "w1"],
            complete=True,
            flags=[],
        ),
        Sentence(
            id="s2",
            range=Range(start_ms=14000, end_ms=46000),
            text="Atölyeyi açtık ve çalıştık.",
            word_ids=["w2", "w3", "w4", "w5"],
            complete=True,
            flags=[],
        ),
    ],
)


@pytest.mark.parametrize(
    ("start", "delta", "expected"),
    [
        (5000, 1, 11000),
        (11000, -1, 5000),
        (5000, -1, 5000),  # clamped at the first word
        (14200, -1, 14000),  # a free cut first snaps to its own word
        (14200, 1, 18000),
        (13000, 1, 14000),  # from silence to the next word
        (13000, -1, 11000),
    ],
)
def test_shift_start(start: int, delta: int, expected: int) -> None:
    assert shift_start(WORDS, start, delta) == expected


@pytest.mark.parametrize(
    ("end", "delta", "expected"),
    [
        (46000, -1, 27400),
        (27400, 1, 46000),
        (46000, 1, 46000),
        (18200, 1, 18400),
        (18200, -1, 14400),
        (20000, -1, 18400),
        (20000, 1, 27400),
    ],
)
def test_shift_end(end: int, delta: int, expected: int) -> None:
    assert shift_end(WORDS, end, delta) == expected


@pytest.mark.parametrize(
    ("ms", "mode", "side", "expected"),
    [
        (14250, "word", "start", 14000),
        (14250, "word", "end", 14400),
        (13200, "word", "start", 14000),
        (12900, "word", "end", 12000),
        (20000, "sentence", "start", 14000),
        (20000, "sentence", "end", 46000),
        (14250, "free", "start", 14250),
        (11000, "word", "start", 11000),
        (12000, "word", "end", 12000),
    ],
)
def test_snap(ms: int, mode: str, side: str, expected: int) -> None:
    assert snap(TRANSCRIPT, ms, mode, side) == expected
