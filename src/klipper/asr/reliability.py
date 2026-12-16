"""Flag likely Whisper failures without changing transcript text or timings."""

import re
from unicodedata import normalize

from klipper.domain import Sentence

_WORD = re.compile(r"[^\W_]+")
_LOWER = str.maketrans("Iİ", "ıi")
_BOILERPLATE = re.compile(
    r"(?:(?:beni |bizi |videoyu )?(?:izlediğiniz|dinlediğiniz) için "
    r"(?:çok )?teşekkür(?:ler| ederim| ederiz)"
    r"|(?:kanal[ıi]m[ıi]za |kanala )?abone olmayı unutmayın"
    r"|(?:çeviri ve )?altyazı m ?k)"
)
# Omit homographs common in Turkish: "her", "an", "on", "he", "as", "it", "am", "do", "so", "has".
_ENGLISH = frozenset(
    "the and or but because neither nor if of to for from with by "
    "that this these those its you your we our they their she "
    "is are was were been have had does did will would could "
    "not which what when where why how there here than then".split()
)
_TURKISH = re.compile(
    r"[çğıöşü]|\b\w{2,}(?:lar|ler|dan|den|dir|dur|tir|tur|mek|mak|yor|yoruz|yorum|iniz|imiz|acak|ecek)\b"
)


def _english(text: str) -> bool:
    """Require a high function-word share and no Turkish orthographic clues."""
    lower = text.lower()
    if "İ" in text or _TURKISH.search(lower):
        return False
    words = _WORD.findall(lower)
    return 10 * sum(word in _ENGLISH for word in words) > 3 * len(words)


def flag_unreliable(sentences: list[Sentence]) -> None:
    """Mark every sentence touched by a loop, even across punctuation."""
    words: list[str] = []
    owners: list[int] = []
    repeated: set[int] = set()
    for index, sentence in enumerate(sentences):
        text = normalize("NFC", sentence.text)
        tokens = _WORD.findall(text.translate(_LOWER).lower())
        if len(tokens) >= 8 and 100 * len(set(tokens)) < 35 * len(tokens):
            repeated.add(index)
        if _BOILERPLATE.fullmatch(" ".join(tokens)):
            sentence.flags.append("unreliable:boilerplate")
        # A space between initials can split the credit into two sentences.
        elif tokens == ["k"] and words[-2:] == ["altyazı", "m"]:
            sentences[index - 1].flags.append("unreliable:boilerplate")
            sentence.flags.append("unreliable:boilerplate")
        if _english(text):
            sentence.flags.append("unreliable:english")
        words.extend(tokens)
        owners.extend([index] * len(tokens))

    for size in (1, 2, 3):
        for start in range(len(words) - 4 * size + 1):
            end = start + 4 * size
            if words[start:end] == words[start : start + size] * 4:
                repeated.update(owners[start:end])
    for index in repeated:
        sentences[index].flags.append("unreliable:repetition")
