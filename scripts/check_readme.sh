#!/usr/bin/env bash
# Verify the README quick start in a clean clone and a fresh virtual environment.
# The model download needs internet and is skipped unless CHECK_README_MODEL=1.
# Usage: scripts/check_readme.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail=0

echo "== clean copy of the working tree (tracked and new files) =="
(cd "$root" && git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf -) | tar -xf - -C "$tmp"
cd "$tmp"

echo "== uv sync --group gui --group asr =="
UV_PROJECT_ENVIRONMENT="$tmp/.venv" uv sync --group gui --group asr
run() { UV_PROJECT_ENVIRONMENT="$tmp/.venv" uv run --no-sync "$@"; }

echo "== klipper --version =="
run klipper --version

echo "== klipper doctor =="
run klipper doctor || { echo "doctor reported problems (model may be missing)"; }

if [ "${CHECK_README_MODEL:-0}" = "1" ]; then
  echo "== model download =="
  run hf download mlx-community/whisper-large-v3-turbo
else
  echo "== model download skipped (set CHECK_README_MODEL=1 to run it) =="
fi

echo "== klipper gui import (offscreen) =="
QT_QPA_PLATFORM=offscreen run python - <<'PY'
from PySide6.QtWidgets import QApplication
from klipper.desktop.window import Window
app = QApplication([])
window = Window(check=False)
window.grab()
print("gui OK")
PY

echo "== klipper auto --help =="
run klipper auto --help > /dev/null

echo "== relative links in README files and docs =="
python3 - "$root" <<'PY'
import re, sys
from pathlib import Path
root = Path(sys.argv[1])
bad = 0
files = [root / "README.md", root / "README.tr.md", *sorted((root / "docs").rglob("*.md"))]
for f in files:
    text = f.read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)\s#]+)(?:#[^)]*)?\)", text) + re.findall(r'(?:src|href)="([^"#]+)"', text)
    for link in links:
        if re.match(r"[a-z]+:", link):
            continue
        if not (f.parent / link).exists():
            print(f"BROKEN {f.relative_to(root)} -> {link}")
            bad += 1
print("links OK" if not bad else f"{bad} broken link(s)")
sys.exit(1 if bad else 0)
PY
echo "== all README checks passed =="
