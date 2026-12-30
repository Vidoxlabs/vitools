"""Scrub ambient operator env vars so offline crucible tests are deterministic.

R4-M0 experimental fix (isolated worktree): self-contained package-level
conftest.py. pytest loads this file for any test under packages/crucible/
regardless of rootdir, because it sits between rootdir and the test files.
No imports from root conftest or shared modules — zero collision risk.

Individual tests opt back in explicitly via monkeypatch.setenv.
"""

from __future__ import annotations

import pytest

# Root/session override and search provider URL.
_CRUCIBLE_ENV_VARS: tuple[str, ...] = (
    "CRUCIBLE_ROOT",
    "CRUCIBLE_SEARXNG_URL",
)

# Secret API keys and tokens (mirrors crucible.security.SECRET_ENV_VARS plus
# GITHUB_TOKEN used by the optional GitHub REST seam).
_SECRET_ENV_VARS: tuple[str, ...] = (
    "PARALLEL_API_KEY",
    "EXA_API_KEY",
    "BRAVE_API_KEY",
    "JINA_API_KEY",
    "FIRECRAWL_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
    "OPENALEX_API_KEY",
    "E2B_API_KEY",
    "MODAL_TOKEN_ID",
    "MODAL_TOKEN_SECRET",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "GITHUB_TOKEN",
)


@pytest.fixture(autouse=True)
def _crucible_scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that crucible reads, so tests are hermetic."""
    for var in _CRUCIBLE_ENV_VARS + _SECRET_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
