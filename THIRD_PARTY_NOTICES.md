# Third-party notices

Klipper is MIT licensed (see [LICENSE](LICENSE)). It bundles one font and
depends on the packages and tools below. Klipper does not redistribute models
or FFmpeg binaries; you install them yourself. Versions are the ones pinned in
`uv.lock` at the time of writing; check the lock file for the exact set.

## Bundled

**Inter Bold and ExtraBold** are distributed unmodified from the
[Inter 4.1 release](https://github.com/rsms/inter/releases/tag/v4.1)
(`extras/ttf/Inter-Bold.ttf` and `extras/ttf/Inter-ExtraBold.ttf`).
Copyright (c) 2016 The Inter Project Authors.
See [SIL Open Font License 1.1](src/klipper/captions/fonts/OFL.txt).

## Runtime dependencies (installed by uv)

| Package | License | Used for |
| --- | --- | --- |
| [pydantic](https://github.com/pydantic/pydantic) | MIT | Project and schema models |
| [PyYAML](https://github.com/yaml/pyyaml) | MIT | Caption templates |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU (HPND) | Font and image handling |
| [PySide6 / Shiboken6](https://doc.qt.io/qtforpython-6/) (optional `gui` group) | LGPL-3.0, GPL-2.0 or GPL-3.0 (Klipper uses it under the LGPL-3.0; the Qt libraries are dynamically linked and not modified) | Desktop application |
| [mlx-whisper](https://github.com/ml-explore/mlx-examples) (optional `asr` group, Apple Silicon) | MIT | Offline Turkish transcription |
| [mlx-lm](https://github.com/ml-explore/mlx-lm) (optional `deep` group, Apple Silicon) | MIT | Local language and embedding models for deep analysis |
| [MLX](https://github.com/ml-explore/mlx) | MIT | Array framework for mlx-whisper and mlx-lm |
| [Transformers](https://github.com/huggingface/transformers) | Apache-2.0 | Tokenizers loaded by mlx-lm |
| [Jinja](https://github.com/pallets/jinja) | BSD-3-Clause | Chat templates in mlx-lm |
| [protobuf](https://github.com/protocolbuffers/protobuf) | BSD-3-Clause | Used by mlx-lm |
| [SentencePiece](https://github.com/google/sentencepiece) | Apache-2.0 | Used by mlx-lm |
| [NumPy](https://numpy.org) | BSD-3-Clause (plus bundled permissive licenses) | Audio arrays |
| [SciPy](https://scipy.org) | BSD-3-Clause | Signal processing used by mlx-whisper |
| [Numba](https://numba.pydata.org) | BSD-2-Clause | Used by mlx-whisper |
| [tiktoken](https://github.com/openai/tiktoken) | MIT | Whisper tokenizer |
| [huggingface_hub](https://github.com/huggingface/huggingface_hub) | Apache-2.0 | Model download (`hf download`) |
| [PyTorch](https://pytorch.org) | BSD-3-Clause, with bundled Apache-2.0 (and LLVM exception), BSD-2-Clause, BSL-1.0, ISC, MIT and Zlib components | Pulled in by mlx-whisper for weight conversion helpers |
| [tqdm](https://github.com/tqdm/tqdm) | MPL-2.0 and MIT | Progress bars in dependencies |
| [more-itertools](https://github.com/more-itertools/more-itertools) | MIT | Used by mlx-whisper |

Other transitive dependencies keep their own licenses; each is listed in the
metadata of the installed distribution (`uv pip show <name>`).

### Qt and the LGPL

The desktop application imports PySide6 (Qt for Python), licensed under the
GNU LGPL v3. Klipper does not modify Qt. You may replace the Qt libraries by
installing another compatible PySide6 version into the environment. The LGPL
text is available at <https://www.gnu.org/licenses/lgpl-3.0.html> and in the Qt
for Python documentation.

## Development dependencies

pytest (MIT), pytest-qt (MIT) and Ruff (MIT).

## External programs (not distributed)

- **[FFmpeg](https://ffmpeg.org)** (`ffmpeg`, `ffprobe`) is called as a
  separate process. Klipper needs a build with libass. Common builds are
  licensed under the LGPL-2.1+ or, when they enable GPL components such as
  x264, the GPL-2.0+/3.0+. You obtain FFmpeg from your package manager and
  its license applies to your copy. Klipper does not link to or ship it.
- **Whisper models** such as `mlx-community/whisper-large-v3-turbo` are
  downloaded by you from Hugging Face. They derive from OpenAI Whisper
  (MIT license). Check the model card of the model you choose.
- **Deep analysis models** are downloaded by you with
  `klipper doctor --download-models`, pinned to fixed revisions:
  `mlx-community/Qwen3-8B-4bit` (or `mlx-community/Qwen3-4B-Instruct-2507-4bit`
  on Macs with less than 16 GB) and
  `mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ`. They are MLX conversions of
  Alibaba Cloud's Qwen3 models, released under the Apache License 2.0
  (<https://www.apache.org/licenses/LICENSE-2.0>). Klipper does not ship them.
