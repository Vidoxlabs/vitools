"""skills.sh / ``npx skills`` adapter (harness id ``skills-sh``).

Owns only the root registry ``skills.sh.json``. ``plugin_files`` and
``standalone_files`` return empty dicts: skills.sh indexes the canonical
top-level ``skills/`` directories directly and needs no per-plugin envelope.

Correction 10: ``$schema`` is ``https://skills.sh/schemas/skills.sh.schema.json``
and ``groupings[]`` each carry ``title``, ``description``, and ``skills``.
The published schema (fetched 2026-12-26) requires ``skills[]`` items to be
strings ("Skill names or slugs", maxLength 120) with ``minItems: 1``, so
entries are emitted as slug strings and units without skills are skipped.
Groupings are built per unit that targets ``skills-sh``, listing that unit's
claimed skills.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from vitools_core.adapters.common import (
    SKILLS_SH_SCHEMA,
    catalog_enabled,
    is_targeted,
    json_bytes,
)
from vitools_core.manifest import CatalogManifest, Unit

id: str = "skills-sh"

CATALOG_PATH = PurePosixPath("skills.sh.json")

CATALOG_PATHS: tuple[PurePosixPath, ...] = (CATALOG_PATH,)


def plugin_files(unit: Unit, catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """skills.sh indexes canonical ``skills/`` folders; no per-plugin envelope."""
    return {}


def catalog_files(units: Sequence[Unit], catalog: CatalogManifest) -> dict[PurePosixPath, bytes]:
    """Build ``skills.sh.json`` (correction 10 shape)."""
    if not catalog_enabled(catalog, id):
        return {}
    groupings: list[dict[str, Any]] = []
    for unit in units:
        if not is_targeted(unit, catalog, id):
            continue
        # The published schema requires skills[] items to be slug strings
        # with minItems 1: emit names only, and skip skill-less units so the
        # output always validates.
        skills = [ref.name for ref in unit.skills]
        if not skills:
            continue
        groupings.append(
            {
                "title": unit.display_name,
                "description": unit.description,
                "skills": skills,
            }
        )
    payload = {
        "$schema": SKILLS_SH_SCHEMA,
        "groupings": groupings,
    }
    return {CATALOG_PATH: json_bytes(payload)}


def standalone_files(
    units: Sequence[Unit],
    catalog: CatalogManifest,
    extras: Mapping[str, str] | None = None,
) -> dict[PurePosixPath, bytes]:
    """skills.sh has no standalone config file."""
    return {}
