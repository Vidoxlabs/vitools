"""The ``vitools`` command-line interface.

Subcommands: ``validate`` (M1 rules + optional ``--check-drift``), ``list``,
``sync`` (M2 generator), ``configs`` (M2 standalone configs / local
overrides), and the M3 set: ``new``, ``new-skill``, ``new-bundle``, ``bump``
(scaffolders), ``smoke`` (CLI + live MCP wire checks), and ``check`` (the
aggregate gate). Round-2 M3 adds ``clients`` (real pinned harness clients
against the generated files; needs network, isolated temp home). Exit codes:
0 success, 1 failed checks, 2 bad usage (argparse). Findings name the file,
the rule, and the fix.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vitools_core import __version__
from vitools_core.check import format_check_table, run_check
from vitools_core.clients import (
    format_clients_table,
    log_client_diagnostics,
    run_client_checks,
)
from vitools_core.errors import CommandError
from vitools_core.generator import (
    GenerationError,
    local_override_commands,
    standalone_configs,
    sync,
)
from vitools_core.generator import check_drift as detect_drift
from vitools_core.manifest import Unit, discover_skills, load_units, resolve_root
from vitools_core.scaffold import bump, new_bundle, new_skill, new_tool
from vitools_core.site_export import SiteExportError, export_site
from vitools_core.smoke import log_smoke_report, run_smoke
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
        "--extra",
        action="append",
        default=[],
        dest="extras",
        metavar="TOOL:EXTRA",
        help=(
            "include the named optional extra in the printed standalone configs "
            "(e.g. --extra yt-md:asr installs vitools-yt-md[asr]); repeatable"
        ),
    )
    configs_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    new_command = subparsers.add_parser(
        "new", help="scaffold a tool package and its companion skill"
    )
    new_command.add_argument("slug", help="tool slug (kebab-case)")
    new_command.add_argument("--display-name", required=True, dest="display_name")
    new_command.add_argument("--description", required=True)
    new_command.add_argument(
        "--with-mcp",
        action="store_true",
        dest="with_mcp",
        help="also scaffold the MCP server entrypoint (mcp>=2.2.0,<3.0.0)",
    )
    new_command.add_argument(
        "--with-cli",
        action="store_true",
        dest="with_cli",
        help="also scaffold the CLI entrypoint",
    )
    new_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    new_skill_command = subparsers.add_parser(
        "new-skill", help="scaffold a skill and link it to its owner"
    )
    new_skill_command.add_argument("slug", help="skill slug (kebab-case)")
    new_skill_command.add_argument(
        "--into", required=True, dest="into", help="owning tool or bundle slug"
    )
    new_skill_command.add_argument("--description", required=True)
    new_skill_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    new_bundle_command = subparsers.add_parser("new-bundle", help="scaffold a skills-only bundle")
    new_bundle_command.add_argument("slug", help="bundle slug (kebab-case)")
    new_bundle_command.add_argument("--display-name", required=True, dest="display_name")
    new_bundle_command.add_argument("--description", required=True)
    new_bundle_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    bump_command = subparsers.add_parser(
        "bump", help="bump every authored version field and git_ref together"
    )
    bump_command.add_argument("slug", help="tool or bundle slug")
    bump_command.add_argument("version", help="new semver version (must be greater)")
    bump_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    smoke_command = subparsers.add_parser("smoke", help="run CLI and live MCP wire smoke checks")
    smoke_command.add_argument(
        "tool", nargs="?", default=None, help="tool or bundle slug (or use --all)"
    )
    smoke_command.add_argument(
        "--all",
        action="store_true",
        dest="all_units",
        help="smoke every unit (bundles are skipped as skills-only)",
    )
    smoke_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    check_command = subparsers.add_parser(
        "check", help="run every gate (ruff, mypy, pytest, validate, drift, smoke)"
    )
    check_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    clients_command = subparsers.add_parser(
        "clients",
        help=(
            "run the pinned real harness clients against the generated files "
            "(NEEDS network; separate from the offline `vitools check`)"
        ),
        description=(
            "Run each pinned client (versions pinned in clients.toml) against the "
            "REAL generated files in an isolated temporary home — no sign-in, no "
            "API key, no token; the user's real config folders are never touched. "
            "Unlike `vitools check` (fully offline: lint, types, tests, validate, "
            "drift, smoke), this command downloads the pinned client packages from "
            "their official registries, so CI runs it in a separate `clients` job. "
            "Exit 0 when no available client failed, 1 when any available client "
            "failed, 2 on bad usage. Clients that cannot run here report "
            "'not available' (not a failure)."
        ),
    )
    clients_command.add_argument(
        "--client",
        default=None,
        metavar="ID",
        help="run only this client id (default: every client pinned in clients.toml)",
    )
    clients_command.add_argument(
        "--root", type=Path, default=None, help="repository root (default: cwd)"
    )

    site_command = subparsers.add_parser("site", help="export website content bundle")
    site_subparsers = site_command.add_subparsers(dest="site_command", required=True)
    site_export_command = site_subparsers.add_parser(
        "export",
        help="export validated guides, visuals, metadata, and allow-listed files",
    )
    site_export_command.add_argument(
        "--out", required=True, type=Path, help="output directory (new or empty)"
    )
    site_export_command.add_argument(
        "--visibility",
        choices=("private", "public"),
        default="private",
        help="repository visibility mode (default: private; private exports no files/)",
    )
    site_export_command.add_argument(
        "--allow-dirty",
        action="store_true",
        dest="allow_dirty",
        help="allow exporting a dirty tree (marks index.json draft=true)",
    )
    site_export_command.add_argument(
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
        return _cmd_configs(args.root, local=args.local, extras=args.extras)
    if args.command == "new":
        return _cmd_new(
            args.root,
            args.slug,
            args.display_name,
            args.description,
            with_mcp=args.with_mcp,
            with_cli=args.with_cli,
        )
    if args.command == "new-skill":
        return _cmd_new_skill(args.root, args.slug, args.into, args.description)
    if args.command == "new-bundle":
        return _cmd_new_bundle(args.root, args.slug, args.display_name, args.description)
    if args.command == "bump":
        return _cmd_bump(args.root, args.slug, args.version)
    if args.command == "smoke":
        return _cmd_smoke(args.root, args.tool, all_units=args.all_units)
    if args.command == "check":
        return _cmd_check(args.root)
    if args.command == "clients":
        return _cmd_clients(args.root, client=args.client)
    if args.command == "site" and args.site_command == "export":
        return _cmd_site_export(
            args.root,
            args.out,
            visibility=args.visibility,
            allow_dirty=args.allow_dirty,
        )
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
    drift_count = 0
    if check_drift:
        try:
            drift = detect_drift(report.root)
        except GenerationError as exc:
            print(f"ERROR [drift] {exc}", file=sys.stderr)
            return 1
        if not drift.ok:
            drift_failed = True
            drift_count = len(drift.drifted) + len(drift.unexpected)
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
    print(
        f"FAILED: {error_count} error(s), {warning_count} warning(s), {drift_count} drifted file(s)"
    )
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


def _parse_extra_specs(specs: list[str]) -> dict[str, str]:
    """Parse repeatable ``--extra TOOL:EXTRA`` specs into a slug -> extras map.

    Repeating a tool is allowed and preserves first-seen order; the resulting
    comma-separated PEP 508 extra list is understood by every adapter.  The
    single-extra form remains byte-identical.  Malformed specs still raise
    :class:`CommandError` (exit code 2).
    """
    parsed: dict[str, list[str]] = {}
    for spec in specs:
        slug, separator, extra = spec.partition(":")
        if not separator or not slug.strip() or not extra.strip() or ":" in extra:
            raise CommandError(
                f"malformed --extra {spec!r}; expected the form TOOL:EXTRA "
                "(for example --extra yt-md:asr)",
                code=2,
            )
        slug, extra = slug.strip(), extra.strip()
        names = [name.strip() for name in extra.split(",")]
        if any(not name for name in names):
            raise CommandError(
                f"malformed --extra {spec!r}; extra names must be non-empty",
                code=2,
            )
        selected = parsed.setdefault(slug, [])
        for name in names:
            if name not in selected:
                selected.append(name)
    return {slug: ",".join(names) for slug, names in parsed.items()}


def _cmd_configs(root: Path | None, *, local: bool, extras: list[str]) -> int:
    if local and extras:
        print(
            "error: --extra cannot be combined with --local (local overrides run "
            "uncommitted code and take no install extra)",
            file=sys.stderr,
        )
        return 2
    try:
        extra_map = _parse_extra_specs(extras)
        if local:
            commands = local_override_commands(root)
            print("# Local development overrides (run uncommitted code; RFC 1.3).")
            print("# These print only; nothing is written to user config folders.")
            for command in commands:
                print(command)
            return 0
        configs = standalone_configs(root, extra_map or None)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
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
        return path.relative_to(root).as_posix()  # stable across OSes
    except ValueError:
        return path.as_posix()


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


# ---------------------------------------------------------------------------
# M3 commands
# ---------------------------------------------------------------------------


def _report_created(paths: list[Path]) -> None:
    for path in paths:
        print(f"created {path}")


def _cmd_new(
    root: Path | None,
    slug: str,
    display_name: str,
    description: str,
    *,
    with_mcp: bool,
    with_cli: bool,
) -> int:
    try:
        created = new_tool(
            root, slug, display_name, description, with_mcp=with_mcp, with_cli=with_cli
        )
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    _report_created(created)
    return 0


def _cmd_new_skill(root: Path | None, slug: str, into: str, description: str) -> int:
    try:
        created, updated = new_skill(root, slug, into, description)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    _report_created(created)
    for path in updated:
        # The owner manifest already exists and is appended to, not created
        # (round-2 M5 newcomer finding: "created <existing manifest>" read as
        # a possible overwrite).
        print(f"updated {path}")
    return 0


def _cmd_new_bundle(root: Path | None, slug: str, display_name: str, description: str) -> int:
    try:
        created = new_bundle(root, slug, display_name, description)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    _report_created(created)
    return 0


def _cmd_bump(root: Path | None, slug: str, version: str) -> int:
    try:
        changed = bump(root, slug, version)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    for path in changed:
        print(f"updated {path}")
    print("re-ran vitools sync to keep generated files consistent")
    return 0


def _cmd_smoke(root: Path | None, tool: str | None, *, all_units: bool) -> int:
    if tool is not None and all_units:
        print("error: pass a tool slug OR --all, not both (rule: smoke-usage)", file=sys.stderr)
        return 2
    try:
        report = run_smoke(root, slug=tool, all_units=all_units)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    log_smoke_report(report)
    if report.ok:
        print("smoke: OK")
        return 0
    print("smoke: FAILED", file=sys.stderr)
    return 1


def _cmd_check(root: Path | None) -> int:
    report = run_check(root)
    print(format_check_table(report))
    return 0 if report.ok else 1


def _cmd_clients(root: Path | None, *, client: str | None) -> int:
    try:
        report = run_client_checks(root, only=client)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    print(format_clients_table(report))
    log_client_diagnostics(report)
    return 0 if report.ok else 1


def _cmd_site_export(
    root: Path | None,
    out: Path,
    *,
    visibility: str,
    allow_dirty: bool,
) -> int:
    try:
        result = export_site(root, out, visibility=visibility, allow_dirty=allow_dirty)
    except SiteExportError as exc:
        print(f"ERROR [site-export] {exc}", file=sys.stderr)
        return exc.code
    draft_note = " draft=true" if result.draft else ""
    print(
        f"site export: commit={result.source_commit[:7]} visibility={result.visibility}"
        f"{draft_note} guides={result.exported_guides} visuals={result.exported_visuals} "
        f"source_files={result.exported_source_files} total_files={result.exported_files}"
    )
    return 0
