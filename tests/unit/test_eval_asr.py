"""Synthetic ASR examples only."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "eval_asr.py"


def evaluate(
    folder: Path, reference: str, hypothesis: str
) -> subprocess.CompletedProcess[str]:
    ref, hyp = folder / "ref.txt", folder / "hyp.txt"
    ref.write_text(reference, encoding="utf-8-sig")
    hyp.write_text(hypothesis, encoding="utf-8")
    return subprocess.run(
        [sys.executable, SCRIPT, ref, hyp], capture_output=True, text=True
    )


@pytest.mark.parametrize(
    "reference,hypothesis,count,edits",
    [
        ("IŞIK, İZMİR!", "ışık izmir", 2, 0),
        ("I\u0307stanbul’da", "istanbul da", 2, 0),
        ("kır", "kir", 1, 1),
        ("bir iki üç", "bir dört üç", 3, 1),
        ("bir iki üç", "", 3, 3),
        ("bir", "bir iki üç", 1, 2),
        ("bir iki üç", "iki üç dört", 3, 2),
    ],
)
def test_score(tmp_path, reference, hypothesis, count, edits):
    result = evaluate(tmp_path, reference, hypothesis)
    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "reference_words": count,
        "edits": edits,
        "wer": edits / count,
    }
    assert not result.stderr


def test_empty_reference(tmp_path):
    result = evaluate(tmp_path, "…", "gizli metin")
    assert result.returncode == 2
    assert "Reference contains no words" in result.stderr
    assert "gizli" not in result.stderr
    assert not result.stdout
