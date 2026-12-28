"""Lazy-import tests for the visceral CLI (WO-V1b, mirroring yt-md's).

Proves that ``visceral --version`` and ``visceral --help`` never import the
heavy modules (orchestrator/planner/learning/bootstrap/doctor/mcp_server/
triage/leases/db, pydantic, mcp): the CLI's module level is stdlib + the
light visceral modules only, and heavy imports happen INSIDE command
functions. The import blocker uses ``find_spec`` (the 3.12 hook); a
negative control proves the blocker actually blocks.
"""

from __future__ import annotations

import subprocess
import sys

HEAVY_MODULES = (
    "visceral.orchestrator",
    "visceral.planner",
    "visceral.learning",
    "visceral.bootstrap",
    "visceral.doctor",
    "visceral.mcp_server",
    "visceral.triage",
    "visceral.leases",
    "visceral.db",
    "pydantic",
    "mcp",
)

BLOCKER_PREAMBLE = """
import sys

HEAVY = (
    "visceral.orchestrator",
    "visceral.planner",
    "visceral.learning",
    "visceral.bootstrap",
    "visceral.doctor",
    "visceral.mcp_server",
    "visceral.triage",
    "visceral.leases",
    "visceral.db",
    "pydantic",
    "mcp",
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
    import visceral.orchestrator  # noqa: F401
except ImportError:
    print("blocker-active")
else:
    raise SystemExit("BLOCKER INERT: visceral.orchestrator imported despite the blocker")
"""
)

VERSION_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from visceral.cli import main

try:
    main(["--version"])
except SystemExit as exc:
    assert exc.code == 0, exc.code
else:
    raise AssertionError("--version should exit")

for module in HEAVY:
    assert module not in sys.modules, f"{module} was imported eagerly"
print("version-lazy-ok")
"""
)

HELP_SCRIPT = (
    BLOCKER_PREAMBLE
    + """
from visceral.cli import main

try:
    main(["--help"])
except SystemExit as exc:
    assert exc.code == 0, exc.code
else:
    raise AssertionError("--help should exit")

for module in HEAVY:
    assert module not in sys.modules, f"{module} was imported eagerly"
print("help-lazy-ok")
"""
)


def run_script(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        timeout=120,
        check=False,
        text=True,
        stdin=subprocess.DEVNULL,
    )


def test_import_blocker_negative_control() -> None:
    """The blocker must actually block; otherwise the other tests are vacuous."""
    proc = run_script(NEGATIVE_CONTROL_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "blocker-active" in proc.stdout


def test_version_flag_works_without_heavy_modules() -> None:
    """--version exits 0 with every heavy module blocked, importing none."""
    proc = run_script(VERSION_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "0.1.0" in proc.stdout
    assert "version-lazy-ok" in proc.stdout


def test_help_flag_works_without_heavy_modules() -> None:
    """--help exits 0 with every heavy module blocked, importing none."""
    proc = run_script(HELP_SCRIPT)
    assert proc.returncode == 0, proc.stderr
    assert "help-lazy-ok" in proc.stdout
