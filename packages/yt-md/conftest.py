"""Scrub ambient operator env vars so offline yt-md tests are deterministic.

R4-M0 experimental fix (isolated worktree): self-contained package-level
conftest.py. pytest loads this file for any test under packages/yt-md/
regardless of rootdir, because it sits between rootdir and the test files.
No imports from root conftest or shared modules — zero collision risk.

Individual tests opt back in explicitly via monkeypatch.setenv.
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
def _ytmd_scrub_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient env var that yt-md reads, so tests are hermetic."""
    for var in _YT_MD_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
