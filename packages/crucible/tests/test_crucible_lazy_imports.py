"""Lazy-import tests for the crucible CLI (M1, mirroring visceral's).

Proves that ``crucible --version`` and ``crucible --help`` never import the
heavy modules (doctor, db, claims, handoff, mcp_server, sources, search,
fetch, enrich, corpus, the optional lancedb/fastembed vector deps, pydantic,
mcp, httpx, yaml): the CLI's module level is
stdlib + the light crucible modules only, and heavy imports happen INSIDE
command functions. The import blocker uses ``find_spec`` (the 3.12 hook); a
negative control proves the blocker actually blocks.
"""

from __future__ import annotations

import subprocess
import sys

HEAVY_MODULES = (
    "crucible.doctor",
    "crucible.db",
    "crucible.claims",
    "crucible.handoff",
    "crucible.mcp_server",
    "crucible.sources",
    "crucible.search",
    "crucible.fetch",
    "crucible.enrich",
    "crucible.corpus",
    "crucible.trial",
    "crucible.eval",
    "crucible.otel",
    "crucible.sandbox",
    "crucible.state",
    "lancedb",
    "fastembed",
    "pydantic",
    "mcp",
    "httpx",
    "yaml",
)

BLOCKER_PREAMBLE = """
import sys

HEAVY = (
    "crucible.doctor",
    "crucible.db",
    "crucible.claims",
    "crucible.handoff",
    "crucible.mcp_server",
    "crucible.sources",
    "crucible.search",
    "crucible.fetch",
    "crucible.enrich",
    "crucible.corpus",
    "crucible.trial",
    "crucible.eval",
    "crucible.otel",
    "crucible.sandbox",
    "crucible.state",
    "lancedb",
    "fastembed",
    "pydantic",
    "mcp",
    "httpx",
    "yaml",
)

class Blocker:
    \"\"\"Meta-path finder that raises ImportError for heavy modules (3.12 find_spec).\"\"\"

    def find_spec(self, name, path=None, target=None):
        for heavy in HEAVY:
            if name == heavy or name.startswith(heavy + "."):
                raise ImportError(f"blocked heavy import: {name}")
        return None

sys.meta_path.insert(0, Blocker())
"""

NEGATIVE_CONTROL_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
try:
    import pydantic  # noqa: F401
except ImportError:
    print("blocked-ok")
else:
    raise SystemExit("blocker failed to block pydantic")
"""
)

VERSION_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from crucible.cli import main
try:
    main(["--version"])
except SystemExit as exc:
    raise SystemExit(exc.code)
"""
)

HELP_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from crucible.cli import main
try:
    main(["--help"])
except SystemExit as exc:
    raise SystemExit(exc.code)
"""
)


def _run(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_blocker_negative_control() -> None:
    """The blocker actually blocks (guards against a vacuous test)."""
    result = _run(NEGATIVE_CONTROL_SCRIPT)
    assert result.returncode == 0, result.stderr
    assert "blocked-ok" in result.stdout


def test_version_works_with_heavy_imports_blocked() -> None:
    result = _run(VERSION_SCRIPT)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().startswith("crucible ")


def test_help_works_with_heavy_imports_blocked() -> None:
    result = _run(HELP_SCRIPT)
    assert result.returncode == 0, result.stderr
    assert "doctor" in result.stdout


SURFACE_HELP_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from crucible.cli import main
for argv in (
    ["doctor", "--help"],
    ["state", "--help"],
    ["session", "--help"],
    ["search", "--help"],
    ["fetch", "--help"],
    ["enrich", "--help"],
    ["corpus", "--help"],
    ["claim", "--help"],
    ["trial", "--help"],
    ["eval", "--help"],
):
    try:
        main(argv)
    except SystemExit as exc:
        if exc.code != 0:
            raise
"""
)


def test_nested_help_covers_new_surface_with_heavy_imports_blocked() -> None:
    result = _run(SURFACE_HELP_SCRIPT)
    assert result.returncode == 0, result.stderr
    for name in (
        "init",
        "status",
        "list",
        "node-add",
        "node-complete",
        "gap-push",
        "gap-pop",
        "compress",
        "ingest-yt",
        "handoff-visceral",
        "index",
        "keyword",
        "semantic",
        "read",
        "add",
        "adjudicate",
        "verify-report",
        "exec-script",
        "replicate",
        "bfts",
        "hake-gain",
        "fact-check",
    ):
        assert name in result.stdout, name
