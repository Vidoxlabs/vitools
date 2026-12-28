"""Tests for visceral.paths: coordination-root resolution and pattern validation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from visceral.paths import (
    VisceralPathError,
    resolve_coordination_root,
    validate_rel_pattern,
)


def _make_main_checkout(root: Path) -> Path:
    """Create a fake main checkout (``<root>/.git/`` directory); return ``root``."""
    (root / ".git").mkdir(parents=True)
    return root


def _make_linked_worktree(main_root: Path, worktree: Path, worktree_id: str = "wt1") -> Path:
    """Create a fake linked worktree whose ``.git`` file points at the main checkout."""
    gitdir = main_root / ".git" / "worktrees" / worktree_id
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    return worktree


def test_main_checkout_root(tmp_path: Path) -> None:
    """A plain ``.git`` directory means main checkout: the root is that directory."""
    main = _make_main_checkout(tmp_path / "repo")
    assert resolve_coordination_root(main) == main.resolve()


def test_main_checkout_root_from_subdirectory(tmp_path: Path) -> None:
    """Resolution walks up from a nested start directory to the checkout root."""
    main = _make_main_checkout(tmp_path / "repo")
    nested = main / "src" / "pkg"
    nested.mkdir(parents=True)
    assert resolve_coordination_root(nested) == main.resolve()


def test_linked_worktree_shares_main_root(tmp_path: Path) -> None:
    """A ``.git`` FILE resolves via ``<gitdir>/commondir`` to the main checkout root."""
    main = _make_main_checkout(tmp_path / "repo")
    worktree = _make_linked_worktree(main, tmp_path / "wt")
    assert resolve_coordination_root(worktree) == main.resolve()


def test_linked_worktree_root_from_subdirectory(tmp_path: Path) -> None:
    """A nested directory inside a linked worktree resolves to the same main root."""
    main = _make_main_checkout(tmp_path / "repo")
    worktree = _make_linked_worktree(main, tmp_path / "wt")
    nested = worktree / "src" / "pkg"
    nested.mkdir(parents=True)
    assert resolve_coordination_root(nested) == main.resolve()


def test_main_and_worktree_agree_on_coordination_root(tmp_path: Path) -> None:
    """Main checkout and linked worktree share one ``<root>/.visceral/state.db``."""
    main = _make_main_checkout(tmp_path / "repo")
    worktree = _make_linked_worktree(main, tmp_path / "wt")
    assert resolve_coordination_root(main) == resolve_coordination_root(worktree)


def test_linked_worktree_relative_gitdir(tmp_path: Path) -> None:
    """A relative ``gitdir:`` path is resolved against the worktree directory."""
    main = _make_main_checkout(tmp_path / "repo")
    gitdir = main / ".git" / "worktrees" / "wt1"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: ../repo/.git/worktrees/wt1\n", encoding="utf-8")
    assert resolve_coordination_root(worktree) == main.resolve()


def test_missing_git_entry_raises(tmp_path: Path) -> None:
    """No ``.git`` at or above the start directory is a clean error."""
    isolated = tmp_path / "deep" / "deeper"
    isolated.mkdir(parents=True)
    with pytest.raises(VisceralPathError) as excinfo:
        resolve_coordination_root(isolated)
    assert excinfo.value.code == "VISCERAL_NOT_A_REPO"


def test_malformed_git_file_raises(tmp_path: Path) -> None:
    """A ``.git`` file without a ``gitdir:`` line is a clean error."""
    bogus = tmp_path / "bogus"
    bogus.mkdir()
    (bogus / ".git").write_text("not a gitdir file\n", encoding="utf-8")
    with pytest.raises(VisceralPathError) as excinfo:
        resolve_coordination_root(bogus)
    assert excinfo.value.code == "VISCERAL_INVALID_GITFILE"


def test_gitdir_without_commondir_raises(tmp_path: Path) -> None:
    """A gitdir with no ``commondir`` file is not a linked worktree: clean error."""
    main = _make_main_checkout(tmp_path / "repo")
    gitdir = main / ".git" / "worktrees" / "wt1"
    gitdir.mkdir(parents=True)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    with pytest.raises(VisceralPathError) as excinfo:
        resolve_coordination_root(worktree)
    assert excinfo.value.code == "VISCERAL_INVALID_GITFILE"


def test_env_override_wins(tmp_path: Path) -> None:
    """``VISCERAL_ROOT`` overrides discovery, even outside any repository."""
    custom = tmp_path / "custom-root"
    root = resolve_coordination_root(tmp_path, env={"VISCERAL_ROOT": str(custom)})
    assert root == custom.resolve()


def test_env_override_beats_repo_discovery(tmp_path: Path) -> None:
    """``VISCERAL_ROOT`` wins even when started inside a real checkout."""
    main = _make_main_checkout(tmp_path / "repo")
    custom = tmp_path / "custom-root"
    root = resolve_coordination_root(main, env={"VISCERAL_ROOT": str(custom)})
    assert root == custom.resolve()


def test_blank_env_value_falls_through(tmp_path: Path) -> None:
    """A blank ``VISCERAL_ROOT`` is ignored and discovery proceeds."""
    main = _make_main_checkout(tmp_path / "repo")
    assert resolve_coordination_root(main, env={"VISCERAL_ROOT": "   "}) == main.resolve()


# ---------------------------------------------------------------------------
# validate_rel_pattern
# ---------------------------------------------------------------------------


def test_allowed_patterns_pass_unchanged(tmp_path: Path) -> None:
    """Well-formed relative glob patterns validate and are returned unchanged."""
    for pattern in (
        "src/auth/**",
        "src/mod0/**",
        "plans/*.md",
        "learnings.jsonl",
        "a/b/c.txt",
        "src/*",
        "**",
    ):
        assert validate_rel_pattern(pattern, root=tmp_path) == pattern


def test_traversal_rejected(tmp_path: Path) -> None:
    """``..`` segments are rejected anywhere in the pattern."""
    for pattern in ("..", "../evil", "src/../auth", "src/../../x", "a/b/../../../c"):
        with pytest.raises(VisceralPathError) as excinfo:
            validate_rel_pattern(pattern, root=tmp_path)
        assert excinfo.value.code == "VISCERAL_PATTERN_TRAVERSAL"


def test_absolute_rejected(tmp_path: Path) -> None:
    """Absolute patterns are rejected."""
    for pattern in ("/etc/passwd", "/abs/path/**", "/"):
        with pytest.raises(VisceralPathError) as excinfo:
            validate_rel_pattern(pattern, root=tmp_path)
        assert excinfo.value.code == "VISCERAL_PATTERN_ABSOLUTE"


def test_empty_and_dot_segments_rejected(tmp_path: Path) -> None:
    """Empty patterns, empty segments, and ``.`` segments are rejected."""
    for pattern in ("", "src//auth", "src/", "./src", "src/./auth", "."):
        with pytest.raises(VisceralPathError):
            validate_rel_pattern(pattern, root=tmp_path)


def test_blocked_folders_rejected(tmp_path: Path) -> None:
    """Literal blocked folder segments are rejected at any position."""
    for pattern in (
        ".git/**",
        ".claude/x",
        "src/.git/config",
        ".codex/**",
        ".cursor/**",
        ".agents/**",
        ".vibe/**",
        ".opencode/**",
        ".ssh/**",
        ".SSH/**",
        ".Git/**",
    ):
        with pytest.raises(VisceralPathError) as excinfo:
            validate_rel_pattern(pattern, root=tmp_path)
        assert excinfo.value.code == "VISCERAL_PATTERN_BLOCKED"


def test_nfkc_confusable_blocked_folder_rejected(tmp_path: Path) -> None:
    """NFKC+casefold confusables of blocked names are rejected (U+017F long s)."""
    confusable = ".agent\u017f"  # ".agent" + U+017F; folds to ".agents" via casefold
    assert confusable != ".agents"
    with pytest.raises(VisceralPathError) as excinfo:
        validate_rel_pattern(f"{confusable}/**", root=tmp_path)
    assert excinfo.value.code == "VISCERAL_PATTERN_BLOCKED"


def test_fullwidth_confusable_blocked_folder_rejected(tmp_path: Path) -> None:
    """Fullwidth forms fold to ASCII under NFKC and are rejected."""
    fullwidth = ".\uff47it"  # "." + U+FF47 (fullwidth g) + "it"; NFKC folds it to "g"
    with pytest.raises(VisceralPathError) as excinfo:
        validate_rel_pattern(f"{fullwidth}/**", root=tmp_path)
    assert excinfo.value.code == "VISCERAL_PATTERN_BLOCKED"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on win32")
def test_symlink_escape_rejected(tmp_path: Path) -> None:
    """A literal prefix that resolves outside the root via a symlink is rejected."""
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(VisceralPathError) as excinfo:
        validate_rel_pattern("link/evil/**", root=root)
    assert excinfo.value.code == "VISCERAL_PATTERN_ESCAPE"
    # Control: a real in-root directory still passes.
    (root / "src").mkdir()
    assert validate_rel_pattern("src/**", root=root) == "src/**"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on win32")
def test_symlink_into_blocked_folder_rejected(tmp_path: Path) -> None:
    """A symlink that resolves into a blocked folder inside the root is rejected."""
    root = tmp_path / "root"
    (root / ".git").mkdir(parents=True)
    (root / "sub").symlink_to(root / ".git", target_is_directory=True)
    with pytest.raises(VisceralPathError) as excinfo:
        validate_rel_pattern("sub/config", root=root)
    assert excinfo.value.code in ("VISCERAL_PATTERN_BLOCKED", "VISCERAL_PATTERN_ESCAPE")


def test_glob_segments_are_not_literal_checked(tmp_path: Path) -> None:
    """Glob segments are enforced at resolve time, not pattern time (documented)."""
    assert validate_rel_pattern("src/*", root=tmp_path) == "src/*"
    assert validate_rel_pattern("src/**", root=tmp_path) == "src/**"


def test_validate_without_root_skips_filesystem_checks() -> None:
    """Without a root, only the pure pattern checks run."""
    assert validate_rel_pattern("src/auth/**") == "src/auth/**"
    with pytest.raises(VisceralPathError):
        validate_rel_pattern("../evil")


def test_state_dir_is_a_blocked_lease_target(tmp_path: Path) -> None:
    """WO-V3b finding 3: the tool's own coordination state directory is a
    blocked lease target — workers must never claim/write the coordination
    database or plan files. Literal segments are rejected at any position."""
    for pattern in (
        ".visceral/**",
        ".visceral/state.db",
        ".visceral/plans/run-1.md",
        "src/.visceral/x",
    ):
        with pytest.raises(VisceralPathError) as excinfo:
            validate_rel_pattern(pattern, root=tmp_path)
        assert excinfo.value.code == "VISCERAL_PATTERN_BLOCKED"


def test_state_dir_confusable_variants_rejected(tmp_path: Path) -> None:
    """WO-V3b finding 3: casefold and NFKC confusables of ``.visceral`` are
    rejected too (a case-insensitive filesystem aliases them to the real
    state directory)."""
    upper = ".VISCERAL"
    assert upper != ".visceral"
    fullwidth = "".join(chr(ord(char) + 0xFEE0) for char in ".visceral")
    assert fullwidth != ".visceral"
    for name in (upper, fullwidth):
        with pytest.raises(VisceralPathError) as excinfo:
            validate_rel_pattern(f"{name}/**", root=tmp_path)
        assert excinfo.value.code == "VISCERAL_PATTERN_BLOCKED"


def test_similar_but_distinct_folder_names_still_allowed(tmp_path: Path) -> None:
    """WO-V3b finding 3 (control): names that merely resemble ``.visceral``
    are not over-blocked; ordinary patterns still validate unchanged."""
    for pattern in (".visceralish/**", "visceral/**", "src/**", "src/.visceral-notes/x"):
        assert validate_rel_pattern(pattern, root=tmp_path) == pattern


def test_blocked_set_covers_the_state_dir_name() -> None:
    """Drift guard (WO-V3b finding 3): ``BLOCKED_FOLDER_NAMES`` carries
    ``.visceral`` as a literal mirroring ``db.STATE_DIR_NAME`` (paths must
    stay stdlib-only for the lazy CLI imports), so pin the two together."""
    from visceral import db
    from visceral.paths import BLOCKED_FOLDER_NAMES, fold_folder_name

    folded_blocked = {fold_folder_name(name) for name in BLOCKED_FOLDER_NAMES}
    assert fold_folder_name(db.STATE_DIR_NAME) in folded_blocked
