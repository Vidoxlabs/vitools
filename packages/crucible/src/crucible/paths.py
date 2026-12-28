"""Fail-closed path containment for Crucible session/workspace paths (M1).

Two responsibilities:

1. :func:`resolve_session_root` maps a starting directory to the session
   root that will contain ``.crucible/``: a non-blank ``CRUCIBLE_ROOT``
   environment value wins outright; otherwise the nearest directory at or
   above ``start`` containing a ``.git`` entry (directory OR file — a
   linked worktree's ``.git`` file counts, and unlike visceral the state
   stays per-checkout: no ``commondir`` resolution, each checkout gets its
   own ``.crucible/``). No ``.git`` entry anywhere above raises
   :class:`CrucibleError` with code ``CRUCIBLE_SESSION_INVALID``.

2. Fail-closed containment for every session/workspace path:
   :func:`validate_relative_path` rejects empty/absolute/``..``/``.``
   segments and blocked folder names; :func:`resolve_within_root` RESOLVES
   symlinks prior to the containment check, so a symlink escape or a
   symlink into a blocked folder is refused.

Blocked folder names (``.git``, ``.claude``, ``.codex``, ``.cursor``,
``.agents``, ``.vibe``, ``.opencode``, ``.ssh``) match after Unicode NFKC +
casefold() folding of EVERY path segment, so case variants and confusables
(a long-s spelling of ``.agents`` using U+017F, which casefold maps to
``s``, or fullwidth forms, which NFKC folds to ASCII) cannot alias a
blocked name on a case-insensitive filesystem like macOS APFS. ``.crucible``
itself is NOT blocked: it is the tool's own session state root.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path

from crucible.errors import CrucibleError

#: Folder names that are never valid write targets (matched after folding).
#: ``.crucible`` is deliberately absent: it is the tool's own state root.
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
    }
)

#: Non-secret environment variable overriding session-root discovery
#: (declared as ``permissions.env_optional`` in packages/crucible/vitool.toml).
ENV_ROOT_OVERRIDE = "CRUCIBLE_ROOT"

#: Name of the per-root Crucible state directory.
STATE_DIR_NAME = ".crucible"

#: Name of the per-session directory inside ``<root>/.crucible/sessions/``.
SESSIONS_DIR_NAME = "sessions"

#: Session ids are short slugs: no separators, no dots, no whitespace.
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

#: Files created (exclusive-create) in every session directory.
SESSION_FILES: tuple[str, ...] = ("plan.md", "todo.md", "checklist.md", "traces.jsonl")

#: Directories created in every session directory.
SESSION_DIRS: tuple[str, ...] = ("findings", "corpus", "trials", "logs")


def fold_folder_name(name: str) -> str:
    """Canonical comparison form for folder-name matching.

    NFKC normalization + casefold catches every spelling that a
    case-insensitive, normalization-insensitive filesystem (macOS APFS)
    aliases to a blocked name, including confusables that plain ``lower()``
    misses: the long s (U+017F, which casefold maps to ``s``) and fullwidth
    forms (U+FF01-U+FF5E, which NFKC folds to ASCII). Mirrors visceral
    ``paths.fold_folder_name``; both the candidate and the blocked set are
    folded with this same function so membership tests compare like with
    like.
    """
    return unicodedata.normalize("NFKC", name).casefold()


_BLOCKED_FOLDER_NAMES_FOLDED: frozenset[str] = frozenset(
    fold_folder_name(name) for name in BLOCKED_FOLDER_NAMES
)


def _check_segment_not_blocked(segment: str, context: str) -> None:
    """Raise CRUCIBLE_PATH_UNSAFE when a segment folds to a blocked name."""
    if fold_folder_name(segment) in _BLOCKED_FOLDER_NAMES_FOLDED:
        raise CrucibleError.path_unsafe(
            f"{context} targets the blocked folder {segment!r} (VCS and agent "
            "configuration directories are never valid write targets)"
        )


def validate_session_id(session_id: str) -> str:
    """Validate a session id slug; return it unchanged.

    Rejects (``CRUCIBLE_SESSION_INVALID``): empty ids, ids with path
    separators or dots, ids that fold to a blocked folder name, and ids
    outside ``^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$``.
    """
    if not session_id:
        raise CrucibleError.session_invalid("session id must not be empty")
    if not _SESSION_ID_RE.match(session_id):
        raise CrucibleError.session_invalid(
            f"session id {session_id!r} must match {_SESSION_ID_RE.pattern} "
            "(no separators, dots, or whitespace)"
        )
    _check_segment_not_blocked(session_id, f"session id {session_id!r}")
    return session_id


def validate_relative_path(path: str) -> str:
    """Validate a relative POSIX-style session/workspace path; return it unchanged.

    Rejections (each raises :class:`CrucibleError` with code
    ``CRUCIBLE_PATH_UNSAFE``):

    - empty path or empty segment (``a//b``);
    - absolute path (starts with ``/``);
    - any ``..`` traversal segment;
    - any non-canonical ``.`` segment;
    - any segment whose NFKC+casefold form is a blocked folder name.
    """
    if not path:
        raise CrucibleError.path_unsafe("path must not be empty")
    if path.startswith("/"):
        raise CrucibleError.path_unsafe(
            f"path {path!r} is absolute; session paths must be relative POSIX-style"
        )
    for segment in path.split("/"):
        if segment == "..":
            raise CrucibleError.path_unsafe(f"path {path!r} contains a '..' traversal segment")
        if segment == "":
            raise CrucibleError.path_unsafe(f"path {path!r} contains an empty segment")
        if segment == ".":
            raise CrucibleError.path_unsafe(f"path {path!r} contains a non-canonical '.' segment")
        _check_segment_not_blocked(segment, f"path {path!r}")
    return path


def resolve_within_root(root: Path, relative: str) -> Path:
    """Resolve ``relative`` under ``root`` fail-closed; return the resolved path.

    The path is validated first (:func:`validate_relative_path`), then
    RESOLVED (symlinks collapsed) before the containment check: the resolved
    candidate must stay inside the resolved root, and every segment of its
    root-relative form must fold clear of the blocked set. A symlink escape
    or a symlink into a blocked folder raises ``CRUCIBLE_PATH_UNSAFE``.
    """
    validate_relative_path(relative)
    resolved_root = root.expanduser().resolve()
    candidate = resolved_root.joinpath(*relative.split("/")).resolve()
    try:
        inner = candidate.relative_to(resolved_root)
    except ValueError:
        raise CrucibleError.path_unsafe(
            f"path {relative!r} resolves outside the root {resolved_root} via a symlink"
        ) from None
    for part in inner.parts:
        _check_segment_not_blocked(part, f"path {relative!r}")
    return candidate


def resolve_session_root(start: Path, env: Mapping[str, str] | None = None) -> Path:
    """Resolve the session root for ``start`` (the dir that will hold ``.crucible/``).

    Resolution order:

    1. A non-blank ``CRUCIBLE_ROOT`` value in ``env`` wins outright (the
       resolved path is returned as-is).
    2. Otherwise walk up from ``start`` to the nearest directory containing
       a ``.git`` entry — a ``.git`` directory (main checkout) or a ``.git``
       FILE (linked worktree; the worktree root itself is the session root,
       state stays per-checkout).
    3. No ``.git`` entry anywhere above -> :class:`CrucibleError` with code
       ``CRUCIBLE_SESSION_INVALID``.

    The returned root is fully resolved (symlinks collapsed).
    """
    if env is not None:
        raw = env.get(ENV_ROOT_OVERRIDE, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    current = start.expanduser().resolve()
    if current.is_file():
        current = current.parent
    for directory in (current, *current.parents):
        if (directory / ".git").exists():
            return directory
    raise CrucibleError.session_invalid(
        f"no .git entry found at or above {start}; run crucible inside a git "
        f"repository or set {ENV_ROOT_OVERRIDE} to the session root"
    )


def state_dir(root: Path) -> Path:
    """Return ``<root>/.crucible`` without creating it."""
    return root / STATE_DIR_NAME


def session_dir(root: Path, session_id: str) -> Path:
    """Return ``<root>/.crucible/sessions/<session_id>`` without creating it."""
    validate_session_id(session_id)
    return state_dir(root) / SESSIONS_DIR_NAME / session_id


def _create_file_once(path: Path, content: str) -> None:
    """Exclusive-create ``path`` with ``content``; an existing file is respected.

    Exclusive creation (``open "x"``) means no replace-onto-existing in the
    common path, which keeps concurrent first-connects safe on Windows (which
    denies concurrent replaces of one destination), and operator-edited
    content is never rewritten.
    """
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except FileExistsError:
        return


def ensure_session_layout(root: Path, session_id: str) -> Path:
    """Create the session directory layout and return the session directory.

    Creates ``<root>/.crucible/sessions/<session_id>/`` with ``plan.md``,
    ``todo.md``, ``checklist.md``, ``traces.jsonl`` (exclusive-create, so
    existing operator content is respected) and the ``findings/``,
    ``corpus/``, ``trials/``, ``logs/`` directories. The WAL ``state.db``
    itself is created by :func:`crucible.db.connect_session` (the explicit
    create primitive), and the ``.crucible/.gitignore`` by
    :func:`crucible.db.ensure_state_dir`.
    Idempotent: re-running respects everything that already exists. Called
    only from the explicit-create path (:func:`crucible.db.connect_session`,
    wired to the init action) — never from a read-only command (M5b).
    """
    layout = session_dir(root, session_id)
    layout.mkdir(parents=True, exist_ok=True)
    for name in SESSION_DIRS:
        (layout / name).mkdir(exist_ok=True)
    for name in SESSION_FILES:
        content = "" if name == "traces.jsonl" else f"# Crucible session {session_id}: {name}\n"
        _create_file_once(layout / name, content)
    return layout
