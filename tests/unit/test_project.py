import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from klipper.domain import Project, Transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize(
    ("field_path", "value", "error"),
    [
        (("source", "section", "end_ms"), 4001, "section exceeds"),
        (("source", "section", "end_ms"), 0, "less than end_ms"),
        (("candidates", 0, "range", "start_ms"), -1, "greater than or equal"),
        (("candidates", 0, "range", "end_ms"), 4001, "candidate range exceeds"),
        (("edit", "range", "end_ms"), 4001, "edit range exceeds"),
        (("edit", "candidate_id"), "missing", "unknown IDs"),
        (("edit", "cues", 1, "range", "start_ms"), 999, "must not overlap"),
        (("edit", "cues", 1, "range", "end_ms"), 4001, "within edit range"),
        (("edit", "cues", 0, "range", "start_ms"), 99, "within edit range"),
    ],
)
def test_project_rejects_invalid_content(field_path, value, error):
    data = json.loads((FIXTURES / "project.json").read_bytes())
    target = data
    for piece in field_path[:-1]:
        target = target[piece]
    target[field_path[-1]] = value

    with pytest.raises(ValidationError, match=error):
        Project.model_validate_json(json.dumps(data))


def test_project_rejects_duplicate_candidate_ids():
    data = json.loads((FIXTURES / "project.json").read_bytes())
    data["candidates"].append(data["candidates"][0])

    with pytest.raises(ValidationError, match="candidate IDs must be unique"):
        Project.model_validate_json(json.dumps(data))


def test_project_rejects_reordered_cues():
    data = json.loads((FIXTURES / "project.json").read_bytes())
    data["edit"]["cues"].reverse()

    with pytest.raises(ValidationError, match="chronological order"):
        Project.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    ("layout", "crop_rect", "error"),
    [
        ("crop", None, "required when layout is crop"),
        (
            "fit",
            {"x": 0, "y": 0, "width": 1, "height": 1},
            "must be null when layout is fit",
        ),
    ],
)
def test_project_rejects_invalid_crop_rect(layout, crop_rect, error):
    data = json.loads((FIXTURES / "project.json").read_bytes())
    data["edit"]["layout"] = layout
    data["edit"]["crop_rect"] = crop_rect

    with pytest.raises(ValidationError, match=error):
        Project.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("field", ["source_sha256", "model_sha256"])
def test_transcript_rejects_malformed_sha256(field):
    data = json.loads((FIXTURES / "transcript.json").read_bytes())
    data[field] = "A" * 64

    with pytest.raises(ValidationError, match="String should match pattern"):
        Transcript.model_validate_json(json.dumps(data))


def test_project_rejects_transcript_from_another_project():
    project = Project.model_validate_json((FIXTURES / "project.json").read_bytes())
    transcript_data = json.loads((FIXTURES / "transcript.json").read_bytes())
    transcript_data["project_id"] = "f429e94f-789e-463e-b6ef-6a916f72b4eb"
    transcript = Transcript.model_validate_json(json.dumps(transcript_data))

    with pytest.raises(ValueError, match="project_id does not match"):
        project.validate_transcript(transcript)


def test_transcript_rejects_unknown_word_reference():
    data = json.loads((FIXTURES / "transcript.json").read_bytes())
    data["sentences"][0]["word_ids"] = ["missing"]

    with pytest.raises(ValidationError, match="sentence word_ids"):
        Transcript.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    ("field", "error"), [("words", "word IDs"), ("sentences", "sentence IDs")]
)
def test_transcript_rejects_duplicate_ids(field, error):
    data = json.loads((FIXTURES / "transcript.json").read_bytes())
    data[field].append(data[field][0])

    with pytest.raises(ValidationError, match=f"{error} must be unique"):
        Transcript.model_validate_json(json.dumps(data))


def test_published_project_schema_is_current():
    schema = FIXTURES.parents[1] / "docs" / "schema" / "project.v1.json"
    assert json.loads(schema.read_bytes()) == Project.model_json_schema()
