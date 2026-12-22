<p align="center"><img src="docs/assets/logo.svg" alt="Klipper" width="360"></p>

<p align="center">Turn long Turkish recordings into captioned vertical clips on your own Mac, offline and free.</p>

[Türkçe](README.tr.md)

<p align="center">
<a href="https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml"><img src="https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
<img src="https://img.shields.io/github/v/release/kayraozerk/klipper-tr?include_prereleases" alt="Version">
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT"></a>
<img src="https://img.shields.io/badge/Python-3.11-blue" alt="Python 3.11">
<img src="https://img.shields.io/badge/target-Apple%20Silicon-black" alt="Apple Silicon">
</p>

<p align="center"><img src="docs/assets/hero.gif" alt="A captioned vertical clip made by Klipper from a synthetic demo recording" width="270"></p>

<sub>The demo above uses a synthetic test video and a text-to-speech voice, not a real recording.</sub>

> **Status.** v1.1.1. Klipper finds the main arguments of a Turkish recording
> and makes one clip per argument, with an optional local LLM ("Derin analiz").
> Selection quality is measured on a seven-recording evaluation set and is still
> below target; watch every clip. See the [release notes](docs/release-notes/v1.1.1.md).

## Why Klipper?

- **Offline and free.** After a one-time model download, transcription, clip selection and rendering all run on your computer. No account, no upload.
- **Careful with Turkish.** Whisper large-v3-turbo with a vocabulary of names you maintain, a spoken-language check, audio-track selection, and selection rules that read Turkish sentence structure.
- **Framing you choose.** Fit the whole picture, or use a fixed 9:16 crop with protected regions (logo, guest) and a lower-third-aware caption position; loudness is normalized in two passes (-14 LUFS is the default target of the bundled templates).
- **You stay in control.** Every candidate shows why it was picked and what to double-check (negations, advice, names). Correct times and captions, watch a proof, approve it, then export. Every CLI command is also available in the desktop app.

## Quick start

On macOS with Apple Silicon, [Homebrew](https://brew.sh) installed:

```sh
brew install ffmpeg-full uv git && export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"
git clone https://github.com/kayraozerk/klipper-tr.git && cd klipper-tr
uv sync --group gui --group asr --group deep
uv run hf download mlx-community/whisper-large-v3-turbo   # once, ~1.5 GB, needs internet
uv run klipper doctor --download-models                   # optional, ~5 GB: deep analysis
uv run klipper gui                                        # desktop app (Turkish)
```

**Deep analysis** (on by default) uses local Qwen3 models (Apache-2.0) to find
the main arguments; without them Klipper says so and uses fast rule-based
selection. `--fast` skips it.

Prefer the terminal? Run `uv run klipper auto ~/Desktop/video.mp4` instead of
the last command. Clips land in `çıktılar/<video name>/` as `c1.mp4`,
`c1.srt` and `c1.json`.

**Offline preparation.** Only `brew install`, `git clone`, `uv sync` and the
model download need internet. Afterwards run with `uv run --offline` and
Klipper works with the network off. `uv run klipper doctor` checks FFmpeg
(with libass and loudnorm), Python, Apple Silicon and free disk; `uv run klipper doctor --json-progress` also reports the model, the font and offline mode.
The `ffmpeg-full` formula includes libass, which captions need; add its `bin` directory to your shell profile's `PATH` to keep it.

Full guide (in Turkish): [docs/kullanim.md](docs/kullanim.md).

## Screenshots

| Start | Candidates |
| --- | --- |
| ![Start screen](docs/assets/screen-home.png) | ![Candidate review](docs/assets/screen-candidates.png) |
| **Edit (time, captions)** | **Framing (crop and protected regions)** |
| ![Edit screen](docs/assets/screen-edit.png) | ![Framing tab](docs/assets/screen-framing.png) |
| **Tools (every CLI command as a form)** | |
| ![Tools screen](docs/assets/screen-tools.png) | |

**Before and after:** a source frame (left) and the captioned 9:16 clip (right), from the synthetic demo.

![Before and after](docs/assets/before-after.png)

## How it works

```mermaid
flowchart LR
    A[Video file<br/>with an audio stream] --> B[Pick audio track<br/>and language check]
    B --> C[Offline transcription<br/>Whisper on MLX]
    C --> D[One clip per main argument<br/>15-90 s, up to 180 s, with reasons]
    D --> E[Edit<br/>times, captions, names]
    E --> F[Proof<br/>watch the full clip]
    F --> G[Approve]
    G --> H[Export<br/>MP4 + SRT + JSON receipt]
```

`klipper auto` runs the whole line and approves clips automatically; the desktop
app and CLI also let you do each step yourself.

## Caption templates

Brand templates are small YAML files in `sablonlar/`:

```yaml
ad: reels
font: {aile: Inter, kalinlik: 700, boyut: 68, dizin: fonts/}
renk: {metin: "#FFFFFF", kontur: "#000000", vurgu: "#FFE45E", kutu: null, dolgu: "#000000"}
altyazi: {y_konum: 0.72, max_satir: 2, buyuk_harf: true, max_kr_sn: 17, kontur_px: 7, grup_kelime: 3}
ust_bant: {metin: "{konuk_adi} · {program}", y: 0.12, goster: false}
logo: null
ses: {lufs: -14}
```

## Measured on an M2

Apple M2 MacBook Air, 16 GB, synthetic Turkish recordings (147 s interview, 149 s monologue):

| What | Result |
| --- | --- |
| Transcription only, large-v3-turbo | 19.5 s, 1.9 GB peak |
| Transcription only, small | 11.8 s, 1.0 GB peak (number and word errors) |
| `klipper auto`, first run (3 clips) | 67-70 s |
| `klipper auto`, same recording again | 2 s |
| `klipper auto`, 149 s monologue | 47 s, 1.86 GB peak |
| Output loudness on synthetic TTS speech | -14.2 to -14.4 LUFS |

These numbers were timed by hand on synthetic recordings (not with `klipper bench`); they will be re-measured on a real
broadcast. Details and method: [docs/benchmarks.md](docs/benchmarks.md).

## Ethics and permission

**Klipper does not publish anything.** It only writes files on your computer.
Use recordings you own or have permission to edit, and keep the permission to use
a recording separate from permission to show it in demos (the app asks for both).
`auto` approves clips for you, so watch every clip, and check names, numbers and
negations before sharing. The sample media in this repository is synthetic.

## Roadmap

| Release | Scope | Status |
| --- | --- | --- |
| v0.1.0 | Package, CLI, project files, media checks, `klipper cut` | Released |
| v0.2.0 | Offline Turkish transcription, proof, approve and export | Released |
| v0.3.0 | Clip suggestions, `klipper auto`, pilot measurements | Released |
| v0.4.0 | Desktop app and audio safeguards | Released |
| v0.5.0 | Desktop editing (Düzelt view, `klipper edit`) | Released |
| v0.6.0 | Fixed 9:16 crop, protected regions, lower band, two-pass loudness, user templates | Released |
| v1.0.0 | Stable release, README showcase, benchmarks | Released |
| v1.1.0 | Argument-based clips, automatic count, Derin analiz, Turkish UI, reliability | Released |
| v1.1.1 | True-peak normalization fix, Turkish doctor output, candidate review and desktop form fixes | Released |

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md). Run `uv sync --locked --all-groups`,
then `uv run ruff check`, `uv run ruff format --check` and `uv run pytest`.
Security reports: [SECURITY.md](SECURITY.md). Conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
To regenerate the demo GIF and screenshots from synthetic media, see
[scripts/make_demo.sh](scripts/make_demo.sh) and
[scripts/make_screenshots.py](scripts/make_screenshots.py). To verify the
README commands in a clean clone, run [scripts/check_readme.sh](scripts/check_readme.sh).

## License

[MIT](LICENSE) · [Changelog](CHANGELOG.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Security](SECURITY.md)

## Acknowledgements

[OpenAI Whisper](https://github.com/openai/whisper) and
[MLX Whisper](https://github.com/ml-explore/mlx-examples) for transcription,
[FFmpeg](https://ffmpeg.org) for media, [Qt for Python](https://doc.qt.io/qtforpython-6/)
for the desktop app, [Inter](https://rsms.me/inter/) for captions, and
[uv](https://docs.astral.sh/uv/) for installation.

## More

Other commands (manual flow, project layout, audio tracks, transcription details) are documented in the [usage guide](docs/kullanim.md) and by `uv run klipper --help`.
