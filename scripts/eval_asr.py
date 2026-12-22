"""Compare local Turkish reference and ASR text files without logging speech."""

import argparse
import json
import unicodedata
from pathlib import Path


def words(text: str) -> list[str]:
    text = (
        unicodedata.normalize("NFC", text).translate(str.maketrans("Iİ", "ıi")).lower()
    )
    return "".join(
        " " if unicodedata.category(c).startswith("P") else c for c in text
    ).split()


def score(reference: str, hypothesis: str) -> dict[str, int | float]:
    """Compute word-level Levenshtein distance with two rows of memory."""
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        raise ValueError("Reference contains no words")
    previous = list(range(len(hyp) + 1))
    for i, expected in enumerate(ref, 1):
        current = [i]
        for j, actual in enumerate(hyp, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[-1] + 1,
                    previous[j - 1] + (expected != actual),
                )
            )
        previous = current
    edits = previous[-1]
    return {"reference_words": len(ref), "edits": edits, "wer": edits / len(ref)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("hypothesis", type=Path)
    args = parser.parse_args()
    try:
        result = score(
            args.reference.read_text(encoding="utf-8-sig"),
            args.hypothesis.read_text(encoding="utf-8-sig"),
        )
    except OSError:
        parser.error("Cannot read an input file")
    except UnicodeError:
        parser.error("Inputs must be UTF-8")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
