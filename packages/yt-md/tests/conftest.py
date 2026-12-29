"""Scrub ambient operator env vars so offline yt-md tests are deterministic.

R4-M0: developer shells and CI runners may carry YT_MD_* variables (workspace
overrides, proxy credentials, sheets IDs). This autouse fixture removes every
env var that yt-md reads at call time. Individual tests opt back in explicitly
via monkeypatch.setenv.
"""

from __future__ import annotations

import pytest

_YT_MD_ENV_VARS: tuple[str, ...] = (
    "YT_MD_WORKSPACE",
    "YT_MD_PROXY_URL",
    "YT_MD_WEBSHARE_USER",
    "YT_MD_WEBSHARE_PASS",
    "YT_MD_SHEETS_SPREADSHEET_ID",
    "YT_MD_DRIVE_FOLDER_ID",
    "YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON",
)


@pytest.fixture(autouse=True)
def _scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that yt-md reads, so tests are hermetic."""
    for var in _YT_MD_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
