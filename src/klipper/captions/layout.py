"""Turkish caption tokenization and pixel-based phrase layout."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from PIL import ImageFont

from klipper.domain import Range, Word

from .style import SAFE_WIDTH, CaptionStyle

_UPPER = str.maketrans(
    "abcçdefgğhıijklmnoöpqrsştuüvwxyzâîû",
    "ABCÇDEFGĞHIİJKLMNOÖPQRSŞTUÜVWXYZÂÎÛ",
)
_CONJUNCTIONS = {
    "ama",
    "ancak",
    "çünkü",
    "fakat",
    "lakin",
    "ve",
    "veya",
    "yahut",
    "oysa",
}
_MAGNITUDES = {"bin", "milyon", "milyar", "trilyon", "kat"}
_PREFIXES = {"$", "€", "£", "₺", "%", "yüzde"}
_UNITS = set(
    "tl ₺ try usd $ eur € gbp £ dolar avro euro lira kuruş sterlin yüzde % "
    "g kg mg ton gram kilogram m cm mm km metre santimetre kilometre km/sa m/s "
    "m² m³ l ml litre saat dakika saniye gün hafta ay yıl hz khz mhz ghz w kw "
    "mw v kv kwh derece °c °f ° adet kişi".replace("ı", "i").split()
)
_NUMBER = re.compile(r"[%₺$€£]?[+−-]?\d+(?:[.,:/]\d+)*[%₺$€£]?")
_APOSTROPHES = ("'", "’", "ʼ")
_SUFFIX = re.compile(
    r"(?:l[ıiuü][kğ]|l[ae]r)?(?:[ns]?[ıiuü])?(?:[ny]?[ae]|n?[dt][ae]n?|n?[ıiuü]n)?$"
)
_PUNCTUATION = frozenset(",.!?:;…)]}»")


def turkish_upper(text: str) -> str:
    """Capitalize the Turkish alphabet, including dotted and dotless I."""
    return unicodedata.normalize("NFC", text).translate(_UPPER)


@dataclass(frozen=True)
class Token:
    """A display token and its clipped source speech interval."""

    text: str
    range: Range
    joined: bool


Unit = tuple[Token, ...]
Lines = tuple[Unit, ...]


def display_line(line: Unit) -> str:
    """Join transcript pieces with their original punctuation attachment."""
    return "".join(
        token.text if index == 0 or token.joined else " " + token.text
        for index, token in enumerate(line)
    )


def _key(text: str) -> str:
    return text.casefold().replace("\u0307", "").strip(",.!?:;…()[]")


def _amount_root(text: str) -> str:
    """Match Turkish inflections without treating arbitrary prefixes as units."""
    key = re.split("['’ʼ]", _key(text), maxsplit=1)[0]
    # Uppercase I can represent the original Turkish dotless vowel.
    key = key.replace("ı", "i")
    for end in range(len(key), 1, -1):
        root = key[:end]
        if (root in _UNITS or root in _MAGNITUDES) and _SUFFIX.fullmatch(key[end:]):
            return root
    return key


def _glued(text: str, previous: str) -> bool:
    return (
        all(character in _PUNCTUATION for character in text)
        or text.startswith(_APOSTROPHES)
        or previous.endswith(_APOSTROPHES)
    )


def speech_units(words: Sequence[Word], clip: Range, uppercase: bool) -> list[Unit]:
    """Keep apostrophe suffixes, punctuation, and numeric amounts together."""
    tokens: list[Token] = []
    for word in sorted(words, key=lambda word: word.range.start_ms):
        start = max(clip.start_ms, word.range.start_ms)
        end = min(clip.end_ms, word.range.end_ms)
        text = " ".join(unicodedata.normalize("NFC", word.text).split())
        if start < end and text:
            joined = bool(tokens and _glued(text, tokens[-1].text))
            tokens.append(
                Token(
                    turkish_upper(text) if uppercase else text,
                    Range(start_ms=start, end_ms=end),
                    joined,
                )
            )
    units: list[Unit] = []
    index = 0
    while index < len(tokens):
        first = index
        key = _key(tokens[index].text)
        index += 1
        if key in _PREFIXES and index < len(tokens):
            key = _key(tokens[index].text)
            if _NUMBER.fullmatch(key):
                index += 1
        if _NUMBER.fullmatch(key):
            while (
                index < len(tokens) and _amount_root(tokens[index].text) in _MAGNITUDES
            ):
                index += 1
            if index < len(tokens) and _amount_root(tokens[index].text) in _UNITS:
                index += 1
        while index < len(tokens) and tokens[index].joined:
            index += 1
        units.append(tuple(tokens[first:index]))
    return units


def natural_break(left: Unit, right: Unit) -> bool:
    """Prefer a break at a comma or before a conjunction."""
    return left[-1].text.endswith(",") or starts_with_conjunction(right)


def starts_with_conjunction(unit: Unit) -> bool:
    """Recognize a conjunction at the start of a phrase."""
    return _key(unit[0].text) in _CONJUNCTIONS


@lru_cache(maxsize=32)
def font_at(path: Path, size: int) -> ImageFont.FreeTypeFont:
    """Load the bundled TrueType face at a script pixel size."""
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)


def line_width(line: Unit, font: ImageFont.FreeTypeFont, outline: int) -> float:
    """Measure a centered line including its overhang and outline."""
    text = display_line(line)
    left, _, right, _ = font.getbbox(text)
    advance = font.getlength(text)
    return max(right - left, 2 * right - advance, advance - 2 * left) + 2 * outline + 4


class Layout(NamedTuple):
    """Measured lines and the font size needed to fit them."""

    lines: Lines
    size: int


def fit_phrase(units: Sequence[Unit], style: CaptionStyle, size: int) -> Layout | None:
    """Fit a phrase on one or two lines, breaking only between units."""
    font = font_at(style.font.path, size)
    outline = style.altyazi.kontur_px
    single = tuple(token for unit in units for token in unit)
    if line_width(single, font, outline) <= SAFE_WIDTH:
        return Layout((single,), size)
    if style.altyazi.max_satir == 1:
        return None

    best = None
    for split in range(1, len(units)):
        left = tuple(token for unit in units[:split] for token in unit)
        right = tuple(token for unit in units[split:] for token in unit)
        width_left = line_width(left, font, outline)
        width_right = line_width(right, font, outline)
        if max(width_left, width_right) <= SAFE_WIDTH:
            score = (
                not natural_break(units[split - 1], units[split]),
                abs(width_left - width_right),
            )
            if best is None or score < best[0]:
                best = (score, Layout((left, right), size))
    return best[1] if best is not None else None


_MIN_SIZE = 48


def _wrap_unit(unit: Unit, style: CaptionStyle) -> list[Layout]:
    """Wrap at word boundaries first, then split words wider than a full line."""
    font = font_at(style.font.path, _MIN_SIZE)

    def fits(line: Unit) -> bool:
        return line_width(line, font, style.altyazi.kontur_px) <= SAFE_WIDTH

    lines: list[Unit] = []
    current: Unit = ()
    for token in unit:
        if current and not fits((*current, token)):
            lines.append(current)
            current = ()
        while not fits((token,)):
            low, high = 1, len(token.text)
            while high - low > 1:
                middle = (low + high) // 2
                if fits((replace(token, text=token.text[:middle]),)):
                    low = middle
                else:
                    high = middle
            start, end = token.range.start_ms, token.range.end_ms
            boundary = start + (end - start) * low // len(token.text)
            if not start < boundary < end:
                raise ValueError("word duration is too short for caption wrapping")
            lines.append(
                (
                    replace(
                        token,
                        text=token.text[:low],
                        range=Range(start_ms=start, end_ms=boundary),
                    ),
                )
            )
            token = Token(token.text[low:], Range(start_ms=boundary, end_ms=end), True)
        current = (*current, token)
    lines.append(current)
    count = style.altyazi.max_satir
    return [
        Layout(tuple(lines[i : i + count]), _MIN_SIZE)
        for i in range(0, len(lines), count)
    ]


def fit_unit(unit: Unit, style: CaptionStyle) -> list[Layout]:
    """Shrink a unit to 48 px before resorting to forced wrapping."""
    low, high = _MIN_SIZE, style.font.boyut
    best = None
    while low <= high:
        size = (low + high) // 2
        layout = fit_phrase((unit,), style, size)
        if layout is None:
            high = size - 1
        else:
            best = layout
            low = size + 1
    return [best] if best is not None else _wrap_unit(unit, style)
