"""Tests for visceral.bootstrap (WO-V1b init-agents materializer).

Covers: per-harness native schema files for the four roles, least-privilege
tool lists, idempotent re-runs, root-escape and home refusal, auto-detection
rules (env markers + on-disk markers), and unknown-target errors. Every test
uses tmp_path fake roots; nothing writes to real user config dirs.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest
from visceral.bootstrap import (
    HARNESSES,
    ROLES,
    BootstrapResult,
    detect_harnesses,
    init_agents,
    role_tools,
)
from visceral.errors import VisceralError

EXPECTED_RELPATHS: dict[str, str] = {
    "claude-code": ".claude/agents/{role}.md",
    "codex": ".codex/agents/{role}.toml",
    "cursor": ".cursor/agents/{role}.md",
    "mistral-vibe": ".vibe/agents/{role}.toml",
    "antigravity": ".agents/agents/{role}.md",
    "opencode": ".opencode/agents/{role}.md",
}


def _read(root: Path, harness: str, role: str) -> str:
    path = root / EXPECTED_RELPATHS[harness].format(role=role)
    assert path.is_file(), f"missing {path}"
    return path.read_text(encoding="utf-8")


# --- harness schemas ---------------------------------------------------------


@pytest.mark.parametrize("harness", HARNESSES)
def test_every_harness_materializes_all_four_roles(tmp_path: Path, harness: str) -> None:
    """Each harness gets exactly the four role files at its native paths."""
    root = tmp_path / "repo"
    root.mkdir()
    result = init_agents(root, target=harness)
    assert result.targets == [harness]
    assert len(result.files) == 4
    written = {f.path for f in result.files if f.status == "written"}
    expected = {EXPECTED_RELPATHS[harness].format(role=role) for role in ROLES}
    assert written == expected
    for role in ROLES:
        content = _read(root, harness, role)
        assert role in content


def test_claude_code_markdown_frontmatter(tmp_path: Path) -> None:
    """claude-code files are markdown with name/description/tools frontmatter."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="claude-code")
    content = _read(root, "claude-code", "visceral-scout")
    assert content.startswith("---\n")
    assert "name: visceral-scout" in content
    assert "description:" in content
    assert "tools: Read, Glob, Grep, LS" in content


def test_codex_toml_schema(tmp_path: Path) -> None:
    """codex files are TOML with name/description/tools and a sandbox mode."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="codex")
    scout = _read(root, "codex", "visceral-scout")
    assert 'name = "visceral-scout"' in scout
    assert "tools = [" in scout
    assert 'sandbox = "read-only"' in scout
    worker = _read(root, "codex", "visceral-worker")
    assert 'sandbox = "workspace-write"' in worker


def test_cursor_readonly_flag_per_role(tmp_path: Path) -> None:
    """cursor marks the read-only roles readonly: true; the worker is false."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="cursor")
    for role in ("visceral-scout", "visceral-critic", "visceral-verifier"):
        assert "readonly: true" in _read(root, "cursor", role)
    assert "readonly: false" in _read(root, "cursor", "visceral-worker")


def test_mistral_vibe_subagent_toml(tmp_path: Path) -> None:
    """mistral-vibe files are TOML with agent_type = "subagent"."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="mistral-vibe")
    for role in ROLES:
        content = _read(root, "mistral-vibe", role)
        assert 'agent_type = "subagent"' in content
        assert f'name = "{role}"' in content


def test_antigravity_explicit_tool_lists(tmp_path: Path) -> None:
    """antigravity markdown carries an explicit YAML tool list."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="antigravity")
    content = _read(root, "antigravity", "visceral-verifier")
    assert "tools:" in content
    assert "  - Bash" in content
    assert "  - Read" in content


def test_opencode_permission_rules(tmp_path: Path) -> None:
    """opencode markdown carries permission rules; worker alone may edit/write."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="opencode")
    scout = _read(root, "opencode", "visceral-scout")
    assert "permission:" in scout
    assert "edit: deny" in scout
    assert "bash: deny" in scout
    worker = _read(root, "opencode", "visceral-worker")
    assert "edit: allow" in worker
    assert "write: allow" in worker
    assert "bash: deny" in worker
    verifier = _read(root, "opencode", "visceral-verifier")
    assert "edit: deny" in verifier
    assert "bash: allow" in verifier


# --- least privilege -----------------------------------------------------------


def test_role_tools_are_least_privilege() -> None:
    """Canonical tool lists: read-only roles never get Write/Edit; only the
    verifier gets Bash; the worker gets Write/Edit but never Bash."""
    scout = role_tools("visceral-scout")
    critic = role_tools("visceral-critic")
    worker = role_tools("visceral-worker")
    verifier = role_tools("visceral-verifier")
    for tools in (scout, critic, verifier):
        assert "Write" not in tools
        assert "Edit" not in tools
    assert "Bash" not in scout
    assert "Bash" not in critic
    assert "Bash" not in worker
    assert "Bash" in verifier
    assert "Write" in worker
    assert "Edit" in worker
    assert "Read" in scout and "Read" in worker


@pytest.mark.parametrize("harness", HARNESSES)
def test_rendered_files_declare_the_role_tools(tmp_path: Path, harness: str) -> None:
    """Every rendered file declares exactly its role's canonical tool names."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target=harness)
    for role in ROLES:
        content = _read(root, harness, role)
        for tool in role_tools(role):
            assert tool in content, f"{harness}/{role} missing tool {tool}"


def test_unknown_role_rejected() -> None:
    """role_tools refuses unknown roles loudly."""
    with pytest.raises(VisceralError) as excinfo:
        role_tools("visceral-unknown")
    assert excinfo.value.code == "VISCERAL_BOOTSTRAP_INVALID"


# --- idempotency ----------------------------------------------------------------


def test_rerun_is_idempotent_same_bytes_no_rewrite(tmp_path: Path) -> None:
    """A second run over identical content reports unchanged and does not rewrite."""
    root = tmp_path / "repo"
    root.mkdir()
    first = init_agents(root, target="claude-code")
    assert all(f.status == "written" for f in first.files)
    paths = [root / f.path for f in first.files]
    mtimes = [p.stat().st_mtime_ns for p in paths]
    second = init_agents(root, target="claude-code")
    assert all(f.status == "unchanged" for f in second.files)
    assert [p.stat().st_mtime_ns for p in paths] == mtimes


def test_rerun_rewrites_modified_file(tmp_path: Path) -> None:
    """A hand-edited file is rewritten back to the template on re-run."""
    root = tmp_path / "repo"
    root.mkdir()
    init_agents(root, target="claude-code")
    target = root / ".claude" / "agents" / "visceral-scout.md"
    target.write_text("hand-edited\n", encoding="utf-8")
    result = init_agents(root, target="claude-code")
    statuses = {f.path: f.status for f in result.files}
    assert statuses[".claude/agents/visceral-scout.md"] == "written"
    assert "hand-edited" not in target.read_text(encoding="utf-8")


# --- root safety ------------------------------------------------------------------


def test_refuses_user_home_root(tmp_path: Path) -> None:
    """init-agents never materializes directly into the user home directory."""
    with pytest.raises(VisceralError) as excinfo:
        init_agents(Path.home(), target="claude-code")
    assert excinfo.value.code == "VISCERAL_BOOTSTRAP_INVALID"


def test_refuses_symlink_escape(tmp_path: Path) -> None:
    """A symlinked harness dir pointing outside the root is refused cleanly."""
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, root / ".claude")
    with pytest.raises(VisceralError) as excinfo:
        init_agents(root, target="claude-code")
    assert excinfo.value.code == "VISCERAL_BOOTSTRAP_INVALID"
    assert not (outside / "agents" / "visceral-scout.md").exists()


def test_unknown_target_rejected(tmp_path: Path) -> None:
    """An unknown --target is a clean domain error listing valid targets."""
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(VisceralError) as excinfo:
        init_agents(root, target="no-such-harness")
    assert excinfo.value.code == "VISCERAL_BOOTSTRAP_INVALID"
    assert "claude-code" in excinfo.value.message


# --- auto-detection ------------------------------------------------------------


def test_detects_from_env_markers(tmp_path: Path) -> None:
    """Env markers detect their harness; multiple markers detect all of them."""
    root = tmp_path / "repo"
    root.mkdir()
    assert detect_harnesses(root, env={"CLAUDECODE": "1"}) == ["claude-code"]
    assert detect_harnesses(root, env={"OPENCODE": "1", "CURSOR_AGENT": "1"}) == [
        "cursor",
        "opencode",
    ]
    assert detect_harnesses(root, env={"CODEX_HOME": "/x", "VIBE_HOME": "/y"}) == [
        "codex",
        "mistral-vibe",
    ]
    assert detect_harnesses(root, env={"ANTIGRAVITY_AGENT": "1"}) == ["antigravity"]
    assert detect_harnesses(root, env={"CLAUDECODE": ""}) == []


def test_detects_from_disk_markers(tmp_path: Path) -> None:
    """Existing harness config dirs under the root detect their harness."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".cursor").mkdir()
    (root / ".vibe").mkdir()
    assert detect_harnesses(root, env={}) == ["cursor", "mistral-vibe"]


def test_detection_unions_env_and_disk(tmp_path: Path) -> None:
    """Env and disk markers union without duplicates, in HARNESSES order."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".opencode").mkdir()
    detected = detect_harnesses(root, env={"CLAUDECODE": "1"})
    assert detected == ["claude-code", "opencode"]


def test_auto_materializes_all_detected(tmp_path: Path) -> None:
    """target=auto writes files for every detected harness."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".cursor").mkdir()
    result = init_agents(root, target="auto", env={"OPENCODE": "1"})
    assert result.targets == ["cursor", "opencode"]
    assert (root / ".cursor" / "agents" / "visceral-scout.md").is_file()
    assert (root / ".opencode" / "agents" / "visceral-scout.md").is_file()


def test_auto_without_detection_is_clean_error(tmp_path: Path) -> None:
    """target=auto with no detected harness fails closed with remediation."""
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(VisceralError) as excinfo:
        init_agents(root, target="auto", env={})
    assert excinfo.value.code == "VISCERAL_BOOTSTRAP_INVALID"
    assert "--target" in excinfo.value.remediation


def test_explicit_target_ignores_detection(tmp_path: Path) -> None:
    """An explicit target materializes exactly that harness, whatever the env."""
    root = tmp_path / "repo"
    root.mkdir()
    result = init_agents(root, target="codex", env={"CLAUDECODE": "1"})
    assert result.targets == ["codex"]
    assert not (root / ".claude").exists()


# --- result shape ----------------------------------------------------------------


def test_result_serializes_to_json(tmp_path: Path) -> None:
    """BootstrapResult round-trips through dataclasses.asdict + json (CLI --json)."""
    root = tmp_path / "repo"
    root.mkdir()
    result = init_agents(root, target="claude-code")
    assert isinstance(result, BootstrapResult)
    payload = json.dumps(dataclasses.asdict(result))
    assert '"status": "written"' in payload
    assert result.root == str(root.resolve())
