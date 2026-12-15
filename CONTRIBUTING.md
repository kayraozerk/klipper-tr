# Contributing to Klipper

Start from the latest `main` and create a short-lived branch such as
`feat/cli-help` or `fix/version-output`. Keep each pull request focused on one change.
Write code, commits and pull requests in English. Keep both READMEs in sync.

## Local checks

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run these
commands from the repository root. The project pins Python 3.11.

```sh
uv sync --locked --all-groups
uv run ruff check
uv run ruff format --check
uv run pytest
```

For CLI work, `uv sync --locked` installs just the project and development tools.
Add `--group gui` for PySide6 or `--group asr` for MLX Whisper on Apple Silicon.
Commit `uv.lock` with dependency changes.

## Pull requests

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) for
commits and PR titles, for example `fix(cli): reject unknown commands`.
Include a reproducible acceptance test and use synthetic examples. Keep personal
recordings, transcripts, models and project files out of Git.

Open a PR against `main`. Wait for both CI jobs to pass, then squash merge using
the PR title. Avoid direct pushes and force pushes to `main`.

See the [code of conduct](CODE_OF_CONDUCT.md) and [security policy](SECURITY.md).
