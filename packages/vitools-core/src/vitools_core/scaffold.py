"""Scaffolders for ViTools units (``vitools new`` / ``new-skill`` / ``new-bundle`` / ``bump``).

Every scaffolder builds its output in memory first, validates the manifest
text against the bundled JSON Schemas and the skill text against the strict
skill rules, and only then writes files. No scaffolder ever overwrites an
existing path: a collision fails with exit 1 naming the path. Bad usage
(unknown slug, malformed version, rule-violating input) fails with exit 2.

The 512x512 PNG logos are encoded with the pure-stdlib writer in
``vitools_core.png`` (``struct`` + ``zlib``); no imaging dependency is added.
The antigravity variant carries
~10% transparent padding (correction: Antigravity masks icons).

TOML edits (``new-skill`` append, ``bump`` version fields) are deliberate
text manipulations — no TOML writer dependency is added — and every edit is
re-parsed and schema-validated in memory before it reaches disk. Edited files
are written via a temp file + rename (correction 24 pattern).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

from vitools_core.errors import CommandError
from vitools_core.generator import GenerationError, sync
from vitools_core.manifest import (
    ManifestError,
    Unit,
    load_catalog,
    load_units,
    resolve_root,
    validate_against_schema,
)
from vitools_core.png import encode_png_rgba
from vitools_core.validator import (
    MAX_DESCRIPTION_CHARS,
    SECOND_PERSON_RE,
    SKILL_NAME_RE,
)

SLUG_MAX_CHARS = 64
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
# Antigravity displayName rule (schemas/vitool.schema.json): no forbidden
# prefix and no forbidden suffix.
ANTIGRAVITY_DISPLAY_RE = re.compile(r"^(Antigravity|Gemini|Claude|Cursor)\b|\b(Plugin|MCP)$")

ALL_TARGETS: tuple[str, ...] = (
    "claude-code",
    "codex",
    "cursor",
    "mistral-vibe",
    "antigravity",
    "opencode",
    "agent-plugins",
    "skills-sh",
)

SCAFFOLD_VERSION = "0.1.0"
BRAND_COLOR = "#1A73E8"
_BRAND_RGB = (0x1A, 0x73, 0xE8)
_LOGO_SIZE = 512
# ~10% transparent padding on the antigravity variant (51/512 = 9.96%).
_ANTIGRAVITY_PAD = 51

_MAX_SHORT_DESCRIPTION = 125
_MAX_DISPLAY_NAME = 80


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def _check_slug(slug: str) -> None:
    if not slug or len(slug) > SLUG_MAX_CHARS or SKILL_NAME_RE.fullmatch(slug) is None:
        raise CommandError(
            f"invalid slug {slug!r} (rule: slug-pattern; fix: use 1-64 chars matching "
            "^[a-z0-9]+(-[a-z0-9]+)*$)",
            code=2,
        )


def _check_single_line(value: str, *, field: str) -> None:
    if "\n" in value or "\r" in value:
        raise CommandError(
            f"{field} must be a single line (rule: single-line-input; fix: remove the line break)",
            code=2,
        )


def _check_display_name(display_name: str) -> None:
    _check_single_line(display_name, field="display name")
    if not 2 <= len(display_name) <= _MAX_DISPLAY_NAME:
        raise CommandError(
            f"display name must be 2-{_MAX_DISPLAY_NAME} chars (rule: display-name-length; "
            f"fix: shorten {display_name!r})",
            code=2,
        )
    if ANTIGRAVITY_DISPLAY_RE.search(display_name):
        raise CommandError(
            f"display name {display_name!r} matches the Antigravity forbidden "
            "prefix/suffix rule (rule: display-name-antigravity; fix: do not start with "
            "Antigravity/Gemini/Claude/Cursor and do not end with Plugin/MCP)",
            code=2,
        )
    if '"' in display_name:
        raise CommandError(
            "display name must not contain a double quote (rule: display-name-charset; "
            "fix: remove the quote; it is embedded in generated Python code)",
            code=2,
        )
    if SECOND_PERSON_RE.search(display_name):
        raise CommandError(
            f"display name {display_name!r} contains a second-person pronoun (rule: "
            "skill-second-person; fix: rename; the name appears in skill prose)",
            code=2,
        )


def _check_description(description: str, *, field: str = "description") -> None:
    _check_single_line(description, field=field)
    if not 10 <= len(description) <= MAX_DESCRIPTION_CHARS:
        raise CommandError(
            f"{field} must be 10-{MAX_DESCRIPTION_CHARS} chars (rule: description-length; "
            f"fix: adjust {field} length, currently {len(description)})",
            code=2,
        )
    if SECOND_PERSON_RE.search(description):
        match = SECOND_PERSON_RE.search(description)
        assert match is not None
        raise CommandError(
            f"{field} contains second-person pronoun {match.group(0)!r} (rule: "
            "skill-second-person; fix: rewrite in third person; strict validation "
            "rejects second-person skill prose)",
            code=2,
        )


def _semver_key(version: str) -> tuple[int, int, int, int, tuple[tuple[int, int, str], ...]]:
    """Return a comparable key; raises CommandError (exit 2) on bad semver."""
    match = SEMVER_RE.fullmatch(version)
    if match is None:
        raise CommandError(
            f"invalid version {version!r} (rule: semver; fix: use MAJOR.MINOR.PATCH "
            "with optional -prerelease/+build)",
            code=2,
        )
    major, minor, patch, prerelease = match.groups()
    pre_rank = 1
    pre_key: tuple[tuple[int, int, str], ...] = ()
    if prerelease is not None:
        # A prerelease sorts BEFORE the plain release (semver 2.0.0 rule 11).
        pre_rank = 0
        pre_key = tuple(
            (0, int(part), "") if part.isdigit() else (1, 0, part) for part in prerelease.split(".")
        )
    return (int(major), int(minor), int(patch), pre_rank, pre_key)


# ---------------------------------------------------------------------------
# Pure-stdlib PNG writer (lives in vitools_core.png since round-2 M3 so the
# generator can emit plugin icons without a circular import; see decisions.md)
# ---------------------------------------------------------------------------


def _brand_pixel(x: int, y: int) -> tuple[int, int, int, int]:
    """Opaque brand tile: brand-color field with a centered white square."""
    inset = _LOGO_SIZE // 4
    if inset <= x < _LOGO_SIZE - inset and inset <= y < _LOGO_SIZE - inset:
        return (255, 255, 255, 255)
    return (*_BRAND_RGB, 255)


def _antigravity_pixel(x: int, y: int) -> tuple[int, int, int, int]:
    """The brand tile scaled into the inner region, ~10% transparent padding."""
    if (
        x < _ANTIGRAVITY_PAD
        or y < _ANTIGRAVITY_PAD
        or x >= _LOGO_SIZE - _ANTIGRAVITY_PAD
        or y >= _LOGO_SIZE - _ANTIGRAVITY_PAD
    ):
        return (0, 0, 0, 0)
    inner = _LOGO_SIZE - 2 * _ANTIGRAVITY_PAD
    sx = (x - _ANTIGRAVITY_PAD) * _LOGO_SIZE // inner
    sy = (y - _ANTIGRAVITY_PAD) * _LOGO_SIZE // inner
    return _brand_pixel(sx, sy)


def logo_png_bytes() -> bytes:
    """The 512x512 opaque logo."""
    return encode_png_rgba(_LOGO_SIZE, _LOGO_SIZE, _brand_pixel)


def logo_antigravity_png_bytes() -> bytes:
    """The 512x512 antigravity logo with ~10% transparent padding."""
    return encode_png_rgba(_LOGO_SIZE, _LOGO_SIZE, _antigravity_pixel)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def _toml_str(value: str) -> str:
    """Quote a single-line string as a TOML basic string."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _pkg_name(slug: str) -> str:
    """The importable package name for a slug (dashes -> underscores)."""
    return slug.replace("-", "_")


def _short_description(description: str) -> str:
    if len(description) <= _MAX_SHORT_DESCRIPTION:
        return description
    return description[:_MAX_SHORT_DESCRIPTION]


def _catalog_identity(root: Path) -> tuple[str, str | None, str, str]:
    """Return (author name, author url, repository, git_repo) from catalog.toml."""
    try:
        catalog = load_catalog(root)
    except ManifestError as exc:
        raise CommandError(
            f"catalog.toml does not validate: {exc} (rule: catalog; fix: repair the "
            "authored root catalog.toml before scaffolding)",
            code=1,
        ) from exc
    repository = catalog.marketplace.repository
    git_repo = repository if repository.endswith(".git") else f"{repository}.git"
    return catalog.owner.name, catalog.owner.url, repository, git_repo


def _find_unit(root: Path, slug: str) -> Unit:
    units, errors = load_units(root)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise CommandError(
            f"unit manifest(s) do not validate: {messages} (rule: schema; fix: repair "
            "the manifest before scaffolding)",
            code=1,
        )
    for unit in units:
        if unit.slug == slug:
            return unit
    raise CommandError(
        f"unknown slug {slug!r} (rule: known-slug; fix: pass the slug of an existing "
        "tool in packages/ or bundle in bundles/)",
        code=2,
    )


def _assert_slug_free(root: Path, slug: str, *, kind: str) -> None:
    """Fail (exit 1) if any path or unit slug for a new unit already exists."""
    candidates = [
        root / "packages" / slug,
        root / "bundles" / slug,
        root / "skills" / slug,
    ]
    for path in candidates:
        if path.exists():
            raise CommandError(
                f"{path} already exists (rule: no-overwrite; fix: choose a different "
                f"slug for the new {kind} or remove the existing path)",
                code=1,
            )
    units, errors = load_units(root)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise CommandError(
            f"unit manifest(s) do not validate: {messages} (rule: schema; fix: repair "
            "the manifest before scaffolding)",
            code=1,
        )
    for unit in units:
        if unit.slug == slug:
            raise CommandError(
                f"slug {slug!r} is already used by a {unit.kind} (rule: unique-slug; "
                "fix: choose a different slug; tool and bundle slugs share one namespace)",
                code=1,
            )


def _write_new_file(path: Path, data: bytes) -> None:
    """Write a new file, refusing to overwrite (rule: no-overwrite)."""
    if path.exists():
        raise CommandError(
            f"{path} already exists (rule: no-overwrite; fix: choose a different slug "
            "or remove the existing path)",
            code=1,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _write_edit(path: Path, text: str) -> None:
    """Replace a file's text via temp file + rename (correction 24 pattern)."""
    temp = path.with_name(path.name + ".tmp-scaffold")
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def _pyproject_text(slug: str, description: str, *, with_mcp: bool, with_cli: bool) -> str:
    pkg = _pkg_name(slug)
    lines = [
        "[build-system]",
        'requires = ["hatchling>=1.27"]',
        'build-backend = "hatchling.build"',
        "",
        "[project]",
        f"name = {_toml_str(f'vitools-{slug}')}",
        f"version = {_toml_str(SCAFFOLD_VERSION)}",
        f"description = {_toml_str(description)}",
        'license = "MIT"',
        'license-files = ["LICENSE"]',
        'requires-python = ">=3.12"',
    ]
    dependencies = ['"mcp>=2.2.0,<3.0.0"'] if with_mcp else []
    lines.append(f"dependencies = [{', '.join(dependencies)}]")
    scripts: list[str] = []
    if with_cli:
        scripts.append(f"{slug} = {_toml_str(f'{pkg}.cli:main')}")
    if with_mcp:
        scripts.append(f"{slug}-mcp = {_toml_str(f'{pkg}.mcp_server:main')}")
    if scripts:
        lines += ["", "[project.scripts]", *scripts]
    lines += [
        "",
        "[tool.hatch.build.targets.wheel]",
        f"packages = [{_toml_str(f'src/{pkg}')}]",
        "",
    ]
    return "\n".join(lines)


def _tool_manifest_text(
    slug: str,
    display_name: str,
    description: str,
    *,
    with_mcp: bool,
    with_cli: bool,
    author_name: str,
    author_url: str | None,
    repository: str,
    git_repo: str,
) -> str:
    pkg = _pkg_name(slug)
    lines = [
        'schema_version = "1.0"',
        "",
        "[tool]",
        f"name = {_toml_str(slug)}",
        f"display_name = {_toml_str(display_name)}",
        f"version = {_toml_str(SCAFFOLD_VERSION)}",
        f"short_description = {_toml_str(_short_description(description))}",
        f"description = {_toml_str(description)}",
        'license = "MIT"',
        'category = "Developer Tools"',
        f"keywords = [{_toml_str('vitools')}, {_toml_str(slug)}]",
        f"homepage = {_toml_str(f'{repository}/tree/main/packages/{slug}')}",
        f"repository = {_toml_str(repository)}",
        'logo = "assets/logo.png"',
        'antigravity_logo = "assets/logo-antigravity.png"',
        f"brand_color = {_toml_str(BRAND_COLOR)}",
    ]
    if with_mcp:
        lines.append(
            f"suggested_prompts = [{_toml_str(f'Run {pkg}_doctor to verify {slug} readiness')}]"
        )
    lines += [
        "",
        "[author]",
        f"name = {_toml_str(author_name)}",
    ]
    if author_url:
        lines.append(f"url = {_toml_str(author_url)}")
    lines += [
        "",
        "[runtime]",
        'language = "python"',
        'requires_python = ">=3.12"',
        f"package_name = {_toml_str(f'vitools-{slug}')}",
        f"package_dir = {_toml_str(f'packages/{slug}')}",
        'launch_strategy = "uvx-git"',
        f"git_repo = {_toml_str(git_repo)}",
        f"git_ref = {_toml_str(f'{slug}-v{SCAFFOLD_VERSION}')}",
        "",
        "[entrypoints]",
    ]
    if with_cli:
        lines += [
            "",
            "[entrypoints.cli]",
            f"binary = {_toml_str(slug)}",
            f"module = {_toml_str(f'{pkg}.cli:main')}",
        ]
    if with_mcp:
        lines += [
            "",
            "[entrypoints.mcp]",
            f"server_name = {_toml_str(slug)}",
            f"binary = {_toml_str(f'{slug}-mcp')}",
            f"module = {_toml_str(f'{pkg}.mcp_server:main')}",
            'transport = "stdio"',
            "startup_timeout_seconds = 60",
            "timeout_seconds = 300",
            f"tools = [{_toml_str(f'{pkg}_doctor')}]",
        ]
    lines += [
        "",
        "[permissions]",
        "network_outbound = []",
        'filesystem_read = ["workspace"]',
        "filesystem_write = []",
        "executes_subprocesses = []",
        "secrets_required = []",
        "secrets_optional = []",
        "env_optional = []",
        "untrusted_output = false",
        'capabilities = ["Read"]',
        "",
        "[[skills]]",
        f"name = {_toml_str(slug)}",
        f"path = {_toml_str(f'skills/{slug}')}",
        'role = "tool-usage"',
        "",
        "[adapters]",
        "targets = [",
        "  " + ", ".join(_toml_str(target) for target in ALL_TARGETS[:4]) + ",",
        "  " + ", ".join(_toml_str(target) for target in ALL_TARGETS[4:]) + ",",
        "]",
        "",
    ]
    return "\n".join(lines)


def _bundle_manifest_text(
    slug: str,
    display_name: str,
    description: str,
    *,
    author_name: str,
    author_url: str | None,
    repository: str,
) -> str:
    lines = [
        'schema_version = "1.0"',
        "",
        "[bundle]",
        f"name = {_toml_str(slug)}",
        f"display_name = {_toml_str(display_name)}",
        f"version = {_toml_str(SCAFFOLD_VERSION)}",
        f"short_description = {_toml_str(_short_description(description))}",
        f"description = {_toml_str(description)}",
        'license = "MIT"',
        'category = "Meta"',
        f"keywords = [{_toml_str('vitools')}, {_toml_str(slug)}]",
        f"homepage = {_toml_str(f'{repository}/tree/main/bundles/{slug}')}",
        f"repository = {_toml_str(repository)}",
        "",
        "[author]",
        f"name = {_toml_str(author_name)}",
    ]
    if author_url:
        lines.append(f"url = {_toml_str(author_url)}")
    lines += [
        "",
        "[adapters]",
        "targets = [",
        "  " + ", ".join(_toml_str(target) for target in ALL_TARGETS[:4]) + ",",
        "  " + ", ".join(_toml_str(target) for target in ALL_TARGETS[4:]) + ",",
        "]",
        "",
    ]
    # No skills key: the schema allows an empty bundle (M3 decision), and TOML
    # cannot mix a 'skills = []' value with later '[[skills]]' appends.
    return "\n".join(lines)


def _init_text(display_name: str) -> str:
    return f'"""The {display_name} package."""\n\n__version__ = "{SCAFFOLD_VERSION}"\n'


def _cli_text(slug: str, pkg: str) -> str:
    return f'''"""Command-line interface for the {slug} tool."""

from __future__ import annotations

import argparse

from {pkg} import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the ``{slug}`` command and return the exit code."""
    parser = argparse.ArgumentParser(prog="{slug}")
    parser.add_argument("--version", action="version", version=f"%(prog)s {{__version__}}")
    parser.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _mcp_server_text(slug: str, pkg: str, display_name: str) -> str:
    return f'''"""MCP server for the {display_name} tool (MCP Python SDK v2, stdio transport).

All logging goes to stderr; stdout carries JSON-RPC frames only.
"""

from __future__ import annotations

import logging
import platform
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from {pkg} import __version__

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
log = logging.getLogger("{pkg}")

server = MCPServer(name="{slug}", version=__version__)

_CHECKS = ("all", "runtime", "version")


@server.tool(
    name="{pkg}_doctor",
    description="Report {slug} readiness and runtime diagnostics.",
    annotations=ToolAnnotations(
        title="{display_name} Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def {pkg}_doctor(check: str = "all") -> dict[str, str]:
    """Report readiness; raise ToolError on an unknown check name."""
    if check not in _CHECKS:
        expected = ", ".join(_CHECKS)
        raise ToolError(f"unknown check {{check!r}}; expected one of: {{expected}}")
    log.info("doctor called with check=%s", check)
    return {{
        "status": "ok",
        "version": __version__,
        "python": platform.python_version(),
        "check": check,
    }}


def main() -> None:
    """Run the stdio server; never print to stdout."""
    server.run()


if __name__ == "__main__":
    main()
'''


def _test_text(slug: str, pkg: str, *, with_mcp: bool, with_cli: bool) -> str:
    lines = [
        f'"""Tests for the scaffolded {slug} package."""',
        "",
        "from __future__ import annotations",
        "",
        "import re",
        "",
        f"import {pkg}",
    ]
    if with_cli:
        lines.append(f"from {pkg}.cli import main")
    lines += [
        "",
        'SEMVER_RE = re.compile(r"^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)$")',
        "",
        "",
        "def test_version_is_semver() -> None:",
        '    """The package version is a semver triple."""',
        f"    assert SEMVER_RE.fullmatch({pkg}.__version__) is not None",
    ]
    if with_cli:
        lines += [
            "",
            "",
            "def test_cli_help_exits_zero() -> None:",
            '    """``--help`` exits with code 0."""',
            "    try:",
            '        main(["--help"])',
            "    except SystemExit as exc:",
            "        assert exc.code == 0",
            "    else:",
            '        raise AssertionError("--help did not exit")',
            "",
            "",
            "def test_cli_version_exits_zero() -> None:",
            '    """``--version`` exits with code 0."""',
            "    try:",
            '        main(["--version"])',
            "    except SystemExit as exc:",
            "        assert exc.code == 0",
            "    else:",
            '        raise AssertionError("--version did not exit")',
        ]
    if with_mcp:
        lines += [
            "",
            "",
            "def test_mcp_server_imports() -> None:",
            '    """The MCP server module imports against the installed mcp SDK v2."""',
            f"    from {pkg} import mcp_server",
            "",
            f'    assert mcp_server.server.name == "{slug}"',
        ]
    lines.append("")
    return "\n".join(lines)


def _skill_text(
    slug: str,
    description: str,
    *,
    subject: str,
    role: str,
    author_name: str,
    owner_slug: str,
    owner_manifest: str,
    owner_kind: str,
) -> str:
    """Build a strict-clean SKILL.md (third-person description, imperative body).

    ``owner_slug`` / ``owner_manifest`` / ``owner_kind`` describe the unit that
    claims the skill (round-2 M5 newcomer finding): the scaffolded procedure
    must reference the OWNER's manifest path and the OWNER's slug in the
    ``smoke`` / ``bump`` commands — with the skill's own slug those commands
    fail with "unknown slug" and the manifest path points at a nonexistent
    file whenever the skill slug differs from the owner slug.
    """
    trigger = (
        f"This skill should be used when a contributor or agent asks to use {subject}, "
        f"run the {slug} tool, or work with the {slug} workflow in the ViTools repository."
    )
    full_description = f"{description} {trigger}"
    if len(full_description) > MAX_DESCRIPTION_CHARS:
        raise CommandError(
            f"skill description would be {len(full_description)} chars (rule: "
            f"skill-description; fix: shorten the description to at most "
            f"{MAX_DESCRIPTION_CHARS - len(trigger) - 1} chars)",
            code=2,
        )
    if SECOND_PERSON_RE.search(full_description):
        match = SECOND_PERSON_RE.search(full_description)
        assert match is not None
        raise CommandError(
            f"skill description contains second-person pronoun {match.group(0)!r} (rule: "
            "skill-second-person; fix: rewrite the description in third person)",
            code=2,
        )
    frontmatter = {
        "name": slug,
        "description": full_description,
        "license": "MIT",
        "compatibility": "Requires Python 3.12+ and the uv workspace in the ViTools repository.",
        "metadata": {"author": author_name, "category": role},
    }
    smoke_hint = (
        "to exercise the CLI and MCP entrypoints."
        if owner_kind == "tool"
        else "to check the bundle (skills-only bundles are reported as skipped)."
    )
    body = f"""
# {subject}

## Purpose

Provide the {slug} workflow for the ViTools repository. {description}

## When to Use

- Trigger this skill when a request mentions {slug} or {subject}.
- Trigger this skill when a task needs the capabilities this unit provides.

## Procedure

1. Read the owning manifest ({owner_manifest}) for the declared entrypoints,
   permissions, and adapter targets.
2. Run `uv run vitools validate --strict` before and after any change.
3. Run `uv run vitools smoke {owner_slug}` {smoke_hint}
4. Run `uv run vitools sync` after editing the manifest; never hand-edit
   generated files.
5. Keep every version field aligned with `uv run vitools bump {owner_slug} <version>`.

## Boundaries

- Never hand-edit files under plugins/, .claude-plugin/, .cursor-plugin/,
  .agents/plugins/, or adapters/configs/; generate them with
  `uv run vitools sync`.
- Direct all server logging to stderr; stdout carries JSON-RPC frames only.
- Keep the manifest version, pyproject version, and git_ref aligned through
  `uv run vitools bump`.
"""
    text = (
        "---\n"
        + yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False, width=100)
        + "---\n"
        + body
    )
    _self_check_skill_text(slug, text)
    return text


def _self_check_skill_text(slug: str, text: str) -> None:
    """Guard: the generated SKILL.md must satisfy the strict skill rules."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise CommandError(
            "internal template error: SKILL.md must open with --- on line 1 "
            "(rule: skill-frontmatter)",
            code=1,
        )
    if SECOND_PERSON_RE.search(text):
        match = SECOND_PERSON_RE.search(text)
        assert match is not None
        raise CommandError(
            f"internal template error: second-person pronoun {match.group(0)!r} in "
            "generated SKILL.md (rule: skill-second-person)",
            code=1,
        )
    if len(text.encode("utf-8")) > 24_000:
        raise CommandError(
            "internal template error: generated SKILL.md exceeds 24000 bytes "
            "(rule: skill-file-size)",
            code=1,
        )
    if len(lines) > 500:
        raise CommandError(
            "internal template error: generated SKILL.md exceeds 500 lines "
            "(rule: skill-body-lines)",
            code=1,
        )


def _validate_manifest_text(text: str, schema_name: str, *, path: Path) -> None:
    """Parse generated TOML and validate it against its JSON Schema in memory."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise CommandError(
            f"internal template error: generated {path.name} is not valid TOML: {exc} "
            "(rule: schema)",
            code=1,
        ) from exc
    errors = validate_against_schema(data, schema_name)
    if errors:
        raise CommandError(
            f"internal template error: generated {path.name} fails {schema_name}: "
            + "; ".join(errors)
            + " (rule: schema)",
            code=1,
        )


def _sync_after_scaffold(root: Path) -> None:
    """Re-run the generator so generated files stay consistent (M3 decision).

    Every scaffolder re-runs ``sync`` after writing, exactly like ``bump``:
    the M3 gate runs ``vitools check`` (which includes the drift gate) after
    scaffolding with no hand edits, so generated files must already match.
    The scaffolded files stay on disk if sync fails; the error names the fix.
    """
    try:
        sync(root)
    except GenerationError as exc:
        raise CommandError(
            f"scaffolded files were written but `vitools sync` failed: {exc} "
            "(rule: sync; fix: repair the named file, then run "
            "`uv run vitools sync`)",
            code=1,
        ) from exc


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def new_tool(
    root: Path | None,
    slug: str,
    display_name: str,
    description: str,
    *,
    with_mcp: bool = False,
    with_cli: bool = False,
) -> list[Path]:
    """Scaffold ``packages/<slug>/`` plus the companion ``skills/<slug>/SKILL.md``.

    Without ``--with-mcp`` / ``--with-cli`` no entrypoint is scaffolded and the
    manifest carries an empty ``[entrypoints]`` table (recorded in
    docs/decisions.md).
    """
    resolved = resolve_root(root)
    _check_slug(slug)
    _check_display_name(display_name)
    _check_description(description)
    _assert_slug_free(resolved, slug, kind="tool")

    author_name, author_url, repository, git_repo = _catalog_identity(resolved)
    license_path = resolved / "LICENSE"
    if not license_path.is_file():
        raise CommandError(
            f"{license_path} is missing (rule: license-copy; fix: add the repository "
            "LICENSE file; every scaffolded package carries its own copy)",
            code=1,
        )

    pkg = _pkg_name(slug)
    package = resolved / "packages" / slug
    manifest_text = _tool_manifest_text(
        slug,
        display_name,
        description,
        with_mcp=with_mcp,
        with_cli=with_cli,
        author_name=author_name,
        author_url=author_url,
        repository=repository,
        git_repo=git_repo,
    )
    _validate_manifest_text(manifest_text, "vitool.schema.json", path=package / "vitool.toml")
    skill_text = _skill_text(
        slug,
        description,
        subject=display_name,
        role="tool-usage",
        author_name=author_name,
        owner_slug=slug,
        owner_manifest=f"packages/{slug}/vitool.toml",
        owner_kind="tool",
    )

    pyproject_text = _pyproject_text(slug, description, with_mcp=with_mcp, with_cli=with_cli)
    test_text = _test_text(slug, pkg, with_mcp=with_mcp, with_cli=with_cli)
    files: list[tuple[Path, bytes]] = [
        (package / "pyproject.toml", pyproject_text.encode("utf-8")),
        (package / "vitool.toml", manifest_text.encode("utf-8")),
        (package / "LICENSE", license_path.read_bytes()),
        (package / "src" / pkg / "__init__.py", _init_text(display_name).encode("utf-8")),
        (package / "tests" / f"test_{pkg}.py", test_text.encode("utf-8")),
        (package / "assets" / "logo.png", logo_png_bytes()),
        (package / "assets" / "logo-antigravity.png", logo_antigravity_png_bytes()),
        (resolved / "skills" / slug / "SKILL.md", skill_text.encode("utf-8")),
    ]
    if with_cli:
        files.append((package / "src" / pkg / "cli.py", _cli_text(slug, pkg).encode("utf-8")))
    if with_mcp:
        mcp_text = _mcp_server_text(slug, pkg, display_name)
        files.append((package / "src" / pkg / "mcp_server.py", mcp_text.encode("utf-8")))

    # Refuse upfront if any target exists, so a failed run writes nothing.
    for path, _ in files:
        if path.exists():
            raise CommandError(
                f"{path} already exists (rule: no-overwrite; fix: choose a different "
                "slug or remove the existing path)",
                code=1,
            )
    written: list[Path] = []
    for path, data in files:
        _write_new_file(path, data)
        written.append(path)
    _sync_after_scaffold(resolved)
    return written


def new_skill(
    root: Path | None, slug: str, into: str, description: str
) -> tuple[list[Path], list[Path]]:
    """Scaffold ``skills/<slug>/SKILL.md`` and claim it in the owner's manifest.

    Role choice (recorded in docs/decisions.md): ``tool-usage`` when the owner
    is a tool, ``meta-authoring`` when the owner is a bundle.

    Returns ``(created, updated)``: the new SKILL.md path and the owner
    manifest path that was appended to (round-2 M5: the CLI report
    distinguishes created files from updated ones — the owner manifest
    already exists and is edited, not created).
    """
    resolved = resolve_root(root)
    _check_slug(slug)
    _check_description(description)
    owner = _find_unit(resolved, into)
    role = "tool-usage" if owner.kind == "tool" else "meta-authoring"

    skill_dir = resolved / "skills" / slug
    if skill_dir.exists():
        raise CommandError(
            f"{skill_dir} already exists (rule: no-overwrite; fix: choose a different "
            "skill slug or remove the existing path)",
            code=1,
        )
    units, errors = load_units(resolved)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise CommandError(
            f"unit manifest(s) do not validate: {messages} (rule: schema; fix: repair "
            "the manifest before scaffolding)",
            code=1,
        )
    for unit in units:
        for ref in unit.skills:
            if ref.name == slug:
                raise CommandError(
                    f"skill {slug!r} is already claimed by {unit.slug!r} (rule: "
                    "ownership; fix: choose a different skill slug; each skill belongs "
                    "to exactly one tool or bundle)",
                    code=1,
                )

    author_name, _, _, _ = _catalog_identity(resolved)
    skill_text = _skill_text(
        slug,
        description,
        subject=slug,
        role=role,
        author_name=author_name,
        owner_slug=owner.slug,
        owner_manifest=owner.manifest_path.relative_to(resolved).as_posix(),
        owner_kind=owner.kind,
    )

    entry = f'\n[[skills]]\nname = "{slug}"\npath = "skills/{slug}"\nrole = "{role}"\n'
    manifest_path = owner.manifest_path
    original = manifest_path.read_text(encoding="utf-8")
    updated = original if original.endswith("\n") else original + "\n"
    updated += entry
    _validate_manifest_text(
        updated,
        "vitool.schema.json" if owner.kind == "tool" else "bundle.schema.json",
        path=manifest_path,
    )

    skill_path = skill_dir / "SKILL.md"
    _write_new_file(skill_path, skill_text.encode("utf-8"))
    _write_edit(manifest_path, updated)
    _sync_after_scaffold(resolved)
    return [skill_path], [manifest_path]


def new_bundle(root: Path | None, slug: str, display_name: str, description: str) -> list[Path]:
    """Scaffold ``bundles/<slug>/bundle.toml`` (skills-only, no skills yet)."""
    resolved = resolve_root(root)
    _check_slug(slug)
    _check_display_name(display_name)
    _check_description(description)
    _assert_slug_free(resolved, slug, kind="bundle")

    author_name, author_url, repository, _ = _catalog_identity(resolved)
    manifest_text = _bundle_manifest_text(
        slug,
        display_name,
        description,
        author_name=author_name,
        author_url=author_url,
        repository=repository,
    )
    bundle_dir = resolved / "bundles" / slug
    _validate_manifest_text(manifest_text, "bundle.schema.json", path=bundle_dir / "bundle.toml")

    manifest_path = bundle_dir / "bundle.toml"
    _write_new_file(manifest_path, manifest_text.encode("utf-8"))
    _sync_after_scaffold(resolved)
    return [manifest_path]


# ---------------------------------------------------------------------------
# bump
# ---------------------------------------------------------------------------


def _replace_table_key(text: str, table: str, key: str, value: str, *, path: Path) -> str:
    """Replace `key = "..."` inside one ``[table]`` section; fail if absent."""
    pattern = re.compile(rf'^(\s*{re.escape(key)}\s*=\s*)"(?:[^"\\]|\\.)*"')
    current = ""
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            current = stripped.lstrip("[").rstrip("]").strip()
            continue
        if current == table and pattern.match(line):
            lines[index] = pattern.sub(lambda m: f'{m.group(1)}"{value}"', line, count=1)
            return "".join(lines)
    raise CommandError(
        f"{path}: no `{key}` key inside [{table}] (rule: bump-edit; fix: add the key to "
        "the manifest or edit the version fields by hand)",
        code=1,
    )


def bump(root: Path | None, slug: str, version: str) -> list[Path]:
    """Bump every authored version field of a unit and re-run the generator.

    Updates ``tool.version`` / ``bundle.version``, ``project.version`` in the
    package pyproject.toml (tools), ``runtime.git_ref`` to
    ``<slug>-v<version>``, and ``__version__`` in the package ``__init__.py``
    when it still matches the old version; then re-runs ``sync`` so generated
    files stay consistent (recorded in docs/decisions.md).
    """
    resolved = resolve_root(root)
    unit = _find_unit(resolved, slug)
    new_key = _semver_key(version)
    old_key = _semver_key(unit.version)
    if new_key <= old_key:
        raise CommandError(
            f"version {version!r} is not greater than the current {unit.version!r} "
            f"(rule: bump-order; fix: pass a higher semver for {slug!r})",
            code=1,
        )

    changed: list[Path] = []
    manifest_path = unit.manifest_path
    text = manifest_path.read_text(encoding="utf-8")
    if unit.kind == "tool":
        text = _replace_table_key(text, "tool", "version", version, path=manifest_path)
        text = _replace_table_key(
            text, "runtime", "git_ref", f"{slug}-v{version}", path=manifest_path
        )
        _validate_manifest_text(text, "vitool.schema.json", path=manifest_path)
        _write_edit(manifest_path, text)
        changed.append(manifest_path)

        if unit.package_dir is None or unit.runtime is None:
            raise CommandError(
                f"{manifest_path}: tool unit has no package dir or runtime (rule: "
                "bump-edit; fix: repair the manifest)",
                code=1,
            )
        pyproject = unit.package_dir / "pyproject.toml"
        if not pyproject.is_file():
            raise CommandError(
                f"{pyproject} is missing (rule: version-agreement; fix: add "
                "packages/<tool>/pyproject.toml with a [project] version)",
                code=1,
            )
        py_text = pyproject.read_text(encoding="utf-8")
        py_text = _replace_table_key(py_text, "project", "version", version, path=pyproject)
        _write_edit(pyproject, py_text)
        changed.append(pyproject)

        init_path = unit.package_dir / "src" / _pkg_name(slug) / "__init__.py"
        if init_path.is_file():
            init_text = init_path.read_text(encoding="utf-8")
            pattern = re.compile(rf'__version__\s*=\s*"{re.escape(unit.version)}"')
            if pattern.search(init_text):
                replaced = pattern.sub(f'__version__ = "{version}"', init_text, count=1)
                _write_edit(init_path, replaced)
                changed.append(init_path)
    else:
        text = _replace_table_key(text, "bundle", "version", version, path=manifest_path)
        _validate_manifest_text(text, "bundle.schema.json", path=manifest_path)
        _write_edit(manifest_path, text)
        changed.append(manifest_path)

    _sync_after_scaffold(resolved)
    return changed
