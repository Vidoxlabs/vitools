"""Repository-level validator rule tests.

Covers rules: schema, version-agreement, package-isolation, symlink, secret,
git-ref, reserved, and schema-drift. Each rule has a valid example (the valid
repo produces no finding for it) and at least one failing example here.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import vitools_core.validator as validator_module
from vitools_core.validator import ValidationReport, _is_allowlisted, run_validation

from vt_helpers import (
    DEMO_SKILL_CLAIM,
    EXTRAS_TOML,
    make_base,
    make_tool,
    make_valid_repo,
    tool_toml,
    write_file,
)


def _rules(report: ValidationReport) -> list[str]:
    return [finding.rule for finding in report.findings]


# --- rule: schema -----------------------------------------------------------


def test_schema_rule_flags_invalid_tool_manifest(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(
        tmp_path,
        "broken-tool",
        manifest=tool_toml("broken-tool", "0.1.0").replace(
            'license = "MIT"', 'license = "Apache-2.0"'
        ),
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["schema"]
    finding = report.findings[0]
    assert finding.path == "packages/broken-tool/vitool.toml"
    assert finding.severity == "error"


def test_schema_rule_flags_invalid_catalog(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    catalog = tmp_path / "catalog.toml"
    catalog.write_text(
        catalog.read_text(encoding="utf-8").replace('name = "vitools"', 'name = "Vitools"'),
        encoding="utf-8",
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["schema"]
    assert report.findings[0].path == "catalog.toml"


def test_schema_rule_flags_missing_catalog(tmp_path: Path) -> None:
    make_base(tmp_path)
    (tmp_path / "catalog.toml").unlink()
    report = run_validation(tmp_path)
    assert _rules(report) == ["schema"]
    assert "missing" in report.findings[0].message


# --- rule: version-agreement ------------------------------------------------


def test_version_agreement_valid(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "version-agreement" not in _rules(report)


def test_version_mismatch(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "demo-tool", pyproject_version="0.2.0", skills=list(DEMO_SKILL_CLAIM))
    report = run_validation(tmp_path)
    assert _rules(report) == ["version-agreement"]
    assert "0.2.0" in report.findings[0].message


def test_missing_pyproject(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    (tmp_path / "packages" / "demo-tool" / "pyproject.toml").unlink()
    report = run_validation(tmp_path)
    assert _rules(report) == ["version-agreement"]
    assert "no pyproject.toml" in report.findings[0].message


def test_malformed_pyproject_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    """Round-2 M6 review finding: a malformed pyproject.toml must surface as a
    clean finding, never as a raw TOMLDecodeError traceback out of validate
    (the same class round-2 Task 2 fixed for manifest loading, pattern c)."""
    make_valid_repo(tmp_path)
    write_file(
        tmp_path / "packages" / "demo-tool" / "pyproject.toml",
        "this is not valid TOML [[[\n",
    )
    report = run_validation(tmp_path)  # must not raise
    assert "version-agreement" in _rules(report)
    finding = next(f for f in report.findings if f.rule == "version-agreement")
    assert finding.path == "packages/demo-tool/pyproject.toml"
    assert finding.severity == "error"
    assert "parse" in finding.message


# --- rule: package-isolation ------------------------------------------------


def test_package_isolation_valid(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "package-isolation" not in _rules(report)


def test_workspace_dependency_is_rejected(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(
        tmp_path,
        "demo-tool",
        pyproject_extra="\n[tool.uv.sources]\nvitools-core = { workspace = true }\n",
        skills=list(DEMO_SKILL_CLAIM),
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["package-isolation"]
    assert "workspace = true" in report.findings[0].message


def test_vitools_core_is_exempt_from_isolation(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    write_file(
        tmp_path / "packages" / "vitools-core" / "pyproject.toml",
        '[project]\nname = "vitools-core"\nversion = "0.1.0"\n'
        "\n[tool.uv.sources]\nvitools-core = { workspace = true }\n",
    )
    report = run_validation(tmp_path)
    assert "package-isolation" not in _rules(report)


def test_malformed_pyproject_in_scanned_package_is_a_finding_not_a_crash(
    tmp_path: Path,
) -> None:
    """Round-2 M6 review finding: the package-isolation scan reads every
    packages/*/pyproject.toml; a malformed one must be a finding, not a crash."""
    make_valid_repo(tmp_path)
    write_file(
        tmp_path / "packages" / "extra-pkg" / "pyproject.toml",
        "this is not valid TOML [[[\n",
    )
    report = run_validation(tmp_path)  # must not raise
    assert _rules(report) == ["package-isolation"]
    finding = report.findings[0]
    assert finding.path == "packages/extra-pkg/pyproject.toml"
    assert finding.severity == "error"
    assert "parse" in finding.message


# --- rule: symlink ----------------------------------------------------------


def test_no_symlinks_in_valid_repo(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "symlink" not in _rules(report)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="creating symlinks on Windows requires elevated privileges",
)
def test_symlink_is_detected(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    os.symlink(tmp_path / "catalog.toml", tmp_path / "linked-catalog.toml")
    report = run_validation(tmp_path)
    assert _rules(report) == ["symlink"]
    assert report.findings[0].path == "linked-catalog.toml"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="creating symlinks on Windows requires elevated privileges",
)
def test_directory_symlink_is_detected(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    os.symlink(tmp_path / "skills", tmp_path / "linked-skills")
    report = run_validation(tmp_path)
    assert "symlink" in _rules(report)


# --- rule: secret -----------------------------------------------------------


def test_secret_scan_clean_repo(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "secret" not in _rules(report)


def _fake_tokens() -> dict[str, str]:
    """Build fake credential strings by concatenation (never stored whole).

    Every token is split across string literals so no test source contains a
    contiguous match — otherwise the repo's own secret scan would flag this file.
    """
    return {
        "github-token": "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0",
        "github-fine-grained-pat": "github_pat" + "_" + "A1b2C3d4E5f6G7h8I9j0" + "_XX",
        "api-key": "sk-" + "Ab3" * 8,
        "openai-project-key": "sk-proj" + "-" + "Ab3Cd5Ef7Gh9Ij1Kl2Mn3Op4",
        "anthropic-api-key": "sk-ant-api03" + "-" + "Ab3Cd5Ef7Gh9Ij1Kl2Mn3Op4",
        "aws-access-key": "AKIA" + "ABCDEFGHIJKLMNOP",
        "private-key-block": "-----BEGIN" + " RSA PRIVATE KEY-----",
        "password-assignment": 'password = "' + "hunter2" + '"',
        "token-assignment": "token" + ' = "' + "abc123def" + '"',
    }


@pytest.mark.parametrize(
    "pattern_name",
    [
        "github-token",
        "github-fine-grained-pat",
        "api-key",
        "openai-project-key",
        "anthropic-api-key",
        "aws-access-key",
        "private-key-block",
        "password-assignment",
        "token-assignment",
    ],
)
def test_secret_patterns_are_detected(tmp_path: Path, pattern_name: str) -> None:
    make_valid_repo(tmp_path)
    token = _fake_tokens()[pattern_name]
    write_file(tmp_path / "leak.txt", f"credential: {token}\n")
    report = run_validation(tmp_path)
    secret_findings = [f for f in report.findings if f.rule == "secret"]
    assert len(secret_findings) == 1
    assert secret_findings[0].path == "leak.txt"
    assert pattern_name in secret_findings[0].message


@pytest.mark.parametrize(
    "token",
    [
        "ghs" + "_" + "A1b2C3d4E5f6G7h8I9j0",  # ghs_ (server-to-server) newly covered
        "ghr" + "_" + "A1b2C3d4E5f6G7h8I9j0",  # ghr_ (refresh token) newly covered
        "ASIA" + "ABCDEFGHIJKLMNOP",  # AWS temporary (STS) key newly covered
        'password: "' + "hunter2" + '"',  # YAML colon form newly covered
        "api_token" + ' = "' + "abc123def" + '"',  # prefixed token name newly covered
        "access_token" + ' = "' + "abc123def" + '"',  # prefixed token name newly covered
    ],
)
def test_secret_newly_covered_formats_detected(tmp_path: Path, token: str) -> None:
    """Each format the review found missed is now detected (exactly one finding)."""
    make_valid_repo(tmp_path)
    write_file(tmp_path / "leak.txt", f"credential: {token}\n")
    report = run_validation(tmp_path)
    secret_findings = [f for f in report.findings if f.rule == "secret"]
    assert len(secret_findings) == 1
    assert secret_findings[0].path == "leak.txt"


def test_secret_scan_real_repo_is_clean() -> None:
    """The scanner produces zero secret findings on the real repository.

    Guards against false positives from the pattern set on the repo's own source
    and docs (patterns must not match prose or the scanner itself).
    """
    repo_root = Path(__file__).resolve().parents[3]
    report = run_validation(repo_root)
    secret_findings = [f for f in report.findings if f.rule == "secret"]
    assert secret_findings == [], [f.format() for f in secret_findings]


def test_secret_allowlist_is_narrow() -> None:
    """The allow-list is empty; the scanner's own source needs no exemption.

    Regression: validator.py held a blanket "*" exemption from ALL patterns, but
    it self-matches zero patterns — the exemption only served to hide a real token
    pasted into the scanner. The allow-list is now empty.
    """
    assert validator_module.SECRET_ALLOWLIST == ()
    validator_rel = "packages/vitools-core/src/vitools_core/validator.py"
    assert not _is_allowlisted(validator_rel, "github-token")
    assert not _is_allowlisted("README.md", "github-token")
    assert not _is_allowlisted("packages/vitools-core/src/vitools_core/cli.py", "github-token")

    # validator.py's own source self-matches zero patterns, so no exemption is needed.
    source = Path(validator_module.__file__).read_text(encoding="utf-8")
    for name, pattern in validator_module.SECRET_PATTERNS:
        assert pattern.search(source) is None, f"validator.py self-matches {name}"


def test_secret_token_planted_in_validator_path_is_caught(tmp_path: Path) -> None:
    """With no blanket exemption, a token at validator.py's path is flagged."""
    make_valid_repo(tmp_path)
    planted = tmp_path / "packages/vitools-core/src/vitools_core/validator.py"
    write_file(planted, "token" + ' = "' + "abc123def" + '"' + "\n")
    report = run_validation(tmp_path)
    secret_findings = [f for f in report.findings if f.rule == "secret"]
    assert any(
        f.path == "packages/vitools-core/src/vitools_core/validator.py" for f in secret_findings
    )


# --- rule: git-ref ----------------------------------------------------------


def test_git_ref_valid(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "git-ref" not in _rules(report)


def test_git_ref_mismatch(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "demo-tool", git_ref="v0.1.0", skills=list(DEMO_SKILL_CLAIM))
    report = run_validation(tmp_path)
    assert _rules(report) == ["git-ref"]
    assert "demo-tool-v0.1.0" in report.findings[0].message


def test_git_ref_rule_skips_non_uvx_git_strategies(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(
        tmp_path,
        "demo-tool",
        launch_strategy="local-uv",
        git_ref="main",
        skills=list(DEMO_SKILL_CLAIM),
    )
    report = run_validation(tmp_path)
    assert "git-ref" not in _rules(report)


# --- rule: reserved ---------------------------------------------------------


def test_reserved_language_node(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "demo-tool", language="node", skills=list(DEMO_SKILL_CLAIM))
    strict_report = run_validation(tmp_path, strict=True)
    reserved = [f for f in strict_report.findings if f.rule == "reserved"]
    assert len(reserved) == 1
    assert reserved[0].severity == "error"
    assert "reserved, not implemented yet" in reserved[0].message

    lenient_report = run_validation(tmp_path, strict=False)
    lenient_reserved = [f for f in lenient_report.findings if f.rule == "reserved"]
    assert len(lenient_reserved) == 1
    assert lenient_reserved[0].severity == "warning"
    assert lenient_report.ok  # warnings do not fail a lenient run


def test_reserved_launch_strategy_npx(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "demo-tool", launch_strategy="npx", skills=list(DEMO_SKILL_CLAIM))
    report = run_validation(tmp_path, strict=True)
    reserved = [f for f in report.findings if f.rule == "reserved"]
    assert len(reserved) == 1
    assert "reserved, not implemented yet" in reserved[0].message
    assert "npx" in reserved[0].message


def test_reserved_transport_streamable_http(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "demo-tool", transport="streamable-http", skills=list(DEMO_SKILL_CLAIM))
    report = run_validation(tmp_path, strict=True)
    reserved = [f for f in report.findings if f.rule == "reserved"]
    assert len(reserved) == 1
    assert "reserved, not implemented yet" in reserved[0].message


def test_no_reserved_values_in_valid_repo(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path, strict=True)
    assert "reserved" not in _rules(report)


# --- rule: schema-drift -----------------------------------------------------


def test_schema_drift_valid(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path)
    assert "schema-drift" not in _rules(report)


def test_schema_drift_modified_copy(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    schema = tmp_path / "schemas" / "vitool.schema.json"
    schema.write_bytes(schema.read_bytes() + b"\n")
    report = run_validation(tmp_path)
    assert _rules(report) == ["schema-drift"]
    assert report.findings[0].path == "schemas/vitool.schema.json"


def test_schema_drift_missing_copy(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    (tmp_path / "schemas" / "catalog.schema.json").unlink()
    report = run_validation(tmp_path)
    assert _rules(report) == ["schema-drift"]
    assert "missing" in report.findings[0].message


def test_validator_accepts_runtime_extras_table(tmp_path: Path) -> None:
    """Round-2 M2: a tool declaring [runtime.extras.<name>] passes every rule."""
    make_valid_repo(tmp_path)
    manifest_path = tmp_path / "packages" / "demo-tool" / "vitool.toml"
    write_file(manifest_path, manifest_path.read_text(encoding="utf-8") + EXTRAS_TOML)
    report = run_validation(tmp_path, strict=True)
    assert report.ok, [finding.format() for finding in report.findings]


def test_validator_rejects_invalid_runtime_extras(tmp_path: Path) -> None:
    """Round-2 M2: a malformed extras table is a schema finding, not a crash."""
    make_valid_repo(tmp_path)
    manifest_path = tmp_path / "packages" / "demo-tool" / "vitool.toml"
    broken = manifest_path.read_text(encoding="utf-8") + EXTRAS_TOML.replace(
        "approximate_installed_size_mb = 1100", "approximate_installed_size_mb = -1"
    )
    write_file(manifest_path, broken)
    report = run_validation(tmp_path)
    assert not report.ok
    assert "schema" in _rules(report)
