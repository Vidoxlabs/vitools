"""SKILL.md validation tests (validator rules skill-* and ownership)."""

from __future__ import annotations

from pathlib import Path

import pytest
from vitools_core.validator import ValidationReport, run_validation

from vt_helpers import (
    make_base,
    make_bundle,
    make_skill,
    make_tool,
    make_valid_repo,
    skill_markdown,
    write_file,
)


def _rules(report: ValidationReport) -> list[str]:
    return [finding.rule for finding in report.findings]


def test_valid_repo_passes_every_rule_in_strict_mode(tmp_path: Path) -> None:
    """Valid example for all rules: a correct repo produces zero findings."""
    make_valid_repo(tmp_path)
    report = run_validation(tmp_path, strict=True)
    assert report.findings == []
    assert report.ok


def test_missing_frontmatter_opening(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content="# Title first\n---\nname: demo-skill\n---\n")
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-frontmatter"]


def test_unclosed_frontmatter(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content="---\nname: demo-skill\ndescription: x\n")
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-frontmatter"]


def test_frontmatter_not_a_mapping(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content="---\n- just\n- a list\n---\nbody\n")
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-frontmatter"]


def test_name_must_match_parent_folder(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content=skill_markdown("other-name"))
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-name"]
    assert "other-name" in report.findings[0].message


def test_name_must_match_slug_pattern(tmp_path: Path) -> None:
    """A folder name that violates the slug pattern fails the name rule.

    The skill is also unclaimed (a manifest cannot validly claim a name that
    violates the schema pattern), so an ownership finding appears alongside.
    """
    make_base(tmp_path)
    make_skill(tmp_path, "bad_name", content=skill_markdown("bad_name"))
    report = run_validation(tmp_path)
    assert "skill-name" in _rules(report)
    name_finding = next(f for f in report.findings if f.rule == "skill-name")
    assert "bad_name" in name_finding.message


def test_top_level_version_key_is_rejected(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(
        tmp_path,
        "demo-skill",
        content=skill_markdown("demo-skill", extra_frontmatter='version: "0.1.0"\n'),
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-version"]


def test_missing_description(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content="---\nname: demo-skill\n---\nbody\n")
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-description"]


def test_over_long_description(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "demo-skill", content=skill_markdown("demo-skill", description="x" * 1025))
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-description"]


def test_body_over_500_lines(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    body = "\n".join(f"line {index}" for index in range(501))
    make_skill(tmp_path, "demo-skill", content=skill_markdown("demo-skill", body=body))
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-body-lines"]


def test_file_over_24000_bytes(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    body = ("x" * 100 + "\n") * 300  # 300 lines, ~30 KB: size fires, line count does not
    make_skill(tmp_path, "demo-skill", content=skill_markdown("demo-skill", body=body))
    report = run_validation(tmp_path)
    assert _rules(report) == ["skill-file-size"]


def test_second_person_description_flagged_only_in_strict(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(
        tmp_path,
        "demo-skill",
        content=skill_markdown("demo-skill", description="You can trigger this skill for tests."),
    )
    strict_report = run_validation(tmp_path, strict=True)
    assert _rules(strict_report) == ["skill-second-person"]
    lenient_report = run_validation(tmp_path, strict=False)
    assert lenient_report.findings == []


def test_second_person_body_flagged_only_in_strict(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(
        tmp_path,
        "demo-skill",
        content=skill_markdown("demo-skill", body="# Demo\n\nRun your checks before committing.\n"),
    )
    strict_report = run_validation(tmp_path, strict=True)
    assert _rules(strict_report) == ["skill-second-person"]
    lenient_report = run_validation(tmp_path, strict=False)
    assert lenient_report.findings == []


def test_orphan_skill(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "orphan-skill")
    report = run_validation(tmp_path)
    assert _rules(report) == ["ownership"]
    assert "orphan-skill" in report.findings[0].message
    assert "not claimed" in report.findings[0].message


def test_skill_claimed_twice(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_bundle(
        tmp_path,
        "demo-bundle",
        skills=[("demo-skill", "skills/demo-skill", "meta-authoring")],
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["ownership"]
    assert "claimed more than once" in report.findings[0].message


def test_slug_used_by_tool_and_bundle(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "bundle-skill")
    make_tool(tmp_path, "shared", dir_name="tool-a", skills=[])
    make_bundle(tmp_path, "shared", dir_name="bundle-a")
    report = run_validation(tmp_path)
    assert _rules(report) == ["ownership"]
    message = report.findings[0].message
    assert "used by both a" in message and "tool" in message and "bundle" in message


def test_claimed_path_that_does_not_exist(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(
        tmp_path,
        "demo-tool",
        skills=[
            ("demo-skill", "skills/demo-skill", "tool-usage"),
            ("ghost-skill", "skills/ghost-skill", "tool-usage"),
        ],
    )
    report = run_validation(tmp_path)
    assert _rules(report) == ["ownership"]
    assert "ghost-skill" in report.findings[0].message
    assert "does not exist" in report.findings[0].message


def test_unreadable_skill_file_is_a_finding_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-2 M6 review finding: an unreadable SKILL.md must surface as a
    finding, never as a raw PermissionError traceback out of validate
    (demonstrated live with chmod 000 in the M6 review session)."""
    make_valid_repo(tmp_path)
    target = (tmp_path / "skills" / "demo-skill" / "SKILL.md").resolve()
    real_read_bytes = Path.read_bytes

    def fake_read_bytes(self: Path) -> bytes:
        if self.resolve() == target:
            raise PermissionError("simulated unreadable SKILL.md")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)
    report = run_validation(tmp_path)  # must not raise
    assert _rules(report) == ["skill-frontmatter"]
    assert "unreadable" in report.findings[0].message


def test_unreadable_skill_dir_is_a_finding_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-2 M6 review finding: a skill path that cannot be stat'ed must not
    crash validate — discover_skills, the ownership existence check, and the
    secret scan all stat it (demonstrated live with chmod 000 on the dir)."""
    make_valid_repo(tmp_path)
    skill_dir = (tmp_path / "skills" / "demo-skill").resolve()
    real_is_file = Path.is_file

    def fake_is_file(self: Path) -> bool:
        if self.name == "SKILL.md" and self.parent.resolve() == skill_dir:
            raise PermissionError("simulated unreadable skill dir")
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    report = run_validation(tmp_path)  # must not raise
    assert report.findings
    assert any(
        "unreadable" in finding.message or "could not complete" in finding.message
        for finding in report.findings
    )


def test_claimed_path_escaping_the_repo_is_rejected(tmp_path: Path) -> None:
    """Round-2 M6 review finding: a [[skills]] path must stay inside the repo.
    Before the fix a resolvable '../outside/...' claim passed validate green
    (exit 0) while sync vendored the outside files into committed output."""
    root = tmp_path / "repo"
    make_base(root)
    make_tool(root, "demo-tool", skills=[("demo-skill", "../outside/demo-skill", "tool-usage")])
    write_file(tmp_path / "outside" / "demo-skill" / "SKILL.md", skill_markdown("demo-skill"))
    report = run_validation(root)  # must not raise
    assert _rules(report) == ["ownership"]
    finding = report.findings[0]
    assert finding.path == "packages/demo-tool/vitool.toml"
    assert finding.severity == "error"
    assert "escapes" in finding.message
