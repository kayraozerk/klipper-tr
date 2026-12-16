import fcntl
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

import klipper.store as store
from klipper.domain import Export, Project, Transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def documents() -> tuple[Project, Transcript]:
    return (
        Project.model_validate_json((FIXTURES / "project.json").read_bytes()),
        Transcript.model_validate_json((FIXTURES / "transcript.json").read_bytes()),
    )


@pytest.fixture
def saved_project(tmp_path, documents) -> Project:
    project, transcript = documents
    store.save_transcript(tmp_path, transcript)
    return store.save_project(tmp_path, project)


def test_save_and_open_round_trip(tmp_path, documents, saved_project):
    project, transcript = documents
    assert store.open_project(tmp_path) == saved_project == project
    assert store.load_transcript(tmp_path) == transcript


def test_draft_without_transcript(tmp_path, documents):
    project, _ = documents
    project.cache_key = None
    project.annotations = []
    project.candidates = []
    project.edit = None

    assert (
        store.save_project(tmp_path, project) == store.open_project(tmp_path) == project
    )
    assert store.load_transcript(tmp_path) is None


def test_attach_transcript_to_draft(tmp_path, documents):
    project, transcript = documents
    draft = project.model_copy(
        update={"cache_key": None, "annotations": [], "candidates": [], "edit": None}
    )
    store.save_project(tmp_path, draft)
    mismatched = transcript.model_copy(update={"source_sha256": "c" * 64})
    with pytest.raises(store.TranscriptLinkError, match="source_sha256"):
        store.save_transcript(tmp_path, mismatched)
    assert not (tmp_path / "transcript.json").exists()

    store.save_transcript(tmp_path, transcript)
    assert store.load_transcript(tmp_path) is None
    attached = store.save_project(tmp_path, project)

    assert store.load_transcript(tmp_path) == transcript
    assert attached.revision == draft.revision + 1
    assert attached.edit is not None
    assert attached.edit.approved_revision is None


@pytest.mark.parametrize("reference", ["annotation", "candidate", "cue"])
def test_store_rejects_unknown_sentence_references(tmp_path, saved_project, reference):
    assert saved_project.edit is not None
    if reference == "annotation":
        saved_project.annotations[0].sentence_id = "missing"
        field = "annotation sentence_id"
    elif reference == "candidate":
        saved_project.candidates[0].sentence_ids = ["missing"]
        field = "candidate sentence_ids"
    else:
        saved_project.edit.cues[0].sentence_ids = ["missing"]
        field = "cue sentence_ids"
    path = tmp_path / "project.json"
    before = path.read_bytes()

    with pytest.raises(store.TranscriptLinkError, match=field):
        store.save_project(tmp_path, saved_project)

    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("field", "value"), [("source_sha256", "c" * 64), ("cache_key", "different-cache")]
)
def test_transcript_link_checks_identity_on_save_and_open(
    tmp_path, saved_project, field, value
):
    path = tmp_path / "project.json"
    before = path.read_bytes()
    setattr(saved_project, field, value)

    with pytest.raises(store.TranscriptLinkError, match=field):
        store.save_project(tmp_path, saved_project)
    assert path.read_bytes() == before

    path.write_text(saved_project.model_dump_json())
    with pytest.raises(store.TranscriptLinkError, match=field):
        store.open_project(tmp_path)


def test_transcript_ranges_must_fit_the_source(tmp_path, documents):
    project, transcript = documents
    transcript.words[-1].range.end_ms = project.source.duration_ms + 1
    store.save_transcript(tmp_path, transcript)

    with pytest.raises(store.TranscriptLinkError, match="word range exceeds"):
        store.save_project(tmp_path, project)

    assert not (tmp_path / "project.json").exists()


def test_transcript_cannot_be_overwritten(tmp_path, documents, saved_project):
    _, transcript = documents
    path = tmp_path / "transcript.json"
    before = path.read_bytes()

    assert store.save_transcript(tmp_path, transcript) == transcript
    transcript.words[0].text = "Changed."
    with pytest.raises(store.ImmutableTranscriptError):
        store.save_transcript(tmp_path, transcript)

    assert path.read_bytes() == before
    assert store.open_project(tmp_path) == saved_project


@pytest.mark.parametrize("filename", ["project.json", "transcript.json"])
def test_unsupported_schema_leaves_directory_untouched(tmp_path, documents, filename):
    project, transcript = documents
    for name in ("project.json", "transcript.json"):
        data = json.loads((FIXTURES / name).read_bytes())
        if name == filename:
            data["schema_version"] = 2
        (tmp_path / name).write_text(json.dumps(data))
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    for operation in (
        lambda: store.open_project(tmp_path),
        lambda: store.load_transcript(tmp_path),
        lambda: store.save_project(tmp_path, project),
        lambda: store.save_transcript(tmp_path, transcript),
    ):
        with pytest.raises(store.UnsupportedSchemaVersionError) as error:
            operation()
        assert error.value.path == tmp_path / filename
        assert error.value.version == 2

    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize("operation", ["fsync", "replace"])
def test_interrupted_write_preserves_previous_file(
    tmp_path, saved_project, monkeypatch, operation
):
    path = tmp_path / "project.json"
    before = path.read_bytes()
    other_temp = tmp_path / ".project.json.other"
    other_temp.write_text("Unrelated temporary file")
    saved_project.permission.note = "Updated"

    def interrupt(*args):
        if operation == "replace":
            temporary, destination = args
            assert temporary.parent == destination.parent == tmp_path
            assert (
                Project.model_validate_json(temporary.read_bytes()).permission.note
                == "Updated"
            )
        raise OSError("simulated interrupted write")

    with monkeypatch.context() as patch:
        patch.setattr(os, operation, interrupt)
        with pytest.raises(OSError, match="simulated interrupted write"):
            store.save_project(tmp_path, saved_project)

    assert path.read_bytes() == before
    assert list(tmp_path.glob(".project.json.*")) == [other_temp]
    assert (
        store.save_project(tmp_path, saved_project).revision
        == saved_project.revision + 1
    )


def test_writer_lock_excludes_both_documents(tmp_path, documents, saved_project):
    _, transcript = documents
    with (tmp_path / ".klipper.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(store.ProjectLockedError):
            store.save_project(tmp_path, saved_project)
        with pytest.raises(store.ProjectLockedError):
            store.save_transcript(tmp_path, transcript)


def test_public_atomic_write_helpers_and_file_lock(tmp_path):
    path = tmp_path / "public.json"
    store.atomic_write_bytes(path, b"bytes")
    assert path.read_bytes() == b"bytes"
    store.atomic_write_text(path, "text")
    assert path.read_text() == "text"
    store.atomic_write_json(path, {"ok": True})
    assert json.loads(path.read_text()) == {"ok": True}

    lock_path = tmp_path / "public.lock"
    with store.file_lock(lock_path):
        with pytest.raises(BlockingIOError):
            with store.file_lock(lock_path):
                pass


def test_content_changes_advance_revision_and_clear_approval(tmp_path, saved_project):
    stale = saved_project.model_copy(deep=True)
    assert saved_project.edit is not None
    saved_project.edit.cues[0].text = "Updated"

    updated = store.save_project(tmp_path, saved_project)

    assert updated.revision == saved_project.revision + 1
    assert updated.edit is not None
    assert updated.edit.approved_revision is None
    assert store.open_project(tmp_path) == updated
    assert store.save_project(tmp_path, updated) == updated
    with pytest.raises(store.ProjectConflictError):
        store.save_project(tmp_path, stale)


def test_approval_and_export_receipt_preserve_content_revision(tmp_path, saved_project):
    assert saved_project.edit is not None
    saved_project.edit.approved_revision = None
    cleared = store.save_project(tmp_path, saved_project)
    assert cleared.revision == saved_project.revision
    assert cleared.edit is not None
    cleared.edit.approved_revision = cleared.revision
    approved = store.save_project(tmp_path, cleared)
    approved.exports.append(
        Export(
            edit_revision=approved.revision,
            path="synthetic-export.mp4",
            sha256="d" * 64,
            render_key="synthetic-render",
            approved_at=datetime(2026, 12, 15, tzinfo=UTC),
            app_version="0.1.0",
            verified=True,
        )
    )

    recorded = store.save_project(tmp_path, approved)

    assert recorded == store.open_project(tmp_path)
    assert recorded.edit is not None
    assert (
        recorded.edit.approved_revision == recorded.revision == saved_project.revision
    )


def test_file_lock_waits_for_release(tmp_path):
    import threading

    path = tmp_path / "wait.lock"
    with store.file_lock(path):
        threading.Timer(0.1, lambda: None).start()
        with pytest.raises(BlockingIOError):
            with store.file_lock(path, timeout=0.15):
                pass


def test_v1_project_opens_and_saves_after_new_selection(tmp_path, documents):
    """A v1.0 project/transcript pair survives the v1.1 selection unchanged in shape."""
    from klipper.application import session

    project, transcript = documents
    store.save_transcript(tmp_path, transcript)
    store.save_project(tmp_path, project)
    before = (tmp_path / "transcript.json").read_bytes()

    result = session.suggest(tmp_path)

    assert result is not None and result.candidates == []
    saved = store.open_project(tmp_path)
    # The hand-edited v1.0 candidate keeps its edit even though the new
    # selector does not propose it again.
    assert saved.edit is not None and saved.edit.candidate_id == "c1"
    assert saved.edit.cues == project.edit.cues
    assert [c.id for c in saved.candidates] == ["c1"]
    assert (tmp_path / "transcript.json").read_bytes() == before
    raw = json.loads((tmp_path / "project.json").read_bytes())
    schema = json.loads(
        (FIXTURES.parents[1] / "docs" / "schema" / "project.v1.json").read_bytes()
    )
    assert raw["schema_version"] == 1
    assert set(raw) <= set(schema["properties"])
    candidate_fields = set(schema["$defs"]["Candidate"]["properties"])
    assert all(set(c) <= candidate_fields for c in raw["candidates"])
    assert Project.model_validate_json((tmp_path / "project.json").read_bytes())
    cache = session.read_selection(tmp_path)
    assert cache["version"] == 1 and cache["selector"] == "rules"
