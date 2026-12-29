"""Tests for crucible.doctor (M1 + M2 provider-presence check): offline, NON-MUTATING."""

from __future__ import annotations

import json
from pathlib import Path

from crucible.doctor import CHECK_NAMES, report_summary, run_doctor

EXPECTED_CHECKS = [
    "python_version",
    "sqlite3_wal",
    "session_root",
    "state_dir_writable",
    "mcp_importable",
    "pydantic_importable",
    "yaml_importable",
    "httpx_importable",
    "git_available",
    "provider_credentials",
]


def test_check_names_constant_matches_report_order() -> None:
    assert list(CHECK_NAMES) == EXPECTED_CHECKS


def test_run_doctor_healthy_on_tmp_root(tmp_path: Path) -> None:
    report = run_doctor(root=tmp_path, env={})
    assert report.tool == "crucible"
    assert [check.name for check in report.checks] == EXPECTED_CHECKS
    by_name = {check.name: check for check in report.checks}
    assert by_name["python_version"].ok
    assert by_name["sqlite3_wal"].ok
    assert by_name["session_root"].ok
    assert by_name["state_dir_writable"].ok
    assert by_name["mcp_importable"].ok
    assert by_name["pydantic_importable"].ok
    assert by_name["yaml_importable"].ok
    assert by_name["httpx_importable"].ok
    assert report.healthy is True


def test_run_doctor_never_creates_state_dir(tmp_path: Path) -> None:
    """The visceral lesson: a doctor run must NOT create .crucible/ anywhere."""
    root = tmp_path / "repo"
    root.mkdir()
    report = run_doctor(root=root, env={})
    assert report.healthy is True
    assert not (root / ".crucible").exists()
    assert list(root.iterdir()) == []


def test_run_doctor_env_root_override_honored(tmp_path: Path) -> None:
    override = tmp_path / "override"
    override.mkdir()
    report = run_doctor(start=tmp_path, env={"CRUCIBLE_ROOT": str(override)})
    assert report.root == str(override.resolve())
    by_name = {check.name: check for check in report.checks}
    assert by_name["session_root"].ok


def test_run_doctor_unresolvable_root_fails_cleanly(tmp_path: Path) -> None:
    """No .git above and no override: reported as a failed check, not raised."""
    report = run_doctor(start=tmp_path, env={})
    by_name = {check.name: check for check in report.checks}
    assert by_name["session_root"].ok is False
    assert report.healthy is False
    # The state checks are reported as not-run failures, still no mutation.
    assert by_name["state_dir_writable"].ok is False
    assert not (tmp_path / ".crucible").exists()


def test_run_doctor_explicit_root_nonexistent(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    report = run_doctor(root=missing, env={})
    by_name = {check.name: check for check in report.checks}
    assert by_name["session_root"].ok is False
    assert report.healthy is False


def test_report_summary_human_readable(tmp_path: Path) -> None:
    report = run_doctor(root=tmp_path, env={})
    summary = report_summary(report)
    assert "crucible" in summary
    assert "python_version: ok" in summary
    assert "healthy: yes" in summary


def test_report_model_dump_json_serializable(tmp_path: Path) -> None:
    import json

    report = run_doctor(root=tmp_path, env={})
    payload = json.loads(json.dumps(report.model_dump()))
    assert payload["tool"] == "crucible"
    assert isinstance(payload["checks"], list)


# --- M2 provider-presence check (boolean only, never values) ---


def test_provider_check_reports_boolean_presence_only(tmp_path: Path) -> None:
    """Each provider appears as yes/no; credential VALUES never appear."""
    env = {
        "PARALLEL_API_KEY": "fake-secret-parallel",
        "EXA_API_KEY": "fake-secret-exa",
        "JINA_API_KEY": "fake-secret-jina",
        "CRUCIBLE_SEARXNG_URL": "http://searxng.internal:8080",
    }
    report = run_doctor(root=tmp_path, env=env)
    by_name = {check.name: check for check in report.checks}
    check = by_name["provider_credentials"]
    assert check.ok is True  # absence is not a failure; providers are optional
    assert "parallel=yes" in check.detail
    assert "exa=yes" in check.detail
    assert "brave=no" in check.detail
    assert "searxng=yes" in check.detail
    assert "jina=yes" in check.detail
    assert "firecrawl=no" in check.detail
    assert "semantic_scholar=no" in check.detail
    assert "openalex=no" in check.detail
    # No secret value anywhere in any doctor output.
    blob = json.dumps(report.model_dump()) + report_summary(report)
    for secret in ("fake-secret-parallel", "fake-secret-exa", "fake-secret-jina"):
        assert secret not in blob
    assert "http://searxng.internal:8080" not in blob  # URL value not echoed either


def test_provider_check_warns_when_nothing_configured(tmp_path: Path) -> None:
    report = run_doctor(root=tmp_path, env={})
    by_name = {check.name: check for check in report.checks}
    assert by_name["provider_credentials"].ok is True
    assert "parallel=no" in by_name["provider_credentials"].detail
    assert any("no retrieval provider" in warning for warning in report.warnings)
    # Warnings do not affect health: providers are optional.
    assert report.healthy is True


def test_provider_check_no_warning_when_configured(tmp_path: Path) -> None:
    report = run_doctor(root=tmp_path, env={"OPENALEX_API_KEY": "fake-key"})
    assert not any("no retrieval provider" in warning for warning in report.warnings)
    by_name = {check.name: check for check in report.checks}
    assert "openalex=yes" in by_name["provider_credentials"].detail


def test_provider_check_non_mutating(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    run_doctor(root=root, env={"EXA_API_KEY": "fake-key"})
    assert not (root / ".crucible").exists()
    assert list(root.iterdir()) == []
