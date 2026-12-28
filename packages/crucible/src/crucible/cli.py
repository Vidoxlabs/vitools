"""The ``crucible`` command-line interface (M1 foundation).

Subcommands: ``doctor`` (real, offline) plus the milestone-gated stubs
``session``, ``search``, ``fetch``, ``enrich``, ``corpus``, ``claim``,
``trial`` (M2-M4 wire their bodies; in M1 they fail cleanly with
``CRUCIBLE_NOT_IMPLEMENTED``, exit 3). Plus ``--version`` / ``--help``.

Exit codes per errors.py (0 success, 1 internal error, 2 usage, 3 not
implemented, 5 doctor failed). All logging/diagnostics go to stderr;
stdout carries only command output (deterministic JSON envelopes with
``--json`` or the human-readable summary).

Module level imports are stdlib-only (plus crucible.errors, which is
stdlib-only too) so ``crucible --version`` and ``crucible --help`` work
even in a bare ``--no-deps`` install; pydantic and the doctor are imported
lazily inside ``main`` after argument parsing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from crucible import __version__
from crucible.errors import EXIT_CODE_INTERNAL, CrucibleError

#: Milestone-gated subcommands whose bodies land in M2-M4. In M1 each fails
#: cleanly with CRUCIBLE_NOT_IMPLEMENTED (exit 3).
STUB_SUBCOMMANDS: tuple[str, ...] = (
    "session",
    "search",
    "fetch",
    "enrich",
    "corpus",
    "claim",
    "trial",
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crucible",
        description=(
            "Zero-daemon deep-research blackboard, multi-provider evidence "
            "retrieval, A-RAG corpus, and sandboxed technique trial runner."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    doctor = subparsers.add_parser("doctor", help="report offline environment readiness")
    doctor.add_argument(
        "--root",
        default=None,
        help="session root (default: resolved from cwd, honoring CRUCIBLE_ROOT)",
    )
    doctor.add_argument("--json", action="store_true", help="emit the report as JSON")

    for name in STUB_SUBCOMMANDS:
        stub = subparsers.add_parser(name, help=f"{name} (not implemented in M1)")
        stub.add_argument("--json", action="store_true", help="emit the result as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command == "doctor":
            # Lazy import: pydantic loads only after parsing, so --version and
            # --help stay fast and dependency-light.
            from crucible.doctor import report_summary, run_doctor

            root = Path(args.root).expanduser() if args.root else None
            report = run_doctor(root=root)
            if args.json:
                # Deterministic envelope: sorted keys, fixed indent.
                print(json.dumps(report.model_dump(), indent=2, sort_keys=True, ensure_ascii=False))
            else:
                print(report_summary(report))
            if report.healthy:
                return 0
            raise CrucibleError.doctor_failed(
                "one or more offline environment checks failed; see the report"
            )
        raise CrucibleError.not_implemented(
            f"crucible {args.command} is not implemented in M1; "
            "the command body lands in a later milestone"
        )
    except CrucibleError as exc:
        print(f"error [{exc.code}] {exc.message}", file=sys.stderr)
        print(f"remediation: {exc.remediation}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # top-level internal error boundary
        print(f"internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return EXIT_CODE_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
