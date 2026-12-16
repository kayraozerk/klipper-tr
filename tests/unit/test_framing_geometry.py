"""Crop geometry, protected-region fallback and lower-third placement."""

import numpy as np
import pytest

from klipper.application import framing
from klipper.captions import load_style
from klipper.captions.style import HEIGHT
from klipper.domain import NormalizedRect


def rect(x: float, y: float, w: float, h: float) -> NormalizedRect:
    return NormalizedRect(x=x, y=y, width=w, height=h)


def test_default_crop_is_centered_9_16() -> None:
    wide = framing.default_crop(1920, 1080)
    assert wide.height == 1 and wide.y == 0
    assert wide.width * 1920 / 1080 == pytest.approx(9 / 16)
    assert wide.x == pytest.approx((1 - wide.width) / 2)
    framing.check_crop(wide, 1920, 1080)
    tall = framing.default_crop(1080, 1080 * 3)
    assert tall.width == 1 and tall.height * 3 == pytest.approx(16 / 9)


def test_crop_must_be_9_16() -> None:
    framing.check_crop(rect(0.3, 0, 0.3164, 1), 1920, 1080)
    with pytest.raises(ValueError, match="9:16"):
        framing.check_crop(rect(0, 0, 0.5, 1), 1920, 1080)


def test_contains_and_canvas_mapping() -> None:
    crop = rect(0.4, 0.4, 0.19, 0.6)
    assert framing.contains(crop, rect(0.45, 0.5, 0.05, 0.1))
    assert not framing.contains(crop, rect(0.05, 0.05, 0.2, 0.2))
    assert not framing.contains(crop, rect(0.35, 0.5, 0.1, 0.1))  # cut in half
    whole = framing.to_canvas(rect(0, 0, 1, 1), 1920, 1080, None)
    assert whole.x == 0 and whole.width == 1
    assert whole.y == pytest.approx((1920 - 1080 * 1080 / 1920) / 2 / 1920)
    inside = framing.to_canvas(crop, 1920, 1080, crop)
    assert inside.height == pytest.approx(1, abs=1e-3)
    assert framing.to_canvas(rect(0, 0, 0.1, 0.1), 1920, 1080, crop) is None


def test_captions_move_clear_of_a_lower_third() -> None:
    style = load_style("reels")
    anchor = style.anchor_y
    assert framing.place(style, None) == anchor
    assert framing.place(style, (1700, 1920)) == anchor  # already clear
    # A zoomed crop lifts the band to y=1280: captions move up above it.
    up = framing.place(style, (1280, 1920))
    assert up is not None and up < anchor
    assert up + style.altyazi.kontur_px + framing.MARGIN <= 1280
    # Fit of a 16:9 source: the band ends at the picture's bottom; moving the
    # captions below it into the padding is the shorter way.
    down = framing.place(style, (1142, 1264))
    assert down is not None and down > anchor
    stack = style.font.boyut * style.altyazi.max_satir * 1.5
    assert down - stack - style.altyazi.kontur_px >= 1264 + framing.MARGIN
    # A band that fills the safe area leaves no clear position.
    assert framing.place(style, (300, 1900)) is None


def _frame(band_top: int | None, *, uniform: bool = False) -> np.ndarray:
    image = np.full((180, 320), 40, np.uint8)
    if uniform:
        return np.full((180, 320), 255, np.uint8)
    image[20:100, 30:150] = 120  # a guest above the zone is ignored
    if band_top is not None:
        image[band_top:171] = 200
    return image


def test_lower_third_needs_a_stable_wide_edge() -> None:
    from klipper.media._frames import lower_third

    frames = [_frame(144) for _ in range(4)] + [_frame(None, uniform=True)]
    assert lower_third(frames) == pytest.approx(144 / 180, abs=2 / 180)
    assert lower_third([_frame(None) for _ in range(5)]) is None
    # One frame with a band is not a fixed lower third.
    assert lower_third([_frame(144)] + [_frame(None) for _ in range(4)]) is None
    # Only edges inside the bottom quarter count.
    assert lower_third([_frame(90) for _ in range(5)]) >= 0.75


def test_framing_shifts_the_caption_style() -> None:
    style = load_style("reels")
    shifted = framing.Framing(
        requested="crop",
        layout="fit",
        crop=None,
        regions=(),
        lower_third=0.8,
        anchor_y=1249,
        template_anchor_y=style.anchor_y,
    )
    assert shifted.fallback
    assert shifted.styled(style).anchor_y == 1249
    assert shifted.styled(style).altyazi.y_konum == pytest.approx(1249 / HEIGHT)
    text = " ".join(shifted.warnings())
    assert "fit" in text and "yukarı" in text


def test_snap_keeps_edges_and_a_minimum_size() -> None:
    left = rect(0, 0, 0.3164, 1)
    assert framing.snap(left, 320, 180)[:2] == (0, 0)
    right = rect(1 - 0.3164, 0, 0.3164, 1)
    x, _, w, _ = framing.snap(right, 320, 180)
    assert x + w == 320
    tiny = framing.snap(rect(0.5, 0.5, 0.01, 0.01), 1920, 1080)
    assert tiny[2] == framing.MIN_CROP_WIDTH and tiny[3] == 114
    small = framing.snapped(rect(0.45, 0.45, 0.05, 0.1), 160, 90)
    framing.check_crop(small, 160, 90)  # still 9:16 within tolerance
