"""Tests for visceral.leases: acquire/release, expiry reaping, atomicity."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from visceral import db, leases

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _conn(tmp_path: Path) -> sqlite3.Connection:
    return db.connect_at(tmp_path / "state.db")


def test_acquire_and_release(tmp_path: Path) -> None:
    """A lease is acquired with expiry in the future and releases cleanly."""
    conn = _conn(tmp_path)
    try:
        lease = leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="agent-1",
            run_id="run-1",
            task_id="task-1",
            ttl_seconds=60,
            now=T0,
        )
        assert lease.path_pattern == "src/auth/**"
        assert lease.holder == "agent-1"
        assert lease.run_id == "run-1"
        assert lease.task_id == "task-1"
        assert lease.acquired_at < lease.expires_at
        active = leases.list_active_leases(conn, now=T0 + timedelta(seconds=30))
        assert [item.lease_id for item in active] == [lease.lease_id]
        assert leases.release_lease(conn, lease_id=lease.lease_id) is True
        assert leases.list_active_leases(conn, now=T0) == []
        assert leases.release_lease(conn, lease_id=lease.lease_id) is False
    finally:
        conn.close()


def test_acquire_default_task_id_and_lease_id(tmp_path: Path) -> None:
    """task_id defaults to None; lease_id is generated when not passed."""
    conn = _conn(tmp_path)
    try:
        lease = leases.acquire_lease(conn, path_pattern="src/a/**", holder="h", run_id="r", now=T0)
        assert lease.task_id is None
        assert lease.lease_id
        explicit = leases.acquire_lease(
            conn,
            path_pattern="src/b/**",
            holder="h",
            run_id="r",
            lease_id="lease-fixed",
            now=T0,
        )
        assert explicit.lease_id == "lease-fixed"
    finally:
        conn.close()


def test_overlapping_acquire_conflicts(tmp_path: Path) -> None:
    """A second overlapping lease raises LeaseConflictError naming the conflict."""
    conn = _conn(tmp_path)
    try:
        leases.acquire_lease(
            conn, path_pattern="src/auth/**", holder="agent-1", run_id="run-1", now=T0
        )
        with pytest.raises(leases.LeaseConflictError) as excinfo:
            leases.acquire_lease(
                conn, path_pattern="src/auth/**", holder="agent-2", run_id="run-1", now=T0
            )
        assert excinfo.value.path_pattern == "src/auth/**"
        assert excinfo.value.holder == "agent-2"
        assert ("src/auth/**", "agent-1") in excinfo.value.conflicts
        # A wider pattern also conflicts with the narrower active lease.
        with pytest.raises(leases.LeaseConflictError):
            leases.acquire_lease(
                conn, path_pattern="src/**", holder="agent-3", run_id="run-1", now=T0
            )
        # The conflicting acquire wrote nothing.
        assert len(leases.list_active_leases(conn, now=T0)) == 1
    finally:
        conn.close()


def test_disjoint_acquires_succeed(tmp_path: Path) -> None:
    """Disjoint patterns do not conflict."""
    conn = _conn(tmp_path)
    try:
        for index in range(4):
            leases.acquire_lease(
                conn,
                path_pattern=f"src/mod{index}/**",
                holder=f"agent-{index}",
                run_id="run-1",
                now=T0,
            )
        assert len(leases.list_active_leases(conn, now=T0)) == 4
    finally:
        conn.close()


def test_expiry_reaping_is_deterministic(tmp_path: Path) -> None:
    """reap_expired_leases removes exactly the leases expired at the given time."""
    conn = _conn(tmp_path)
    try:
        leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="agent-1",
            run_id="run-1",
            ttl_seconds=60,
            now=T0,
        )
        assert leases.reap_expired_leases(conn, now=T0 + timedelta(seconds=30)) == 0
        assert len(leases.list_active_leases(conn, now=T0 + timedelta(seconds=30))) == 1
        assert leases.reap_expired_leases(conn, now=T0 + timedelta(seconds=61)) == 1
        assert leases.list_active_leases(conn, now=T0 + timedelta(seconds=61)) == []
    finally:
        conn.close()


def test_expired_lease_is_reacquirable(tmp_path: Path) -> None:
    """Acquire reaps the expired lease inside its transaction and succeeds."""
    conn = _conn(tmp_path)
    try:
        stale = leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="stale-agent",
            run_id="run-old",
            ttl_seconds=60,
            now=T0,
        )
        fresh = leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="fresh-agent",
            run_id="run-new",
            ttl_seconds=300,
            now=T0 + timedelta(seconds=120),
        )
        assert fresh.holder == "fresh-agent"
        active = leases.list_active_leases(conn, now=T0 + timedelta(seconds=120))
        assert [item.lease_id for item in active] == [fresh.lease_id]
        # The stale row is gone, not just filtered.
        row = conn.execute(
            "SELECT COUNT(*) FROM leases WHERE lease_id = ?", (stale.lease_id,)
        ).fetchone()
        assert row is not None and row[0] == 0
    finally:
        conn.close()


def test_reap_rolls_back_when_acquire_conflicts(tmp_path: Path) -> None:
    """Reaping happens INSIDE the acquire transaction: a conflict rolls it back."""
    conn = _conn(tmp_path)
    try:
        leases.acquire_lease(
            conn,
            path_pattern="src/**",
            holder="agent-active",
            run_id="run-1",
            ttl_seconds=3600,
            now=T0,
        )
        # White-box: plant an already-expired lease row for another holder.
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO leases (lease_id, path_pattern, holder, run_id, task_id, "
                "acquired_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "lease-stale",
                    "src/auth/**",
                    "agent-stale",
                    "run-old",
                    None,
                    "2025-12-31T00:00:00.000000+00:00",
                    "2025-12-31T00:10:00.000000+00:00",
                ),
            )
        with pytest.raises(leases.LeaseConflictError):
            leases.acquire_lease(
                conn,
                path_pattern="src/auth/**",
                holder="agent-new",
                run_id="run-2",
                now=T0,
            )
        # The reap was rolled back with the failed acquire: the stale row remains.
        row = conn.execute(
            "SELECT COUNT(*) FROM leases WHERE lease_id = ?", ("lease-stale",)
        ).fetchone()
        assert row is not None and row[0] == 1
        assert len(leases.list_active_leases(conn, now=T0)) == 1
    finally:
        conn.close()


def test_naive_now_rejected(tmp_path: Path) -> None:
    """A naive (tz-unaware) ``now`` is rejected instead of silently assumed."""
    conn = _conn(tmp_path)
    try:
        with pytest.raises(ValueError, match="tz-aware"):
            leases.acquire_lease(
                conn,
                path_pattern="src/a/**",
                holder="h",
                run_id="r",
                now=datetime(2026, 1, 1, 12, 0, 0),
            )
    finally:
        conn.close()


def test_list_active_excludes_expired(tmp_path: Path) -> None:
    """list_active_leases filters by expiry at the given time without deleting."""
    conn = _conn(tmp_path)
    try:
        leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="agent-1",
            run_id="run-1",
            ttl_seconds=60,
            now=T0,
        )
        assert leases.list_active_leases(conn, now=T0 + timedelta(seconds=30)) != []
        assert leases.list_active_leases(conn, now=T0 + timedelta(seconds=120)) == []
        # Filtering did not reap: the row is still stored.
        row = conn.execute("SELECT COUNT(*) FROM leases").fetchone()
        assert row is not None and row[0] == 1
    finally:
        conn.close()


def test_same_identity_reacquire_is_not_a_conflict(tmp_path: Path) -> None:
    """WO-V3b finding 1: re-acquiring under the SAME (run_id, task_id,
    holder) is self re-acquisition, not a conflict — so one task's
    self-overlapping patterns (``src/**`` plus ``src/auth/login.py``) all
    acquire cleanly and a same-identity re-claim is idempotent."""
    conn = _conn(tmp_path)
    try:
        first = leases.acquire_lease(
            conn,
            path_pattern="src/**",
            holder="worker-1",
            run_id="run-1",
            task_id="task-a",
            now=T0,
        )
        overlap = leases.acquire_lease(
            conn,
            path_pattern="src/auth/login.py",
            holder="worker-1",
            run_id="run-1",
            task_id="task-a",
            now=T0,
        )
        assert overlap.lease_id != first.lease_id
        again = leases.acquire_lease(
            conn,
            path_pattern="src/**",
            holder="worker-1",
            run_id="run-1",
            task_id="task-a",
            now=T0,
        )
        assert again.lease_id not in {first.lease_id, overlap.lease_id}
        assert len(leases.list_active_leases(conn, now=T0)) == 3
    finally:
        conn.close()


def test_different_task_holder_or_run_still_conflicts(tmp_path: Path) -> None:
    """WO-V3b finding 1: the self-exclusion is exact — any different
    task_id, holder, or run_id still conflicts on overlap."""
    conn = _conn(tmp_path)
    try:
        leases.acquire_lease(
            conn,
            path_pattern="src/**",
            holder="worker-1",
            run_id="run-1",
            task_id="task-a",
            now=T0,
        )
        # Same holder + run, DIFFERENT task: still a conflict.
        with pytest.raises(leases.LeaseConflictError):
            leases.acquire_lease(
                conn,
                path_pattern="src/auth/**",
                holder="worker-1",
                run_id="run-1",
                task_id="task-b",
                now=T0,
            )
        # Same task + run, DIFFERENT holder: still a conflict.
        with pytest.raises(leases.LeaseConflictError):
            leases.acquire_lease(
                conn,
                path_pattern="src/auth/**",
                holder="worker-2",
                run_id="run-1",
                task_id="task-a",
                now=T0,
            )
        # Same holder + task, DIFFERENT run: still a conflict.
        with pytest.raises(leases.LeaseConflictError):
            leases.acquire_lease(
                conn,
                path_pattern="src/auth/**",
                holder="worker-1",
                run_id="run-2",
                task_id="task-a",
                now=T0,
            )
        # The conflicting acquires wrote nothing.
        assert len(leases.list_active_leases(conn, now=T0)) == 1
    finally:
        conn.close()
