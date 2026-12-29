"""The 4-stage Visceral orchestrator (WO-V1b), tying V0+V1a together.

Zero-daemon deterministic coordination code: every stage is a plain
function over the embedded sqlite3 state store, with INJECTABLE SEAMS
instead of real subagents/LLM calls:

- ``CriticFn``   (from :mod:`visceral.planner`) — plan critique, full_swarm only.
- ``WorkerFn``   — performs one task's work from its Handoff Packet.
- ``VerifierFn`` — checks one completed task's acceptance criteria.

Stage semantics (exact)
------------------------
1. **Recon** (:func:`recon`) — walks the workspace root (blocked folders
   and symlinked dirs pruned, optional validated glob patterns filter),
   records one ``recon_findings`` row per file plus a summary row, and
   ``recon_started``/``recon_completed`` events. Creates the ``runs`` row
   when missing (mode ``pending``, status ``recon``) so findings satisfy
   their FK; re-running recon on the same run REPLACES its findings.
2. **Plan** (:func:`plan`) — ``assess_complexity`` -> ``create_plan``
   (with ``existing_run_ok=True`` so a recon-created run is upgraded in
   place, created_at preserved, prior tasks/critiques/leases/verifications
   replaced, events kept) -> ``finalize_plan`` (fails closed on unresolved
   full_swarm blockers).
3. **Execute** (:func:`claim` / :func:`checkpoint` / :func:`run`) —
   ``claim`` runs ONE ``BEGIN IMMEDIATE`` write transaction (WO-V3c)
   covering the run/task lookup, the ``pending`` check, one lease per
   task pattern via :func:`visceral.leases.acquire_lease_in_transaction`
   (holder = worker id), the conditional ``pending`` -> ``claimed``
   status update, and the ``task_claimed`` event. Because every writer
   takes ``BEGIN IMMEDIATE``, a concurrent re-plan (itself one write
   transaction) can only land entirely before or entirely after a claim —
   never between the lease inserts and the status update, which pre-V3c
   left the task claimed with zero leases. A ``LeaseConflictError``
   rolls the whole transaction back (the rollback is the compensation)
   and surfaces as a clean ``VISCERAL_LEASE_CONFLICT``; concurrent claims
   serialize with exactly one winner. ``checkpoint``
   applies validated status transitions and releases the task's leases at
   terminal statuses. ``run`` walks waves in ``(wave, task_id)`` order over
   :func:`visceral.planner.load_handoff_packets`: claim -> WorkerFn ->
   checkpoint; tasks whose (transitive) dependencies failed/skipped are
   marked ``skipped``; a raising WorkerFn is contained as a ``failed``
   outcome; claim conflicts fail the run fast with the clean domain error.
4. **Verify + Learn** (:func:`verify` / :func:`learn`) — ``verify`` runs
   the VerifierFn on ``completed`` tasks only, records ``verifications``
   rows + ``task_verified`` events, and moves passed tasks to ``verified``
   (failed verifications are recorded; the task stays ``completed``).
   ``learn`` derives per-pattern outcomes (WO-V2b rule: a task is a
   FAILURE when its status is ``failed`` OR its latest verification
   verdict is ``failed``; a success only when ``completed``/``verified``
   with no failed latest verification; other statuses excluded), records
   them via :func:`visceral.learning.record_learning` (failure_rate =
   failures / total, polarity positive iff failure_rate < 0.5, confidence
   = majority share), emits ``learnings_recorded``, and optionally exports
   ``.visceral/learnings.jsonl``.

Vocabularies (documented extensions of the V0/V1a schema)
----------------------------------------------------------
- ``runs.status``: ``recon`` (recon-created) -> ``planning`` -> ``ready``.
- ``runs.mode``: ``pending`` (pre-triage placeholder) or a triage mode.
- ``tasks.status``: ``pending`` -> ``claimed`` -> ``completed``/``failed``;
  ``pending`` -> ``skipped``; ``completed`` -> ``verified``. Terminal
  statuses (``completed``/``failed``/``skipped``/``verified``) release the
  task's leases. Only :func:`claim` may set ``claimed`` (it holds the
  leases); checkpoint/verify transitions are validated against
  ``_ALLOWED_TRANSITIONS``.
- ``events`` kinds added here: ``recon_started``, ``recon_completed``,
  ``task_claimed``, ``task_checkpoint``, ``task_verified``,
  ``execute_completed``, ``learnings_recorded`` (planner kinds unchanged).

Read-only helpers: :func:`status` (never creates the state db on a fresh
root) and :func:`reap_stale_leases` (backs ``visceral unlock-stale``).

All writes run inside :func:`visceral.db.write_transaction`; every ``now``
is injectable (tz-aware). Default seams :func:`noop_worker` /
:func:`noop_verifier` exist for the CLI/MCP so the stages are exercisable
without real subagents; they are explicitly labeled no-ops in their output.
"""

from __future__ import annotations

import fnmatch
import json
import os
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from visceral import db, leases
from visceral.errors import VisceralError
from visceral.learning import export_learnings, record_learning
from visceral.paths import (
    BLOCKED_FOLDER_NAMES,
    VisceralPathError,
    fold_folder_name,
    validate_rel_pattern,
)
from visceral.planner import (
    CriticFn,
    HandoffPacket,
    PlanResult,
    PlanSpec,
    TaskSpec,
    create_plan,
    finalize_plan,
    load_handoff_packets,
    load_plan,
    rerender_plan_document,
    resolve_critique,
)
from visceral.triage import assess_complexity

#: Injectable seams: plain callables, no LLM, no I/O contract.
type WorkerFn = Callable[[HandoffPacket], "WorkerOutcome"]
type VerifierFn = Callable[[HandoffPacket], "VerificationOutcome"]

#: Task status vocabulary and the validated transition graph.
TASK_STATUSES: tuple[str, ...] = (
    "pending",
    "claimed",
    "completed",
    "failed",
    "skipped",
    "verified",
)

#: Statuses that end a task's lease lifetime (leases released on entry).
TERMINAL_TASK_STATUSES: frozenset[str] = frozenset({"completed", "failed", "skipped", "verified"})

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"skipped"}),  # "claimed" only via claim() (holds leases)
    "claimed": frozenset({"completed", "failed"}),
    "completed": frozenset({"verified"}),
    "failed": frozenset(),
    "skipped": frozenset(),
    "verified": frozenset(),
}

_BLOCKED_DIRS_FOLDED: frozenset[str] = frozenset(
    fold_folder_name(name) for name in BLOCKED_FOLDER_NAMES
) | {fold_folder_name(db.STATE_DIR_NAME)}


class WorkerOutcome(BaseModel):
    """What the WorkerFn seam returns for one task."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    status: Literal["completed", "failed"]
    summary: str = ""
    details: dict[str, object] = Field(default_factory=dict)


class VerificationOutcome(BaseModel):
    """What the VerifierFn seam returns for one completed task."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    status: Literal["passed", "failed"]
    evidence: dict[str, object] = Field(default_factory=dict)


class LeaseInfo(BaseModel):
    """Pydantic mirror of :class:`visceral.leases.Lease` for tool outputs."""

    model_config = ConfigDict(frozen=True)

    lease_id: str
    path_pattern: str
    holder: str
    run_id: str
    task_id: str | None
    acquired_at: str
    expires_at: str


class ReconSummary(BaseModel):
    """Outcome of one recon stage run."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    files_scanned: int
    findings_recorded: int
    patterns: list[str]


class ClaimResult(BaseModel):
    """Outcome of a successful claim: holder, leases, and the packet."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    task_id: str
    holder: str
    leases: list[LeaseInfo]
    packet: HandoffPacket


class TaskState(BaseModel):
    """One task as reported by checkpoint/status."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    task_id: str
    title: str
    wave: int
    status: str
    assignee: str | None


class ExecuteSummary(BaseModel):
    """Outcome of one run (stage 3) execution pass."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    waves: int
    executed: list[str]
    failed: list[str]
    skipped: list[str]


class VerifySummary(BaseModel):
    """Outcome of one verify stage pass."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    verified: list[str]
    failed: list[str]
    skipped: list[str]


class LearnSummary(BaseModel):
    """Outcome of one learn stage pass."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    recorded: int
    patterns: list[str]
    export_path: str | None


class RunStatus(BaseModel):
    """One run with its tasks, as reported by status."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    mode: str
    status: str
    tasks: list[TaskState]


class StatusReport(BaseModel):
    """Read-only summary of runs/tasks/leases/verifications."""

    model_config = ConfigDict(frozen=True)

    root: str
    runs: list[RunStatus]
    leases: list[LeaseInfo]
    verifications: int


# --- default seams --------------------------------------------------------------


def noop_worker(packet: HandoffPacket) -> WorkerOutcome:
    """Default WorkerFn seam: records completion without any side effects."""
    return WorkerOutcome(
        task_id=packet.task_id,
        status="completed",
        summary=(
            "no-op worker: recorded completed without side effects; "
            "plug a real WorkerFn via the Python API"
        ),
    )


def noop_verifier(packet: HandoffPacket) -> VerificationOutcome:
    """Default VerifierFn seam: passes without running any checks."""
    return VerificationOutcome(
        task_id=packet.task_id,
        status="passed",
        evidence={
            "verifier": "noop",
            "note": (
                "no-op verifier: passed without running checks; "
                "plug a real VerifierFn via the Python API"
            ),
        },
    )


# --- helpers ----------------------------------------------------------------------


def _now_iso(now: datetime | None) -> str:
    """Format the injectable ``now`` (default: current UTC) as fixed-width ISO."""
    if now is None:
        return db.utcnow_iso()
    if now.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    return now.astimezone(UTC).isoformat(timespec="microseconds")


def _insert_event(
    conn: sqlite3.Connection, run_id: str, ts: str, kind: str, payload: dict[str, object]
) -> None:
    """Append one run lifecycle event (caller's transaction)."""
    conn.execute(
        "INSERT INTO events (run_id, ts, kind, payload_json) VALUES (?, ?, ?, ?)",
        (run_id, ts, kind, json.dumps(payload, sort_keys=True)),
    )


def _lease_info(lease: leases.Lease) -> LeaseInfo:
    """Convert a leases.Lease dataclass to its pydantic output mirror."""
    return LeaseInfo(
        lease_id=lease.lease_id,
        path_pattern=lease.path_pattern,
        holder=lease.holder,
        run_id=lease.run_id,
        task_id=lease.task_id,
        acquired_at=lease.acquired_at,
        expires_at=lease.expires_at,
    )


def _require_run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    """Load a runs row or raise a clean VISCERAL_TASK_UNKNOWN."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT run_id, mode, status FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if row is None:
        raise VisceralError.task_unknown(
            f"unknown run_id {run_id!r}; create it with visceral recon/plan first"
        )
    return row


def _load_task_row(conn: sqlite3.Connection, run_id: str, task_id: str) -> sqlite3.Row:
    """Load a tasks row or raise a clean VISCERAL_TASK_UNKNOWN."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT task_id, title, wave, status, assignee, meta_json FROM tasks"
        " WHERE run_id = ? AND task_id = ?",
        (run_id, task_id),
    ).fetchone()
    if row is None:
        raise VisceralError.task_unknown(f"unknown task {task_id!r} in run {run_id!r}")
    return row


def _task_state(row: sqlite3.Row, run_id: str) -> TaskState:
    """Map a tasks row to its TaskState output model."""
    return TaskState(
        run_id=run_id,
        task_id=cast(str, row["task_id"]),
        title=cast(str, row["title"]),
        wave=cast(int, row["wave"]),
        status=cast(str, row["status"]),
        assignee=cast(str | None, row["assignee"]),
    )


def _apply_transition(
    conn: sqlite3.Connection, run_id: str, task_id: str, new_status: str, now_iso: str
) -> str:
    """Validate + apply a task status transition (caller's transaction).

    Returns the previous status. Releases the task's leases when the new
    status is terminal. Raises VISCERAL_TASK_UNKNOWN / VISCERAL_TASK_STATE.
    """
    if new_status not in TASK_STATUSES:
        raise VisceralError.task_state(
            f"unknown task status {new_status!r}; valid: {', '.join(TASK_STATUSES)}"
        )
    row = conn.execute(
        "SELECT status FROM tasks WHERE run_id = ? AND task_id = ?", (run_id, task_id)
    ).fetchone()
    if row is None:
        raise VisceralError.task_unknown(f"unknown task {task_id!r} in run {run_id!r}")
    current = cast(str, row["status"])
    if new_status not in _ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise VisceralError.task_state(
            f"invalid task status transition {current!r} -> {new_status!r} "
            f"for task {task_id!r} of run {run_id!r}"
        )
    conn.execute(
        "UPDATE tasks SET status = ?, updated_at = ? WHERE run_id = ? AND task_id = ?",
        (new_status, now_iso, run_id, task_id),
    )
    if new_status in TERMINAL_TASK_STATUSES:
        conn.execute("DELETE FROM leases WHERE run_id = ? AND task_id = ?", (run_id, task_id))
    return current


def _segment_match(pattern_segment: str, path_segment: str) -> bool:
    """Single-segment glob match (`*`/`?` within the segment, case-sensitive)."""
    return fnmatch.fnmatchcase(path_segment, pattern_segment)


def _match_pattern(pattern: str, relpath: str) -> bool:
    """Match a repo-relative POSIX path against a validated lease glob.

    ``**`` matches zero or more whole segments; other segments match within
    one segment (case-sensitive POSIX semantics, mirroring
    :func:`visceral.paths.validate_rel_pattern`).
    """
    pattern_segments = pattern.split("/")
    path_segments = relpath.split("/")

    def match(pattern_index: int, path_index: int) -> bool:
        if pattern_index == len(pattern_segments):
            return path_index == len(path_segments)
        segment = pattern_segments[pattern_index]
        if segment == "**":
            return any(
                match(pattern_index + 1, next_path)
                for next_path in range(path_index, len(path_segments) + 1)
            )
        if path_index >= len(path_segments):
            return False
        if not _segment_match(segment, path_segments[path_index]):
            return False
        return match(pattern_index + 1, path_index + 1)

    return match(0, 0)


def _walk_files(root: Path, patterns: list[str]) -> list[tuple[str, int | None]]:
    """Walk ``root`` for recon: blocked folders and symlinks pruned, sorted.

    Returns ``(repo-relative POSIX path, size_bytes or None)`` pairs,
    filtered by ``patterns`` when given (already validated by the caller).
    """
    collected: list[tuple[str, int | None]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if fold_folder_name(name) not in _BLOCKED_DIRS_FOLDED
            and not (Path(dirpath) / name).is_symlink()
        )
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            if full.is_symlink():
                continue
            rel = full.relative_to(root).as_posix()
            if patterns and not any(_match_pattern(pattern, rel) for pattern in patterns):
                continue
            try:
                size: int | None = full.stat().st_size
            except OSError:
                size = None
            collected.append((rel, size))
    collected.sort(key=lambda item: item[0])
    return collected


def _transitive_dependencies(packet: HandoffPacket, by_id: dict[str, HandoffPacket]) -> set[str]:
    """The transitive depends_on closure of one packet."""
    seen: set[str] = set()
    stack = list(packet.depends_on)
    while stack:
        dependency = stack.pop()
        if dependency in seen:
            continue
        seen.add(dependency)
        if dependency in by_id:
            stack.extend(by_id[dependency].depends_on)
    return seen


def _latest_verification_statuses(conn: sqlite3.Connection, run_id: str) -> dict[str, str]:
    """Latest verification verdict per task_id of a run (WO-V2b).

    ``created_at`` is fixed-width UTC ISO so TEXT ordering is chronological;
    ``rowid`` breaks same-timestamp ties by insertion order (the later row
    wins, matching re-verification semantics). Rows with NULL task_id are
    skipped.
    """
    latest: dict[str, str] = {}
    for row in conn.execute(
        "SELECT task_id, status FROM verifications WHERE run_id = ? ORDER BY created_at, rowid",
        (run_id,),
    ).fetchall():
        task_id = row["task_id"]
        if task_id is not None:
            latest[cast(str, task_id)] = cast(str, row["status"])
    return latest


# --- stage 1: recon ---------------------------------------------------------------


def recon(
    root: Path,
    *,
    run_id: str,
    patterns: list[str] | None = None,
    now: datetime | None = None,
) -> ReconSummary:
    """Stage 1: scan the workspace, record recon_findings rows + events.

    Creates the runs row when missing (mode ``pending``, status ``recon``);
    re-running on the same run replaces its findings. Patterns are validated
    root-aware via :func:`visceral.paths.validate_rel_pattern` (violations
    raise ``VISCERAL_PLAN_INVALID`` with the path error code quoted).
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    validated = list(patterns) if patterns else []
    for pattern in validated:
        try:
            validate_rel_pattern(pattern, resolved_root)
        except VisceralPathError as exc:
            raise VisceralError.plan_invalid(
                f"recon pattern {pattern!r} rejected [{exc.code}]: {exc.message}"
            ) from exc
    conn = db.connect(resolved_root)
    try:
        with db.write_transaction(conn):
            existing = conn.execute(
                "SELECT run_id FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO runs (run_id, repo_root, mode, status, created_at,"
                    " updated_at, meta_json) VALUES (?, ?, 'pending', 'recon', ?, ?, '{}')",
                    (run_id, str(resolved_root), now_iso, now_iso),
                )
            _insert_event(conn, run_id, now_iso, "recon_started", {"patterns": validated})
        files = _walk_files(resolved_root, validated)
        with db.write_transaction(conn):
            conn.execute("DELETE FROM recon_findings WHERE run_id = ?", (run_id,))
            for index, (rel, size) in enumerate(files):
                conn.execute(
                    "INSERT INTO recon_findings (finding_id, run_id, kind, path, summary,"
                    " detail_json, created_at) VALUES (?, ?, 'file', ?, ?, ?, ?)",
                    (
                        f"{run_id}-recon-{index:05d}",
                        run_id,
                        rel,
                        f"recon: discovered {rel}",
                        json.dumps({"size_bytes": size}, sort_keys=True),
                        now_iso,
                    ),
                )
            conn.execute(
                "INSERT INTO recon_findings (finding_id, run_id, kind, path, summary,"
                " detail_json, created_at) VALUES (?, ?, 'summary', NULL, ?, ?, ?)",
                (
                    f"{run_id}-recon-summary",
                    run_id,
                    f"recon scanned {len(files)} files",
                    json.dumps({"files": len(files), "patterns": validated}, sort_keys=True),
                    now_iso,
                ),
            )
            _insert_event(
                conn,
                run_id,
                now_iso,
                "recon_completed",
                {"files": len(files), "findings": len(files)},
            )
        return ReconSummary(
            run_id=run_id,
            files_scanned=len(files),
            findings_recorded=len(files),
            patterns=validated,
        )
    finally:
        conn.close()


# --- stage 2: plan ------------------------------------------------------------------


def plan(
    root: Path,
    *,
    run_id: str,
    tasks: list[TaskSpec],
    estimated_files: int,
    cross_module: int,
    ambiguity_level: int,
    risk_level: int,
    critic: CriticFn | None = None,
    now: datetime | None = None,
    meta_extra: dict[str, object] | None = None,
) -> PlanResult:
    """Stage 2: triage -> create_plan -> finalize_plan (fails closed).

    Wraps the V1a planner: ``assess_complexity`` maps the four inputs to a
    mode, ``create_plan`` (with ``existing_run_ok=True`` so a recon-created
    run is upgraded in place; a re-plan also clears the run's prior leases
    and verifications so no stale lease blocks a fresh claim and no stale
    verdict leaks into ``learn``) persists runs/tasks/critiques/events, and
    ``finalize_plan`` refuses unresolved full_swarm blockers with
    ``VISCERAL_UNRESOLVED_BLOCKERS`` (exit 3).

    R4-M2: ``meta_extra`` merges additional keys (e.g. crucible handoff
    provenance) into ``runs.meta_json``.
    """
    triage = assess_complexity(
        estimated_files=estimated_files,
        cross_module=cross_module,
        ambiguity_level=ambiguity_level,
        risk_level=risk_level,
    )
    spec = PlanSpec(run_id=run_id, triage=triage, tasks=tasks)
    resolved_root = root.expanduser().resolve()
    create_plan(
        resolved_root,
        spec,
        critic=critic,
        now=now,
        existing_run_ok=True,
        meta_extra=meta_extra,
    )
    conn = db.connect(resolved_root)
    try:
        return finalize_plan(conn, run_id=run_id, now=now)
    finally:
        conn.close()


def resolve_critiques(
    root: Path,
    *,
    run_id: str,
    critique_ids: list[str],
    note: str = "",
    finalize: bool = True,
    now: datetime | None = None,
) -> PlanResult:
    """Resolve one or more plan critiques, re-render the plan doc, finalize.

    Validates that ``run_id`` exists and that every ``critique_id``
    belongs to that run (unknown or cross-run ids raise
    ``VISCERAL_PLAN_INVALID``). Each critique is resolved via
    :func:`visceral.planner.resolve_critique` (with the audit ``note``),
    the plan document at ``.visceral/plans/<run_id>.md`` is re-rendered
    from the updated database state, and — when ``finalize`` is true —
    :func:`visceral.planner.finalize_plan` runs (failing closed with
    ``VISCERAL_UNRESOLVED_BLOCKERS`` if any blocker remains unresolved).
    Returns the loaded plan.
    """
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        row = conn.execute("SELECT run_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise VisceralError.plan_invalid(f"unknown run_id {run_id!r}")
        for critique_id in critique_ids:
            owned = conn.execute(
                "SELECT run_id FROM plan_critiques WHERE critique_id = ?", (critique_id,)
            ).fetchone()
            if owned is None:
                raise VisceralError.plan_invalid(
                    f"unknown critique_id {critique_id!r} for run {run_id!r}"
                )
            if cast(str, owned["run_id"]) != run_id:
                raise VisceralError.plan_invalid(
                    f"critique_id {critique_id!r} belongs to run "
                    f"{cast(str, owned['run_id'])!r}, not {run_id!r}"
                )
        for critique_id in critique_ids:
            resolve_critique(conn, critique_id=critique_id, note=note, now=now)
        rerender_plan_document(resolved_root, conn, run_id=run_id)
        if finalize:
            return finalize_plan(conn, run_id=run_id, now=now)
        return load_plan(conn, run_id=run_id)
    finally:
        conn.close()


# --- stage 3: claim / checkpoint / run ------------------------------------------------


def claim(
    root: Path,
    *,
    run_id: str,
    task_id: str,
    holder: str,
    ttl_seconds: float = 300.0,
    now: datetime | None = None,
) -> ClaimResult:
    """Stage 3 claim: lease the task's patterns and mark it claimed — atomically.

    WO-V3c (review finding 5): the ENTIRE claim — run/task lookup, the
    ``pending`` check, pattern validation, one lease per task pattern via
    :func:`visceral.leases.acquire_lease_in_transaction`, the conditional
    ``pending`` -> ``claimed`` update (rowcount-checked), and the
    ``task_claimed`` event — runs inside ONE
    :func:`visceral.db.write_transaction` (``BEGIN IMMEDIATE``). Every
    writer takes ``BEGIN IMMEDIATE``, so SQLite serializes writers: a
    concurrent re-plan (itself a single write transaction that deletes
    the run's tasks/leases/verifications and re-inserts ``pending``
    tasks) can only land entirely before or entirely after the claim.
    Before WO-V3c the leases and the status update committed in separate
    transactions, and a re-plan landing in between deleted the
    just-acquired leases while the status update still matched the
    re-inserted pending row — the task ended up claimed with zero leases.

    A ``LeaseConflictError`` (overlapping active lease held by a
    different task/holder) propagates out of the transaction — the
    rollback releases every lease already acquired for this claim, so no
    manual compensation is needed — and becomes a clean
    ``VISCERAL_LEASE_CONFLICT`` (exit 4). Leases held by the same
    (run_id, task_id, holder) never conflict, so a task whose patterns
    overlap each other claims cleanly (WO-V3b finding 1). A task that is
    not ``pending`` raises ``VISCERAL_TASK_STATE`` before any lease is
    written; concurrent claims serialize at ``BEGIN IMMEDIATE`` with
    exactly one winner.
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        with db.write_transaction(conn):
            _require_run(conn, run_id)
            row = _load_task_row(conn, run_id, task_id)
            current = cast(str, row["status"])
            if current != "pending":
                raise VisceralError.task_state(
                    f"task {task_id!r} of run {run_id!r} is {current!r}, not 'pending'; "
                    "claim requires a pending task"
                )
            packet = HandoffPacket.model_validate_json(cast(str, row["meta_json"]))
            for pattern in packet.patterns:
                try:
                    validate_rel_pattern(pattern, resolved_root)
                except VisceralPathError as exc:
                    raise VisceralError.plan_invalid(
                        f"task {task_id!r}: pattern {pattern!r} rejected "
                        f"[{exc.code}]: {exc.message}"
                    ) from exc
            acquired = [
                leases.acquire_lease_in_transaction(
                    conn,
                    path_pattern=pattern,
                    holder=holder,
                    run_id=run_id,
                    task_id=task_id,
                    ttl_seconds=ttl_seconds,
                    now=now,
                )
                for pattern in packet.patterns
            ]
            cursor = conn.execute(
                "UPDATE tasks SET status = 'claimed', assignee = ?, updated_at = ?"
                " WHERE run_id = ? AND task_id = ? AND status = 'pending'",
                (holder, now_iso, run_id, task_id),
            )
            if cursor.rowcount != 1:
                # Defense in depth: unreachable while this transaction
                # holds the write lock (the row was read as 'pending'
                # above, inside the same transaction); the rollback would
                # release the just-acquired leases.
                raise VisceralError.task_state(
                    f"task {task_id!r} of run {run_id!r} was claimed concurrently by another holder"
                )
            _insert_event(
                conn,
                run_id,
                now_iso,
                "task_claimed",
                {
                    "task_id": task_id,
                    "holder": holder,
                    "lease_ids": [lease.lease_id for lease in acquired],
                },
            )
        return ClaimResult(
            run_id=run_id,
            task_id=task_id,
            holder=holder,
            leases=[_lease_info(lease) for lease in acquired],
            packet=packet,
        )
    except leases.LeaseConflictError as exc:
        # The write transaction already rolled back — every lease acquired
        # for this claim is gone (the rollback is the compensation).
        raise VisceralError.lease_conflict(
            f"claim refused for task {task_id!r} of run {run_id!r}: {exc}"
        ) from exc
    finally:
        conn.close()


def checkpoint(
    root: Path,
    *,
    run_id: str,
    task_id: str,
    status: str,
    summary: str = "",
    now: datetime | None = None,
) -> TaskState:
    """Stage 3 checkpoint: validated status transition + event + lease release.

    Transitions are validated against the documented graph (only
    :func:`claim` may set ``claimed``); terminal statuses release the
    task's leases. Records a ``task_checkpoint`` event.
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        _require_run(conn, run_id)
        with db.write_transaction(conn):
            previous = _apply_transition(conn, run_id, task_id, status, now_iso)
            _insert_event(
                conn,
                run_id,
                now_iso,
                "task_checkpoint",
                {"task_id": task_id, "from": previous, "to": status, "summary": summary},
            )
        row = _load_task_row(conn, run_id, task_id)
        return _task_state(row, run_id)
    finally:
        conn.close()


def run(
    root: Path,
    *,
    run_id: str,
    worker: WorkerFn,
    holder_prefix: str = "worker",
    now: datetime | None = None,
) -> ExecuteSummary:
    """Stage 3 driver: wave-by-wave claim -> WorkerFn -> checkpoint.

    Requires a ``ready`` (finalized) run. Tasks already past ``pending``
    are skipped (idempotent re-run); tasks with a failed/skipped transitive
    dependency are marked ``skipped``; a raising WorkerFn is contained as a
    ``failed`` outcome; claim conflicts fail fast with the clean domain
    error. Records an ``execute_completed`` event.
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        run_row = _require_run(conn, run_id)
        run_status = cast(str, run_row["status"])
        if run_status != "ready":
            raise VisceralError.task_state(
                f"run {run_id!r} is {run_status!r}, not 'ready'; finalize the plan first"
            )
        packets = load_handoff_packets(conn, run_id=run_id)
        statuses = {
            cast(str, row["task_id"]): cast(str, row["status"])
            for row in conn.execute(
                "SELECT task_id, status FROM tasks WHERE run_id = ?", (run_id,)
            ).fetchall()
        }
    finally:
        conn.close()
    by_id = {packet.task_id: packet for packet in packets}
    executed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []
    waves = sorted({packet.wave for packet in packets})
    for wave in waves:
        for packet in (p for p in packets if p.wave == wave):
            task_id = packet.task_id
            if statuses.get(task_id) != "pending":
                continue
            dependencies = _transitive_dependencies(packet, by_id)
            if any(statuses.get(dep) in ("failed", "skipped") for dep in dependencies):
                checkpoint(
                    root,
                    run_id=run_id,
                    task_id=task_id,
                    status="skipped",
                    summary="dependency failed or skipped",
                    now=now,
                )
                statuses[task_id] = "skipped"
                skipped.append(task_id)
                continue
            holder = f"{holder_prefix}-{task_id}"
            claim(root, run_id=run_id, task_id=task_id, holder=holder, now=now)
            statuses[task_id] = "claimed"
            try:
                outcome = worker(packet)
            except Exception as exc:  # contained: one bad task must not lose the run
                outcome = WorkerOutcome(
                    task_id=task_id,
                    status="failed",
                    summary=f"worker error: {type(exc).__name__}: {exc}",
                )
            checkpoint(
                root,
                run_id=run_id,
                task_id=task_id,
                status=outcome.status,
                summary=outcome.summary,
                now=now,
            )
            statuses[task_id] = outcome.status
            if outcome.status == "completed":
                executed.append(task_id)
            else:
                failed.append(task_id)
    conn = db.connect(resolved_root)
    try:
        with db.write_transaction(conn):
            _insert_event(
                conn,
                run_id,
                now_iso,
                "execute_completed",
                {"executed": executed, "failed": failed, "skipped": skipped},
            )
    finally:
        conn.close()
    return ExecuteSummary(
        run_id=run_id,
        waves=len(waves),
        executed=executed,
        failed=failed,
        skipped=skipped,
    )


# --- stage 4: verify / learn -----------------------------------------------------------


def verify(
    root: Path,
    *,
    run_id: str,
    verifier: VerifierFn,
    verifier_id: str = "visceral-verifier",
    now: datetime | None = None,
) -> VerifySummary:
    """Stage 4 verify: run the VerifierFn on completed tasks, record outcomes.

    Only ``completed`` tasks are verifiable (others are reported skipped).
    Each outcome records a ``verifications`` row + ``task_verified`` event;
    passed tasks transition to ``verified``, failed verifications are
    recorded while the task stays ``completed``. A raising VerifierFn is
    contained as a ``failed`` outcome.
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        _require_run(conn, run_id)
        packets = load_handoff_packets(conn, run_id=run_id)
        statuses = {
            cast(str, row["task_id"]): cast(str, row["status"])
            for row in conn.execute(
                "SELECT task_id, status FROM tasks WHERE run_id = ?", (run_id,)
            ).fetchall()
        }
    finally:
        conn.close()
    verified: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []
    for packet in packets:
        if statuses.get(packet.task_id) != "completed":
            skipped.append(packet.task_id)
            continue
        try:
            outcome = verifier(packet)
        except Exception as exc:  # contained: recorded as a failed verification
            outcome = VerificationOutcome(
                task_id=packet.task_id,
                status="failed",
                evidence={"error": f"{type(exc).__name__}: {exc}"},
            )
        conn = db.connect(resolved_root)
        try:
            with db.write_transaction(conn):
                conn.execute(
                    "INSERT INTO verifications (verification_id, run_id, task_id,"
                    " verifier, status, evidence_json, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        uuid.uuid4().hex,
                        run_id,
                        packet.task_id,
                        verifier_id,
                        outcome.status,
                        json.dumps(outcome.evidence, sort_keys=True),
                        now_iso,
                    ),
                )
                _insert_event(
                    conn,
                    run_id,
                    now_iso,
                    "task_verified",
                    {
                        "task_id": packet.task_id,
                        "status": outcome.status,
                        "verifier": verifier_id,
                    },
                )
                if outcome.status == "passed":
                    _apply_transition(conn, run_id, packet.task_id, "verified", now_iso)
        finally:
            conn.close()
        if outcome.status == "passed":
            verified.append(packet.task_id)
        else:
            failed.append(packet.task_id)
    return VerifySummary(run_id=run_id, verified=verified, failed=failed, skipped=skipped)


def learn(
    root: Path,
    *,
    run_id: str,
    export: bool = False,
    now: datetime | None = None,
) -> LearnSummary:
    """Stage 4 learn: derive per-pattern learnings from task outcomes.

    Outcome rule (WO-V2b): a task counts as a FAILURE when its status is
    ``failed`` OR its latest verification verdict (``verifications`` table)
    is ``failed``; it counts as a success only when ``completed``/``verified``
    with no failed latest verification (other statuses excluded). The task
    status itself is unchanged — a failed verification leaves the task
    ``completed`` (the work was done; the verdict lives in
    ``verifications``). Per pattern, ``failure_rate`` = failures / total,
    polarity is ``positive`` iff failure_rate < 0.5, confidence is the
    majority share. Records via
    :func:`visceral.learning.record_learning`, emits ``learnings_recorded``,
    and optionally exports ``.visceral/learnings.jsonl``.
    """
    now_iso = _now_iso(now)
    resolved_root = root.expanduser().resolve()
    conn = db.connect(resolved_root)
    try:
        _require_run(conn, run_id)
        packets = load_handoff_packets(conn, run_id=run_id)
        statuses = {
            cast(str, row["task_id"]): cast(str, row["status"])
            for row in conn.execute(
                "SELECT task_id, status FROM tasks WHERE run_id = ?", (run_id,)
            ).fetchall()
        }
        latest_verdicts = _latest_verification_statuses(conn, run_id)
        outcomes: dict[str, tuple[int, int]] = {}  # pattern -> (successes, failures)
        for packet in packets:
            task_status = statuses.get(packet.task_id)
            if task_status == "failed":
                success = False
            elif task_status in ("completed", "verified"):
                success = latest_verdicts.get(packet.task_id) != "failed"
            else:
                continue
            for pattern in packet.patterns:
                successes, failures = outcomes.get(pattern, (0, 0))
                outcomes[pattern] = (
                    successes + (1 if success else 0),
                    failures + (0 if success else 1),
                )
        recorded = 0
        for pattern in sorted(outcomes):
            successes, failures = outcomes[pattern]
            total = successes + failures
            failure_rate = round(failures / total, 3)
            polarity = "positive" if failure_rate < 0.5 else "negative"
            confidence = round(max(successes, failures) / total, 3)
            record_learning(
                conn,
                pattern=pattern,
                polarity=polarity,
                confidence=confidence,
                failure_rate=failure_rate,
                note=f"run {run_id}: {successes} succeeded, {failures} failed",
                now=now,
            )
            recorded += 1
        with db.write_transaction(conn):
            _insert_event(
                conn,
                run_id,
                now_iso,
                "learnings_recorded",
                {"count": recorded, "patterns": sorted(outcomes)},
            )
        export_path: str | None = None
        if export:
            export_path = str(export_learnings(conn, resolved_root, now=now))
    finally:
        conn.close()
    return LearnSummary(
        run_id=run_id,
        recorded=recorded,
        patterns=sorted(outcomes),
        export_path=export_path,
    )


# --- read-only helpers -------------------------------------------------------------


def status(
    root: Path,
    *,
    run_id: str | None = None,
    now: datetime | None = None,
) -> StatusReport:
    """Read-only summary of runs/tasks/leases/verifications.

    Never creates the state database: a root without ``.visceral/state.db``
    yields an empty report. With ``run_id``, only that run (and its
    verifications) is reported; an unknown run_id yields empty runs.
    """
    resolved_root = root.expanduser().resolve()
    if not db.state_db_path(resolved_root).exists():
        return StatusReport(root=str(resolved_root), runs=[], leases=[], verifications=0)
    conn = db.connect(resolved_root)
    try:
        if run_id is not None:
            run_rows = conn.execute(
                "SELECT run_id, mode, status FROM runs WHERE run_id = ?", (run_id,)
            ).fetchall()
            verification_count = conn.execute(
                "SELECT COUNT(*) AS n FROM verifications WHERE run_id = ?", (run_id,)
            ).fetchone()["n"]
        else:
            run_rows = conn.execute(
                "SELECT run_id, mode, status FROM runs ORDER BY created_at, run_id"
            ).fetchall()
            verification_count = conn.execute("SELECT COUNT(*) AS n FROM verifications").fetchone()[
                "n"
            ]
        runs: list[RunStatus] = []
        for row in run_rows:
            rid = cast(str, row["run_id"])
            task_rows = conn.execute(
                "SELECT task_id, title, wave, status, assignee FROM tasks"
                " WHERE run_id = ? ORDER BY wave, task_id",
                (rid,),
            ).fetchall()
            runs.append(
                RunStatus(
                    run_id=rid,
                    mode=cast(str, row["mode"]),
                    status=cast(str, row["status"]),
                    tasks=[_task_state(task_row, rid) for task_row in task_rows],
                )
            )
        active = leases.list_active_leases(conn, now=now)
        return StatusReport(
            root=str(resolved_root),
            runs=runs,
            leases=[_lease_info(lease) for lease in active],
            verifications=int(verification_count),
        )
    finally:
        conn.close()


def reap_stale_leases(root: Path, *, now: datetime | None = None) -> int:
    """Reap expired leases (backs ``visceral unlock-stale``); return the count.

    Never creates the state database: a root without ``.visceral/state.db``
    yields 0.
    """
    resolved_root = root.expanduser().resolve()
    if not db.state_db_path(resolved_root).exists():
        return 0
    conn = db.connect(resolved_root)
    try:
        return leases.reap_expired_leases(conn, now=now)
    finally:
        conn.close()
