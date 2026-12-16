# Benchmarks

Measured on an Apple M2 MacBook Air with 16 GB of memory. The recordings are synthetic: a 147-second Turkish interview
and a 149-second Turkish monologue, both narrated with macOS text-to-speech
voices. They are not real broadcasts. Re-measure on real, permitted recordings
before quoting these numbers for your own material; the first real-recording
measurements will replace this page's synthetic rows.

## Transcription only

| Model | Duration | Time | Peak memory | Notes |
| --- | --- | --- | --- | --- |
| `mlx-community/whisper-large-v3-turbo` | 147 s interview | 19.5 s | 1.9 GB | Default. Best number and word accuracy. |
| `mlx-community/whisper-small-mlx` | 147 s interview | 11.8 s | 1.0 GB | Faster, but makes number and word errors. |

## End to end (`klipper auto`)

| Run | Recording | Time | Peak RSS |
| --- | --- | --- | --- |
| First run: transcription, selection, three proofs and exports | 147 s interview | 67–70 s | n/a |
| Same recording again (cached transcript) | 147 s interview | 2 s | n/a |
| First run | 149 s monologue | 47 s | 1.86 GB |

## Output loudness

On synthetic TTS speech, exported clips measured between -14.2 and -14.4 LUFS against
the -14 LUFS target.

Transcription, end-to-end, cache and loudness figures above were timed and measured by hand, not with `klipper bench`.

## How to reproduce

```sh
uv run klipper bench path/to/recording.mp4   # transcription and selection only
uv run --no-sync pytest -m m2        # optional synthetic MLX smoke test
```

Numbers depend on the machine, thermal state and the recording. Peak memory is
the process resident set measured from outside. Re-measure on real broadcasts
before relying on these figures.
