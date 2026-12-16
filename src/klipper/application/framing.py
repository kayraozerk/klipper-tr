"""Resolve fit or fixed 9:16 crop framing, protected regions and caption height."""

import hashlib
import json
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from klipper import store
from klipper.captions.style import BOTTOM, HEIGHT, TOP, WIDTH, CaptionStyle
from klipper.domain import Edit, NormalizedRect, Project, Range, Source
from klipper.media import MediaError
from klipper.media._frames import Display, detect_lower_third, even, save_still
from klipper.media._frames import display as probe_display

CROP_ASPECT = 9 / 16
ASPECT_TOLERANCE = 0.02
MIN_CROP_WIDTH = 64  # Display pixels; smaller crops are enlarged.
MARGIN = 24  # Canvas pixels kept between captions and a lower third.
_EPSILON = 1e-6
_DETECTOR = "lower-third-v2"

FALLBACK = (
    "Kırpma korunan bölgeyi kesiyor; görüntünün tamamı sığdırılacak (fit). "
    "Kırpma dikdörtgenini taşıyın veya korunan bölgeyi değiştirin."
)
SHIFTED = "Kaynakta alt bant algılandı; altyazı {} kaydırıldı ({} px)."
UNAVOIDABLE = (
    "Kaynakta alt bant algılandı; altyazı güvenli alanda banttan uzaklaşamıyor."
)
COVERS = "{} altyazı korunan bölgeyi örtüyor."
BAD_CROP = (
    "Kayıtlı kırpma 9:16 değil; görüntünün tamamı sığdırılacak (fit). "
    "Kırpmayı yeniden kaydedin."
)
ROTATED = "Kaydın dönüşü 90°'nin katı değil; yalnız sığdırma (fit) kullanılabilir."


def _from_source(source: Source) -> Display:
    upright = source.rotation_deg % 90 == 0
    width, height = source.width, source.height
    if upright and source.rotation_deg % 180:
        width, height = height, width
    return Display(even(width), even(height), upright)


@lru_cache(maxsize=32)
def _probe(path: str, size: int, mtime: int, video_index: int) -> Display:
    return probe_display(Path(path), video_index)


def geometry(folder: Path, project: Project) -> Display:
    """Return the project video's square-pixel, oriented size used for framing.

    Framing coordinates, the 9:16 check, the preview still and the render all
    use this one size, so a non-square-pixel (SAR) source is handled alike.
    """
    path = folder / project.source.path
    try:
        stat = path.stat()
        return _probe(
            str(path), stat.st_size, stat.st_mtime_ns, project.source.video_index
        )
    except (OSError, MediaError):
        return _from_source(project.source)


def _even_offset(value: float) -> int:
    """Round a start coordinate to an even pixel; 0 stays 0."""
    return max(0, 2 * round(value / 2))


def snap(rect: NormalizedRect, width: int, height: int) -> tuple[int, int, int, int]:
    """Turn a crop into the exact even-pixel 9:16 rectangle FFmpeg will cut.

    This is the single rounding step: protected-region checks, previews, the
    desktop editor and the render all use its result. The height is kept, the
    width follows 9:16 and the centre stays put within the frame. The width is
    at least MIN_CROP_WIDTH pixels (or the whole frame), which also keeps the
    even-pixel rounding well inside the 9:16 tolerance.
    """
    h = min(height, even(rect.height * height))
    w = even(h * CROP_ASPECT)
    smallest = min(even(MIN_CROP_WIDTH), even(height * CROP_ASPECT), width)
    if w < smallest:
        w = smallest
        h = min(height, even(w / CROP_ASPECT))
    if w > width:
        w = width
        h = min(height, even(w / CROP_ASPECT))
    centre_x = (rect.x + rect.width / 2) * width
    centre_y = (rect.y + rect.height / 2) * height
    x = min(width - w, _even_offset(centre_x - w / 2))
    y = min(height - h, _even_offset(centre_y - h / 2))
    return x, y, w, h


def snapped(rect: NormalizedRect, width: int, height: int) -> NormalizedRect:
    """Return the rounded crop of :func:`snap` in normalized coordinates."""
    x, y, w, h = snap(rect, width, height)
    return NormalizedRect(x=x / width, y=y / height, width=w / width, height=h / height)


def default_crop(width: int, height: int) -> NormalizedRect:
    """Return the largest centered 9:16 rectangle of a display-sized frame."""
    if width / height >= CROP_ASPECT:
        share = height * CROP_ASPECT / width
        return NormalizedRect(x=(1 - share) / 2, y=0, width=share, height=1)
    share = width / CROP_ASPECT / height
    return NormalizedRect(x=0, y=(1 - share) / 2, width=1, height=share)


def check_crop(rect: NormalizedRect, width: int, height: int) -> None:
    """Require a 9:16 rectangle in display pixels, within a small tolerance."""
    ratio = rect.width * width / (rect.height * height)
    if abs(ratio / CROP_ASPECT - 1) > ASPECT_TOLERANCE:
        raise ValueError(
            f"Kırpma dikdörtgeni 9:16 olmalı; verilen oran {ratio:.3f} "
            f"(beklenen {CROP_ASPECT:.3f}). Genişlik = yükseklik × "
            f"{height * CROP_ASPECT / width:.4f} olmalı."
        )


def contains(outer: NormalizedRect, inner: NormalizedRect) -> bool:
    """Report whether a rectangle lies wholly inside another one."""
    return (
        outer.x - _EPSILON <= inner.x
        and outer.y - _EPSILON <= inner.y
        and inner.x + inner.width <= outer.x + outer.width + _EPSILON
        and inner.y + inner.height <= outer.y + outer.height + _EPSILON
    )


def picture(
    width: int, height: int, crop: NormalizedRect | None
) -> tuple[float, float, float, float]:
    """Return the canvas pixel box (left, top, width, height) of the shown picture.

    A crop is scaled to fill the whole canvas.
    """
    if crop is not None:
        return 0.0, 0.0, float(WIDTH), float(HEIGHT)
    shown_w = width * (crop.width if crop else 1)
    shown_h = height * (crop.height if crop else 1)
    scale = min(WIDTH / shown_w, HEIGHT / shown_h)
    w, h = shown_w * scale, shown_h * scale
    return (WIDTH - w) / 2, (HEIGHT - h) / 2, w, h


def to_canvas(
    region: NormalizedRect, width: int, height: int, crop: NormalizedRect | None
) -> NormalizedRect | None:
    """Map a source-normalized rectangle onto the normalized 9:16 canvas."""
    left, top, w, h = picture(width, height, crop)
    origin_x, origin_y = (crop.x, crop.y) if crop else (0.0, 0.0)
    span_x, span_y = (crop.width, crop.height) if crop else (1.0, 1.0)

    def x(value: float) -> float:
        return min(WIDTH, max(0.0, left + (value - origin_x) / span_x * w))

    def y(value: float) -> float:
        return min(HEIGHT, max(0.0, top + (value - origin_y) / span_y * h))

    x0, x1 = x(region.x), x(region.x + region.width)
    y0, y1 = y(region.y), y(region.y + region.height)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return NormalizedRect(
        x=x0 / WIDTH,
        y=y0 / HEIGHT,
        width=min(1 - x0 / WIDTH, (x1 - x0) / WIDTH),
        height=min(1 - y0 / HEIGHT, (y1 - y0) / HEIGHT),
    )


def place(style: CaptionStyle, band: tuple[float, float] | None) -> int | None:
    """Return the caption anchor, moved clear of a lower third on the canvas.

    ``band`` is the band's top and bottom in canvas pixels. The anchor moves the
    shortest distance that keeps the full caption stack inside the safe area;
    a tie moves it up. Returns None when no clear position exists.

    In a crop the band sits at the bottom of the canvas, so captions move up
    above it. In fit, a 16:9 picture ends above the caption line: its band is
    the bottom edge of the picture, and moving up would put captions over the
    speaker's face. There the shorter way is down into the plain padding below
    the picture, which is what this rule picks (manager decision, 2026-12-16).
    """
    anchor = style.anchor_y
    if band is None:
        return anchor
    outline = style.altyazi.kontur_px
    stack = style.font.boyut * style.altyazi.max_satir * 1.5
    band_top, band_bottom = band

    def clear(y: float) -> bool:
        return y + outline + MARGIN <= band_top or y - stack - outline >= (
            band_bottom + MARGIN
        )

    if clear(anchor):
        return anchor
    options = [
        y
        for y in (
            int(band_top - MARGIN - outline),
            int(band_bottom + MARGIN + stack + outline + 0.999),
        )
        if y - stack - outline >= TOP and y + outline <= BOTTOM
    ]
    if not options:
        return None
    return min(options, key=lambda y: (abs(y - anchor), y))


@dataclass(frozen=True)
class Framing:
    """How one edit is drawn on the 9:16 canvas."""

    requested: Literal["fit", "crop"]
    layout: Literal["fit", "crop"]
    crop: NormalizedRect | None
    regions: tuple[NormalizedRect, ...]
    lower_third: float | None
    anchor_y: int
    template_anchor_y: int
    source_size: tuple[int, int] = (16, 9)
    protected: tuple[NormalizedRect, ...] = field(default_factory=tuple)
    blocked: bool = False
    pixels: tuple[int, int, int, int] | None = None
    reason: str | None = None

    @property
    def fallback(self) -> bool:
        """Report whether a requested crop was replaced by fit."""
        return self.requested == "crop" and self.layout == "fit"

    def styled(self, style: CaptionStyle) -> CaptionStyle:
        """Return the template with the caption anchor this framing needs."""
        if self.anchor_y == style.anchor_y:
            return style
        altyazi = style.altyazi.model_copy(update={"y_konum": self.anchor_y / HEIGHT})
        return style.model_copy(update={"altyazi": altyazi})

    def warnings(self) -> list[str]:
        """Describe framing decisions in Turkish."""
        items = []
        if self.fallback:
            items.append(self.reason or FALLBACK)
        if self.lower_third is not None:
            moved = self.anchor_y - self.template_anchor_y
            if moved:
                way = "yukarı" if moved < 0 else "aşağı"
                items.append(SHIFTED.format(way, abs(moved)))
            elif self.blocked:
                items.append(UNAVOIDABLE)
        return items

    def band(self) -> tuple[float, float] | None:
        """Return the lower third's visible top and bottom in canvas pixels."""
        if self.lower_third is None:
            return None
        width, height = self.source_size
        rect = NormalizedRect(
            x=0, y=self.lower_third, width=1, height=1 - self.lower_third
        )
        mapped = to_canvas(rect, width, height, self.crop)
        if mapped is None:
            return None
        return mapped.y * HEIGHT, (mapped.y + mapped.height) * HEIGHT


def _band_cache(folder: Path, project: Project, interval: Range) -> Path:
    key = f"{_DETECTOR}:{project.source_sha256}:{project.source.video_index}"
    key += f":{interval.start_ms}:{interval.end_ms}"
    name = hashlib.sha256(key.encode()).hexdigest()
    return folder / "cache" / "framing" / f"{name}.json"


def lower_third(
    folder: Path, project: Project, interval: Range, shown: Display
) -> float | None:
    """Detect a lower third in the clip once and remember it in the project cache."""
    cache = _band_cache(folder, project, interval)
    try:
        return json.loads(cache.read_text("utf-8"))["top"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        top = detect_lower_third(
            folder / project.source.path, interval, project.source.video_index, shown
        )
    except MediaError:
        return None  # A preview aid must never block editing or rendering.
    cache.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_text(cache, json.dumps({"top": top}))
    return top


def resolve(
    folder: Path,
    project: Project,
    edit: Edit,
    style: CaptionStyle,
    *,
    detect: bool = True,
) -> Framing:
    """Decide the effective layout, canvas regions and caption anchor of an edit."""
    shown = geometry(folder, project)
    width, height = shown.width, shown.height
    regions = tuple(edit.protected_regions)
    crop = pixels = reason = None
    if edit.layout == "crop" and edit.crop_rect is not None:
        if not shown.upright:
            reason = ROTATED
        else:
            try:
                check_crop(edit.crop_rect, width, height)
            except ValueError:
                reason = BAD_CROP  # e.g. saved by hand or for another source
            else:
                pixels = snap(edit.crop_rect, width, height)
                crop = snapped(edit.crop_rect, width, height)
                if not all(contains(crop, region) for region in regions):
                    crop = pixels = None  # Never cut a logo or a guest.
                    reason = FALLBACK
    mapped = tuple(
        rect
        for region in regions
        if (rect := to_canvas(region, width, height, crop)) is not None
    )
    top = lower_third(folder, project, edit.range, shown) if detect else None
    framing = Framing(
        requested=edit.layout,
        layout="crop" if crop is not None else "fit",
        crop=crop,
        regions=mapped,
        lower_third=top,
        anchor_y=style.anchor_y,
        template_anchor_y=style.anchor_y,
        source_size=(width, height),
        protected=regions,
        pixels=pixels,
        reason=reason,
    )
    anchor = place(style, framing.band())
    if anchor is None:
        return replace(framing, blocked=True)
    return replace(framing, anchor_y=anchor)


def still(folder: Path, project: Project, at_ms: int) -> Path:
    """Return a cached PNG of the project's video stream at a source time.

    The frame has the same square-pixel, oriented proportions as :func:`geometry`.
    """
    at_ms = max(0, min(at_ms, project.source.duration_ms - 1))
    shown = geometry(folder, project)
    key = f"{project.source_sha256}:{project.source.video_index}:{at_ms}:{shown}"
    name = hashlib.sha256(key.encode()).hexdigest()[:24]
    path = folder / "cache" / "frames" / f"{name}.png"
    if path.is_file():
        return path
    return save_still(
        folder / project.source.path, at_ms, path, project.source.video_index, shown
    )
