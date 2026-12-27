"""OpenCode adapter (harness id ``opencode``).

Owns only the standalone config ``adapters/configs/opencode.jsonc``.
``plugin_files`` and ``catalog_files`` return empty dicts: OpenCode consumes the
root Agent Plugins envelope (owned by :mod:`agent_plugins`) or repo-level files
owned by others.

Correction 3: ``timeout`` is an OBJECT in milliseconds, not one number:
``{"startup": ..., "catalog": ..., "execution": ...}``. Servers sit under
``mcp.servers.<id>`` with ``"type": "local"``, a string-array ``command``, and
``codemode: false``. The file is emitted as pure JSON (valid JSONC) so it parses
with ``json.loads``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    LAUNCH_COMMAND,
    OPENCODE_CONFIG_SCHEMA,
    catalog_enabled,
    is_targeted,
    json_bytes,
    launch_args,
    mcp_entrypoint,
    opencode_timeout,
    server_name,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "opencode"

STANDALONE_PATH = PurePosixPath("adapters/configs/opencode.jsonc")

STANDALONE_PATHS: tuple[PurePosixPath, ...] = (STANDALONE_PATH,)


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """OpenCode consumes the root envelope owned by ``agent_plugins``."""
    return {}


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """OpenCode has no marketplace catalog file."""
    return {}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """Build ``adapters/configs/opencode.jsonc`` (correction 3 timeout object).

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
        servers[server_name(unit)] = {
            "type": "local",
            "command": [LAUNCH_COMMAND, *launch_args(unit, extra)],
            "codemode": False,
            "timeout": opencode_timeout(unit),
        }
    payload = {
        "$schema": OPENCODE_CONFIG_SCHEMA,
        "mcp": {"servers": servers},
    }
    return {STANDALONE_PATH: json_bytes(payload)}
