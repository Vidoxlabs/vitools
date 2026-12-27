"""Cursor adapter (harness id ``cursor``).

Owns the per-plugin ``.cursor-plugin/plugin.json``, the Cursor marketplace
catalog ``.cursor-plugin/marketplace.json``, and the standalone configs
``adapters/configs/cursor.mcp.json`` and ``adapters/configs/cursor-deeplinks.md``.

Correction 9: the Cursor marketplace requires top-level ``name``, ``owner.name``,
and ``plugins[]`` with ``name`` and ``source``; ``description`` and ``version``
go under ``metadata``. Correction 5: Cursor files do NOT carry the Claude-format
``timeout`` field. Deeplinks base64url-encode a compact JSON transport payload
(RFC 2.3); a test decodes it back and asserts round-trip equality.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    author_object,
    catalog_enabled,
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

id: str = "cursor"

CATALOG_PATH = PurePosixPath(".cursor-plugin", "marketplace.json")
STANDALONE_MCP_PATH = PurePosixPath("adapters/configs/cursor.mcp.json")
STANDALONE_DEEPLINKS_PATH = PurePosixPath("adapters/configs/cursor-deeplinks.md")

CATALOG_PATHS: tuple[PurePosixPath, ...] = (CATALOG_PATH,)
STANDALONE_PATHS: tuple[PurePosixPath, ...] = (
    STANDALONE_MCP_PATH,
    STANDALONE_DEEPLINKS_PATH,
)

DEEPLINK_SCHEME = "cursor://anysphere.cursor-deeplink/mcp/install"


def deeplink_config_json(unit: Unit, extra: str | None = None) -> str:
    """Return the compact JSON transport payload that the deeplink encodes.

    ``extra`` selects the direct-reference install form (round-2 M2).
    """
    payload = {"command": launch_command(unit), "args": launch_args(unit, extra)}
    return json.dumps(payload, separators=(",", ":"))


def deeplink_url(unit: Unit, extra: str | None = None) -> str:
    """Return the Cursor one-click install deeplink for the unit's MCP server.

    ``cursor://anysphere.cursor-deeplink/mcp/install?name=<server>&config=<b64url>``
    where ``config`` is the base64url of the compact JSON from
    :func:`deeplink_config_json` (padding retained, matching the RFC example).
    """
    compact = deeplink_config_json(unit, extra)
    encoded = base64.urlsafe_b64encode(compact.encode("utf-8")).decode("ascii")
    return f"{DEEPLINK_SCHEME}?name={server_name(unit)}&config={encoded}"


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``plugins/<slug>/.cursor-plugin/plugin.json`` when ``cursor`` is targeted."""
    if not is_targeted(unit, catalog, id):
        return {}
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
    if info.keywords:
        payload["keywords"] = list(info.keywords)
    return {plugin_path(unit, ".cursor-plugin", "plugin.json"): json_bytes(payload)}


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``.cursor-plugin/marketplace.json`` (correction 9 shape)."""
    if not catalog_enabled(catalog, id):
        return {}
    entries: list[dict[str, Any]] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        entries.append(
            {
                "name": unit.slug,
                "source": f"./plugins/{unit.slug}",
                "metadata": {
                    "description": short_description(unit),
                    "version": unit.version,
                },
            }
        )
    payload = {
        "name": catalog.marketplace.name,
        "owner": {"name": catalog.owner.name},
        "plugins": entries,
    }
    return {CATALOG_PATH: json_bytes(payload)}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``cursor.mcp.json`` (no timeout, correction 5) and ``cursor-deeplinks.md``.

    ``extras`` maps tool slug -> extra name (round-2 M2); named units get the
    direct-reference install form in their server entry and deeplink.
    """
    if not catalog_enabled(catalog, id):
        return {}
    servers: dict[str, Any] = {}
    deeplink_lines: list[str] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        if mcp_entrypoint(unit) is None:
            continue
        extra = (extras or {}).get(unit.slug)
        # Correction 5: Cursor files do NOT get the Claude-format timeout field.
        servers[server_name(unit)] = {
            "command": launch_command(unit),
            "args": launch_args(unit, extra),
        }
        deeplink_lines.append(f"- [{unit.slug}]({deeplink_url(unit, extra)})")
    files: dict[PurePosixPath, bytes] = {STANDALONE_MCP_PATH: json_bytes({"mcpServers": servers})}
    header = (
        "# Cursor one-click MCP install deeplinks (GENERATED - do not edit).\n"
        "#\n"
        "# Free/Pro: open a link below, or copy `adapters/configs/cursor.mcp.json` into\n"
        "# ~/.cursor/mcp.json. Teams/Enterprise: import the team marketplace instead.\n"
        "\n"
    )
    body = "\n".join(deeplink_lines)
    if body:
        body += "\n"
    files[STANDALONE_DEEPLINKS_PATH] = (header + body).encode("utf-8")
    return files
