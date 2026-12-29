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
    "corpus_chunks",
    "corpus_chunks_fts",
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
    """user_version + MIGRATIONS pattern; v4 (M4) adds the trial tables."""
    assert db.SCHEMA_VERSION == 4
    assert isinstance(db.MIGRATIONS, dict)
    assert set(db.MIGRATIONS) == {1, 2, 3}
    joined_v2 = " ".join(db.MIGRATIONS[1])
    assert "search_queries" in joined_v2
    assert "fetch_attempts" in joined_v2
    joined_v3 = " ".join(db.MIGRATIONS[2])
    assert "corpus_chunks" in joined_v3
    assert "fts5" in joined_v3
    assert "token_count" in joined_v3
    joined_v4 = " ".join(db.MIGRATIONS[3])
    assert "trial_nodes" in joined_v4
    assert "trial_events" in joined_v4


def test_migration_v2_to_v3_adds_corpus_tables_and_preserves_rows(tmp_path: Path) -> None:
    """A genuine v2 database walks MIGRATIONS[2] (+ later steps); rows survive.

    Builds the v2 shape by hand (read_chunks WITHOUT token_count, no corpus
    tables), stamps user_version=2, then connects: the migration must add
    corpus_chunks + the FTS5 virtual table + triggers + the read_chunks
    token_count column, keep every pre-existing row, and be idempotent on
    reconnect.
    """
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, root TEXT NOT NULL, "
        "objective TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active', "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "meta_json TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute(
        "CREATE TABLE sources (source_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE, "
        "url TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '', "
        "modality TEXT NOT NULL DEFAULT 'web', "
        "domain_authority_tier TEXT NOT NULL DEFAULT 'C', "
        "citation_count INTEGER NOT NULL DEFAULT 0, published_at TEXT, "
        "local_path TEXT, sha256 TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE read_chunks (chunk_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE, "
        "agent_id TEXT NOT NULL, source_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, "
        "sha256 TEXT NOT NULL DEFAULT '', read_at TEXT NOT NULL, "
        "UNIQUE (session_id, agent_id, source_id, chunk_index))"
    )
    conn.execute(
        "INSERT INTO sessions (session_id, root, created_at, updated_at) "
        "VALUES ('s1', '/root', 't0', 't0')"
    )
    conn.execute(
        "INSERT INTO sources (source_id, session_id, sha256, created_at) "
        "VALUES ('src1', 's1', 'abc', 't0')"
    )
    conn.execute(
        "INSERT INTO read_chunks (chunk_id, session_id, agent_id, source_id, "
        "chunk_index, read_at) VALUES ('rc1', 's1', 'agent-1', 'src1', 0, 't0')"
    )
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()

    again = db.connect_at(path)
    try:
        version = again.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == db.SCHEMA_VERSION
        names = {
            str(row[0])
            for row in again.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')"
            ).fetchall()
        }
        assert "corpus_chunks" in names
        assert "corpus_chunks_fts" in names
        assert "corpus_chunks_ai" in names
        assert "corpus_chunks_ad" in names
        assert "corpus_chunks_au" in names
        cols = {str(row[1]) for row in again.execute("PRAGMA table_info(read_chunks)")}
        assert "token_count" in cols
        # Every pre-existing row survived the migration.
        assert again.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
        assert again.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
        row = again.execute(
            "SELECT chunk_id, token_count FROM read_chunks WHERE chunk_id = 'rc1'"
        ).fetchone()
        assert row is not None
        assert str(row[0]) == "rc1"
        assert int(row[1]) == 0  # ADD COLUMN default backfills existing rows
    finally:
        again.close()
    # Reconnect is a no-op (idempotent): same version, rows intact.
    third = db.connect_at(path)
    try:
        assert int(third.execute("PRAGMA user_version").fetchone()[0]) == db.SCHEMA_VERSION
        assert third.execute("SELECT COUNT(*) FROM read_chunks").fetchone()[0] == 1
    finally:
        third.close()


def test_migration_v1_to_v3_walks_both_steps(tmp_path: Path) -> None:
    """A hand-built v1 database walks MIGRATIONS[1] then [2] (+ later) at connect.

    The v1 shape is built by hand (no M2/M3 tables, read_chunks WITHOUT
    token_count) because rewinding a fresh v3 database by dropping columns
    is not portable; stamping user_version=1 must make connect apply both
    migration steps inside one transaction each, preserving rows.
    """
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, root TEXT NOT NULL, "
        "objective TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active', "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "meta_json TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute(
        "CREATE TABLE sources (source_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE, "
        "url TEXT NOT NULL DEFAULT '', doi TEXT NOT NULL DEFAULT '', "
        "modality TEXT NOT NULL DEFAULT 'web', "
        "domain_authority_tier TEXT NOT NULL DEFAULT 'C', "
        "citation_count INTEGER NOT NULL DEFAULT 0, published_at TEXT, "
        "local_path TEXT, sha256 TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE read_chunks (chunk_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE, "
        "agent_id TEXT NOT NULL, source_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, "
        "sha256 TEXT NOT NULL DEFAULT '', read_at TEXT NOT NULL, "
        "UNIQUE (session_id, agent_id, source_id, chunk_index))"
    )
    conn.execute(
        "INSERT INTO sessions (session_id, root, created_at, updated_at) "
        "VALUES ('s1', '/root', 't0', 't0')"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    again = db.connect_at(path)
    try:
        version = again.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == db.SCHEMA_VERSION
        names = {
            str(row[0])
            for row in again.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert "search_queries" in names
        assert "fetch_attempts" in names
        assert "corpus_chunks" in names
        assert "corpus_chunks_fts" in names
        cols = {str(row[1]) for row in again.execute("PRAGMA table_info(read_chunks)")}
        assert "token_count" in cols
        # The pre-existing v1 rows survived both migration steps.
        assert again.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
        assert "sources" in names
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
        # M5b: the create primitive also inserts the sessions row (explicit
        # init is the only creation path; every other command requires it).
        row = conn.execute("SELECT session_id FROM sessions WHERE session_id = 's1'").fetchone()
        assert row is not None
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


def test_corpus_chunks_fts_triggers_stay_in_sync(tmp_path: Path) -> None:
    """Schema v3: FTS5 external-content triggers mirror corpus_chunks writes."""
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
                "INSERT INTO corpus_chunks (chunk_id, session_id, source_id, "
                "chunk_index, token_count, text, sha256, created_at) VALUES "
                "('chk1', 's1', 'src1', 0, 5, 'def foo_bar() returns HTTP 429', 'h', ?)",
                (now,),
            )
        rows = conn.execute(
            "SELECT c.chunk_id FROM corpus_chunks_fts "
            "JOIN corpus_chunks c ON c.rowid = corpus_chunks_fts.rowid "
            "WHERE corpus_chunks_fts MATCH ?",
            ('"foo_bar()"',),
        ).fetchall()
        assert [str(row[0]) for row in rows] == ["chk1"]
        with db.write_transaction(conn):
            conn.execute("DELETE FROM corpus_chunks WHERE chunk_id = 'chk1'")
        rows = conn.execute(
            "SELECT c.chunk_id FROM corpus_chunks_fts "
            "JOIN corpus_chunks c ON c.rowid = corpus_chunks_fts.rowid "
            "WHERE corpus_chunks_fts MATCH ?",
            ('"foo_bar()"',),
        ).fetchall()
        assert rows == []
    finally:
        conn.close()


def test_read_chunks_token_count_column_defaults_zero(tmp_path: Path) -> None:
    """Schema v3 adds read_chunks.token_count (M3 Context Tracker accounting)."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(read_chunks)")}
        assert "token_count" in cols
        now = db.utcnow_iso()
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES ('s1', ?, ?, ?)",
                (str(tmp_path), now, now),
            )
            conn.execute(
                "INSERT INTO read_chunks (chunk_id, session_id, agent_id, source_id, "
                "chunk_index, read_at) VALUES ('rc1', 's1', 'a1', 'src1', 0, ?)",
                (now,),
            )
        row = conn.execute("SELECT token_count FROM read_chunks WHERE chunk_id = 'rc1'").fetchone()
        assert int(row[0]) == 0
    finally:
        conn.close()


# --- M4: schema v4 (trial_nodes BFTS tree state + trial_events transitions) ---


def test_schema_version_and_migrations_pattern_m4() -> None:
    """user_version + MIGRATIONS pattern; v4 (M4) adds the trial tables."""
    assert db.SCHEMA_VERSION == 4
    assert set(db.MIGRATIONS) == {1, 2, 3}
    joined_v4 = " ".join(db.MIGRATIONS[3])
    assert "trial_nodes" in joined_v4
    assert "trial_events" in joined_v4


def test_migration_v3_to_v4_adds_trial_tables_and_preserves_rows(tmp_path: Path) -> None:
    """A genuine v3 database walks MIGRATIONS[3]; existing rows survive.

    Builds the v3 shape by hand (all M1-M3 tables, NO trial_nodes /
    trial_events), stamps user_version=3, then connects: the migration must
    add trial_nodes + trial_events (+ indexes), keep every pre-existing row
    (including trials rows), and be idempotent on reconnect.
    """
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, root TEXT NOT NULL, "
        "objective TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active', "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "meta_json TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute(
        "CREATE TABLE trials (trial_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE, "
        "node_id TEXT, technique TEXT NOT NULL, "
        "sandbox_provider TEXT NOT NULL DEFAULT '', "
        "status TEXT NOT NULL DEFAULT 'pending', "
        "config_json TEXT NOT NULL DEFAULT '{}', "
        "result_json TEXT NOT NULL DEFAULT '{}', "
        "created_at TEXT NOT NULL, finished_at TEXT)"
    )
    conn.execute(
        "INSERT INTO sessions (session_id, root, created_at, updated_at) "
        "VALUES ('s1', '/root', 't0', 't0')"
    )
    conn.execute(
        "INSERT INTO trials (trial_id, session_id, technique, status, created_at) "
        "VALUES ('tr1', 's1', 'exec-script', 'pending', 't0')"
    )
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()

    again = db.connect_at(path)
    try:
        version = again.execute("PRAGMA user_version").fetchone()[0]
        assert int(version) == 4
        names = {
            str(row[0])
            for row in again.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')"
            ).fetchall()
        }
        assert "trial_nodes" in names
        assert "trial_events" in names
        node_cols = {str(row[1]) for row in again.execute("PRAGMA table_info(trial_nodes)")}
        assert {
            "node_id",
            "trial_id",
            "session_id",
            "parent_id",
            "stage",
            "status",
            "metrics_json",
            "debug_depth",
            "created_at",
            "updated_at",
        } <= node_cols
        event_cols = {str(row[1]) for row in again.execute("PRAGMA table_info(trial_events)")}
        assert {
            "event_id",
            "trial_id",
            "session_id",
            "from_status",
            "to_status",
            "detail_json",
            "created_at",
        } <= event_cols
        # Every pre-existing row survived the migration.
        assert again.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
        row = again.execute(
            "SELECT trial_id, technique, status FROM trials WHERE trial_id = 'tr1'"
        ).fetchone()
        assert row is not None
        assert (str(row[0]), str(row[1]), str(row[2])) == ("tr1", "exec-script", "pending")
    finally:
        again.close()
    # Reconnect is a no-op (idempotent): same version, rows intact.
    third = db.connect_at(path)
    try:
        assert int(third.execute("PRAGMA user_version").fetchone()[0]) == 4
        assert third.execute("SELECT COUNT(*) FROM trials").fetchone()[0] == 1
    finally:
        third.close()


def test_fresh_database_has_trial_tables(tmp_path: Path) -> None:
    """A fresh v4 database creates trial_nodes + trial_events directly."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 4
        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "trial_nodes" in names
        assert "trial_events" in names
    finally:
        conn.close()
