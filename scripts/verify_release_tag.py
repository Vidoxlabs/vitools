"""Verify a per-tool release tag against the tool manifests.

Usage: ``uv run python scripts/verify_release_tag.py <tag>``

Tag format is ``<tool>-v<version>`` (for example ``yt-md-v0.1.0``). On success
the script prints GitHub Actions output lines (``tool=...``, ``package=...``,
``version=...``) to stdout so a workflow can append them to ``$GITHUB_OUTPUT``;
on any mismatch it prints the reason to stderr and exits 1. Bad usage exits 2.

The parsing and matching logic is importable (``parse_release_tag``,
``verify_tag``) so ``scripts/release.py`` — the single release script that
both CI and the release workflow call — reuses it instead of duplicating it
(decision recorded in docs/decisions.md, 2026-12-27 R2-M4).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from vitools_core.manifest import Unit, load_units, resolve_root

TAG_RE = re.compile(
    r"^(?P<tool>[a-z0-9]+(?:-[a-z0-9]+)*)-v"
    r"(?P<version>(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$"
)


@dataclass(frozen=True)
class TagParts:
    """A parsed ``<tool>-v<version>`` release tag."""

    tool: str
    version: str


@dataclass(frozen=True)
class TagVerification:
    """The outcome of verifying one tag against the repository manifests.

    Exactly one of ``unit`` / ``error`` is set: ``unit`` on a match, ``error``
    (a human-readable refusal reason) otherwise.
    """

    unit: Unit | None
    error: str | None

    @property
    def ok(self) -> bool:
        """True when the tag matched a tool manifest."""
        return self.unit is not None and self.error is None


def parse_release_tag(tag: str) -> TagParts | None:
    """Parse ``<tool>-v<version>``; return None when the tag is malformed."""
    match = TAG_RE.fullmatch(tag)
    if match is None:
        return None
    return TagParts(tool=match.group("tool"), version=match.group("version"))


def verify_tag(root: Path, tag: str) -> TagVerification:
    """Verify ``tag`` against the tool manifests under ``root``.

    The refusal reasons are distinct so callers (and tests) can tell them
    apart: malformed tag, unknown slug, a slug that belongs to a bundle
    (bundles have no release tags), and a version mismatch.
    """
    parts = parse_release_tag(tag)
    if parts is None:
        return TagVerification(
            None,
            f"tag {tag!r} is malformed: expected <tool>-v<version> (for example yt-md-v0.1.0)",
        )
    units, errors = load_units(root)
    if errors:
        return TagVerification(
            None, "manifest errors: " + "; ".join(str(error) for error in errors)
        )
    named = [unit for unit in units if unit.slug == parts.tool]
    if not named:
        return TagVerification(
            None, f"unknown tool {parts.tool!r}: no tool or bundle manifest has that name"
        )
    tools = [unit for unit in named if unit.kind == "tool"]
    if not tools:
        return TagVerification(
            None, f"{parts.tool!r} is a bundle, not a tool: only tools have release tags"
        )
    unit = tools[0]
    if unit.version != parts.version:
        return TagVerification(
            None,
            f"version mismatch: tag {tag!r} says {parts.version} but the "
            f"{unit.slug} manifest declares {unit.version}",
        )
    return TagVerification(unit, None)


def main(argv: list[str]) -> int:
    """Verify argv[1] as a release tag; print outputs on success."""
    if len(argv) != 2:
        print("usage: verify_release_tag.py <tag>", file=sys.stderr)
        return 2
    tag = argv[1]

    root = resolve_root(Path(__file__).resolve().parent.parent)
    result = verify_tag(root, tag)
    if not result.ok or result.unit is None:
        print(f"error: {result.error}", file=sys.stderr)
        return 1
    unit = result.unit
    package = unit.runtime.package_name if unit.runtime is not None else f"vitools-{unit.slug}"
    print(f"tool={unit.slug}")
    print(f"package={package}")
    print(f"version={unit.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
