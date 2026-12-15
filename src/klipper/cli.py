"""Command-line entry point for Klipper."""

import argparse
from importlib.metadata import version

from .media.doctor import doctor


def main() -> int:
    """Parse Klipper's arguments and run the selected command."""
    parser = argparse.ArgumentParser(prog="klipper", description="Klipper command line")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('klipper-tr')}"
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("doctor", help="Check the local media environment")
    parser.parse_args()
    checks = doctor()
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
