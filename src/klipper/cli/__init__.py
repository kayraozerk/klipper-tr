"""Command-line entry point for Klipper."""

import argparse
import json
import math
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from klipper.domain import Range
from klipper.errors import DOCTOR_TEXT, message
from klipper.media import MediaError
from klipper.media.doctor import CheckResult, doctor
from klipper.render import cut

from . import session
from .failure import fail


def _milliseconds(value: str) -> int:
    try:
        milliseconds = float(value) * 1000
    except ValueError as exc:
        raise argparse.ArgumentTypeError("saniye cinsinden bir süre girin") from exc
    if not math.isfinite(milliseconds) or milliseconds < 0:
        raise argparse.ArgumentTypeError("sıfır veya daha büyük bir saniye girin")
    return round(milliseconds)


def _deep_checks() -> tuple[list[CheckResult], dict[str, object]]:
    """Deep analysis readiness; missing models are a warning, never an error."""
    from klipper.selection import models

    reason = models.disabled_reason() or models.platform_reason()
    rows = models.status()
    memory = models.memory_gb()
    chosen = models.llm_for_memory(memory)
    checks = []
    for row in [] if reason else rows:
        if not row.selected:
            continue
        name = f"Model: {row.spec.label}"
        if row.installed:
            checks.append(CheckResult(name, "ok", row.detail))
        else:
            checks.append(
                CheckResult(
                    name,
                    "warning",
                    message(
                        "doctor_model_missing",
                        size=f"{row.spec.download_gb:.1f}".replace(".", ","),
                        license=row.spec.license,
                    ),
                    message("doctor_model_install"),
                )
            )
    if reason is None and chosen is None:
        reason = message("deep_memory", gb=f"{memory:.0f}")
    if reason is None and not all(r.installed for r in rows if r.selected):
        reason = message("doctor_deep_models_missing")
    if reason:
        checks.append(
            CheckResult(
                "Deep analysis",
                "warning",
                message("doctor_deep_unavailable", reason=reason),
                message("doctor_deep_fallback"),
            )
        )
    else:
        checks.append(CheckResult("Deep analysis", "ok", message("doctor_deep_ready")))
    data = {
        "available": reason is None,
        "reason": reason,
        "llm": chosen.model_id if chosen else None,
        "models": [
            {
                "model_id": r.spec.model_id,
                "revision": r.spec.revision,
                "role": r.spec.role,
                "installed": r.installed,
                "selected": r.selected,
                "download_gb": r.spec.download_gb,
                "license": r.spec.license,
            }
            for r in rows
        ],
    }
    return checks, data


def _download_models(json_progress: bool) -> int:
    """Explicit, interruptible download of the pinned deep-analysis models."""
    from klipper.selection import models

    def report(text: str, **data: object) -> None:
        print(
            json.dumps(dict(message=text, **data), ensure_ascii=False)
            if json_progress
            else text,
            flush=True,
        )

    chosen = models.llm_for_memory(models.memory_gb())
    problem = models.platform_problem() or (
        None if chosen is not None else models.memory_problem()
    )
    if problem is not None or chosen is None:
        report(
            message("deep_download_unavailable", reason=str(problem)),
            code="deep_download_unavailable",
            reason=problem.code if problem else None,
        )
        return 1
    try:
        for spec in (chosen, models.EMBEDDING):
            models.download(spec, progress=lambda m: report(m, model=spec.model_id))
    except KeyboardInterrupt:
        report(message("deep_download_cancelled"), code="deep_download_cancelled")
        return 130
    except models.DeepUnavailable as exc:
        report(str(exc), code=exc.code)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        report(
            message("deep_download_failed", problem=str(exc)),
            code="deep_download_failed",
        )
        return 1
    report(message("deep_download_ready"), code="deep_download_ready")
    return 0


def _run_doctor(json_progress: bool, download_models: bool = False) -> int:
    if download_models:
        return _download_models(json_progress)
    checks = doctor()
    deep_checks, deep = _deep_checks()
    if json_progress:
        from klipper.asr.adapters import DEFAULT_MODEL, MLXWhisper, offline
        from klipper.captions import load_style

        offline()
        try:
            MLXWhisper()
        except (OSError, ValueError, RuntimeError) as exc:
            model_error = str(exc)
        else:
            model_error = ""
        print(
            json.dumps(
                dict(
                    checks=[c.as_json() for c in checks],
                    model=DEFAULT_MODEL,
                    model_error=model_error,
                    offline=True,
                    font=load_style().font.path.is_file(),
                    deep_analysis=deep,
                    deep_checks=[c.as_json() for c in deep_checks],
                )
            )
        )
        return int(any(c.status == "error" for c in checks))
    checks = [*checks, *deep_checks]
    rows = [
        tuple(DOCTOR_TEXT[key] for key in ("check", "status", "detail", "solution"))
    ]
    rows.extend(
        (
            check.label,
            DOCTOR_TEXT[check.status],
            check.detail,
            check.solution or "—",
        )
        for check in checks
    )
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for row in rows:
        print(
            "  ".join(
                value.ljust(width) for value, width in zip(row, widths, strict=True)
            ).rstrip()
        )
    return int(any(check.status == "error" for check in checks))


def build_parser() -> argparse.ArgumentParser:
    """Build the command tree shared with the desktop tools panel."""
    parser = argparse.ArgumentParser(prog="klipper", description="Klipper command line")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('klipper-tr')}"
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("gui", help="Open the desktop application")
    doctor_parser = subcommands.add_parser(
        "doctor", help="Check the local media environment"
    )
    doctor_parser.add_argument(
        "--json-progress",
        action="store_true",
        help="Include local model and font checks in a JSON report",
    )
    doctor_parser.add_argument(
        "--download-models",
        action="store_true",
        help="Download the pinned deep-analysis models (online, about 5 GB)",
    )
    cut_parser = subcommands.add_parser("cut", help="Render a vertical fit MP4")
    cut_parser.set_defaults(command_parser=cut_parser)
    cut_parser.add_argument("source", type=Path, help="Local recording to cut")
    cut_parser.add_argument(
        "--start", type=_milliseconds, required=True, help="Start in seconds"
    )
    cut_parser.add_argument(
        "--end", type=_milliseconds, required=True, help="End in seconds"
    )
    cut_parser.add_argument(
        "--audio-track",
        type=int,
        default=0,
        help="Zero-based audio track number (default: 0)",
    )
    cut_parser.add_argument(
        "-o", "--output", type=Path, required=True, help="Destination MP4 file"
    )
    transcribe_parser = subcommands.add_parser(
        "transcribe", help="Transcribe a local project offline"
    )
    transcribe_parser.add_argument(
        "project", type=session.project, help="Project or output folder"
    )
    session.language_option(transcribe_parser)
    transcribe_parser.add_argument(
        "--force",
        action="store_true",
        help="Archive the current project and transcript, then reset transcript-dependent edits",
    )
    transcribe_parser.add_argument(
        "--json-progress",
        action="store_true",
        help="Emit one JSON object per progress update",
    )
    for command, description in (
        ("proof", "Render the current edit with burned-in captions"),
        ("approve", "Verify and approve a full proof"),
        ("export", "Copy the approved proof with SRT and JSON sidecars"),
    ):
        action = subcommands.add_parser(command, help=description)
        action.add_argument(
            "project", type=session.project, help="Project or output folder"
        )
        action.add_argument(
            "--candidate",
            help="Fail unless the current edit belongs to this candidate ID or row",
        )
        if command != "approve":
            action.add_argument(
                "--expect-revision",
                type=int,
                metavar="N",
                help="Fail unless the project is still at revision N",
            )
        if command == "proof":
            action.add_argument(
                "--quick", action="store_true", help="Render a 540x960 preview"
            )
        elif command == "approve":
            action.add_argument(
                "--revision",
                required=True,
                type=int,
                help="Project revision to approve (must be the current one)",
            )
        else:
            action.add_argument(
                "-o",
                "--output-dir",
                type=Path,
                help="Folder for the MP4, SRT and JSON files (default: the recording's output folder)",
            )
            action.add_argument(
                "--dry-run",
                action="store_true",
                help="Only print the MP4 path that export would use",
            )
    session.add_commands(subcommands)
    return parser


def main() -> int:
    """Parse Klipper's arguments and run the selected command."""
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "gui":
        from klipper.desktop import main as gui

        return gui()
    if args.command in session.COMMANDS:
        return session.run(args)
    if args.command in {"proof", "approve", "export"}:
        from klipper import application

        try:
            if args.command == "proof":
                result = application.proof(
                    args.project,
                    quick=args.quick,
                    candidate=args.candidate,
                    expected_revision=args.expect_revision,
                )
            elif args.command == "approve":
                result = application.approve(
                    args.project, args.revision, candidate=args.candidate
                )
            elif args.dry_run:
                print(application.export_target(args.project, args.output_dir))
                return 0
            else:
                result = application.export(
                    args.project,
                    args.output_dir,
                    candidate=args.candidate,
                    expected_revision=args.expect_revision,
                )
        except (OSError, ValueError, RuntimeError, MediaError) as exc:
            fail(args.command, exc)
            return 1
        print(result.model_dump_json())
        return 0
    if args.command == "doctor":
        return _run_doctor(args.json_progress, args.download_models)
    if args.command == "transcribe":
        from klipper.asr import Progress, transcribe

        def report(event: Progress) -> None:
            if args.json_progress:
                print(json.dumps(asdict(event)), flush=True)
            else:
                suffix = " (önbellekten)" if event.cached else ""
                print(f"Bölüm {event.completed}/{event.total}{suffix}", flush=True)

        try:
            transcribe(
                args.project,
                progress=report,
                force=args.force,
                allow_language_mismatch=args.allow_language_mismatch,
            )
        except KeyboardInterrupt as exc:
            fail(args.command, exc)
            return 130
        except (OSError, ValueError, RuntimeError, MediaError, ImportError) as exc:
            fail(args.command, exc)
            return 1
        return 0

    if args.start >= args.end:
        args.command_parser.error("--end, --start değerinden büyük olmalı")
    try:
        result = cut(
            args.source,
            Range(start_ms=args.start, end_ms=args.end),
            args.output,
            audio_index=args.audio_track,
        )
    except MediaError as exc:
        fail("cut", exc)
        return 1
    print(result)
    return 0
