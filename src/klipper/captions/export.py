"""Write clip-relative ASS and SRT subtitles."""

import re
from collections.abc import Iterator
from pathlib import Path

from .layout import Token
from .style import HEIGHT, WIDTH
from .track import CENTER_X, CaptionCue, CaptionTrack

_ASS_SPECIAL = re.compile(r"[\\{}]|\r\n?|\n")


def escape_ass(text: str) -> str:
    """Preserve literal slashes and braces without interpreting ASS overrides."""
    # libass has no escaped backslash. An invisible word joiner blocks escape parsing.
    escapes = {"\\": "\\\u2060", "{": r"\{", "}": r"\}"}
    return _ASS_SPECIAL.sub(lambda match: escapes.get(match[0], r"\N"), text)


def _clock(ms: int, *, ass: bool) -> str:
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if ass:
        return f"{hours}:{minutes:02}:{seconds:02}.{ms // 10:02}"
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def _ass_color(rgb: str, alpha: str = "") -> str:
    red, green, blue = rgb[1:3], rgb[3:5], rgb[5:7]
    return f"&H{alpha}{blue}{green}{red}"


def _word_phases(
    cue: CaptionCue, origin: int, highlight: str | None
) -> Iterator[tuple[int, int, Token | None]]:
    start = cue.range.start_ms - origin
    end = cue.range.end_ms - origin
    if highlight is None:
        yield start, end, None
        return
    intervals = []
    for line in cue.lines:
        for token in line:
            if not any(char.isalnum() for char in token.text):
                continue
            onset = max(start, (token.range.start_ms - origin + 9) // 10 * 10)
            finish = min(end, (token.range.end_ms - origin + 9) // 10 * 10)
            if onset < finish:
                intervals.append((onset, finish, token))
    boundaries = sorted({start, end} | {t for pair in intervals for t in pair[:2]})
    phase_start, active = start, None
    for point in boundaries[:-1]:
        current = next(
            (
                token
                for onset, finish, token in reversed(intervals)
                if onset <= point < finish
            ),
            None,
        )
        if current is not active:
            if phase_start < point:
                yield phase_start, point, active
            phase_start, active = point, current
    yield phase_start, end, active


def _ass_text(cue: CaptionCue, track: CaptionTrack, active: Token | None) -> str:
    style = track.style
    text_color = _ass_color(style.renk.metin)
    highlight = style.renk.vurgu
    lines = []
    for line in cue.lines:
        words = []
        for index, token in enumerate(line):
            word = escape_ass(token.text)
            if token is active and highlight is not None:
                word = rf"{{\1c{_ass_color(highlight)}&}}{word}{{\1c{text_color}&}}"
            words.append(word if index == 0 or token.joined else " " + word)
        lines.append("".join(words))
    weight = "" if style.font.kalinlik == 700 else rf"\b{style.font.kalinlik}"
    tags = rf"{{\pos({CENTER_X},{style.anchor_y})\fs{cue.font_size}{weight}}}"
    return tags + r"\N".join(lines)


def render_ass(track: CaptionTrack) -> str:
    """Serialize ASS with the active word highlighted during its speech."""
    style = track.style
    colors = style.renk
    primary = _ass_color(colors.metin, "00")
    border = _ass_color(colors.kutu or colors.kontur, "66" if colors.kutu else "00")
    background = _ass_color(colors.dolgu, "00")
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {WIDTH}",
        f"PlayResY: {HEIGHT}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{style.font.ass_family},{style.font.boyut},{primary},{primary},"
        f"{border},{background},-1,0,0,0,100,100,0,0,{3 if colors.kutu else 1},"
        f"{style.altyazi.kontur_px},0,2,0,0,0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = (
        f"Dialogue: 0,{_clock(start, ass=True)},{_clock(end, ass=True)},"
        f"Caption,,0,0,0,,{_ass_text(cue, track, active)}"
        for cue in track.cues
        for start, end, active in _word_phases(cue, track.clip.start_ms, colors.vurgu)
    )
    return "\n".join((*header, *events)) + "\n"


def render_srt(track: CaptionTrack) -> str:
    """Serialize plain UTF-8 subtitles starting at the clip time origin."""
    origin = track.clip.start_ms
    return "".join(
        f"{index}\n{_clock(cue.range.start_ms - origin, ass=False)} --> "
        f"{_clock(cue.range.end_ms - origin, ass=False)}\n{cue.text}\n\n"
        for index, cue in enumerate(track.cues, start=1)
    )


def write_ass(track: CaptionTrack, path: Path) -> None:
    """Write ASS with stable UTF-8 encoding and LF line endings."""
    path.write_text(render_ass(track), encoding="utf-8", newline="\n")


def write_srt(track: CaptionTrack, path: Path) -> None:
    """Write SRT with stable UTF-8 encoding and LF line endings."""
    path.write_text(render_srt(track), encoding="utf-8", newline="\n")
