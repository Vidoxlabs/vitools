"""Tests for the scaffolded visceral package."""

from __future__ import annotations

import re

import visceral
from visceral.cli import main

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def test_version_is_semver() -> None:
    """The package version is a semver triple."""
    assert SEMVER_RE.fullmatch(visceral.__version__) is not None


def test_cli_help_exits_zero() -> None:
    """``--help`` exits with code 0."""
    try:
        main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("--help did not exit")


def test_cli_version_exits_zero() -> None:
    """``--version`` exits with code 0."""
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("--version did not exit")


def test_mcp_server_imports() -> None:
    """The MCP server module imports against the installed mcp SDK v2."""
    from visceral import mcp_server

    assert mcp_server.server.name == "visceral"
