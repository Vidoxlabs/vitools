"""Claude Code adapter (harness id ``claude-code``).

Owns the per-plugin ``.claude-plugin/plugin.json``, the SHARED Claude-format
``.mcp.json`` (also read by Codex and Cursor), the Claude marketplace catalog
``.claude-plugin/marketplace.json``, and the standalone config
``adapters/configs/claude-code.mcp.json``.

Correction 5: the Claude-format files (``.mcp.json`` and
``claude-code.mcp.json``) carry a per-server ``"timeout"`` in milliseconds =
``timeout_seconds * 1000``. This timeout appears in Claude-format files ONLY --
not in the Agent Plugins ``mcp.json`` (correction 7) and not in Cursor files.
Correction 6: plugin entries in ``.claude-plugin/marketplace.json`` omit
``version`` (strict validation fails when an entry and its plugin.json both set
it).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    CLAUDE_MARKETPLACE_SCHEMA,
    author_object,
    catalog_enabled,
    claude_timeout_ms,
    is_targeted,
    json_bytes,
    launch_args,
    launch_command,
    mcp_entrypoint,
    plugin_path,
    server_name,
    short_description,
    unit_info,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "claude-code"

# Harness ids whose targeting triggers the shared Claude-format `.mcp.json`.
_MCP_JSON_TRIGGERS: tuple[str, ...] = ("claude-code", "codex", "cursor")

CATALOG_PATH = PurePosixPath(".claude-plugin", "marketplace.json")
STANDALONE_PATH = PurePosixPath("adapters/configs/claude-code.mcp.json")

CATALOG_PATHS: tuple[PurePosixPath, ...] = (CATALOG_PATH,)
STANDALONE_PATHS: tuple[PurePosixPath, ...] = (STANDALONE_PATH,)


def _claude_server_entry(unit: Unit, extra: str | None = None) -> dict[str, Any]:
    """One Claude-format server entry, WITH the correction-5 ms timeout.

    ``extra`` selects the direct-reference install form that includes the
    named optional extra (round-2 M2); the default keeps the base form.
    """
    return {
        "command": launch_command(unit),
        "args": launch_args(unit, extra),
        "timeout": claude_timeout_ms(unit),
    }


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``.claude-plugin/plugin.json`` and the shared ``.mcp.json``."""
    files: dict[PurePosixPath, bytes] = {}
    if is_targeted(unit, catalog, id):
        info = unit_info(unit)
        payload: dict[str, Any] = {
            "name": unit.slug,
            "version": unit.version,
            "description": unit.description,
            "author": author_object(unit),
            "license": info.license,
        }
        if info.homepage:
            payload["homepage"] = info.homepage
        if info.repository:
            payload["repository"] = info.repository
        if info.keywords:
            payload["keywords"] = list(info.keywords)
        files[plugin_path(unit, ".claude-plugin", "plugin.json")] = json_bytes(payload)

    # Shared Claude-format `.mcp.json` for Claude Code / Codex / Cursor.
    if mcp_entrypoint(unit) is not None and any(
        is_targeted(unit, catalog, trigger) for trigger in _MCP_JSON_TRIGGERS
    ):
        mcp_payload = {"mcpServers": {server_name(unit): _claude_server_entry(unit)}}
        files[plugin_path(unit, ".mcp.json")] = json_bytes(mcp_payload)
    return files


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``.claude-plugin/marketplace.json`` (correction 6: no entry version)."""
    if not catalog_enabled(catalog, id):
        return {}
    owner: dict[str, str] = {"name": catalog.owner.name}
    if catalog.owner.url:
        owner["url"] = catalog.owner.url
    entries: list[dict[str, Any]] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        info = unit_info(unit)
        entry: dict[str, Any] = {
            "name": unit.slug,
            "source": f"./plugins/{unit.slug}",
            "description": short_description(unit),
            "category": info.category,
        }
        if info.keywords:
            entry["tags"] = list(info.keywords)
        entry["strict"] = True
        # Correction 6: deliberately NO "version" key in the plugin entry.
        entries.append(entry)
    payload = {
        "$schema": CLAUDE_MARKETPLACE_SCHEMA,
        "name": catalog.marketplace.name,
        "description": catalog.marketplace.description,
        "version": catalog.marketplace.version,
        "owner": owner,
        "plugins": entries,
    }
    return {CATALOG_PATH: json_bytes(payload)}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``adapters/configs/claude-code.mcp.json`` (correction 5 timeout).

    ``extras`` maps tool slug -> extra name (round-2 M2); named units get the
    direct-reference install form in their server entry.
    """
    if not catalog_enabled(catalog, id):
        return {}
    servers: dict[str, Any] = {}
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        if mcp_entrypoint(unit) is None:
            continue
        extra = (extras or {}).get(unit.slug)
        servers[server_name(unit)] = _claude_server_entry(unit, extra)
    return {STANDALONE_PATH: json_bytes({"mcpServers": servers})}
