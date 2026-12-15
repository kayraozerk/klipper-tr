# Klipper

[Türkçe](README.tr.md)

[![CI](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg)](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml)
![Version](https://img.shields.io/github/v/release/kayraozerk/klipper-tr?include_prereleases)
![Python](https://img.shields.io/badge/Python-3.11-blue)
![Target](https://img.shields.io/badge/target-Apple%20Silicon-black)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Klipper aims to turn long Turkish broadcasts into captioned vertical clips on your own computer.

**WIP** — The CLI reports its version, and `klipper doctor` checks the local media environment.
Video editing and export are still in development.

## Why Klipper?

The goal is a free, offline workflow for Turkish speech. Editors will be able to
correct names, adjust clip boundaries and review captions before approving an export.
Klipper does not publish clips. Use recordings you own or have permission to edit.

## Status and roadmap

| Stage | Status |
| --- | --- |
| Python package, CLI entry point and tests | Available |
| Media checks | Available |
| Local project files | Planned |
| Turkish transcription and clip suggestions | Planned |
| Desktop review, captions and vertical export | Planned |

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

For optional GUI and Apple Silicon speech dependencies, see [Contributing](CONTRIBUTING.md).

## License

[MIT](LICENSE) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)
