from uuid import UUID

import pytest

from klipper.domain import Annotation, Range, Sentence, Transcript
from klipper.selection import select_candidates


def make_transcript(*entries: tuple[int, int, str, bool]) -> Transcript:
    return Transcript(
        schema_version=1,
        project_id=UUID("12ae9c47-573b-430c-94af-5a50d603ba89"),
        source_sha256="synthetic-source",
        model_id="synthetic-model",
        model_sha256="synthetic-model-hash",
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


def test_window_cannot_cut_between_sentences_of_an_answer():
    transcript = make_transcript(
        (0, 5_000, "Neden değişti?", True),
        (5_000, 36_000, "İlk neden talep artışı.", True),
        (36_000, 66_000, "İkinci neden maliyet artışı.", True),
    )

    result = select_candidates(transcript)

    assert result.candidates == []
    assert any("cevap eksik" in reason for reason in result.elimination_reasons)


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
            corrected_text="Mehmet Ş. almayın dedi. Önerim şu: Yapın ve önlem almalısınız.",
            topics=[],
        )
    ]

    (candidate,) = select_candidates(transcript, annotations).candidates

    assert {(flag.kind, flag.match) for flag in candidate.flags} == {
        ("kisi_kurum_adi", "Mehmet Ş."),
        ("olumsuzluk", "almayın"),
        ("tavsiye", "Önerim"),
        ("tavsiye", "Yapın"),
        ("tavsiye", "almalısınız"),
    }
    assert candidate.first_sentence == annotations[0].corrected_text
    assert candidate.score == -8
