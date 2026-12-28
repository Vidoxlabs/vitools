"""Concurrency proof for the WO-V1b orchestrator claim path.

Thread races against a real file database in ``tmp_path`` (one orchestrator
call per thread, each opening its own connection):

- N threads claiming the SAME task -> EXACTLY 1 winner; losers get clean
  VisceralError domain errors (lease conflict / task state), never
  tracebacks or SQLITE_BUSY.
- N threads claiming DIFFERENT tasks with overlapping patterns -> EXACTLY
  1 lease winner.

Mirror of tests/test_db_concurrency.py at the orchestrator layer.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from visceral import db
from visceral.errors import VisceralError
from visceral.orchestrator import claim
from visceral.planner import PlanSpec, TaskSpec, create_plan, finalize_plan
from visceral.triage import assess_complexity

T0_KINDS = ("VISCERAL_LEASE_CONFLICT", "VISCERAL_TASK_STATE")


def _planned_root(tmp_path: Path, tasks: list[TaskSpec]) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "src").mkdir()
    triage = assess_complexity(estimated_files=9, cross_module=2, ambiguity_level=1, risk_level=0)
    create_plan(root, PlanSpec(run_id="run-race", triage=triage, tasks=tasks))
    conn = db.connect(root)
    try:
        finalize_plan(conn, run_id="run-race")
    finally:
        conn.close()
    return root


def _race(count: int, work: object) -> list[object]:
    """Run ``count`` threads on a barrier; return (result, error) per thread."""
    barrier = threading.Barrier(count)
    outcomes: list[tuple[str, object]] = []
    lock = threading.Lock()

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=60)
            result = work(index)
            with lock:
                outcomes.append(("ok", result))
        except Exception as exc:  # captured; asserted on by the caller
            with lock:
                outcomes.append(("error", exc))

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert all(not thread.is_alive() for thread in threads), "a worker thread hung"
    return outcomes


def _assert_no_busy(outcomes: list[object]) -> None:
    """Fail loudly on any SQLITE_BUSY / lock error, then on unexpected errors."""
    errors = [outcome for kind, outcome in outcomes if kind == "error"]
    busy = [
        exc
        for exc in errors
        if isinstance(exc, sqlite3.OperationalError)
        and ("locked" in str(exc) or "busy" in str(exc).lower())
    ]
    assert not busy, f"SQLITE_BUSY/lock errors across workers: {busy}"
    for exc in errors:
        assert isinstance(exc, VisceralError), f"non-domain error leaked: {exc!r}"
        assert exc.code in T0_KINDS, f"unexpected domain code: {exc.code}"


def test_concurrent_claims_same_task_one_winner(tmp_path: Path) -> None:
    """8 threads claim one task: exactly 1 succeeds, 7 clean domain errors."""
    root = _planned_root(tmp_path, [TaskSpec(task_id="task-a", title="A", patterns=["src/**"])])

    def work(index: int) -> object:
        return claim(root, run_id="run-race", task_id="task-a", holder=f"worker-{index}")

    outcomes = _race(8, work)
    _assert_no_busy(outcomes)
    winners = [outcome for kind, outcome in outcomes if kind == "ok"]
    assert len(winners) == 1
    conn = db.connect(root)
    try:
        leases = conn.execute("SELECT holder FROM leases").fetchall()
        assert len(leases) == 1
        row = conn.execute(
            "SELECT status, assignee FROM tasks WHERE run_id = 'run-race' AND task_id = 'task-a'"
        ).fetchone()
        assert row["status"] == "claimed"
        assert row["assignee"] == str(leases[0]["holder"])
    finally:
        conn.close()


def test_concurrent_claims_overlapping_patterns_one_lease_winner(tmp_path: Path) -> None:
    """4 threads claim 4 different tasks sharing one pattern: 1 lease winner."""
    tasks = [TaskSpec(task_id=f"task-{i}", title=f"T{i}", patterns=["src/**"]) for i in range(4)]
    root = _planned_root(tmp_path, tasks)

    def work(index: int) -> object:
        return claim(root, run_id="run-race", task_id=f"task-{index}", holder=f"worker-{index}")

    outcomes = _race(4, work)
    _assert_no_busy(outcomes)
    winners = [outcome for kind, outcome in outcomes if kind == "ok"]
    assert len(winners) == 1
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 1
    finally:
        conn.close()


def test_concurrent_claims_disjoint_patterns_all_win(tmp_path: Path) -> None:
    """4 threads claim 4 tasks with disjoint patterns: all 4 succeed."""
    tasks = [
        TaskSpec(task_id=f"task-{i}", title=f"T{i}", patterns=[f"src/mod{i}/**"]) for i in range(4)
    ]
    root = _planned_root(tmp_path, tasks)

    def work(index: int) -> object:
        return claim(root, run_id="run-race", task_id=f"task-{index}", holder=f"worker-{index}")

    outcomes = _race(4, work)
    _assert_no_busy(outcomes)
    winners = [outcome for kind, outcome in outcomes if kind == "ok"]
    assert len(winners) == 4
    conn = db.connect(root)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM leases").fetchone()["n"] == 4
    finally:
        conn.close()
