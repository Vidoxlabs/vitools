"""Good fake CLI for the smoke tests: --help and --version exit 0."""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    """Exit 0 for --help/--version, 2 for anything else."""
    if argv in (["--help"], ["--version"]):
        print(f"good-cli {argv[0]}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
