"""Synthetic acceptance tests for caption layout, timing, and subtitle output."""

from fractions import Fraction
from pathlib import Path

import pytest
from PIL import ImageFont
from pydantic import ValidationError

from klipper.captions import (
    build_cues,
    escape_ass,
    load_style,
    render_ass,
    render_srt,
    turkish_upper,
    write_ass,
    write_srt,
)
from klipper.captions.style import SAFE_WIDTH
from klipper.domain import NormalizedRect, Range, Word

FIXTURES = Path(__file__).parents[1] / "fixtures"


def words(*entries: tuple[str, int, int]) -> list[Word]:
    return [
        Word(id=str(index), text=text, range=Range(start_ms=start, end_ms=end))
        for index, (text, start, end) in enumerate(entries)
    ]


def test_turkish_uppercase():
    assert turkish_upper("ĞÜŞİÖÇ ğüşıöç — İstanbul'da ılık şiş") == (
        "ĞÜŞİÖÇ ĞÜŞIÖÇ — İSTANBUL'DA ILIK ŞİŞ"
    )
    assert turkish_upper("i ı I İ c\u0327 s\u0327") == "İ I I İ Ç Ş"


@pytest.mark.parametrize("apostrophe", ["'", "’"])
def test_names_and_amounts_stay_together(apostrophe):
    track = build_cues(
        words(
            ("Mehmet", 0, 330),
            ("Şimşek", 330, 710),
            (apostrophe, 710, 740),
            ("in", 740, 930),
            ("ve", 1300, 1650),
            ("15", 1650, 1900),
            ("bin", 1900, 2200),
            ("TL", 2200, 2520),
        ),
        Range(start_ms=0, end_ms=3000),
    )
    lines = [line for cue in track.cues for line in cue.text.splitlines()]
    assert any(f"ŞİMŞEK{apostrophe}İN" in line for line in lines)
    assert any("15 BİN TL" in line for line in lines)
    assert all("VE" not in line or "MEHMET" not in line for line in lines)


def test_attached_comma_and_conjunction_are_phrase_boundaries():
    track = build_cues(
        words(
            ("Hava", 0, 480),
            ("açık", 480, 1020),
            (",", 1020, 1050),
            ("ama", 1250, 1550),
            ("serin", 1550, 2240),
            ("olacak", 2240, 2720),
        ),
        Range(start_ms=0, end_ms=3000),
    )
    assert [cue.text for cue in track.cues] == ["HAVA AÇIK,", "AMA SERİN OLACAK"]


def test_pixels_wrap_and_fit_indivisible_words():
    reference = "WWWWWWWWWWW"
    oversized = "W" * 38
    track = build_cues(
        words(
            (reference, 100, 650),
            (reference, 650, 1200),
            (oversized, 2000, 3250),
        ),
        Range(start_ms=0, end_ms=3600),
    )
    assert track.cues[0].text == f"{reference}\n{reference}"
    small = track.cues[1]
    assert "".join(cue.text.replace("\n", "") for cue in track.cues[1:]) == oversized
    assert len(small.lines) == 2
    assert all(cue.font_size >= 48 for cue in track.cues)
    assert "reduced_font_size" in small.flags

    outline = track.style.altyazi.kontur_px
    for cue in track.cues:
        font = ImageFont.truetype(track.style.font.path, cue.font_size)
        assert len(cue.lines) <= 2
        for line in cue.text.splitlines():
            left, _, right, _ = font.getbbox(line)
            assert right - left + 2 * outline <= SAFE_WIDTH


def test_reads_fast_without_shortening_and_marks_unavoidable_short_cue():
    track = build_cues(
        words(("İstanbul'da", 20, 150), ("görüşüyoruz", 150, 220)),
        Range(start_ms=0, end_ms=650),
    )
    (cue,) = track.cues
    assert cue.text.replace("\n", " ") == "İSTANBUL'DA GÖRÜŞÜYORUZ"
    assert cue.characters_per_second > 17
    assert cue.flags == ("reading_speed", "timing")
    assert cue.range.end_ms <= 220 + 300


def test_reading_speed_threshold_is_strict():
    track = build_cues(
        words(("abcdefghijklmnopq", 0, 830)),
        Range(start_ms=0, end_ms=1000),
        load_style("sade"),
    )
    (cue,) = track.cues
    assert cue.characters_per_second == 17
    assert cue.flags == ()


def test_durations_lead_hold_and_fractional_frame_gap():
    rate = Fraction(30000, 1001)
    track = build_cues(
        words(
            ("Birinci", 5103, 5650),
            ("öbek,", 5650, 6133),
            ("ikinci", 6285, 6900),
            ("öbek", 6900, 7441),
        ),
        Range(start_ms=5003, end_ms=8003),
        fps=rate,
    )
    first, second = track.cues
    assert second.range.start_ms - first.range.end_ms >= 2000 / rate
    for cue, speech_start, speech_end in ((first, 5103, 6133), (second, 6285, 7441)):
        assert 1000 <= cue.range.end_ms - cue.range.start_ms <= 6000
        assert 0 <= speech_start - cue.range.start_ms <= 80
        assert 0 <= cue.range.end_ms - speech_end <= 300
        assert "timing" not in cue.flags


def test_long_word_stays_inside_maximum_duration():
    track = build_cues(
        words(("Sürekli", 0, 7000)),
        Range(start_ms=0, end_ms=8000),
    )
    (cue,) = track.cues
    assert cue.range.end_ms - cue.range.start_ms == 6000
    assert cue.text == "SÜREKLİ"
    assert "timing" in cue.flags


def test_preset_validation_and_protected_regions(tmp_path):
    reels, sade = load_style(), load_style("sade")
    assert reels.font.path.is_file()
    assert reels.renk.vurgu and reels.altyazi.buyuk_harf
    assert sade.renk.vurgu is None and not sade.altyazi.buyuk_harf
    yaml = tmp_path / "custom.yaml"
    original = (reels.font.path.parents[1] / "sablonlar/reels.yaml").read_text()
    for content in (
        original.replace('vurgu: "#FFE45E"', 'vurgu: "yellow"'),
        original.replace("y_konum: 0.72", "y_konum: 0.91"),
        original.replace("logo: null", "logo: logo.png"),
    ):
        yaml.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError):
            load_style(yaml)
    yaml.write_text(original, encoding="utf-8")
    assert load_style(yaml) == reels
    track = build_cues(
        words(("Kısa", 100, 1100)),
        Range(start_ms=0, end_ms=1600),
        protected_regions=[NormalizedRect(x=0.4, y=0.68, width=0.2, height=0.1)],
    )
    assert track.cues[0].flags == ("protected_region",)


def test_ass_escaping_preserves_literal_controls_and_newlines():
    assert escape_ass("a{b}\\N\\n\\h\\\r\nc") == (
        r"a\{b\}" "\\\u2060N\\\u2060n\\\u2060h\\\u2060" r"\Nc"
    )


def test_ass_matches_golden_and_srt_starts_at_clip_origin(tmp_path):
    transcript = words(
        ("İlk", 4990, 5440),
        (r"{ışık}\N", 5460, 6050),
        ("ve", 6320, 6670),
        ("şiş", 6670, 7450),
        ("outside", 8000, 8500),
    )
    clip = Range(start_ms=5000, end_ms=8000)
    reels = build_cues(transcript, clip)
    ass = tmp_path / "captions.ass"
    write_ass(reels, ass)
    assert ass.read_bytes() == (FIXTURES / "captions.ass").read_bytes()
    assert ass.read_text().count(r"{\1c&H5EE4FF&}") == 4
    assert "OUTSIDE" not in render_ass(reels)

    sade = build_cues(transcript, clip, load_style("sade"))
    assert r"{\1c" not in render_ass(sade)
    assert "İlk" in render_ass(sade)
    srt = tmp_path / "captions.srt"
    write_srt(reels, srt)
    assert srt.read_text(encoding="utf-8") == render_srt(reels)
    assert render_srt(reels).startswith("1\n00:00:00,000 --> ")
    assert "{IŞIK}" in render_srt(reels)
    assert "OUTSIDE" not in render_srt(reels)


@pytest.mark.parametrize("preset", ["reels", "sade"])
@pytest.mark.parametrize(
    "amount",
    [
        "yüzde 25",
        "%25",
        "% 25",
        "25 milyon",
        "15 bin TL'lik",
        "15 TL’ye",
        "3 dakikalık",
        "2026 yılında",
        "3,5 milyon dolarlık",
        "50 liralık",
        "12 kişilik",
        "5 milyarlık",
        "yüzde 25 milyon",
    ],
)
def test_inflected_amounts_are_indivisible(amount, preset):
    from klipper.captions.layout import display_line, speech_units

    pieces = ["Enflasyon", *amount.split(), "arttı"]
    transcript = words(
        *[(text, i * 450, (i + 1) * 450) for i, text in enumerate(pieces)]
    )
    clip = Range(start_ms=0, end_ms=3500)
    style = load_style(preset)
    expected = turkish_upper(amount) if style.altyazi.buyuk_harf else amount
    units = speech_units(transcript, clip, style.altyazi.buyuk_harf)
    assert [display_line(unit) for unit in units][1] == expected
    track = build_cues(transcript, clip, style)
    assert any(expected in line for cue in track.cues for line in cue.text.splitlines())


def test_punctuation_has_no_highlight():
    track = build_cues(
        words(("—", 0, 200), ("Merhaba", 200, 920), (",", 920, 1050)),
        Range(start_ms=0, end_ms=1400),
    )
    ass = render_ass(track)
    assert ass.count(r"{\1c&H5EE4FF&}") == 1
    assert r"{\1c&H5EE4FF&}MERHABA" in ass
    assert "—" in ass and "," in track.cues[-1].text


def test_numeric_weight_and_packaged_fontsdir(tmp_path):
    style = load_style()
    assert style.fontsdir == Path("fonts").resolve()
    yaml = tmp_path / "extra.yaml"
    original = Path("sablonlar/reels.yaml").read_text(encoding="utf-8")
    yaml.write_text(
        original.replace("700", "800").replace(", dizin: fonts/", ""), encoding="utf-8"
    )
    extra = load_style(yaml)
    assert extra.fontsdir == style.fontsdir
    assert ImageFont.truetype(extra.font.path, 68).getname()[1] == "ExtraBold"
    clip = Range(start_ms=0, end_ms=1200)
    ass = render_ass(build_cues(words(("Haber", 0, 1100)), clip, extra))
    assert "Style: Caption,Inter ExtraBold," in ass
    assert r"\b800" in ass
