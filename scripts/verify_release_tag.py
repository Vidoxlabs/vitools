"""Verify a per-tool release tag against the tool manifests.

Usage: ``uv run python scripts/verify_release_tag.py <tag>``

Tag format is ``<tool>-v<version>`` (for example ``yt-md-v0.1.0``). On success
the script prints GitHub Actions output lines (``tool=...``, ``package=...``,
``version=...``) to stdout so a workflow can append them to ``$GITHUB_OUTPUT``;
on any mismatch it prints the reason to stderr and exits 1. Bad usage exits 2.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from vitools_core.manifest import load_units, resolve_root

TAG_RE = re.compile(
    r"^(?P<tool>[a-z0-9]+(?:-[a-z0-9]+)*)-v"
    r"(?P<version>(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$"
)


def main(argv: list[str]) -> int:
    """Verify argv[1] as a release tag; print outputs on success."""
    if len(argv) != 2:
        print("usage: verify_release_tag.py <tag>", file=sys.stderr)
        return 2
    tag = argv[1]
    match = TAG_RE.fullmatch(tag)
    if match is None:
        print(f"error: tag {tag!r} does not match <tool>-v<version>", file=sys.stderr)
        return 1
    tool_slug = match.group("tool")
    version = match.group("version")

    root = resolve_root(Path(__file__).resolve().parent.parent)
    units, errors = load_units(root)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    for unit in units:
        if unit.kind != "tool":
            continue
        if unit.slug == tool_slug and unit.version == version:
            package = (
                unit.runtime.package_name if unit.runtime is not None else f"vitools-{tool_slug}"
            )
            print(f"tool={unit.slug}")
            print(f"package={package}")
            print(f"version={unit.version}")
            return 0
    print(
        f"error: no tool manifest matches tag {tag!r} (name {tool_slug!r}, version {version!r})",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
