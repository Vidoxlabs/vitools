"""Shared pure helpers for the harness adapters.

Every function here is a pure function of the :class:`~vitools_core.manifest.Unit`
and :class:`~vitools_core.manifest.CatalogManifest` models plus constant
templates: no disk, network, clock, or environment access. The generator
(``generator.py``) is the only module that touches the filesystem.

Determinism contract (correction 19): JSON is emitted with a fixed key order
(dicts are built in a deliberate insertion order, NOT ``sort_keys``), 2-space
indent, UTF-8 encoding, LF line endings, and exactly one trailing newline. No
timestamps appear anywhere.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from vitools_core.manifest import (
    BundleInfo,
    CatalogManifest,
    McpEntrypoint,
    ToolInfo,
    Unit,
)

# Agent Plugins 1.0.0 closed-schema URLs (RFC 1.1 / 2.3).
AGENT_PLUGINS_PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
AGENT_PLUGINS_MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
# Google Antigravity plugin schema (RFC 2.3).
ANTIGRAVITY_PLUGIN_SCHEMA = "https://antigravity.google/schemas/v1/plugin.json"
# Claude Code marketplace schema (RFC 2.3).
CLAUDE_MARKETPLACE_SCHEMA = "https://json.schemastore.org/claude-marketplace.json"
# OpenCode config schema (RFC 2.3).
OPENCODE_CONFIG_SCHEMA = "https://opencode.ai/config.json"
# skills.sh registry schema (correction 10).
SKILLS_SH_SCHEMA = "https://skills.sh/schemas/skills.sh.schema.json"

LAUNCH_COMMAND = "uvx"
"""Every stdio server launches via bare ``uvx`` (RFC 1.3), never a wrapper script."""


# ---------------------------------------------------------------------------
# Unit accessors
# ---------------------------------------------------------------------------


def mcp_entrypoint(unit: Unit) -> McpEntrypoint | None:
    """Return the unit's MCP entrypoint, or ``None`` for bundles / CLI-only tools."""
    if unit.entrypoints is None:
        return None
    return unit.entrypoints.mcp


def unit_info(unit: Unit) -> ToolInfo | BundleInfo:
    """Return the tool or bundle info table (shared display fields)."""
    if unit.tool_info is not None:
        return unit.tool_info
    if unit.bundle_info is not None:
        return unit.bundle_info
    raise ValueError(f"unit {unit.slug!r} has neither tool_info nor bundle_info")


def short_description(unit: Unit) -> str:
    """Return the <=125-char short description, falling back to the full description."""
    info = unit_info(unit)
    if info.short_description:
        return info.short_description
    return unit.description


def author_object(unit: Unit) -> dict[str, str]:
    """Return the ``author`` object for generated manifests.

    Only ``name`` and (optional) ``url`` are emitted. The manifest's optional
    ``email`` is deliberately NOT copied into generated files so that no
    personal email address is written into committed artifacts (hard limit 2).
    """
    author: dict[str, str] = {"name": unit.author.name}
    if unit.author.url:
        author["url"] = unit.author.url
    return author


# ---------------------------------------------------------------------------
# Launch command (RFC 1.3)
# ---------------------------------------------------------------------------


def launch_source(unit: Unit, extra: str | None = None) -> str:
    """Return the ``uvx --from`` source string for the unit.

    Without ``extra`` (the default): ``git+<repo>@<ref>#subdirectory=<dir>``
    (unchanged shape; the committed generated configs keep this form). With
    ``extra``: the PEP 508 direct-reference form
    ``<package>[<extras>] @ git+<repo>@<ref>#subdirectory=<dir>``, which installs
    the base package PLUS the named optional extra or comma-separated list
    (``vitools configs --extra <tool>:<extra>``).
    """
    runtime = unit.runtime
    if runtime is None:
        raise ValueError(f"unit {unit.slug!r} has no runtime (bundles have no MCP server)")
    repo = runtime.git_repo or ""
    ref = runtime.git_ref or ""
    source = f"git+{repo}@{ref}#subdirectory={runtime.package_dir}"
    if extra is None:
        return source
    return f"{runtime.package_name}[{extra}] @ {source}"


def launch_command(unit: Unit) -> str:
    """Return the launch command (always bare ``uvx``, RFC 1.3)."""
    if mcp_entrypoint(unit) is None:
        raise ValueError(f"unit {unit.slug!r} has no MCP entrypoint")
    return LAUNCH_COMMAND


def launch_args(unit: Unit, extra: str | None = None) -> list[str]:
    """Return the bare-``uvx`` args: ``["--from", <source>, <mcp-binary>]`` (RFC 1.3).

    Never uses ``${PLUGIN_ROOT}``-style variables (Cursor does not expand them;
    Vibe has a Windows path bug with them). ``extra`` selects the
    direct-reference install form that includes the named optional extra
    (round-2 M2); the default ``None`` keeps the base-install form.
    """
    mcp = mcp_entrypoint(unit)
    if mcp is None:
        raise ValueError(f"unit {unit.slug!r} has no MCP entrypoint")
    return ["--from", launch_source(unit, extra), mcp.binary]


def server_name(unit: Unit) -> str:
    """Return the MCP server name (the manifest ``server_name``)."""
    mcp = mcp_entrypoint(unit)
    if mcp is None:
        raise ValueError(f"unit {unit.slug!r} has no MCP entrypoint")
    return mcp.server_name


# ---------------------------------------------------------------------------
# Timeout mappings (corrections 3, 4, 5, 8 and RFC 1.3)
# ---------------------------------------------------------------------------


def timeouts(unit: Unit) -> tuple[int, int]:
    """Return ``(startup_timeout_seconds, timeout_seconds)`` for the unit's MCP server."""
    mcp = mcp_entrypoint(unit)
    if mcp is None:
        raise ValueError(f"unit {unit.slug!r} has no MCP entrypoint")
    return (mcp.startup_timeout_seconds, mcp.timeout_seconds)


def claude_timeout_ms(unit: Unit) -> int:
    """Claude-format per-server ``timeout`` in ms = ``timeout_seconds * 1000`` (correction 5)."""
    _, timeout_seconds = timeouts(unit)
    return timeout_seconds * 1000


def antigravity_timeout_seconds(unit: Unit) -> int:
    """Antigravity ``timeoutSeconds`` = max(startup, timeout) (correction 8)."""
    startup, timeout = timeouts(unit)
    return max(startup, timeout)


def opencode_timeout(unit: Unit) -> dict[str, int]:
    """OpenCode ``timeout`` object in ms (correction 3).

    Mapping (recorded in docs/decisions.md): ``startup`` and ``catalog`` both
    use ``startup_timeout_seconds * 1000``; ``execution`` uses
    ``timeout_seconds * 1000``.
    """
    startup, timeout = timeouts(unit)
    return {
        "startup": startup * 1000,
        "catalog": startup * 1000,
        "execution": timeout * 1000,
    }


# ---------------------------------------------------------------------------
# Target resolution
# ---------------------------------------------------------------------------


def effective_targets(unit: Unit, catalog: CatalogManifest) -> list[str]:
    """Return ``unit.adapter_targets`` intersected with catalog ``enabled_harnesses``.

    Preserves the unit's target order. A harness not in this list gets NO files
    for the unit and NO catalog entry for it.
    """
    enabled = set(catalog.marketplace.enabled_harnesses)
    return [target for target in unit.adapter_targets if target in enabled]


def is_targeted(unit: Unit, catalog: CatalogManifest, harness_id: str) -> bool:
    """True when ``harness_id`` is in the unit's effective targets."""
    return harness_id in effective_targets(unit, catalog)


def catalog_enabled(catalog: CatalogManifest, harness_id: str) -> bool:
    """True when ``harness_id`` is in the catalog's ``enabled_harnesses``."""
    return harness_id in catalog.marketplace.enabled_harnesses


# ---------------------------------------------------------------------------
# Deterministic serialization
# ---------------------------------------------------------------------------


def json_bytes(payload: Any) -> bytes:
    """Serialize ``payload`` to deterministic JSON bytes.

    Fixed key order (insertion order of the dicts built by the adapters),
    2-space indent, UTF-8, LF line endings, one trailing newline. No timestamps.
    """
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return text.encode("utf-8")


def toml_bytes(text: str) -> bytes:
    """Encode a TOML document built by an adapter as UTF-8 with LF endings.

    Callers build the text with explicit ``\\n`` newlines in a fixed order; this
    helper only normalizes CRLF -> LF (defensive) and encodes.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.endswith("\n"):
        normalized += "\n"
    return normalized.encode("utf-8")


def toml_string(value: str) -> str:
    """Render a basic TOML string with minimal escaping."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def toml_string_array(values: list[str]) -> str:
    """Render a TOML string array literal, e.g. ``["a", "b"]``."""
    inner = ", ".join(toml_string(value) for value in values)
    return "[" + inner + "]"


def plugin_path(unit: Unit, *parts: str) -> PurePosixPath:
    """Return the repo-root-relative path ``plugins/<slug>/<parts...>``."""
    return PurePosixPath("plugins", unit.slug, *parts)


def marketplace_repo_slug(catalog: CatalogManifest) -> str:
    """Return the ``<owner>/<repo>`` slug of the catalog's marketplace repository.

    Used for the Claude Code README install line
    (``/plugin install <name> --marketplace <owner>/<repo>``). Derived from
    ``catalog.marketplace.repository``: the last two path segments of an
    HTTP(S) URL (``.git`` stripped), the ``owner/repo`` part of an
    ``git@host:owner/repo`` SSH URL, or — when the repository cannot be
    parsed that way — ``<owner.name>/<marketplace.name>``. Deterministic and
    total: it never raises on a schema-valid catalog.
    """
    repository = catalog.marketplace.repository.strip()
    fallback = f"{catalog.owner.name}/{catalog.marketplace.name}"
    if repository.startswith("git@") and ":" in repository:
        path = repository.split(":", 1)[1]
        parts = [part for part in path.split("/") if part]
        host = ""
    else:
        parsed = urlparse(repository if "://" in repository else f"https://{repository}")
        parts = [part for part in parsed.path.split("/") if part]
        host = parsed.netloc
    if len(parts) >= 2:
        owner, repo = parts[-2], parts[-1]
        if repo.endswith(".git"):
            repo = repo[: -len(".git")]
        if owner and repo:
            return f"{owner}/{repo}"
    if len(parts) == 1 and host:
        repo = parts[0]
        if repo.endswith(".git"):
            repo = repo[: -len(".git")]
        if repo:
            return f"{host}/{repo}"
    return fallback
