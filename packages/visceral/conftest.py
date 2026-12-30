"""Scrub ambient harness/operator env vars so offline tests are deterministic.

R4-M0 experimental fix (isolated worktree): self-contained package-level
conftest.py. pytest loads this file for any test under packages/visceral/
regardless of rootdir, because it sits between rootdir and the test files.
No imports from root conftest or shared modules — zero collision risk.

Individual tests opt back in explicitly via monkeypatch.setenv.
"""

from __future__ import annotations

import pytest

# Harness detection markers (visceral.bootstrap._ENV_MARKERS).
_HARNESS_ENV_VARS: tuple[str, ...] = (
    "CLAUDECODE",
    "CODEX_HOME",
    "CURSOR_AGENT",
    "VIBE_HOME",
    "ANTIGRAVITY_AGENT",
    "OPENCODE",
)

# Visceral coordination root override.
_VISCERAL_ENV_VARS: tuple[str, ...] = ("VISCERAL_ROOT",)


@pytest.fixture(autouse=True)
def _visceral_scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that visceral reads, so tests are hermetic."""
    for var in _HARNESS_ENV_VARS + _VISCERAL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
