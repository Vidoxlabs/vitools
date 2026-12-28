"""Command-line interface for visceral.

WO-V0 stub: the entry point resolves so packaging and manifest checks pass.
WO-V1 replaces this module with the real orchestrator CLI.
"""

from __future__ import annotations

import argparse

from visceral import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the ``visceral`` command and return the exit code."""
    parser = argparse.ArgumentParser(prog="visceral")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
