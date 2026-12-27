"""Generic Agent Plugins 1.0.0 adapter (harness id ``agent-plugins``).

Owns the root envelope ``plugins/<slug>/plugin.json`` and ``mcp.json`` that
Mistral Vibe, Codex, Cursor, and VS Code Copilot read. Both conform to the
CLOSED Agent Plugins 1.0.0 schemas (RFC 1.1/2.3): ``plugin.json`` permits only
``$schema``, ``name``, ``version``, ``description``, ``author``, ``homepage``,
``repository``, ``license``, ``keywords``, ``extensions`` (no top-level
``displayName`` in 1.0.0); ``mcp.json`` permits only ``$schema`` and
``mcpServers`` with an explicit ``"type": "stdio"`` per server and NO timeout
field (correction 7).

The root envelope is emitted when ``agent-plugins`` OR ``mistral-vibe`` is in
the unit's effective targets (Vibe refuses multi-marker folders that lack a
root Agent Plugins ``plugin.json``). ``mcp.json`` is emitted only when the unit
has an MCP entrypoint. Harness extensions are built by the shared functions in
:mod:`mistral_vibe` (correction 1) and :mod:`codex` (correction 2) and included
only when the corresponding harness is targeted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.codex import codex_interface
from vitools_core.adapters.common import (
    AGENT_PLUGINS_MCP_SCHEMA,
    AGENT_PLUGINS_PLUGIN_SCHEMA,
    author_object,
    is_targeted,
    json_bytes,
    launch_args,
    launch_command,
    mcp_entrypoint,
    plugin_path,
    server_name,
    unit_info,
)
from vitools_core.adapters.mistral_vibe import vibe_extension
from vitools_core.manifest import CatalogManifest, Unit

id: str = "agent-plugins"

# Harness ids whose targeting triggers the root envelope (RFC 1.3).
_ROOT_ENVELOPE_TRIGGERS: tuple[str, ...] = ("agent-plugins", "mistral-vibe")


def _root_envelope_needed(unit: Unit, catalog: CatalogManifest) -> bool:
    return any(is_targeted(unit, catalog, trigger) for trigger in _ROOT_ENVELOPE_TRIGGERS)


def _extensions(unit: Unit, catalog: CatalogManifest) -> dict[str, Any]:
    """Build the ``extensions`` object, including only targeted harnesses."""
    extensions: dict[str, Any] = {}
    if is_targeted(unit, catalog, "mistral-vibe"):
        extensions["ai.mistral.vibe"] = vibe_extension(unit)
    if is_targeted(unit, catalog, "codex"):
        # Correction 2: display fields nest under "interface", not directly here.
        extensions["com.openai"] = {"interface": codex_interface(unit)}
    if is_targeted(unit, catalog, "antigravity"):
        extensions["com.google.antigravity"] = {}
    return extensions


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build the root ``plugin.json`` (and ``mcp.json`` when the unit has MCP)."""
    if not _root_envelope_needed(unit, catalog):
        return {}
    files: dict[PurePosixPath, bytes] = {}
    info = unit_info(unit)
    plugin: dict[str, Any] = {
        "$schema": AGENT_PLUGINS_PLUGIN_SCHEMA,
        "name": unit.slug,
        "version": unit.version,
        "description": unit.description,
        "author": author_object(unit),
    }
    if info.homepage:
        plugin["homepage"] = info.homepage
    if info.repository:
        plugin["repository"] = info.repository
    plugin["license"] = info.license
    if info.keywords:
        plugin["keywords"] = list(info.keywords)
    extensions = _extensions(unit, catalog)
    if extensions:
        plugin["extensions"] = extensions
    files[plugin_path(unit, "plugin.json")] = json_bytes(plugin)

    if mcp_entrypoint(unit) is not None:
        files[plugin_path(unit, "mcp.json")] = json_bytes(_mcp_payload(unit))
    return files


def _mcp_payload(unit: Unit) -> dict[str, Any]:
    """Build the closed Agent Plugins ``mcp.json`` payload (no timeout field)."""
    return {
        "$schema": AGENT_PLUGINS_MCP_SCHEMA,
        "mcpServers": {
            server_name(unit): {
                "type": "stdio",
                "command": launch_command(unit),
                "args": launch_args(unit),
            }
        },
    }


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Agent Plugins has no root marketplace catalog file of its own."""
    return {}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Agent Plugins has no standalone config file."""
    return {}
