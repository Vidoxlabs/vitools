"""Pytest fixtures for the vitools-core test suite.

The shared repo-building helpers formerly kept in this module were extracted
verbatim into ``vt_helpers.py`` (isolated env-scrub worktree) so test modules
import them from a normally named module: importing helpers from the test
runner's special configuration module collides with other packages'
configuration modules during root-anchored combined collection. Test modules
now use ``from vt_helpers import ...``.

Only the autouse ambient-environment scrub fixture remains here.
"""

from __future__ import annotations

import pytest

# Harness detection markers shared across all packages.
# R4-M0 experimental fix (isolated worktree): self-contained scrub fixture
# added back here because the root conftest.py is not loaded for package-CWD
# invocations. No imports from root conftest — zero collision risk.
_HARNESS_ENV_VARS: tuple[str, ...] = (
    "CLAUDECODE",
    "CODEX_HOME",
    "CURSOR_AGENT",
    "VIBE_HOME",
    "ANTIGRAVITY_AGENT",
    "OPENCODE",
)


@pytest.fixture(autouse=True)
def _core_scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove ambient harness markers so tests are hermetic."""
    for var in _HARNESS_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
