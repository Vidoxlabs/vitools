"""Harness adapter registry for the ViTools generator.

Each harness is one module in this package exposing a module-level ``id`` string
and three pure functions -- ``plugin_files(unit, catalog)``,
``catalog_files(units, catalog)``, and ``standalone_files(units, catalog)`` --
returning ``dict[PurePosixPath, bytes]`` of repo-root-relative paths to
deterministic file bytes. The modules structurally satisfy the
:class:`HarnessAdapter` protocol (verified under ``mypy --strict``; modules do
not bind ``self``, so the functions take the explicit arguments shown).

Adapters are PURE: no disk, network, clock, or environment access. The
generator (:mod:`vitools_core.generator`) is the only component that reads or
writes the filesystem.

Adding a harness means: one new adapter module here + registry entries in
:data:`ADAPTERS` (import line + tuple entry) + one schema enum value in EACH
of the three schema files (`schemas/vitool.schema.json`,
`schemas/bundle.schema.json`, `schemas/catalog.schema.json`) + the
golden-fixture repo in ``tests/conftest.py`` + golden fixtures. See
``docs/adding-a-harness.md`` for the full measured procedure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Protocol

from vitools_core.adapters import (
    agent_plugins,
    antigravity,
    claude_code,
    codex,
    cursor,
    mistral_vibe,
    opencode,
    skills_sh,
)
from vitools_core.manifest import CatalogManifest, Unit


class HarnessAdapter(Protocol):
    """Structural interface implemented by each adapter MODULE."""

    id: str

    def plugin_files(self, unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]: ...

    def catalog_files(
        self, units: Sequence[Unit], catalog: CatalogManifest
    ) -> dict[PurePosixPath, bytes]: ...

    def standalone_files(
        self,
        units: Sequence[Unit],
        catalog: CatalogManifest,
        extras: Mapping[str, str] | None = None,
    ) -> dict[PurePosixPath, bytes]:
        """Standalone config files; ``extras`` maps tool slug -> extra name.

        Round-2 M2: when ``extras`` names an extra for a unit, that unit's
        server entries use the direct-reference install form
        (``<package>[<extra>] @ git+...``) so the printed config installs the
        base package plus the extra. ``None`` (the default, used by ``sync``)
        keeps the base-install form, so committed configs stay light.
        """
        ...


ADAPTERS: dict[str, HarnessAdapter] = {
    module.id: module
    for module in (
        claude_code,
        codex,
        cursor,
        mistral_vibe,
        antigravity,
        opencode,
        agent_plugins,
        skills_sh,
    )
}
"""Registry mapping harness id -> adapter module."""


def _declared_paths(attr: str) -> tuple[PurePosixPath, ...]:
    """Union a per-adapter path constant (e.g. ``CATALOG_PATHS``) across adapters."""
    paths: list[PurePosixPath] = []
    for module in ADAPTERS.values():
        declared = getattr(module, attr, ())
        paths.extend(declared)
    return tuple(paths)


CATALOG_LEVEL_PATHS: tuple[PurePosixPath, ...] = _declared_paths("CATALOG_PATHS")
"""Every catalog-level path any adapter can emit (for stale-file recognition)."""

STANDALONE_LEVEL_PATHS: tuple[PurePosixPath, ...] = _declared_paths("STANDALONE_PATHS")
"""Every standalone-config path any adapter can emit (for stale-file recognition)."""
