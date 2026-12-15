"""Command-line entry point for Klipper."""

import argparse
from importlib.metadata import version


def main() -> None:
    """Parse Klipper's command-line arguments."""
    parser = argparse.ArgumentParser(prog="klipper", description="Klipper command line")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('klipper-tr')}"
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("doctor", help="Check the local environment (placeholder)")
    parser.parse_args()
