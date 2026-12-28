"""File-pattern leases over the Visceral state database (WO-V0).

A lease grants one holder (a subagent) exclusive coordination rights over
a set of repo-relative paths described by a POSIX-style glob pattern.
Overlap between patterns is decided by :func:`patterns_overlap`:
``*`` matches within one path segment, ``**`` matches across
directories. Acquisition is atomic — expired-lease reaping, overlap
checking, and insertion run inside ONE ``BEGIN IMMEDIATE`` transaction
(see :func:`visceral.db.write_transaction`), so concurrent acquirers
serialize and exactly one winner emerges per overlapping pattern set,
with zero SQLITE_BUSY errors (proven by
``tests/test_db_concurrency.py``). Callers composing several writes into
one larger atomic operation use :func:`acquire_lease_in_transaction` —
the same core without its own ``BEGIN`` (WO-V3c: ``orchestrator.claim``
acquires all of a task's pattern leases and flips the task status in a
single transaction, so a concurrent re-plan cannot tear the two apart).
The overlap check excludes leases
whose (run_id, task_id, holder) exactly match the requester: self
re-acquisition (one task's own overlapping patterns) is not a conflict,
while different tasks/holders still conflict (WO-V3b finding 1).

Pattern validation (absolute paths, ``..`` traversal, blocked folders,
symlink escapes) lives in :func:`visceral.paths.validate_rel_pattern`;
callers are expected to validate before acquiring (WO-V1 wires that in).
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

from visceral.db import utcnow_iso, write_transaction
from visceral.paths import fold_folder_name

#: Columns of the leases table, in row order.
_LEASE_COLUMNS = "lease_id, path_pattern, holder, run_id, task_id, acquired_at, expires_at"


class LeaseConflictError(Exception):
    """An acquire overlapped an active lease held by someone else.

    Attributes: ``path_pattern`` and ``holder`` describe the rejected
    request; ``conflicts`` lists the blocking ``(pattern, holder)`` pairs.
    """

    def __init__(
        self,
        path_pattern: str,
        holder: str,
        conflicts: tuple[tuple[str, str], ...],
    ) -> None:
        self.path_pattern = path_pattern
        self.holder = holder
        self.conflicts = conflicts
        detail = ", ".join(f"{pattern!r} held by {other!r}" for pattern, other in conflicts)
        super().__init__(
            f"lease pattern {path_pattern!r} for holder {holder!r} "
            f"overlaps active lease(s): {detail}"
        )


@dataclass(frozen=True)
class Lease:
    """One row of the ``leases`` table."""

    lease_id: str
    path_pattern: str
    holder: str
    run_id: str
    task_id: str | None
    acquired_at: str
    expires_at: str


def _fold_segments(pattern: str) -> list[str]:
    """Split a pattern into NFKC+casefold-folded segments."""
    return [fold_folder_name(segment) for segment in pattern.split("/")]


def patterns_overlap(a: str, b: str) -> bool:
    """Conservative segment-aware glob overlap between two lease patterns.

    ``*`` matches within one path segment, ``**`` matches across
    directories (zero or more whole segments). Both patterns are folded
    with NFKC+casefold before comparison (mirroring blocked-folder
    folding), so on case-insensitive filesystems two patterns that alias
    the same tree always overlap. The check is conservative: it may
    report overlap for patterns that are disjoint on a case-sensitive
    filesystem, never the reverse. Well-formed inputs come from
    ``paths.validate_rel_pattern``; degenerate inputs still return a
    total answer. The implementation is an exact product-automaton
    intersection over segments (and over characters within a segment).
    """
    seg_a = _fold_segments(a)
    seg_b = _fold_segments(b)
    len_a, len_b = len(seg_a), len(seg_b)

    def closure(states: set[tuple[int, int]]) -> set[tuple[int, int]]:
        # '**' matches zero segments: epsilon moves past a '**' segment.
        seen = set(states)
        stack = list(states)
        while stack:
            i, j = stack.pop()
            if i < len_a and seg_a[i] == "**" and (i + 1, j) not in seen:
                seen.add((i + 1, j))
                stack.append((i + 1, j))
            if j < len_b and seg_b[j] == "**" and (i, j + 1) not in seen:
                seen.add((i, j + 1))
                stack.append((i, j + 1))
        return seen

    start = closure({(0, 0)})
    if (len_a, len_b) in start:
        return True
    visited = set(start)
    frontier = list(start)
    while frontier:
        i, j = frontier.pop()
        next_states: set[tuple[int, int]] = set()
        if i < len_a and j < len_b:
            head_a, head_b = seg_a[i], seg_b[j]
            if head_a == "**" and head_b == "**":
                pass  # no consuming progress; the closure explores the exits
            elif head_a == "**":
                # a absorbs any segment; b's glob matches some segment.
                next_states.add((i, j + 1))
            elif head_b == "**":
                next_states.add((i + 1, j))
            elif _segment_globs_intersect(head_a, head_b):
                next_states.add((i + 1, j + 1))
        for state in closure(next_states):
            if state == (len_a, len_b):
                return True
            if state not in visited:
                visited.add(state)
                frontier.append(state)
    return False


def _segment_globs_intersect(first: str, second: str) -> bool:
    """True when some string matches both single-segment globs.

    Segment globs support literals, ``?`` (exactly one character) and
    ``*`` (any run within the segment). Exact product-automaton
    intersection over characters; inputs are already folded by the
    caller.
    """
    len_first, len_second = len(first), len(second)

    def closure(states: set[tuple[int, int]]) -> set[tuple[int, int]]:
        # '*' matches empty: epsilon moves past a '*'.
        seen = set(states)
        stack = list(states)
        while stack:
            i, j = stack.pop()
            if i < len_first and first[i] == "*" and (i + 1, j) not in seen:
                seen.add((i + 1, j))
                stack.append((i + 1, j))
            if j < len_second and second[j] == "*" and (i, j + 1) not in seen:
                seen.add((i, j + 1))
                stack.append((i, j + 1))
        return seen

    start = closure({(0, 0)})
    if (len_first, len_second) in start:
        return True
    visited = set(start)
    frontier = list(start)
    while frontier:
        i, j = frontier.pop()
        next_states: set[tuple[int, int]] = set()
        if i < len_first and j < len_second:
            char_first, char_second = first[i], second[j]
            if char_first == "*" and char_second == "*":
                pass  # both absorb the same char: no progress, closure exits
            elif char_first == "*":
                next_states.add((i, j + 1))
            elif char_second == "*":
                next_states.add((i + 1, j))
            elif char_first == "?" or char_second == "?" or char_first == char_second:
                next_states.add((i + 1, j + 1))
        for state in closure(next_states):
            if state == (len_first, len_second):
                return True
            if state not in visited:
                visited.add(state)
                frontier.append(state)
    return False


def _to_utc_iso(moment: datetime | None) -> str:
    """Format ``moment`` (default: now) as a fixed-width UTC timestamp."""
    if moment is None:
        return utcnow_iso()
    if moment.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _row_to_lease(row: sqlite3.Row) -> Lease:
    """Map a leases row (from a db.connect* connection) to a Lease."""
    return Lease(
        lease_id=cast(str, row["lease_id"]),
        path_pattern=cast(str, row["path_pattern"]),
        holder=cast(str, row["holder"]),
        run_id=cast(str, row["run_id"]),
        task_id=cast(str | None, row["task_id"]),
        acquired_at=cast(str, row["acquired_at"]),
        expires_at=cast(str, row["expires_at"]),
    )


def _reap_expired(conn: sqlite3.Connection, now_iso: str) -> int:
    """Delete leases expired at ``now_iso`` inside the caller's transaction."""
    cursor = conn.execute("DELETE FROM leases WHERE expires_at <= ?", (now_iso,))
    return cursor.rowcount


def _find_conflicts(
    conn: sqlite3.Connection,
    path_pattern: str,
    *,
    holder: str,
    run_id: str,
    task_id: str | None,
) -> tuple[tuple[str, str], ...]:
    """Active leases overlapping ``path_pattern`` held by OTHERS (caller reaps first).

    Leases whose (run_id, task_id, holder) exactly match the requester are
    excluded: a task re-acquiring its own patterns — including patterns that
    overlap each other, e.g. ``src/**`` plus ``src/auth/login.py`` — is self
    re-acquisition, not a conflict (WO-V3b review finding 1). Any different
    task_id, holder, or run_id still conflicts, so distinct tasks/holders
    keep exactly-one-winner semantics.
    """
    rows = conn.execute("SELECT path_pattern, holder, run_id, task_id FROM leases").fetchall()
    return tuple(
        (cast(str, row["path_pattern"]), cast(str, row["holder"]))
        for row in rows
        if not (
            cast(str, row["run_id"]) == run_id
            and cast(str | None, row["task_id"]) == task_id
            and cast(str, row["holder"]) == holder
        )
        and patterns_overlap(cast(str, row["path_pattern"]), path_pattern)
    )


def acquire_lease_in_transaction(
    conn: sqlite3.Connection,
    *,
    path_pattern: str,
    holder: str,
    run_id: str,
    task_id: str | None = None,
    ttl_seconds: float = 300.0,
    now: datetime | None = None,
    lease_id: str | None = None,
) -> Lease:
    """Acquire a lease inside the CALLER's already-open write transaction.

    The same reap -> overlap-check -> insert core as
    :func:`acquire_lease`, but WITHOUT opening a transaction of its own:
    the caller must already hold one (e.g. via
    :func:`visceral.db.write_transaction`) — a nested ``BEGIN IMMEDIATE``
    would raise ``sqlite3.OperationalError``. On ``LeaseConflictError``
    nothing is inserted and the caller's transaction rolls back, undoing
    any leases already acquired inside it.

    WO-V3c: :func:`visceral.orchestrator.claim` uses this helper so all
    of a task's pattern leases AND the ``pending -> claimed`` status
    update commit in ONE transaction; a concurrent re-plan (itself one
    write transaction) can then only land entirely before or entirely
    after the claim, never in between.

    ``now`` (default: current time) must be tz-aware; ``ttl_seconds`` may
    be negative to create an already expired lease (used by tests).
    Overlap is checked against leases held by OTHERS only: rows whose
    (run_id, task_id, holder) exactly match this request are excluded.
    """
    moment = now if now is not None else datetime.now(UTC)
    if moment.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    moment_utc = moment.astimezone(UTC)
    acquired_at = moment_utc.isoformat(timespec="microseconds")
    expires_at = (moment_utc + timedelta(seconds=ttl_seconds)).isoformat(timespec="microseconds")
    new_lease_id = lease_id if lease_id is not None else uuid.uuid4().hex
    _reap_expired(conn, acquired_at)
    conflicts = _find_conflicts(conn, path_pattern, holder=holder, run_id=run_id, task_id=task_id)
    if conflicts:
        raise LeaseConflictError(path_pattern, holder, conflicts)
    conn.execute(
        "INSERT INTO leases (lease_id, path_pattern, holder, run_id, task_id,"
        " acquired_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (new_lease_id, path_pattern, holder, run_id, task_id, acquired_at, expires_at),
    )
    return Lease(
        lease_id=new_lease_id,
        path_pattern=path_pattern,
        holder=holder,
        run_id=run_id,
        task_id=task_id,
        acquired_at=acquired_at,
        expires_at=expires_at,
    )


def acquire_lease(
    conn: sqlite3.Connection,
    *,
    path_pattern: str,
    holder: str,
    run_id: str,
    task_id: str | None = None,
    ttl_seconds: float = 300.0,
    now: datetime | None = None,
    lease_id: str | None = None,
) -> Lease:
    """Acquire a lease atomically; raise LeaseConflictError on overlap.

    Expired-lease reaping, overlap checking, and insertion run inside ONE
    write transaction (this function wraps
    :func:`acquire_lease_in_transaction`), so a conflict rolls back the
    reap as well (the whole acquire is all-or-nothing). ``now`` (default:
    current time) must be tz-aware; ``ttl_seconds`` may be negative to
    create an already expired lease (used by tests). ``conn`` must come
    from :func:`visceral.db.connect` / :func:`connect_at`.

    Overlap is checked against leases held by OTHERS only: rows whose
    (run_id, task_id, holder) exactly match this request are excluded, so
    a task re-acquiring its own (possibly self-overlapping) patterns never
    conflicts with itself — different tasks/holders still conflict.
    Callers that already hold a write transaction (e.g. an atomic
    multi-step operation such as WO-V3c's claim) call
    :func:`acquire_lease_in_transaction` directly instead.
    """
    with write_transaction(conn):
        return acquire_lease_in_transaction(
            conn,
            path_pattern=path_pattern,
            holder=holder,
            run_id=run_id,
            task_id=task_id,
            ttl_seconds=ttl_seconds,
            now=now,
            lease_id=lease_id,
        )


def release_lease(conn: sqlite3.Connection, *, lease_id: str) -> bool:
    """Release a lease by id; return True when a row was deleted."""
    with write_transaction(conn):
        cursor = conn.execute("DELETE FROM leases WHERE lease_id = ?", (lease_id,))
        return cursor.rowcount > 0


def reap_expired_leases(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    """Reap expired leases in their own write transaction; return the count."""
    now_iso = _to_utc_iso(now)
    with write_transaction(conn):
        return _reap_expired(conn, now_iso)


def list_active_leases(conn: sqlite3.Connection, *, now: datetime | None = None) -> list[Lease]:
    """Return leases not expired at ``now`` (default: current time), oldest first.

    Filtering only — expired rows remain stored until reaped.
    """
    now_iso = _to_utc_iso(now)
    rows = conn.execute(
        f"SELECT {_LEASE_COLUMNS} FROM leases WHERE expires_at > ? ORDER BY acquired_at, lease_id",
        (now_iso,),
    ).fetchall()
    return [_row_to_lease(row) for row in rows]
