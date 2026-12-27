"""OpenAI Codex adapter (harness id ``codex``).

Owns the per-plugin ``.codex-plugin/plugin.json``, the Codex/ChatGPT marketplace
catalog ``.agents/plugins/marketplace.json``, and the standalone config
``adapters/configs/codex.config.toml``. Codex reads MCP servers from the shared
Claude-format ``.mcp.json`` (owned by :mod:`claude_code`) or the root Agent
Plugins ``mcp.json`` (owned by :mod:`agent_plugins`), so this adapter writes no
unit-level MCP file.

Correction 2: display fields live in ``extensions["com.openai"].interface``
(NOT directly under ``com.openai``). When that extension exists Codex uses it
INSTEAD of ``.codex-plugin/plugin.json`` and does not merge the two, so both are
built from ONE shared function, :func:`codex_interface`, used by
:mod:`agent_plugins` (root envelope) and by this module
(``.codex-plugin/plugin.json``). Asset paths start with ``./``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    author_object,
    catalog_enabled,
    is_targeted,
    json_bytes,
    launch_args,
    mcp_entrypoint,
    plugin_path,
    server_name,
    short_description,
    timeouts,
    toml_bytes,
    toml_string_array,
    unit_info,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "codex"

CATALOG_PATH = PurePosixPath(".agents", "plugins", "marketplace.json")
STANDALONE_PATH = PurePosixPath("adapters/configs/codex.config.toml")

CATALOG_PATHS: tuple[PurePosixPath, ...] = (CATALOG_PATH,)
STANDALONE_PATHS: tuple[PurePosixPath, ...] = (STANDALONE_PATH,)


def codex_interface(unit: Unit) -> dict[str, Any]:
    """Build the Codex display ``interface`` object (correction 2).

    Shared between the root Agent Plugins envelope
    (``extensions["com.openai"].interface``) and ``.codex-plugin/plugin.json``
    so the two can never disagree. Asset paths start with ``./``.
    """
    info = unit_info(unit)
    interface: dict[str, Any] = {
        "displayName": unit.display_name,
        "shortDescription": short_description(unit),
        "category": info.category,
        "capabilities": list(unit.permissions.capabilities) if unit.permissions else [],
    }
    if info.brand_color:
        interface["brandColor"] = info.brand_color
    if info.logo:
        interface["logo"] = _asset_path(info.logo)
    prompts = getattr(info, "suggested_prompts", None) or []
    if prompts:
        interface["defaultPrompt"] = list(prompts)
    return interface


def _asset_path(path: str) -> str:
    """Prefix a manifest asset path with ``./`` for Codex (correction 2)."""
    return "./" + path.lstrip("./")


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``plugins/<slug>/.codex-plugin/plugin.json`` when ``codex`` is targeted."""
    if not is_targeted(unit, catalog, id):
        return {}
    info = unit_info(unit)
    payload: dict[str, Any] = {
        "name": unit.slug,
        "version": unit.version,
        "description": unit.description,
        "author": author_object(unit),
        "license": info.license,
        "interface": codex_interface(unit),
    }
    return {plugin_path(unit, ".codex-plugin", "plugin.json"): json_bytes(payload)}


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``.agents/plugins/marketplace.json`` (Codex/ChatGPT marketplace).

    Emitted only when ``codex`` is in ``catalog.enabled_harnesses``; entries are
    limited to units that target ``codex``.
    """
    if not catalog_enabled(catalog, id):
        return {}
    entries: list[dict[str, Any]] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        info = unit_info(unit)
        entries.append(
            {
                "name": unit.slug,
                "source": {"source": "local", "path": f"./plugins/{unit.slug}"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": info.category,
            }
        )
    payload = {
        "name": catalog.marketplace.name,
        "interface": {"displayName": catalog.marketplace.display_name},
        "plugins": entries,
    }
    return {CATALOG_PATH: json_bytes(payload)}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``adapters/configs/codex.config.toml`` (RFC 2.3).

    Emitted only when ``codex`` is enabled; one ``[mcp_servers.<id>]`` table per
    unit that targets ``codex`` and has an MCP entrypoint, with explicit
    ``startup_timeout_sec`` / ``tool_timeout_sec`` and forwarded optional env
    var NAMES (never values). ``extras`` maps tool slug -> extra name
    (round-2 M2); named units get the direct-reference install form.
    """
    if not catalog_enabled(catalog, id):
        return {}
    blocks: list[str] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        if mcp_entrypoint(unit) is None:
            continue
        blocks.append(_server_block(unit, (extras or {}).get(unit.slug)))
    header = (
        "# ViTools standalone MCP servers for OpenAI Codex (GENERATED - do not edit).\n"
        "# Merge into ~/.codex/config.toml or a trusted project .codex/config.toml.\n"
    )
    return {STANDALONE_PATH: toml_bytes(header + "".join(blocks))}


def _server_block(unit: Unit, extra: str | None = None) -> str:
    startup, timeout = timeouts(unit)
    env_names = list(unit.permissions.env_optional) if unit.permissions else []
    lines = [
        f"[mcp_servers.{server_name(unit)}]",
        'command = "uvx"',
        f"args = {toml_string_array(launch_args(unit, extra))}",
        f"startup_timeout_sec = {startup}",
        f"tool_timeout_sec = {timeout}",
    ]
    if env_names:
        lines.append(f"env_vars = {toml_string_array(env_names)}")
    lines.append("")
    return "\n".join(lines)
