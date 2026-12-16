"""Validated caption and brand presets for a vertical Reels canvas."""

from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

WIDTH, HEIGHT = 1080, 1920
LEFT, TOP, RIGHT, BOTTOM = 90, 220, WIDTH - 140, HEIGHT - 380
SAFE_WIDTH = RIGHT - LEFT
_ASSETS = Path(__file__).resolve().parent

Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Fraction = Annotated[float, Field(ge=0, le=1)]


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Font(_Config):
    """Inter weight and caption size in pixels."""

    aile: Literal["Inter"]
    kalinlik: Annotated[int, Field(ge=1, le=1000)]
    boyut: Annotated[int, Field(ge=64, le=72)]
    dizin: Annotated[str, Field(min_length=1)] = "fonts/"

    @property
    def ass_family(self) -> str:
        """Select the static face explicitly for libass font providers."""
        return "Inter ExtraBold" if self.kalinlik >= 750 else self.aile

    @property
    def path(self) -> Path:
        """Find the font using a packaged or explicit directory."""
        face = "ExtraBold" if self.kalinlik >= 750 else "Bold"
        return _ASSETS / self.dizin / f"Inter-{face}.ttf"


class Colors(_Config):
    """Text, outline, highlight and optional 60% opaque box colors."""

    metin: Color
    kontur: Color
    vurgu: Color | None = None
    kutu: Color | None = None
    dolgu: Color


class Subtitle(_Config):
    """Caption position, layout and reading-speed settings."""

    y_konum: Fraction
    max_satir: Literal[1, 2]
    buyuk_harf: bool
    max_kr_sn: Annotated[float, Field(gt=0, le=17)] = 17
    kontur_px: Annotated[int, Field(ge=6, le=8)] = 7
    grup_kelime: Annotated[int, Field(ge=2, le=12)] = 3


class UpperBand(_Config):
    """Brand metadata for the optional upper band."""

    metin: str
    y: Fraction
    goster: bool


class Audio(_Config):
    """Brand metadata for the intended audio loudness."""

    lufs: Annotated[float, Field(ge=-70, le=0)]


class CaptionStyle(_Config):
    """A brand template with logo overlays disabled."""

    ad: Annotated[str, Field(min_length=1)]
    font: Font
    renk: Colors
    altyazi: Subtitle
    ust_bant: UpperBand
    logo: None = None
    ses: Audio

    @property
    def fontsdir(self) -> Path:
        """Return the fontsdir argument for FFmpeg's ASS filter."""
        return self.font.path.parent

    @property
    def anchor_y(self) -> int:
        """Return the bottom-center alignment position in script pixels."""
        return round(self.altyazi.y_konum * HEIGHT)

    @model_validator(mode="after")
    def validate_position(self) -> Self:
        """Reserve enough vertical space for the full caption stack."""
        outline = self.altyazi.kontur_px
        stack = self.font.boyut * self.altyazi.max_satir * 1.5
        if self.anchor_y - stack - outline < TOP or self.anchor_y + outline > BOTTOM:
            raise ValueError("caption position exceeds the Reels safe area")
        return self


def template_dirs() -> tuple[Path, ...]:
    """Return the bundled template folder, then the user's own template folder.

    The user folder is ``$KLIPPER_HOME/sablonlar``; without KLIPPER_HOME it is
    ``~/Library/Application Support/Klipper/sablonlar`` on macOS and
    ``~/.config/klipper/sablonlar`` elsewhere.
    """
    from klipper.asr import _user_home

    return _ASSETS / "sablonlar", _user_home() / "sablonlar"


def available_styles() -> dict[str, Path]:
    """List templates by name; a bundled name wins over a user file."""
    found: dict[str, Path] = {}
    for directory in template_dirs():
        for path in sorted(directory.glob("*.yaml")) if directory.is_dir() else ():
            found.setdefault(path.stem, path)
    return found


def style_path(preset: str | Path) -> Path:
    """Resolve a template name or a YAML file path."""
    if isinstance(preset, str) and (path := available_styles().get(preset)):
        return path
    path = Path(preset).expanduser()
    if path.suffix.lower() in {".yaml", ".yml"} and path.is_file():
        return path.absolute()
    names = ", ".join(available_styles())
    raise ValueError(f"Şablon bulunamadı: {preset}. Kullanılabilenler: {names}.")


def load_style(preset: str | Path = "reels") -> CaptionStyle:
    """Load a template by name (bundled or user folder) or a YAML file by path."""
    path = style_path(preset)
    return CaptionStyle.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
