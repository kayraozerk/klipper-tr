"""Offline recognition contracts and local MLX Whisper loading."""

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from klipper.domain import Range

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"


def offline() -> None:
    """Set Hub controls before importing the backend or starting workers."""
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1"
    )


def digest(value: object) -> str:
    """Hash canonical JSON."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Model:
    """Identify a snapshot by its revision and file hashes."""

    model_id: str
    revision: str
    files: dict[str, str]

    @property
    def sha256(self) -> str:
        return digest(asdict(self))


class Token(BaseModel):
    """A word timed in milliseconds relative to the extracted WAV."""

    model_config = ConfigDict(strict=True, extra="forbid")
    range: Range
    text: str = Field(min_length=1)


class Adapter(Protocol):
    """Report model identity without loading the recognition engine."""

    model: Model
    engine_version: str
    adapter_version: str

    def recognize(
        self, wav: Path, *, language: str, initial_prompt: str
    ) -> list[Token]: ...


def _snapshot(model_id: str) -> tuple[Path, Model]:
    home = Path(
        os.getenv(
            "HF_HOME", Path(os.getenv("XDG_CACHE_HOME", "~/.cache")) / "huggingface"
        )
    )
    hub = Path(
        os.getenv("HF_HUB_CACHE", os.getenv("HUGGINGFACE_HUB_CACHE", home / "hub"))
    ).expanduser()
    repo = hub / ("models--" + model_id.replace("/", "--"))
    hint = (
        f"Missing or incomplete local model {model_id}. During online setup run "
        f"`hf download {model_id}` with the same Hub cache, then retry offline."
    )
    try:
        revision = (repo / "refs/main").read_text().strip()
        if not re.fullmatch("[0-9a-f]{40}", revision):
            raise ValueError(hint)
        path = (repo / "snapshots" / revision).absolute()
        weights = path / "weights.safetensors"
        if not weights.exists():
            weights = path / "weights.npz"
        hashes = {}
        for file in (path / "config.json", weights):
            if not file.is_file() or not file.stat().st_size:
                raise ValueError(hint)
            with file.open("rb") as stream:
                hashes[file.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError as exc:
        raise ValueError(hint) from exc
    return path, Model(model_id, revision, hashes)


class MLXWhisper:
    """Use only a verified local snapshot path, never a Hub repository ID."""

    adapter_version = "mlx-whisper/1"

    def __init__(self, model_id: str = DEFAULT_MODEL) -> None:
        offline()
        self.path, self.model = _snapshot(model_id)
        try:
            self.engine_version = version("mlx-whisper")
        except PackageNotFoundError as exc:
            raise RuntimeError(
                "Install MLX Whisper on Apple Silicon with `uv sync --group asr`."
            ) from exc

    def recognize(
        self, wav: Path, *, language: str, initial_prompt: str
    ) -> list[Token]:
        """Decode a single local window with word timestamps."""
        import mlx_whisper

        if not self.path.is_dir():
            raise ValueError(f"Restore the local snapshot at {self.path}")
        result = mlx_whisper.transcribe(
            str(wav),
            path_or_hf_repo=str(self.path),
            language=language,
            initial_prompt=initial_prompt or None,
            word_timestamps=True,
            verbose=None,
        )
        tokens = []
        for segment in result["segments"]:
            for item in segment["words"]:
                text = item["word"].strip()
                if text:
                    start = max(0, round(item["start"] * 1000))
                    end = max(start + 1, round(item["end"] * 1000))
                    tokens.append(
                        Token(range=Range(start_ms=start, end_ms=end), text=text)
                    )
        return tokens
