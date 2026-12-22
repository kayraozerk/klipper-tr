"""Command-line interface for project sessions and unattended exports."""

import argparse
import json
import math
import re
import resource
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from klipper import application, asr, store
from klipper.application import session
from klipper.application.layout import project_folder
from klipper.asr.adapters import DEFAULT_MODEL, MLXWhisper
from klipper.domain import (
    Candidate,
    Edit,
    NormalizedRect,
    Permission,
    Project,
    Range,
    Transcript,
)
from klipper.errors import KlipperError, describe, message
from klipper.media import MediaError, MediaInfo, probe
from klipper.selection import (
    MAX_CANDIDATES,
    PATH_LABELS,
    RULES,
    SENSITIVITIES,
    SENSITIVITY_LABELS,
    SelectionResult,
    confidence_text,
    validate_clip_duration,
)

from .failure import fail

COMMANDS = {"init", "suggest", "review", "edit", "measure", "auto", "bench"}
_ERRORS = (OSError, ValueError, RuntimeError, MediaError, ImportError)
# Render estimate: seconds of work per second of clip (two-pass loudness and
# encode on an M2 Air) plus a fixed cost per clip. Above the budget, ask first.
RENDER_FACTOR = 0.5
RENDER_OVERHEAD_S = 5.0
RENDER_BUDGET_S = 600


def replace_arguments(find: str, replacement: str) -> list[str]:
    """Encode a caption replacement pair even when its values resemble options."""
    if find.startswith("-") or replacement.startswith("-"):
        return ["--caption-pair=" + json.dumps([find, replacement], ensure_ascii=False)]
    return ["--replace", find, replacement]


def _replace_pair(value: str) -> list[str]:
    try:
        pair = json.loads(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(message("replace_pair_invalid")) from exc
    if (
        not isinstance(pair, list)
        or len(pair) != 2
        or not all(isinstance(item, str) for item in pair)
    ):
        raise argparse.ArgumentTypeError(message("replace_pair_invalid"))
    return pair


class _Analysis(argparse.BooleanOptionalAction):
    """--deep / --no-deep, with --fast as the readable synonym of --no-deep."""

    def __init__(self, option_strings: list[str], dest: str, **kwargs: object) -> None:
        super().__init__(option_strings, dest, **kwargs)  # type: ignore[arg-type]
        self.option_strings.append("--fast")

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        negative = option_string == "--fast" or bool(
            option_string and option_string.startswith("--no-")
        )
        setattr(namespace, self.dest, not negative)


def _minutes(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("sıfır veya daha büyük bir sayı girin")
    return number


def _count(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("sıfır veya daha büyük bir tam sayı girin")
    return number


def _sensitivity(value: str) -> str:
    """Parse --sensitivity with a Turkish message for unknown values."""
    if value not in SENSITIVITIES:
        raise argparse.ArgumentTypeError(
            f"'{value}' geçersiz: hassasiyet {', '.join(SENSITIVITIES)} "
            "değerlerinden biri olmalı (Seçici, Dengeli, Cömert)."
        )
    return value


def _limit(value: str) -> int:
    """Parse an explicit --max; omitting it selects automatic mode."""
    digits = value.strip().lstrip("0")
    if (
        not re.fullmatch(rf"[0-9]{{1,{len(str(MAX_CANDIDATES))}}}", digits)
        or int(digits) > MAX_CANDIDATES
    ):
        raise argparse.ArgumentTypeError(
            f"'{value}' geçersiz: 1–{MAX_CANDIDATES} arasında bir tam sayı girin. "
            "Sınırsız (Otomatik) için --max vermeyin."
        )
    return int(digits)


def _ordinal(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1 veya daha büyük bir tam sayı girin")
    return number


def _clock(value: str) -> int:
    if not re.fullmatch(r"(?:[0-9]+:){0,2}[0-9]+(?:\.[0-9]{1,3})?", value):
        raise argparse.ArgumentTypeError("saniye, DD:SS veya SS:DD:SS biçiminde girin")
    fields = value.split(":")
    whole, _, fraction = fields.pop().partition(".")
    total = int(whole)
    for power, part in enumerate(reversed(fields), 1):
        total += int(part) * 60**power
    return total * 1000 + int(fraction.ljust(3, "0"))


def _section(value: str) -> Range:
    start, separator, end = value.partition("-")
    if not separator:
        raise argparse.ArgumentTypeError("aralığı 10:00-25:00 biçiminde girin")
    try:
        return Range(start_ms=_clock(start), end_ms=_clock(end))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("aralığın sonu başından sonra olmalı") from exc


def project(value: str) -> Path:
    """Parse a project path; an output folder resolves to its `.klipper/`."""
    return project_folder(Path(value))


def _style(value: str) -> str:
    """Accept a template name or a YAML path, stored as an absolute path."""
    from klipper.captions.style import available_styles, style_path

    if value in available_styles():
        return value
    try:
        return str(style_path(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _rect(value: str) -> NormalizedRect:
    parts = value.replace(";", ",").split(",")
    try:
        x, y, width, height = (float(part) for part in parts)
        return NormalizedRect(x=x, y=y, width=width, height=height)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "x,y,genişlik,yükseklik değerlerini karenin oranı (0–1) olarak girin, "
            "ör. 0.3,0,0.3164,1"
        ) from exc


def _rect_text(rect: NormalizedRect) -> str:
    return f"{rect.x:.4f},{rect.y:.4f},{rect.width:.4f},{rect.height:.4f}"


def _time(milliseconds: int) -> str:
    seconds, fraction = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"


def _span(interval: Range) -> str:
    return f"{_time(interval.start_ms)}–{_time(interval.end_ms)}"


def _permissions(parser: argparse.ArgumentParser, *, use: bool) -> None:
    parser.add_argument(
        "--use-permission",
        action=argparse.BooleanOptionalAction,
        default=use,
        help=f"Recording owner allows using this clip (default: {'yes' if use else 'no'})",
    )
    parser.add_argument(
        "--demo-permission",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Allow the clip in demos (default: no)",
    )


def _section_option(parser: argparse.ArgumentParser) -> None:
    """The same section option for init and auto (Ana Menü's range)."""
    parser.add_argument(
        "--section",
        type=_section,
        metavar="START-END",
        help="Only work on this part of the recording, e.g. 10:00-25:00",
    )


def language_option(parser: argparse.ArgumentParser) -> None:
    """Add the same language override to transcription commands."""
    parser.add_argument(
        "--allow-language-mismatch",
        action="store_true",
        help="Skip the Turkish audio check before transcription",
    )


def add_commands(subcommands: argparse._SubParsersAction) -> None:
    """Register the project workflow commands."""
    init = subcommands.add_parser(
        "init", help="Create or resume a project in the recording's output folder"
    )
    init.add_argument("source", type=Path, help="Local recording to edit")
    _section_option(init)
    _permissions(init, use=False)

    suggest = subcommands.add_parser(
        "suggest", help="Rank candidates from a saved transcript"
    )
    suggest.add_argument("project", type=project, help="Project or output folder")

    review = subcommands.add_parser(
        "review", help="Preview a candidate or resume the last review"
    )
    review.add_argument("project", type=project, help="Project or output folder")
    review.add_argument("candidate", nargs="?", help="Candidate ID or row number")
    review.add_argument(
        "--include-question",
        action=argparse.BooleanOptionalAction,
        help="Start the clip at the interviewer's question",
    )
    review.add_argument(
        "--context", type=_clock, help="Context on each side, in seconds (default: 10)"
    )
    review.add_argument(
        "--at", type=_clock, help="Save a playhead position on the source timeline"
    )

    review.add_argument(
        "--select-only",
        action="store_true",
        help="Save the selection without encoding a context video",
    )
    review.add_argument(
        "--style",
        type=_style,
        metavar="TEMPLATE",
        help="Caption template: a name (bundled: reels, sade; or a YAML in the "
        "user's sablonlar folder) or a path to a .yaml file",
    )
    review.add_argument(
        "--expect-revision",
        type=int,
        metavar="N",
        help="Fail unless the project is still at revision N",
    )

    edit = subcommands.add_parser(
        "edit",
        help="Show or correct a candidate's range, captions and caption preset",
    )
    edit.add_argument("project", type=project, help="Project or output folder")
    edit.add_argument(
        "candidate", nargs="?", help="Candidate ID or row number (default: current)"
    )
    edit.add_argument(
        "--start", type=_clock, help="New start on the source timeline (seconds)"
    )
    edit.add_argument(
        "--end", type=_clock, help="New end on the source timeline (seconds)"
    )
    edit.add_argument(
        "--snap",
        choices=("word", "sentence", "free"),
        default="word",
        help="Seat --start/--end on a word or sentence boundary (default: word)",
    )
    edit.add_argument(
        "--start-word",
        type=int,
        default=0,
        metavar="N",
        help="Move the start by N words (negative: earlier)",
    )
    edit.add_argument(
        "--end-word",
        type=int,
        default=0,
        metavar="N",
        help="Move the end by N words (negative: earlier)",
    )
    replacement = edit.add_mutually_exclusive_group()
    replacement.add_argument(
        "--replace",
        nargs=2,
        metavar=("FIND", "REPLACE"),
        help="Replace text in every caption without re-running recognition",
    )
    replacement.add_argument(
        "--caption-pair", dest="replace", type=_replace_pair, help=argparse.SUPPRESS
    )
    edit.add_argument(
        "--cue",
        type=_ordinal,
        metavar="N",
        help="Caption number for --text/--split/--merge",
    )
    edit.add_argument("--text", help="New text for caption N (newline breaks a line)")
    edit.add_argument(
        "--split", action="store_true", help="Split caption N into two captions"
    )
    edit.add_argument(
        "--split-at",
        type=_ordinal,
        metavar="K",
        help="Words kept in the first half when splitting (default: half)",
    )
    edit.add_argument(
        "--merge", action="store_true", help="Merge caption N with the next caption"
    )
    edit.add_argument(
        "--reset-captions",
        action="store_true",
        help="Discard caption corrections and use automatic captions",
    )
    edit.add_argument(
        "--style",
        type=_style,
        metavar="TEMPLATE",
        help="Caption template: a name (bundled: reels, sade; or a YAML in the "
        "user's sablonlar folder) or a path to a .yaml file",
    )
    edit.add_argument(
        "--expect-revision",
        type=int,
        metavar="N",
        help="Fail unless the project is still at revision N",
    )
    edit.add_argument(
        "--frame",
        choices=("fit", "crop"),
        help="Framing: fit the whole picture or use a fixed 9:16 crop",
    )
    edit.add_argument(
        "--crop",
        type=_rect,
        metavar="X,Y,W,H",
        help="9:16 crop rectangle as fractions of the source frame (implies --frame crop)",
    )
    edit.add_argument(
        "--protect",
        type=_rect,
        action="append",
        metavar="X,Y,W,H",
        help="Protected region (logo, guest) as fractions of the source frame; "
        "repeat for more. Replaces the saved regions",
    )
    edit.add_argument(
        "--clear-protect",
        action="store_true",
        help="Remove every protected region",
    )
    edit.add_argument(
        "--add-term",
        metavar="TERM",
        help="Add a spelling to the recognition vocabulary for future transcripts",
    )

    measure = subcommands.add_parser("measure", help="Record a pilot measurement")
    measure.add_argument("project", type=project, help="Project or output folder")
    measure.add_argument(
        "--used", choices=("yes", "no"), required=True, help="Was a clip actually used?"
    )
    measure.add_argument(
        "--edits", type=_count, required=True, help="Number of manual edits made"
    )
    measure.add_argument(
        "--active-min",
        type=_minutes,
        required=True,
        help="Minutes of hands-on work",
    )
    measure.add_argument(
        "--total-min", type=_minutes, help="Elapsed minutes including waits"
    )
    measure.add_argument(
        "--method",
        choices=("klipper", "manual"),
        default="klipper",
        help="How the clip was made (default: klipper)",
    )

    measure.add_argument(
        "--candidate", help="Measure a specific candidate without switching the edit"
    )

    auto = subcommands.add_parser(
        "auto", help="Transcribe, select and export clips offline"
    )
    auto.add_argument("source", type=Path, help="Local recording to clip")
    _section_option(auto)
    for parser in (init, auto):
        parser.add_argument(
            "--out",
            type=Path,
            help="Output root (default: KLIPPER_OUTPUT_DIR, checkout çıktılar/, or ~/Movies/Klipper)",
        )
        parser.add_argument(
            "--fresh",
            action="store_true",
            help="Create a numbered output folder for a new project",
        )
    auto.add_argument(
        "--yes",
        action="store_true",
        help="Confirm in advance when the estimated render time exceeds "
        f"{RENDER_BUDGET_S // 60} minutes",
    )
    _permissions(auto, use=False)
    bench = subcommands.add_parser(
        "bench", help="Measure offline transcription and selection"
    )
    bench.add_argument("source", type=Path, help="Local recording to measure")
    for parser in (init, auto, bench):
        parser.add_argument(
            "--audio-track",
            type=_count,
            metavar="N",
            help="Zero-based audio track number (default priority: Turkish, original, default, first)",
        )
    for parser in (auto, suggest, bench):
        parser.add_argument(
            "--max",
            type=_limit,
            default=None,
            dest="maximum",
            metavar="N",
            help="Upper limit on clips; fewer when fewer arguments are found "
            "(default: automatic, every argument above the threshold)",
        )
        parser.add_argument(
            "--sensitivity",
            type=_sensitivity,
            metavar="{" + ",".join(SENSITIVITIES) + "}",
            default=None,
            help="How readily a passage counts as an argument: selective, "
            "balanced or generous (default: balanced)",
        )
        parser.add_argument(
            "--deep",
            dest="deep_analysis",
            action=_Analysis,
            default=None,
            help="Deep analysis with local models (default); --fast or "
            "--no-deep uses fast rule-based selection. Falls back to fast "
            "selection when the models are unavailable",
        )
    for parser in (auto, suggest, edit, review):
        parser.add_argument(
            "--json-progress",
            action="store_true",
            help="Emit progress and results as JSON lines",
        )
    for parser in (auto, bench):
        language_option(parser)
        parser.add_argument(
            "--model",
            default=DEFAULT_MODEL,
            help=f"Local Hub model (default: {DEFAULT_MODEL})",
        )


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    lines = [headers, *rows]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    for row in lines:
        print(
            "  ".join(
                value.ljust(width) for value, width in zip(row, widths, strict=True)
            ).rstrip()
        )


def _warnings(candidate: Candidate) -> str:
    labels = {
        "soru_eksik": "Soru eksik",
        "olumsuzluk": "Olumsuzluk",
        "kisi_kurum_adi": "Kişi veya kurum adı",
        "tavsiye": "Tavsiye",
    }
    return (
        "; ".join(
            f"{labels.get(flag.kind, flag.kind)} ({flag.match})"
            for flag in candidate.flags
        )
        or "—"
    )


def _warning_summary(candidate: Candidate) -> str:
    counts = Counter(flag.kind for flag in candidate.flags)
    return ", ".join(f"{kind}×{count}" for kind, count in counts.items()) or "—"


def _row(index: int, candidate: Candidate, path: str = RULES) -> tuple[str, ...]:
    return (
        str(index),
        _span(candidate.range),
        confidence_text(candidate.score, path)[0],
        _warnings(candidate),
    )


def _auto_row(
    index: int, candidate: Candidate, edit: Edit | None, path: str = RULES
) -> tuple[str, ...]:
    return (
        str(index),
        _span(edit.range if edit is not None else candidate.range),
        confidence_text(candidate.score, path)[0],
        _warning_summary(candidate),
    )


def _empty(reasons: list[str]) -> None:
    print("Uygun aday bulunamadı. 0 klip üretildi.")
    for reason in reasons:
        print(f"- {reason}")


def _settings(result: SelectionResult) -> str:
    limit = "Otomatik" if result.maximum is None else f"en fazla {result.maximum}"
    return (
        f"Klip sayısı: {limit} · Hassasiyet: {SENSITIVITY_LABELS[result.sensitivity]}"
        f" · Yöntem: {PATH_LABELS.get(result.path, result.path)}"
    )


def _path_report(enabled: bool, result: SelectionResult) -> None:
    """Say which selector ran and why deep analysis fell back, if it did."""
    from klipper.selection.pipeline import path_message

    # Not "path": the desktop reads a "path" key as a finished clip.
    data: dict[str, object] = {
        "selector": result.path,
        "engines": list(result.engines),
        "fallback_reason": result.fallback_reason,
    }
    if result.fallback_reason:
        data["code"] = "deep_fallback"
        data["reason_code"] = result.fallback_code
    _report(enabled, path_message(result), **data)
    if result.main_idea:
        _report(enabled, f"Ana fikir: {result.main_idea}", main_idea=result.main_idea)


def _suggest(
    folder: Path, args: argparse.Namespace, progress: bool = False
) -> SelectionResult | None:
    return session.suggest(
        folder,
        maximum=args.maximum,
        sensitivity=args.sensitivity or "balanced",
        deep=args.deep_analysis is not False,
        progress=lambda message: _report(progress, message, stage="suggest"),
    )


def _left_out(result: SelectionResult) -> list[str]:
    notes = []
    if result.over_limit:
        notes.append(
            f"Üst sınır nedeniyle {len(result.over_limit)} aday otomatik seçimin dışında kaldı."
        )
    if result.below_threshold:
        notes.append(
            f"Eşik altında {len(result.below_threshold)} aday incelemeye açık "
            "(--sensitivity generous ile görünür)."
        )
    return notes


def _estimate(intervals: list[Range]) -> float:
    """Estimated render seconds for clips that still need rendering."""
    return sum(
        (interval.end_ms - interval.start_ms) / 1000 * RENDER_FACTOR + RENDER_OVERHEAD_S
        for interval in intervals
    )


def _confirm(args: argparse.Namespace, pending: list[Range]) -> bool | None:
    """Ask before a long render. None means confirmation is required but absent."""
    seconds = _estimate(pending)
    if seconds <= RENDER_BUDGET_S or args.yes:
        return True
    params = dict(
        clips=len(pending),
        minutes=math.ceil(seconds / 60),
        limit=RENDER_BUDGET_S // 60,
    )
    text = message("render_budget", **params)
    if not args.json_progress and sys.stdin.isatty():
        answer = input(f"{text} Devam edilsin mi? [e/H] ").strip().casefold()
        return answer in {"e", "evet", "y", "yes"}
    _report(
        args.json_progress,
        f"{text} Onaylamak için --yes ekleyin ya da --max N ile sınır koyun. "
        "Adaylar projeye kaydedildi.",
        code="render_budget",
        estimate_s=round(seconds),
        minutes=params["minutes"],
        limit_min=params["limit"],
        clips=len(pending),
    )
    return None


def _title(result: SelectionResult, candidate: Candidate) -> str:
    detail = result.details.get(candidate.id)
    return detail.title if detail else candidate.first_sentence


def _permission(args: argparse.Namespace) -> Permission:
    return Permission(use=args.use_permission, demo=args.demo_permission)


def _report(enabled: bool, message: str, **data: object) -> None:
    print(
        json.dumps(dict(message=message, **data), ensure_ascii=False)
        if enabled
        else message,
        flush=True,
    )


def _audio(source: Path, number: int | None) -> tuple[MediaInfo, int | None]:
    """Resolve an audio ordinal without changing the container order."""
    info = probe(source.expanduser())
    index = info.audio_index
    if number is not None and info.audio_tracks:
        if number >= len(info.audio_tracks):
            raise ValueError(f"Geçersiz ses izi: {number}. {info.audio_summary(None)}")
        index = info.audio_tracks[number].index
    if len(info.audio_tracks) > 1:
        print(info.audio_summary(index), file=sys.stderr, flush=True)
    return info, index


def _transcribe(
    folder: Path,
    model: str,
    *,
    allow_language_mismatch: bool = False,
    json_progress: bool = False,
) -> Transcript:
    def report(event: asr.Progress) -> None:
        suffix = " (önbellekten)" if event.cached else ""
        _report(
            json_progress,
            f"Konuşma metne dökülüyor: bölüm {event.completed}/{event.total}{suffix}",
            completed=event.completed,
            total=event.total,
            stage="transcribe",
        )

    _report(json_progress, f"Konuşma metne dökülüyor ({model})", stage="transcribe")
    return asr.transcribe(
        folder,
        MLXWhisper(model),
        progress=report,
        allow_language_mismatch=allow_language_mismatch,
    )


def _auto(args: argparse.Namespace) -> int:
    progress = args.json_progress
    _report(progress, "Proje hazırlanıyor…", stage="project")
    info, index = _audio(args.source, args.audio_track)
    folder, resumed = session.initialize(
        args.source,
        _permission(args),
        section=args.section,
        output_dir=args.out,
        fresh=args.fresh,
        info=info,
        audio_index=index,
    )
    if resumed and asr.stale_transcript(folder, MLXWhisper):
        raise KlipperError("transcript_old")
    output = folder.parent
    label = "Proje (devam ediliyor)" if resumed else "Proje"
    _report(progress, f"{label}: {folder}", project=str(folder), stage="project")
    try:
        transcript = _transcribe(
            folder,
            args.model,
            allow_language_mismatch=args.allow_language_mismatch,
            json_progress=progress,
        )
    except store.ImmutableTranscriptError as exc:
        raise KlipperError("transcript_old") from exc
    count = sum(sentence.unreliable for sentence in transcript.sentences)
    total = len(transcript.sentences)
    if 10 * count > 3 * total:
        raise KlipperError("transcript_unreliable", count=count, total=total)
    _report(progress, "Adaylar değerlendiriliyor…", stage="suggest")
    result = _suggest(folder, args, progress)
    if result is None:
        raise KlipperError("transcript_failed")
    _report(progress, _settings(result))
    _path_report(progress, result)
    if not result.candidates:
        if progress:
            _report(
                True,
                "Uygun aday bulunamadı. 0 klip üretildi.",
                reasons=result.elimination_reasons,
                planned=0,
                reused=0,
                written=0,
                failed=0,
            )
        else:
            _empty(result.elimination_reasons)
        return 0
    candidates = result.candidates
    for note in _left_out(result):
        _report(progress, note)
    plan = _plan_exports(folder, candidates)
    pending = [
        job.edit.range
        for job in plan
        if job.edit is not None and job.done is None and job.error is None
    ]
    confirmed = _confirm(args, pending)
    if confirmed is None:
        return 1
    if not confirmed:
        print("Render yapılmadı. Adaylar projeye kaydedildi.")
        return 0
    rows = []
    reused = written = failed = 0
    for index, job in enumerate(plan, 1):
        candidate = job.candidate
        _report(
            progress,
            f"Aday {index}/{len(candidates)} için tam prova hazırlanıyor…",
            completed=index - 1,
            total=len(candidates),
            stage="render",
        )
        try:
            if job.error is not None:
                raise job.error
            project = session.select_edit(folder, candidate, expected_edit=job.edit)
            done = job.done
            if done is not None and not _reusable(folder, project, done):
                # The output changed after planning. Rendering it now would
                # bypass the render-budget confirmation, so stop this clip.
                raise KlipperError("output_changed")
            if done is not None:
                reused += 1
                _report(
                    progress,
                    f"Aday {index}: zaten dışa aktarılmış, atlanıyor.",
                    path=str(done),
                )
                rows.append(
                    (*_auto_row(index, candidate, job.edit, result.path), done.name)
                )
                continue
            target = dict(candidate=candidate.id, expected_revision=project.revision)
            proof = application.proof(folder, **target)
            application.approve(
                folder, proof.revision, mode="auto", candidate=candidate.id
            )
            exported = application.export(folder, **target)
        except _ERRORS as exc:
            failed += 1
            print(f"Aday {index}: {describe(exc).message}", file=sys.stderr)
            rows.append(
                (
                    *_auto_row(index, candidate, job.edit, result.path),
                    "Dışa aktarılamadı",
                )
            )
        else:
            written += 1
            if progress:
                _report(True, f"Aday {index}: {exported.path}", path=str(exported.path))
            rows.append(
                (
                    *_auto_row(index, candidate, job.edit, result.path),
                    Path(exported.path).name,
                )
            )
    counts = dict(
        planned=len(candidates), reused=reused, written=written, failed=failed
    )
    if progress:
        _report(
            True,
            f"Çıktı klasörü: {output}",
            completed=len(candidates),
            total=len(candidates),
            **counts,
            stage="render",
        )
        return int(bool(failed))
    _table(("Aday", "Zaman", "Güç", "Uyarılar", "Çıktı"), rows)
    print(
        f"{len(candidates)} klip: {written} yeni, {reused} önceden vardı, "
        f"{failed} başarısız."
    )
    print(f"Çıktı klasörü: {output}")
    print("Klipler otomatik onaylandı; paylaşmadan önce izleyin.")
    return int(bool(failed))


SOURCE_CHANGED = message("source_changed_late")
OUTPUT_CHANGED = message("output_changed")


def _reusable(folder: Path, project: Project, path: Path) -> bool:
    """Check an earlier output against the source and edit as they are now.

    The plan was made earlier; the source may have changed since. A changed
    source cannot be rendered under this project and raises a Turkish error.
    """
    if application.recipe.digest(folder / project.source.path) != (
        project.source_sha256
    ):
        raise KlipperError("source_changed_late")
    if not _output_exists(path):
        raise KlipperError("project_stale")
    try:
        receipt = json.loads(path.with_suffix(".json").read_bytes())
    except (OSError, ValueError):
        return False
    key = application.recipe.prepare(folder, project, verify_source=False).render_key
    # Check the source again: it may have changed while the key was computed.
    if application.recipe.digest(folder / project.source.path) != (
        project.source_sha256
    ):
        raise KlipperError("source_changed_late")
    return (
        isinstance(receipt, dict)
        and receipt.get("source_sha256") == project.source_sha256
        and receipt.get("render_key") == key
        and receipt.get("candidate_id") == project.edit.candidate_id
    )


def _output_exists(path: Path) -> bool:
    return all(path.with_suffix(ext).is_file() for ext in (".mp4", ".srt", ".json"))


def _receipts(folder: Path, project: Project) -> list[tuple[Path, dict]]:
    """Exports still present next to the project, with their JSON receipts."""
    found = []
    for record in reversed(project.exports):
        path = Path(record.path)
        if path.parent != folder.parent or not _output_exists(path):
            continue
        try:
            receipt = json.loads(path.with_suffix(".json").read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(receipt, dict) and receipt.get("render_key") == record.render_key:
            found.append((path, receipt))
    return found


@dataclass(frozen=True)
class _ExportJob:
    candidate: Candidate
    edit: Edit | None = None
    done: Path | None = None
    error: Exception | None = None


def _plan_exports(folder: Path, candidates: list[Candidate]) -> list[_ExportJob]:
    """Budget and reuse outputs against the same effective edit."""
    project = store.open_project(folder)
    receipts = _receipts(folder, project)
    plan = []
    for candidate in candidates:
        try:
            edit = session.candidate_edit(folder, project, candidate)
            validate_clip_duration(edit.range)
            previous = [
                (path, receipt)
                for path, receipt in receipts
                if receipt.get("candidate_id") == candidate.id
            ]
            done = None
            if previous:
                edited = project.model_copy(update={"edit": edit})
                key = application.recipe.prepare(folder, edited).render_key
                done = next(
                    (
                        path
                        for path, receipt in previous
                        if receipt["render_key"] == key
                    ),
                    None,
                )
        except _ERRORS as exc:
            plan.append(_ExportJob(candidate, error=exc))
        else:
            plan.append(_ExportJob(candidate, edit, done))
    return plan


def _bench(args: argparse.Namespace) -> int:
    with TemporaryDirectory(prefix="klipper-bench-") as temporary:
        start = perf_counter()
        info, index = _audio(args.source, args.audio_track)
        folder, _ = session.initialize(
            args.source,
            Permission(use=True, demo=False),
            output_dir=Path(temporary),
            info=info,
            audio_index=index,
        )
        _transcribe(
            folder, args.model, allow_language_mismatch=args.allow_language_mismatch
        )
        selecting = perf_counter()
        result = _suggest(folder, args)
        selection_s = perf_counter() - selecting
        elapsed = perf_counter() - start
        divisor = 1024**2 if sys.platform == "darwin" else 1024
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor
        child_peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / divisor
        if result is None:
            raise KlipperError("transcript_failed")
        print(
            f"Süre: {elapsed:.2f} sn | Seçim: {selection_s:.2f} sn "
            f"({PATH_LABELS.get(result.path, result.path)}) | Tepe RSS: {peak:.1f} MiB "
            f"| Alt süreç tepe RSS: {child_peak:.1f} MiB | Aday: {len(result.candidates)}"
        )
        if result.fallback_reason:
            _path_report(False, result)
        if not result.candidates:
            _empty(result.elimination_reasons)
    return 0


def _edit(folder: Path, args: argparse.Namespace) -> int:
    from klipper.application import editing

    if args.add_term:
        path = editing.add_term(args.add_term)
        _report(args.json_progress, f"Sözlüğe eklendi: {args.add_term} ({path})")
    changes = editing.Changes(
        style=args.style,
        start_ms=args.start,
        end_ms=args.end,
        start_words=args.start_word,
        end_words=args.end_word,
        snap=args.snap,
        replace=tuple(args.replace) if args.replace else None,
        cue=args.cue,
        text=args.text,
        split=args.split,
        split_at=args.split_at,
        merge=args.merge,
        reset_captions=args.reset_captions,
        layout=args.frame,
        crop_rect=args.crop,
        protected_regions=(
            tuple(args.protect)
            if args.protect
            else (() if args.clear_protect else None)
        ),
    )
    if changes == editing.Changes(snap=args.snap) and args.cue is None:
        state = editing.state(folder, args.candidate)
        if args.expect_revision not in (None, state.project.revision):
            raise KlipperError("project_stale")
    else:
        state = editing.apply(
            folder, args.candidate, changes, expected_revision=args.expect_revision
        )
        if not state.changed and not args.json_progress:
            print("Değişiklik yok.")
    edit = state.edit
    seconds = state.duration_ms / 1000
    summary = (
        f"Aday: {state.candidate.id} | Zaman: {_span(edit.range)} | "
        f"Süre: {seconds:.1f} sn {'✓' if state.duration_ok else '✗'} | "
        f"Revizyon: {state.project.revision} | "
        f"{'Onaylandı' if state.approved else 'Onay gerekli'}"
    )
    framing = state.framing
    frame = (
        "Sabit kırpma " + _rect_text(edit.crop_rect)
        if edit.crop_rect
        else "Sığdır (fit)"
    )
    if framing.fallback:
        frame += " → fit"
    frame_line = f"Kadraj: {frame} | Korunan bölge: {len(edit.protected_regions)}"
    if args.json_progress:
        _report(
            True,
            summary,
            frame=dict(
                requested=framing.requested,
                layout=framing.layout,
                crop_rect=edit.crop_rect.model_dump() if edit.crop_rect else None,
                protected_regions=[r.model_dump() for r in edit.protected_regions],
                fallback=framing.fallback,
                lower_third=framing.lower_third,
                caption_y=framing.anchor_y,
            ),
            candidate=state.candidate.id,
            revision=state.project.revision,
            changed=state.changed,
            approved=state.approved,
            range=edit.range.model_dump(),
            style=edit.style_id,
            manual_captions=state.manual,
            warnings=state.warnings(),
            cues=[
                dict(
                    range=cue.range.model_dump(),
                    text=cue.text,
                    overflow=cue.overflow,
                    fast=cue.fast,
                )
                for cue in state.cues
            ],
        )
        return 0
    print(summary)
    print(frame_line)
    for warning in state.warnings():
        print(f"⚠ {warning}")
    _table(
        ("#", "Zaman", "Durum", "Metin"),
        [
            (
                str(number),
                _span(cue.range),
                "✗ taşma" if cue.overflow else ("⚠ hız" if cue.fast else "✓"),
                cue.text.replace("\n", " / "),
            )
            for number, cue in enumerate(state.cues, 1)
        ],
    )
    return 0


def run(args: argparse.Namespace) -> int:
    """Run one project workflow command and report local errors."""
    try:
        return _run(args)
    except KeyboardInterrupt as exc:
        fail(args.command, exc)
        return 130
    except _ERRORS as exc:
        fail(args.command, exc)
        return 1


def _run(args: argparse.Namespace) -> int:
    if args.command == "init":
        info, index = _audio(args.source, args.audio_track)
        folder, _ = session.initialize(
            args.source,
            _permission(args),
            section=args.section,
            output_dir=args.out,
            fresh=args.fresh,
            info=info,
            audio_index=index,
        )
        print(folder)
        return 0
    if args.command == "auto":
        return _auto(args)
    if args.command == "bench":
        return _bench(args)
    folder = project_folder(args.project)
    if args.command == "suggest":
        result = _suggest(folder, args, args.json_progress)
        if result is None:
            fail(args.command, KlipperError("transcript_missing"))
            return 1
        available = store.open_project(folder).candidates
        if args.json_progress:
            _report(
                True,
                f"{len(result.candidates)} aday",
                reasons=result.elimination_reasons,
                maximum=result.maximum,
                sensitivity=result.sensitivity,
                selector=result.path,
                engines=list(result.engines),
                fallback_reason=result.fallback_reason,
                main_idea=result.main_idea,
                over_limit=len(result.over_limit),
                below_threshold=len(result.below_threshold),
                retained=len(available) - len(result.candidates),
            )
        else:
            print(_settings(result))
            _path_report(False, result)
            if not result.candidates:
                _empty(result.elimination_reasons)
            if available:
                _table(
                    ("Aday", "Zaman", "Güç", "Uyarılar", "Kimlik", "Başlık"),
                    [
                        (
                            *_row(index, candidate, result.path),
                            candidate.id,
                            _title(result, candidate),
                        )
                        for index, candidate in enumerate(available, 1)
                    ],
                )
            for note in _left_out(result):
                print(note)
    elif args.command == "edit":
        return _edit(folder, args)
    elif args.command == "review":
        result = session.review(
            folder,
            args.candidate,
            include_question=args.include_question,
            context_ms=args.context,
            position_ms=args.at,
            select_only=args.select_only,
            style=args.style,
            expected_revision=args.expect_revision,
        )
        if args.json_progress:
            # No "path" key: the desktop treats paths as finished clips.
            _report(
                True,
                f"Aday: {result.candidate.id} | Zaman: {_span(result.interval)}",
                candidate=result.candidate.id,
                revision=result.revision,
                range=result.interval.model_dump(),
                preview=str(result.path),
            )
            return 0
        print(f"Aday: {result.candidate.id} | Zaman: {_span(result.interval)}")
        print(f"Bağlam: {_span(result.context)}")
        print(
            f"Konum: {_time(result.position_ms)} | Önizlemedeki konum: {_time(result.position_ms - result.context.start_ms)}"
        )
        print(result.path)
    else:
        if args.total_min is not None and args.total_min < args.active_min:
            raise KlipperError("minutes_invalid")
        print(
            session.measure(
                folder,
                used=args.used == "yes",
                edits=args.edits,
                active_min=args.active_min,
                total_min=args.total_min,
                method=args.method,
                reference=args.candidate,
            )
        )
    return 0
