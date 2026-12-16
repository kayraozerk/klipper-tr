# Klipper

[Türkçe](README.tr.md)

[![CI](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg)](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/kayraozerk/klipper-tr?include_prereleases)
![Python](https://img.shields.io/badge/Python-3.11-blue)
![Target](https://img.shields.io/badge/target-Apple%20Silicon-black)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Klipper aims to turn long Turkish broadcasts into captioned vertical clips on your own computer.

**v0.6.0** — a Turkish desktop app (`klipper gui`) and the `klipper auto` command turn a Turkish recording into captioned vertical clips
on Apple Silicon, fully offline after a one-time model download. Watch every
clip before sharing it, because `auto` approves clips automatically.

## Quick start

On macOS with Apple Silicon and [Homebrew](https://brew.sh):

```sh
brew install ffmpeg uv git
git clone https://github.com/kayraozerk/klipper-tr.git && cd klipper-tr
uv sync --group asr
uv run hf download mlx-community/whisper-large-v3-turbo   # once, ~1.5 GB, needs internet
uv run klipper auto ~/Desktop/video.mp4
```

Klipper prefers Turkish audio and checks the spoken language. Use `--audio-track N` with `auto` or `init` to select a track, counting from zero.

Klipper puts each recording's clips and sidecars in `çıktılar/<video name>/`
in the checkout, using `c1.mp4`, `c1.srt`, `c1.json` and so on. The folder
keeps the source filename's Turkish letters and spaces and drops the extension
and unsafe characters. Project files, transcripts, caches and proofs live
under `.klipper/` inside the video's folder.
The same recording and audio track resume the existing project. A different track gets its own folder. Use `--fresh` to start a
new one in `<video name> (2)/`. The root can be set with `--out` or
`KLIPPER_OUTPUT_DIR`. Without a checkout, it defaults to `~/Movies/Klipper`.

A step-by-step guide in Turkish is in [docs/kullanim.md](docs/kullanim.md).

For the desktop app, run `uv sync --group gui` and then `uv run klipper gui` after downloading the model.
The desktop quick workflow saves clips in `çıktılar/<recording>/`.

## Why Klipper?

The goal is a free, offline workflow for Turkish speech. You can add names for
transcription, review captions in a proof and approve it before exporting.
Klipper does not publish clips. Use recordings you own or have permission to edit.

## Status and roadmap

| Release | Scope | Status |
| --- | --- | --- |
| v0.1.0 | Package, CLI, project files, media checks, `klipper cut` | Released |
| v0.2.0 | Offline Turkish transcription, proof, approve and export (fit layout) | Released |
| v0.3.0 | Clip suggestions in the CLI, `klipper auto`, pilot measurements | Released |
| v0.4.0 | Desktop app + audio safeguards | Released |
| v0.5.0 | Desktop editing (Düzelt view, `klipper edit`) | Released |
| v0.6.0 | Fixed 9:16 crop, protected regions, two-pass loudnorm, user templates | Released |
| v1.0 | Stable release | Planned |

## Install from source

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git.
The first sync needs internet access to fetch dependencies and Python 3.11 if needed.
Install FFmpeg with libass support before running `doctor`. On macOS, run
`brew install ffmpeg-full` and add `$(brew --prefix ffmpeg-full)/bin` to `PATH`.
On Ubuntu, install the `ffmpeg` package with apt.

```sh
git clone https://github.com/kayraozerk/klipper-tr.git
cd klipper-tr
uv sync --locked
uv run --offline klipper --version
uv run --offline klipper doctor
```

For the optional GUI dependencies, see [Contributing](CONTRIBUTING.md). Speech
recognition is covered below.

## Transcribe a project

On Apple Silicon, install the ASR group and prepare the model once while online.

```sh
uv sync --group asr
uv run --no-sync hf download mlx-community/whisper-large-v3-turbo
```

Use a project directory containing `project.json` with a selected audio stream
and section. Relative media paths resolve from that directory. Optionally add
a UTF-8 `names.txt` alongside it, one proper name per line, to prompt Whisper.
Klipper combines user names with project names and removes duplicates. The
user file is `~/Library/Application Support/Klipper/names.txt` on macOS and
`$XDG_CONFIG_HOME/klipper/names.txt` elsewhere (default `~/.config/klipper/names.txt`).
Set `KLIPPER_HOME` to override the directory containing the user file.

```sh
uv run --offline --no-sync klipper transcribe /path/to/project --json-progress
```

Progress lines report `completed`, `total` and `cached`. Press Ctrl-C and rerun
to reuse finished five-minute cores under `cache/`. The model manifest records
the local revision and file hashes. After changing names, run
`klipper transcribe --force /path/to/project`. When recognition succeeds,
Klipper archives the previous project and transcript under
`history/revision-<number>/` and links the new transcript. Annotations,
candidates and edits stay in the archive because sentence IDs may change.
Export receipts remain in the active project as well.

Run the optional synthetic MLX smoke test with
`uv run --offline --no-sync pytest -m m2` after model setup.

## Review and export an edit

Use a transcribed project with a selected candidate and a fit edit. Set
`edit.style_id` to `reels` (word emphasis) or `sade`. An empty `edit.cues`
list generates captions from the transcript. Explicit cues use source times
and preserve the edited text and line breaks.

```sh
uv run klipper proof /path/to/project --quick
uv run klipper proof /path/to/project
# Watch the full MP4 at the returned path. Replace 3 with its reported revision.
uv run klipper approve /path/to/project --revision 3
uv run klipper export /path/to/project
```

Only the latest full 1080×1920 proof can be approved. A new full proof clears
approval, while a 540×960 preview leaves it intact. Export checks the proof
and copy against the recorded SHA-256. It writes an MP4, clip-relative SRT
and JSON receipt in the recording's folder next to `.klipper/`. Use
`--output-dir PATH` to write the three files directly to another folder. If any name
is taken, the entire set gets the same numeric suffix, starting at `_2`.

Set `KLIPPER_INTERVIEW` to the local 147-second Turkish interview to run
`uv run --no-sync pytest -m m2 tests/integration/test_proof.py` offline.

## License

[MIT](LICENSE) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)
