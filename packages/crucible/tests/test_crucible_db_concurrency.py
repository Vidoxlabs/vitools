"""Concurrency proof for the Crucible state store (M1 gate).

An 8-worker barrier race against a real file database in ``tmp_path``, one
sqlite3 connection per worker thread:

- concurrent FRESH connects all initialize the schema exactly once with zero
  SQLITE_BUSY / "database is locked" errors (busy_timeout BEFORE WAL + the
  bounded connect retry);
- 8 concurrent writers each insert a row inside one ``BEGIN IMMEDIATE``
  write transaction -> all 8 rows land, zero lock errors (writers serialize
  at BEGIN instead of deadlocking on a deferred upgrade);
- concurrent first-connects of the session layout never tear the
  exclusive-create ``.gitignore``.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from crucible import db


def _race(
    work: Callable[[int], None],
    count: int,
) -> list[Exception]:
    """Run ``count`` threads that wait on a barrier then run ``work``."""
    barrier = threading.Barrier(count)
    errors: list[Exception] = []
    lock = threading.Lock()

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=60)
            work(index)
        except Exception as exc:  # captured here; asserted on by the caller
            with lock:
                errors.append(exc)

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


def test_concurrent_fresh_connect_initializes_schema(tmp_path: Path) -> None:
    """8 threads connect to a fresh db simultaneously: all succeed."""
    path = tmp_path / "state.db"

    def work(index: int) -> None:
        conn = db.connect_at(path)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            assert int(version) == db.SCHEMA_VERSION
        finally:
            conn.close()

    errors = _race(work, 8)
    _assert_no_busy(errors)


def test_concurrent_writers_serialize_at_begin_immediate(tmp_path: Path) -> None:
    """8 concurrent BEGIN IMMEDIATE writers: all rows land, zero lock errors."""
    path = tmp_path / "state.db"
    db.connect_at(path).close()  # initialize before the race

    def work(index: int) -> None:
        conn = db.connect_at(path)
        try:
            now = db.utcnow_iso()
            with db.write_transaction(conn):
                conn.execute(
                    "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (f"s{index}", str(tmp_path), now, now),
                )
        finally:
            conn.close()

    errors = _race(work, 8)
    _assert_no_busy(errors)
    conn = db.connect_at(path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        assert int(count) == 8
    finally:
        conn.close()


def test_concurrent_fresh_session_connect_no_tear(tmp_path: Path) -> None:
    """8 threads connect_session on a fresh root: layout + gitignore intact."""
    root = tmp_path / "repo"
    root.mkdir()

    def work(index: int) -> None:
        conn = db.connect_session(root, "shared-session")
        conn.close()

    errors = _race(work, 8)
    _assert_no_busy(errors)
    gitignore = root / ".crucible" / ".gitignore"
    assert gitignore.is_file()
    assert "state.db*" in gitignore.read_text(encoding="utf-8")
    session = root / ".crucible" / "sessions" / "shared-session"
    assert (session / "state.db").is_file()
    assert (session / "plan.md").is_file()


def test_concurrent_chunk_rereads_never_double_count(tmp_path: Path) -> None:
    """8 threads re-read one chunk as ONE agent: exactly one tracker row.

    Proves the INSERT OR IGNORE duplicate policy is race-safe under
    BEGIN IMMEDIATE serialization: the agent's summed tokens count the
    chunk exactly once no matter how many concurrent re-reads race.
    """
    from crucible.corpus import agent_tokens_read, chunk_id_for, chunk_read, index_source_text
    from crucible.sources import SourceInput, register_sources

    root = tmp_path / "repo"
    root.mkdir()
    conn = db.connect_session(root, "s1")
    try:
        source_id = register_sources(
            conn, root, "s1", [SourceInput(key="https://a.example/x", url="https://a.example/x")]
        )[0]
        chunks = index_source_text(conn, "s1", source_id, "only one chunk here.")
        assert len(chunks) == 1
        chunk_id = chunk_id_for(source_id, 0)
        expected_tokens = chunks[0].token_count
    finally:
        conn.close()

    def work(index: int) -> None:
        worker = db.connect_session(root, "s1")
        try:
            chunk_read(worker, "s1", chunk_id, agent_id="shared-agent")
        finally:
            worker.close()

    errors = _race(work, 8)
    _assert_no_busy(errors)

    conn = db.connect_session(root, "s1")
    try:
        rows = conn.execute(
            "SELECT COUNT(*) FROM read_chunks WHERE session_id = 's1' AND agent_id = 'shared-agent'"
        ).fetchone()
        assert int(rows[0]) == 1  # exactly ONE tracker row despite 8 racing reads
        assert agent_tokens_read(conn, "s1", "shared-agent") == expected_tokens  # counted once
    finally:
        conn.close()
