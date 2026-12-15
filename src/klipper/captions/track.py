"""Build source-timed caption cues from transcript words."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from typing import Literal

from klipper.domain import NormalizedRect, Range, Word

from .layout import (
    Layout,
    Lines,
    Unit,
    display_line,
    fit_phrase,
    fit_unit,
    font_at,
    line_width,
    natural_break,
    speech_units,
    starts_with_conjunction,
)
from .style import HEIGHT, LEFT, RIGHT, WIDTH, CaptionStyle, load_style

_STEP = 10  # ASS timestamps have centisecond precision.
_LEAD = 80
_HOLD = 300
_MIN_DURATION = 1000
_MAX_DURATION = 6000
CENTER_X = (LEFT + RIGHT) // 2

CaptionFlag = Literal[
    "reading_speed", "timing", "reduced_font_size", "protected_region"
]


@dataclass(frozen=True)
class CaptionCue:
    """A caption with source timing, display lines and editorial warnings."""

    range: Range
    lines: Lines
    font_size: int
    characters_per_second: float
    flags: tuple[CaptionFlag, ...]

    @property
    def text(self) -> str:
        """Return the full display text with explicit line breaks."""
        return "\n".join(map(display_line, self.lines))


@dataclass(frozen=True)
class CaptionTrack:
    """A caption track and the clip origin used by subtitle exporters."""

    clip: Range
    style: CaptionStyle
    cues: tuple[CaptionCue, ...]


def _floor_ms(value: int) -> int:
    return value // _STEP * _STEP


def _end(units: Sequence[Unit]) -> int:
    return max(token.range.end_ms for unit in units for token in unit)


def _word_count(unit: Unit) -> int:
    return len(display_line(unit).split())


def _partition(
    units: list[Unit], style: CaptionStyle, clip: Range, gap: int
) -> list[Layout]:
    # Score from each possible boundary so a greedy split can't strand a final word.
    scores = {len(units): (0, 0, 0, 0, 0)}
    choices: dict[int, tuple[int, list[Layout]]] = {}
    for first in range(len(units) - 1, -1, -1):
        speech_start = units[first][0].range.start_ms
        words = 0
        for last in range(first + 1, len(units) + 1):
            unit_words = _word_count(units[last - 1])
            words += unit_words
            phrase = units[first:last]
            speech_end = _end(phrase)
            # Let a conjunction introduce an indivisible multiword amount.
            conjunction_with_amount = (
                len(phrase) == 2
                and unit_words >= style.altyazi.grup_kelime
                and starts_with_conjunction(phrase[0])
            )
            if last > first + 1 and (
                (words > style.altyazi.grup_kelime and not conjunction_with_amount)
                or speech_end - speech_start > _MAX_DURATION
                or units[last - 1][0].range.start_ms - _end(phrase[:-1]) > _LEAD + _HOLD
            ):
                break
            layout = fit_phrase(phrase, style, style.font.boyut)
            if layout is None:
                if len(phrase) != 1:
                    break
                layouts = fit_unit(phrase[0], style)
            else:
                layouts = [layout]

            next_start = units[last][0].range.start_ms if last < len(units) else None
            deadline = clip.end_ms if next_start is None else next_start - gap
            available = min(deadline, speech_end + _HOLD) - max(
                clip.start_ms, speech_start - _LEAD
            )
            awkward = next_start is not None and not natural_break(
                units[last - 1], units[last]
            )
            score = (
                available < _MIN_DURATION,
                layouts[0].size != style.font.boyut,
                bool(awkward),
                words == 1,
                1,
            )
            total = tuple(a + b for a, b in zip(score, scores[last], strict=True))
            if first not in scores or total < scores[first]:
                scores[first] = total
                choices[first] = last, layouts

    result = []
    first = 0
    while first < len(units):
        first, layouts = choices[first]
        result.extend(layouts)
    return result


def _overlaps_protected_region(
    layout: Layout, style: CaptionStyle, regions: Sequence[NormalizedRect]
) -> bool:
    if not regions:
        return False
    font = font_at(style.font.path, layout.size)
    outline = style.altyazi.kontur_px
    width = max(line_width(line, font, outline) for line in layout.lines)
    height = sum(font.getmetrics()) * len(layout.lines) + outline
    left = (CENTER_X - width / 2) / WIDTH
    right = (CENTER_X + width / 2) / WIDTH
    top = (style.anchor_y - height) / HEIGHT
    bottom = (style.anchor_y + outline) / HEIGHT
    return any(
        left < region.x + region.width
        and region.x < right
        and top < region.y + region.height
        and region.y < bottom
        for region in regions
    )


def _schedule(
    layouts: list[Layout],
    clip: Range,
    style: CaptionStyle,
    gap: int,
    regions: Sequence[NormalizedRect],
) -> tuple[CaptionCue, ...]:
    limit = _floor_ms(clip.end_ms - clip.start_ms)
    if layouts and limit < len(layouts) * _STEP + (len(layouts) - 1) * gap:
        raise ValueError(
            "clip is too short to place every caption with a two-frame gap"
        )

    onsets = [layout.lines[0][0].range.start_ms - clip.start_ms for layout in layouts]
    earliest = 0
    cues = []
    for index, layout in enumerate(layouts):
        remaining = len(layouts) - 1 - index
        onset = onsets[index]
        speech_end = _end(layout.lines) - clip.start_ms
        lead_start = ceil(Fraction(max(0, onset - _LEAD), _STEP)) * _STEP
        deadline = limit - remaining * (_STEP + gap)
        start = min(max(earliest, lead_start), deadline - _STEP)
        if remaining:
            next_onset = max(start + _STEP + gap, _floor_ms(onsets[index + 1]))
            deadline = min(deadline, next_onset - gap)
        end = min(
            max(start + _MIN_DURATION, _floor_ms(speech_end + 120)),
            _floor_ms(speech_end + _HOLD),
            start + _MAX_DURATION,
            deadline,
        )
        end = max(start + _STEP, end)
        earliest = end + gap

        duration = end - start
        speech_text = display_line(
            tuple(token for line in layout.lines for token in line)
        )
        speed = len(speech_text) * 1000 / duration
        flags: list[CaptionFlag] = []
        if speed > style.altyazi.max_kr_sn:
            flags.append("reading_speed")
        if (
            duration < _MIN_DURATION
            or not onset - _LEAD <= start <= onset
            or end < speech_end
        ):
            flags.append("timing")
        if layout.size != style.font.boyut:
            flags.append("reduced_font_size")
        if _overlaps_protected_region(layout, style, regions):
            flags.append("protected_region")
        cues.append(
            CaptionCue(
                Range(start_ms=clip.start_ms + start, end_ms=clip.start_ms + end),
                layout.lines,
                layout.size,
                speed,
                tuple(flags),
            )
        )
    return tuple(cues)


def build_cues(
    words: Sequence[Word],
    clip: Range,
    style: CaptionStyle | None = None,
    *,
    fps: int | float | Fraction = 30,
    protected_regions: Sequence[NormalizedRect] = (),
) -> CaptionTrack:
    """Lay out caption cues from source words intersecting the clip range."""
    rate = Fraction(str(fps))
    if rate <= 0:
        raise ValueError("fps must be positive")
    style = style or load_style()
    gap = ceil(Fraction(2000, _STEP) / rate) * _STEP
    units = speech_units(words, clip, style.altyazi.buyuk_harf)
    layouts = _partition(units, style, clip, gap)
    return CaptionTrack(
        clip, style, _schedule(layouts, clip, style, gap, protected_regions)
    )
