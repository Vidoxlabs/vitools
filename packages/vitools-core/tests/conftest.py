"""Pytest fixtures for the vitools-core test suite.

The shared repo-building helpers formerly kept in this module live in
``vt_helpers.py`` so test modules import them from a normally named module:
importing helpers from the test runner's special configuration module collides
with other packages' configuration modules during root-anchored combined
collection. Test modules now use ``from vt_helpers import ...``.

Only the autouse ambient-environment scrub fixture remains here.
"""

from __future__ import annotations

import pytest

# Harness detection markers shared across all packages.
# R4-M0 package-level env scrubbing: self-contained scrub fixture so
# package-CWD invocations remain hermetic when root conftest.py is not loaded.
# No imports from root conftest — zero collision risk.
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
