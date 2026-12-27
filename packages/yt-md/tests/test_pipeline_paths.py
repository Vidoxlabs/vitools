"""Output path containment tests (corrections 23 and 24; build-prompt Part 7).

Path traversal, symlink escape, blocked folders in MIXED case, workspace
root/home refusal, and the explicit --allow-external-output override.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from yt_md.errors import YtMdError
from yt_md.pipeline import (
    BLOCKED_FOLDER_NAMES,
    TranscribeOptions,
    Transcriber,
    resolve_output_dir,
    resolve_workspace,
)
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_caption_result,
    make_metadata,
    make_workspace,
)


def make_transcriber(workspace: Path, env: dict[str, str] | None = None) -> Transcriber:
    return Transcriber(
        caption_provider=FakeCaptionProvider(result=make_caption_result()),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env=env if env is not None else {"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


def test_relative_output_dir_inside_workspace_ok(workspace: Path) -> None:
    resolved = resolve_output_dir(workspace, "notes/transcripts", allow_external=False)
    assert resolved == (workspace / "notes" / "transcripts").resolve()


def test_dotdot_traversal_rejected(workspace: Path) -> None:
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, "../outside", allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert excinfo.value.exit_code == 2


def test_dotdot_that_stays_inside_is_still_rejected(workspace: Path) -> None:
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, "notes/../notes", allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_absolute_path_outside_workspace_rejected(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, str(outside), allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert "--allow-external-output" in excinfo.value.message


def test_allow_external_output_overrides_containment(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    resolved = resolve_output_dir(workspace, str(outside), allow_external=True)
    assert resolved == outside.resolve()


@pytest.mark.parametrize(
    "folder",
    [
        ".git",
        ".Git",
        ".GIT",
        ".claude",
        ".CLAUDE",
        ".Codex",
        ".CURSOR",
        ".Agents",
        ".VIBE",
        ".OpenCode",
        ".SSH",
        ".ssh",
    ],
)
def test_blocked_folders_rejected_case_insensitively(workspace: Path, folder: str) -> None:
    target = workspace / folder
    target.mkdir()
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, folder, allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    # Blocked names apply even with the external-output override.
    with pytest.raises(YtMdError) as excinfo_override:
        resolve_output_dir(workspace, folder, allow_external=True)
    assert excinfo_override.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_blocked_folder_names_list_is_exact() -> None:
    assert (
        frozenset({".git", ".claude", ".codex", ".cursor", ".agents", ".vibe", ".opencode", ".ssh"})
        == BLOCKED_FOLDER_NAMES
    )


# --- Unicode confusable helpers for the blocked-folder regression tests ------
# Built from code points (not literal characters) so the test source stays pure
# ASCII; ruff RUF001/RUF002 flag literal confusable characters in source, and a
# security regression test must pin the EXACT code points it exercises.
LONG_S = "\u017f"  # LATIN SMALL LETTER LONG S; casefold() maps it to "s"


def _fullwidth(text: str) -> str:
    """Return the fullwidth (U+FF01-U+FF5E) form of printable ASCII ``text``."""
    return "".join(chr(ord(ch) + 0xFEE0) if 0x21 <= ord(ch) <= 0x7E else ch for ch in text)


@pytest.mark.parametrize(
    "folder",
    [
        ".agent" + LONG_S,  # long s: APFS aliases this with .agents
        ".Agent" + LONG_S,  # mixed case + long s
        ".agentS",  # plain capital S still folds to .agents
        "." + LONG_S + LONG_S + "h",  # long s twice: aliases .ssh
        ".cur" + LONG_S + "or",  # long s: aliases .cursor
        "." + _fullwidth("Git"),  # fullwidth: NFKC folds to .git
        "." + _fullwidth("ssh"),  # fullwidth: NFKC folds to .ssh
        "." + _fullwidth("claude"),  # fullwidth claude
        ".co" + _fullwidth("d") + "e" + _fullwidth("x"),  # mixed ASCII + fullwidth
    ],
)
def test_blocked_folders_rejected_unicode_confusables(workspace: Path, folder: str) -> None:
    """Unicode confusables of blocked names are refused on every filesystem.

    macOS APFS is case-insensitive AND normalization-insensitive, so it aliases a
    name ending in U+017F (long s) with the ``s``-ending blocked name; a
    ``lower()``-only check let a write to such a folder land inside the blocked
    one. The comparison now folds each path part with NFKC + casefold, which also
    catches fullwidth compatibility forms. The check is purely string-based on
    the resolved path, so it holds on case-sensitive filesystems too.
    """
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, folder, allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    # The blocked-folder check (not containment) must be what fired.
    assert "blocked folder" in excinfo.value.message
    # Blocked names apply even with the external-output override.
    with pytest.raises(YtMdError) as excinfo_override:
        resolve_output_dir(workspace, folder, allow_external=True)
    assert excinfo_override.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert "blocked folder" in excinfo_override.value.message


def test_non_blocked_confusable_is_allowed(workspace: Path) -> None:
    """A confusable that does NOT fold to a blocked name stays allowed.

    Negative control: a name ending in U+017F after ``cod`` folds to ``.cods``
    (not a blocked name), so it must not be refused — the fold must not
    over-block legitimate names.
    """
    name = ".cod" + LONG_S
    resolved = resolve_output_dir(workspace, name, allow_external=False)
    assert resolved == (workspace / name).resolve()


def test_blocked_folder_as_parent_component_rejected(workspace: Path) -> None:
    nested = workspace / ".CoDeX" / "notes"
    nested.mkdir(parents=True)
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, ".CoDeX/notes", allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def _symlink_or_skip(link: Path, target: Path) -> None:
    """Create a directory symlink, or skip when the platform forbids it.

    Windows runners may deny symlink creation without extra privileges; the
    containment logic itself is still exercised by the non-symlink tests.
    (Platform capability guard, recorded in docs/decisions.md.)
    """
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted on this platform: {exc}")


def test_symlink_escape_rejected(workspace: Path, tmp_path: Path) -> None:
    """Symlinks are resolved BEFORE the containment check (correction 24)."""
    outside = tmp_path / "outside-target"
    outside.mkdir()
    link = workspace / "linked"
    _symlink_or_skip(link, outside)
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, "linked", allow_external=False)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_symlink_within_workspace_allowed(workspace: Path) -> None:
    real = workspace / "real-notes"
    real.mkdir()
    link = workspace / "alias"
    _symlink_or_skip(link, real)
    resolved = resolve_output_dir(workspace, "alias", allow_external=False)
    assert resolved == real.resolve()


def test_symlink_to_blocked_folder_rejected(workspace: Path, tmp_path: Path) -> None:
    blocked_outside = tmp_path / ".Git"
    blocked_outside.mkdir()
    link = workspace / "sneaky"
    _symlink_or_skip(link, blocked_outside)
    with pytest.raises(YtMdError) as excinfo:
        resolve_output_dir(workspace, "sneaky", allow_external=True)
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_workspace_defaults_to_cwd(tmp_path: Path) -> None:
    resolved = resolve_workspace({}, tmp_path)
    assert resolved == tmp_path.resolve()


def test_workspace_env_var_overrides_cwd(workspace: Path, tmp_path: Path) -> None:
    resolved = resolve_workspace({"YT_MD_WORKSPACE": str(workspace)}, tmp_path)
    assert resolved == workspace.resolve()


def test_home_folder_as_workspace_refused() -> None:
    home = Path.home()
    with pytest.raises(YtMdError) as excinfo:
        resolve_workspace({"YT_MD_WORKSPACE": str(home)}, Path.cwd())
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert "YT_MD_WORKSPACE" in excinfo.value.message


def test_filesystem_root_as_workspace_refused() -> None:
    with pytest.raises(YtMdError) as excinfo:
        resolve_workspace({"YT_MD_WORKSPACE": os.sep}, Path.cwd())
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert "YT_MD_WORKSPACE" in excinfo.value.message


def test_cwd_home_folder_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/example/home"))
    with pytest.raises(YtMdError) as excinfo:
        resolve_workspace({}, Path("/example/home"))
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_transcribe_refuses_unsafe_output_dir(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    transcriber = make_transcriber(workspace)
    with pytest.raises(YtMdError) as excinfo:
        transcriber.transcribe(TranscribeOptions(url_or_id=VIDEO_ID, output_dir=str(outside)))
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


def test_transcribe_with_allow_external_output_writes(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    transcriber = make_transcriber(workspace)
    result = transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir=str(outside), allow_external_output=True)
    )
    assert Path(result.output_path).parent == outside.resolve()


def test_transcribe_rejects_blocked_folder_mixed_case(workspace: Path) -> None:
    (workspace / ".Claude").mkdir()
    transcriber = make_transcriber(workspace)
    with pytest.raises(YtMdError) as excinfo:
        transcriber.transcribe(TranscribeOptions(url_or_id=VIDEO_ID, output_dir=".Claude"))
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)
