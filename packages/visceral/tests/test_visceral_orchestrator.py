"""Tests for visceral.orchestrator (WO-V1b 4-stage coordinator).

Covers: recon (walk + blocked-folder pruning + pattern filter + findings/
events), plan (triage -> create_plan -> fail-closed finalize, incl. the
create_plan existing-run extension), claim (lease acquisition, conflict ->
clean domain error, compensation), checkpoint (status transitions + lease
release), run (wave-by-wave with injectable WorkerFn, dependency skip),
verify (injectable VerifierFn + verifications rows), learn (outcome-derived
learnings + export), status (read-only summary), and reap_stale_leases.
All tests use tmp_path fake roots.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from visceral import db
from visceral.errors import VisceralError
from visceral.leases import acquire_lease
from visceral.orchestrator import (
    VerificationOutcome,
    WorkerOutcome,
    checkpoint,
    claim,
    learn,
    noop_verifier,
    noop_worker,
    plan,
    reap_stale_leases,
    recon,
    run,
    status,
    verify,
)
from visceral.planner import (
    Critique,
    CritiqueInput,
    HandoffPacket,
    PlanSpec,
    TaskSpec,
    create_plan,
    finalize_plan,
    list_critiques,
    load_plan,
    resolve_critique,
)
from visceral.triage import TriageResult, assess_complexity

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _triage(mode: str) -> TriageResult:
    if mode == "fast_path":
        return assess_complexity(estimated_files=1, cross_module=0, ambiguity_level=0, risk_level=0)
    if mode == "lite_swarm":
        return assess_complexity(estimated_files=9, cross_module=2, ambiguity_level=1, risk_level=0)
    if mode == "full_swarm":
        return assess_complexity(
            estimated_files=21, cross_module=3, ambiguity_level=3, risk_level=0
        )
    raise ValueError(f"unknown mode {mode}")


def _task(
    task_id: str,
    patterns: list[str] | None = None,
    depends_on: list[str] | None = None,
) -> TaskSpec:
    return TaskSpec(
        task_id=task_id,
        title=f"Title {task_id}",
        patterns=patterns if patterns is not None else [f"src/{task_id}/**"],
        depends_on=depends_on if depends_on is not None else [],
        acceptance=[f"{task_id} acceptance"],
    )


def _repo(tmp_path: Path) -> Path:
    """A tmp repo root with a .git dir and a small src/ tree."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("print('b')\n", encoding="utf-8")
    return root


def _planned_root(
    tmp_path: Path,
    *,
    run_id: str = "run-1",
    mode: str = "lite_swarm",
    tasks: list[TaskSpec] | None = None,
) -> Path:
    """A repo with a created AND finalized plan (runs.status = ready)."""
    root = _repo(tmp_path)
    spec = PlanSpec(
        run_id=run_id,
        triage=_triage(mode),
        tasks=tasks if tasks is not None else [_task("task-a", patterns=["src/**"])],
    )
    create_plan(root, spec, now=T0)
    conn = db.connect(root)
    try:
        finalize_plan(conn, run_id=run_id, now=T0)
    finally:
        conn.close()
    return root


def _task_status(root: Path, run_id: str, task_id: str) -> str:
    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT status FROM tasks WHERE run_id = ? AND task_id = ?", (run_id, task_id)
        ).fetchone()
        assert row is not None
        return str(row["status"])
    finally:
        conn.close()


def _run_status(root: Path, run_id: str) -> str:
    conn = db.connect(root)
    try:
        row = conn.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        assert row is not None
        return str(row["status"])
    finally:
        conn.close()


def _event_kinds(root: Path, run_id: str) -> list[str]:
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT kind FROM events WHERE run_id = ? ORDER BY event_id", (run_id,)
        ).fetchall()
        return [str(r["kind"]) for r in rows]
    finally:
        conn.close()


# --- stage 1: recon -----------------------------------------------------------


def test_recon_creates_run_findings_and_events(tmp_path: Path) -> None:
    """Recon scans the tree, records findings + events, and creates the run."""
    root = _repo(tmp_path)
    (root / ".git" / "hidden.py").write_text("x", encoding="utf-8")
    (root / ".claude").mkdir()
    (root / ".claude" / "secret.py").write_text("x", encoding="utf-8")
    summary = recon(root, run_id="run-recon", now=T0)
    assert summary.run_id == "run-recon"
    assert summary.files_scanned == 2  # src/a.py, src/b.py only
    assert summary.findings_recorded == 2
    assert _run_status(root, "run-recon") == "recon"
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT kind, path FROM recon_findings WHERE run_id = ? AND kind = 'file'"
            " ORDER BY path",
            ("run-recon",),
        ).fetchall()
        assert [(r["kind"], r["path"]) for r in rows] == [
            ("file", "src/a.py"),
            ("file", "src/b.py"),
        ]
    finally:
        conn.close()
    kinds = _event_kinds(root, "run-recon")
    assert kinds == ["recon_started", "recon_completed"]


def test_recon_pattern_filter_and_validation(tmp_path: Path) -> None:
    """Patterns filter the walk; an invalid pattern is a clean plan error."""
    root = _repo(tmp_path)
    summary = recon(root, run_id="run-p", patterns=["src/a.*"], now=T0)
    assert summary.files_scanned == 1
    assert summary.patterns == ["src/a.*"]
    with pytest.raises(VisceralError) as excinfo:
        recon(root, run_id="run-bad", patterns=["../escape/**"], now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert "VISCERAL_PATTERN_TRAVERSAL" in excinfo.value.message


def test_recon_prunes_state_dir_and_validate_rejects_it(tmp_path: Path) -> None:
    """WO-V3b finding 3: recon pruning and pattern validation agree on the
    state directory — recon never records .visceral files (the state db
    exists by walk time), and lease patterns targeting it are rejected."""
    root = _repo(tmp_path)
    summary = recon(root, run_id="run-1", now=T0)
    assert summary.files_scanned == 2  # src/a.py, src/b.py; .git + .visceral pruned
    with pytest.raises(VisceralError) as excinfo:
        recon(root, run_id="run-2", patterns=[".visceral/**"], now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert "VISCERAL_PATTERN_BLOCKED" in excinfo.value.message


def test_recon_rerun_replaces_findings(tmp_path: Path) -> None:
    """Re-running recon on the same run replaces findings (idempotent count)."""
    root = _repo(tmp_path)
    recon(root, run_id="run-recon", now=T0)
    summary = recon(root, run_id="run-recon", now=T0)
    assert summary.findings_recorded == 2
    conn = db.connect(root)
    try:
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM recon_findings WHERE run_id = 'run-recon'"
        ).fetchone()["n"]
        assert count == 3  # 2 files + 1 summary row, not duplicated
    finally:
        conn.close()


def test_recon_does_not_follow_symlinks(tmp_path: Path) -> None:
    """Symlinked directories inside the root are not walked."""
    root = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.py").write_text("x", encoding="utf-8")
    (root / "link").symlink_to(outside, target_is_directory=True)
    summary = recon(root, run_id="run-recon", now=T0)
    assert summary.files_scanned == 2


# --- stage 2: plan --------------------------------------------------------------


def test_plan_recon_then_plan_finalizes_ready(tmp_path: Path) -> None:
    """recon -> plan on the same run_id: run row is upgraded, finalized ready."""
    root = _repo(tmp_path)
    recon(root, run_id="run-1", now=T0)
    created = db.connect(root)
    try:
        created_at = created.execute(
            "SELECT created_at FROM runs WHERE run_id = 'run-1'"
        ).fetchone()["created_at"]
    finally:
        created.close()
    result = plan(
        root,
        run_id="run-1",
        tasks=[_task("task-a", patterns=["src/**"])],
        estimated_files=9,
        cross_module=2,
        ambiguity_level=1,
        risk_level=0,
        now=T0,
    )
    assert result.run_id == "run-1"
    assert result.mode == "lite_swarm"
    assert _run_status(root, "run-1") == "ready"
    assert _task_status(root, "run-1", "task-a") == "pending"
    conn = db.connect(root)
    try:
        row = conn.execute("SELECT created_at, mode FROM runs WHERE run_id = 'run-1'").fetchone()
        assert row["created_at"] == created_at  # preserved across the upgrade
        assert row["mode"] == "lite_swarm"
    finally:
        conn.close()
    kinds = _event_kinds(root, "run-1")
    assert "plan_created" in kinds
    assert "plan_finalized" in kinds


def test_plan_full_swarm_blocker_fails_closed(tmp_path: Path) -> None:
    """A blocker critique makes orchestrator plan fail closed (exit 3 code)."""
    root = _repo(tmp_path)

    def critic(request: CritiqueInput) -> list[Critique]:
        return [Critique(critic="red-team", verdict="blocker", detail="patterns too broad")]

    with pytest.raises(VisceralError) as excinfo:
        plan(
            root,
            run_id="run-full",
            tasks=[_task("task-a", patterns=["src/**"])],
            estimated_files=21,
            cross_module=3,
            ambiguity_level=3,
            risk_level=0,
            critic=critic,
            now=T0,
        )
    assert excinfo.value.code == "VISCERAL_UNRESOLVED_BLOCKERS"
    assert excinfo.value.exit_code == 3
    assert _run_status(root, "run-full") == "planning"
    # Resolving the blocker unblocks finalize (planner-level gate).
    conn = db.connect(root)
    try:
        critiques = list_critiques(conn, run_id="run-full")
        assert len(critiques) == 1
        assert resolve_critique(conn, critique_id=critiques[0].critique_id, now=T0)
        finalize_plan(conn, run_id="run-full", now=T0)
    finally:
        conn.close()
    assert _run_status(root, "run-full") == "ready"


def test_plan_invalid_triage_input_is_clean_error(tmp_path: Path) -> None:
    """Bad triage inputs surface as VISCERAL_TRIAGE_INVALID, not a traceback."""
    root = _repo(tmp_path)
    with pytest.raises(VisceralError) as excinfo:
        plan(
            root,
            run_id="run-t",
            tasks=[_task("task-a")],
            estimated_files=-1,
            cross_module=0,
            ambiguity_level=0,
            risk_level=0,
            now=T0,
        )
    assert excinfo.value.code == "VISCERAL_TRIAGE_INVALID"


def test_create_plan_duplicate_run_id_is_clean_error(tmp_path: Path) -> None:
    """planner.create_plan (default) refuses a duplicate run_id cleanly."""
    root = _planned_root(tmp_path)
    spec = PlanSpec(run_id="run-1", triage=_triage("lite_swarm"), tasks=[_task("task-a")])
    with pytest.raises(VisceralError) as excinfo:
        create_plan(root, spec, now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert "already exists" in excinfo.value.message


def test_load_plan_on_unplanned_run_is_clean_error(tmp_path: Path) -> None:
    """load_plan on a recon-only run (no triage meta) fails cleanly."""
    root = _repo(tmp_path)
    recon(root, run_id="run-recon", now=T0)
    conn = db.connect(root)
    try:
        with pytest.raises(VisceralError) as excinfo:
            load_plan(conn, run_id="run-recon")
        assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    finally:
        conn.close()


# --- stage 3: claim / checkpoint / run -------------------------------------------


def test_claim_acquires_lease_and_marks_claimed(tmp_path: Path) -> None:
    """Claim leases the task patterns, sets assignee, records an event."""
    root = _planned_root(tmp_path)
    result = claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    assert result.holder == "worker-1"
    assert result.packet.task_id == "task-a"
    assert [lease.path_pattern for lease in result.leases] == ["src/**"]
    assert _task_status(root, "run-1", "task-a") == "claimed"
    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT assignee FROM tasks WHERE run_id = 'run-1' AND task_id = 'task-a'"
        ).fetchone()
        assert row["assignee"] == "worker-1"
        leases = conn.execute("SELECT holder FROM leases").fetchall()
        assert [str(r["holder"]) for r in leases] == ["worker-1"]
    finally:
        conn.close()
    assert "task_claimed" in _event_kinds(root, "run-1")


def test_claim_unknown_run_and_task(tmp_path: Path) -> None:
    """Unknown run/task ids are clean VISCERAL_TASK_UNKNOWN errors."""
    root = _planned_root(tmp_path)
    with pytest.raises(VisceralError) as excinfo:
        claim(root, run_id="nope", task_id="task-a", holder="w", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"
    with pytest.raises(VisceralError) as excinfo:
        claim(root, run_id="run-1", task_id="nope", holder="w", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"


def test_claim_non_pending_task_is_state_error(tmp_path: Path) -> None:
    """Claiming an already-claimed task fails with VISCERAL_TASK_STATE."""
    root = _planned_root(tmp_path)
    claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    with pytest.raises(VisceralError) as excinfo:
        claim(root, run_id="run-1", task_id="task-a", holder="worker-2", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_STATE"


def test_claim_conflict_is_clean_error_and_compensates(tmp_path: Path) -> None:
    """An overlapping external lease -> VISCERAL_LEASE_CONFLICT; the leases
    already acquired for the task's other patterns are released."""
    root = _planned_root(
        tmp_path,
        tasks=[_task("task-a", patterns=["src/a/**", "src/b/**"])],
    )
    conn = db.connect(root)
    try:
        acquire_lease(conn, path_pattern="src/b/**", holder="external", run_id="other-run", now=T0)
    finally:
        conn.close()
    with pytest.raises(VisceralError) as excinfo:
        claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    assert excinfo.value.code == "VISCERAL_LEASE_CONFLICT"
    assert excinfo.value.exit_code == 4
    conn = db.connect(root)
    try:
        holders = [
            (str(r["path_pattern"]), str(r["holder"]))
            for r in conn.execute("SELECT path_pattern, holder FROM leases").fetchall()
        ]
        assert holders == [("src/b/**", "external")]  # no leftover src/a/** lease
        assert _task_status(root, "run-1", "task-a") == "pending"
    finally:
        conn.close()


def test_claim_self_overlapping_patterns_succeeds(tmp_path: Path) -> None:
    """WO-V3b finding 1: a task whose patterns overlap ITSELF (``src/**``
    plus ``src/a.py``) claims cleanly — the second acquire used to conflict
    with the task's own first lease (VISCERAL_LEASE_CONFLICT)."""
    root = _planned_root(tmp_path, tasks=[_task("task-a", patterns=["src/**", "src/a.py"])])
    result = claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    assert [lease.path_pattern for lease in result.leases] == ["src/**", "src/a.py"]
    assert {lease.holder for lease in result.leases} == {"worker-1"}
    assert _task_status(root, "run-1", "task-a") == "claimed"
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT path_pattern, holder, task_id FROM leases ORDER BY path_pattern"
        ).fetchall()
        assert [(str(r["path_pattern"]), str(r["holder"]), str(r["task_id"])) for r in rows] == [
            ("src/**", "worker-1", "task-a"),
            ("src/a.py", "worker-1", "task-a"),
        ]
    finally:
        conn.close()


def test_run_executes_self_overlapping_task(tmp_path: Path) -> None:
    """WO-V3b finding 1: the run driver executes a self-overlapping task end
    to end (claim -> worker -> checkpoint releases both leases)."""
    root = _planned_root(tmp_path, tasks=[_task("task-a", patterns=["src/**", "src/a.py"])])
    summary = run(root, run_id="run-1", worker=noop_worker, now=T0)
    assert summary.executed == ["task-a"]
    assert summary.failed == []
    assert summary.skipped == []
    assert _task_status(root, "run-1", "task-a") == "completed"
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 0
    finally:
        conn.close()


def test_claim_different_tasks_with_overlapping_patterns_conflict(tmp_path: Path) -> None:
    """WO-V3b finding 1: the self-exclusion never leaks across tasks — a
    second task with an overlapping pattern still gets
    VISCERAL_LEASE_CONFLICT while the first task holds its lease."""
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/**"]),
            _task("task-b", patterns=["src/auth/**"]),
        ],
    )
    claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    with pytest.raises(VisceralError) as excinfo:
        claim(root, run_id="run-1", task_id="task-b", holder="worker-2", now=T0)
    assert excinfo.value.code == "VISCERAL_LEASE_CONFLICT"
    assert excinfo.value.exit_code == 4
    assert _task_status(root, "run-1", "task-b") == "pending"
    conn = db.connect(root)
    try:
        holders = [
            (str(r["path_pattern"]), str(r["holder"]))
            for r in conn.execute("SELECT path_pattern, holder FROM leases").fetchall()
        ]
        assert holders == [("src/**", "worker-1")]  # no leftover task-b lease
    finally:
        conn.close()


def _replan(root: Path, run_id: str = "run-1") -> None:
    """Re-plan an existing run through the orchestrator plan wrapper."""
    plan(
        root,
        run_id=run_id,
        tasks=[_task("task-a", patterns=["src/**"])],
        estimated_files=9,
        cross_module=2,
        ambiguity_level=1,
        risk_level=0,
        now=T0,
    )


def test_replan_clears_stale_leases_and_allows_immediate_reclaim(tmp_path: Path) -> None:
    """WO-V3b finding 2: re-planning an existing run deletes its leases in
    the same write transaction, so a fresh claim succeeds immediately (no
    TTL wait); the events audit log is preserved."""
    root = _repo(tmp_path)
    _replan(root)
    claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 1
    finally:
        conn.close()
    _replan(root)
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 0
    finally:
        conn.close()
    assert _task_status(root, "run-1", "task-a") == "pending"
    # A new claim succeeds immediately at the SAME timestamp: the stale
    # lease (ttl 300s) would still be active and would block it.
    result = claim(root, run_id="run-1", task_id="task-a", holder="worker-2", now=T0)
    assert [lease.path_pattern for lease in result.leases] == ["src/**"]
    # Events history (audit log) survives the re-plan.
    kinds = _event_kinds(root, "run-1")
    assert kinds.count("plan_created") == 2
    assert "task_claimed" in kinds


def test_replan_clears_stale_verifications_so_learn_ignores_old_verdict(
    tmp_path: Path,
) -> None:
    """WO-V3b finding 2: re-planning deletes the run's verifications, so
    learn does not reuse a stale failed verdict for a re-created task_id."""
    root = _repo(tmp_path)
    _replan(root)
    run(root, run_id="run-1", worker=noop_worker, now=T0)

    def failing_verifier(packet: HandoffPacket) -> VerificationOutcome:
        return VerificationOutcome(task_id=packet.task_id, status="failed")

    verify(root, run_id="run-1", verifier=failing_verifier, now=T0)
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM verifications").fetchone()["n"] == 1
    finally:
        conn.close()
    _replan(root)
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM verifications").fetchone()["n"] == 0
    finally:
        conn.close()
    # Re-execute the re-created task and learn: with the stale verdict
    # gone, the completed task counts as a success (failure_rate 0.0).
    run(root, run_id="run-1", worker=noop_worker, now=T0)
    summary = learn(root, run_id="run-1", now=T0)
    assert summary.recorded == 1
    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT polarity, failure_rate FROM learnings WHERE pattern = 'src/**'"
        ).fetchone()
        assert row is not None
        assert row["polarity"] == "positive"
        assert row["failure_rate"] == 0.0
    finally:
        conn.close()


def test_checkpoint_completes_and_releases_leases(tmp_path: Path) -> None:
    """checkpoint claimed -> completed releases the task's leases + event."""
    root = _planned_root(tmp_path)
    claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    state = checkpoint(
        root, run_id="run-1", task_id="task-a", status="completed", summary="done", now=T0
    )
    assert state.status == "completed"
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 0
    finally:
        conn.close()
    kinds = _event_kinds(root, "run-1")
    assert "task_checkpoint" in kinds


def test_checkpoint_rejects_invalid_transitions(tmp_path: Path) -> None:
    """pending -> completed and unknown statuses are clean state errors."""
    root = _planned_root(tmp_path)
    with pytest.raises(VisceralError) as excinfo:
        checkpoint(root, run_id="run-1", task_id="task-a", status="completed", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_STATE"
    with pytest.raises(VisceralError) as excinfo:
        checkpoint(root, run_id="run-1", task_id="task-a", status="bogus", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_STATE"
    with pytest.raises(VisceralError) as excinfo:
        checkpoint(root, run_id="run-1", task_id="nope", status="claimed", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"


def test_run_executes_waves_with_injectable_worker(tmp_path: Path) -> None:
    """run walks waves in order; the WorkerFn seam receives each packet."""
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/a/**"]),
            _task("task-b", patterns=["src/b/**"]),
            _task("task-c", patterns=["src/c/**"], depends_on=["task-a"]),
        ],
    )
    seen: list[str] = []

    def worker(packet: HandoffPacket) -> WorkerOutcome:
        seen.append(packet.task_id)
        return WorkerOutcome(task_id=packet.task_id, status="completed", summary="ok")

    summary = run(root, run_id="run-1", worker=worker, now=T0)
    assert summary.executed == ["task-a", "task-b", "task-c"]
    assert summary.failed == []
    assert summary.skipped == []
    assert seen == ["task-a", "task-b", "task-c"]  # wave order: a,b (wave 0) then c
    assert summary.waves == 2
    for task_id in ("task-a", "task-b", "task-c"):
        assert _task_status(root, "run-1", task_id) == "completed"
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 0
    finally:
        conn.close()
    assert "execute_completed" in _event_kinds(root, "run-1")


def test_run_skips_dependents_of_failed_tasks(tmp_path: Path) -> None:
    """A failed task marks its dependents skipped; independent tasks run."""
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/a/**"]),
            _task("task-b", patterns=["src/b/**"]),
            _task("task-c", patterns=["src/c/**"], depends_on=["task-a"]),
        ],
    )

    def worker(packet: HandoffPacket) -> WorkerOutcome:
        outcome = "failed" if packet.task_id == "task-a" else "completed"
        return WorkerOutcome(task_id=packet.task_id, status=outcome, summary="x")

    summary = run(root, run_id="run-1", worker=worker, now=T0)
    assert summary.failed == ["task-a"]
    assert summary.skipped == ["task-c"]
    assert summary.executed == ["task-b"]
    assert _task_status(root, "run-1", "task-a") == "failed"
    assert _task_status(root, "run-1", "task-c") == "skipped"
    assert _task_status(root, "run-1", "task-b") == "completed"


def test_run_worker_exception_becomes_failed_outcome(tmp_path: Path) -> None:
    """A raising WorkerFn seam is contained: the task fails, the run continues."""
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/a/**"]),
            _task("task-b", patterns=["src/b/**"]),
        ],
    )

    def worker(packet: HandoffPacket) -> WorkerOutcome:
        if packet.task_id == "task-a":
            raise RuntimeError("boom")
        return WorkerOutcome(task_id=packet.task_id, status="completed")

    summary = run(root, run_id="run-1", worker=worker, now=T0)
    assert summary.failed == ["task-a"]
    assert summary.executed == ["task-b"]


def test_run_requires_ready_run(tmp_path: Path) -> None:
    """run on a merely-planned (not finalized) run fails closed."""
    root = _repo(tmp_path)
    spec = PlanSpec(run_id="run-1", triage=_triage("lite_swarm"), tasks=[_task("task-a")])
    create_plan(root, spec, now=T0)  # status: planning, not ready
    with pytest.raises(VisceralError) as excinfo:
        run(root, run_id="run-1", worker=noop_worker, now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_STATE"
    with pytest.raises(VisceralError) as excinfo:
        run(root, run_id="nope", worker=noop_worker, now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"


def test_noop_seams_are_deterministic(tmp_path: Path) -> None:
    """The default no-op worker/verifier seams complete/pass without side effects."""
    root = _planned_root(tmp_path)
    summary = run(root, run_id="run-1", worker=noop_worker, now=T0)
    assert summary.executed == ["task-a"]
    result = verify(root, run_id="run-1", verifier=noop_verifier, now=T0)
    assert result.verified == ["task-a"]


# --- stage 4: verify / learn -------------------------------------------------------


def test_verify_records_verifications_and_marks_verified(tmp_path: Path) -> None:
    """verify runs the VerifierFn on completed tasks, records rows + events."""
    root = _planned_root(tmp_path)
    run(root, run_id="run-1", worker=noop_worker, now=T0)

    def verifier(packet: HandoffPacket) -> VerificationOutcome:
        return VerificationOutcome(
            task_id=packet.task_id, status="passed", evidence={"check": "ok"}
        )

    summary = verify(root, run_id="run-1", verifier=verifier, now=T0)
    assert summary.verified == ["task-a"]
    assert summary.failed == []
    assert _task_status(root, "run-1", "task-a") == "verified"
    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT verifier, status, evidence_json FROM verifications WHERE run_id = 'run-1'"
        ).fetchone()
        assert row["verifier"] == "visceral-verifier"
        assert row["status"] == "passed"
        assert json.loads(row["evidence_json"]) == {"check": "ok"}
    finally:
        conn.close()
    assert "task_verified" in _event_kinds(root, "run-1")


def test_verify_failure_keeps_task_completed(tmp_path: Path) -> None:
    """A failed verification is recorded; the task stays completed."""
    root = _planned_root(tmp_path)
    run(root, run_id="run-1", worker=noop_worker, now=T0)

    def verifier(packet: HandoffPacket) -> VerificationOutcome:
        return VerificationOutcome(task_id=packet.task_id, status="failed")

    summary = verify(root, run_id="run-1", verifier=verifier, now=T0)
    assert summary.failed == ["task-a"]
    assert _task_status(root, "run-1", "task-a") == "completed"
    conn = db.connect(root)
    try:
        row = conn.execute("SELECT status FROM verifications").fetchone()
        assert row["status"] == "failed"
    finally:
        conn.close()


def test_verify_skips_non_completed_tasks(tmp_path: Path) -> None:
    """Only completed tasks are verifiable; others are reported skipped."""
    root = _planned_root(tmp_path)
    summary = verify(root, run_id="run-1", verifier=noop_verifier, now=T0)
    assert summary.verified == []
    assert summary.skipped == ["task-a"]
    with pytest.raises(VisceralError) as excinfo:
        verify(root, run_id="nope", verifier=noop_verifier, now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"


def test_learn_records_outcome_derived_learnings_and_exports(tmp_path: Path) -> None:
    """learn derives per-pattern failure_rate from task outcomes + exports."""
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/a/**"]),
            _task("task-b", patterns=["src/b/**"]),
        ],
    )

    def worker(packet: HandoffPacket) -> WorkerOutcome:
        outcome = "failed" if packet.task_id == "task-a" else "completed"
        return WorkerOutcome(task_id=packet.task_id, status=outcome)

    run(root, run_id="run-1", worker=worker, now=T0)
    summary = learn(root, run_id="run-1", export=True, now=T0)
    assert summary.recorded == 2
    assert summary.patterns == ["src/a/**", "src/b/**"]
    assert summary.export_path is not None
    assert Path(summary.export_path).is_file()
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT pattern, polarity, failure_rate FROM learnings ORDER BY pattern"
        ).fetchall()
        assert [(r["pattern"], r["polarity"], r["failure_rate"]) for r in rows] == [
            ("src/a/**", "negative", 1.0),
            ("src/b/**", "positive", 0.0),
        ]
    finally:
        conn.close()
    assert "learnings_recorded" in _event_kinds(root, "run-1")
    with pytest.raises(VisceralError) as excinfo:
        learn(root, run_id="nope", now=T0)
    assert excinfo.value.code == "VISCERAL_TASK_UNKNOWN"


def test_learn_counts_failed_verification_as_failure(tmp_path: Path) -> None:
    """WO-V2b: a task whose latest verification FAILED counts as a failure
    in learn's outcome derivation, even though the task stays `completed`
    (the work was done; the verdict lives in `verifications`). Previously
    it was counted as a success, corrupting the failure_rate signal.
    """
    root = _planned_root(
        tmp_path,
        tasks=[
            _task("task-a", patterns=["src/a/**"]),
            _task("task-b", patterns=["src/b/**"]),
        ],
    )
    run(root, run_id="run-1", worker=noop_worker, now=T0)

    def verifier(packet: HandoffPacket) -> VerificationOutcome:
        status = "failed" if packet.task_id == "task-a" else "passed"
        return VerificationOutcome(task_id=packet.task_id, status=status)

    verify(root, run_id="run-1", verifier=verifier, now=T0)
    assert _task_status(root, "run-1", "task-a") == "completed"  # status unchanged
    assert _task_status(root, "run-1", "task-b") == "verified"

    learn(root, run_id="run-1", now=T0)
    conn = db.connect(root)
    try:
        rows = conn.execute(
            "SELECT pattern, polarity, failure_rate FROM learnings ORDER BY pattern"
        ).fetchall()
        assert [(r["pattern"], r["polarity"], r["failure_rate"]) for r in rows] == [
            ("src/a/**", "negative", 1.0),
            ("src/b/**", "positive", 0.0),
        ]
    finally:
        conn.close()


def test_learn_uses_latest_verification_verdict(tmp_path: Path) -> None:
    """WO-V2b: the LATEST verification verdict per task decides — a task
    that failed verification and then passed re-verification (still
    `completed`, so verifiable again) counts as a success. Both passes
    share the injected timestamp, so the insertion order breaks the tie.
    """
    root = _planned_root(tmp_path)
    run(root, run_id="run-1", worker=noop_worker, now=T0)

    verdicts = iter(["failed", "passed"])

    def verifier(packet: HandoffPacket) -> VerificationOutcome:
        return VerificationOutcome(task_id=packet.task_id, status=next(verdicts))

    verify(root, run_id="run-1", verifier=verifier, now=T0)
    assert _task_status(root, "run-1", "task-a") == "completed"
    verify(root, run_id="run-1", verifier=verifier, now=T0)
    assert _task_status(root, "run-1", "task-a") == "verified"

    learn(root, run_id="run-1", now=T0)
    conn = db.connect(root)
    try:
        row = conn.execute("SELECT polarity, failure_rate FROM learnings").fetchone()
        assert row is not None
        assert (row["polarity"], row["failure_rate"]) == ("positive", 0.0)
    finally:
        conn.close()


# --- status / unlock-stale -----------------------------------------------------------


def test_status_on_fresh_root_creates_nothing(tmp_path: Path) -> None:
    """status is read-only: no .visceral directory is created on a fresh root."""
    root = _repo(tmp_path)
    report = status(root, now=T0)
    assert report.runs == []
    assert report.leases == []
    assert report.verifications == 0
    assert not (root / ".visceral").exists()


def test_status_summarizes_runs_tasks_leases_verifications(tmp_path: Path) -> None:
    """status reflects runs, task states, active leases, verification count."""
    root = _planned_root(tmp_path)
    claim(root, run_id="run-1", task_id="task-a", holder="worker-1", now=T0)
    report = status(root, now=T0)
    assert len(report.runs) == 1
    run_status = report.runs[0]
    assert run_status.run_id == "run-1"
    assert run_status.status == "ready"
    assert [(t.task_id, t.status) for t in run_status.tasks] == [("task-a", "claimed")]
    assert [lease.holder for lease in report.leases] == ["worker-1"]
    checkpoint(root, run_id="run-1", task_id="task-a", status="completed", now=T0)
    verify(root, run_id="run-1", verifier=noop_verifier, now=T0)
    report = status(root, run_id="run-1", now=T0)
    assert report.verifications == 1
    assert report.leases == []  # released at task end
    assert [(t.task_id, t.status) for t in report.runs[0].tasks] == [("task-a", "verified")]
    assert status(root, run_id="nope", now=T0).runs == []


def test_reap_stale_leases_reports_count(tmp_path: Path) -> None:
    """reap_stale_leases reaps expired leases; a fresh root yields 0, no db."""
    root = _repo(tmp_path)
    assert reap_stale_leases(root, now=T0) == 0
    assert not (root / ".visceral").exists()
    # build a real planned root in a subdirectory
    root2 = tmp_path / "repo2"
    root2.mkdir()
    (root2 / ".git").mkdir()
    (root2 / "src").mkdir()
    spec = PlanSpec(run_id="run-2", triage=_triage("lite_swarm"), tasks=[_task("task-a")])
    create_plan(root2, spec, now=T0)
    conn = db.connect(root2)
    try:
        finalize_plan(conn, run_id="run-2", now=T0)
        acquire_lease(
            conn,
            path_pattern="src/**",
            holder="stale",
            run_id="run-2",
            ttl_seconds=-1.0,
            now=T0,
        )
    finally:
        conn.close()
    assert reap_stale_leases(root2, now=T0) == 1
    assert reap_stale_leases(root2, now=T0) == 0
