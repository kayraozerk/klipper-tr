"""Recognize Turkish topic words and editorial warning phrases."""

import re
from collections.abc import Iterator
from unicodedata import normalize

_WORD = re.compile(r"[^\W\d_]+|\d+")
_TURKISH_LOWER = str.maketrans("Iİ", "ıi")
_NEGATIVE_WORDS = {"değil", "yok", "asla", "sakın", "hayır"}
_NEGATIVE_INFLECTION = re.compile(
    r".{2,}(?:m[ae](?:[dy][ıiuü]|d[ae]n|y[ae]c[ae]k|mış|miş|s[ıi]n|z|m[ae]l[ıi])[a-zçğıöşü]*"
    r"|m[ıiuü]yor[a-zçğıöşü]*)"
)
# Bare -ma/-me also occurs in nouns. Limit standalone suffix matches
# to common verb stems, including bare stems with a one-letter root.
_BARE_NEGATIVE = re.compile(
    r"(?:al|bak|başla|bekle|bil|bırak|çalış|de|dene|d[ei]nle|dön|düşün|et|"
    r"geç|gel|g[ei]t|gör|iç|iste|k[ao]l|koy|kullan|oku|ol|öner|sat|"
    r"söyle|tut|unut|ver|vur|yap|yaz|ye)m[ae]"
)
_ADVICE = re.compile(
    r".+m[ae]l[ıi](?:s[ıi]n(?:[ıi]z)?|y[ıi][mz]|lar|ler)?"
    r"|önerim|tavsiyem|öneririm|(?:al|yap|ed|deney|kullan|bak)[ıiuü]n"
)
_CONTEXT_CUE = re.compile(r"^(?:evet|hayır|çünkü|bu yüzden|o yüzden)\b")
_UPPER = "A-ZÇĞİÖŞÜÂÎÛ"
_LOWER = "a-zçğıöşüâîû"
_NAME_WORD = rf"(?:[{_UPPER}][{_LOWER}]+|[{_UPPER}]{{2,}}|[{_UPPER}]\.)"
_NAME = re.compile(
    rf"(?<!\w)(?:{_NAME_WORD}(?:[^\S\n]+{_NAME_WORD})+|[{_UPPER}]{{2,}})(?!\w)"
)


def _lower(text: str) -> str:
    return normalize("NFC", text).translate(_TURKISH_LOWER).lower()


def tokens(text: str) -> tuple[str, ...]:
    """Tokenize for matching with Turkish case and punctuation normalization."""
    return tuple(_WORD.findall(_lower(text)))


def opening_context_cue(text: str) -> str | None:
    """Find an opening expression that may depend on an earlier question."""
    match = _CONTEXT_CUE.match(_lower(text))
    return text[: match.end()] if match else None


def context_flags(text: str) -> Iterator[tuple[str, str]]:
    """Yield warning kinds with the original matched text."""
    for match in _NAME.finditer(text):
        yield "kisi_kurum_adi", match[0]
    for match in _WORD.finditer(text):
        word = _lower(match[0])
        if (
            word in _NEGATIVE_WORDS
            or _NEGATIVE_INFLECTION.fullmatch(word)
            or _BARE_NEGATIVE.fullmatch(word)
        ):
            yield "olumsuzluk", match[0]
        if _ADVICE.fullmatch(word):
            yield "tavsiye", match[0]
