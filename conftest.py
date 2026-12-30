"""Root-level pytest configuration: scrub ambient env vars for all package tests.

R4-M0: developer shells and CI runners carry harness markers (CLAUDECODE=1,
OPENCODE=1, etc.) and operator API keys. This autouse fixture removes every
env var that any ViTools package reads at call time, so offline tests are
deterministic regardless of the ambient shell. Individual tests opt back in
explicitly via monkeypatch.setenv.

Root conftest.py covers root-CWD and cross-package test runs, while
per-package conftest.py files provide defense-in-depth for package-CWD
invocations. Shared vitools-core helpers live in ``vt_helpers.py`` so no
``conftest`` module-name collision occurs during combined collection.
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

# Package-specific root/workspace overrides.
_ROOT_ENV_VARS: tuple[str, ...] = (
    "VISCERAL_ROOT",
    "CRUCIBLE_ROOT",
    "CRUCIBLE_SEARXNG_URL",
    "YT_MD_WORKSPACE",
)

# yt-md proxy and sheets credentials.
_YT_MD_ENV_VARS: tuple[str, ...] = (
    "YT_MD_PROXY_URL",
    "YT_MD_WEBSHARE_USER",
    "YT_MD_WEBSHARE_PASS",
    "YT_MD_SHEETS_SPREADSHEET_ID",
    "YT_MD_DRIVE_FOLDER_ID",
    "YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON",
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

_ALL_ENV_VARS: tuple[str, ...] = (
    _HARNESS_ENV_VARS + _ROOT_ENV_VARS + _YT_MD_ENV_VARS + _SECRET_ENV_VARS
)


@pytest.fixture(autouse=True)
def _scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that any ViTools package reads."""
    for var in _ALL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
