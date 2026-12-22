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
_OPENERS = frozenset(
    "siz biz ben sen o bu şu yani ama evet hayır şimdi peki işte hani bakın "
    "arkadaşlar beni seni sizi bizi sana size bize onlar bunlar şunlar bunu onu sizin bizim "
    "benim çünkü ve veya fakat ancak oysa dolayısıyla bugün dün sonuçta "
    "merhaba merhabalar selamlar lütfen ayrıca sonra öyle böyle sayın derken".split()
)
# Conservative given-name seeds for ambiguous initial capitals only.
_GIVEN_NAMES = frozenset(
    "abdullah ahmet ali ayşe cem elif fatih mehmet murat orhan özgür tülin yağmur".split()
)
_PLACE_OR_INSTITUTION_STARTS = {"birleşmiş", "boğaziçi", "istanbul"}
_KNOWN_NAME_STARTS = _GIVEN_NAMES | _PLACE_OR_INSTITUTION_STARTS
_UPPER = "A-ZÇĞİÖŞÜÂÎÛ"
_LOWER = "a-zçğıöşüâîû"
_NAME_WORD = rf"(?:[{_UPPER}][{_LOWER}]+|[{_UPPER}]{{2,}}|[{_UPPER}]\.)"
_NAME = re.compile(rf"(?<!\w){_NAME_WORD}(?:[^\S\n]+{_NAME_WORD})*(?!\w)")
_NAME_SUFFIX = re.compile(rf"['’][{_LOWER}]")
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
        parts = list(re.finditer(r"\S+", match[0]))
        names = tuple(_lower(part[0]) for part in parts)
        start, end = 0, len(parts)
        prefix = text[: match.start()].rstrip(' \t\n"“‘(«')
        sentence_start = not prefix or prefix.endswith((".", "?", "!", "…"))
        # A short introductory interjection can precede the opening phrase.
        if re.search(r"(?:^|[.?!…]\s*)\w+,$", prefix) and all(
            word in _OPENERS for word in names
        ):
            continue
        if sentence_start:
            if names[0] in _OPENERS:
                start = 1
            elif not parts[0][0].isupper():
                if end == 1:
                    if not _NAME_SUFFIX.match(text, match.end()):
                        continue
                elif names[0] not in _KNOWN_NAME_STARTS:
                    start = 1
            # A bare discourse fragment ("Toplantıda Siz") is not a name.
            # An apostrophe still identifies standalone proper nouns ("Dün Ben’i").
            if (
                end == 2
                and not parts[0][0].isupper()
                and names[1] in _OPENERS
                and not _NAME_SUFFIX.match(text, match.end())
            ):
                continue
            if start < end - 1 and names[start] in {"neden", "niye"}:
                start += 1
            # Keep greetings and transitions outside institution names.
            if (
                end > 1
                and names[-1] in {"merhabalar", "şimdi"}
                and (parts[0][0].isupper() or names[-2] == "üniversitesi")
            ):
                end -= 1
        if (
            start < end - 1
            and names[start] == "ben"
            and names[start + 1] in _PLACE_OR_INSTITUTION_STARTS
        ):
            start += 1
        if start == end or all(name in _TITLES for name in names[start:end]):
            continue
        yield "kisi_kurum_adi", match[0][parts[start].start() : parts[end - 1].end()]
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


# --- Argument cues (rule path) ---------------------------------------------
# Words that state a claim, a requirement or a verdict. Topic words are left
# out on purpose: they would only fit one recording.
_THESIS_WORD = re.compile(
    r"lazım|zorunda\w*|şart\w*|gerek(?:ir|iyor|li|lidir|mez|miyor)?\w*|önemli\w*|"
    r"mutlaka|olamaz\w*|yetmez|yetmiyor|çalışmaz|çalışmıyor|demek(?:tir)?|eşittir|"
    r"kesinlikle|asla|yeterli\w*|yanlış|doğru(?:su|dur)?"
)
_DIRECTIVE = re.compile(
    r".{2,}(?:[ae]c[ae]ks[ıi]n(?:[ıi]z)?|m[ae]y[ıi]n|m[ae]l[ıi](?:s[ıi]n(?:[ıi]z)?|y[ıi]z)?)"
)
# Second person plural imperatives that state advice: okuyun, bilin, olun.
_PLURAL_IMPERATIVE = re.compile(
    r"(?:bil|ol|oku|tanı|başar|ver|ed|yap|dene|düşün|gir|seç|sev|çalış|koru|"
    r"unut|hatırla|öğren|sor|dinle|izle|kur|başla|bırak|al|üret)"
    r"(?:[ıiuü]n|y[ıiuü]n)(?:uz|iz)?"
)
_ENUMERATION = re.compile(
    r"^\s*(?:bir|iki|üç|dört|beş|birinci|ikinci|üçüncü|dördüncü|beşinci)\s*[,:]",
    re.IGNORECASE,
)
_CUE = re.compile(
    r"^(?:şimdi|peki|bakın bir örnek|bir örnek vereyim|ben kısaca|ben kendi|"
    r"gelelim|dolayısıyla|o zaman önünüzde|ve benim şöyle bir|son olarak|ilk olarak|"
    r"bir de şunu|özetleyelim|özetle|konumuz|bugünkü konumuz)\b"
)
_CONTINUATION = re.compile(
    r"^(?:çünkü|bu yüzden|o yüzden|bu nedenle|"
    r"(?:(?:ve |ama |sonra |şimdi )?(?:o|bu|bunlar|onlar|onu|bunu|bunun|onun|buna|ona)\b)|"
    r"(?:neden|niye|peki nasıl)\s*$)"
)
_CLOSING = re.compile(
    r"^(?:sonuç olarak|sonuçta|özetle|kısacası|dolayısıyla|bu nedenle|bu yüzden|"
    r"o yüzden|o zaman|demek ki|netice itibarıyla|işte bu yüzden)\b"
)
_PAST = re.compile(
    r".{2,}(?:[dt][ıiuü](?:m|k|n|n[ıiuü]z|l[ae]r)?|m[ıiuü]ş(?:t[ıiuü])?|"
    r"[ıiuü]?yor(?:du|dum|duk|lar|dular)?)"
)
_STORY_OPENING = re.compile(
    r"^(?:bir gün|çocukken|hatırlıyorum|ben (?:kısaca|kendi)|babam|annem|"
    r"o dönemde|o zamanlar|yıllar önce)\b"
)
STOPWORDS = frozenset(
    "ve bir bu şu o da de ki mi mı mu mü ne ben sen siz biz onu bunu için ile ama "
    "gibi çok daha en yani işte şey kardeşim arkadaşlar bakın evet hayır olarak var "
    "yok değil zaten diye sonra şimdi böyle öyle kadar her hiç ya ise hani bile "
    "olmak olur oldu olan olarak olacak olsun onlar bunlar şunlar sizin bizim benim "
    "onun bunun çünkü eğer artık tabii elbette aslında".split()
)


def thesis_strength(text: str) -> float:
    """Score how strongly a sentence states a claim (0, 1 or 2)."""
    hits = sum(
        bool(
            _THESIS_WORD.fullmatch(word)
            or _DIRECTIVE.fullmatch(word)
            or _PLURAL_IMPERATIVE.fullmatch(word)
            or _IMPERATIVE.fullmatch(word)
        )
        for word in tokens(text)
    )
    return float(min(hits, 2))


def enumerates(text: str) -> bool:
    """Recognize a numbered point such as 'İki, ...'."""
    return bool(_ENUMERATION.match(normalize("NFC", text)))


def discourse_cue(words: tuple[str, ...]) -> bool:
    """Recognize a spoken transition that opens a new point."""
    joined = " ".join(words)
    return bool(_CUE.match(joined) or _SECTION_START.match(joined))


def opens_example(words: tuple[str, ...]) -> bool:
    """Recognize a transition from a claim to an illustration."""
    return words[:3] in {("bakın", "bir", "örnek"), ("bir", "örnek", "vereyim")}


def continues_topic(words: tuple[str, ...]) -> bool:
    """Recognize explicit links back to the preceding point."""
    return bool(_CONTINUATION.match(" ".join(words))) or (
        len(words) > 1 and words[-1] in {"da", "de"}
    )


def closes_argument(words: tuple[str, ...]) -> bool:
    """Recognize a sentence that draws a conclusion."""
    return bool(_CLOSING.match(" ".join(words)))


def narrates(words: tuple[str, ...]) -> bool:
    """Recognize a narrative sentence (past or storytelling present tense)."""
    return bool(words) and bool(_PAST.fullmatch(words[-1]))


def opens_story(words: tuple[str, ...]) -> bool:
    """Recognize the opening of an anecdote."""
    return bool(_STORY_OPENING.match(" ".join(words))) or (
        bool(words) and words[-1] == "hatırlıyorum"
    )


def has_number(words: tuple[str, ...]) -> bool:
    """Check for digits, which v1.0 rewarded and the argument path does not."""
    return any(word.isdigit() for word in words)


def stems(words: tuple[str, ...]) -> tuple[str, ...]:
    """Reduce content words to five-letter stems for cohesion and repetition."""
    return tuple(
        word[:5]
        for word in words
        if len(word) > 2
        and word not in STOPWORDS
        and not word.isdigit()
        and not _THESIS_WORD.fullmatch(word)
    )
