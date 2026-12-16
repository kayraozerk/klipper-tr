"""Recognize Turkish section boundaries, content and editorial warnings."""

import re
from collections.abc import Iterator
from unicodedata import normalize

_WORD = re.compile(r"[^\W\d_]+|\d+")
_TURKISH_LOWER = str.maketrans("Iİ", "ıi")
_QUESTION_END = re.compile(r"""[?？][\s"'”’»)\]]*$""")
_NEGATIVE_WORDS = {
    "değil",
    "değildir",
    "değildi",
    "yok",
    "yoktur",
    "yoktu",
    "asla",
    "sakın",
    "hayır",
}
_NOUN_PHRASES = {("satın", "alma"), ("karar", "alma"), ("yatırım", "yapma")}
_NOUN_HEAD = re.compile(
    r"(?:sürec|güc|hakk|yetki|karar|plan|ihtiyacı|isteği|fırsat|yöntem|aşama|maliyet|risk)\w*"
)
_NEGATIVE_INFLECTION = re.compile(
    r".{2,}(?:m[ae](?:[dy][ıiuü]|d[ae]n|y[ae]c[ae]k|mış|miş|s[ıi]n|z|m[ae]l[ıi])[a-zçğıöşü]*"
    r"|m[ıiuü]yor[a-zçğıöşü]*)"
)
# Verbal noun -ma/-me with possessive or case endings is not a negation:
# gelmesini, yapılmasının, olmasına, beklemesi, düşmemizi.
_VERBAL_NOUN = re.compile(
    r".{2,}m[ae](?:s[ıi](?:n[ıi]|n[ıi]n|n[ae]|nd[ae]|nd[ae]n|yla|ndan)?"
    r"|m[ıi]z(?:[ıi]|[ae]|d[ae]n|[ıi]n)?)"
)
# Bare -ma/-me also occurs in nouns. Limit standalone suffix matches
# to common verb stems, including bare stems with a one-letter root.
_BARE_NEGATIVE = re.compile(
    r"(?:al|bak|başla|bekle|bil|bırak|çalış|de|dene|d[ei]nle|dön|düşün|et|"
    r"geç|gel|g[ei]t|gör|iç|iste|k[ao]l|koy|kullan|oku|ol|öner|sat|"
    r"söyle|tut|unut|ver|vur|yap|yaz|ye)m[ae]m?"
)
_IMPERATIVE = re.compile(
    r"(?:al|yap|ed|deney|kullan)[ıiuü]n|kalkın|çıkın|açın|kapatın|kısın|bırakın|"
    r"başvurun|okuyun|dönün|tutun|seçin|bekleyin|dinleyin|izleyin|verin|"
    r"azaltın|artırın|koruyun|kaçının|unutmayın|kullanmayın|içmeyin"
)
_ADVICE = re.compile(
    r".+m[ae]l[ıi](?:s[ıi]n(?:[ıi]z)?|y[ıi][mz]|lar|ler)?"
    r"|önerim|tavsiyem|öneririm"
)
_CONTEXT_CUE = re.compile(r"^(?:evet|hayır|çünkü|bu yüzden|o yüzden)\b")
_TITLES = {"bey", "hanım", "bay", "bayan", "dr", "prof", "dr.", "prof."}
_UPPER = "A-ZÇĞİÖŞÜÂÎÛ"
_LOWER = "a-zçğıöşüâîû"
_NAME_WORD = rf"(?:[{_UPPER}][{_LOWER}]+|[{_UPPER}]{{2,}}|[{_UPPER}]\.)"
_NAME = re.compile(rf"(?<!\w){_NAME_WORD}(?:[^\S\n]+{_NAME_WORD})*(?!\w)")
_CONNECTOR = re.compile(
    r"^(?:ama|ve|çünkü|yani|bu yüzden|o yüzden|fakat|ancak|oysa|veya|ya da|dolayısıyla)\b"
)
_CONCLUSION = re.compile(
    r"^(?:sonuç olarak|sonuçta|özetle|kısacası|dolayısıyla|bu nedenle|bu yüzden|netice itibarıyla)\b"
)
_SECTION_START = re.compile(
    r"^(?:ilk olarak|son olarak|bir de şunu|peki|gelelim|özetleyelim|özetle|"
    r"(?:birinci|ikinci|üçüncü|dördüncü|beşinci)(?: önemli)? (?:nokta|kural|adım)|"
    r"bugünkü konumuz|konumuz|bugün (?:size|sizlere)|şimdi sıra|önce şunu)\b"
)
_BOOKEND = re.compile(
    r"^(?:merhaba|selamlar|hoş geldiniz|sağlıklı günler|iyi günler|"
    r"hoşça kalın|görüşmek üzere|izlediğiniz için teşekkür)\b"
)
_CONTENT = re.compile(
    r"\b(?:\d+|çünkü|yani|bu yüzden|bu nedenle|dolayısıyla|"
    r"(?:bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|yarım) "
    r"(?:saniye|dakika|saat|gün|hafta|ay|yıl|gram|kilogram|litre|metre))\b"
)


def is_question(text: str) -> bool:
    """Recognize a final question mark even inside quotes or brackets."""
    return bool(_QUESTION_END.search(text))


def starts_section(words: tuple[str, ...]) -> bool:
    """Recognize explicit transitions and topic introductions."""
    return bool(_SECTION_START.match(" ".join(words)))


def is_bookend(words: tuple[str, ...]) -> bool:
    """Recognize greetings and sign-offs at a clip boundary."""
    return bool(_BOOKEND.match(" ".join(words)))


def _is_imperative(word: str, final: bool) -> bool:
    """Avoid treating the postposition 'için' or the season 'yazın' as advice."""
    return bool(_IMPERATIVE.fullmatch(word)) or (final and word in {"için", "yazın"})


def is_informative(words: tuple[str, ...]) -> bool:
    """Count each sentence at most once, regardless of the number of cues."""
    return bool(_CONTENT.search(" ".join(words))) or any(
        _is_imperative(word, i == len(words) - 1) for i, word in enumerate(words)
    )


def starts_with_connector(text: str) -> bool:
    """Check whether an excerpt begins with a connective."""
    return bool(_CONNECTOR.match(" ".join(tokens(text))))


def signals_conclusion(text: str) -> bool:
    """Recognize sentence-initial conclusion markers."""
    return bool(_CONCLUSION.match(" ".join(tokens(text))))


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
        name = match[0]
        prefix = text[: match.start()].rstrip(' \t\n"“‘(«')
        if not prefix or prefix.endswith((".", "?", "!", "…")):
            first, *rest = name.split(maxsplit=1)
            if not first.isupper():
                if not rest:
                    continue
                name = rest[0]
        if all(_lower(part) in _TITLES for part in name.split()):
            continue
        yield "kisi_kurum_adi", name
    matches = list(_WORD.finditer(text))
    words = [_lower(match[0]) for match in matches]
    for index, match in enumerate(matches):
        word = words[index]
        previous = following = ""
        if index and text[matches[index - 1].end() : match.start()].isspace():
            previous = words[index - 1]
        if (
            index + 1 < len(words)
            and text[match.end() : matches[index + 1].start()].isspace()
        ):
            following = words[index + 1]
        nominal = word.endswith(("ma", "me")) and (
            (previous, word) in _NOUN_PHRASES or _NOUN_HEAD.fullmatch(following)
        )
        if (
            word in _NEGATIVE_WORDS
            or (
                _NEGATIVE_INFLECTION.fullmatch(word)
                and not _VERBAL_NOUN.fullmatch(word)
            )
            or (not nominal and _BARE_NEGATIVE.fullmatch(word))
        ):
            yield "olumsuzluk", match[0]
        if _ADVICE.fullmatch(word) or _is_imperative(word, index == len(words) - 1):
            yield "tavsiye", match[0]
