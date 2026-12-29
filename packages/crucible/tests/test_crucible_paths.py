"""Tests for crucible.paths (M1 foundation): fail-closed containment."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from crucible.errors import CrucibleError
from crucible.paths import (
    BLOCKED_FOLDER_NAMES,
    ENV_ROOT_OVERRIDE,
    STATE_DIR_NAME,
    ensure_session_layout,
    fold_folder_name,
    resolve_session_root,
    resolve_within_root,
    session_dir,
    state_dir,
    validate_relative_path,
    validate_session_id,
)

LONG_S = ".agent\u017f"  # ".agent" + U+017F (long s); casefold maps it to ".agents"
FULLWIDTH_GIT = ".\uff47\uff49\uff54"  # fullwidth ".git"; NFKC folds to ".git"


def test_blocked_folder_names_exact_set() -> None:
    """The 8 VCS/harness config folders are blocked; .crucible is NOT."""
    assert (
        frozenset({".git", ".claude", ".codex", ".cursor", ".agents", ".vibe", ".opencode", ".ssh"})
        == BLOCKED_FOLDER_NAMES
    )
    assert STATE_DIR_NAME == ".crucible"
    assert STATE_DIR_NAME not in BLOCKED_FOLDER_NAMES
    assert ENV_ROOT_OVERRIDE == "CRUCIBLE_ROOT"


def test_fold_folder_name_nfkc_casefold() -> None:
    assert fold_folder_name(".Git") == ".git"
    assert fold_folder_name(LONG_S) == ".agents"
    assert fold_folder_name(FULLWIDTH_GIT) == ".git"
    assert fold_folder_name(".CRUCIBLE") == ".crucible"


def test_validate_session_id_accepts_slug() -> None:
    assert validate_session_id("research-1") == "research-1"
    assert validate_session_id("a") == "a"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "../escape",
        "a/b",
        "a\\b",
        ".git",
        ".agents",
        LONG_S,
        FULLWIDTH_GIT,
        ".",
        "..",
        "has space",
        "a" * 65,
    ],
)
def test_validate_session_id_rejects_unsafe(bad: str) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        validate_session_id(bad)
    assert excinfo.value.code in {"CRUCIBLE_SESSION_INVALID", "CRUCIBLE_PATH_UNSAFE"}


def test_validate_relative_path_accepts_normal() -> None:
    assert validate_relative_path("findings/a.md") == "findings/a.md"
    assert validate_relative_path("corpus") == "corpus"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "/absolute/path",
        "../escape",
        "a/../b",
        "a//b",
        "./a",
        "a/./b",
        ".git/config",
        ".Git/config",
        ".claude/settings.json",
        ".codex/x",
        ".cursor/x",
        ".agents/x",
        ".vibe/x",
        ".opencode/x",
        ".ssh/key",
        f"{LONG_S}/x",
        f"{FULLWIDTH_GIT}/x",
        "sub/.SSH/x",
    ],
)
def test_validate_relative_path_rejects_unsafe(bad: str) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        validate_relative_path(bad)
    assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"
    assert excinfo.value.exit_code == 2


def test_validate_relative_path_allows_crucible_state_dir() -> None:
    """.crucible itself is the tool's own state root: never blocked."""
    assert validate_relative_path(".crucible/sessions/x/plan.md") == ".crucible/sessions/x/plan.md"


def test_resolve_within_root_normal(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "sub").mkdir()
    resolved = resolve_within_root(root, "sub/file.txt")
    assert resolved == (root / "sub" / "file.txt").resolve()


def test_resolve_within_root_rejects_traversal(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        resolve_within_root(tmp_path, "../outside")
    assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on win32")
def test_resolve_within_root_rejects_symlink_escape(tmp_path: Path) -> None:
    """Symlinks are resolved BEFORE the containment check: escapes fail closed."""
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(CrucibleError) as excinfo:
        resolve_within_root(root, "link/escape.txt")
    assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on win32")
def test_resolve_within_root_rejects_symlink_into_blocked(tmp_path: Path) -> None:
    """A symlink resolving into a blocked folder inside the root is refused."""
    root = tmp_path / "root"
    (root / ".git").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "sub" / "link").symlink_to(root / ".git", target_is_directory=True)
    with pytest.raises(CrucibleError) as excinfo:
        resolve_within_root(root, "sub/link/config")
    assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"


def test_resolve_session_root_env_override_wins(tmp_path: Path) -> None:
    override = tmp_path / "elsewhere"
    override.mkdir()
    resolved = resolve_session_root(tmp_path, {ENV_ROOT_OVERRIDE: str(override)})
    assert resolved == override.resolve()


def test_resolve_session_root_blank_env_ignored(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    start = repo / "a" / "b"
    start.mkdir(parents=True)
    resolved = resolve_session_root(start, {ENV_ROOT_OVERRIDE: "   "})
    assert resolved == repo.resolve()


def test_resolve_session_root_walks_up_to_git_dir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    start = repo / "x" / "y"
    start.mkdir(parents=True)
    assert resolve_session_root(start, {}) == repo.resolve()


def test_resolve_session_root_accepts_git_file_worktree(tmp_path: Path) -> None:
    """A linked worktree (.git is a FILE) still resolves to its own root."""
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /nonexistent\n", encoding="utf-8")
    assert resolve_session_root(worktree, {}) == worktree.resolve()


def test_resolve_session_root_no_repo_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        resolve_session_root(tmp_path, {})
    assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    assert excinfo.value.exit_code == 2


def test_state_and_session_dir_paths(tmp_path: Path) -> None:
    assert state_dir(tmp_path) == tmp_path / ".crucible"
    assert session_dir(tmp_path, "s1") == tmp_path / ".crucible" / "sessions" / "s1"


def test_session_dir_rejects_bad_id(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError):
        session_dir(tmp_path, "../escape")


def test_ensure_session_layout_creates_full_tree(tmp_path: Path) -> None:
    layout = ensure_session_layout(tmp_path, "s1")
    assert layout == tmp_path / ".crucible" / "sessions" / "s1"
    for name in ("plan.md", "todo.md", "checklist.md", "traces.jsonl"):
        assert (layout / name).is_file(), name
    for name in ("findings", "corpus", "trials", "logs"):
        assert (layout / name).is_dir(), name


def test_ensure_session_layout_idempotent_and_respects_existing(tmp_path: Path) -> None:
    layout = ensure_session_layout(tmp_path, "s1")
    plan = layout / "plan.md"
    plan.write_text("operator edited\n", encoding="utf-8")
    again = ensure_session_layout(tmp_path, "s1")
    assert again == layout
    assert plan.read_text(encoding="utf-8") == "operator edited\n"


def test_ensure_session_layout_rejects_bad_id(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError):
        ensure_session_layout(tmp_path, ".git")
