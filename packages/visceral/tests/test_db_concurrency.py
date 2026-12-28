"""Concurrency proof for the Visceral lease store (WO-V0 gate).

An 8-worker barrier race against a real file database in ``tmp_path``, one
sqlite3 connection per worker thread:

- 4 contenders overlapping on ``src/auth/**`` -> EXACTLY 1 lease winner
- 4 contenders on disjoint ``src/mod0/**`` .. ``src/mod3/**`` -> 4 winners
- an expired lease is reaped atomically and re-acquirable under a 2-worker race
- ZERO SQLITE_BUSY / "database is locked" errors across all workers
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from visceral import db, leases


def _race(
    root: Path,
    barrier: threading.Barrier,
    work: Callable[[int, sqlite3.Connection], None],
    count: int,
) -> list[Exception]:
    """Run ``count`` threads that wait on ``barrier`` then run ``work``; return errors."""
    errors: list[Exception] = []
    lock = threading.Lock()

    def runner(index: int) -> None:
        conn = db.connect(root)
        try:
            barrier.wait(timeout=60)
            work(index, conn)
        except Exception as exc:  # captured here; asserted on by the caller
            with lock:
                errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert all(not thread.is_alive() for thread in threads), "a worker thread hung"
    return errors


def _assert_no_busy(errors: list[Exception]) -> None:
    """Fail loudly on any SQLITE_BUSY / lock error, then on any other error."""
    busy = [
        exc
        for exc in errors
        if isinstance(exc, sqlite3.OperationalError)
        and ("locked" in str(exc) or "busy" in str(exc).lower())
    ]
    assert not busy, f"SQLITE_BUSY/lock errors across workers: {busy}"
    assert errors == [], f"unexpected worker errors: {errors}"


def test_eight_worker_barrier_race(tmp_path: Path) -> None:
    """4 overlapping contenders -> 1 winner; 4 disjoint contenders -> 4 winners."""
    root = tmp_path / "repo"
    db.connect(root).close()  # initialize the schema before the race
    barrier = threading.Barrier(8)
    winners: list[str] = []
    winners_lock = threading.Lock()

    def work(index: int, conn: sqlite3.Connection) -> None:
        pattern = "src/auth/**" if index < 4 else f"src/mod{index - 4}/**"
        try:
            lease = leases.acquire_lease(
                conn,
                path_pattern=pattern,
                holder=f"agent-{index}",
                run_id="run-race",
                task_id=f"task-{index}",
                ttl_seconds=300,
            )
        except leases.LeaseConflictError:
            return  # expected loser
        with winners_lock:
            winners.append(f"{pattern}::{lease.holder}")

    errors = _race(root, barrier, work, 8)
    _assert_no_busy(errors)

    auth_winners = [w for w in winners if w.startswith("src/auth/**")]
    mod_winners = [w for w in winners if w.startswith("src/mod")]
    assert len(auth_winners) == 1, f"expected EXACTLY 1 src/auth/** winner, got {auth_winners}"
    assert len(mod_winners) == 4, f"expected 4 disjoint winners, got {mod_winners}"

    conn = db.connect(root)
    try:
        active = leases.list_active_leases(conn)
    finally:
        conn.close()
    assert len(active) == 5, f"expected 5 stored leases, got {len(active)}"


def test_expired_lease_reaped_atomically_and_reacquirable(tmp_path: Path) -> None:
    """A 2-worker race on an expired lease: the winner reaps it inside its transaction."""
    root = tmp_path / "repo"
    conn = db.connect(root)
    try:
        long_ago = datetime.now(UTC) - timedelta(hours=1)
        leases.acquire_lease(
            conn,
            path_pattern="src/auth/**",
            holder="stale-agent",
            run_id="run-old",
            ttl_seconds=60,
            now=long_ago,
        )
    finally:
        conn.close()

    barrier = threading.Barrier(2)
    winners: list[str] = []
    winners_lock = threading.Lock()

    def work(index: int, conn: sqlite3.Connection) -> None:
        try:
            lease = leases.acquire_lease(
                conn,
                path_pattern="src/auth/**",
                holder=f"agent-{index}",
                run_id="run-new",
                ttl_seconds=300,
            )
        except leases.LeaseConflictError:
            return
        with winners_lock:
            winners.append(lease.holder)

    errors = _race(root, barrier, work, 2)
    _assert_no_busy(errors)
    assert len(winners) == 1, f"expected exactly 1 re-acquirer, got {winners}"

    conn = db.connect(root)
    try:
        holders = {lease.holder for lease in leases.list_active_leases(conn)}
        stored = conn.execute("SELECT COUNT(*) FROM leases").fetchone()
    finally:
        conn.close()
    assert holders == {winners[0]}, f"stale lease not reaped atomically: {holders}"
    assert stored is not None and stored[0] == 1


def test_disjoint_workers_all_win_under_write_contention(tmp_path: Path) -> None:
    """8 workers on 8 disjoint patterns all win with zero lock errors."""
    root = tmp_path / "repo"
    db.connect(root).close()
    barrier = threading.Barrier(8)
    winners: list[str] = []
    winners_lock = threading.Lock()

    def work(index: int, conn: sqlite3.Connection) -> None:
        lease = leases.acquire_lease(
            conn,
            path_pattern=f"src/solo{index}/**",
            holder=f"agent-{index}",
            run_id="run-race",
            ttl_seconds=300,
        )
        with winners_lock:
            winners.append(lease.holder)

    errors = _race(root, barrier, work, 8)
    _assert_no_busy(errors)
    assert sorted(winners) == [f"agent-{i}" for i in range(8)]


def test_concurrent_fresh_connect_initializes_schema(tmp_path: Path) -> None:
    """8 threads connecting to a fresh root concurrently all succeed."""
    root = tmp_path / "repo"
    barrier = threading.Barrier(8)
    errors: list[Exception] = []
    lock = threading.Lock()

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=60)
            conn = db.connect(root)
            conn.close()
        except Exception as exc:  # captured; asserted below
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert all(not thread.is_alive() for thread in threads), "a worker thread hung"
    _assert_no_busy(errors)

    conn = db.connect(root)
    try:
        row = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()
        assert row is not None and row[0] >= 9
    finally:
        conn.close()


def test_concurrent_fresh_connect_race_is_deterministic(tmp_path: Path) -> None:
    """Repeat the fresh-connect race 15x: regression guard for the
    busy_timeout-after-journal_mode pragma-order flake (a concurrent
    first-connect used to fail intermittently with 'database is locked'
    because the WAL switch ran with the default zero busy timeout)."""
    for iteration in range(15):
        root = tmp_path / f"repo-{iteration}"
        barrier = threading.Barrier(8)
        errors: list[Exception] = []
        lock = threading.Lock()

        def runner(
            index: int,
            barrier: threading.Barrier = barrier,
            root: Path = root,
            lock: threading.Lock = lock,
            errors: list[Exception] = errors,
        ) -> None:
            try:
                barrier.wait(timeout=60)
                conn = db.connect(root)
                conn.close()
            except Exception as exc:  # captured; asserted below
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=runner, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        assert all(not thread.is_alive() for thread in threads), "a worker thread hung"
        _assert_no_busy(errors)
