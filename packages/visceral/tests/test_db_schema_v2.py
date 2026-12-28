"""Tests for the deliberate WO-V1a schema bump v1 -> v2 in visceral.db.

v2 adds two columns the WO-V1a planner requires:
- ``plan_critiques.resolved_at TEXT`` (NULL = unresolved blocker critique)
- ``tasks.meta_json TEXT NOT NULL DEFAULT '{}'`` (Worker Handoff Packet JSON)

Fresh databases get both columns from SCHEMA_STATEMENTS; databases stamped
``user_version = 1`` are migrated in place via ``MIGRATIONS`` inside one
write transaction, preserving existing rows.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from visceral import db

TS = "2026-01-01T00:00:00.000000+00:00"


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    """Column names of ``table`` via PRAGMA table_info."""
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _make_v1_db(db_path: Path) -> None:
    """Build a database stamped user_version=1 with the WO-V0 column shapes."""
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            """CREATE TABLE tasks (
                run_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL,
                wave INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                assignee TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, task_id)
            )"""
        )
        raw.execute(
            """CREATE TABLE plan_critiques (
                critique_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                task_id TEXT,
                critic TEXT NOT NULL,
                verdict TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )"""
        )
        raw.execute(
            "INSERT INTO tasks (run_id, task_id, title, wave, status, created_at, updated_at)"
            " VALUES ('r1', 't1', 'Task', 0, 'pending', ?, ?)",
            (TS, TS),
        )
        raw.execute(
            "INSERT INTO plan_critiques"
            " (critique_id, run_id, task_id, critic, verdict, created_at)"
            " VALUES ('c1', 'r1', 't1', 'red-team', 'blocker', ?)",
            (TS,),
        )
        raw.execute("PRAGMA user_version = 1")
        raw.commit()
    finally:
        raw.close()


def test_schema_version_is_two() -> None:
    """WO-V1a deliberately bumped the schema to version 2."""
    assert db.SCHEMA_VERSION == 2


def test_fresh_db_has_v2_columns(tmp_path: Path) -> None:
    """A fresh database carries resolved_at and meta_json plus user_version=2."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "resolved_at" in _column_names(conn, "plan_critiques")
        assert "meta_json" in _column_names(conn, "tasks")
    finally:
        conn.close()


def test_v1_database_migrates_preserving_rows(tmp_path: Path) -> None:
    """A user_version=1 database gains the v2 columns in place; rows survive."""
    db_path = tmp_path / "state.db"
    _make_v1_db(db_path)
    conn = db.connect_at(db_path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "resolved_at" in _column_names(conn, "plan_critiques")
        assert "meta_json" in _column_names(conn, "tasks")
        critique = conn.execute(
            "SELECT verdict, resolved_at FROM plan_critiques WHERE critique_id = 'c1'"
        ).fetchone()
        assert critique is not None
        assert critique["verdict"] == "blocker"
        assert critique["resolved_at"] is None
        task = conn.execute(
            "SELECT title, meta_json FROM tasks WHERE task_id = 't1'"
        ).fetchone()
        assert task is not None
        assert task["title"] == "Task"
        assert task["meta_json"] == "{}"
    finally:
        conn.close()


def test_migration_is_idempotent_on_reconnect(tmp_path: Path) -> None:
    """Re-connecting a migrated database never re-applies or fails."""
    db_path = tmp_path / "state.db"
    _make_v1_db(db_path)
    db.connect_at(db_path).close()
    conn = db.connect_at(db_path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        count = conn.execute("SELECT COUNT(*) FROM plan_critiques").fetchone()
        assert count is not None and count[0] == 1
    finally:
        conn.close()


def test_v2_columns_are_writable(tmp_path: Path) -> None:
    """The new columns accept writes inside write_transaction."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO runs (run_id, repo_root, mode, status, created_at, updated_at)"
                " VALUES ('r1', '/repo', 'full_swarm', 'planning', ?, ?)",
                (TS, TS),
            )
            conn.execute(
                "INSERT INTO tasks"
                " (run_id, task_id, title, wave, status, created_at, updated_at, meta_json)"
                " VALUES ('r1', 't1', 'T', 0, 'pending', ?, ?, ?)",
                (TS, TS, '{"handoff": true}'),
            )
            conn.execute(
                "INSERT INTO plan_critiques"
                " (critique_id, run_id, task_id, critic, verdict, detail_json,"
                " created_at, resolved_at)"
                " VALUES ('c1', 'r1', 't1', 'red-team', 'blocker', '{}', ?, NULL)",
                (TS,),
            )
            conn.execute(
                "UPDATE plan_critiques SET resolved_at = ? WHERE critique_id = 'c1'", (TS,)
            )
        task = conn.execute("SELECT meta_json FROM tasks WHERE task_id = 't1'").fetchone()
        assert task is not None and task["meta_json"] == '{"handoff": true}'
        critique = conn.execute(
            "SELECT resolved_at FROM plan_critiques WHERE critique_id = 'c1'"
        ).fetchone()
        assert critique is not None and critique["resolved_at"] == TS
    finally:
        conn.close()
