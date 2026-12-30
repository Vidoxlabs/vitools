"""CLI tests: exit codes 0/1/2, list output (table and JSON), entry point."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from vitools_core.cli import main

from vt_helpers import make_base, make_bundle, make_skill, make_tool, make_valid_repo, write_file


def test_validate_exit_0_on_valid_repo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_valid_repo(tmp_path)
    assert main(["validate", "--root", str(tmp_path)]) == 0
    assert main(["validate", "--root", str(tmp_path), "--strict"]) == 0
    out = capsys.readouterr().out
    assert "OK: 0 errors" in out


def test_validate_exit_1_on_failed_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "orphan-skill")
    assert main(["validate", "--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "FAILED: 1 error(s)" in out
    assert "ERROR [ownership]" in out
    assert "orphan-skill" in out
    assert "fix:" in out


def test_validate_exit_2_on_bad_usage(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["validate", "--root", str(tmp_path), "--bogus-flag"])
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        main(["no-such-command"])
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_list_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "bundle-skill")
    make_bundle(tmp_path, "demo-bundle")
    assert main(["list", "--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert [tool["slug"] for tool in payload["tools"]] == ["demo-tool"]
    tool = payload["tools"][0]
    assert tool["version"] == "0.1.0"
    assert tool["display_name"] == "Demo Tool"
    assert "skills-sh" in tool["adapters"]
    assert tool["skills"] == [
        {"name": "demo-skill", "path": "skills/demo-skill", "role": "tool-usage"}
    ]

    assert [bundle["slug"] for bundle in payload["bundles"]] == ["demo-bundle"]
    assert payload["bundles"][0]["skills"][0]["role"] == "meta-authoring"

    skills = {row["name"]: row for row in payload["skills"]}
    assert skills["demo-skill"]["claimed_by"] == "demo-tool"
    assert skills["demo-skill"]["path"] == "skills/demo-skill"
    assert skills["bundle-skill"]["claimed_by"] == "demo-bundle"


def test_list_json_empty_repo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An empty repo lists empty collections and exits 0."""
    assert main(["list", "--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"tools": [], "bundles": [], "skills": []}


def test_list_table_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_valid_repo(tmp_path)
    assert main(["list", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Tools (1):" in out
    assert "demo-tool" in out
    assert "Bundles (0):" in out
    assert "(none)" in out
    assert "Skills (1):" in out
    assert "demo-skill" in out


def test_list_exit_1_on_invalid_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "broken-tool", manifest="schema_version = '1.0'\n")
    assert main(["list", "--root", str(tmp_path)]) == 1
    assert "error:" in capsys.readouterr().err


def test_module_entrypoint_subprocess(tmp_path: Path) -> None:
    """The real entry point works via `python -m vitools_core` (arg list, timeout)."""
    make_valid_repo(tmp_path)
    completed = subprocess.run(
        [sys.executable, "-m", "vitools_core", "validate", "--root", str(tmp_path), "--strict"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert completed.returncode == 0, completed.stderr
    assert "OK: 0 errors" in completed.stdout

    make_skill(tmp_path, "orphan-skill")
    failed = subprocess.run(
        [sys.executable, "-m", "vitools_core", "validate", "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert failed.returncode == 1


def test_list_json_unclaimed_skill(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_valid_repo(tmp_path)
    write_file(tmp_path / "skills" / "loose-skill" / "SKILL.md", "---\nname: loose-skill\n---\n")
    assert main(["list", "--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    skills = {row["name"]: row for row in payload["skills"]}
    assert skills["loose-skill"]["claimed_by"] is None


def test_validate_with_malformed_toml_exits_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed manifest must not produce a raw traceback (Task 2c)."""
    make_base(tmp_path)
    make_tool(tmp_path, "broken-tool", manifest="schema_version = '1.0'\n[tool\nname = 'x'\n")
    code = main(["validate", "--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out
