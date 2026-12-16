from uuid import UUID

import pytest

from klipper.domain import Annotation, Range, Sentence, Transcript
from klipper.selection import range_with_question, select_candidates
from klipper.selection._text import context_flags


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


def test_ranks_annotated_answer_and_uses_editorial_topic_and_text():
    transcript = make_transcript(
        (0, 30_000, "Bugün stüdyodayız.", True),
        (40_000, 45_000, "Bu yıl ne değişti?", True),
        (45_000, 76_000, "Veriler güncellendi.", True),
        (90_000, 120_000, "Yarın yeniden buluşacağız.", True),
        (130_000, 160_000, "Yeni yayın başladı.", True),
    )
    annotations = [
        Annotation(sentence_id="s1", speaker="sunucu", topics=[]),
        Annotation(
            sentence_id="s2",
            speaker="konuk",
            corrected_text="İşsizlik oranı düştü.",
            topics=["İşgücü Piyasası"],
        ),
        Annotation(sentence_id="s3", speaker="sunucu", topics=[]),
    ]

    result = select_candidates(transcript, annotations, topics=["İŞGÜCÜ PİYASASI"])

    assert result.elimination_reasons == []
    assert len(result.candidates) == 3
    first, second, third = result.candidates
    assert first.sentence_ids == ["s1", "s2"]
    assert first.score == 7
    assert first.reasons == [
        "Konu eşleşmesi +3",
        "Konuk etiketi +2",
        "Temiz başlangıç +1",
        "Temiz bitiş +1",
    ]
    assert (second.range.start_ms, third.range.start_ms) == (0, 90_000)


def test_unlabeled_exchange_gets_question_and_answer_bonus():
    transcript = make_transcript(
        (0, 4_000, "İstihdam nasıl değişti?", True),
        (4_000, 30_000, "Yeni işler açıldı.", True),
    )

    (candidate,) = select_candidates(transcript, topics=["istihdam"]).candidates

    assert candidate.first_sentence == "İstihdam nasıl değişti?"
    assert candidate.score == 7
    assert "Soru dahil ve cevap tam +2" in candidate.reasons
    assert "Konu eşleşmesi +3" in candidate.reasons


@pytest.mark.parametrize("with_question", [True, False])
def test_incomplete_answer_yields_no_candidates(with_question: bool):
    entries = [
        (5_000, 37_000, "Gelirler bu ay düştü.", True),
        (37_000, 44_000, "Bunun nedeni ise", False),
    ]
    if with_question:
        entries.insert(0, (0, 5_000, "Gelir durumu nedir?", True))
    else:
        entries.pop(0)
        entries[0] = (0, 35_000, "Gelirler bu ay", False)

    result = select_candidates(make_transcript(*entries))

    assert result.candidates == []
    message = "cevap eksik" if with_question else "eksik veya boş cümle"
    assert any(message in reason for reason in result.elimination_reasons)


def test_excluding_question_keeps_complete_answer_with_context_warning():
    transcript = make_transcript(
        (0, 10_001, "Peki neden?", True),
        (10_001, 60_001, "Gelirler azaldı.", True),
    )

    (candidate,) = select_candidates(transcript).candidates

    assert candidate.sentence_ids == ["s1"]
    assert [(flag.kind, flag.match) for flag in candidate.flags] == [
        ("soru_eksik", "Peki neden?")
    ]
    assert candidate.score == 0


def test_context_dependent_opening_warns_without_a_known_question():
    transcript = make_transcript((0, 30_000, "Evet, gelirler azaldı.", True))

    (candidate,) = select_candidates(transcript).candidates

    assert [(flag.kind, flag.match) for flag in candidate.flags] == [
        ("soru_eksik", "Evet")
    ]


def test_answer_just_over_one_minute_allows_whole_sentences():
    transcript = make_transcript(
        (0, 5_000, "Neden değişti?", True),
        (5_000, 36_000, "İlk neden talep artışı.", True),
        (36_000, 66_000, "İkinci neden maliyet artışı.", True),
    )

    result = select_candidates(transcript)

    assert [candidate.sentence_ids for candidate in result.candidates] == [
        ["s0", "s1"],
        ["s2"],
    ]
    assert result.candidates[0].score == 1
    assert result.candidates[1].score == 0


@pytest.mark.parametrize(
    ("duration", "expected"), [(29_999, 0), (30_000, 1), (60_000, 1), (60_001, 0)]
)
def test_window_duration_is_inclusive(duration: int, expected: int):
    transcript = make_transcript((100, 100 + duration, "Ücretler arttı.", True))

    result = select_candidates(transcript)

    assert len(result.candidates) == expected
    assert bool(result.elimination_reasons) == (expected == 0)


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        ("Dört üç iki bir altı.", [0, 140_000]),
        ("Dört üç iki altı.", [0, 70_000, 140_000]),
    ],
)
def test_jaccard_threshold_and_early_tie_break(second: str, expected: list[int]):
    transcript = make_transcript(
        (0, 30_000, "Bir, iki üç dört.", True),
        (70_000, 100_000, second, True),
        (140_000, 170_000, "Bambaşka metin.", True),
    )
    result = select_candidates(transcript)

    assert [candidate.range.start_ms for candidate in result.candidates] == expected


@pytest.mark.parametrize(("overlap", "expected"), [(15_000, 2), (15_001, 1)])
def test_overlap_must_exceed_half_of_shorter_clip(overlap: int, expected: int):
    transcript = make_transcript(
        (0, 30_000, "Yağmur başladı.", True),
        (30_000 - overlap, 80_000 - overlap, "Kentte ulaşım durdu.", True),
    )

    assert len(select_candidates(transcript).candidates) == expected


@pytest.mark.parametrize(
    "text",
    ["Almayın", "yapma", "gelmedi", "gelmeyecek", "Değil", "yok", "asla", "sakın"],
)
def test_negation_flag_preserves_matched_expression(text: str):
    transcript = make_transcript((0, 30_000, f"{text} diye uyardı.", True))

    (candidate,) = select_candidates(transcript).candidates

    assert any(
        flag.kind == "olumsuzluk" and flag.match == text for flag in candidate.flags
    )
    assert candidate.score == 0


def test_context_flags_from_corrected_text():
    transcript = make_transcript((0, 30_000, "Toplantı yapıldı.", True))
    annotations = [
        Annotation(
            sentence_id="s0",
            speaker="bilinmiyor",
            corrected_text="Dün Mehmet Ş. almayın dedi. Önerim şu işi yapın ve önlem almalısınız.",
            topics=[],
        )
    ]

    (candidate,) = select_candidates(transcript, annotations).candidates

    assert {(flag.kind, flag.match) for flag in candidate.flags} == {
        ("kisi_kurum_adi", "Mehmet Ş."),
        ("olumsuzluk", "almayın"),
        ("tavsiye", "Önerim"),
        ("tavsiye", "yapın"),
        ("tavsiye", "almalısınız"),
    }
    assert candidate.first_sentence == annotations[0].corrected_text
    assert candidate.score == -2
    assert sum(reason.endswith("-2") for reason in candidate.reasons) == 2
    for flag in candidate.flags:
        assert any(flag.match in reason for reason in candidate.reasons)


@pytest.mark.parametrize("tagged", [False, True])
def test_three_minute_answer_allows_excerpts(tagged: bool):
    transcript = make_transcript(
        (0, 5000, "Neler oldu?", True),
        *(
            (5000 + i * 15000, 20000 + i * 15000, f"Veri {i} açıklandı.", True)
            for i in range(12)
        ),
    )
    annotations = (
        [
            Annotation(sentence_id=f"s{i}", speaker="konuk", topics=[])
            for i in range(1, 13)
        ]
        if tagged
        else []
    )
    candidates = select_candidates(transcript, annotations).candidates
    assert candidates
    assert any(candidate.range.start_ms > 5000 for candidate in candidates)
    for candidate in candidates:
        assert 30000 <= candidate.range.end_ms - candidate.range.start_ms <= 60000
        assert "Soru dahil ve cevap tam +2" not in candidate.reasons
        if candidate.range.start_ms:
            assert ("soru_eksik", "Neler oldu?") in [
                (f.kind, f.match) for f in candidate.flags
            ]


@pytest.mark.parametrize("connector", ["Ama", "Ve", "Çünkü", "Yani", "Bu yüzden"])
def test_excerpt_boundaries(connector: str):
    transcript = make_transcript(
        (0, 5000, "Neden?", True),
        (5000, 40000, "Talep arttı.", True),
        (40000, 75000, f"{connector} fiyatlar yükseldi.", True),
        (75000, 110000, "Sonuç olarak maliyet arttı.", True),
        (110000, 145000, "Konuyu kapattık.", True),
    )
    candidates = select_candidates(transcript, topics=["fiyatlar"]).candidates
    by_end = {candidate.range.end_ms: candidate for candidate in candidates}
    assert "Temiz başlangıç +1" not in by_end[75000].reasons
    assert ("Temiz bitiş +1" in by_end[75000].reasons) == (connector == "Bu yüzden")
    assert "Temiz bitiş +1" in by_end[110000].reasons


def test_negations_share_one_penalty_and_keep_all_matches():
    words = (
        "değil değildir değildi yok yoktur yoktu bilmem gelmem yapmam almayın".split()
    )
    transcript = make_transcript((0, 30000, " ".join(words), True))
    (candidate,) = select_candidates(transcript).candidates
    assert candidate.score == 0
    assert [flag.match for flag in candidate.flags] == words
    assert all(word in candidate.reasons[-1] for word in words)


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
    transcript = make_transcript((0, 30000, f"Bakın, {phrase} önemli.", True))
    assert select_candidates(transcript).candidates[0].flags == []


def test_names_exclude_sentence_openers():
    transcript = make_transcript(
        (
            0,
            30000,
            "Bugün Ankara konuşuldu. Sonuçta Türkiye kazandı. Bunu Erdoğan söyledi.",
            True,
        )
    )
    (candidate,) = select_candidates(transcript).candidates
    assert [
        flag.match for flag in candidate.flags if flag.kind == "kisi_kurum_adi"
    ] == ["Ankara", "Türkiye", "Erdoğan"]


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
        (0, 15_000, "İlk bölüm.", True),
        (15_000, 20_000, "Yolun.", True),
        (19_000, 50_000, "İkinci bölüm.", True),
    )
    transcript.sentences[1].flags.extend(
        ["unreliable:repetition", "unreliable:english"]
    )
    result = select_candidates(transcript)
    assert result.candidates == []
    assert "güvenilmez döküm: 1 cümle." in result.elimination_reasons
    transcript.sentences[2].range.start_ms = 20_000
    (candidate,) = select_candidates(transcript).candidates
    assert candidate.sentence_ids == ["s2"]


def test_question_extension_cannot_restore_an_unreliable_sentence() -> None:
    transcript = make_transcript(
        (0, 5_000, "What is the answer?", True),
        (5_000, 35_000, "Sonuç bu sabah açıklandı.", True),
    )
    transcript.sentences[0].flags.append("unreliable:english")
    (answer,) = select_candidates(transcript).candidates
    assert answer.sentence_ids == ["s1"]
    with pytest.raises(ValueError, match="güvenilmez döküm"):
        range_with_question(answer, transcript, [])
