"""Tests for the scaffolded crucible package."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import crucible
from crucible.cli import main

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def test_version_is_semver() -> None:
    """The package version is a semver triple."""
    assert SEMVER_RE.fullmatch(crucible.__version__) is not None


def test_version_pinned_to_pyproject() -> None:
    """__version__ equals project.version in packages/crucible/pyproject.toml."""
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    assert crucible.__version__ == data["project"]["version"]
    assert data["project"]["name"] == "vitools-crucible"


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
    from crucible import mcp_server

    assert mcp_server.server.name == "crucible"
