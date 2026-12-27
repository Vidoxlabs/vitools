"""Google Antigravity adapter (harness id ``antigravity``).

Owns the per-plugin ``.antigravity-plugin/plugin.json`` and the plugin-root
``mcp_config.json``, plus the standalone config
``adapters/configs/antigravity.mcp_config.json``.

Correction 8: ``timeoutSeconds`` = max(``startup_timeout_seconds``,
``timeout_seconds``). Antigravity reads ``.antigravity-plugin/plugin.json``
before the root ``plugin.json``. Its docs note some warnings are expected in
multi-harness folders (e.g. an ignored ``.mcp.json``); ``agy plugin validate
--strict`` is therefore NOT a hard gate anywhere.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    ANTIGRAVITY_PLUGIN_SCHEMA,
    antigravity_timeout_seconds,
    author_object,
    catalog_enabled,
    is_targeted,
    json_bytes,
    launch_args,
    launch_command,
    mcp_entrypoint,
    plugin_path,
    server_name,
    unit_info,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "antigravity"

STANDALONE_PATH = PurePosixPath("adapters/configs/antigravity.mcp_config.json")

STANDALONE_PATHS: tuple[PurePosixPath, ...] = (STANDALONE_PATH,)


def _mcp_config_payload(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build an Antigravity ``mcp_config.json`` payload (correction 8 timeout).

    ``extras`` maps tool slug -> extra name (round-2 M2); named units get the
    direct-reference install form. ``plugin_files`` never passes extras, so
    committed plugin configs keep the base-install form.
    """
    servers: dict[str, Any] = {}
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        if mcp_entrypoint(unit) is None:
            continue
        extra = (extras or {}).get(unit.slug)
        servers[server_name(unit)] = {
            "command": launch_command(unit),
            "args": launch_args(unit, extra),
            "timeoutSeconds": antigravity_timeout_seconds(unit),
        }
    return {"mcpServers": servers}


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``.antigravity-plugin/plugin.json`` and plugin-root ``mcp_config.json``."""
    if not is_targeted(unit, catalog, id):
        return {}
    info = unit_info(unit)
    plugin: dict[str, Any] = {
        "$schema": ANTIGRAVITY_PLUGIN_SCHEMA,
        "name": unit.slug,
        "displayName": unit.display_name,
        "version": unit.version,
        "description": unit.description,
        "author": author_object(unit),
    }
    logo = getattr(info, "antigravity_logo", None) or info.logo
    if logo:
        plugin["logo"] = logo
    prompts = getattr(info, "suggested_prompts", None) or []
    if prompts:
        plugin["suggestedPrompts"] = list(prompts)
    files: dict[PurePosixPath, bytes] = {
        plugin_path(unit, ".antigravity-plugin", "plugin.json"): json_bytes(plugin)
    }
    if mcp_entrypoint(unit) is not None:
        files[plugin_path(unit, "mcp_config.json")] = json_bytes(
            _mcp_config_payload([unit], catalog)
        )
    return files


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Antigravity has no repo marketplace catalog file."""
    return {}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``adapters/configs/antigravity.mcp_config.json`` (correction 8).

    ``extras`` maps tool slug -> extra name (round-2 M2).
    """
    if not catalog_enabled(catalog, id):
        return {}
    return {STANDALONE_PATH: json_bytes(_mcp_config_payload(units, catalog, extras))}
