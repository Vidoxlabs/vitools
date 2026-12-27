"""The ``vitools`` command-line interface.

Subcommands: ``validate`` (M1 rules + optional ``--check-drift``), ``list``,
``sync`` (M2 generator), and ``configs`` (M2 standalone configs / local
overrides). Exit codes: 0 success, 1 failed checks, 2 bad usage (argparse).
Findings name the file, the rule, and the fix.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vitools_core import __version__
from vitools_core.generator import (
    GenerationError,
    local_override_commands,
    standalone_configs,
    sync,
)
from vitools_core.generator import check_drift as detect_drift
from vitools_core.manifest import Unit, discover_skills, load_units, resolve_root
from vitools_core.validator import run_validation


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vitools", description="ViTools maintainer CLI")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate the repository")
    validate.add_argument(
        "--strict",
        action="store_true",
        help="also flag reserved values and second-person skill prose as errors",
    )
    validate.add_argument(
        "--check-drift",
        action="store_true",
        dest="check_drift",
        help="recompute generated output in memory and fail on any drift (correction 22)",
    )
    validate.add_argument("--root", type=Path, default=None, help="repository root (default: cwd)")

    list_command = subparsers.add_parser("list", help="list tools, bundles, and skills")
    list_command.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit JSON instead of a table",
    )
    list_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    sync_command = subparsers.add_parser("sync", help="regenerate all generated harness files")
    sync_command.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="compute everything and print what would change without writing",
    )
    sync_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    configs_command = subparsers.add_parser(
        "configs", help="print the standalone MCP client configs"
    )
    configs_command.add_argument(
        "--local",
        action="store_true",
        dest="local",
        help="print overrides that run uncommitted local code instead of the configs",
    )
    configs_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entrypoint for the ``vitools`` command; returns the exit code."""
    args = _build_parser().parse_args(argv)
    if args.command == "validate":
        return _cmd_validate(args.root, strict=args.strict, check_drift=args.check_drift)
    if args.command == "list":
        return _cmd_list(args.root, as_json=args.as_json)
    if args.command == "sync":
        return _cmd_sync(args.root, dry_run=args.dry_run)
    if args.command == "configs":
        return _cmd_configs(args.root, local=args.local)
    return 2  # unreachable: argparse requires a known subcommand


def _cmd_validate(root: Path | None, *, strict: bool, check_drift: bool) -> int:
    report = run_validation(root, strict=strict)
    mode = "--strict " if strict else ""
    print(f"vitools validate {mode}({report.root})")
    for finding in report.findings:
        print(finding.format())
    error_count = len(report.errors)
    warning_count = len(report.warnings)

    drift_failed = False
    if check_drift:
        try:
            drift = detect_drift(report.root)
        except GenerationError as exc:
            print(f"ERROR [drift] {exc}", file=sys.stderr)
            return 1
        if not drift.ok:
            drift_failed = True
            for path in drift.drifted:
                print(
                    f"DRIFT [check-drift] {path}: generated file differs from disk "
                    "(fix: run `uv run vitools sync`)"
                )
            for path in drift.unexpected:
                print(
                    f"DRIFT [check-drift] {path}: unexpected file in a generated "
                    "folder (fix: run `uv run vitools sync` or remove it)"
                )

    if report.ok and not drift_failed:
        print(f"OK: 0 errors, {warning_count} warning(s)")
        return 0
    print(f"FAILED: {error_count} error(s), {warning_count} warning(s)")
    return 1


def _cmd_sync(root: Path | None, *, dry_run: bool) -> int:
    try:
        result = sync(root, dry_run=dry_run)
    except GenerationError as exc:
        print(f"ERROR [sync] {exc}", file=sys.stderr)
        return 1
    prefix = "would write" if dry_run else "wrote"
    for path in result.written:
        print(f"{prefix} {path}")
    for path in result.removed:
        action = "would remove" if dry_run else "removed"
        print(f"{action} {path}")
    mode = " (dry-run)" if dry_run else ""
    print(
        f"sync{mode}: {len(result.written)} written, "
        f"{len(result.unchanged)} unchanged, {len(result.removed)} removed"
    )
    return 0


def _cmd_configs(root: Path | None, *, local: bool) -> int:
    try:
        if local:
            commands = local_override_commands(root)
            print("# Local development overrides (run uncommitted code; RFC 1.3).")
            print("# These print only; nothing is written to user config folders.")
            for command in commands:
                print(command)
            return 0
        configs = standalone_configs(root)
    except GenerationError as exc:
        print(f"ERROR [configs] {exc}", file=sys.stderr)
        return 1
    for path in sorted(configs):
        print(f"# --- {path} ---")
        sys.stdout.write(configs[path].decode("utf-8"))
        print()
    return 0


def _unit_payload(unit: Unit) -> dict[str, object]:
    return {
        "slug": unit.slug,
        "version": unit.version,
        "display_name": unit.display_name,
        "description": unit.description,
        "adapters": list(unit.adapter_targets),
        "skills": [{"name": ref.name, "path": ref.path, "role": ref.role} for ref in unit.skills],
    }


def _cmd_list(root: Path | None, *, as_json: bool) -> int:
    resolved = resolve_root(root)
    units, errors = load_units(resolved)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    skills = discover_skills(resolved)
    claimed_by: dict[str, str] = {}
    for unit in units:
        for ref in unit.skills:
            claimed_by.setdefault(ref.name, unit.slug)

    tool_units = [unit for unit in units if unit.kind == "tool"]
    bundle_units = [unit for unit in units if unit.kind == "bundle"]

    if as_json:
        payload = {
            "tools": [_unit_payload(unit) for unit in tool_units],
            "bundles": [_unit_payload(unit) for unit in bundle_units],
            "skills": [
                {
                    "name": doc.dir_name,
                    "path": _rel(resolved, doc.path.parent),
                    "claimed_by": claimed_by.get(doc.dir_name),
                }
                for doc in skills
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0

    _print_section(
        "Tools",
        ["SLUG", "VERSION", "DISPLAY NAME", "ADAPTERS"],
        [_unit_row(unit) for unit in tool_units],
    )
    _print_section(
        "Bundles",
        ["SLUG", "VERSION", "DISPLAY NAME", "ADAPTERS"],
        [_unit_row(unit) for unit in bundle_units],
    )
    _print_section(
        "Skills",
        ["NAME", "PATH", "CLAIMED BY"],
        [
            [
                doc.dir_name,
                _rel(resolved, doc.path.parent),
                claimed_by.get(doc.dir_name) or "(unclaimed)",
            ]
            for doc in skills
        ],
    )
    return 0


def _unit_row(unit: Unit) -> list[str]:
    return [
        unit.slug,
        unit.version,
        unit.display_name,
        ", ".join(unit.adapter_targets),
    ]


def _rel(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _print_section(title: str, headers: list[str], rows: list[list[str]]) -> None:
    print(f"{title} ({len(rows)}):")
    if not rows:
        print("  (none)")
        return
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    print("  " + "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    for row in rows:
        print("  " + "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
