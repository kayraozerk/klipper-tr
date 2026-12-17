"""Local models for deep analysis: pinned snapshots, availability and MLX engines.

Analysis never touches the network: engines load verified local snapshots
by path with the Hub offline. Downloading is a separate, explicit step
(``klipper doctor --download-models``) pinned to a known revision.
"""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import json
import os
import platform
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from klipper.errors import KlipperError

DISABLE_ENV = "KLIPPER_DEEP"
GIB = 1024**3


@dataclass(frozen=True)
class ModelSpec:
    """A Hub model pinned to one revision."""

    role: str
    model_id: str
    revision: str
    label: str
    download_gb: float
    min_memory_gb: int
    license: str = "Apache-2.0"


EMBEDDING = ModelSpec(
    "embedding",
    "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ",
    "6c3ae70858513f1a78e9cdca3cae330d9075cd2a",
    "Qwen3-Embedding 0.6B (4-bit)",
    0.35,
    4,
)
LLM_LARGE = ModelSpec(
    "llm",
    "mlx-community/Qwen3-8B-4bit",
    "545dc4251c05440727734bcd94334791f6ab0192",
    "Qwen3 8B (4-bit)",
    4.6,
    16,
)
LLM_SMALL = ModelSpec(
    "llm",
    "mlx-community/Qwen3-4B-Instruct-2507-4bit",
    "50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b",
    "Qwen3 4B Instruct (4-bit)",
    2.3,
    8,
)
MODELS = (LLM_LARGE, LLM_SMALL, EMBEDDING)


class DeepUnavailable(KlipperError):
    """Deep analysis cannot run; a catalogue code with a short Turkish reason."""


class Embedder(Protocol):
    """Turn texts into L2-normalized vectors."""

    model_id: str
    model_sha256: str

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...

    def close(self) -> None: ...


class Generator(Protocol):
    """Complete a chat prompt deterministically."""

    model_id: str
    model_sha256: str

    def generate(self, system: str, user: str, *, max_tokens: int) -> str: ...

    def close(self) -> None: ...


@dataclass
class Engines:
    """What deep analysis may use, and why anything is missing."""

    embedder: Embedder | None = None
    generator: Generator | None = None
    problem: DeepUnavailable | None = None

    @property
    def reason(self) -> str | None:
        return None if self.problem is None else str(self.problem)

    def close(self) -> None:
        for engine in (self.embedder, self.generator):
            if engine is not None:
                engine.close()


def hub_cache() -> Path:
    """The Hugging Face hub cache, following the same variables as the Hub."""
    home = Path(
        os.getenv(
            "HF_HOME", Path(os.getenv("XDG_CACHE_HOME", "~/.cache")) / "huggingface"
        )
    )
    return Path(
        os.getenv("HF_HUB_CACHE", os.getenv("HUGGINGFACE_HUB_CACHE", home / "hub"))
    ).expanduser()


def snapshot_path(spec: ModelSpec) -> Path:
    repo = hub_cache() / ("models--" + spec.model_id.replace("/", "--"))
    return repo / "snapshots" / spec.revision


def _manifest_path() -> Path:
    root = Path(os.getenv("XDG_CACHE_HOME", "~/.cache")).expanduser()
    return root / "klipper" / "model-hashes.json"


def _file_hash(file: Path, known: dict[str, dict[str, object]]) -> str:
    """Hash a file once; reuse the result while its size and mtime match."""
    resolved = file.resolve()
    stat = resolved.stat()
    key = str(resolved)
    entry = known.get(key)
    if (
        isinstance(entry, dict)
        and entry.get("size") == stat.st_size
        and entry.get("mtime_ns") == stat.st_mtime_ns
        and isinstance(entry.get("sha256"), str)
    ):
        return str(entry["sha256"])
    with resolved.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
    known[key] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": value}
    return value


def verify(spec: ModelSpec) -> tuple[Path, str]:
    """Return the local snapshot and a hash of its config and weights.

    Raises DeepUnavailable when the pinned snapshot is missing or empty.
    """
    path = snapshot_path(spec)
    missing = DeepUnavailable("deep_model_missing", model=spec.label)
    if not path.is_dir():
        raise missing
    weights = sorted(path.glob("*.safetensors"))
    files = [path / "config.json", path / "tokenizer.json", *weights]
    if not weights or not all(f.is_file() and f.stat().st_size for f in files):
        raise missing
    manifest = _manifest_path()
    try:
        known = json.loads(manifest.read_text("utf-8"))
        if not isinstance(known, dict):
            known = {}
    except (OSError, ValueError):
        known = {}
    before = dict(known)
    hashes = {f.name: _file_hash(f, known) for f in files}
    if known != before:
        try:
            manifest.parent.mkdir(parents=True, exist_ok=True)
            temporary = manifest.with_suffix(".tmp")
            temporary.write_text(json.dumps(known, indent=1), "utf-8")
            temporary.replace(manifest)
        except OSError:
            pass
    identity = {"model_id": spec.model_id, "revision": spec.revision, "files": hashes}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return path, digest


def memory_gb() -> float:
    """Total physical memory in GiB (0 when unknown)."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / GIB
    except (OSError, ValueError, AttributeError):
        return 0.0


def llm_for_memory(total_gb: float) -> ModelSpec | None:
    """Qwen3-8B on 16 GB and up, the 4B model on 8–15 GB, none below."""
    # Report sizes are marketing GB; allow for the GiB/GB gap.
    if total_gb >= LLM_LARGE.min_memory_gb * 0.9:
        return LLM_LARGE
    if total_gb >= LLM_SMALL.min_memory_gb * 0.9:
        return LLM_SMALL
    return None


def platform_problem() -> DeepUnavailable | None:
    """Why MLX cannot run here, or None."""
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        return DeepUnavailable("deep_platform")
    if importlib.util.find_spec("mlx_lm") is None:
        return DeepUnavailable("deep_package")
    return None


def disabled_problem() -> DeepUnavailable | None:
    value = os.getenv(DISABLE_ENV, "").strip().casefold()
    if value in {"0", "off", "false", "no", "kapali", "kapalı"}:
        return DeepUnavailable("deep_disabled", variable=f"{DISABLE_ENV}={value}")
    return None


def memory_problem() -> DeepUnavailable:
    return DeepUnavailable("deep_memory", gb=f"{memory_gb():.0f}")


def platform_reason() -> str | None:
    problem = platform_problem()
    return None if problem is None else str(problem)


def disabled_reason() -> str | None:
    problem = disabled_problem()
    return None if problem is None else str(problem)


def resolve_engines() -> Engines:
    """Pick the engines this machine can run; never loads or downloads."""
    problem = disabled_problem() or platform_problem()
    if problem:
        return Engines(problem=problem)
    llm = llm_for_memory(memory_gb())
    embedder: Embedder | None = None
    try:
        embedder = MLXEmbedder(EMBEDDING)
    except DeepUnavailable:
        embedder = None
    if llm is None:
        return Engines(embedder, problem=memory_problem())
    try:
        generator = MLXGenerator(llm)
    except DeepUnavailable as exc:
        return Engines(embedder, problem=exc)
    return Engines(embedder, generator)


def offline() -> None:
    """Keep the Hub offline while models load."""
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1"
    )


def release_whisper() -> None:
    """Free a Whisper model held by MLX Whisper before loading another model."""
    import sys

    module = sys.modules.get("mlx_whisper.transcribe")
    holder = getattr(module, "ModelHolder", None)
    if holder is not None:
        holder.model = None
        holder.model_path = None
    _clear_mlx()


def _clear_mlx() -> None:
    gc.collect()
    try:
        import mlx.core as mx

        mx.clear_cache()
    except (ImportError, AttributeError):
        pass


class _Local:
    """Shared loading of a verified local snapshot with mlx-lm."""

    def __init__(self, spec: ModelSpec) -> None:
        self.spec = spec
        self.model_id = spec.model_id
        self.path, self.model_sha256 = verify(spec)
        self._loaded: tuple[object, object] | None = None

    def _load(self) -> tuple[object, object]:
        if self._loaded is None:
            if not self.path.is_dir():
                raise DeepUnavailable("deep_model_missing", model=self.spec.label)
            offline()
            release_whisper()
            try:
                from mlx_lm import load
            except ImportError as exc:
                raise DeepUnavailable("deep_package", repr(exc)) from exc
            try:
                self._loaded = load(str(self.path))
            except (OSError, ValueError, RuntimeError, MemoryError, ImportError) as exc:
                raise DeepUnavailable(
                    "deep_model_load", str(exc), model=self.spec.label
                ) from exc
        return self._loaded

    def close(self) -> None:
        self._loaded = None
        _clear_mlx()


class MLXEmbedder(_Local):
    """Qwen3-Embedding through mlx-lm: last-token pooling of the final layer."""

    batch = 16
    max_tokens = 256

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        import mlx.core as mx

        model, tokenizer = self._load()
        end = tokenizer.pad_token_id  # <|endoftext|>, as Qwen3-Embedding expects
        vectors = []
        for start in range(0, len(texts), self.batch):
            ids = [
                tokenizer.encode(text)[: self.max_tokens - 1] + [end]
                for text in texts[start : start + self.batch]
            ]
            width = max(map(len, ids))
            # Right padding is safe: attention is causal and we read each
            # row at its own last real token.
            batch = mx.array([row + [end] * (width - len(row)) for row in ids])
            hidden = model.model(batch)
            last = hidden[mx.arange(len(ids)), mx.array([len(r) - 1 for r in ids])]
            vectors.append(np.array(last.astype(mx.float32)))
        if not vectors:
            return np.zeros((0, 1), dtype=np.float32)
        matrix = np.concatenate(vectors)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.maximum(norms, 1e-9)


class MLXGenerator(_Local):
    """Greedy decoding with a repetition penalty (temperature 0)."""

    repetition_penalty = 1.1
    repetition_context = 64

    def generate(self, system: str, user: str, *, max_tokens: int) -> str:
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_logits_processors, make_sampler

        model, tokenizer = self._load()
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        prompt = tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=False, enable_thinking=False
        )
        try:
            return generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=max_tokens,
                sampler=make_sampler(temp=0.0),
                logits_processors=make_logits_processors(
                    repetition_penalty=self.repetition_penalty,
                    repetition_context_size=self.repetition_context,
                ),
                verbose=False,
            )
        except MemoryError as exc:
            raise DeepUnavailable("deep_memory_run") from exc


@dataclass(frozen=True)
class ModelStatus:
    """Doctor view of one pinned model."""

    spec: ModelSpec
    installed: bool
    selected: bool
    detail: str


def status() -> list[ModelStatus]:
    """Report each pinned model without hashing the weights."""
    chosen = llm_for_memory(memory_gb())
    rows = []
    for spec in MODELS:
        path = snapshot_path(spec)
        installed = path.is_dir() and any(path.glob("*.safetensors"))
        selected = spec is EMBEDDING or spec is chosen
        detail = str(path) if installed else "indirilmemiş"
        rows.append(ModelStatus(spec, installed, selected, detail))
    return rows


def download(
    spec: ModelSpec,
    *,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Download one pinned snapshot (explicit setup step; needs the network)."""
    if importlib.util.find_spec("huggingface_hub") is None:
        raise DeepUnavailable("deep_package")
    from huggingface_hub import snapshot_download

    if progress:
        progress(f"İndiriliyor: {spec.label} (~{spec.download_gb:.1f} GB)")
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        os.environ.pop(name, None)
    path = Path(
        snapshot_download(
            spec.model_id,
            revision=spec.revision,
            cache_dir=hub_cache(),
            allow_patterns=["*.json", "*.safetensors", "*.txt", "*.jinja"],
        )
    )
    if not re.fullmatch("[0-9a-f]{40}", path.name) or path.name != spec.revision:
        raise DeepUnavailable("deep_download_revision", model=spec.label)
    verify(spec)
    if progress:
        progress(f"Hazır: {spec.label}")
    return path
