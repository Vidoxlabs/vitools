"""Wave planning for Visceral swarms (WO-V1a).

Turns a validated task graph plus a :mod:`visceral.triage` result into a
deterministic wave plan, persists it (runs/tasks/plan_critiques/events
rows), writes the markdown plan document, and enforces the full-swarm
Red-Team blocker gate at finalize time.

Determinism contract
--------------------
Same input -> same waves, same plan-document bytes, same handoff packets:

- Task graph validation and wave assignment are pure functions
  (:func:`assign_waves`).
- Kahn's topological sort always draws the ready set in ascending
  ``task_id`` order, giving one deterministic topological order.
- Intra-wave overlap auto-deferral (below) is a greedy pass over that
  order, so it is reproducible run to run.
- The plan document embeds no wall-clock timestamps (timestamps live in
  the database), so identical inputs produce identical bytes; tests
  create the same plan in two roots and compare bytes.

Wave assignment and the deferral rule (exact)
---------------------------------------------
1. Every pattern is validated through
   :func:`visceral.paths.validate_rel_pattern` (syntax in
   :func:`assign_waves`; additionally root-aware — symlink escapes and
   resolved blocked folders — in :func:`create_plan`). Violations raise
   ``VISCERAL_PLAN_INVALID`` (the original ``VisceralPathError`` code is
   quoted in the message and chained).
2. Kahn topological sort over ``depends_on``; the ready set is a min-heap
   keyed by ``task_id``. A dependency cycle raises
   ``VISCERAL_PLAN_INVALID`` naming one concrete cycle (DFS over the
   unprocessed subgraph, edges followed in ascending ``task_id`` order) —
   never a hang or traceback.
3. Tasks are assigned final waves in that topological order. Each task
   gets the smallest wave W such that (a) W is strictly greater than the
   final wave of every dependency (W = 0 with no dependencies), and
   (b) no task already assigned to W has any pattern pair overlapping
   this task's patterns (:func:`visceral.leases.patterns_overlap`, any
   pair). When (b) fails W increments and is re-checked — this is the
   intra-wave overlap auto-deferral: within a wave, tasks whose file
   patterns overlap never run concurrently; the lexicographically later
   task (stable ordering by ``task_id``, not input order) defers into a
   subsequent wave, and its own dependents follow it.

Full-swarm Red-Team blocker gate (fail closed)
-----------------------------------------------
For ``full_swarm`` plans only, :func:`create_plan` invokes the injectable
``critic`` seam (a plain callable — no LLM calls in this zero-daemon
deterministic code; tests script blocker/non-blocker critiques) and
records each returned :class:`Critique` in ``plan_critiques`` with
``verdict`` = severity (``blocker``/``warning``/``info``) and
``resolved_at`` NULL. :func:`finalize_plan` FAILS CLOSED with
``VISCERAL_UNRESOLVED_BLOCKERS`` (exit 3) while any blocker-severity
critique of the run is unresolved, and succeeds once every blocker is
resolved via :func:`resolve_critique` (resolution recorded as
``resolved_at`` in the table). For non-``full_swarm`` modes the gate is
skipped entirely: the critic is never invoked and finalize never blocks
on critique rows (it keys off ``runs.mode``). A ``full_swarm`` plan
created without a critic simply has no critiques and finalizes clean —
WO-V1b wires the real critic.

Persistence choices (documented for WO-V1b)
-------------------------------------------
- ``runs.meta_json`` carries ``{"triage": <TriageResult dump>,
  "plan_file": ".visceral/plans/<run_id>.md"}``; ``runs.status`` moves
  ``planning`` -> ``ready`` at finalize (WO-V1b extends the vocabulary).
- ``tasks.meta_json`` (schema v2) carries the per-task Worker Handoff
  Packet JSON (:class:`HandoffPacket`); ``tasks.status`` starts as
  ``pending``. WO-V1b reads packets with :func:`load_handoff_packets`.
- ``plan_critiques.detail_json`` carries ``{"detail": <text>}``.
- ``events`` rows record the plan lifecycle: ``plan_created``,
  ``critique_recorded``, ``critique_resolved``, ``plan_finalized``.
- The plan document is written AFTER the database transaction commits
  (the database is the source of truth; the .md is a rendered artifact)
  via :func:`visceral.db.write_file_atomic` (temp file + os.replace).

All DB writes run inside :func:`visceral.db.write_transaction`; all
timestamps come from :func:`visceral.db.utcnow_iso` with an injectable
tz-aware ``now`` where tests need determinism.
"""

from __future__ import annotations

import heapq
import json
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from visceral import db
from visceral.errors import VisceralError
from visceral.leases import patterns_overlap
from visceral.paths import VisceralPathError, validate_rel_pattern
from visceral.triage import TriageResult

#: task_id / run_id must match this path-safe slug (run_id becomes a file name).
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

#: Critique severity vocabulary stored in plan_critiques.verdict.
Verdict = Literal["blocker", "warning", "info"]

#: Injected Red-Team critic seam: pure callable, no LLM, no I/O contract.
type CriticFn = Callable[["CritiqueInput"], list["Critique"]]


class TaskSpec(BaseModel):
    """One planned work item as authored input.

    ``task_id`` slug validity is enforced by the planner functions
    (:func:`assign_waves` / :func:`create_plan`), which raise
    ``VISCERAL_PLAN_INVALID`` — not by this model — so every slug
    failure surfaces as one clean domain error.
    """

    model_config = ConfigDict(frozen=True)

    task_id: str
    title: str = Field(min_length=1)
    patterns: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    acceptance: list[str] = Field(default_factory=list)


class PlanSpec(BaseModel):
    """Full planning input: run id, triage outcome, and the task graph.

    ``run_id`` slug validity is enforced by :func:`create_plan` (it
    becomes a file name), raising ``VISCERAL_PLAN_INVALID``.
    """

    model_config = ConfigDict(frozen=True)

    run_id: str
    triage: TriageResult
    tasks: list[TaskSpec] = Field(min_length=1)


class PlannedTask(BaseModel):
    """A task with its final assigned wave."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    title: str
    patterns: list[str]
    wave: int
    depends_on: list[str]
    acceptance: list[str]


class HandoffPacket(BaseModel):
    """Worker Handoff Packet: everything WO-V1b hands to one worker.

    Persisted as JSON in ``tasks.meta_json`` (schema v2).
    """

    model_config = ConfigDict(frozen=True)

    run_id: str
    task_id: str
    title: str
    patterns: list[str]
    wave: int
    depends_on: list[str]
    acceptance: list[str]
    mode: str


class Critique(BaseModel):
    """One Red-Team critique returned by the injected critic seam."""

    model_config = ConfigDict(frozen=True)

    task_id: str | None = None
    critic: str = Field(min_length=1)
    verdict: Verdict
    detail: str = Field(min_length=1)


class CritiqueInput(BaseModel):
    """What the critic seam sees: the run context and final wave layout."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    mode: str
    score: int
    isolation_mode: str
    tasks: list[PlannedTask]


class CritiqueRecord(BaseModel):
    """A critique row as loaded from plan_critiques."""

    model_config = ConfigDict(frozen=True)

    critique_id: str
    run_id: str
    task_id: str | None
    critic: str
    verdict: Verdict
    detail: str
    created_at: str
    resolved_at: str | None
    resolution_note: str = ""

    @property
    def resolved(self) -> bool:
        """True once resolution has been recorded (resolved_at set)."""
        return self.resolved_at is not None


class PlanResult(BaseModel):
    """The loaded plan: mode, score, waves, tasks, and critiques."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    mode: str
    score: int
    isolation_mode: str
    plan_file: str
    tasks: list[PlannedTask]
    critiques: list[CritiqueRecord]


# --- pure wave assignment ---------------------------------------------------


def _validate_slug(value: str, what: str) -> None:
    """Reject non-slug identifiers with a clean plan error."""
    if not _SLUG_RE.fullmatch(value):
        raise VisceralError.plan_invalid(
            f"{what} {value!r} is not a path-safe slug (expected ^[A-Za-z0-9][A-Za-z0-9._-]*$)"
        )


def _validate_tasks(tasks: list[TaskSpec]) -> dict[str, TaskSpec]:
    """Validate ids and dependency references; return specs keyed by id."""
    specs: dict[str, TaskSpec] = {}
    for task in tasks:
        _validate_slug(task.task_id, "task_id")
        if task.task_id in specs:
            raise VisceralError.plan_invalid(f"duplicate task_id {task.task_id!r}")
        specs[task.task_id] = task
    for task in tasks:
        seen: set[str] = set()
        for dependency in task.depends_on:
            if dependency == task.task_id:
                raise VisceralError.plan_invalid(f"task {task.task_id!r} depends on itself")
            if dependency in seen:
                raise VisceralError.plan_invalid(
                    f"task {task.task_id!r} lists dependency {dependency!r} twice"
                )
            seen.add(dependency)
            if dependency not in specs:
                raise VisceralError.plan_invalid(
                    f"task {task.task_id!r} depends on unknown task {dependency!r}"
                )
    return specs


def _validate_pattern_syntax(specs: dict[str, TaskSpec]) -> None:
    """Run the V0 pattern validator (syntax only) over every pattern."""
    for task in specs.values():
        for pattern in task.patterns:
            try:
                validate_rel_pattern(pattern)
            except VisceralPathError as exc:
                raise VisceralError.plan_invalid(
                    f"task {task.task_id!r}: pattern {pattern!r} rejected "
                    f"[{exc.code}]: {exc.message}"
                ) from exc


def _topological_order(specs: dict[str, TaskSpec]) -> list[str]:
    """Kahn topological sort; ready set always drawn in ascending task_id.

    Raises VISCERAL_PLAN_INVALID naming one concrete cycle when the graph
    is cyclic.
    """
    in_degree = {task_id: len(spec.depends_on) for task_id, spec in specs.items()}
    dependents: dict[str, list[str]] = {task_id: [] for task_id in specs}
    for task_id, spec in specs.items():
        for dependency in spec.depends_on:
            dependents[dependency].append(task_id)
    ready = [task_id for task_id, degree in in_degree.items() if degree == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        task_id = heapq.heappop(ready)
        order.append(task_id)
        for dependent in sorted(dependents[task_id]):
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                heapq.heappush(ready, dependent)
    if len(order) == len(specs):
        return order
    remaining = set(specs) - set(order)
    cycle = _find_cycle(remaining, specs)
    raise VisceralError.plan_invalid(f"dependency cycle detected: {' -> '.join(cycle)}")


def _find_cycle(remaining: set[str], specs: dict[str, TaskSpec]) -> list[str]:
    """One concrete cycle inside the unprocessed subgraph (DFS, sorted edges)."""
    visiting: list[str] = []
    visited: set[str] = set()

    def visit(node: str) -> list[str] | None:
        if node in visiting:
            return [*visiting[visiting.index(node) :], node]
        if node in visited:
            return None
        visiting.append(node)
        for dependency in sorted(specs[node].depends_on):
            if dependency in remaining:
                found = visit(dependency)
                if found is not None:
                    return found
        visiting.pop()
        visited.add(node)
        return None

    for node in sorted(remaining):
        found = visit(node)
        if found is not None:
            return found
    # Unreachable: Kahn leftovers always contain a cycle.
    raise VisceralError.plan_invalid("dependency cycle detected (unresolved nodes)")


def _patterns_overlap_any(first: TaskSpec, second: TaskSpec) -> bool:
    """True when any pattern pair of the two tasks overlaps."""
    return any(
        patterns_overlap(pattern_a, pattern_b)
        for pattern_a in first.patterns
        for pattern_b in second.patterns
    )


def assign_waves(tasks: list[TaskSpec]) -> list[PlannedTask]:
    """Assign final waves deterministically; pure (no I/O, no wall-clock).

    Validates task ids, dependency references, and pattern syntax (all
    failures raise ``VISCERAL_PLAN_INVALID``), then applies Kahn
    topological sorting plus the intra-wave overlap auto-deferral rule
    documented in the module docstring. Returns tasks ordered by
    ``(wave, task_id)``.
    """
    specs = _validate_tasks(tasks)
    _validate_pattern_syntax(specs)
    order = _topological_order(specs)
    wave_of: dict[str, int] = {}
    wave_members: dict[int, list[TaskSpec]] = {}
    for task_id in order:
        spec = specs[task_id]
        base = 0 if not spec.depends_on else max(wave_of[d] for d in spec.depends_on) + 1
        wave = base
        while any(_patterns_overlap_any(spec, other) for other in wave_members.get(wave, [])):
            wave += 1
        wave_of[task_id] = wave
        wave_members.setdefault(wave, []).append(spec)
    return [
        PlannedTask(
            task_id=task_id,
            title=specs[task_id].title,
            patterns=list(specs[task_id].patterns),
            wave=wave_of[task_id],
            depends_on=list(specs[task_id].depends_on),
            acceptance=list(specs[task_id].acceptance),
        )
        for task_id in sorted(specs, key=lambda tid: (wave_of[tid], tid))
    ]


# --- timestamps and events ----------------------------------------------------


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


# --- plan document ------------------------------------------------------------


def _plan_file_relative(run_id: str) -> str:
    """Repo-relative POSIX path of the plan document."""
    return f"{db.STATE_DIR_NAME}/plans/{run_id}.md"


def _render_plan_markdown(
    run_id: str,
    triage: TriageResult,
    planned: list[PlannedTask],
    critiques: list[Critique],
    critique_resolved: list[bool] | None = None,
) -> str:
    """Render the deterministic plan document (no wall-clock timestamps).

    ``critique_resolved`` optionally carries the per-critique resolved
    flag (parallel to ``critiques``); when omitted every critique renders
    as ``unresolved`` (the creation-time default).
    """
    lines: list[str] = []
    lines.append(f"# Visceral plan: {run_id}")
    lines.append("")
    lines.append(f"- mode: `{triage.mode}`")
    lines.append(f"- complexity_score: {triage.score}/12")
    lines.append(f"- isolation_mode: `{triage.isolation_mode}`")
    lines.append(f"- task_count: {len(planned)}")
    wave_count = max((task.wave for task in planned), default=-1) + 1
    lines.append(f"- wave_count: {wave_count}")
    lines.append("")
    lines.append("## Waves")
    lines.append("")
    by_wave: dict[int, list[PlannedTask]] = {}
    for task in planned:
        by_wave.setdefault(task.wave, []).append(task)
    for wave in sorted(by_wave):
        lines.append(f"### Wave {wave}")
        lines.append("")
        for task in by_wave[wave]:
            lines.append(f"- `{task.task_id}`: {task.title}")
            patterns = ", ".join(f"`{p}`" for p in task.patterns) or "(none)"
            lines.append(f"  - patterns: {patterns}")
            depends = ", ".join(f"`{d}`" for d in task.depends_on) or "(none)"
            lines.append(f"  - depends_on: {depends}")
            if task.acceptance:
                lines.append("  - acceptance:")
                for criterion in task.acceptance:
                    lines.append(f"    - {criterion}")
            else:
                lines.append("  - acceptance: (none)")
        lines.append("")
    lines.append("## Critiques")
    lines.append("")
    if not critiques:
        lines.append("(none)")
    for index, critique in enumerate(critiques):
        target = f"`{critique.task_id}`" if critique.task_id else "-"
        resolved = critique_resolved[index] if critique_resolved is not None else False
        status = "resolved" if resolved else "unresolved"
        lines.append(
            f"- `{critique.verdict}` (critic: {critique.critic}, task: {target}, "
            f"status: {status}): {critique.detail}"
        )
    lines.append("")
    return "\n".join(lines)


def _write_plan_document(
    root: Path,
    run_id: str,
    triage: TriageResult,
    planned: list[PlannedTask],
    critiques: list[Critique],
    critique_resolved: list[bool] | None = None,
) -> Path:
    """Write .visceral/plans/<run_id>.md atomically; return its path."""
    plans_dir = db.state_dir(root) / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    path = plans_dir / f"{run_id}.md"
    db.write_file_atomic(
        path, _render_plan_markdown(run_id, triage, planned, critiques, critique_resolved)
    )
    return path


# --- persistence ---------------------------------------------------------------


def _insert_run(
    conn: sqlite3.Connection,
    spec: PlanSpec,
    now_iso: str,
    root: Path,
    *,
    existing_run_ok: bool,
    meta_extra: dict[str, object] | None = None,
) -> None:
    """Insert the runs row (status "planning") with triage metadata.

    WO-V1b extension: when a row for ``run_id`` already exists (e.g. created
    by orchestrator recon with mode "pending"/status "recon"), the default
    behavior raises a clean ``VISCERAL_PLAN_INVALID`` (no more raw
    sqlite3.IntegrityError); with ``existing_run_ok=True`` the row is
    upgraded in place (created_at preserved) and any prior tasks/critiques
    of the run are replaced (re-plan semantics).

    WO-V3b finding 2: the re-plan branch also deletes the run's ``leases``
    and ``verifications`` rows inside the same write transaction — leases
    have no FK by design and verifications only cascade on run DELETE (the
    run row is UPDATEd here), so without this a re-plan stranded active
    leases (blocking new claims until TTL) and let ``learn`` reuse stale
    verification verdicts for re-created task_ids. ``events`` (the audit
    log) is deliberately preserved.

    R4-M2: ``meta_extra`` merges additional keys (e.g. crucible handoff
    provenance) into ``runs.meta_json``.
    """
    meta: dict[str, object] = {
        "triage": spec.triage.model_dump(mode="json"),
        "plan_file": _plan_file_relative(spec.run_id),
    }
    if meta_extra:
        meta.update(meta_extra)
    existing = conn.execute("SELECT run_id FROM runs WHERE run_id = ?", (spec.run_id,)).fetchone()
    if existing is not None:
        if not existing_run_ok:
            raise VisceralError.plan_invalid(
                f"run_id {spec.run_id!r} already exists; pass existing_run_ok=True "
                "to re-plan over it (WO-V1b orchestrator plan does this)"
            )
        conn.execute("DELETE FROM tasks WHERE run_id = ?", (spec.run_id,))
        conn.execute("DELETE FROM plan_critiques WHERE run_id = ?", (spec.run_id,))
        conn.execute("DELETE FROM leases WHERE run_id = ?", (spec.run_id,))
        conn.execute("DELETE FROM verifications WHERE run_id = ?", (spec.run_id,))
        conn.execute(
            "UPDATE runs SET repo_root = ?, mode = ?, status = 'planning',"
            " updated_at = ?, meta_json = ? WHERE run_id = ?",
            (
                str(root.resolve()),
                spec.triage.mode,
                now_iso,
                json.dumps(meta, sort_keys=True),
                spec.run_id,
            ),
        )
        return
    conn.execute(
        "INSERT INTO runs (run_id, repo_root, mode, status, created_at, updated_at,"
        " meta_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            spec.run_id,
            str(root.resolve()),
            spec.triage.mode,
            "planning",
            now_iso,
            now_iso,
            json.dumps(meta, sort_keys=True),
        ),
    )


def _insert_tasks(
    conn: sqlite3.Connection, spec: PlanSpec, planned: list[PlannedTask], now_iso: str
) -> None:
    """Insert tasks rows; meta_json carries the Worker Handoff Packet JSON."""
    for task in planned:
        packet = HandoffPacket(
            run_id=spec.run_id,
            task_id=task.task_id,
            title=task.title,
            patterns=list(task.patterns),
            wave=task.wave,
            depends_on=list(task.depends_on),
            acceptance=list(task.acceptance),
            mode=spec.triage.mode,
        )
        conn.execute(
            "INSERT INTO tasks (run_id, task_id, title, wave, status, assignee,"
            " created_at, updated_at, meta_json) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            (
                spec.run_id,
                task.task_id,
                task.title,
                task.wave,
                "pending",
                now_iso,
                now_iso,
                packet.model_dump_json(),
            ),
        )


def _insert_critiques(
    conn: sqlite3.Connection, run_id: str, critiques: list[Critique], now_iso: str
) -> None:
    """Record critic output in plan_critiques (resolved_at NULL = unresolved)."""
    for index, critique in enumerate(critiques):
        critique_id = f"{run_id}-crit-{index:03d}"
        conn.execute(
            "INSERT INTO plan_critiques (critique_id, run_id, task_id, critic, verdict,"
            " detail_json, created_at, resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (
                critique_id,
                run_id,
                critique.task_id,
                critique.critic,
                critique.verdict,
                json.dumps({"detail": critique.detail}, sort_keys=True),
                now_iso,
            ),
        )
        _insert_event(
            conn,
            run_id,
            now_iso,
            "critique_recorded",
            {
                "critique_id": critique_id,
                "verdict": critique.verdict,
                "critic": critique.critic,
                "task_id": critique.task_id,
            },
        )


# --- public API ------------------------------------------------------------------


def create_plan(
    root: Path,
    spec: PlanSpec,
    *,
    critic: CriticFn | None = None,
    now: datetime | None = None,
    existing_run_ok: bool = False,
    meta_extra: dict[str, object] | None = None,
) -> PlanResult:
    """Validate, plan, persist, and render a run; return the loaded plan.

    Opens its own connection via :func:`visceral.db.connect` (the root is
    needed for root-aware pattern validation and the plan file). Every
    pattern is validated with :func:`validate_rel_pattern` against
    ``root``; the critic seam runs only for ``full_swarm`` modes. All DB
    writes commit in one transaction before the plan document is written
    atomically. Raises ``VISCERAL_PLAN_INVALID`` on any invalid input,
    including a duplicate ``run_id`` (unless ``existing_run_ok=True``, the
    WO-V1b re-plan path used by :mod:`visceral.orchestrator`).

    R4-M2: ``meta_extra`` merges additional keys (e.g. crucible handoff
    provenance) into ``runs.meta_json``.
    """
    now_iso = _now_iso(now)
    _validate_slug(spec.run_id, "run_id")
    for task in spec.tasks:
        for pattern in task.patterns:
            try:
                validate_rel_pattern(pattern, root)
            except VisceralPathError as exc:
                raise VisceralError.plan_invalid(
                    f"task {task.task_id!r}: pattern {pattern!r} rejected "
                    f"[{exc.code}]: {exc.message}"
                ) from exc
    planned = assign_waves(spec.tasks)
    critiques: list[Critique] = []
    if spec.triage.mode == "full_swarm" and critic is not None:
        request = CritiqueInput(
            run_id=spec.run_id,
            mode=spec.triage.mode,
            score=spec.triage.score,
            isolation_mode=spec.triage.isolation_mode,
            tasks=planned,
        )
        critiques = list(critic(request))
    conn = db.connect(root)
    try:
        with db.write_transaction(conn):
            _insert_run(
                conn, spec, now_iso, root, existing_run_ok=existing_run_ok, meta_extra=meta_extra
            )
            _insert_tasks(conn, spec, planned, now_iso)
            _insert_critiques(conn, spec.run_id, critiques, now_iso)
            _insert_event(
                conn,
                spec.run_id,
                now_iso,
                "plan_created",
                {
                    "mode": spec.triage.mode,
                    "score": spec.triage.score,
                    "task_count": len(planned),
                    "wave_count": max((t.wave for t in planned), default=-1) + 1,
                },
            )
        _write_plan_document(root, spec.run_id, spec.triage, planned, critiques)
        return load_plan(conn, run_id=spec.run_id)
    finally:
        conn.close()


def list_critiques(conn: sqlite3.Connection, *, run_id: str) -> list[CritiqueRecord]:
    """All critique rows of a run, ordered by critique_id."""
    rows = conn.execute(
        "SELECT critique_id, run_id, task_id, critic, verdict, detail_json,"
        " created_at, resolved_at FROM plan_critiques WHERE run_id = ?"
        " ORDER BY critique_id",
        (run_id,),
    ).fetchall()
    records: list[CritiqueRecord] = []
    for row in rows:
        detail_json = cast(str, row["detail_json"])
        detail = ""
        resolution_note = ""
        if detail_json:
            parsed = json.loads(detail_json)
            if isinstance(parsed, dict):
                raw_detail = parsed.get("detail", "")
                if isinstance(raw_detail, str):
                    detail = raw_detail
                raw_note = parsed.get("resolution_note", "")
                if isinstance(raw_note, str):
                    resolution_note = raw_note
        records.append(
            CritiqueRecord(
                critique_id=cast(str, row["critique_id"]),
                run_id=cast(str, row["run_id"]),
                task_id=cast(str | None, row["task_id"]),
                critic=cast(str, row["critic"]),
                verdict=cast(Verdict, row["verdict"]),
                detail=detail,
                created_at=cast(str, row["created_at"]),
                resolved_at=cast(str | None, row["resolved_at"]),
                resolution_note=resolution_note,
            )
        )
    return records


def load_handoff_packets(conn: sqlite3.Connection, *, run_id: str) -> list[HandoffPacket]:
    """Load the Worker Handoff Packets of a run, ordered by (wave, task_id)."""
    rows = conn.execute(
        "SELECT meta_json FROM tasks WHERE run_id = ? ORDER BY wave, task_id", (run_id,)
    ).fetchall()
    return [HandoffPacket.model_validate_json(cast(str, row["meta_json"])) for row in rows]


def load_plan(conn: sqlite3.Connection, *, run_id: str) -> PlanResult:
    """Rebuild the full PlanResult from the database (source of truth).

    Raises ``VISCERAL_PLAN_INVALID`` when the run id is unknown.
    """
    row = conn.execute("SELECT mode, meta_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise VisceralError.plan_invalid(f"unknown run_id {run_id!r}")
    meta = json.loads(cast(str, row["meta_json"]))
    try:
        triage = TriageResult.model_validate(meta["triage"])
        plan_file = meta["plan_file"]
    except (KeyError, TypeError, ValidationError) as exc:
        raise VisceralError.plan_invalid(
            f"run {run_id!r} has no valid plan metadata (triage/plan_file); "
            "plan it first (a recon-only run has none)"
        ) from exc
    if not isinstance(plan_file, str):
        raise VisceralError.plan_invalid(f"run {run_id!r} has a corrupt meta_json")
    task_rows = conn.execute(
        "SELECT meta_json FROM tasks WHERE run_id = ? ORDER BY wave, task_id", (run_id,)
    ).fetchall()
    planned = [
        PlannedTask(
            task_id=packet.task_id,
            title=packet.title,
            patterns=list(packet.patterns),
            wave=packet.wave,
            depends_on=list(packet.depends_on),
            acceptance=list(packet.acceptance),
        )
        for packet in (
            HandoffPacket.model_validate_json(cast(str, r["meta_json"])) for r in task_rows
        )
    ]
    return PlanResult(
        run_id=run_id,
        mode=cast(str, row["mode"]),
        score=triage.score,
        isolation_mode=triage.isolation_mode,
        plan_file=plan_file,
        tasks=planned,
        critiques=list_critiques(conn, run_id=run_id),
    )


def resolve_critique(
    conn: sqlite3.Connection,
    *,
    critique_id: str,
    note: str = "",
    now: datetime | None = None,
) -> bool:
    """Record resolution of a critique; True when a row was newly resolved.

    Idempotent: resolving an already-resolved (or unknown) critique
    returns False and writes nothing. When ``note`` is non-empty it is
    stored as ``resolution_note`` inside ``plan_critiques.detail_json``
    (merged with the existing ``detail`` key) and included in the
    ``critique_resolved`` event payload for the audit trail.
    """
    now_iso = _now_iso(now)
    with db.write_transaction(conn):
        row = conn.execute(
            "SELECT run_id, detail_json FROM plan_critiques"
            " WHERE critique_id = ? AND resolved_at IS NULL",
            (critique_id,),
        ).fetchone()
        if row is None:
            return False
        if note:
            detail_json = cast(str, row["detail_json"])
            parsed: dict[str, object] = {}
            if detail_json:
                existing = json.loads(detail_json)
                if isinstance(existing, dict):
                    parsed = existing
            parsed["resolution_note"] = note
            conn.execute(
                "UPDATE plan_critiques SET resolved_at = ?, detail_json = ?"
                " WHERE critique_id = ?",
                (now_iso, json.dumps(parsed, sort_keys=True), critique_id),
            )
        else:
            conn.execute(
                "UPDATE plan_critiques SET resolved_at = ? WHERE critique_id = ?",
                (now_iso, critique_id),
            )
        _insert_event(
            conn,
            cast(str, row["run_id"]),
            now_iso,
            "critique_resolved",
            {"critique_id": critique_id, "note": note},
        )
        return True


def rerender_plan_document(root: Path, conn: sqlite3.Connection, *, run_id: str) -> Path:
    """Re-render .visceral/plans/<run_id>.md from the current database state.

    Rebuilds the plan document so critique rows reflect their actual
    resolved/unresolved status (the creation-time render marks every
    critique unresolved). Raises ``VISCERAL_PLAN_INVALID`` on an unknown
    run_id or a run without plan metadata.
    """
    row = conn.execute("SELECT meta_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise VisceralError.plan_invalid(f"unknown run_id {run_id!r}")
    meta = json.loads(cast(str, row["meta_json"]))
    try:
        triage = TriageResult.model_validate(meta["triage"])
    except (KeyError, TypeError, ValidationError) as exc:
        raise VisceralError.plan_invalid(
            f"run {run_id!r} has no valid plan metadata (triage); plan it first"
        ) from exc
    task_rows = conn.execute(
        "SELECT meta_json FROM tasks WHERE run_id = ? ORDER BY wave, task_id", (run_id,)
    ).fetchall()
    planned = [
        PlannedTask(
            task_id=packet.task_id,
            title=packet.title,
            patterns=list(packet.patterns),
            wave=packet.wave,
            depends_on=list(packet.depends_on),
            acceptance=list(packet.acceptance),
        )
        for packet in (
            HandoffPacket.model_validate_json(cast(str, r["meta_json"])) for r in task_rows
        )
    ]
    records = list_critiques(conn, run_id=run_id)
    critiques = [
        Critique(task_id=r.task_id, critic=r.critic, verdict=r.verdict, detail=r.detail)
        for r in records
    ]
    resolved_flags = [r.resolved for r in records]
    return _write_plan_document(root, run_id, triage, planned, critiques, resolved_flags)


def finalize_plan(
    conn: sqlite3.Connection, *, run_id: str, now: datetime | None = None
) -> PlanResult:
    """Finalize a plan, failing closed on unresolved full-swarm blockers.

    For ``full_swarm`` runs, any blocker-severity critique with
    ``resolved_at IS NULL`` raises ``VISCERAL_UNRESOLVED_BLOCKERS``
    (exit 3) naming the blocking critique ids; the run stays in
    ``planning``. Once every blocker is resolved — or for non-full_swarm
    modes, where the gate is skipped — the run moves to ``ready`` and a
    ``plan_finalized`` event is appended. Returns the loaded plan.
    """
    now_iso = _now_iso(now)
    with db.write_transaction(conn):
        row = conn.execute("SELECT mode FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise VisceralError.plan_invalid(f"unknown run_id {run_id!r}")
        mode = cast(str, row["mode"])
        if mode == "full_swarm":
            blockers = conn.execute(
                "SELECT critique_id, task_id, critic FROM plan_critiques"
                " WHERE run_id = ? AND verdict = 'blocker' AND resolved_at IS NULL"
                " ORDER BY critique_id",
                (run_id,),
            ).fetchall()
            if blockers:
                names = ", ".join(
                    f"{cast(str, b['critique_id'])} (critic {cast(str, b['critic'])})"
                    for b in blockers
                )
                raise VisceralError.unresolved_blockers(
                    f"plan {run_id!r} has {len(blockers)} unresolved blocker critique(s): {names}"
                )
        conn.execute(
            "UPDATE runs SET status = 'ready', updated_at = ? WHERE run_id = ?",
            (now_iso, run_id),
        )
        _insert_event(conn, run_id, now_iso, "plan_finalized", {"mode": mode})
    return load_plan(conn, run_id=run_id)
