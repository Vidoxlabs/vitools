"""Tests for the scaffolded visceral package stubs (WO-V0)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import visceral
from visceral.cli import main

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def test_version_is_semver() -> None:
    """The package version is a semver triple."""
    assert SEMVER_RE.fullmatch(visceral.__version__) is not None


def test_version_matches_pyproject() -> None:
    """``__init__.__version__`` is pinned to packages/visceral/pyproject.toml."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    assert data["project"]["version"] == visceral.__version__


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


def test_mcp_server_stub_main_is_callable() -> None:
    """The WO-V0 MCP stub exposes a callable ``main`` entry point."""
    from visceral import mcp_server

    assert callable(mcp_server.main)
