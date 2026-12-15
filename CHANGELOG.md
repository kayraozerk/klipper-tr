# Changelog

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- Align ASR audio windows with the source clock when the audio stream starts late.

### Changed

- Allow complete-sentence excerpts from long answers, cap context penalties at four points, and refine Turkish warning matches.

### Added

- Render quick and full captioned proofs, approve the current revision, and export verified MP4 copies with clip-relative SRT subtitles and JSON receipts.

- Merge user and project name dictionaries and archive the previous revision on forced retranscription.

- Python 3.11 package and `klipper` command with version reporting and a placeholder `doctor` command.
- Locked uv environment with optional GUI and speech recognition dependencies.
- CLI tests, Ruff checks, macOS and Ubuntu CI, and contribution templates.
- Project and transcript models with source-range and reference validation, plus a published v1 project JSON Schema.
- Atomic project storage with a single-writer lock, immutable transcripts, and approval invalidation on content changes.
- Local video probing with FFmpeg metadata, frame timing, and missing or silent audio diagnostics.
- Synthetic FFmpeg integration fixtures and FFmpeg installation in macOS and Ubuntu CI.
- `klipper cut` renders a source time range as a centered 1080×1920 H.264/AAC MP4, correcting rotation and pixel aspect ratio.
- Cut outputs are verified and published atomically with numbered filenames when the requested path already exists.
- `klipper cut --audio-track` selects a zero-based audio track. Render recipes support video track selection, custom filters, preview sizes, presets, CRF, and stable SHA-256 keys.

### Fixed

- Cuts now reserve output names exclusively on volumes without hard links and set file permissions to 0644 before publication.
- Offline Turkish MLX Whisper transcription with a project name dictionary, resumable five-minute cores and JSON CLI progress.

### Changed

- `probe()` reads metadata even for video-only files and estimates VFR from stream rates. Use `check_audio()` for explicit audio validation.
- FFmpeg capability detection supports both FFmpeg 7 and 8 filter tables. Synthetic videos now have a contrasting lower band.
- `klipper doctor` now reports versions, encoding and filter support, platform compatibility, and available disk space. Critical failures exit with status 1.
- Deterministic ranking of up to three 30–60 second clips, with Turkish scoring explanations, context warnings, and reasons for empty results.
- Turkish Reels captions with per-word highlighting, a plain news preset, pixel-based wrapping, and timing and reading-speed warnings.
- Clip-relative ASS and SRT export, validated YAML templates, and bundled Inter Bold.

### Fixed

- Keep Turkish percentages and inflected amounts together, wrap oversized text at 48 px, and skip punctuation when highlighting speech.
- Support numeric Inter weights, bundle ExtraBold, expose the renderer font directory, and resolve the font license link in wheels.

[Unreleased]: https://github.com/kayraozerk/klipper-tr/compare/51acd59...main
