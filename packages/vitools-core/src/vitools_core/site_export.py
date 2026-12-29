"""Deterministic website content export (``vitools site export``).

Builds a self-contained, checksum-verified export directory from one git
commit of the ViTools repository:

- ``index.json`` — metadata, harness support, tool MCP/parameter/error tables,
  guide headers, visual records, and (in public mode) allow-listed file paths
- ``guides/*.md`` — overview and per-tool guides
- ``visuals/**`` — only visuals referenced by the exported guides
- ``files/**`` — allow-listed source files in ``public`` mode only (empty in
  ``private`` mode; unknown visibility values are treated as ``private``)
- ``checksums.json`` — SHA-256 hex digest for every file except itself

Determinism: UTF-8, LF endings on text files, sorted JSON keys and file paths,
no wall-clock timestamps. Fails closed on dirty trees (unless ``--allow-dirty``,
which sets ``draft = true``), secrets, email addresses, home-folder paths,
symbolic links, files over ``max_file_bytes`` (default 200 KB) in ``files/``,
WebP images over 300 KB, SVGs without ``<title>``/``<desc>`` or with scripts or
external references, missing visual manifest entries or alt text, shipped
tools missing a guide (unless opted out with ``site = false`` and a ``reason``),
and guides violating the public copy bar (em-dashes or banned marketing
cliches; secrets, emails, and home-folder paths are already refused everywhere).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from vitools_core.errors import CommandError
from vitools_core.generator import GenerationError, shippable_units, standalone_configs
from vitools_core.manifest import (
    ManifestError,
    Unit,
    load_catalog,
    load_units,
    path_stays_inside,
    resolve_root,
)
from vitools_core.validator import BINARY_EXTENSIONS, SECRET_PATTERNS, SKIP_DIRS

SITE_FORMAT_VERSION = "1.0"
DEFAULT_MAX_FILE_BYTES = 200_000
MAX_WEBP_BYTES = 300_000
GIT_TIMEOUT_SECONDS = 30.0
SCHEMA_FILENAME = "site_index.schema.json"

type Visibility = Literal["private", "public"]

HARD_EXCLUDED_PATTERNS: tuple[str, ...] = (
    "docs/reports/**",
    "docs/STATUS.md",
    "site/REPORT-*.md",
    "*.lock",
    "**/*.lock",
    "**/tests/**",
    "**/fixtures/**",
    ".github/**",
    ".git/**",
    ".venv/**",
    "**/__pycache__/**",
    "**/*.pyc",
)

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
HOME_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._-]+)"
)

# Public copy bar for site guides (Part A1, 2026-12-28): zero em-dashes and
# zero banned marketing cliches (case-insensitive, inflections included).
EM_DASH = "\u2014"
BANNED_CLICHE_RE = re.compile(
    r"\b(?:seamless|robust|empower\w*|leverage\w*|unlock\w*|cutting-edge"
    r"|revolutionary|synergistic)\b",
    re.IGNORECASE,
)
SVG_SCRIPT_RE = re.compile(r"<\s*script\b", re.IGNORECASE)
SVG_EVENT_RE = re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE)
SVG_EXTERNAL_REF_RE = re.compile(
    r"""(?:xlink:href|href|src)\s*=\s*["']\s*(?:https?:|//|file:)"""
    r"""|url\(\s*["']?\s*(?:https?:|//|file:)""",
    re.IGNORECASE,
)
SVG_TITLE_RE = re.compile(r"<\s*title(?:\s[^>]*)?>.+?<\s*/\s*title\s*>", re.IGNORECASE | re.DOTALL)
SVG_DESC_RE = re.compile(r"<\s*desc(?:\s[^>]*)?>.+?<\s*/\s*desc\s*>", re.IGNORECASE | re.DOTALL)
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)")

REQUIRED_FRONTMATTER_KEYS: tuple[str, ...] = (
    "title",
    "summary",
    "status",
    "reading_time",
    "visuals",
)

HARNESS_DISPLAY_NAMES: dict[str, str] = {
    "claude-code": "Claude Code",
    "codex": "OpenAI Codex",
    "cursor": "Cursor",
    "mistral-vibe": "Mistral Vibe",
    "antigravity": "Google Antigravity",
    "opencode": "OpenCode",
    "agent-plugins": "Generic Agent Plugins",
    "skills-sh": "npx skills / skills.sh",
}

DEFAULT_HARNESS_STATUS: dict[str, tuple[Literal["tested", "partial", "not_tested"], str]] = {
    "claude-code": (
        "tested",
        "Automated real-client validation passed (marketplace add, install, list, details).",
    ),
    "codex": (
        "tested",
        "Automated real-client validation passed (marketplace add, plugin add, list, mcp list).",
    ),
    "opencode": (
        "tested",
        "Automated real-client check accepted V2 config and connected using local override.",
    ),
    "mistral-vibe": (
        "partial",
        "Standalone config validates against Vibe's config schema; plugin loading needs sign-in.",
    ),
    "cursor": (
        "not_tested",
        "Manual procedure only; no credential-free automated client check.",
    ),
    "antigravity": (
        "not_tested",
        "Manual procedure only; no credential-free automated client check.",
    ),
    "agent-plugins": (
        "not_tested",
        "Closed 1.0.0 schema verified in unit tests; not run against a live generic client.",
    ),
    "skills-sh": (
        "not_tested",
        "Registry shape verified in unit tests; npx skills not run locally.",
    ),
}


class SiteExportError(CommandError):
    """Raised when ``vitools site export`` fails validation or safety checks."""

    def __init__(self, message: str, *, code: int = 1) -> None:
        super().__init__(message, code=code)


@dataclass(frozen=True)
class ExportConfig:
    """Parsed ``site/export.toml`` configuration."""

    include: tuple[str, ...]
    exclude: tuple[str, ...]
    max_file_bytes: int
    tool_opt_outs: dict[str, tuple[bool, str]]


@dataclass(frozen=True)
class GuideBundle:
    """Parsed guide file with validated frontmatter and visual references."""

    source_rel: str
    raw_text: str
    frontmatter: dict[str, Any]
    visuals: tuple[str, ...]


@dataclass(frozen=True)
class SiteExportResult:
    """Summary returned by :func:`export_site`."""

    out_dir: Path
    source_commit: str
    commit_date: str
    visibility: Visibility
    draft: bool
    exported_files: int
    exported_guides: int
    exported_visuals: int
    exported_source_files: int


def normalize_visibility(visibility: str | None) -> Visibility:
    """Return ``'public'`` only for the exact string ``'public'``; else ``'private'``."""
    return "public" if visibility == "public" else "private"


def load_site_index_schema() -> dict[str, Any]:
    """Load the bundled ``site_index.schema.json`` package data."""
    raw = resources.files("vitools_core").joinpath(SCHEMA_FILENAME).read_bytes()
    data: Any = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise SiteExportError(f"{SCHEMA_FILENAME} is not a JSON object")
    return data


def validate_site_index(data: object) -> list[str]:
    """Validate an ``index.json`` payload against ``site_index.schema.json``."""
    schema = load_site_index_schema()
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(data), key=lambda err: err.json_path)
    return [f"{err.json_path}: {err.message}" for err in errors]


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _run_git(root: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SiteExportError(f"git {' '.join(args)} failed: {exc}") from exc
    if completed.returncode != 0:
        detail = (
            completed.stderr.strip() or completed.stdout.strip() or f"exit {completed.returncode}"
        )
        raise SiteExportError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout


def _read_git_state(root: Path, *, allow_dirty: bool) -> tuple[str, str, list[str], bool]:
    status_output = _run_git(root, "status", "--porcelain", "--untracked-files=all")
    dirty_lines = [line for line in status_output.splitlines() if line.strip()]
    draft = False
    if dirty_lines:
        if not allow_dirty:
            preview = ", ".join(dirty_lines[:5])
            suffix = f" (+{len(dirty_lines) - 5} more)" if len(dirty_lines) > 5 else ""
            raise SiteExportError(
                f"working tree is dirty ({preview}{suffix}); commit changes or pass --allow-dirty"
            )
        draft = True
    commit = _run_git(root, "rev-parse", "HEAD").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SiteExportError(f"unexpected HEAD commit hash: {commit!r}")
    commit_date = _run_git(root, "show", "-s", "--format=%cI", "HEAD").strip()
    tags = sorted(
        line.strip() for line in _run_git(root, "tag", "--list").splitlines() if line.strip()
    )
    return commit, commit_date, tags, draft


# ---------------------------------------------------------------------------
# Path and glob helpers
# ---------------------------------------------------------------------------


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a POSIX glob supporting ``**``, ``*``, and ``?`` to a regex."""
    norm = pattern.replace("\\", "/").lstrip("/")
    out: list[str] = ["^"]
    idx = 0
    length = len(norm)
    while idx < length:
        if norm.startswith("**/", idx):
            out.append("(?:.*/)?")
            idx += 3
        elif norm.startswith("**", idx):
            out.append(".*")
            idx += 2
        elif norm[idx] == "*":
            out.append("[^/]*")
            idx += 1
        elif norm[idx] == "?":
            out.append("[^/]")
            idx += 1
        else:
            out.append(re.escape(norm[idx]))
            idx += 1
    out.append("$")
    return re.compile("".join(out))


def _matches_any(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    return any(_glob_to_regex(pattern).fullmatch(rel_posix) for pattern in patterns)


def _norm_text_bytes(raw: bytes) -> bytes:
    """Normalize CRLF to LF for deterministic cross-platform text output."""
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _json_bytes(payload: object) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def _rel_posix(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _check_no_symlinks(root: Path, *, skip_dir: Path | None = None) -> None:
    """Fail immediately if any symlink exists outside build/cache skip dirs."""
    skip_resolved = skip_dir.resolve() if skip_dir is not None else None
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError as exc:
            raise SiteExportError(
                f"cannot list directory {_rel_posix(root, current)}: {exc}"
            ) from exc
        for entry in entries:
            if entry.is_symlink():
                raise SiteExportError(
                    f"symbolic link found at {_rel_posix(root, entry)}; "
                    "site export refuses symbolic links"
                )
            if skip_resolved is not None:
                try:
                    if entry.resolve() == skip_resolved:
                        continue
                except OSError:
                    pass
            if (
                entry.is_dir()
                and entry.name not in SKIP_DIRS
                and not entry.name.endswith(".egg-info")
            ):
                stack.append(entry)


# ---------------------------------------------------------------------------
# Privacy and secret scanner
# ---------------------------------------------------------------------------


def _scan_text(rel: str, text: str) -> None:
    for pattern_name, pattern in SECRET_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            line = text.count("\n", 0, match.start()) + 1
            raise SiteExportError(
                f"privacy check failed [secret:{pattern_name}] in {rel} line {line}"
            )
    email_match = EMAIL_RE.search(text)
    if email_match is not None:
        line = text.count("\n", 0, email_match.start()) + 1
        raise SiteExportError(f"privacy check failed [email] in {rel} line {line}")
    home_match = HOME_PATH_RE.search(text)
    if home_match is not None:
        line = text.count("\n", 0, home_match.start()) + 1
        raise SiteExportError(f"privacy check failed [home-path] in {rel} line {line}")


def _scan_exported_bytes(files: dict[PurePosixPath, bytes]) -> None:
    for path in sorted(files):
        if path.suffix.lower() in BINARY_EXTENSIONS:
            continue
        raw = files[path]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        _scan_text(path.as_posix(), text)


# ---------------------------------------------------------------------------
# Config, guides, and visuals
# ---------------------------------------------------------------------------


def _load_export_config(root: Path) -> ExportConfig:
    cfg_path = root / "site" / "export.toml"
    if not cfg_path.is_file():
        raise SiteExportError("site/export.toml is missing; create it to configure site export")
    try:
        with cfg_path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SiteExportError(f"site/export.toml cannot be parsed: {exc}") from exc

    files_table = data.get("files")
    if not isinstance(files_table, dict):
        raise SiteExportError("site/export.toml must define a [files] table")
    include_raw = files_table.get("include")
    if not isinstance(include_raw, list) or not all(isinstance(item, str) for item in include_raw):
        raise SiteExportError("site/export.toml [files].include must be a list of strings")
    exclude_raw = files_table.get("exclude", [])
    if not isinstance(exclude_raw, list) or not all(isinstance(item, str) for item in exclude_raw):
        raise SiteExportError("site/export.toml [files].exclude must be a list of strings")
    max_bytes_raw = files_table.get("max_file_bytes", DEFAULT_MAX_FILE_BYTES)
    if not isinstance(max_bytes_raw, int) or isinstance(max_bytes_raw, bool) or max_bytes_raw <= 0:
        raise SiteExportError("site/export.toml [files].max_file_bytes must be a positive integer")

    tool_opt_outs: dict[str, tuple[bool, str]] = {}
    tools_table = data.get("tools", {})
    if tools_table is not None:
        if not isinstance(tools_table, dict):
            raise SiteExportError("site/export.toml [tools] must be a table")
        for slug, raw_entry in sorted(tools_table.items()):
            if not isinstance(raw_entry, dict):
                raise SiteExportError(f"site/export.toml [tools.{slug}] must be a table")
            enabled = raw_entry.get("site", True)
            if not isinstance(enabled, bool):
                raise SiteExportError(f"site/export.toml [tools.{slug}].site must be a boolean")
            reason_raw = raw_entry.get("reason", "")
            reason = reason_raw.strip() if isinstance(reason_raw, str) else ""
            if not enabled and not reason:
                raise SiteExportError(
                    f"tool {slug!r} sets site = false in site/export.toml "
                    "without a non-empty reason"
                )
            tool_opt_outs[slug] = (enabled, reason)

    return ExportConfig(
        include=tuple(include_raw),
        exclude=tuple(exclude_raw),
        max_file_bytes=max_bytes_raw,
        tool_opt_outs=tool_opt_outs,
    )


def _extract_guide_visual_links(body: str, guide_rel: str) -> list[str]:
    found: list[str] = []
    for match in MD_LINK_RE.finditer(body):
        target = match.group(1).strip().strip("<>")
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        target_no_frag = target.split("#", 1)[0].split("?", 1)[0]
        if target_no_frag.startswith("../visuals/"):
            rel_vis = target_no_frag[len("../visuals/") :]
            if ".." in PurePosixPath(rel_vis).parts:
                raise SiteExportError(
                    f"guide {guide_rel} contains visual link escaping site/visuals/: {target!r}"
                )
            found.append(rel_vis)
    return found


def _check_guide_copy_bar(rel: str, text: str) -> None:
    """Enforce the public copy bar on guide text: no em-dashes, no banned cliches.

    Private patterns (secrets, emails, home-folder paths) are enforced
    separately by :func:`_scan_text` over every exported byte payload.
    """
    if EM_DASH in text:
        line = text.count("\n", 0, text.index(EM_DASH)) + 1
        raise SiteExportError(
            f"guide {rel} contains an em-dash (U+2014) on line {line}; the public copy bar "
            "requires plain punctuation (comma, colon, semicolon, or parentheses)"
        )
    cliche = BANNED_CLICHE_RE.search(text)
    if cliche is not None:
        line = text.count("\n", 0, cliche.start()) + 1
        raise SiteExportError(
            f"guide {rel} contains banned marketing cliche {cliche.group(0)!r} on line {line}"
        )


def _load_guide(root: Path, guide_path: Path) -> GuideBundle:
    rel = _rel_posix(root, guide_path)
    try:
        text = _norm_text_bytes(guide_path.read_bytes()).decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SiteExportError(f"guide {rel} cannot be read as UTF-8: {exc}") from exc
    _check_guide_copy_bar(rel, text)
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        raise SiteExportError(f"guide {rel} must open with YAML frontmatter ('---' on line 1)")
    closing = -1
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            closing = idx
            break
    if closing < 0:
        raise SiteExportError(f"guide {rel} frontmatter is missing closing '---'")
    try:
        loaded: Any = yaml.safe_load("\n".join(lines[1:closing]))
    except yaml.YAMLError as exc:
        raise SiteExportError(f"guide {rel} frontmatter is invalid YAML: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SiteExportError(f"guide {rel} frontmatter must be a YAML mapping")

    for key in REQUIRED_FRONTMATTER_KEYS:
        if key not in loaded:
            raise SiteExportError(f"guide {rel} frontmatter is missing required field {key!r}")
    for key in ("title", "summary", "status", "reading_time"):
        val = loaded[key]
        if not isinstance(val, str) or not val.strip():
            raise SiteExportError(
                f"guide {rel} frontmatter field {key!r} must be a non-empty string"
            )
        if key == "summary" and "\n" in val:
            raise SiteExportError(f"guide {rel} frontmatter field 'summary' must be single-line")

    visuals_raw = loaded["visuals"]
    if not isinstance(visuals_raw, list) or not all(
        isinstance(item, str) and item.strip() for item in visuals_raw
    ):
        raise SiteExportError(f"guide {rel} frontmatter field 'visuals' must be a list of paths")

    visuals: list[str] = []
    for item in visuals_raw:
        clean = item.strip().replace("\\", "/")
        if clean.startswith("/") or ".." in PurePosixPath(clean).parts:
            raise SiteExportError(
                f"guide {rel} references invalid visual path {item!r} "
                "(must be relative to site/visuals/)"
            )
        if clean not in visuals:
            visuals.append(clean)

    body = "\n".join(lines[closing + 1 :])
    for linked in _extract_guide_visual_links(body, rel):
        if linked not in visuals:
            visuals.append(linked)

    frontmatter: dict[str, Any] = {
        "title": loaded["title"].strip(),
        "summary": loaded["summary"].strip(),
        "status": loaded["status"].strip(),
        "reading_time": loaded["reading_time"].strip(),
        "visuals": visuals,
    }
    return GuideBundle(
        source_rel=rel,
        raw_text=text,
        frontmatter=frontmatter,
        visuals=tuple(visuals),
    )


def _validate_svg(rel: str, raw: bytes) -> None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SiteExportError(f"SVG visual {rel} is not valid UTF-8: {exc}") from exc
    if not SVG_TITLE_RE.search(text):
        raise SiteExportError(f"SVG visual {rel} is missing a non-empty <title> element")
    if not SVG_DESC_RE.search(text):
        raise SiteExportError(f"SVG visual {rel} is missing a non-empty <desc> element")
    if SVG_SCRIPT_RE.search(text):
        raise SiteExportError(f"SVG visual {rel} contains a forbidden <script> element")
    if SVG_EVENT_RE.search(text):
        raise SiteExportError(f"SVG visual {rel} contains a forbidden inline event handler")
    if SVG_EXTERNAL_REF_RE.search(text):
        raise SiteExportError(f"SVG visual {rel} contains a forbidden external reference")


def _load_and_validate_visuals(root: Path) -> dict[str, tuple[dict[str, Any], bytes]]:
    visuals_dir = root / "site" / "visuals"
    manifest_path = visuals_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SiteExportError("site/visuals/manifest.json is missing")
    try:
        manifest_data: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SiteExportError(f"site/visuals/manifest.json cannot be parsed: {exc}") from exc

    entries_raw: Any
    if isinstance(manifest_data, dict) and isinstance(manifest_data.get("visuals"), list):
        entries_raw = manifest_data["visuals"]
    elif isinstance(manifest_data, list):
        entries_raw = manifest_data
    else:
        raise SiteExportError(
            "site/visuals/manifest.json must be a JSON object with a 'visuals' array"
        )

    manifest_by_path: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(entries_raw):
        if not isinstance(entry, dict):
            raise SiteExportError(f"site/visuals/manifest.json entry #{idx} must be an object")
        rel_path = entry.get("path")
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise SiteExportError(
                f"site/visuals/manifest.json entry #{idx} is missing a non-empty 'path'"
            )
        norm_rel = rel_path.strip().replace("\\", "/")
        if norm_rel in manifest_by_path:
            raise SiteExportError(f"duplicate manifest entry for visual {norm_rel!r}")
        if not path_stays_inside(visuals_dir, norm_rel):
            raise SiteExportError(f"visual manifest path {norm_rel!r} escapes site/visuals/")
        alt = entry.get("alt")
        if not isinstance(alt, str) or not alt.strip():
            raise SiteExportError(f"visual {norm_rel!r} is missing non-empty alt text in manifest")
        if entry.get("how_made") == "generated":
            for req_key in ("prompt", "references", "model"):
                if req_key not in entry or (
                    req_key != "references"
                    and (not isinstance(entry[req_key], str) or not entry[req_key].strip())
                ):
                    raise SiteExportError(
                        f"generated visual {norm_rel!r} is missing required "
                        f"manifest field {req_key!r}"
                    )
        manifest_by_path[norm_rel] = {**entry, "path": norm_rel, "alt": alt.strip()}

    # Verify every file on disk under site/visuals/ is declared in the manifest.
    disk_files: list[str] = []
    for candidate in sorted(visuals_dir.rglob("*")):
        if candidate.is_symlink():
            raise SiteExportError(
                f"symbolic link found at {_rel_posix(root, candidate)}; refusing to export"
            )
        if not candidate.is_file() or candidate == manifest_path:
            continue
        rel_vis = candidate.relative_to(visuals_dir).as_posix()
        disk_files.append(rel_vis)
        if rel_vis not in manifest_by_path:
            raise SiteExportError(
                f"visual site/visuals/{rel_vis} is missing from site/visuals/manifest.json"
            )

    loaded: dict[str, tuple[dict[str, Any], bytes]] = {}
    for rel_vis in sorted(disk_files):
        entry = manifest_by_path[rel_vis]
        full_path = visuals_dir / rel_vis
        raw = full_path.read_bytes()
        if full_path.suffix.lower() == ".svg":
            raw = _norm_text_bytes(raw)
            _validate_svg(f"site/visuals/{rel_vis}", raw)
        elif full_path.suffix.lower() == ".webp" and len(raw) > MAX_WEBP_BYTES:
            raise SiteExportError(
                f"WebP visual site/visuals/{rel_vis} is {len(raw)} bytes (max {MAX_WEBP_BYTES})"
            )
        actual_sha = hashlib.sha256(raw).hexdigest()
        expected_sha = entry.get("sha256")
        if expected_sha != actual_sha:
            raise SiteExportError(
                f"visual site/visuals/{rel_vis} sha256 mismatch "
                f"(manifest {expected_sha!r} != actual {actual_sha!r})"
            )
        expected_size = entry.get("size_bytes")
        if expected_size != len(raw):
            raise SiteExportError(
                f"visual site/visuals/{rel_vis} size_bytes mismatch "
                f"(manifest {expected_size!r} != actual {len(raw)})"
            )
        loaded[rel_vis] = (entry, raw)

    return loaded


# ---------------------------------------------------------------------------
# AST metadata extractors (never execute tool code)
# ---------------------------------------------------------------------------


def _eval_const_str(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_const_str(node.left)
        right = _eval_const_str(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _eval_const_repr(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        return ast.unparse(node)
    return json.dumps(value, ensure_ascii=False)


def _eval_const_bool(node: ast.AST | None) -> bool | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    return None


def _derive_capability_role(read_only: bool, destructive: bool, open_world: bool) -> str:
    """Derive the exported ``capabilityRole`` string from the MCP hints.

    Deterministic mapping (recorded in docs/decisions.md, 2026-12-28 R2):
    ``read_only_hint`` true -> ``"read-only"``; else ``destructive_hint``
    true -> ``"destructive"``; else -> ``"workspace-write"``; then append
    ``", open-world"`` when ``open_world_hint`` is true.
    """
    if read_only:
        role = "read-only"
    elif destructive:
        role = "destructive"
    else:
        role = "workspace-write"
    if open_world:
        role += ", open-world"
    return role


def _parse_tool_annotations(node: ast.AST | None) -> tuple[bool | None, str | None]:
    """Parse ``annotations=ToolAnnotations(...)`` from a ``@server.tool`` decorator.

    Returns ``(readOnly, capabilityRole)``. Both are None when the keyword is
    absent or is not a ``ToolAnnotations(...)`` call. Hint keywords missing
    from the call default to False (every in-repo tool declares all hints
    explicitly, so the default never fires for real exports).
    """
    if not isinstance(node, ast.Call):
        return None, None
    func = node.func
    func_name = ""
    if isinstance(func, ast.Name):
        func_name = func.id
    elif isinstance(func, ast.Attribute):
        func_name = func.attr
    if func_name != "ToolAnnotations":
        return None, None
    hints = {"read_only_hint": False, "destructive_hint": False, "open_world_hint": False}
    for kw in node.keywords:
        if kw.arg in hints:
            value = _eval_const_bool(kw.value)
            if value is not None:
                hints[kw.arg] = value
    read_only = hints["read_only_hint"]
    role = _derive_capability_role(read_only, hints["destructive_hint"], hints["open_world_hint"])
    return read_only, role


def _parse_annotated_type(annotation: ast.AST | None) -> tuple[str, str, dict[str, Any]]:
    if annotation is None:
        return "any", "", {}
    if (
        isinstance(annotation, ast.Subscript)
        and isinstance(annotation.value, ast.Name)
        and annotation.value.id == "Annotated"
        and isinstance(annotation.slice, ast.Tuple)
        and annotation.slice.elts
    ):
        type_str = ast.unparse(annotation.slice.elts[0])
        desc = ""
        constraints: dict[str, Any] = {}
        for meta in annotation.slice.elts[1:]:
            if isinstance(meta, ast.Call):
                for kw in meta.keywords:
                    if kw.arg == "description":
                        text = _eval_const_str(kw.value)
                        if text is not None:
                            desc = text
                    elif kw.arg is not None:
                        try:
                            constraints[kw.arg] = ast.literal_eval(kw.value)
                        except (ValueError, TypeError, SyntaxError):
                            constraints[kw.arg] = ast.unparse(kw.value)
        return type_str, desc, constraints
    return ast.unparse(annotation), "", {}


def extract_mcp_tools(src_dir: Path, fallback_names: list[str]) -> list[dict[str, Any]]:
    """Extract MCP tool schemas from ``mcp_server.py`` via AST (no import)."""
    tools: list[dict[str, Any]] = []
    if src_dir.is_dir():
        for server_file in sorted(src_dir.rglob("mcp_server.py")):
            try:
                tree = ast.parse(server_file.read_text(encoding="utf-8"), filename=str(server_file))
            except (OSError, SyntaxError, UnicodeDecodeError):
                continue
            for node in tree.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call):
                        continue
                    if not (
                        isinstance(decorator.func, ast.Attribute) and decorator.func.attr == "tool"
                    ):
                        continue
                    tool_name = node.name
                    description = ""
                    read_only: bool | None = None
                    capability_role: str | None = None
                    for kw in decorator.keywords:
                        if kw.arg == "name":
                            name_val = _eval_const_str(kw.value)
                            if name_val:
                                tool_name = name_val
                        elif kw.arg == "description":
                            desc_val = _eval_const_str(kw.value)
                            if desc_val:
                                description = desc_val
                        elif kw.arg == "annotations":
                            read_only, capability_role = _parse_tool_annotations(kw.value)
                    args = node.args.args
                    defaults = node.args.defaults
                    default_offset = len(args) - len(defaults)
                    params: list[dict[str, Any]] = []
                    for idx, arg in enumerate(args):
                        type_str, param_desc, constraints = _parse_annotated_type(arg.annotation)
                        has_default = idx >= default_offset
                        default_node = defaults[idx - default_offset] if has_default else None
                        params.append(
                            {
                                "name": arg.arg,
                                "type": type_str,
                                "required": not has_default,
                                "default": _eval_const_repr(default_node) if has_default else None,
                                "description": param_desc,
                                "constraints": constraints,
                            }
                        )
                    tools.append(
                        {
                            "name": tool_name,
                            "description": description,
                            "parameters": params,
                            "readOnly": read_only,
                            "capabilityRole": capability_role,
                        }
                    )
    if tools:
        return tools
    return [
        {
            "name": name,
            "description": "",
            "parameters": [],
            "readOnly": None,
            "capabilityRole": None,
        }
        for name in fallback_names
    ]


def extract_error_taxonomy(src_dir: Path) -> list[dict[str, Any]]:
    """Extract ``ERROR_EXIT_CODES`` and ``DEFAULT_REMEDIATIONS`` via AST."""
    exit_codes: dict[str, int] = {}
    remediations: dict[str, str] = {}
    string_consts: dict[str, str] = {}
    if not src_dir.is_dir():
        return []
    for err_file in sorted(src_dir.rglob("errors.py")):
        try:
            tree = ast.parse(err_file.read_text(encoding="utf-8"), filename=str(err_file))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            target_name: str | None = None
            value_node: ast.AST | None = None
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                target_name = node.targets[0].id
                value_node = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target_name = node.target.id
                value_node = node.value
            if target_name is None or value_node is None:
                continue
            str_val = _eval_const_str(value_node)
            if str_val is not None:
                string_consts[target_name] = str_val
                continue
            if target_name == "ERROR_EXIT_CODES" and isinstance(value_node, ast.Dict):
                for key_node, val_node in zip(value_node.keys, value_node.values, strict=True):
                    key = _eval_const_str(key_node)
                    if (
                        key is not None
                        and isinstance(val_node, ast.Constant)
                        and isinstance(val_node.value, int)
                    ):
                        exit_codes[key] = val_node.value
            elif target_name == "DEFAULT_REMEDIATIONS" and isinstance(value_node, ast.Dict):
                for key_node, val_node in zip(value_node.keys, value_node.values, strict=True):
                    key = _eval_const_str(key_node)
                    if key is None or val_node is None:
                        continue
                    rem = _resolve_str_expr(val_node, string_consts)
                    if rem is not None:
                        remediations[key] = rem
    rows: list[dict[str, Any]] = []
    for code in sorted(exit_codes):
        rows.append(
            {
                "code": code,
                "exit_code": exit_codes[code],
                "remediation": remediations.get(code, ""),
            }
        )
    return rows


def _resolve_str_expr(node: ast.AST, consts: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _resolve_str_expr(node.left, consts)
        right = _resolve_str_expr(node.right, consts)
        if left is not None and right is not None:
            return left + right
    return None


def _load_pinned_clients(root: Path) -> dict[str, str]:
    clients_path = root / "clients.toml"
    if not clients_path.is_file():
        return {}
    try:
        with clients_path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    clients_table = data.get("clients", {})
    if not isinstance(clients_table, dict):
        return {}
    versions: dict[str, str] = {}
    for client_id, info in sorted(clients_table.items()):
        if isinstance(info, dict) and isinstance(info.get("version"), str):
            versions[client_id] = info["version"]
    return versions


# ---------------------------------------------------------------------------
# Public export file collection
# ---------------------------------------------------------------------------


def _git_file_sets(root: Path) -> tuple[set[str], set[str]]:
    """Return ``(tracked, ignored)`` repo-relative POSIX paths from git."""
    tracked = {p.replace("\\", "/") for p in _run_git(root, "ls-files", "-z").split("\x00") if p}
    ignored = {
        p.replace("\\", "/")
        for p in _run_git(
            root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"
        ).split("\x00")
        if p
    }
    return tracked, ignored


def _collect_allowlisted_files(
    root: Path,
    config: ExportConfig,
    *,
    skip_dir: Path | None = None,
    draft: bool = False,
    tracked_files: set[str] | None = None,
    ignored_files: set[str] | None = None,
) -> dict[str, bytes]:
    collected: dict[str, bytes] = {}
    skip_resolved = skip_dir.resolve() if skip_dir is not None else None
    tracked = tracked_files
    ignored = ignored_files if ignored_files is not None else set()
    if tracked is None or ignored_files is None:
        git_tracked, git_ignored = _git_file_sets(root)
        if tracked is None:
            tracked = git_tracked
        if ignored_files is None:
            ignored = git_ignored

    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError as exc:
            raise SiteExportError(f"cannot list {_rel_posix(root, current)}: {exc}") from exc
        for entry in entries:
            if entry.is_symlink():
                raise SiteExportError(
                    f"symbolic link found at {_rel_posix(root, entry)}; refusing to export"
                )
            if skip_resolved is not None:
                try:
                    if entry.resolve() == skip_resolved:
                        continue
                except OSError:
                    pass
            if entry.is_dir():
                if entry.name in SKIP_DIRS or entry.name.endswith(".egg-info"):
                    continue
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            rel = _rel_posix(root, entry)
            if rel in ignored:
                continue
            if not draft and rel not in tracked:
                continue
            if _matches_any(rel, HARD_EXCLUDED_PATTERNS):
                continue
            if _matches_any(rel, config.exclude):
                continue
            if not _matches_any(rel, config.include):
                continue
            raw = entry.read_bytes()
            if len(raw) > config.max_file_bytes:
                raise SiteExportError(
                    f"allow-listed file {rel} is {len(raw)} bytes "
                    f"(max {config.max_file_bytes} bytes)"
                )
            if entry.suffix.lower() not in BINARY_EXTENSIONS:
                try:
                    raw.decode("utf-8")
                    raw = _norm_text_bytes(raw)
                except UnicodeDecodeError:
                    pass
            collected[rel] = raw
    return dict(sorted(collected.items()))


# ---------------------------------------------------------------------------
# Main export orchestration
# ---------------------------------------------------------------------------


def _tool_install_configs(all_configs: dict[str, str], unit: Unit) -> dict[str, str]:
    """Return harness standalone configs when the tool exposes an MCP server."""
    if unit.entrypoints is None or unit.entrypoints.mcp is None:
        return {}
    return dict(sorted(all_configs.items()))


def _build_harness_support(root: Path, enabled_harnesses: list[str]) -> list[dict[str, Any]]:
    pinned = _load_pinned_clients(root)
    rows: list[dict[str, Any]] = []
    for harness_id in enabled_harnesses:
        status, detail = DEFAULT_HARNESS_STATUS.get(
            harness_id, ("not_tested", "Not verified by automated client checks.")
        )
        rows.append(
            {
                "id": harness_id,
                "name": HARNESS_DISPLAY_NAMES.get(harness_id, harness_id),
                "status": status,
                "version": pinned.get(harness_id),
                "detail": detail,
            }
        )
    return rows


def export_site(
    root: Path | None,
    out_dir: Path,
    *,
    visibility: str = "private",
    allow_dirty: bool = False,
) -> SiteExportResult:
    """Export validated ViTools content into ``out_dir``."""
    resolved = resolve_root(root)
    target = out_dir.resolve()
    if target.exists() and any(target.iterdir()):
        raise SiteExportError(f"output directory {out_dir} is not empty; pass a new or empty path")

    effective_visibility = normalize_visibility(visibility)
    source_commit, commit_date, release_tags, draft = _read_git_state(
        resolved, allow_dirty=allow_dirty
    )

    _check_no_symlinks(resolved, skip_dir=target)
    config = _load_export_config(resolved)

    try:
        catalog = load_catalog(resolved)
    except ManifestError as exc:
        raise SiteExportError(f"catalog.toml does not validate: {exc}") from exc

    units, unit_errors = load_units(resolved)
    if unit_errors:
        raise SiteExportError("manifest errors: " + "; ".join(str(e) for e in unit_errors))
    shipped = shippable_units(units)

    try:
        raw_configs = standalone_configs(resolved)
    except (CommandError, GenerationError) as exc:
        raise SiteExportError(f"failed to render standalone configs: {exc}") from exc
    all_configs = {
        path.as_posix(): _norm_text_bytes(data).decode("utf-8")
        for path, data in sorted(raw_configs.items())
    }

    visual_library = _load_and_validate_visuals(resolved)

    # Overview guide (required)
    overview_guide_path = resolved / "site" / "guides" / "vitools.md"
    if not overview_guide_path.is_file():
        raise SiteExportError(
            "overview guide site/guides/vitools.md is missing; create it before exporting"
        )
    overview_guide = _load_guide(resolved, overview_guide_path)

    staged: dict[PurePosixPath, bytes] = {
        PurePosixPath("guides", "vitools.md"): overview_guide.raw_text.encode("utf-8")
    }
    referenced_visuals: set[str] = set(overview_guide.visuals)
    exported_guide_count = 1

    # Public-mode allow-listed source files
    allowlisted_files: dict[str, bytes] = {}
    if effective_visibility == "public":
        tracked_files, ignored_files = _git_file_sets(resolved)
        allowlisted_files = _collect_allowlisted_files(
            resolved,
            config,
            skip_dir=target,
            draft=draft,
            tracked_files=tracked_files,
            ignored_files=ignored_files,
        )
        for rel_path, raw in allowlisted_files.items():
            staged[PurePosixPath("files", rel_path)] = raw

    tool_entries: list[dict[str, Any]] = []
    bundle_entries: list[dict[str, Any]] = []

    for unit in shipped:
        if unit.kind == "bundle":
            binfo = unit.bundle_info
            bundle_entries.append(
                {
                    "slug": unit.slug,
                    "display_name": unit.display_name,
                    "version": unit.version,
                    "description": unit.description,
                    "license": binfo.license if binfo is not None else "MIT",
                    "category": binfo.category if binfo is not None else "Meta",
                    "skills": [
                        {"name": s.name, "path": s.path, "role": s.role} for s in unit.skills
                    ],
                    "supported_harnesses": list(unit.adapter_targets),
                }
            )
            continue

        enabled, reason = config.tool_opt_outs.get(unit.slug, (True, ""))
        guide_info: dict[str, Any] | None = None
        site_excluded = not enabled
        site_excluded_reason: str | None = reason if site_excluded else None

        if not site_excluded:
            guide_path = resolved / "site" / "guides" / f"{unit.slug}.md"
            if not guide_path.is_file():
                raise SiteExportError(
                    f"shipped tool {unit.slug!r} has no guide at site/guides/{unit.slug}.md "
                    "(fix: add the guide or set site = false with a reason in site/export.toml)"
                )
            guide = _load_guide(resolved, guide_path)
            staged[PurePosixPath("guides", f"{unit.slug}.md")] = guide.raw_text.encode("utf-8")
            referenced_visuals.update(guide.visuals)
            exported_guide_count += 1
            guide_info = {
                "path": f"guides/{unit.slug}.md",
                "frontmatter": guide.frontmatter,
                "visuals": list(guide.visuals),
            }

        tinfo = unit.tool_info
        runtime = unit.runtime
        perms = unit.permissions
        mcp = unit.entrypoints.mcp if unit.entrypoints is not None else None
        src_dir = (unit.package_dir / "src") if unit.package_dir is not None else Path()
        mcp_tools = extract_mcp_tools(src_dir, list(mcp.tools) if mcp is not None else [])
        errors = extract_error_taxonomy(src_dir)

        git_ref = runtime.git_ref if runtime is not None else None
        launch_strategy = runtime.launch_strategy if runtime is not None else "none"
        installable_publicly = bool(
            effective_visibility == "public"
            and (launch_strategy != "uvx-git" or (git_ref is not None and git_ref in release_tags))
        )

        extras_payload: dict[str, dict[str, Any]] = {}
        if runtime is not None:
            for extra_name, extra in sorted(runtime.extras.items()):
                extras_payload[extra_name] = {
                    "name": extra.name,
                    "purpose": extra.purpose,
                    "approximate_installed_size_mb": extra.approximate_installed_size_mb,
                }

        pkg_prefix = f"{runtime.package_dir.rstrip('/')}/" if runtime is not None else ""
        tool_files = [
            rel
            for rel in sorted(allowlisted_files)
            if (pkg_prefix and rel.startswith(pkg_prefix))
            or any(rel.startswith(f"{s.path.rstrip('/')}/") for s in unit.skills)
        ]

        tool_entries.append(
            {
                "slug": unit.slug,
                "display_name": unit.display_name,
                "version": unit.version,
                "status": guide_info["frontmatter"]["status"]
                if guide_info is not None
                else "excluded",
                "short_description": tinfo.short_description if tinfo is not None else None,
                "description": unit.description,
                "license": tinfo.license if tinfo is not None else "MIT",
                "category": tinfo.category if tinfo is not None else "Developer Tools",
                "keywords": list(tinfo.keywords) if tinfo is not None else [],
                "package_name": runtime.package_name if runtime is not None else unit.slug,
                "package_dir": runtime.package_dir if runtime is not None else "",
                "launch_strategy": launch_strategy,
                "git_ref": git_ref,
                "installable_publicly": installable_publicly,
                "supported_harnesses": list(unit.adapter_targets),
                "extras": extras_payload,
                "permissions": {
                    "network_outbound": list(perms.network_outbound) if perms else [],
                    "filesystem_read": list(perms.filesystem_read) if perms else [],
                    "filesystem_write": list(perms.filesystem_write) if perms else [],
                    "executes_subprocesses": list(perms.executes_subprocesses) if perms else [],
                    "secrets_required": list(perms.secrets_required) if perms else [],
                    "secrets_optional": list(perms.secrets_optional) if perms else [],
                    "env_optional": list(perms.env_optional) if perms else [],
                    "untrusted_output": bool(perms.untrusted_output) if perms else False,
                    "capabilities": list(perms.capabilities) if perms else [],
                },
                "install_configs": _tool_install_configs(all_configs, unit),
                "mcp_tools": mcp_tools,
                "errors": errors,
                "skills": [{"name": s.name, "path": s.path, "role": s.role} for s in unit.skills],
                "guide": guide_info,
                "site_excluded": site_excluded,
                "site_excluded_reason": site_excluded_reason,
                "files": tool_files,
            }
        )

    exported_visual_entries: list[dict[str, Any]] = []
    for rel_vis in sorted(referenced_visuals):
        if rel_vis not in visual_library:
            raise SiteExportError(
                f"referenced visual {rel_vis!r} does not exist under site/visuals/"
            )
        entry, raw = visual_library[rel_vis]
        staged[PurePosixPath("visuals", rel_vis)] = raw
        exported_visual_entries.append(entry)

    index_payload: dict[str, Any] = {
        "format_version": SITE_FORMAT_VERSION,
        "draft": draft,
        "source_commit": source_commit,
        "commit_date": commit_date,
        "repository": catalog.marketplace.repository,
        "visibility": effective_visibility,
        "release_tags": release_tags,
        "overview": {
            "guide_path": "guides/vitools.md",
            "frontmatter": overview_guide.frontmatter,
            "visuals": list(overview_guide.visuals),
            "harness_support": _build_harness_support(
                resolved, list(catalog.marketplace.enabled_harnesses)
            ),
        },
        "bundles": bundle_entries,
        "tools": tool_entries,
        "visuals": exported_visual_entries,
    }

    schema_errors = validate_site_index(index_payload)
    if schema_errors:
        raise SiteExportError("index.json failed schema validation: " + "; ".join(schema_errors))

    staged[PurePosixPath("index.json")] = _json_bytes(index_payload)

    # Scan ALL exported text payloads (guides, SVGs, files, index.json) before writing.
    _scan_exported_bytes(staged)

    checksums = {
        path.as_posix(): hashlib.sha256(staged[path]).hexdigest() for path in sorted(staged)
    }
    staged[PurePosixPath("checksums.json")] = _json_bytes(checksums)

    target.mkdir(parents=True, exist_ok=True)
    # Create empty files/ directory in private mode so downstream consumers have a stable shape.
    (target / "files").mkdir(exist_ok=True)
    for rel_out in sorted(staged):
        dest = target / rel_out
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(staged[rel_out])

    return SiteExportResult(
        out_dir=target,
        source_commit=source_commit,
        commit_date=commit_date,
        visibility=effective_visibility,
        draft=draft,
        exported_files=len(staged),
        exported_guides=exported_guide_count,
        exported_visuals=len(exported_visual_entries),
        exported_source_files=len(allowlisted_files),
    )
