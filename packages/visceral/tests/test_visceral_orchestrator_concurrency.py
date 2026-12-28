"""Concurrency proof for the WO-V1b orchestrator claim path.

Thread races against a real file database in ``tmp_path`` (one orchestrator
call per thread, each opening its own connection):

- N threads claiming the SAME task -> EXACTLY 1 winner; losers get clean
  VisceralError domain errors (lease conflict / task state), never
  tracebacks or SQLITE_BUSY.
- N threads claiming DIFFERENT tasks with overlapping patterns -> EXACTLY
  1 lease winner.
- WO-V3c finding 5: a re-plan racing an in-flight claim never leaves the
  task claimed without its leases (deterministic interleaving seams).

Mirror of tests/test_db_concurrency.py at the orchestrator layer.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest
from visceral import db, leases
from visceral.errors import VisceralError
from visceral.orchestrator import claim, plan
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


# --- WO-V3c finding 5: re-plan racing an in-flight claim -----------------------


def _replan(root: Path, run_id: str = "run-race") -> None:
    """Re-plan an existing run through the orchestrator plan wrapper."""
    plan(
        root,
        run_id=run_id,
        tasks=[TaskSpec(task_id="task-a", title="A", patterns=["src/**"])],
        estimated_files=9,
        cross_module=2,
        ambiguity_level=1,
        risk_level=0,
    )


def _task_status_and_lease_count(root: Path, run_id: str, task_id: str) -> tuple[str, int]:
    """Read the task's status and the run's lease count from a fresh connection."""
    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT status FROM tasks WHERE run_id = ? AND task_id = ?", (run_id, task_id)
        ).fetchone()
        assert row is not None
        lease_count = int(
            conn.execute("SELECT COUNT(*) AS n FROM leases WHERE run_id = ?", (run_id,)).fetchone()[
                "n"
            ]
        )
        return str(row["status"]), lease_count
    finally:
        conn.close()


def test_replan_between_claim_steps_never_leaves_claimed_without_leases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WO-V3c finding 5 (review comment 5069863706): a re-plan landing
    between claim's lease acquisition and its ``pending -> claimed`` status
    update used to leave the task CLAIMED WITH ZERO LEASES — the re-plan
    deleted the just-committed lease rows and re-inserted the task as
    ``pending``, so the later status update still matched and claim
    reported success with no remaining exclusive leases.

    The seam pauses claim at its next ``db.write_transaction`` call (the
    patch replaces the attribute on the ``visceral.db`` module, which
    orchestrator/planner look up at call time; ``visceral.leases`` holds
    its own direct import, so pre-fix lease acquisitions are NOT paused):
    pre-fix that call is the separate status-update transaction with the
    leases already committed; post-fix it is the single atomic claim
    transaction. The main thread then runs a full re-plan and resumes
    claim. Invariant: never claimed-without-leases."""
    root = _planned_root(tmp_path, [TaskSpec(task_id="task-a", title="A", patterns=["src/**"])])
    real_write_transaction = db.write_transaction
    claim_thread_ident: list[int] = []
    claim_paused = threading.Event()
    resume_claim = threading.Event()

    @contextmanager
    def pausing_write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
        if claim_thread_ident and threading.get_ident() == claim_thread_ident[0]:
            claim_paused.set()
            assert resume_claim.wait(timeout=60), "timed out waiting to resume claim"
        with real_write_transaction(conn):
            yield conn

    monkeypatch.setattr(db, "write_transaction", pausing_write_transaction)

    outcomes: list[tuple[str, object]] = []

    def claimant() -> None:
        claim_thread_ident.append(threading.get_ident())
        try:
            result = claim(root, run_id="run-race", task_id="task-a", holder="worker-1")
            outcomes.append(("ok", result))
        except Exception as exc:  # captured; asserted on below
            outcomes.append(("error", exc))

    thread = threading.Thread(target=claimant)
    thread.start()
    assert claim_paused.wait(timeout=60), "claim never reached the pause seam"
    _replan(root)  # lands while claim is paused
    resume_claim.set()
    thread.join(timeout=60)
    assert not thread.is_alive(), "claim thread hung"

    final_status, lease_count = _task_status_and_lease_count(root, "run-race", "task-a")
    kind, payload = outcomes[0]
    assert not (final_status == "claimed" and lease_count == 0), (
        f"TORN STATE: task claimed with zero leases after the re-plan interleaving "
        f"(claim outcome: {kind} {payload!r}; status={final_status!r}, leases={lease_count})"
    )
    if kind == "ok":
        # Claim reported success: it either claimed the fresh re-planned
        # task WITH its leases, or a later re-plan wiped the completed
        # claim as a clean slate (WO-V3b finding-2 semantics).
        assert (final_status == "claimed" and lease_count >= 1) or (
            final_status == "pending" and lease_count == 0
        ), f"unexpected post-claim state: status={final_status!r}, leases={lease_count}"
    else:
        assert isinstance(payload, VisceralError), f"non-domain error leaked: {payload!r}"


def test_replan_blocks_while_atomic_claim_holds_the_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WO-V3c: with claim atomic (ONE ``BEGIN IMMEDIATE`` covering every
    pattern lease plus the status update), a re-plan that starts while
    claim is paused INSIDE its transaction — after the lease insert —
    cannot land in the middle: it blocks at ``BEGIN IMMEDIATE`` until
    claim commits, then wipes the completed claim as a clean slate.

    Asserts (a) the re-plan genuinely cannot finish while claim holds the
    write lock, (b) claim succeeds, (c) the final state is the clean-slate
    outcome (re-plan landed entirely after claim), and (d) the
    never-claimed-without-leases invariant."""
    root = _planned_root(tmp_path, [TaskSpec(task_id="task-a", title="A", patterns=["src/**"])])
    real_acquire = leases.acquire_lease_in_transaction
    lease_inserted = threading.Event()
    resume_claim = threading.Event()

    def pausing_acquire(
        conn: sqlite3.Connection,
        *,
        path_pattern: str,
        holder: str,
        run_id: str,
        task_id: str | None = None,
        ttl_seconds: float = 300.0,
        now: datetime | None = None,
        lease_id: str | None = None,
    ) -> leases.Lease:
        lease = real_acquire(
            conn,
            path_pattern=path_pattern,
            holder=holder,
            run_id=run_id,
            task_id=task_id,
            ttl_seconds=ttl_seconds,
            now=now,
            lease_id=lease_id,
        )
        lease_inserted.set()
        assert resume_claim.wait(timeout=60), "timed out waiting to resume claim"
        return lease

    monkeypatch.setattr(leases, "acquire_lease_in_transaction", pausing_acquire)

    outcomes: list[tuple[str, object]] = []

    def claimant() -> None:
        try:
            result = claim(root, run_id="run-race", task_id="task-a", holder="worker-1")
            outcomes.append(("ok", result))
        except Exception as exc:  # captured; asserted on below
            outcomes.append(("error", exc))

    thread = threading.Thread(target=claimant)
    thread.start()
    assert lease_inserted.wait(timeout=60), "claim never reached the in-transaction seam"

    replan_finished = threading.Event()
    replan_errors: list[Exception] = []

    def replaner() -> None:
        try:
            _replan(root)
        except Exception as exc:  # captured; asserted on below
            replan_errors.append(exc)
        finally:
            replan_finished.set()

    replan_thread = threading.Thread(target=replaner)
    replan_thread.start()
    # Claim holds the write lock inside its transaction, so the re-plan
    # cannot possibly finish yet — it is blocked at BEGIN IMMEDIATE.
    assert not replan_finished.wait(timeout=1.0), (
        "re-plan completed while claim held the write lock inside its transaction"
    )
    resume_claim.set()
    thread.join(timeout=60)
    replan_thread.join(timeout=60)
    assert not thread.is_alive(), "claim thread hung"
    assert not replan_thread.is_alive(), "re-plan thread hung"
    assert not replan_errors, f"re-plan failed: {replan_errors!r}"
    assert outcomes[0][0] == "ok", f"claim failed: {outcomes[0]!r}"

    # The re-plan was blocked until claim committed, so it landed entirely
    # AFTER the claim: clean slate (fresh pending task, no leases).
    final_status, lease_count = _task_status_and_lease_count(root, "run-race", "task-a")
    assert not (final_status == "claimed" and lease_count == 0), (
        f"TORN STATE: task claimed with zero leases (status={final_status!r}, "
        f"leases={lease_count})"
    )
    assert final_status == "pending" and lease_count == 0, (
        f"expected the clean-slate outcome (re-plan after claim), got "
        f"status={final_status!r}, leases={lease_count}"
    )
