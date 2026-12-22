from itertools import combinations
from pathlib import Path
from uuid import UUID

import pytest

from klipper.desktop import strings
from klipper.domain import Annotation, Range, Sentence, Transcript
from klipper.errors import KlipperError
from klipper.selection import (
    MAX_CLIP_MS,
    MIN_CLIP_MS,
    PREFERRED_MAX_MS,
    SENSITIVITIES,
    THRESHOLDS,
    confidence_text,
    range_with_question,
    select_candidates,
    validate_maximum,
)
from klipper.selection._text import context_flags, thesis_strength

FIXTURES = Path(__file__).parents[1] / "fixtures"


def make_transcript(*entries: tuple[int, int, str, bool]) -> Transcript:
    return Transcript(
        schema_version=1,
        project_id=UUID("12ae9c47-573b-430c-94af-5a50d603ba89"),
        source_sha256="a" * 64,
        model_id="synthetic-model",
        model_sha256="b" * 64,
        engine_version="0.0.0",
        language="tr",
        cache_key="synthetic-cache",
        words=[],
        sentences=[
            Sentence(
                id=f"s{index}",
                range=Range(start_ms=start, end_ms=end),
                text=text,
                word_ids=[],
                complete=complete,
                flags=[],
            )
            for index, (start, end, text, complete) in enumerate(entries)
        ],
    )


def test_sleep_monologue_yields_distinct_points() -> None:
    transcript = Transcript.model_validate_json(
        (FIXTURES / "monolog_uyku_transcript.json").read_bytes()
    )
    result = select_candidates(transcript)
    candidates = result.candidates
    assert len(candidates) >= 3
    assert [c.id for c in candidates] == [
        c.id for c in select_candidates(transcript).candidates
    ]
    assert candidates == sorted(candidates, key=lambda c: c.range.start_ms)
    for left, right in combinations(candidates, 2):
        assert set(left.sentence_ids).isdisjoint(right.sentence_ids)
    for candidate in candidates:
        assert not candidate.first_sentence.startswith("Merhaba arkadaşlar.")
        duration = candidate.range.end_ms - candidate.range.start_ms
        assert MIN_CLIP_MS <= duration <= PREFERRED_MAX_MS
        assert 0 < candidate.score <= 1
        assert candidate.score >= THRESHOLDS["rules"]["balanced"]
        assert candidate.reasons[1].startswith("Anahtar cümle: “")
        detail = result.details[candidate.id]
        assert detail.path == "rules" and detail.key_sentence
        assert len(detail.title) <= 42


TOPICS = [
    ("uyku", "gece", "yatak"),
    ("kahvaltı", "sabah", "yumurta"),
    ("yürüyüş", "park", "adım"),
    ("kitap", "sayfa", "roman"),
    ("tasarruf", "kumbara", "harcama"),
    ("bahçe", "toprak", "fide"),
    ("müzik", "nota", "piyano"),
    ("yabancı dil", "kelime", "gramer"),
    ("ekran", "telefon", "bildirim"),
    ("su", "bardak", "susuzluk"),
    ("dostluk", "arkadaş", "sadakat"),
    ("yemek", "tencere", "tarif"),
    ("bisiklet", "pedal", "zincir"),
    ("matematik", "denklem", "problem"),
    ("deniz", "dalga", "kıyı"),
    ("resim", "fırça", "tuval"),
    ("satranç", "piyon", "hamle"),
    ("kamp", "çadır", "ateş"),
    ("fotoğraf", "objektif", "ışık"),
    ("gönüllülük", "dernek", "yardım"),
    ("tiyatro", "sahne", "replik"),
]


def argument_talk(topics=TOPICS) -> Transcript:
    """One 32-second argument per topic: transition, setup and a claim."""
    entries = []
    start = 0
    for topic, part, other in topics:
        for text in (
            f"Şimdi {topic} konusuna gelelim.",
            f"{topic.capitalize()} ile ilgili çoğu insan {part} meselesini hafife alıyor.",
            f"Oysa {part} ve {other} birbirine bağlı.",
            f"Benim gözlemim şu, {other} düzeni bozulunca {topic} da bozuluyor.",
            f"Bu yüzden {topic} için {other} düzenine mutlaka dikkat etmek lazım.",
        ):
            entries.append((start, start + 6000, text, True))
            start += 6400
    return make_transcript(*entries)


def test_automatic_returns_every_distinct_argument() -> None:
    transcript = argument_talk()
    result = select_candidates(transcript)
    assert len(result.candidates) == 21
    assert result.maximum is None and not result.over_limit
    starts = [c.range.start_ms for c in result.candidates]
    assert starts == [index * 5 * 6400 for index in range(21)]
    assert all(c.first_sentence.startswith("Şimdi ") for c in result.candidates)


def test_adjacent_sections_with_the_same_thesis_are_joined() -> None:
    text = (
        "Şimdi okulda su tasarrufu konusuna gelelim.",
        "Okulda su tasarrufu yapmak çok önemli.",
        "Yaşanan kuraklık yüzünden okulda her damla su değerli.",
        "Şimdi okulda su tasarrufu için bir çözüm düşünelim.",
        "Okulda su tasarrufu için sızıntıları gidermek şart.",
        "Sonuç olarak okulda su tasarrufu yapmalıyız.",
    )
    transcript = make_transcript(
        *((i * 8_000, (i + 1) * 8_000, line, True) for i, line in enumerate(text))
    )
    (candidate,) = select_candidates(transcript).candidates
    assert candidate.range.start_ms < 24_000 < candidate.range.end_ms


@pytest.mark.parametrize(
    ("maximum", "expected"), [(1, 1), (10, 10), (21, 21), (50, 21)]
)
def test_maximum_is_an_upper_bound_only(maximum: int, expected: int) -> None:
    result = select_candidates(argument_talk(), maximum=maximum)
    assert len(result.candidates) == expected
    assert len(result.over_limit) == 21 - expected
    assert result.maximum == maximum


@pytest.mark.parametrize("value", [0, -1, 1.5, True, "3", 1000])
def test_invalid_maximum_is_rejected_in_turkish(value) -> None:
    with pytest.raises(ValueError, match="1–999 arasında"):
        validate_maximum(value)
    with pytest.raises(ValueError):
        select_candidates(argument_talk(TOPICS[:1]), maximum=value)


def test_no_argument_gives_zero_clips_with_a_reason() -> None:
    transcript = make_transcript(
        (0, 8000, "Merhaba arkadaşlar.", True),
        (8000, 16000, "Bugün hava güneşliydi.", True),
        (16000, 24000, "Sokakta biraz yürüdük.", True),
        (24000, 32000, "Sonra eve döndük.", True),
        (32000, 40000, "Akşam yemek yedik.", True),
    )
    for sensitivity in SENSITIVITIES:
        result = select_candidates(transcript, sensitivity=sensitivity)
        assert result.candidates == []
        assert "argüman bulunamadı" in result.elimination_reasons[0]
        assert "eşiği" in result.elimination_reasons[0]


def test_sensitivity_orders_the_number_of_clips() -> None:
    transcript = Transcript.model_validate_json(
        (FIXTURES / "monolog_uyku_transcript.json").read_bytes()
    )
    counts = [
        len(select_candidates(transcript, sensitivity=level).candidates)
        for level in ("selective", "balanced", "generous")
    ]
    assert counts == sorted(counts)
    everything = select_candidates(transcript, sensitivity="generous")
    assert len(everything.candidates) + len(everything.below_threshold) >= counts[-1]
    with pytest.raises(ValueError, match="hassasiyet"):
        select_candidates(transcript, sensitivity="loose")


@pytest.mark.parametrize(
    ("duration", "expected"),
    [(14_999, 0), (15_000, 1), (90_000, 1), (90_001, 0)],
)
def test_single_argument_window_limits(duration: int, expected: int) -> None:
    text = "Şimdi şunu söyleyeyim, düzenli uyumak şart ve erken yatmak lazım."
    transcript = make_transcript((100, 100 + duration, text, True))
    result = select_candidates(transcript)
    assert len(result.candidates) == expected
    if not expected:
        assert "15–180" in result.elimination_reasons[-1]


_STEPS = [
    ("öğretmen maaşı", "öğretmenler ek işe gidiyor"),
    ("sınıf mevcudu", "sınıflar kırk kişiyi buluyor"),
    ("müfredat", "müfredat her yıl değişiyor"),
    ("okul binası", "binalar eskiyor"),
    ("veli katılımı", "veliler okula gelmiyor"),
    ("rehberlik", "rehber öğretmen yetmiyor"),
    ("kütüphane", "kütüphaneler kapalı kalıyor"),
    ("laboratuvar", "deney yapılmıyor"),
    ("ölçme", "sınavlar ezbere dayanıyor"),
]


def _long_argument(steps: int) -> Transcript:
    """One coherent argument: a claim every 24 s, then a conclusion."""
    entries = [(0, 4000, "Şimdi eğitim sistemine gelelim.", True)]
    start = 4000
    for topic, problem in _STEPS[:steps]:
        for text in (
            f"Eğitim sisteminde {topic} meselesini çözmek şart.",
            f"Eğitim sisteminde bugün {problem}.",
            f"Eğitim sisteminde {topic} yüzünden öğrenciler geride kalıyor.",
            f"Eğitim sisteminde {topic} herkesi etkiliyor.",
        ):
            entries.append((start, start + 6000, text, True))
            start += 6000
    entries.append(
        (start, start + 5000, "Bu yüzden eğitim sistemini değiştirmek lazım.", True)
    )
    return make_transcript(*entries)


def test_long_clip_needs_and_names_a_reason() -> None:
    transcript = _long_argument(5)
    (candidate,) = select_candidates(transcript).candidates
    duration = candidate.range.end_ms - candidate.range.start_ms
    assert PREFERRED_MAX_MS < duration <= MAX_CLIP_MS
    assert any(reason.startswith("Uzun (") for reason in candidate.reasons)
    detail = select_candidates(transcript).details[candidate.id]
    assert detail.long_reason and "90 sn" in detail.long_reason


def test_never_longer_than_three_minutes() -> None:
    transcript = _long_argument(9)
    (candidate,) = select_candidates(transcript, sensitivity="generous").candidates
    assert candidate.range.end_ms - candidate.range.start_ms <= MAX_CLIP_MS


@pytest.mark.parametrize("duration", [180_000, 180_001])
def test_duration_cap_never_splits_one_argument(duration: int) -> None:
    sentences = [
        "Şimdi suyu neden korumamız gerektiğini anlatalım.",
        "Su tasarrufu şart, kuraklığa hazırlık çok önemli.",
        "Çünkü yağış azaldığında barajlarda su birikmiyor.",
        "Su kaybı azaldığında barajlar daha uzun süre dayanır.",
        "Bu yüzden şebekede su kaybını önlemek şart.",
        "Sonuç olarak şehirler su tasarrufu yapmalı.",
    ]
    entries = [
        (index * 30_000, (index + 1) * 30_000 if index < 5 else duration, text, True)
        for index, text in enumerate(sentences)
    ]
    (candidate,) = select_candidates(make_transcript(*entries)).candidates
    assert candidate.range.end_ms - candidate.range.start_ms <= MAX_CLIP_MS
    assert candidate.sentence_ids[-1] == "s5"
    assert "s2" in candidate.sentence_ids


WATER_ARGUMENT = (
    "Şimdi suyu neden korumamız gerektiğini anlatalım.",
    "Su tasarrufu şart, kuraklığa hazırlık çok önemli.",
    "Çünkü yağış azaldığında barajlarda su birikmiyor.",
    "Su kaybı azaldığında barajlar daha uzun süre dayanır.",
    "Bu yüzden şebekede su kaybını önlemek şart.",
    "Sonuç olarak şehirler su tasarrufu yapmalı.",
)


@pytest.mark.parametrize("sentence_ms", [5_000, 8_000])
@pytest.mark.parametrize("duration", [180_000, 180_001])
def test_one_argument_never_becomes_two_clips(duration: int, sentence_ms: int) -> None:
    # Long sentences leave a cohesion valley before the conclusion; the
    # conclusion used to open a second clip together with the next remark.
    entries = [
        (index * 30_000, (index + 1) * 30_000 if index < 5 else duration, text, True)
        for index, text in enumerate(WATER_ARGUMENT)
    ]
    start = duration + 1_000
    for index, text in enumerate(
        (
            "Bunu yapmak kolay değil.",
            "Ama yapılması gereken belli.",
            "Önemli olan başlamak.",
        )
    ):
        begin = start + index * sentence_ms
        entries.append((begin, begin + sentence_ms - 400, text, True))
    result = select_candidates(make_transcript(*entries), sensitivity="balanced")
    water = {f"s{index}" for index in range(len(WATER_ARGUMENT))}
    clips = [
        candidate
        for candidate in [*result.candidates, *result.below_threshold]
        if water & set(candidate.sentence_ids)
    ]
    assert len(clips) == 1
    (clip,) = clips
    assert clip in result.candidates
    assert clip.range.end_ms - clip.range.start_ms <= MAX_CLIP_MS
    assert {"s1", "s5"} <= set(clip.sentence_ids)
    assert set(clip.sentence_ids) <= water


def test_short_argument_stays_short_without_reason() -> None:
    transcript = argument_talk(TOPICS[:2])
    for candidate in select_candidates(transcript).candidates:
        assert candidate.range.end_ms - candidate.range.start_ms <= PREFERRED_MAX_MS
        assert not any(reason.startswith("Uzun (") for reason in candidate.reasons)


def test_rhetorical_question_does_not_outrank_claims() -> None:
    """In a monologue a question opens a point; it is not an interview."""
    transcript = make_transcript(
        (0, 3000, "Peki neden?", True),
        (3000, 12000, "Çünkü insanlar yoruldu ve dağıldı.", True),
        (12000, 20000, "Herkes kendi işine baktı.", True),
        (20000, 23000, "Şimdi asıl meseleye gelelim.", True),
        (23000, 32000, "Dinlenmek her şeyden önemli.", True),
        (32000, 41000, "Bu yüzden haftada bir gün tatil şart.", True),
    )
    result = select_candidates(transcript, sensitivity="generous")
    best = max(result.candidates, key=lambda c: c.score)
    assert best.first_sentence == "Şimdi asıl meseleye gelelim."
    assert all(detail.kind != "soru-cevap" for detail in result.details.values())
    assert all(
        "Soru ve cevabı tam" not in candidate.reasons
        for candidate in [*result.candidates, *result.below_threshold]
    )


def test_numbers_are_not_rewarded() -> None:
    listing = make_transcript(
        (0, 8000, "İlk 100 kişi 3 yıl çalıştı.", True),
        (8000, 16000, "Sonra 200 kişi 5 yıl çalıştı.", True),
        (16000, 24000, "Toplam 4000 saat oldu.", True),
    )
    assert select_candidates(listing).candidates == []


def test_anecdote_counts_as_an_argument() -> None:
    transcript = make_transcript(
        (0, 4000, "Bir gün babam beni köye götürdü.", True),
        (4000, 9000, "Köyde okul yoktu.", True),
        (9000, 14000, "Çocuklar tarlada çalışıyordu.", True),
        (14000, 19000, "Babam orada okumak için yalvardı.", True),
        (19000, 24000, "Sonunda şehre gitti.", True),
        (24000, 30000, "Okumak hayatı değiştirir, bunu asla unutmamak lazım.", True),
    )
    result = select_candidates(transcript)
    (candidate,) = result.candidates
    assert result.details[candidate.id].kind == "anekdot"
    assert "Hikâye veya anekdot" in candidate.reasons


def test_repeated_thesis_is_kept_once() -> None:
    claim = "Milli olmak için evrensel olmak şart."
    transcript = make_transcript(
        (0, 3000, "Şimdi bir söz söyleyeyim.", True),
        (3000, 9000, claim, True),
        (9000, 18000, "Bunu herkes duymalı.", True),
        (18000, 24000, "Bakın ekonomi de böyle işler.", True),
        (60000, 63000, "Şimdi toparlayalım.", True),
        (63000, 69000, claim, True),
        (69000, 78000, "Dünyayı tanımadan olmaz.", True),
    )
    result = select_candidates(transcript, sensitivity="generous")
    keys = [result.details[c.id].key_sentence for c in result.candidates]
    assert keys.count(claim) == 1


def test_candidate_id_ignores_order_and_follows_content() -> None:
    transcript = argument_talk(TOPICS[:3])
    first = select_candidates(transcript).candidates
    capped = select_candidates(transcript, maximum=1).candidates
    assert capped[0].id in {c.id for c in first}
    changed = transcript.model_copy(deep=True)
    changed.sentences[1].text = "Başka bir cümle."
    assert select_candidates(changed).candidates[0].id != first[0].id


def test_editorial_topic_and_corrected_text_are_used():
    transcript = make_transcript(
        (0, 30_000, "Bugün stüdyodayız.", True),
        (40_000, 45_000, "Bu yıl ne değişti?", True),
        (45_000, 76_000, "Veriler güncellendi.", True),
    )
    annotations = [
        Annotation(sentence_id="s0", speaker="sunucu", topics=[]),
        Annotation(sentence_id="s1", speaker="sunucu", topics=[]),
        Annotation(
            sentence_id="s2",
            speaker="konuk",
            corrected_text="İşsizlik oranı düştü, bu çok önemli.",
            topics=["İşgücü Piyasası"],
        ),
    ]
    result = select_candidates(transcript, annotations, topics=["İŞGÜCÜ PİYASASI"])
    best = max(result.candidates, key=lambda c: c.score)
    assert "s2" in best.sentence_ids
    assert "Konu eşleşmesi" in best.reasons
    assert any("İşsizlik oranı düştü" in r for r in best.reasons)


def test_interview_answer_with_its_question_is_an_argument():
    transcript = make_transcript(
        (0, 4_000, "İstihdam nasıl değişti?", True),
        (4_000, 30_000, "Yeni işler açıldı.", True),
    )
    annotations = [
        Annotation(sentence_id="s0", speaker="sunucu", topics=[]),
        Annotation(sentence_id="s1", speaker="konuk", topics=[]),
    ]
    (candidate,) = select_candidates(transcript, annotations).candidates
    assert candidate.first_sentence == "İstihdam nasıl değişti?"
    assert "Soru ve cevabı tam" in candidate.reasons


def test_answer_without_its_question_is_flagged():
    transcript = make_transcript(
        (0, 3_000, "Peki neden?", True),
        (3_000, 4_000, "Hmm.", True),
        (4_000, 30_000, "Gelirler azaldı; tasarruf şart ve bütçe önemli.", True),
    )
    transcript.sentences[1].flags.append("unreliable:repetition")
    (candidate,) = select_candidates(transcript, sensitivity="generous").candidates
    assert candidate.sentence_ids == ["s2"]


def test_context_dependent_opening_warns():
    transcript = make_transcript(
        (0, 15_000, "Evet, gelirler azaldı ve tasarruf şart.", True),
        (15_000, 30_000, "Bu yüzden bütçeyi korumak çok önemli.", True),
    )
    (candidate,) = select_candidates(transcript, sensitivity="generous").candidates
    assert ("soru_eksik", "Evet") in [(f.kind, f.match) for f in candidate.flags]


def test_incomplete_sentences_are_never_clipped():
    transcript = make_transcript(
        (0, 35_000, "Gelirler bu ay", False),
        (35_000, 44_000, "Bunun nedeni ise", False),
    )
    result = select_candidates(transcript)
    assert result.candidates == []
    assert any("eksik veya boş cümle" in r for r in result.elimination_reasons)


def test_flags_are_reported_with_the_matched_text():
    transcript = make_transcript((0, 30_000, "Toplantı yapıldı.", True))
    annotations = [
        Annotation(
            sentence_id="s0",
            speaker="bilinmiyor",
            corrected_text="Dün Mehmet Ş. almayın dedi. Önerim şu işi yapın ve önlem almalısınız.",
            topics=[],
        )
    ]
    (candidate,) = select_candidates(
        transcript, annotations, sensitivity="generous"
    ).candidates
    assert {(flag.kind, flag.match) for flag in candidate.flags} == {
        ("kisi_kurum_adi", "Mehmet Ş."),
        ("olumsuzluk", "almayın"),
        ("tavsiye", "Önerim"),
        ("tavsiye", "yapın"),
        ("tavsiye", "almalısınız"),
    }
    assert candidate.first_sentence == annotations[0].corrected_text
    for flag in candidate.flags:
        assert any(flag.match in reason for reason in candidate.reasons)


@pytest.mark.parametrize(
    "text",
    ["Almayın", "yapma", "gelmedi", "gelmeyecek", "Değil", "yok", "asla", "sakın"],
)
def test_negation_flag_preserves_matched_expression(text: str):
    assert ("olumsuzluk", text) in list(context_flags(f"{text} diye uyardı."))


@pytest.mark.parametrize(
    "phrase",
    [
        "satın alma",
        "karar alma",
        "yatırım yapma",
        "işe alma süreci",
        "seçim yapma hakkı",
    ],
)
def test_verbal_nouns_and_address_are_neutral(phrase: str):
    assert list(context_flags(f"Bakın, {phrase} önemli.")) == []


def test_names_exclude_sentence_openers():
    text = "Bugün Ankara konuşuldu. Sonuçta Türkiye kazandı. Bunu Erdoğan söyledi."
    assert [m for k, m in context_flags(text) if k == "kisi_kurum_adi"] == [
        "Ankara",
        "Türkiye",
        "Erdoğan",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Siz bizi iyi tanıyorsunuz.",
        "Yani Siz haklısınız.",
        "Ben Şimdi bunu anladım.",
        "Bu Böyle olmaz.",
        "Dinledik. “Yani Ben öyle düşünmedim.”",
        "Evet, Siz devam edin. Peki, Bu nasıl oldu?",
        "Tamam, SİZ BİZİ duyuyorsunuz.",
        "Toplantıda Siz ne dediniz?",
        "Yağmur başladı.",
        "Birleşmiş iki parça gördüm.",
        "Ayşe Siz ne dediniz?",
        "Galiba Siz yanıldınız.",
        "Aslında Ben de düşündüm.",
        "Hocam Siz devam edin.",
        "Herkese Merhaba.",
    ],
)
def test_discourse_markers_are_not_name_warnings(text: str) -> None:
    assert not [
        match for kind, match in context_flags(text) if kind == "kisi_kurum_adi"
    ]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Ayşe Yılmaz toplantıya geldi.", "Ayşe Yılmaz"),
        ("Yani Ayşe Kaya katılacak.", "Ayşe Kaya"),
        ("Siz Murat Bey ile konuşun.", "Murat Bey"),
        ("Ayşe Hanım geldi.", "Ayşe Hanım"),
        ("Dün, Deniz geldi.", "Deniz"),
        ("Ben Elif ile konuştum.", "Elif"),
        ("Peki, Burak katılacak.", "Burak"),
        ("Hani Özgür aramıştı.", "Özgür"),
        ("Bunu Ece söyledi.", "Ece"),
        ("Yağmur Akın katıldı.", "Yağmur Akın"),
        ("Toplantıya bugün İnci geldi.", "İnci"),
        ("Konuyu önce Şule anlattı.", "Şule"),
        ("Ömer'le konuşacağız.", "Ömer"),
        ("Çağla’yı dinledik.", "Çağla"),
        ("Derken Gökçe geldi.", "Gökçe"),
        ("Bugün İpek burada.", "İpek"),
        ("Bu Işıl için önemli.", "Işıl"),
        ("Şimdi Kerem Başar burada.", "Kerem Başar"),
        ("Bunu C. K. Demir yazdı.", "C. K. Demir"),
        ("Mehmet Ali Kılıç katılacak.", "Mehmet Ali Kılıç"),
        ("ODTÜ duyurdu.", "ODTÜ"),
        ("Yani TÜBİTAK destekliyor.", "TÜBİTAK"),
        ("Sayın Ankara Üniversitesi ekibi geldi.", "Ankara Üniversitesi"),
        (
            "İstanbul Teknik Üniversitesi toplantı düzenledi.",
            "İstanbul Teknik Üniversitesi",
        ),
        ("Yani Yeşilay bu projede.", "Yeşilay"),
        ("Bakın, Kızılay burada.", "Kızılay"),
        ("Birleşmiş Milletler toplantı düzenledi.", "Birleşmiş Milletler"),
        ("Dün, Türk Dil Kurumu açıkladı.", "Türk Dil Kurumu"),
        ("TRT Akşam duyurdu.", "TRT Akşam"),
        ("Boğaziçi Üniversitesi Şimdi açıkladı.", "Boğaziçi Üniversitesi"),
    ],
)
def test_labeled_names_survive_filter(text: str, name: str) -> None:
    assert [
        match for kind, match in context_flags(text) if kind == "kisi_kurum_adi"
    ] == [name]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Dün Ben'i aradım.", "Ben"),
        ("Dün Ben’i aradım.", "Ben"),
        ("Ahmet Yılmaz geldi.", "Ahmet Yılmaz"),
        ("Dün Ben Stiller konuştu.", "Ben Stiller"),
        ("Dün Ben Stiller ile tanıştım.", "Ben Stiller"),
        ("Sahnede Ben Stiller konuştu.", "Ben Stiller"),
        ("Dün sahnede Ben konuştu.", "Ben"),
        ("Ben Çankaya dershanesine gidiyordum.", "Çankaya"),
        ("Danimarka Neden Danimarka dedin?", "Danimarka"),
        ("Bugün Ben Affleck konuştu.", "Ben Affleck"),
        ("Ben Affleck konuştu.", "Affleck"),
        ("Ben İstanbul doğumluyum.", "İstanbul"),
        ("Ben İngilizce öğreniyorum.", "İngilizce"),
        ("Ben Stiller geldi.", "Stiller"),
        ("Dün Ben Stiller’ı gördüm.", "Ben Stiller"),
        ("Bugün Ben Affleck’in filmi çıktı.", "Ben Affleck"),
        ("Dün Ben Foster’ın maçını izledim.", "Ben Foster"),
        ("Dün Ben İstanbul’a gittim.", "İstanbul"),
        ("Dün Bu Şehir gösterildi.", "Bu Şehir"),
        ("Sahnede Siz Biz ekibi vardı.", "Siz Biz"),
        ("Ben Ankara'da doğdum.", "Ankara"),
        # Ankara is not a known place start, so accept the ambiguous full match.
        ("Bugün Ben Ankara’ya gittim.", "Ben Ankara"),
        ("Ben Abdullah Ezik.", "Abdullah Ezik"),
        ("Gittim İzmir Özel Türk Koleji'ni gördüm.", "İzmir Özel Türk Koleji"),
        ("Kitabı Orhan Pamuk yazdı.", "Orhan Pamuk"),
        ("Romanı Orhan Pamuk yazdı.", "Orhan Pamuk"),
        ("Tülin Özen konuştu.", "Tülin Özen"),
        ("Cem Yiğit Üzümoğlu konuştu.", "Cem Yiğit Üzümoğlu"),
        ("Orada Michelangelo 'nun cevabı var.", "Michelangelo"),
    ],
)
def test_name_warnings_keep_names_without_sentence_openers(
    text: str, name: str
) -> None:
    assert [
        match for kind, match in context_flags(text) if kind == "kisi_kurum_adi"
    ] == [name]


def test_name_warnings_do_not_affect_candidate_scores_or_ranking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcript = argument_talk()
    transcript.sentences[1].text += " Bugün Ben Ankara’ya gittim."
    with_warnings = select_candidates(transcript, maximum=10)
    assert any(
        flag.kind == "kisi_kurum_adi" and flag.match == "Ben Ankara"
        for candidate in with_warnings.candidates + with_warnings.over_limit
        for flag in candidate.flags
    )

    def without_name_flags(text: str):
        return (flag for flag in context_flags(text) if flag[0] != "kisi_kurum_adi")

    monkeypatch.setattr("klipper.selection.context_flags", without_name_flags)
    without_warnings = select_candidates(transcript, maximum=10)
    assert [(c.id, c.score) for c in with_warnings.candidates] == [
        (c.id, c.score) for c in without_warnings.candidates
    ]
    assert [(c.id, c.score) for c in with_warnings.over_limit] == [
        (c.id, c.score) for c in without_warnings.over_limit
    ]


@pytest.mark.parametrize(
    ("score", "path", "label", "tooltip"),
    [
        (0.699, "rules", "Orta", "Puan 0,699"),
        (0.6999999999999998, "rules", "Orta", "Puan 0,6999999999999998"),
        (0.7, "rules", "Güçlü", "Puan 0,70"),
        (0.599, "deep", "Zayıf", "Puan 0,599"),
        (0.749, "deep", "Orta", "Puan 0,749"),
        (-0.1, "rules", "Zayıf", "Puan -0,10"),
        (float("nan"), "rules", "—", "geçersiz puan"),
    ],
)
def test_confidence_tooltip_preserves_threshold_precision(
    score: float, path: str, label: str, tooltip: str
) -> None:
    assert confidence_text(score, path) == (label, tooltip)


def test_confidence_uses_catalogue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(strings, "CONFIDENCE_STRONG", "Strong")
    monkeypatch.setattr(strings, "CONFIDENCE_SCORE", "Score {score}")
    monkeypatch.setattr(strings, "CONFIDENCE_LEGACY", "Legacy score")
    assert confidence_text(0.7, dots=True) == ("Strong ●●●●○", "Score 0,70")
    assert confidence_text(7) == ("—", "Legacy score")


@pytest.mark.parametrize(
    ("text", "strength"),
    [
        ("Motivasyon içeriden gelmek zorunda.", 1),
        ("Milli olmak için evrensel olmak şart.", 1),
        ("En az bir yabancı dil bilin.", 1),
        ("Eğitiminize önem verin, bu çok önemli.", 2),
        ("Kıpırdayamıyor kadın.", 0),
        ("Okulun bahçesi büyüktü.", 0),
        ("Satın alma süreci uzadı.", 0),
    ],
)
def test_thesis_cues(text: str, strength: int):
    assert thesis_strength(text) == strength


_VERBAL_NOUNS = [
    "gelmesini",
    "yapılmasının",
    "seyretmesini",
    "düşmesini",
    "beklemesi",
    "olmasına",
    "almasını",
    "gelmesinde",
    "vermesinden",
    "düşmemizi",
    "bilmesi",
]
_NEGATIONS = [
    "gelmeyecek",
    "almamalı",
    "yatırmayın",
    "vermiyorum",
    "bilmem",
    "yapmadı",
    "gelmesin",
    "gitmedi",
    "değil",
    "yok",
    "sakın",
    "asla",
]


def _negations(text: str) -> list[str]:
    return [m for kind, m in context_flags(text) if kind == "olumsuzluk"]


@pytest.mark.parametrize("word", _VERBAL_NOUNS)
def test_verbal_noun_inflections_are_not_negation(word: str):
    assert _negations(f"Onun {word} önemliydi") == []


@pytest.mark.parametrize("word", _NEGATIONS)
def test_negative_verbs_are_flagged(word: str):
    assert _negations(f"Onun {word} dedi") == [word]


@pytest.mark.parametrize("title", ["Bey", "Hanım", "Bay", "Bayan", "Dr", "Prof"])
def test_bare_titles_are_not_names(title: str):
    assert not [
        m for k, m in context_flags(f"Dün {title} geldi.") if k == "kisi_kurum_adi"
    ]
    assert not [
        m for k, m in context_flags(f"Dün {title}. geldi.") if k == "kisi_kurum_adi"
    ]


def test_name_with_title_stays_one_name():
    names = [
        m for k, m in context_flags("Dün Murat Bey geldi.") if k == "kisi_kurum_adi"
    ]
    assert names == ["Murat Bey"]


def test_unreliable_intervals_are_excluded_and_counted() -> None:
    transcript = make_transcript(
        (0, 15_000, "İlk bölüm önemli.", True),
        (15_000, 20_000, "Yolun.", True),
        (19_000, 50_000, "İkinci bölüm şart, bu çok önemli.", True),
    )
    transcript.sentences[1].flags.extend(
        ["unreliable:repetition", "unreliable:english"]
    )
    result = select_candidates(transcript, sensitivity="generous")
    assert result.candidates == []
    assert "güvenilmez konuşma metni: 1 cümle." in result.elimination_reasons
    transcript.sentences[2].range.start_ms = 20_000
    (candidate,) = select_candidates(transcript, sensitivity="generous").candidates
    assert candidate.sentence_ids == ["s2"]


def test_question_extension_respects_limits_and_reliability() -> None:
    transcript = make_transcript(
        (0, 5_000, "What is the answer?", True),
        (5_000, 35_000, "Sonuç açıklandı; bu önemli ve izlemek şart.", True),
    )
    transcript.sentences[0].flags.append("unreliable:english")
    (answer,) = select_candidates(transcript, sensitivity="generous").candidates
    assert answer.sentence_ids == ["s1"]
    with pytest.raises(KlipperError) as caught:
        range_with_question(answer, transcript, [])
    assert caught.value.code == "question_unreliable"
    transcript.sentences[0].flags.clear()
    assert range_with_question(answer, transcript, []) == Range(
        start_ms=0, end_ms=35_000
    )
    long_answer = answer.model_copy(
        update={"range": Range(start_ms=5_000, end_ms=181_000)}
    )
    with pytest.raises(ValueError, match="180 saniye"):
        range_with_question(long_answer, transcript, [])
