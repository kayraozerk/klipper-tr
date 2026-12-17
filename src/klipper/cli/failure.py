"""Print coded failures: Turkish text for people, one JSON line for the desktop."""

import os
import sys

from klipper import errors

# The desktop sets this so the last stderr line carries the error code.
EVENTS = "KLIPPER_ERROR_EVENTS"
# Codes whose catalogue text points at the log for the technical detail.
_DETAILED = {"media_failed", "audio_extract", "invalid_video", "save_failed"}


def fail(command: str | None, exc: BaseException) -> errors.Described:
    """Report ``exc`` on stderr and return its description."""
    described = errors.describe(exc)
    prefix = f"klipper {command}: " if command else ""
    print(prefix + described.message, file=sys.stderr, flush=True)
    if described.detail and described.code in _DETAILED:
        print(f"Ayrıntı: {described.detail}", file=sys.stderr, flush=True)
    if os.getenv(EVENTS):
        print(described.event(), file=sys.stderr, flush=True)
    return described
