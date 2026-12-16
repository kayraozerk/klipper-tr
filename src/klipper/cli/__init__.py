"""Command-line entry point for Klipper."""

import argparse
import json
import math
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from klipper.domain import Range
from klipper.media import MediaError
from klipper.media.doctor import doctor
from klipper.render import cut

from . import session


def _milliseconds(value: str) -> int:
    try:
        milliseconds = float(value) * 1000
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a time in seconds") from exc
    if not math.isfinite(milliseconds) or milliseconds < 0:
        raise argparse.ArgumentTypeError("expected finite, non-negative seconds")
    return round(milliseconds)


def _run_doctor(json_progress: bool) -> int:
    checks = doctor()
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
                    checks=[asdict(c) for c in checks],
                    model=DEFAULT_MODEL,
                    model_error=model_error,
                    offline=True,
                    font=load_style().font.path.is_file(),
                )
            )
        )
        return int(any(c.status == "error" for c in checks))
    rows = [("Check", "Status", "Details", "Solution")]
    rows.extend(
        (check.name, check.status.upper(), check.detail, check.solution or "—")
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


def _message(exc: BaseException) -> str:
    """Turn a held lock (errno 35 on macOS, 11 on Linux) into a Turkish hint."""
    if isinstance(exc, BlockingIOError):
        from klipper.store import busy_message

        return busy_message(exc.filename)
    return str(exc)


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
            print(f"klipper {args.command}: {_message(exc)}", file=sys.stderr)
            return 1
        print(result.model_dump_json())
        return 0
    if args.command == "doctor":
        return _run_doctor(args.json_progress)
    if args.command == "transcribe":
        from klipper.asr import Progress, transcribe

        def report(event: Progress) -> None:
            if args.json_progress:
                print(json.dumps(asdict(event)), flush=True)
            else:
                suffix = " (cached)" if event.cached else ""
                print(f"Core {event.completed}/{event.total}{suffix}", flush=True)

        try:
            transcribe(
                args.project,
                progress=report,
                force=args.force,
                allow_language_mismatch=args.allow_language_mismatch,
            )
        except KeyboardInterrupt:
            print("Interrupted. Run the same command to resume.", file=sys.stderr)
            return 130
        except (OSError, ValueError, RuntimeError, MediaError, ImportError) as exc:
            print(f"Transcription failed: {_message(exc)}", file=sys.stderr)
            return 1
        return 0

    if args.start >= args.end:
        args.command_parser.error(
            "--end must be greater than --start at millisecond precision"
        )
    try:
        result = cut(
            args.source,
            Range(start_ms=args.start, end_ms=args.end),
            args.output,
            audio_index=args.audio_track,
        )
    except MediaError as exc:
        print(f"klipper cut: {exc}", file=sys.stderr)
        return 1
    print(result)
    return 0
