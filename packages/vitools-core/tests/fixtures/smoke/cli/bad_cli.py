"""Bad fake CLI for the smoke tests: --help exits 1 (broken CLI)."""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    """Exit 1 for --help, 0 for --version."""
    if argv == ["--help"]:
        print("usage error: broken cli", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
