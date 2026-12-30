"""Smoke tests: good/bad MCP fixtures, CLI pass/fail, timeouts, no orphans.

The probe functions take ARBITRARY commands, so every test runs a fixture
script directly — no uv workspace needed. ``run_smoke`` tests inject a command
builder for the same reason.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from vitools_core.errors import CommandError
from vitools_core.manifest import Unit
from vitools_core.smoke import run_smoke, smoke_cli_command, smoke_mcp_command

from vt_helpers import make_base, make_bundle, make_skill, make_tool, tool_toml

FIXTURES = Path(__file__).parent / "fixtures" / "smoke"
DECLARED = ["alpha_tool", "beta_tool"]


def _server(name: str) -> list[str]:
    return [sys.executable, str(FIXTURES / "mcp_servers" / name)]


def _cli(name: str) -> list[str]:
    return [sys.executable, str(FIXTURES / "cli" / name)]


# ---------------------------------------------------------------------------
# MCP probe: good server and one-reason bad servers
# ---------------------------------------------------------------------------


def test_good_server_passes() -> None:
    result = smoke_mcp_command(_server("good_server.py"), declared_tools=DECLARED, timeout=15.0)
    assert result.ok, result.detail
    assert "handshake ok" in result.detail


def test_early_stdout_fails_with_stray_output_reason() -> None:
    result = smoke_mcp_command(_server("early_stdout.py"), declared_tools=DECLARED, timeout=15.0)
    assert not result.ok
    assert "stray non-JSON output on stdout" in result.detail


def test_missing_tool_fails_with_parity_reason() -> None:
    result = smoke_mcp_command(_server("missing_tool.py"), declared_tools=DECLARED, timeout=15.0)
    assert not result.ok
    assert "missing from tools/list" in result.detail
    assert "beta_tool" in result.detail


def test_undeclared_extra_tool_fails_parity() -> None:
    result = smoke_mcp_command(
        _server("good_server.py"), declared_tools=["alpha_tool"], timeout=15.0
    )
    assert not result.ok
    assert "undeclared tool(s)" in result.detail
    assert "beta_tool" in result.detail


def test_missing_annotations_fails_with_reason() -> None:
    result = smoke_mcp_command(
        _server("missing_annotations.py"), declared_tools=DECLARED, timeout=15.0
    )
    assert not result.ok
    assert "ToolAnnotations" in result.detail
    assert "beta_tool" in result.detail


def test_oversized_schema_fails_with_reason() -> None:
    result = smoke_mcp_command(
        _server("oversized_schema.py"), declared_tools=DECLARED, timeout=15.0
    )
    assert not result.ok
    assert "alpha_tool" in result.detail
    assert "inputSchema" in result.detail
    assert "16384" in result.detail


def test_hang_times_out_and_leaves_no_orphan() -> None:
    result = smoke_mcp_command(_server("hang.py"), declared_tools=DECLARED, timeout=3.0)
    assert not result.ok
    assert "timeout" in result.detail
    assert result.process is not None
    # The child was killed and reaped: no orphan process remains.
    assert result.process.poll() is not None


def test_good_server_exits_cleanly_after_handshake() -> None:
    result = smoke_mcp_command(_server("good_server.py"), declared_tools=DECLARED, timeout=15.0)
    assert result.ok
    assert result.process is not None
    assert result.process.poll() == 0


# ---------------------------------------------------------------------------
# CLI probe
# ---------------------------------------------------------------------------


def test_good_cli_passes() -> None:
    result = smoke_cli_command(_cli("good_cli.py"), timeout=15.0)
    assert result.ok, result.detail


def test_bad_cli_fails_with_exit_code_reason() -> None:
    result = smoke_cli_command(_cli("bad_cli.py"), timeout=15.0)
    assert not result.ok
    assert "--help exited 1" in result.detail


# ---------------------------------------------------------------------------
# run_smoke (workspace level, injected builder)
# ---------------------------------------------------------------------------


def _fixture_builder(unit: Unit, binary: str) -> list[str]:
    """Map any unit binary to a fixture script (arbitrary command injection)."""
    if binary.endswith("-mcp"):
        return _server("good_server.py")
    return _cli("good_cli.py")


def _make_smokeable_tool(root: Path) -> None:
    """A tool whose declared MCP tools match the good fixture server."""
    make_skill(root, "demo-skill")
    manifest = tool_toml(
        "demo-tool",
        "0.1.0",
        skills=[("demo-skill", "skills/demo-skill", "tool-usage")],
    ).replace('tools = ["demo_run"]', 'tools = ["alpha_tool", "beta_tool"]')
    make_tool(root, "demo-tool", manifest=manifest)


def test_run_smoke_tool_with_injected_builder_passes(tmp_path: Path) -> None:
    make_base(tmp_path)
    _make_smokeable_tool(tmp_path)
    report = run_smoke(
        tmp_path,
        slug="demo-tool",
        builder=_fixture_builder,
        cli_timeout=15.0,
        mcp_timeout=15.0,
    )
    assert report.ok
    targets = [result.target for unit in report.units for result in unit.results]
    assert targets == ["demo-tool cli", "demo-tool mcp"]


def test_run_smoke_tool_with_failing_builder_fails(tmp_path: Path) -> None:
    make_base(tmp_path)
    _make_smokeable_tool(tmp_path)

    def bad_builder(unit: Unit, binary: str) -> list[str]:
        return _cli("bad_cli.py")

    report = run_smoke(tmp_path, slug="demo-tool", builder=bad_builder, cli_timeout=15.0)
    assert not report.ok


def test_run_smoke_skips_bundles_as_skills_only(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_bundle(tmp_path, "demo-bundle")
    report = run_smoke(tmp_path, all_units=True)
    assert report.ok
    assert len(report.units) == 1
    assert report.units[0].skipped is not None
    assert "skills-only" in report.units[0].skipped


def test_run_smoke_no_target_is_usage_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        run_smoke(tmp_path)
    assert excinfo.value.code == 2


def test_run_smoke_unknown_slug_is_usage_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        run_smoke(tmp_path, slug="nope")
    assert excinfo.value.code == 2
    assert "nope" in str(excinfo.value)
