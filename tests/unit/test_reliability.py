"""Check post-decode guards on synthetic Turkish and English sentences."""

import pytest

from klipper.asr.timeline import sentences
from klipper.domain import Range, Sentence, Word


def classify(text: str) -> list[Sentence]:
    """Run the real sentence splitter with synthetic word times."""
    return sentences(
        [
            Word(
                id=f"w{i}",
                range=Range(start_ms=i * 100, end_ms=(i + 1) * 100),
                text=word,
            )
            for i, word in enumerate(text.split())
        ]
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("yorulur yorulur yorulur yorulur...", "repetition"),
        ("Yolun. " * 40, "repetition"),
        ("Bak şimdi, bak şimdi, bak şimdi, bak şimdi!", "repetition"),
        ("Buraya kadar geldik. " * 4, "repetition"),
        ("Hep hep aynı hep aynı aynı hep hep.", "repetition"),
        ("İZLEDİĞİNİZ İÇİN TEŞEKKÜRLER!", "boilerplate"),
        ("İzlediğiniz için teşekkür ederim.", "boilerplate"),
        ("Abone olmayı unutmayın.", "boilerplate"),
        ("Kanalımıza abone olmayı unutmayın!", "boilerplate"),
        ("ALTYAZI M.K.", "boilerplate"),
        ("Altyazı M. K.", "boilerplate"),
        ("Because coffee contains neither fat nor cholesterol...", "english"),
        ("The point is that you need to rest.", "english"),
        ("I do.", "english"),
        ("It has to do so.", "english"),
    ],
)
def test_unreliable(text: str, reason: str) -> None:
    result = classify(text)
    assert result and all(
        s.unreliable and f"unreliable:{reason}" in s.flags for s in result
    )


@pytest.mark.parametrize(
    "text",
    [
        "Evet evet, tam olarak bunu söylemek istedim.",
        "Hayır, hayır, hayır!",
        "Sabah kahvemi genelde evde içerim.",
        "İki yıldır aynı mahallede oturuyoruz.",
        "Bugün yağmur bekleniyor, yanınıza şemsiye alın.",
        "Bize zaman ayırdığınız için teşekkür ederim.",
        "Bu sezon takımın savunması nasıl değişti?",
        "Ben de bazen o yoldan giderim.",
        "Tarih belli olunca haber veririz.",
        "Her an her yerde.",
        "Can geldi.",
        "On dakika sonra tekrar ara.",
        "Biletler yarın sabah dokuzda satışa çıkıyor.",
        "The Last of Us dizisini izlediniz mi?",
        "The Office ve You dizilerini seviyorum.",
        "Bir ileri bir geri bir ileri bir geri.",
        "Abone olmayı unutmayın demek bana garip geliyor.",
        "The ve and kelimelerini biliyoruz.",
        "As vale geldi.",
        "Ufak, yaramaz it.",
        "He, tamam.",
        "He abi aynen.",
    ],
)
def test_normal_speech(text: str) -> None:
    assert not any(s.flags for s in classify(text))


def test_only_sentences_inside_the_loop_are_marked() -> None:
    result = classify("Başlayalım. Yolun. Yolun. Yolun. Yolun. Yarın devam ederiz.")
    assert [s.unreliable for s in result] == [False, True, True, True, True, False]
