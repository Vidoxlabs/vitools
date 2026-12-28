"""Path resolution and pattern validation for Visceral coordination (WO-V0).

Two responsibilities:

1. :func:`resolve_coordination_root` maps any directory inside a Git checkout
   — a main checkout (``.git`` is a directory) or a linked worktree
   (``.git`` is a FILE containing ``gitdir: <repo>/.git/worktrees/<id>``) —
   to one canonical root, so every checkout of the same repository shares a
   single ``<canonical_root>/.visceral/state.db``. Linked worktrees resolve
   through ``<gitdir>/commondir`` to the main checkout's git directory.
   Missing or invalid structures raise :class:`VisceralPathError` cleanly.

2. :func:`validate_rel_pattern` validates relative POSIX-style lease glob
   patterns: no absolute paths, no ``..`` traversal, no empty/``.`` segments,
   no literal segment that folds (NFKC + casefold, mirroring yt-md's
   ``_fold_folder_name``) to a blocked folder name, and no literal prefix
   that escapes the root through a symlink. Glob segments (containing
   ``*``, ``?`` or ``[``) are enforced at resolve time against concrete
   paths, not at pattern time — see the function docstring.

Blocked folder names match case-insensitively and normalization-insensitively
so confusables such as ``.agent`` + U+017F (long s, which casefold maps to
``s``) or fullwidth forms (which NFKC folds to ASCII) cannot alias a blocked
name on a case-insensitive filesystem like macOS APFS.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from pathlib import Path

#: Folder names that are never valid lease targets (matched after folding).
#: ``.visceral`` is the tool's own coordination state directory: workers must
#: never lease or write the coordination database and plan files (WO-V3b
#: review finding 3). It is kept as a LITERAL mirroring
#: ``visceral.db.STATE_DIR_NAME`` because this module must stay stdlib-only —
#: the CLI imports it at module level and ``visceral.db`` is deliberately
#: lazy (see tests/test_visceral_lazy_imports.py); the drift guard
#: ``test_blocked_set_covers_the_state_dir_name`` pins the two together.
BLOCKED_FOLDER_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".claude",
        ".codex",
        ".cursor",
        ".agents",
        ".vibe",
        ".opencode",
        ".ssh",
        ".visceral",
    }
)

#: Non-secret environment variable overriding coordination-root discovery
#: (declared as ``permissions.env_optional`` in packages/visceral/vitool.toml).
ENV_ROOT_OVERRIDE = "VISCERAL_ROOT"

_GLOB_CHARS = frozenset("*?[")


class VisceralPathError(Exception):
    """A path or pattern failure with a stable machine-readable ``code``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def fold_folder_name(name: str) -> str:
    """Canonical comparison form for folder-name matching.

    NFKC normalization + casefold catches every spelling that a
    case-insensitive, normalization-insensitive filesystem (macOS APFS)
    aliases to a blocked name, including confusables that plain ``lower()``
    misses: the long s (U+017F, which casefold maps to ``s``) and fullwidth
    forms (U+FF01-U+FF5E, which NFKC folds to ASCII). Mirrors yt-md
    ``pipeline._fold_folder_name``; both the candidate and the blocked set
    are folded with this same function so membership tests compare like
    with like.
    """
    return unicodedata.normalize("NFKC", name).casefold()


_BLOCKED_FOLDER_NAMES_FOLDED: frozenset[str] = frozenset(
    fold_folder_name(name) for name in BLOCKED_FOLDER_NAMES
)


def resolve_coordination_root(start: Path, env: Mapping[str, str] | None = None) -> Path:
    """Resolve the canonical coordination root for ``start``.

    Resolution order:

    1. A non-blank ``VISCERAL_ROOT`` value in ``env`` wins outright (the
       resolved path is returned as-is; callers treat it as the root that
       will contain ``.visceral/``).
    2. Otherwise walk up from ``start`` to the nearest directory containing
       a ``.git`` entry:
        - ``.git`` directory -> main checkout; that directory is the root.
        - ``.git`` file -> linked worktree; resolve via
          :func:`_resolve_linked_worktree_root` to the main checkout root.
    3. No ``.git`` entry anywhere above -> :class:`VisceralPathError`
       with code ``VISCERAL_NOT_A_REPO``.

    The returned root is fully resolved (symlinks collapsed), so a main
    checkout and any of its linked worktrees yield the same path and share
    ``<root>/.visceral/state.db``.
    """
    if env is not None:
        raw = env.get(ENV_ROOT_OVERRIDE, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    current = start.expanduser().resolve()
    if current.is_file():
        current = current.parent
    for directory in (current, *current.parents):
        dotgit = directory / ".git"
        if dotgit.is_dir():
            return directory
        if dotgit.is_file():
            return _resolve_linked_worktree_root(directory, dotgit)
    raise VisceralPathError(
        "VISCERAL_NOT_A_REPO",
        f"no .git entry found at or above {start}; run visceral inside a git "
        f"repository or set {ENV_ROOT_OVERRIDE} to the coordination root",
    )


def _resolve_linked_worktree_root(worktree_root: Path, dotgit_file: Path) -> Path:
    """Resolve a linked worktree's ``.git`` file to the main checkout root.

    The file's first line is ``gitdir: <path>`` (absolute, or relative to
    the directory containing the ``.git`` file). The gitdir of a linked
    worktree contains a ``commondir`` file whose first line points (absolute
    or gitdir-relative) at the main checkout's git directory; the canonical
    root is that directory's parent. Any missing or malformed piece raises
    :class:`VisceralPathError` with code ``VISCERAL_INVALID_GITFILE`` —
    submodule (``.git/modules/...``) and ``--separate-git-dir`` layouts have
    no ``commondir`` file and are rejected cleanly rather than misresolved.
    """
    try:
        text = dotgit_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE", f"cannot read {dotgit_file}: {exc}"
        ) from exc
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    if not first.startswith("gitdir:"):
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE",
            f"{dotgit_file} does not open with 'gitdir: <path>'; unsupported .git file layout",
        )
    raw_gitdir = first[len("gitdir:") :].strip()
    if not raw_gitdir:
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE", f"{dotgit_file} has an empty gitdir path"
        )
    gitdir = Path(raw_gitdir).expanduser()
    if not gitdir.is_absolute():
        gitdir = worktree_root / gitdir
    gitdir = gitdir.resolve()
    commondir_file = gitdir / "commondir"
    if not commondir_file.is_file():
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE",
            f"{gitdir} has no commondir file; only linked worktrees "
            "(git worktree add) are supported, not submodule or "
            "--separate-git-dir layouts",
        )
    try:
        common_lines = commondir_file.read_text(encoding="utf-8").splitlines()
        raw_common = common_lines[0].strip() if common_lines else ""
    except OSError as exc:
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE", f"cannot read {commondir_file}: {exc}"
        ) from exc
    if not raw_common:
        raise VisceralPathError("VISCERAL_INVALID_GITFILE", f"{commondir_file} is empty")
    common = Path(raw_common).expanduser()
    if not common.is_absolute():
        common = gitdir / raw_common
    common = common.resolve()
    if not common.is_dir():
        raise VisceralPathError(
            "VISCERAL_INVALID_GITFILE", f"commondir target {common} is not a directory"
        )
    return common.parent


def _is_glob_segment(segment: str) -> bool:
    """True when the segment contains glob metacharacters."""
    return any(char in segment for char in _GLOB_CHARS)


def validate_rel_pattern(pattern: str, root: Path | None = None) -> str:
    """Validate a relative POSIX-style lease glob pattern; return it unchanged.

    Rejections (each raises :class:`VisceralPathError` with a stable code):

    - ``VISCERAL_PATTERN_EMPTY``: empty pattern or empty segment (``a//b``).
    - ``VISCERAL_PATTERN_ABSOLUTE``: pattern starts with ``/``.
    - ``VISCERAL_PATTERN_TRAVERSAL``: any ``..`` segment.
    - ``VISCERAL_PATTERN_DOT``: any ``.`` segment (non-canonical).
    - ``VISCERAL_PATTERN_BLOCKED``: a literal (non-glob) segment whose
      NFKC+casefold form is a blocked folder name, or — when ``root`` is
      given — a resolved literal-prefix part that folds to one.
    - ``VISCERAL_PATTERN_ESCAPE``: when ``root`` is given, the leading
      literal prefix (segments up to the first glob segment) resolves
      outside ``root`` through a symlink.

    Glob segments are deliberately NOT matched against blocked names here:
    ``*`` and ``**`` match many names and rejecting them would make every
    recursive pattern invalid. Concrete paths are checked against the
    blocked set when they are resolved at lease-use time (WO-V1), the same
    way yt-md checks resolved output paths. Patterns are POSIX-style:
    ``/`` separators, case-sensitive semantics (comparison folds only for
    the blocked-name check).
    """
    if not pattern:
        raise VisceralPathError("VISCERAL_PATTERN_EMPTY", "pattern must not be empty")
    if pattern.startswith("/"):
        raise VisceralPathError(
            "VISCERAL_PATTERN_ABSOLUTE",
            f"pattern {pattern!r} is absolute; lease patterns must be relative POSIX-style globs",
        )
    segments = pattern.split("/")
    for segment in segments:
        if segment == "..":
            raise VisceralPathError(
                "VISCERAL_PATTERN_TRAVERSAL",
                f"pattern {pattern!r} contains a '..' traversal segment",
            )
        if segment == "":
            raise VisceralPathError(
                "VISCERAL_PATTERN_EMPTY",
                f"pattern {pattern!r} contains an empty segment",
            )
        if segment == ".":
            raise VisceralPathError(
                "VISCERAL_PATTERN_DOT",
                f"pattern {pattern!r} contains a non-canonical '.' segment",
            )
        if (
            not _is_glob_segment(segment)
            and fold_folder_name(segment) in _BLOCKED_FOLDER_NAMES_FOLDED
        ):
            raise VisceralPathError(
                "VISCERAL_PATTERN_BLOCKED",
                f"pattern {pattern!r} targets the blocked folder {segment!r} "
                "(agent configuration, VCS, and coordination-state directories "
                "are never valid lease targets)",
            )
    if root is not None:
        _check_literal_prefix(root, segments, pattern)
    return pattern


def _check_literal_prefix(root: Path, segments: list[str], pattern: str) -> None:
    """Resolve the leading literal segments under ``root`` and check containment."""
    prefix: list[str] = []
    for segment in segments:
        if _is_glob_segment(segment):
            break
        prefix.append(segment)
    if not prefix:
        # The pattern opens with a glob segment: nothing concrete to resolve.
        return
    resolved_root = root.resolve()
    resolved = resolved_root.joinpath(*prefix).resolve()
    try:
        relative = resolved.relative_to(resolved_root)
    except ValueError:
        raise VisceralPathError(
            "VISCERAL_PATTERN_ESCAPE",
            f"pattern {pattern!r} resolves outside the root {resolved_root} via a symlink",
        ) from None
    for part in relative.parts:
        if fold_folder_name(part) in _BLOCKED_FOLDER_NAMES_FOLDED:
            raise VisceralPathError(
                "VISCERAL_PATTERN_BLOCKED",
                f"pattern {pattern!r} resolves into the blocked folder {part!r}",
            )
