#!/usr/bin/env bash
# Verify the README quick start in a clean clone of HEAD with a fresh virtual
# environment. Uncommitted and untracked files are NOT included, so commit first.
# Set CHECK_README_WORKTREE=1 to check the working tree instead (pre-commit use).
# The model download needs internet and runs only with CHECK_README_MODEL=1;
# `klipper auto` runs end to end only when CHECK_README_VIDEO=/path/to/video is set.
# Usage: scripts/check_readme.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
src="$tmp/klipper-tr"
done_steps=()
skipped=()

if [ "${CHECK_README_WORKTREE:-0}" = "1" ]; then
  echo "== copy of the working tree (tracked and new files) =="
  mkdir -p "$src"
  (cd "$root" && git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf -) | tar -xf - -C "$src"
else
  echo "== git clone of HEAD =="
  git clone --quiet "$root" "$src"
fi
cd "$src"

echo "== uv sync --group gui --group asr --group deep =="
export UV_PROJECT_ENVIRONMENT="$tmp/venv"
uv sync --group gui --group asr --group deep
done_steps+=("uv sync")
run() { uv run --no-sync "$@"; }

echo "== klipper --version =="
run klipper --version
done_steps+=("klipper --version")

echo "== klipper doctor =="
run klipper doctor
done_steps+=("klipper doctor")

if [ "${CHECK_README_MODEL:-0}" = "1" ]; then
  echo "== model download =="
  run hf download mlx-community/whisper-large-v3-turbo
  done_steps+=("model download")
else
  skipped+=("model download (CHECK_README_MODEL=1)")
fi

echo "== klipper gui import (offscreen) =="
QT_QPA_PLATFORM=offscreen run python - <<'PY'
from PySide6.QtWidgets import QApplication
from klipper.desktop.window import Window
app = QApplication([])
Window(check=False).grab()
print("gui OK")
PY
done_steps+=("gui offscreen grab")

echo "== klipper auto --help =="
run klipper auto --help > /dev/null
done_steps+=("auto --help")

if [ -n "${CHECK_README_VIDEO:-}" ]; then
  echo "== klipper auto on ${CHECK_README_VIDEO} =="
  run klipper auto "$CHECK_README_VIDEO" --out "$tmp/out" --max 1
  if ! find "$tmp/out" -name 'c1.mp4' -size +0 | grep -q .; then
    echo "FAIL: klipper auto produced no clip" >&2
    exit 1
  fi
  done_steps+=("klipper auto end to end")
else
  skipped+=("klipper auto end to end (CHECK_README_VIDEO=...)")
fi

echo "== relative links in README files and docs =="
python3 - "$src" <<'PY'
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
done_steps+=("relative links")

echo "== passed: $(IFS=,; echo "${done_steps[*]}")"
[ ${#skipped[@]} -eq 0 ] || echo "== not run: $(IFS=,; echo "${skipped[*]}")"
