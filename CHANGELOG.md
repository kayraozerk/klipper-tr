# Changelog

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- The desktop cancellation PID reuse race documented in 1.1.0 is fixed. Cancellation signals the entire job group even if the CLI exits early and reserves the leader's PID until the final signal.

## [1.1.1] - 2026-12-22

### Fixed

- Two-pass loudness normalization compensates for true-peak overshoot after resampling to 48 kHz.
- macOS CI uses FFmpeg 7 with libass to avoid a hang in FFmpeg 9.1 when encoding the synthetic mono track as 192 kb/s AAC. Homebrew downloads are cached. Pytest now dumps thread stacks after 120 seconds per test and reports the 30 slowest durations.
- Desktop and CLI share the same candidate strength labels. Saved v1.0 scores display an em dash, with an old-scale tooltip in the desktop.
- The human-readable `klipper doctor` table uses Turkish headings, labels and statuses. JSON check identifiers retain their original values.
- Desktop forms bind single-value options to their values so paths and text starting with a dash can be passed to the CLI.
- Candidate rows scroll vertically by pixel. The usage guide identifies the Klipper checkout as the default output location when running from source.
- Turkish name warnings skip common sentence openers and drop a sentence-initial pronoun. Mid-sentence, “Ben” is kept as part of a name unless a known place or institution follows. A name such as “Ben Stiller” at the start of a sentence warns as “Stiller”.
- Candidate review handles malformed selector metadata, identifies legacy scores with missing metadata, and keeps tooltip precision consistent with strength thresholds.
- Doctor check details and remedies are localized into Turkish while preserving JSON check identifiers.
- Desktop caption replacement accepts dash-prefixed text in either field, and single-value forms show a validation message for a bare double dash.

## [1.1.0] - 2026-12-17

### Known limitations

- Deep analysis does not yet meet the v1.1 quality targets on the evaluation set (Dengeli, confirmed arguments: precision 0.62, weighted coverage 0.46, truncated 0.22; targets 0.75 / 0.70 / 0.10). It is clearly more precise than the rule path outside the development recording, but the single global pass lists only 6–10 arguments per talk. It adds about 3 minutes for a 21-minute talk on an M2 (16 GB) with a 5.8 GB peak.
- Cancelling a desktop job signals the recorded members of the job's own session after checking their start time; on macOS there is no process handle API, so a PID reused in the microseconds between that check and the signal cannot be ruled out entirely.

### Added

- **Deep analysis** (Derin analiz, on by default): a local Qwen3 language model (8B 4-bit on 16 GB Macs, 4B Instruct 4-bit on 8–15 GB) lists the talk's main arguments and stories in one global pass; Qwen3-Embedding 0.6B finds topic boundaries, centrality and restatements; the rule engine cuts each clip around the argument's key sentence. Confidence is a composite of rule, embedding and model-acceptance signals (the model's own score is not used), with thresholds calibrated per selector path. The same `--max`, `--sensitivity`, 15–180 s and one-argument-one-clip rules apply on both paths.
- `--deep` (default) / `--fast` (or `--no-deep`) on `auto`, `suggest` and `bench`. When the models are missing, cannot load or be read, run out of memory, return unusable output (including a list whose ranges are all invalid; an explicit empty list still means no clips) or fail in any unexpected way, selection falls back to the rule path and says so: "Derin analiz kullanılamadı: <neden>; hızlı seçim kullanıldı." (JSON event `code: deep_fallback`, with `selector`, `engines` and `fallback_reason`). With only the embedding model present, the rule path also drops restatements by embedding similarity.
- Pluggable `Selector` protocol in `klipper.selection` (`RuleSelector`, `deep.DeepSelector`) sharing candidates, details (title, summary, kind, confidence, path) and limits; `selection.json` records the selector path, engines, fallback reason, the talk's main idea and the model's suggested title and summary per candidate. The default title stays the speaker's own key sentence.
- Model outputs (LLM answer and sentence embeddings) are cached in `.klipper/cache/deep/` by transcript content, model snapshot hash and prompt version: changing `--max` or `--sensitivity` re-runs no model; correcting the transcript does.
- `klipper doctor` shows deep-analysis readiness and the pinned models (revision, size, license); `klipper doctor --download-models` downloads the pinned snapshots once (online, interruptible, resumable). Analysis itself always loads verified local snapshots with the Hub offline. Model file hashes are cached in `~/.cache/klipper/model-hashes.json` and recomputed when a file changes.
- Optional `deep` dependency group (`mlx-lm`, Apple Silicon only; never imported on Linux CI). Deep analysis runs after Whisper has been released from memory, with the embedding and language models loaded one after the other.
- Desktop: the "Derin analiz" switch in Ayarlar and the Hazırla panel is now visible and wired (`--fast` when off; also for "Adayları bul"); a fallback reason stays in the status line after the run. Fallback reasons are coded in the Turkish error catalogue (`deep_*`), and JSON events carry `reason_code`.
- `scripts/selection_clips.py` runs both selectors on the local evaluation set and writes clip files for `scripts/eval_selection.py`, with model time and peak memory.
- Desktop v1.1 interface (package 15): tabs are **Ana Menü · Adaylar · Düzenle · Klipler**; project tabs are hidden until a project is open. The CLI forms moved from the tab bar to **⋯ › Gelişmiş komutlar** (⌘⇧G) with a "copy terminal command" button; CLI names and flags appear only there. New **⚙ Ayarlar** (⌘,) for the output folder, the default clip limit (Otomatik by default), the default sensitivity and the permission default.
- Ana Menü "Hazırla" panel after choosing a video: **En fazla [Otomatik | N] klip** with "fewer when fewer ideas are found", sensitivity (Seçici/Dengeli/Cömert, shown when the CLI offers `--sensitivity`), the range for both flows, permissions, and a visible, changeable output folder with "Finder'da göster". The panel's call parses to the same arguments as the Gelişmiş form and the terminal (parity tests). A `render_budget` event opens a confirmation and re-runs with `--yes`. The deep-analysis switch is hidden until package 17 adds the CLI option.
- Staged progress with a remaining-time estimate (phase · count · "~3 dk kaldı") and a phase checklist during automatic runs; the log is folded under "Ayrıntılar ▸" and opens on failure. The environment line became a "Sistem hazır ✓ / Sistemde N sorun var ›" badge.
- Candidate rows show "Ana fikir" (the selection cache title when present, else the first sentence) and a plain-language "Neden bu aday?" panel (strength dots, reasons without score lines, warnings).
- Coded Turkish error catalogue (`klipper.errors`): every user-facing error carries a stable code, the CLI prints the catalogue text, and with `KLIPPER_ERROR_EVENTS=1` (set by the desktop) the last stderr line is `{"error": code, "message", "params", "detail"}`. The desktop decides on codes (stale project, render budget…) instead of matching English substrings. Package 16's lock and "already running" messages are part of the catalogue.
- Opt-in render acceptance test (`pytest -m render`): a dense-speech 180 s clip exports 1080×1920 MP4 + SRT with at most two caption lines and renders within 3.5× the 60 s time (M2 Air: 21.7 s vs 8.1 s).
- `klipper auto --section START-END`, the same range option as `init`; `auto` JSON progress events carry a `stage` (`project`, `transcribe`, `suggest`, `render`).
- Desktop single instance: a second `klipper gui` launch opens no new window; it restores and raises the first one (advisory lock per user and settings directory plus a local socket). If the first instance cannot be reached, the launch retries the lock and then opens its own window.
- Clip count is decided per recording: by default (**Otomatik**) every main argument above the threshold becomes a clip; `--max N` on `auto`, `suggest` and `bench` is a hard upper limit only (fewer clips when fewer arguments are found, 0 with a Turkish reason when none). `--max` accepts whole numbers from 1 to 999 in the CLI and desktop.
- `--sensitivity selective|balanced|generous` (Seçici / Dengeli / Cömert, default balanced) on `auto`, `suggest` and `bench`. Desktop tool forms pick up both options from the CLI; the main menu no longer passes a fixed count.
- Argument metadata (title from the speaker's own key sentence, key sentence, confidence, kind, selector path, the reason for a long clip) and below-threshold or over-limit candidates are stored in a versioned `.klipper/cache/selection.json`; `project.json` keeps the v1 shape, so Klipper 1.0 still opens it.
- Render budget: when the estimated render time of the remaining clips exceeds 10 minutes, `auto` asks in a terminal and needs `--yes` when unattended (JSON event `code: render_budget`). The `auto` summary and JSON progress report planned, reused, new and failed clips.
- A hand-corrected edit is parked in `.klipper/cache/edits/` when another candidate takes the single edit slot and comes back when that candidate is opened again.
- `eval/`: gold list schema, example manifest and README for the selection evaluation set. The data (transcripts and gold lists of seven Turkish recordings) is kept outside the repository.
- `scripts/eval_selection.py` scores any clip selector against the gold lists in `--data`/`KLIPPER_EVAL_DATA` (precision, importance-weighted coverage, truncated and repeated clip rates, clips on argument-free records), for all arguments and for the two-reader confirmed subset, and measures the v1.0 selector as the baseline.

### Changed

- New rule-based argument selector: lexical-cohesion segmentation with spoken transitions, thesis and conclusion cues, anecdotes counted as arguments, rhetorical questions treated as section openers (not interview exchanges), no reward for numbers, repeated claims kept once, and a composite 0–1 confidence calibrated for the rule path. Candidate IDs follow the range and transcript content, not order or title.
- Clip length is 15–90 s by preference and at most 180 s; a clip longer than 90 s is chosen only when the argument's setup and conclusion need it and says why ("Uzun (…)"). Editing, review, proof and export enforce the 180 s ceiling.
- **Breaking for scripts:** `klipper auto` now defaults to `--no-use-permission`, like the desktop app. Add `--use-permission` to existing scripts that relied on the old default.
- Resuming `auto` matches exports by candidate ID and the current edit's render key (range, captions, framing). Stale exports count toward the render budget. Active and parked edits stay available for review by ID at every limit.
- Interface copy rewritten from one catalogue (`desktop/strings.py`) after the A report's glossary: video (not kayıt), konuşma metni (not döküm), taslak / tam kalite (not prova), Tamamını göster / Kırp (9:16), düzenleme no. (revision shown only as a tooltip), Ele/Elendi, sentence case and no shortcut in button text. The intro no longer says "en fazla üç".
- CLI errors that leaked English (proof, approval, recipe, candidate, model, media, store) are now Turkish catalogue texts; argparse value errors are Turkish. Tests check codes instead of English wording.

### Fixed

- Only one transcription job runs per project. A concurrent `transcribe`/`auto` on the same project exits with a Turkish "already running" message or waits for the active job. A waiting `--force` reuses a successful new publication with matching inputs and runs recognition itself if the active job fails or is cancelled.
- Linking a transcript to its project (first link and `transcribe --force`) is crash-safe: both documents are recorded in a redo file first, and a process killed between the two writes is rolled forward by the next open or write. The record is written before the `history/` archive, an existing archive with different content is never overwritten (a unique name is used), and the `history` directory is synced. Readers take a shared lock, so they never see half of a publish, and `auto` no longer starts a second project beside a busy or damaged one. A transcript left unlinked by an interrupted v1.0 run is archived under `history/`; an interrupted v1.0 `--force` is repaired from its archived pair on open.
- Readers create the shared lock for older project directories when possible and retry an inconsistent snapshot on read-only storage. Project writes give brief reads time to finish. Recovery syncs visible archives and their parent directories before clearing the pending record. `auto` checks the source before opening a project for recovery.
- Desktop cancel sends SIGINT and escalates to SIGKILL after 1.5 s. It verifies the live CLI child and its session before signalling the group. If the CLI has exited, it signals only previously recorded members whose process identity and session still match. Cancellation and restart are tested against a 3-second deadline.
- Lock conflicts (`BlockingIOError`, errno 35 on macOS) are reported in plain Turkish instead of raw "Resource temporarily unavailable" text.
- One argument never yields two clips: a conclusion sentence cut off by a cohesion valley stays with the argument it concludes, and a short point no longer borrows sentences from a neighbouring argument that has its own clip.
- Resuming `auto` reuses an earlier output only after checking, at the moment of use, the source SHA-256 and the receipt's source and render key against the current edit. A source changed after planning is reported in Turkish and no output is counted as reused.

## [1.0.0] - 2026-12-16

### Added

- README showcase in English and Turkish: logo, badges, synthetic hero GIF, screenshots of the desktop app (including the Kadraj tab), before/after frame, Mermaid pipeline, caption template example, M2 measurements, ethics and permission section and roadmap.
- `docs/benchmarks.md` with the first M2 Air measurements (synthetic Turkish recordings) and `docs/release-notes/v1.0.0.md`.
- `scripts/make_demo.sh` and `scripts/make_screenshots.py` build the hero GIF, before/after frame and screenshots from synthetic media only. `scripts/check_readme.sh` verifies the README commands in a clean copy.

### Changed

- Quick start is four commands and installs the desktop app and speech recognition together (`uv sync --group gui --group asr`).
- `THIRD_PARTY_NOTICES.md` lists the licenses of runtime dependencies (including PySide6 under the LGPL), FFmpeg and the Whisper models.
- First stable release. Tested only with synthetic and text-to-speech recordings; a field trial on a permitted real broadcast is still pending (see the release notes).

## [0.6.0] - 2026-12-16

### Added

- Fixed 9:16 crop framing (in square display pixels, after autorotation; non-square-pixel sources are converted first, and the crop fills the canvas): `klipper edit --frame fit|crop`, `--crop X,Y,W,H` (normalized to the oriented source, 9:16 in source pixels within 2 %, centered by default) and protected regions (`--protect X,Y,W,H`, repeatable, `--clear-protect`). A crop that cuts a protected region (logo, guest) falls back to fit with a warning. Framing changes never re-run ASR; they raise the revision and drop approval. `edit --json-progress` reports a `frame` object, and the export receipt records the applied framing.
- Desktop Kadraj tab: a real source frame with a draggable, wheel-resizable 9:16 crop, protected-region drawing, a live 9:16 result preview with the Reels safe area and caption line, and fallback warnings. Every action runs `klipper edit`.
- Crops are rounded once to an even-pixel 9:16 rectangle; protected-region checks, previews and FFmpeg all use that same rectangle. A saved crop that is not 9:16, or a source rotated by a non-multiple of 90°, renders as fit with a warning. Preview stills and lower-third detection read the project's own video stream.
- Simple lower-third detection: a still, high-contrast, full-width horizontal edge in the bottom 25 % of five sampled frames (NumPy). When the band reaches the caption area on the canvas, captions move the shortest way clear of it inside the safe area: up above it in crops, down into the padding below a fitted 16:9 picture (moving up there would cover the speaker). The result is cached per source and range.
- Project commands (`transcribe`, `suggest`, `review`, `edit`, `proof`, `approve`, `export`, `measure`) accept the recording's output folder (`çıktılar/<video>/`) and use its `.klipper/` project. The CLI and the desktop resolve folders with the same function; `.klipper/project.json` always wins.
- Caption templates: `--style` and the desktop template lists offer the bundled templates plus `*.yaml` files in the user template folder (`~/Library/Application Support/Klipper/sablonlar/`, `~/.config/klipper/sablonlar/` or `$KLIPPER_HOME/sablonlar/`); `--style path/to/file.yaml` is accepted too.
- Hand-corrected captions that cover a protected region are flagged as well.
- Desktop tool forms pass repeatable options (several `--protect` regions, separated by spaces).
- The desktop approval badges show "Yeniden prova gerekli" and keep export disabled when the approved full proof no longer matches the current render recipe (for example a proof made before the loudness change).
- The desktop crop editor uses the render's even-pixel 9:16 rounding, so every crop it draws can be saved; crops are at least 64 display pixels wide (or as wide as a short frame allows). The 9:16 preview uses the same display size as the render, including non-square-pixel sources.

### Changed

- Loudness normalization runs in two passes (measure, then apply the measured values, with a check of the result) at the template's `ses.lufs` (-14 LUFS) and a -1.5 dBTP true-peak limit. Output now lands within ±1 LU of the target, verified with `ebur128` in tests. Recipes with a loudness target get a new render key, so proofs made before this change must be rendered again before approval.
- The fit padding color comes from the template's `renk.dolgu` (both bundled templates keep black).
- Protected regions are stored in source coordinates and mapped to the 9:16 canvas for caption overlap warnings ("N altyazı korunan bölgeyi örtüyor").
- NumPy is now a direct dependency.
- Render keys compare file paths in Unicode NFC form, so a proof made by one process (e.g. the desktop's command runner, which may receive a decomposed `çıktılar` path on macOS) matches the same recipe in another.
- A crop that starts at the left or top edge keeps x=0 / y=0.

### Upgrade notes

- Full proofs made with 0.5.0 must be rendered again before approval or export (new loudness pass and render key); the desktop shows "Yeniden prova gerekli". Projects and transcripts open unchanged and ASR is not re-run.

## [0.5.0] - 2026-12-16

### Added

- Desktop **Düzelt** view with Time, Captions and Framing tabs, a revision and "Onay gerekli" badge, optional quick proof after each correction, full proof on approve, and an export dialog (⌘E) with template, folder and `_2` name preview, followed by a prefilled measurement form.
- `klipper edit`: show a candidate's edit and caption status, move boundaries by words (`--start-word`, `--end-word`), seat `--start`/`--end` on word or sentence boundaries (`--snap`), replace caption text, edit, split and merge cues, reset captions, switch the caption preset and add terms to the recognition vocabulary. Corrections never re-run ASR; each content change raises the revision and drops approval.
- `proof`, `approve`, `export` and `edit` accept optional `--candidate` and `--expect-revision N` checks. The desktop always sends them, so a screen that is out of date is rejected ("Proje başka yerde değişti, yeniden yükleyin.") and reloaded instead of approving or exporting another candidate.
- Moving a clip boundary keeps corrected captions: cues at the edge are trimmed with their text, cues outside the range are kept in the new optional `edit.hidden_cues` field and return when the boundary moves back. A trimmed cue that is later edited, split or merged stays as edited. Saving unchanged text, including unchanged automatic captions, does not raise the revision, drop approval or count as an edit.
- The review screen's selection, proof and approval steps also send the revision on screen (`review --expect-revision N --json-progress`), and reload when the project changed elsewhere.
- `klipper export --dry-run` prints the collision-free file name an export would use.

### Changed

- The desktop format label reads the loudness target from the selected caption template. The candidate list no longer shows a horizontal scroll bar.

### Upgrade notes

- Caption corrections hidden by a range change are stored in the optional `edit.hidden_cues` field. The field is written only while such corrections exist; Klipper 0.4.0 opens every other project saved by this version. To go back to 0.4.0 with hidden corrections, move the boundary back or reset captions first.

## [0.4.0] - 2026-12-16

### Added

- Turkish desktop application via `klipper gui` or `klipper-gui`, with drag and drop, recent projects, candidate review, context playback, proof approval, export playback and measurements.
- CLI-derived tool forms, cancellable background processes and live progress. The desktop quick workflow writes to `çıktılar/<recording>/`.
- `python -m klipper`, optional JSON reports for `doctor`, `auto` and `suggest`, source-only selection and caption presets in `review`, and per-candidate measurements without changing the current edit.

### Changed

- Keep each recording's exports (`c1` through `c3` with MP4, SRT and JSON files) in its own folder, with working files under `.klipper/`. The checkout defaults to `çıktılar/`; installed copies fall back to `~/Movies/Klipper`. Override the root with `KLIPPER_OUTPUT_DIR` or `--out`.
- Resume a project when the recording, section and audio track match. Use `--fresh` to create a numbered sibling folder and keep previous runs.
- Reuse projects from a previous `projeler/` directory when the same output root is selected.
- Rank Turkish clips by section boundaries and the share of sentences with concrete figures, direct instructions or causal explanations. Greetings and sign-offs at clip boundaries cost one point.
- Prefer clips farther apart on tied scores. Selected clips share no sentences and may overlap by at most 15% of the shorter clip's duration.

### Fixed

- `init` and `auto` prefer Turkish audio, list available tracks and accept a zero-based `--audio-track N`. The same track and language controls are available in `bench`.
- `auto` and `transcribe` stop when Whisper detects a different language; the error mentions `--allow-language-mismatch`, which skips the check. Detection samples up to three 30-second windows from the first 90 seconds. Only samples with at least 50% confidence count: any such Turkish sample lets the run continue, and the run stops only when no Turkish sample qualifies and a foreign one does. A project left behind by a language error holds no transcript and is harmless; another audio track gets its own `(2)` folder.
- Whisper now transcribes without carrying previous text across windows and ignores old decode caches. Selection excludes repetition loops, common Whisper boilerplate and likely English sentences. `auto` stops before export if more than 30% of sentences are unreliable.
- Context warnings no longer lower a clip's score. Matched expressions remain visible in flags and ranking reasons, so advice-heavy passages can rank alongside other clips.
- Project search ignores hidden folders such as an interrupted `.project-*` staging directory. Folder names drop leading dots and trailing dots or spaces and use Unicode NFC. The checkout is detected only when `pyproject.toml` names `klipper-tr`.
- A second job in the same output root now waits up to 30 seconds and then reports that another Klipper job is running, instead of failing at once.
- A project made with older transcript settings is detected before the model is loaded or "resuming" is printed, and reports a clear message. The legacy `projeler/` search also ignores hidden folders, and a non-table `project` in `pyproject.toml` no longer crashes checkout detection.
- The Turkish homographs "he", "as" and "it" no longer count as English.

### Upgrade notes

- Transcripts made before this release (Whisper adapter v1) cannot be resumed. Run `klipper auto <video> --fresh` once to transcribe again into a numbered sibling folder.

## [0.3.0] - 2026-12-16

### Added

- `klipper auto`: one command that creates a project, transcribes, proposes candidates, exports up to three captioned clips with SRT files and JSON receipts. It resumes an interrupted run, matches the existing project by the recording's SHA-256 and skips already exported clips. `--fresh` starts a new project.
- `klipper init`, `suggest`, `review`, `measure` and `bench` commands for the step-by-step workflow, pilot measurements (`olcum.csv`) and offline benchmarking.
- Auto exports are named `<date>_<recording>_c<n>` and the JSON receipt records `"approval": "auto"` (`"manual"` after human approval).

### Changed

- Candidate selection finds windows inside long answers and refines Turkish warnings. Verbal nouns such as `gelmesini` or `yapılmasının` and bare titles such as `Bey` or `Dr` no longer raise warnings.
- The `klipper auto` summary condenses warnings per kind, shows file names with the output folder once, and reminds you to watch auto-approved clips.
- Every `init`, `suggest`, `review`, `measure`, `bench`, `proof`, `approve` and `export` argument now has help text.
- Permission and disk-full errors are reported in Turkish without raw errno text.

### Fixed

- `klipper suggest` exits with status 1 when the project has no transcript.
- `klipper init` rejects recordings without audio or with only silent audio.

## [0.2.0] - 2026-12-16

### Added

- `klipper transcribe`: offline Turkish transcription with MLX Whisper (large-v3-turbo by default), a project name dictionary merged with a user dictionary, resumable five-minute cores and JSON progress output.
- Forced retranscription archives the previous project revision and transcript.
- `klipper proof` renders quick (540×960) and full (1080×1920) captioned proofs.
- `klipper approve` approves the latest full proof revision.
- `klipper export` writes a verified MP4 normalized to −14 LUFS, a clip-relative SRT reset to zero and a JSON receipt.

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

[Unreleased]: https://github.com/kayraozerk/klipper-tr/compare/v1.1.1...HEAD
[1.1.1]: https://github.com/kayraozerk/klipper-tr/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/kayraozerk/klipper-tr/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.6.0...v1.0.0
[0.6.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/kayraozerk/klipper-tr/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/kayraozerk/klipper-tr/releases/tag/v0.1.0
