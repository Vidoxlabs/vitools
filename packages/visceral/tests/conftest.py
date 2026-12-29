"""Scrub ambient harness/operator env vars so offline tests are deterministic.

R4-M0: the visceral harness-detection tests assume a clean environment, but
developer shells and CI runners often carry CLAUDECODE=1, OPENCODE=1, etc.
This autouse fixture removes every env var that visceral reads at import or
call time. Individual tests opt back in explicitly via monkeypatch.setenv.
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
def _scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that visceral reads, so tests are hermetic."""
    for var in _HARNESS_ENV_VARS + _VISCERAL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
