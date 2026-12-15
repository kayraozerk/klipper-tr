# Changelog

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-16

### Added

- `klipper transcribe`: offline Turkish transcription with MLX Whisper (large-v3-turbo by default), a project name dictionary merged with a user dictionary, resumable five-minute cores and JSON progress output.
- Forced retranscription archives the previous project revision and transcript.
- `klipper proof` renders quick (540×960) and full (1080×1920) captioned proofs.
- `klipper approve` approves the latest full proof revision.
- `klipper export` writes a verified MP4 normalized to −14 LUFS, a clip-relative SRT reset to zero and a JSON receipt.
- Initialize, suggest, review and reopen local clip sessions, with source-relative context previews and CSV pilot measurements.
- Run offline transcription, selection, full proofs and verified exports with `klipper auto`, and measure recognition and selection with `klipper bench`.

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

- Candidate ranking allows complete-sentence excerpts from long answers, caps context penalties at four points and refines Turkish warning matches.

### Fixed

- ASR audio windows stay aligned with the source clock when the audio stream starts late.

## [0.1.0] - 2026-12-15

### Added

- Python 3.11 package and `klipper` command with version reporting.
- Locked uv environment with optional GUI and speech recognition dependency groups.
- CLI tests, Ruff checks, macOS and Ubuntu CI with FFmpeg, and contribution templates.
- Project and transcript models with source-range and reference validation, and a published v1 project JSON Schema.
- Atomic project storage with a single-writer lock, immutable transcripts and approval invalidation on content changes.
- Local video probing (FFmpeg metadata, frame timing, missing or silent audio diagnostics) and synthetic FFmpeg test fixtures.
- `klipper doctor` reports versions, encoding and filter support, platform compatibility and free disk space; critical failures exit with status 1.
- `klipper cut` renders a source time range as a centered 1080×1920 H.264/AAC MP4, correcting rotation and pixel aspect ratio. `--audio-track` selects a zero-based audio track.
- Render recipes with video track selection, custom filters, preview sizes, presets, CRF and stable SHA-256 keys.
- Library: deterministic ranking of up to three 30–60 second clip candidates with Turkish scoring explanations, context warnings and reasons for empty results.
- Library: Turkish Reels captions with per-word highlighting, a plain news preset, pixel-based wrapping, timing and reading-speed warnings, clip-relative ASS and SRT export, validated YAML templates and bundled Inter fonts.

### Fixed

- Cuts reserve output names exclusively on volumes without hard links and set file permissions to 0644 before publication.
- FFmpeg capability detection supports both FFmpeg 7 and 8 filter tables.
- Captions keep Turkish percentages and inflected amounts together, wrap oversized text at 48 px and skip punctuation when highlighting speech.

[Unreleased]: https://github.com/kayraozerk/klipper-tr/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/kayraozerk/klipper-tr/releases/tag/v0.1.0
