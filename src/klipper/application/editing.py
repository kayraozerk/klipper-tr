"""Correct the current edit's range, captions and framing without running ASR."""

import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from klipper import captions, store
from klipper.asr import _user_home
from klipper.captions.layout import Token, font_at, line_width, turkish_upper
from klipper.captions.style import SAFE_WIDTH, CaptionStyle
from klipper.domain import (
    Candidate,
    Cue,
    Edit,
    NormalizedRect,
    Project,
    Range,
    Transcript,
    UIState,
    Word,
)
from klipper.media import probe
from klipper.selection import MAX_CLIP_MS, MIN_CLIP_MS

from . import framing as framing_
from .recipe import _track
from .session import STALE, _candidate

Snap = Literal["word", "sentence", "free"]
# Clip length limits shared with selection: 15–90 s preferred, 180 s at most.
MIN_DURATION_MS = MIN_CLIP_MS
MAX_DURATION_MS = MAX_CLIP_MS
_STEP = 10  # ASS timestamps have centisecond precision.
_ANY = Range(start_ms=0, end_ms=1)
CROP_ONLY = "--crop yalnız sabit kırpma (--frame crop) ile kullanılabilir."


@dataclass(frozen=True)
class Changes:
    """One user correction. Everything given is applied in a single revision."""

    style: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    start_words: int = 0
    end_words: int = 0
    snap: Snap = "word"
    replace: tuple[str, str] | None = None
    cue: int | None = None
    text: str | None = None
    split: bool = False
    split_at: int | None = None
    merge: bool = False
    reset_captions: bool = False
    # Framing: a crop rectangle implies the crop layout. Protected regions
    # replace the stored list; an empty tuple clears it, None leaves it alone.
    layout: Literal["fit", "crop"] | None = None
    crop_rect: NormalizedRect | None = None
    protected_regions: tuple[NormalizedRect, ...] | None = None

    @property
    def framing(self) -> bool:
        """Whether a framing change was requested."""
        return (
            self.layout is not None
            or self.crop_rect is not None
            or self.protected_regions is not None
        )

    @property
    def captions(self) -> bool:
        """Whether a caption text operation was requested."""
        return bool(self.replace or self.text is not None or self.split or self.merge)


@dataclass(frozen=True)
class CueState:
    """A caption as it will be rendered, with its editorial status."""

    range: Range
    text: str
    characters_per_second: float
    overflow: bool
    fast: bool
    protected: bool = False


@dataclass(frozen=True)
class State:
    """The current edit of one candidate, for display in the CLI and desktop."""

    project: Project
    candidate: Candidate
    edit: Edit
    transcript: Transcript
    cues: tuple[CueState, ...]
    start_inside_sentence: bool
    end_inside_sentence: bool
    framing: framing_.Framing
    changed: bool = False

    @property
    def duration_ms(self) -> int:
        """Return the clip length in milliseconds."""
        return self.edit.range.end_ms - self.edit.range.start_ms

    @property
    def duration_ok(self) -> bool:
        """Report whether the clip is within the 15–180 second limits."""
        return MIN_DURATION_MS <= self.duration_ms <= MAX_DURATION_MS

    @property
    def manual(self) -> bool:
        """Report whether captions were corrected by hand."""
        return bool(self.edit.cues)

    @property
    def approved(self) -> bool:
        """Report whether this exact revision of the candidate's edit is approved."""
        current = self.project.edit
        return bool(
            current
            and current.candidate_id == self.candidate.id
            and current.approved_revision == self.project.revision
        )

    def warnings(self) -> list[str]:
        """Describe problems in Turkish without blocking the edit."""
        items = []
        if self.start_inside_sentence:
            items.append("Başlangıç cümle ortasında.")
        if self.end_inside_sentence:
            items.append("Bitiş cümle ortasında.")
        if not self.duration_ok:
            items.append(
                f"Süre {self.duration_ms / 1000:.1f} sn; klip 15–180 sn arasında olmalı."
            )
        overflow = sum(cue.overflow for cue in self.cues)
        fast = sum(cue.fast for cue in self.cues)
        if overflow:
            items.append(f"{overflow} altyazı satırı güvenli alana sığmıyor.")
        if fast:
            items.append(f"{fast} altyazı okuma hızını aşıyor.")
        covered = sum(cue.protected for cue in self.cues)
        if covered:
            items.append(framing_.COVERS.format(covered))
        items.extend(self.framing.warnings())
        return items


def _transcript(folder: Path) -> Transcript:
    transcript = store.load_transcript(folder)
    if transcript is None:
        raise ValueError(
            "Döküm bulunamadı. Önce klipper transcribe komutunu çalıştırın."
        )
    return transcript


def _target(project: Project, reference: str | None) -> Candidate:
    if reference is None and project.edit is not None:
        reference = project.edit.candidate_id
    return _candidate(project, reference)


def _edit_for(project: Project, candidate: Candidate) -> Edit:
    if project.edit is not None and project.edit.candidate_id == candidate.id:
        return project.edit.model_copy(deep=True)
    return Edit(
        candidate_id=candidate.id,
        range=candidate.range,
        layout="fit",
        protected_regions=[],
        style_id="reels",
        cues=[],
    )


def _inside(transcript: Transcript, ms: int) -> bool:
    return any(s.range.start_ms < ms < s.range.end_ms for s in transcript.sentences)


def _fps(folder: Path, project: Project) -> float:
    return probe(folder / project.source.path).fps


def _status(track: captions.CaptionTrack) -> tuple[CueState, ...]:
    style = track.style
    result = []
    for cue in track.cues:
        font = font_at(style.font.path, cue.font_size)
        outline = style.altyazi.kontur_px
        overflow = len(cue.lines) > style.altyazi.max_satir or any(
            line_width(line, font, outline) > SAFE_WIDTH for line in cue.lines
        )
        text = cue.text
        speed = (
            len(text.replace("\n", " "))
            * 1000
            / max(1, cue.range.end_ms - cue.range.start_ms)
        )
        result.append(
            CueState(
                cue.range,
                text,
                speed,
                overflow,
                speed > style.altyazi.max_kr_sn,
                "protected_region" in cue.flags,
            )
        )
    return tuple(result)


def _state(
    folder: Path,
    project: Project,
    candidate: Candidate,
    edit: Edit,
    transcript: Transcript,
    fps: float,
) -> State:
    style = captions.load_style(edit.style_id)
    framing = framing_.resolve(folder, project, edit, style)
    return State(
        project=project,
        candidate=candidate,
        edit=edit,
        transcript=transcript,
        cues=_status(_track(edit, transcript, fps, framing)),
        start_inside_sentence=_inside(transcript, edit.range.start_ms),
        end_inside_sentence=_inside(transcript, edit.range.end_ms),
        framing=framing,
    )


def state(folder: Path, reference: str | None = None) -> State:
    """Read the edit of a candidate. A candidate without an edit is shown unsaved."""
    folder = folder.absolute()
    project = store.open_project(folder)
    transcript = _transcript(folder)
    candidate = _target(project, reference)
    edit = _edit_for(project, candidate)
    return _state(folder, project, candidate, edit, transcript, _fps(folder, project))


def shift_start(words: Sequence[Word], start_ms: int, delta: int) -> int:
    """Move a start boundary by whole words, snapping a free cut first."""
    starts = [word.range.start_ms for word in words]
    if not starts:
        raise ValueError("Dökümde kelime yok.")
    index = bisect_left(starts, start_ms)
    if index < len(starts) and starts[index] == start_ms:
        target = index + delta
    else:
        target = index + delta - 1 if delta > 0 else index + delta
    return starts[max(0, min(len(starts) - 1, target))]


def shift_end(words: Sequence[Word], end_ms: int, delta: int) -> int:
    """Move an end boundary by whole words, snapping a free cut first."""
    ends = [word.range.end_ms for word in words]
    if not ends:
        raise ValueError("Dökümde kelime yok.")
    index = bisect_right(ends, end_ms) - 1
    if index >= 0 and ends[index] == end_ms:
        target = index + delta
    else:
        target = index + delta + 1 if delta < 0 else index + delta
    return ends[max(0, min(len(ends) - 1, target))]


def snap(transcript: Transcript, ms: int, mode: Snap, side: str) -> int:
    """Seat a clicked time on a word or sentence boundary unless the cut is free."""
    if mode == "free":
        return ms
    spans = [
        item.range
        for item in (transcript.words if mode == "word" else transcript.sentences)
    ]
    if not spans:
        raise ValueError("Dökümde kelime yok.")
    if side == "start":
        for span in spans:
            if span.start_ms <= ms < span.end_ms:
                return span.start_ms
        return min((span.start_ms for span in spans), key=lambda t: abs(t - ms))
    for span in spans:
        if span.start_ms < ms <= span.end_ms:
            return span.end_ms
    return min((span.end_ms for span in spans), key=lambda t: abs(t - ms))


def _range(
    current: Range, transcript: Transcript, section: Range, changes: Changes
) -> Range:
    start, end = current.start_ms, current.end_ms
    if changes.start_ms is not None:
        start = snap(transcript, changes.start_ms, changes.snap, "start")
    if changes.end_ms is not None:
        end = snap(transcript, changes.end_ms, changes.snap, "end")
    if changes.start_words:
        moved = shift_start(transcript.words, start, changes.start_words)
        if moved == start:
            raise ValueError("Başlangıç bu yönde daha fazla kaydırılamaz.")
        start = moved
    if changes.end_words:
        moved = shift_end(transcript.words, end, changes.end_words)
        if moved == end:
            raise ValueError("Bitiş bu yönde daha fazla kaydırılamaz.")
        end = moved
    if start >= end:
        raise ValueError("Başlangıç bitişten önce olmalı.")
    if start < section.start_ms or end > section.end_ms:
        raise ValueError("Klip seçilen bölümün dışına taşamaz.")
    return Range(start_ms=start, end_ms=end)


def _cue(interval: Range, text: str, transcript: Transcript) -> Cue:
    return Cue(
        range=interval,
        text=text,
        sentence_ids=[
            sentence.id
            for sentence in transcript.sentences
            if sentence.range.start_ms < interval.end_ms
            and interval.start_ms < sentence.range.end_ms
        ],
    )


def _automatic(
    transcript: Transcript,
    interval: Range,
    edit: Edit,
    fps: float,
    *,
    gap: bool = False,
) -> list[Cue]:
    words = transcript.words
    if gap:
        # Fill only words wholly inside a gap; a neighbouring cue already holds the rest.
        words = [
            word
            for word in words
            if interval.start_ms <= word.range.start_ms
            and word.range.end_ms <= interval.end_ms
        ]
    track = captions.build_cues(
        words, interval, captions.load_style(edit.style_id), fps=fps
    )
    return [
        _cue(cue.range, cue.text, transcript) for cue in track.cues if cue.text.strip()
    ]


def _overlaps(first: Range, second: Range) -> bool:
    return first.start_ms < second.end_ms and second.start_ms < first.end_ms


def _clip(cue: Cue, interval: Range) -> Range:
    return Range(
        start_ms=max(cue.range.start_ms, interval.start_ms),
        end_ms=min(cue.range.end_ms, interval.end_ms),
    )


def _copy_of(original: Cue, edit: Edit) -> int | None:
    """Find the untouched trimmed copy of a stored cue, if it is still on screen."""
    if not _overlaps(original.range, edit.range):
        return None
    trimmed = _clip(original, edit.range)
    for index, cue in enumerate(edit.cues):
        if cue.range == trimmed and cue.text == original.text:
            return index
    return None


def _restorable(edit: Edit) -> list[Cue]:
    """Keep stored cues only while their trimmed copy is unchanged.

    Editing, splitting or merging a trimmed cue makes the current edit the truth,
    so its stored full version is forgotten and never restored.
    """
    return [
        original
        for original in edit.hidden_cues
        if not _overlaps(original.range, edit.range)
        or _copy_of(original, edit) is not None
    ]


def _canonical(edit: Edit) -> list[Cue]:
    """Rebuild corrected cues at their full times where they are still untouched."""
    cues: list[Cue] = []
    copies: set[int] = set()
    for original in _restorable(edit):
        index = _copy_of(original, edit)
        if index is not None:
            copies.add(index)
        cues.append(original)
    cues.extend(cue for i, cue in enumerate(edit.cues) if i not in copies)
    return sorted(cues, key=lambda cue: cue.range.start_ms)


def _reflow(
    edit: Edit, interval: Range, transcript: Transcript, fps: float
) -> tuple[list[Cue], list[Cue]]:
    """Show corrected cues within the new range, trimming edges and hiding the rest.

    Hidden and trimmed cues keep their full times in hidden_cues, so moving the
    boundary back restores them. New edges without corrections use the words.
    """
    visible: list[Cue] = []
    hidden: list[Cue] = []
    for cue in _canonical(edit):
        if (
            interval.start_ms <= cue.range.start_ms
            and cue.range.end_ms <= interval.end_ms
        ):
            visible.append(cue)
            continue
        hidden.append(cue)
        if _overlaps(cue.range, interval):
            visible.append(cue.model_copy(update={"range": _clip(cue, interval)}))
    if not visible:
        return [], hidden
    cues = []
    if interval.start_ms < visible[0].range.start_ms:
        head = Range(start_ms=interval.start_ms, end_ms=visible[0].range.start_ms)
        cues.extend(_automatic(transcript, head, edit, fps, gap=True))
    cues.extend(visible)
    if visible[-1].range.end_ms < interval.end_ms:
        tail = Range(start_ms=visible[-1].range.end_ms, end_ms=interval.end_ms)
        cues.extend(_automatic(transcript, tail, edit, fps, gap=True))
    return cues, hidden


def move_range(folder: Path, project: Project, edit: Edit, interval: Range) -> Edit:
    """Move an edit's range, keeping, trimming and storing corrected captions."""
    edit = edit.model_copy(deep=True)
    if interval != edit.range and (edit.cues or edit.hidden_cues):
        transcript = _transcript(folder)
        edit.cues, edit.hidden_cues = _reflow(
            edit, interval, transcript, _fps(folder, project)
        )
    edit.range = interval
    edit.approved_revision = None
    return edit


def _width(text: str, style: CaptionStyle) -> float:
    font = font_at(style.font.path, style.font.boyut)
    return line_width((Token(text, _ANY, False),), font, style.altyazi.kontur_px)


def _fits(text: str, style: CaptionStyle) -> bool:
    lines = text.split("\n")
    return len(lines) <= style.altyazi.max_satir and all(
        _width(line, style) <= SAFE_WIDTH for line in lines
    )


def wrap(words: Sequence[str], style: CaptionStyle) -> str:
    """Use one line if it fits, otherwise the most balanced two-line break."""
    single = " ".join(words)
    if style.altyazi.max_satir == 1 or len(words) < 2:
        return single
    if _width(single, style) <= SAFE_WIDTH:
        return single
    split = min(
        range(1, len(words)),
        key=lambda k: max(
            _width(" ".join(words[:k]), style), _width(" ".join(words[k:]), style)
        ),
    )
    return " ".join(words[:split]) + "\n" + " ".join(words[split:])


def _nfc(text: str) -> str:
    # macOS may pass composed Turkish letters through argv in decomposed form.
    return unicodedata.normalize("NFC", text)


def _clean(text: str, style: CaptionStyle) -> str:
    lines = [" ".join(line.split()) for line in _nfc(text).split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        raise ValueError("Altyazı metni boş olamaz.")
    if len(lines) == 1:
        return wrap(lines[0].split(), style)
    return "\n".join(lines)


def _split_time(cue: Cue, words: list[str], at: int, transcript: Transcript) -> int:
    spoken = [
        word
        for word in transcript.words
        if cue.range.start_ms <= word.range.start_ms < cue.range.end_ms
    ]
    if len(spoken) == len(words):
        moment = spoken[at].range.start_ms
    else:
        # Without a word match, divide the cue in proportion to its characters.
        share = len(" ".join(words[:at])) / len(" ".join(words))
        span = cue.range.end_ms - cue.range.start_ms
        moment = cue.range.start_ms + round(span * share)
    moment = moment // _STEP * _STEP
    return max(cue.range.start_ms + _STEP, min(cue.range.end_ms - _STEP, moment))


def _captions(
    cues: list[Cue], changes: Changes, style: CaptionStyle, transcript: Transcript
) -> list[Cue]:
    if changes.replace:
        find, replacement = map(_nfc, changes.replace)
        if not find:
            raise ValueError("Aranacak metin boş olamaz.")
        if style.altyazi.buyuk_harf:
            find, replacement = turkish_upper(find), turkish_upper(replacement)
        count = sum(cue.text.count(find) for cue in cues)
        if not count:
            raise ValueError(f"“{find}” altyazılarda bulunamadı.")
        updated = []
        for cue in cues:
            text = cue.text.replace(find, replacement)
            if text != cue.text:
                if not text.strip():
                    continue
                if not _fits(text, style):
                    text = wrap(text.split(), style)
            updated.append(cue.model_copy(update={"text": text}))
        if not updated:
            raise ValueError("Değiştirme bütün altyazıları siler.")
        cues = updated
    if changes.cue is None:
        if changes.text is not None or changes.split or changes.merge:
            raise ValueError("--text, --split ve --merge için --cue gerekli.")
        return cues
    index = changes.cue - 1
    if not 0 <= index < len(cues):
        raise ValueError(f"Altyazı {changes.cue} yok. 1–{len(cues)} arası seçin.")
    if changes.text is not None:
        cues[index] = cues[index].model_copy(
            update={"text": _clean(changes.text, style)}
        )
    if changes.split:
        cue = cues[index]
        words = cue.text.split()
        if len(words) < 2:
            raise ValueError("Bölmek için altyazıda en az iki kelime olmalı.")
        at = len(words) // 2 if changes.split_at is None else changes.split_at
        if not 1 <= at < len(words):
            raise ValueError(f"Bölme noktası 1–{len(words) - 1} arası olmalı.")
        moment = _split_time(cue, words, at, transcript)
        cues[index : index + 1] = [
            _cue(
                Range(start_ms=cue.range.start_ms, end_ms=moment),
                wrap(words[:at], style),
                transcript,
            ),
            _cue(
                Range(start_ms=moment, end_ms=cue.range.end_ms),
                wrap(words[at:], style),
                transcript,
            ),
        ]
    elif changes.merge:
        if index + 1 >= len(cues):
            raise ValueError("Son altyazı bir sonrakiyle birleştirilemez.")
        first, second = cues[index], cues[index + 1]
        cues[index : index + 2] = [
            _cue(
                Range(start_ms=first.range.start_ms, end_ms=second.range.end_ms),
                wrap(first.text.split() + second.text.split(), style),
                transcript,
            )
        ]
    return cues


def apply(
    folder: Path,
    reference: str | None,
    changes: Changes,
    *,
    expected_revision: int | None = None,
) -> State:
    """Save one correction. A content change raises the revision and drops approval.

    With expected_revision, a project changed elsewhere is rejected unchanged.
    """
    folder = folder.absolute()
    if changes.layout == "fit" and changes.crop_rect is not None:
        raise ValueError(CROP_ONLY)
    before = store.open_project(folder)
    if expected_revision is not None and before.revision != expected_revision:
        raise ValueError(STALE)
    transcript = _transcript(folder)
    candidate = _target(before, reference)
    project = before.model_copy(deep=True)
    edit = _edit_for(project, candidate)
    if changes.style is not None:
        captions.load_style(changes.style)
        edit.style_id = changes.style
    if changes.framing:
        _frame(edit, folder, project, changes)
    rate: list[float] = []

    def fps() -> float:
        if not rate:
            rate.append(_fps(folder, project))
        return rate[0]

    interval = _range(edit.range, transcript, project.source.section, changes)
    moved = interval != edit.range
    if moved:
        if edit.cues or edit.hidden_cues:
            edit.cues, edit.hidden_cues = _reflow(edit, interval, transcript, fps())
        edit.range = interval
    if changes.reset_captions:
        edit.cues, edit.hidden_cues = [], []
    if changes.captions:
        style = captions.load_style(edit.style_id)
        automatic = [] if edit.cues else _automatic(transcript, edit.range, edit, fps())
        cues = _captions(list(edit.cues or automatic), changes, style, transcript)
        # Saving automatic captions unchanged keeps them automatic: no revision.
        edit.cues = [] if cues == automatic else cues
        edit.hidden_cues = _restorable(edit)
    project.edit = edit
    state_before = project.ui_state
    same = state_before is not None and state_before.candidate_id == candidate.id
    position = state_before.position_ms if same else edit.range.start_ms
    project.ui_state = UIState(
        candidate_id=candidate.id,
        position_ms=min(position, project.source.duration_ms),
        # A hand-set range replaces the automatic question boundary.
        include_question=same and state_before.include_question and not moved,
        context_ms=state_before.context_ms if same else 10_000,
    )
    saved = store.save_project(folder, project, expected=before)
    result = _state(folder, saved, candidate, saved.edit, transcript, fps())
    return replace(result, changed=saved.revision != before.revision)


def _frame(edit: Edit, folder: Path, project: Project, changes: Changes) -> None:
    """Apply a layout, crop rectangle or protected region change to an edit."""
    shown = framing_.geometry(folder, project)
    layout = changes.layout or ("crop" if changes.crop_rect else edit.layout)
    if layout == "crop":
        if not shown.upright:
            raise ValueError(framing_.ROTATED)
        rect = changes.crop_rect or edit.crop_rect
        if rect is None:
            rect = framing_.default_crop(shown.width, shown.height)
        framing_.check_crop(rect, shown.width, shown.height)
        edit.layout, edit.crop_rect = "crop", rect
    else:
        edit.layout, edit.crop_rect = "fit", None
    if changes.protected_regions is not None:
        edit.protected_regions = list(changes.protected_regions)


def add_term(term: str) -> Path:
    """Add a spelling to the user's recognition vocabulary for future transcripts."""
    term = " ".join(_nfc(term).split())
    if not term:
        raise ValueError("Sözlüğe eklenecek terim boş olamaz.")
    home = _user_home()
    home.mkdir(parents=True, exist_ok=True)
    path = home / "names.txt"
    try:
        existing = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        existing = ""
    lines = [line.strip() for line in existing.splitlines()]
    if term not in lines:
        prefix = (
            existing if not existing or existing.endswith("\n") else existing + "\n"
        )
        store.atomic_write_text(path, f"{prefix}{term}\n")
    return path
