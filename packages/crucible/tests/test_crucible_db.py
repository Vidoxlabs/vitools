"""Tests for crucible.db (M1 foundation): WAL contract, schema, session layout."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from crucible import db
from crucible.errors import CrucibleError

ALL_TABLES = (
    "sessions",
    "dag_nodes",
    "sources",
    "claims",
    "conflicts",
    "gaps",
    "read_chunks",
    "trials",
    "compressions",
    "search_queries",
    "fetch_attempts",
)


def test_utcnow_iso_fixed_width() -> None:
    """Fixed-width UTC ISO with microseconds: TEXT comparison is chronological."""
    stamp = db.utcnow_iso()
    assert len(stamp) == 32  # 2026-12-28T12:00:00.123456+00:00
    assert stamp.endswith("+00:00")
    assert db.utcnow_iso() >= stamp


def test_ensure_state_dir_creates_gitignore_exclusive(tmp_path: Path) -> None:
    directory = db.ensure_state_dir(tmp_path)
    assert directory == tmp_path / ".crucible"
    gitignore = directory / ".gitignore"
    assert gitignore.is_file()
    content = gitignore.read_text(encoding="utf-8")
    assert "state.db*" in content
    # Ignores ONLY the database files: no broad stars that would hide plans.
    assert content.count("*") == 1


def test_ensure_state_dir_respects_existing_gitignore(tmp_path: Path) -> None:
    directory = db.ensure_state_dir(tmp_path)
    gitignore = directory / ".gitignore"
    gitignore.write_text("operator edited\n", encoding="utf-8")
    db.ensure_state_dir(tmp_path)
    assert gitignore.read_text(encoding="utf-8") == "operator edited\n"


def test_connect_at_applies_pragma_contract(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
        synchronous = conn.execute("PRAGMA synchronous").fetchone()[0]
        assert int(synchronous) == 1  # NORMAL
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert int(foreign_keys) == 1
        busy = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert int(busy) == db.BUSY_TIMEOUT_MS == 5000
        assert conn.row_factory is sqlite3.Row
        # Autocommit mode: isolation_level None (explicit transactions only).
        assert conn.isolation_level is None
    finally:
        conn.close()


def test_connect_at_creates_all_tables_and_stamps_version(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        names = {str(row[0]) for row in rows}
        for table in ALL_TABLES:
            assert table in names, table
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == db.SCHEMA_VERSION
    finally:
        conn.close()


def test_schema_version_and_migrations_pattern() -> None:
    """user_version + MIGRATIONS pattern; v2 (M2) adds search_queries/fetch_attempts."""
    assert db.SCHEMA_VERSION == 2
    assert isinstance(db.MIGRATIONS, dict)
    assert set(db.MIGRATIONS) == {1}
    joined = " ".join(db.MIGRATIONS[1])
    assert "search_queries" in joined
    assert "fetch_attempts" in joined


def test_migration_v1_to_v2_adds_m2_tables(tmp_path: Path) -> None:
    """A v1 database walks MIGRATIONS[1] inside one transaction at connect."""
    path = tmp_path / "state.db"
    conn = db.connect_at(path)
    # Rewind to a genuine v1 shape: drop the M2 tables and stamp version 1.
    conn.execute("DROP TABLE fetch_attempts")
    conn.execute("DROP TABLE search_queries")
    conn.execute("PRAGMA user_version = 1")
    conn.close()
    again = db.connect_at(path)
    try:
        version = again.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == 2
        names = {
            str(row[0])
            for row in again.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert "search_queries" in names
        assert "fetch_attempts" in names
        # The pre-existing v1 tables survived the migration.
        assert "sources" in names
        assert "claims" in names
    finally:
        again.close()


def test_newer_database_used_as_is_forward_compatible(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    conn = db.connect_at(path)
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 5}")
    conn.close()
    again = db.connect_at(path)
    try:
        version = again.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == db.SCHEMA_VERSION + 5
    finally:
        again.close()


def test_write_transaction_commits_and_rolls_back(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES ('s1', ?, ?, ?)",
                (str(tmp_path), db.utcnow_iso(), db.utcnow_iso()),
            )
        count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        assert int(count) == 1
        with pytest.raises(RuntimeError), db.write_transaction(conn):
            conn.execute(
                "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES ('s2', ?, ?, ?)",
                (str(tmp_path), db.utcnow_iso(), db.utcnow_iso()),
            )
            raise RuntimeError("boom")
        count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        assert int(count) == 1  # rolled back
    finally:
        conn.close()


def test_foreign_keys_enforced(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with pytest.raises(sqlite3.IntegrityError), db.write_transaction(conn):
            conn.execute(
                "INSERT INTO claims (claim_id, session_id, source_id, verbatim_quote, "
                "stance, aspect_tag, sha256_lineage_hash, created_at) "
                "VALUES ('c1', 'no-session', 'no-source', 'q', 'supports', 'a', 'h', ?)",
                (db.utcnow_iso(),),
            )
    finally:
        conn.close()


def test_read_chunks_unique_prevents_duplicate_rereads(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        now = db.utcnow_iso()
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES ('s1', ?, ?, ?)",
                (str(tmp_path), now, now),
            )
            conn.execute(
                "INSERT INTO sources (source_id, session_id, sha256, created_at) "
                "VALUES ('src1', 's1', 'abc', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO read_chunks (chunk_id, session_id, agent_id, source_id, "
                "chunk_index, read_at) VALUES ('rc1', 's1', 'agent-1', 'src1', 0, ?)",
                (now,),
            )
        with pytest.raises(sqlite3.IntegrityError), db.write_transaction(conn):
            conn.execute(
                "INSERT INTO read_chunks (chunk_id, session_id, agent_id, source_id, "
                "chunk_index, read_at) VALUES ('rc2', 's1', 'agent-1', 'src1', 0, ?)",
                (db.utcnow_iso(),),
            )
    finally:
        conn.close()


def test_write_file_atomic_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "out.json"
    db.write_file_atomic(target, '{"a": 1}\n')
    assert target.read_text(encoding="utf-8") == '{"a": 1}\n'
    # No temp files left behind.
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_write_file_atomic_bounded_replace_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transient os.replace denial is retried; a persistent one raises."""
    target = tmp_path / "out.json"
    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src: str, dst: str) -> None:
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(13, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    db.write_file_atomic(target, "data\n")
    assert target.read_text(encoding="utf-8") == "data\n"
    assert calls["n"] == 3

    def always_deny(src: str, dst: str) -> None:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", always_deny)
    with pytest.raises(PermissionError):
        db.write_file_atomic(tmp_path / "other.json", "data\n")
    # Temp file cleaned up after the failure.
    assert not (tmp_path / "other.json").exists()


def test_connect_session_creates_layout_and_db(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        session = tmp_path / ".crucible" / "sessions" / "s1"
        assert (session / "state.db").is_file()
        assert (session / "plan.md").is_file()
        assert (session / "findings").is_dir()
        assert (tmp_path / ".crucible" / ".gitignore").is_file()
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        conn.close()


def test_connect_session_rejects_bad_id(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError):
        db.connect_session(tmp_path, "../escape")


def test_gaps_fifo_index_exists(tmp_path: Path) -> None:
    conn = db.connect_at(tmp_path / "state.db")
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='gaps'"
        ).fetchall()
        names = {str(row[0]) for row in rows}
        assert "gaps_fifo_idx" in names
    finally:
        conn.close()


def test_dag_nodes_columns(tmp_path: Path) -> None:
    """dag_nodes carries the spec fields incl. the 4-part worker brief."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(dag_nodes)").fetchall()}
        expected = {
            "node_id",
            "session_id",
            "parent_ids",
            "objective",
            "negative_boundaries",
            "sufficiency_criteria",
            "effort_tier",
            "status",
            "reliability_score",
            "brief_task",
            "brief_context",
            "brief_constraints",
            "brief_deliverable",
            "created_at",
            "updated_at",
        }
        assert expected <= cols
    finally:
        conn.close()
