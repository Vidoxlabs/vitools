"""Thin CI verification wrapper for ViTools.

Runs the M1 gate — ``uv run vitools validate --strict`` — and exits with the
same code. Later milestones extend this wrapper: the drift gate
(``--check-drift``) is added by M2 once the generator exists, and the smoke
gate by M3; see docs/decisions.md. Subprocess calls always use argument lists
(never ``shell=True``) and always set a timeout.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

COMMANDS: list[list[str]] = [
    ["uv", "run", "vitools", "validate", "--strict"],
]

TIMEOUT_SECONDS = 300


def main() -> int:
    """Run each gate command in order; exit with the first non-zero code."""
    root = Path(__file__).resolve().parent.parent
    for command in COMMANDS:
        completed = subprocess.run(
            command,
            cwd=root,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        if completed.returncode != 0:
            return completed.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
