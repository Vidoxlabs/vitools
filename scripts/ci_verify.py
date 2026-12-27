"""Thin CI verification wrapper for ViTools.

Runs the aggregate M3 gate — ``uv run vitools check`` (ruff, ruff format,
mypy, pytest, validate --strict, drift, smoke --all in one pass/fail table) —
and exits with the same code. The individual M1/M2 steps remain in
.github/workflows/ci.yml for per-step granularity; this wrapper runs the
aggregate gate (decision recorded in docs/decisions.md). Subprocess calls
always use argument lists (never ``shell=True``) and always set a timeout.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

COMMANDS: list[list[str]] = [
    ["uv", "run", "vitools", "check"],
]

TIMEOUT_SECONDS = 900


def main() -> int:
    """Run each gate command in order; exit with the first non-zero code."""
    root = Path(__file__).resolve().parent.parent
    for command in COMMANDS:
        try:
            completed = subprocess.run(
                command,
                cwd=root,
                timeout=TIMEOUT_SECONDS,
                check=False,
                # Detach stdin: the gate child must never inherit the caller's
                # stdin (round-2 Task 2, pattern b).
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            # A clean message + exit 1, never a raw traceback.
            print(
                f"ci_verify: command timed out after {TIMEOUT_SECONDS}s: {' '.join(command)}",
                file=sys.stderr,
            )
            return 1
        if completed.returncode != 0:
            return completed.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
