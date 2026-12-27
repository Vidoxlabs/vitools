"""Mistral Vibe adapter (harness id ``mistral-vibe``).

Vibe loads Agent Plugins directories directly (no marketplace catalog of its
own), so this adapter owns only the standalone config
``adapters/configs/mistral-vibe.config.toml``. The root Agent Plugins
``plugin.json`` that Vibe requires in multi-marker folders is owned by
:mod:`agent_plugins`, which imports :func:`vibe_extension` from here so the
``ai.mistral.vibe`` extension can never disagree with anything else
(correction 1).

Correction 1: the ``ai.mistral.vibe`` extension requires ``schemaVersion: 1``
plus ``displayName`` and ``toolNamespace`` (slug with hyphens -> underscores).
Correction 4: each ``[[mcp_servers]]`` entry carries explicit
``startup_timeout_sec`` and ``tool_timeout_sec`` (client defaults 10 and 60 are
never relied upon).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    catalog_enabled,
    is_targeted,
    launch_args,
    mcp_entrypoint,
    server_name,
    timeouts,
    toml_bytes,
    toml_string,
    toml_string_array,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "mistral-vibe"

STANDALONE_PATH = PurePosixPath("adapters/configs/mistral-vibe.config.toml")
"""The only file this adapter owns."""

STANDALONE_PATHS: tuple[PurePosixPath, ...] = (STANDALONE_PATH,)


def vibe_extension(unit: Unit) -> dict[str, Any]:
    """Build the ``extensions["ai.mistral.vibe"]`` object (correction 1).

    Shared with :mod:`agent_plugins` (root envelope) so the extension is defined
    exactly once. Requires ``schemaVersion: 1``, ``displayName``, and
    ``toolNamespace`` (slug with hyphens replaced by underscores).
    """
    return {
        "schemaVersion": 1,
        "displayName": unit.display_name,
        "toolNamespace": unit.slug.replace("-", "_"),
    }


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Vibe consumes the root Agent Plugins envelope owned by ``agent_plugins``."""
    return {}


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Vibe has no marketplace catalog file."""
    return {}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``adapters/configs/mistral-vibe.config.toml`` (correction 4).

    Emitted only when ``mistral-vibe`` is in ``catalog.enabled_harnesses``.
    Lists one ``[[mcp_servers]]`` block per unit that targets ``mistral-vibe``
    and has an MCP entrypoint, with explicit timeouts. ``extras`` maps tool
    slug -> extra name (round-2 M2); named units get the direct-reference
    install form.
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
        "# ViTools standalone MCP servers for Mistral Vibe (GENERATED - do not edit).\n"
        "# Drop-in fragment for ~/.vibe/config.d/vitools.toml; Vibe merges it below\n"
        "# ~/.vibe/config.toml without clobbering UI-saved settings.\n"
    )
    return {STANDALONE_PATH: toml_bytes(header + "".join(blocks))}


def _server_block(unit: Unit, extra: str | None = None) -> str:
    startup, timeout = timeouts(unit)
    lines = [
        "[[mcp_servers]]",
        f"name = {toml_string(server_name(unit))}",
        'transport = "stdio"',
        'command = "uvx"',
        f"args = {toml_string_array(launch_args(unit, extra))}",
        f"startup_timeout_sec = {startup}",
        f"tool_timeout_sec = {timeout}",
        "",
    ]
    return "\n".join(lines)
