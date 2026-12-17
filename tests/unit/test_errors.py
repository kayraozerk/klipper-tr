"""The coded Turkish error catalogue shared by the CLI and the desktop."""

import errno
import json
import re
import sys
from pathlib import Path

import pytest

from klipper import errors, store
from klipper.asr import LanguageMismatchError, TranscriptionBusyError
from klipper.errors import CATALOG, KlipperError, describe, fields, message
from klipper.media import MediaError
from klipper.media._probe import InvalidMediaError, MediaFileNotFoundError
from klipper.media._tools import MediaToolError

SRC = Path(__file__).resolve().parents[2] / "src" / "klipper"
ENGLISH = re.compile(
    r"\b(the|first|must|run|changed|failed|missing|could|not|please|retry|"
    r"render a|approve|error)\b",
    re.IGNORECASE,
)
TURKISH = set("çğıöşüÇĞİÖŞÜ")


def _sample(code: str) -> str:
    return message(code, **{name: "örnek" for name in fields(code)})


@pytest.mark.parametrize("code", sorted(CATALOG))
def test_every_code_resolves_to_turkish(code: str) -> None:
    text = _sample(code)
    assert text.strip()
    assert TURKISH & set(text), f"{code}: {text}"
    # Commands such as `hf download` are allowed; English prose is not.
    prose = re.sub(r"`[^`]*`|\([^)]*--[^)]*\)", "", text)
    assert not ENGLISH.search(prose), f"{code}: {text}"


def test_every_raised_code_is_in_the_catalogue() -> None:
    """Codes used in the source (KlipperError, code=, class code) all exist."""
    found = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text("utf-8")
        found.update(re.findall(r'KlipperError\(\s*"([a-z_]+)"', text))
        found.update(re.findall(r'\bcode\s*=\s*"([a-z_]+)"', text))
        found.update(re.findall(r'errors\.message\(\s*"([a-z_]+)"', text))
        found.update(re.findall(r'(?<![\w.])message\(\s*"([a-z_]+)"', text))
    found.discard("unknown")
    assert found, "no codes found"
    assert found <= set(CATALOG), found - set(CATALOG)
    # Package 16's lock and "already running" messages are catalogued too.
    assert {"project_busy", "project_locked", "transcription_busy"} <= found
    assert "already_running" in found


def test_named_fields_and_safe_fallbacks() -> None:
    assert fields("question_limit") == {"low", "high"}
    assert message("question_limit", low=15, high=180).startswith(
        "Soru eklenince klip 15–180 sn"
    )
    assert message("no_such_code") == message("unknown")
    assert "{" not in message("candidate_unknown")


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (KlipperError("proof_missing"), "proof_missing"),
        (store.LockBusyError(Path("/tmp/p/.asr.lock")), "project_busy"),
        (
            BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"),
            "project_busy",
        ),
        (store.ProjectLockedError(Path("/tmp/p")), "project_locked"),
        (
            store.ProjectLockedError(Path("/tmp/p"), unfinished=True),
            "project_unfinished",
        ),
        (TranscriptionBusyError("x"), "transcription_busy"),
        (
            store.ProjectConflictError("Project changed on disk. Retry."),
            "project_conflict",
        ),
        (store.TranscriptLinkError("word range exceeds"), "transcript_link"),
        (MediaToolError("ffmpeg was not found."), "ffmpeg_missing"),
        (InvalidMediaError("Could not read video 'x'"), "invalid_video"),
        (MediaFileNotFoundError("Video file not found", path="/a.mp4"), "file_missing"),
        (MediaError("Could not cut"), "media_failed"),
        (PermissionError(13, "denied", "/x"), "permission_denied"),
        (FileNotFoundError(2, "missing", "/x"), "file_missing"),
        (OSError(errno.ENOSPC, "full"), "disk_full"),
        (ValueError("Başlangıç bitişten önce olmalı."), "invalid_input"),
        (RuntimeError("Something odd"), "unknown"),
    ],
)
def test_describe_classifies_without_reading_english(
    exc: BaseException, code: str
) -> None:
    described = describe(exc)
    assert described.code == code
    assert TURKISH & set(described.message), described.message
    event = json.loads(described.event())
    assert event["error"] == code and event["message"] == described.message


def test_specific_turkish_text_is_kept() -> None:
    text = "Bu ses izi Türkçe görünmüyor (algılanan: en, %90). Ses izleri: 0"
    assert describe(LanguageMismatchError(text)).message == text
    path = describe(MediaFileNotFoundError("x", path="/v/a.mp4")).message
    assert "/v/a.mp4" in path


def test_cli_prints_turkish_and_a_coded_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from klipper.cli import main
    from klipper.cli.failure import EVENTS

    project = tmp_path / "missing"
    monkeypatch.setattr(
        sys, "argv", ["klipper", "approve", str(project), "--revision", "1"]
    )
    assert main() == 1
    plain = capsys.readouterr().err.strip().splitlines()
    assert plain[0].startswith("klipper approve: ")
    assert not any(line.startswith("{") for line in plain)
    monkeypatch.setenv(EVENTS, "1")
    assert main() == 1
    event = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert event["error"] == "file_missing"
    assert event["message"] == errors.message("file_missing", **event["params"])
