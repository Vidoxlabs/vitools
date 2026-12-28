"""Tests for visceral.doctor (WO-V1b offline environment checks).

Covers: the eight offline checks (python >= 3.12, sqlite3 WAL round-trip,
coordination-root resolution, state-dir writability, schema version
readable, mcp/pydantic importable, git on PATH), healthy vs failing
reports, the human-readable summary, and JSON serialization. Every test
uses tmp_path fake roots; nothing writes to real user config dirs.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from visceral import __version__
from visceral.db import SCHEMA_VERSION
from visceral.doctor import CheckResult, DoctorReport, report_summary, run_doctor

CHECK_NAMES = [
    "python_version",
    "sqlite3_wal",
    "coordination_root",
    "state_dir_writable",
    "schema_version",
    "mcp_importable",
    "pydantic_importable",
    "git_available",
]


def _fake_repo(tmp_path: Path) -> Path:
    """A tmp root that resolves as a coordination root (has a .git dir)."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    return root


def _check(report: DoctorReport, name: str) -> CheckResult:
    for check in report.checks:
        if check.name == name:
            return check
    raise AssertionError(f"check {name} missing from report")


def test_healthy_report_on_fake_repo(tmp_path: Path) -> None:
    """A fake git repo root yields a healthy report with all eight checks."""
    root = _fake_repo(tmp_path)
    report = run_doctor(root=root, env={})
    assert report.tool == "visceral"
    assert report.version == __version__
    assert [c.name for c in report.checks] == CHECK_NAMES
    assert report.root == str(root.resolve())
    git_expected = shutil.which("git") is not None
    assert _check(report, "git_available").ok is git_expected
    for name in CHECK_NAMES:
        if name == "git_available":
            continue
        assert _check(report, name).ok is True, name
    assert report.healthy is (git_expected and all(c.ok for c in report.checks))


def test_state_dir_and_schema_created_under_root(tmp_path: Path) -> None:
    """Doctor creates .visceral under the root and reads back user_version."""
    root = _fake_repo(tmp_path)
    report = run_doctor(root=root, env={})
    assert (root / ".visceral").is_dir()
    schema_check = _check(report, "schema_version")
    assert schema_check.ok is True
    assert str(SCHEMA_VERSION) in schema_check.detail


def test_sqlite_wal_check_round_trips(tmp_path: Path) -> None:
    """The WAL check opens a tmp db, sets WAL, and reads the mode back."""
    root = _fake_repo(tmp_path)
    report = run_doctor(root=root, env={})
    wal = _check(report, "sqlite3_wal")
    assert wal.ok is True
    assert "wal" in wal.detail


def test_unresolvable_root_fails_cleanly(tmp_path: Path) -> None:
    """No .git anywhere above start: coordination_root fails, no traceback."""
    plain = tmp_path / "plain"
    plain.mkdir()
    report = run_doctor(start=plain, env={})
    assert report.root is None
    assert _check(report, "coordination_root").ok is False
    assert _check(report, "state_dir_writable").ok is False
    assert _check(report, "schema_version").ok is False
    assert report.healthy is False


def test_env_root_override_is_honored(tmp_path: Path) -> None:
    """VISCERAL_ROOT in env wins for root resolution (paths contract)."""
    root = _fake_repo(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    report = run_doctor(start=plain, env={"VISCERAL_ROOT": str(root)})
    assert report.root == str(root.resolve())
    assert _check(report, "coordination_root").ok is True


def test_default_env_consults_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env=None (the application default) consults os.environ: VISCERAL_ROOT
    set in the process environment is honored (regression: WO-V1b initially
    passed env=None through, which skips the override by the V0 contract)."""
    root = _fake_repo(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("VISCERAL_ROOT", str(root))
    report = run_doctor(start=plain)  # env=None -> os.environ
    assert report.root == str(root.resolve())
    assert _check(report, "coordination_root").ok is True


def test_state_dir_not_creatable_fails_check(tmp_path: Path) -> None:
    """A root that is a plain file makes the state-dir check fail cleanly."""
    root = tmp_path / "afile"
    root.write_text("not a directory", encoding="utf-8")
    report = run_doctor(root=root, env={})
    assert _check(report, "state_dir_writable").ok is False
    assert report.healthy is False


def test_python_check_fails_below_312(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A simulated python 3.9 fails the python_version check."""
    root = _fake_repo(tmp_path)
    monkeypatch.setattr(sys, "version_info", (3, 9, 0))
    report = run_doctor(root=root, env={})
    assert _check(report, "python_version").ok is False
    assert report.healthy is False


def test_mcp_and_pydantic_importable(tmp_path: Path) -> None:
    """mcp and pydantic are hard dependencies; both checks pass in the venv."""
    root = _fake_repo(tmp_path)
    report = run_doctor(root=root, env={})
    assert _check(report, "mcp_importable").ok is True
    assert _check(report, "pydantic_importable").ok is True


def test_report_summary_human_readable(tmp_path: Path) -> None:
    """The summary names the tool, every check, and flags failures."""
    root = _fake_repo(tmp_path)
    healthy = report_summary(run_doctor(root=root, env={}))
    assert "visceral" in healthy
    for name in CHECK_NAMES:
        assert name in healthy
    assert "FAIL" not in healthy

    plain = tmp_path / "plain"
    plain.mkdir()
    unhealthy = report_summary(run_doctor(start=plain, env={}))
    assert "FAIL" in unhealthy
    assert "coordination_root" in unhealthy


def test_report_serializes_to_json(tmp_path: Path) -> None:
    """The report round-trips through model_dump + json (CLI/MCP --json)."""
    root = _fake_repo(tmp_path)
    report = run_doctor(root=root, env={})
    payload = json.dumps(report.model_dump(mode="json"))
    assert '"tool": "visceral"' in payload
    assert '"healthy"' not in payload  # healthy is a property, not a field
    assert json.loads(payload)["checks"]
