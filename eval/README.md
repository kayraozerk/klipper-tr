# Selection evaluation

The evaluation data is kept **outside the repository**: it holds transcripts of third-party
recordings and gold lists with quoted key sentences. Only the schema, an example manifest,
the scoring script and synthetic tests live here.

Local layout (`$KLIPPER_EVAL_DATA`, or `--data DIR`):

```
manifest.json                 # see manifest.example.json (id, type, source_url, license, ...)
records/<id>/transcript.json  # `klipper transcribe` output (.klipper/transcript.json)
records/<id>/gold.json        # validated by gold.schema.json
```

To rebuild: pick Turkish recordings with a clear license (TEDx, Creative Commons), download
locally, run `klipper init` and `klipper transcribe` on each, copy `.klipper/transcript.json`
into `records/<id>/`, then mark the main arguments in `gold.json` by sentence id (importance
1-3, kind argument/story; an empty list for argument-free recordings). Have a second reader
mark the same transcript independently; arguments both readers found get
`"agreement": "confirmed"`, the rest `"single"`.

Score a selector (reports the full list and the confirmed-only subset):

```
export KLIPPER_EVAL_DATA=/path/to/eval
uv run python scripts/eval_selection.py --baseline           # v1.0 selector
uv run python scripts/eval_selection.py --clips clips.json   # any selector
```

Metric definitions are in the docstring of `scripts/eval_selection.py`.

## Turkish speech recognition

To compare two transcriptions of the same short recording, keep both files outside
the repository and run this command with the human reference first.

```sh
uv run python scripts/eval_asr.py /path/to/reference.txt /path/to/prediction.txt
```

Use plain UTF-8 text without timestamps or speaker labels. The script applies NFC
normalization and Turkish lowercasing, replaces Unicode punctuation with spaces and
splits on whitespace. For example, `İzmir’de` becomes two words. Digits stay as written.

For reference `IŞIK bugün açık.` and prediction `ışık açık`, the JSON output reports
three reference words, one edit and a word error rate (WER) of 1/3. WER divides
the minimum number of word insertions, deletions and substitutions by the reference
word count. It can exceed 1. Empty references are rejected. The script only prints
aggregate counts and the ratio. Runtime grows with the product of the word counts,
so evaluate short clips separately and sum edits and reference counts before dividing.
