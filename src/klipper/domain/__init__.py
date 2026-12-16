"""Version 1 project and transcript models."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

SCHEMA_VERSION = 1

Identifier = Annotated[str, Field(min_length=1)]
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Milliseconds = Annotated[int, Field(ge=0)]
Revision = Annotated[int, Field(ge=0)]
Fraction = Annotated[float, Field(ge=0, le=1)]


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, revalidate_instances="always"
    )


class Range(_Model):
    """A half-open interval in milliseconds on the source timeline."""

    start_ms: Milliseconds
    end_ms: Milliseconds

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        """Require a positive interval."""
        if self.start_ms >= self.end_ms:
            raise ValueError("range start_ms must be less than end_ms")
        return self


class Source(_Model):
    """Media metadata and the selected source section."""

    path: Identifier
    duration_ms: Annotated[int, Field(gt=0)]
    width: Annotated[int, Field(gt=0)]
    height: Annotated[int, Field(gt=0)]
    rotation_deg: int
    video_index: Annotated[int, Field(ge=0)]
    audio_index: Annotated[int, Field(ge=0)] | None
    section: Range

    @model_validator(mode="after")
    def validate_section(self) -> Self:
        """Keep the selected section inside the source."""
        if self.section.end_ms > self.duration_ms:
            raise ValueError("source section exceeds source duration_ms")
        return self


class Permission(_Model):
    """Record permissions granted for the source."""

    use: bool
    demo: bool
    note: str | None = None


class Word(_Model):
    """A timed transcript word."""

    id: Identifier
    range: Range
    text: str


class Sentence(_Model):
    """A timed transcript sentence referencing its words."""

    id: Identifier
    range: Range
    text: str
    word_ids: list[Identifier]
    complete: bool
    flags: list[str]

    @property
    def unreliable(self) -> bool:
        """Read optional reason suffixes without changing schema v1 string flags."""
        return any(flag.partition(":")[0] == "unreliable" for flag in self.flags)


def _unique_ids(ids: list[str], field: str) -> set[str]:
    unique = set(ids)
    if len(unique) != len(ids):
        raise ValueError(f"{field} must be unique")
    return unique


def _require_references(ids: list[str], known_ids: set[str], field: str) -> None:
    unknown = set(ids) - known_ids
    if unknown:
        raise ValueError(f"{field} contains unknown IDs: {', '.join(sorted(unknown))}")


class _VersionedDocument(_Model):
    schema_version: Literal[1]
    project_id: UUID
    source_sha256: SHA256


class Transcript(_VersionedDocument):
    """An immutable transcription document with its model and cache identity."""

    model_id: Identifier
    model_sha256: SHA256
    engine_version: Identifier
    language: Identifier
    cache_key: Identifier
    words: list[Word]
    sentences: list[Sentence]

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        """Check transcript IDs, chronological order, and word references."""
        word_ids = _unique_ids([word.id for word in self.words], "word IDs")
        _unique_ids([sentence.id for sentence in self.sentences], "sentence IDs")
        for entries in (self.words, self.sentences):
            for previous, current in zip(entries, entries[1:], strict=False):
                if previous.range.start_ms > current.range.start_ms:
                    raise ValueError("transcript ranges must be in chronological order")
        for sentence in self.sentences:
            _require_references(sentence.word_ids, word_ids, "sentence word_ids")
        return self

    def validate_source(self, source_sha256: str, duration_ms: int) -> None:
        """Check the source fingerprint and the bounds of the transcript."""
        if self.source_sha256 != source_sha256:
            raise ValueError("transcript source_sha256 does not match the project")
        if any(word.range.end_ms > duration_ms for word in self.words):
            raise ValueError("word range exceeds source duration_ms")
        if any(sentence.range.end_ms > duration_ms for sentence in self.sentences):
            raise ValueError("sentence range exceeds source duration_ms")


class Annotation(_Model):
    """Editorial metadata for a transcript sentence."""

    sentence_id: Identifier
    speaker: Literal["konuk", "sunucu", "bilinmiyor"]
    corrected_text: str | None = None
    topics: list[str]


class CandidateFlag(_Model):
    """A selection flag and the text it matched."""

    kind: Identifier
    match: str


class Candidate(_Model):
    """A proposed or manually selected clip."""

    id: Identifier
    range: Range
    sentence_ids: list[Identifier]
    first_sentence: str
    score: Annotated[float, Field(allow_inf_nan=False)]
    reasons: list[str]
    flags: list[CandidateFlag]
    origin: Literal["manuel", "öneri"]


class NormalizedRect(_Model):
    """A positive rectangle within normalized image coordinates."""

    x: Fraction
    y: Fraction
    width: Annotated[float, Field(gt=0, le=1)]
    height: Annotated[float, Field(gt=0, le=1)]

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        """Keep the right and bottom edges inside the frame."""
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("normalized rectangle exceeds the frame")
        return self


class Cue(_Model):
    """A timed caption and the sentences it represents."""

    range: Range
    text: str
    sentence_ids: list[Identifier]


class Edit(_Model):
    """Current clip edit, captions, and approval."""

    candidate_id: Identifier
    range: Range
    layout: Literal["fit", "crop"]
    crop_rect: NormalizedRect | None = None
    protected_regions: list[NormalizedRect]
    style_id: Identifier
    cues: list[Cue]
    # Corrected cues the current range hides or trims, restored when it grows back.
    hidden_cues: list[Cue] = Field(default_factory=list)
    approved_revision: Revision | None = None

    @model_serializer(mode="wrap")
    def omit_empty_hidden_cues(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        """Leave out an empty hidden_cues so Klipper 0.4.0 still opens the file."""
        data = handler(self)
        if not self.hidden_cues:
            data.pop("hidden_cues", None)
        return data

    @model_validator(mode="after")
    def validate_cues(self) -> Self:
        """Require cues to fit this edit and be ordered and non-overlapping."""
        if self.layout == "crop" and self.crop_rect is None:
            raise ValueError("crop_rect is required when layout is crop")
        if self.layout == "fit" and self.crop_rect is not None:
            raise ValueError("crop_rect must be null when layout is fit")
        for previous, current in zip(self.cues, self.cues[1:], strict=False):
            if previous.range.end_ms > current.range.start_ms:
                raise ValueError(
                    "cues must be in chronological order and must not overlap"
                )
        for cue in self.cues:
            if (
                cue.range.start_ms < self.range.start_ms
                or cue.range.end_ms > self.range.end_ms
            ):
                raise ValueError("cue range must be within edit range")
        return self


class Export(_Model):
    """A render receipt for an approved edit revision."""

    edit_revision: Revision
    path: Identifier
    sha256: SHA256
    render_key: Identifier
    approved_at: datetime
    app_version: Identifier
    verified: bool


class UIState(_Model):
    """Resume review at a position on the source timeline."""

    candidate_id: Identifier
    position_ms: Milliseconds
    include_question: bool = False
    context_ms: Milliseconds = 10_000


class Project(_VersionedDocument):
    """The editable project document."""

    revision: Revision = 0
    source: Source
    permission: Permission
    cache_key: Identifier | None = None
    annotations: list[Annotation] = Field(default_factory=list)
    candidates: list[Candidate] = Field(default_factory=list)
    edit: Edit | None = None
    exports: list[Export] = Field(default_factory=list)
    ui_state: UIState | None = None

    @model_validator(mode="after")
    def validate_content(self) -> Self:
        """Check project references and bounds that require no transcript."""
        _unique_ids(
            [item.sentence_id for item in self.annotations], "annotation sentence IDs"
        )
        candidate_ids = _unique_ids(
            [item.id for item in self.candidates], "candidate IDs"
        )
        if any(item.range.end_ms > self.source.duration_ms for item in self.candidates):
            raise ValueError("candidate range exceeds source duration_ms")
        if self.ui_state is not None:
            _require_references(
                [self.ui_state.candidate_id], candidate_ids, "ui_state candidate_id"
            )
            if self.ui_state.position_ms > self.source.duration_ms:
                raise ValueError("ui_state position exceeds source duration_ms")
        if self.edit is not None:
            _require_references(
                [self.edit.candidate_id], candidate_ids, "edit candidate_id"
            )
            if self.edit.range.end_ms > self.source.duration_ms:
                raise ValueError("edit range exceeds source duration_ms")
            if any(
                cue.range.end_ms > self.source.duration_ms
                for cue in [*self.edit.cues, *self.edit.hidden_cues]
            ):
                raise ValueError("cue range exceeds source duration_ms")
            if self.edit.approved_revision not in (None, self.revision):
                raise ValueError(
                    "edit approved_revision must match the project revision"
                )
        return self

    def validate_transcript(self, transcript: Transcript | None) -> None:
        """Validate the transcript identity, source bounds, and sentence references."""
        sentence_ids: set[str] = set()
        if transcript is not None:
            if (
                transcript.project_id is not None
                and transcript.project_id != self.project_id
            ):
                raise ValueError("transcript project_id does not match the project")
            transcript.validate_source(self.source_sha256, self.source.duration_ms)
            if self.cache_key != transcript.cache_key:
                raise ValueError("transcript cache_key does not match the project")
            sentence_ids = {item.id for item in transcript.sentences}
        _require_references(
            [item.sentence_id for item in self.annotations],
            sentence_ids,
            "annotation sentence_id",
        )
        for candidate in self.candidates:
            _require_references(
                candidate.sentence_ids, sentence_ids, "candidate sentence_ids"
            )
        if self.edit is not None:
            for cue in [*self.edit.cues, *self.edit.hidden_cues]:
                _require_references(cue.sentence_ids, sentence_ids, "cue sentence_ids")
