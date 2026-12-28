"""Tests for visceral.db: connection pragmas, schema, .gitignore, FTS5, transactions."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
from visceral import db

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$")


def _insert_run(conn: sqlite3.Connection, run_id: str = "run-1") -> None:
    conn.execute(
        "INSERT INTO runs (run_id, repo_root, mode, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, "/repo", "swarm", "running", db.utcnow_iso(), db.utcnow_iso()),
    )


def test_connect_creates_state_dir_and_db(tmp_path: Path) -> None:
    """connect(root) creates <root>/.visceral/state.db."""
    root = tmp_path / "repo"
    conn = db.connect(root)
    try:
        assert (root / ".visceral" / "state.db").is_file()
    finally:
        conn.close()


def test_gitignore_ignores_only_db_files(tmp_path: Path) -> None:
    """.gitignore ignores state.db* only; plans/*.md and learnings.jsonl stay trackable."""
    root = tmp_path / "repo"
    conn = db.connect(root)
    conn.close()
    content = (root / ".visceral" / ".gitignore").read_text(encoding="utf-8")
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    ignore_lines = [line for line in lines if not line.startswith("#")]
    assert ignore_lines, "expected at least one ignore rule"
    for line in ignore_lines:
        assert line.startswith("state.db"), f"unexpected ignore rule: {line!r}"
    assert "plans" not in content
    assert "jsonl" not in content
    assert ".md" not in content


def test_gitignore_write_is_idempotent(tmp_path: Path) -> None:
    """Re-connecting does not duplicate or alter the .gitignore."""
    root = tmp_path / "repo"
    db.connect(root).close()
    first = (root / ".visceral" / ".gitignore").read_bytes()
    db.connect(root).close()
    second = (root / ".visceral" / ".gitignore").read_bytes()
    assert first == second


def test_connection_pragmas(tmp_path: Path) -> None:
    """WAL journal mode, synchronous=NORMAL, foreign_keys=ON, busy_timeout=5000."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        conn.close()


def test_schema_tables_exist(tmp_path: Path) -> None:
    """All eight relational tables plus the learnings_fts FTS5 table are created."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        ).fetchall()
        names = {row[0] for row in rows}
        expected = {
            "runs",
            "recon_findings",
            "tasks",
            "plan_critiques",
            "leases",
            "verifications",
            "events",
            "learnings",
            "learnings_fts",
        }
        assert expected <= names, f"missing tables: {expected - names}"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


def test_connect_at_creates_parent_dirs(tmp_path: Path) -> None:
    """connect_at creates missing parent directories for the db path."""
    db_path = tmp_path / "a" / "b" / "state.db"
    conn = db.connect_at(db_path)
    conn.close()
    assert db_path.is_file()


def test_schema_survives_reconnect(tmp_path: Path) -> None:
    """Re-connecting is idempotent and preserves data."""
    db_path = tmp_path / "state.db"
    conn = db.connect_at(db_path)
    with db.write_transaction(conn):
        _insert_run(conn)
    conn.close()
    conn = db.connect_at(db_path)
    try:
        row = conn.execute("SELECT run_id FROM runs").fetchone()
        assert row is not None and row[0] == "run-1"
    finally:
        conn.close()


def test_write_transaction_commit(tmp_path: Path) -> None:
    """A write_transaction block commits on clean exit."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with db.write_transaction(conn):
            _insert_run(conn)
        row = conn.execute("SELECT COUNT(*) FROM runs").fetchone()
        assert row is not None and row[0] == 1
    finally:
        conn.close()


def test_write_transaction_rollback(tmp_path: Path) -> None:
    """An exception inside write_transaction rolls back every write."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with pytest.raises(RuntimeError, match="boom"), db.write_transaction(conn):
            _insert_run(conn)
            raise RuntimeError("boom")
        row = conn.execute("SELECT COUNT(*) FROM runs").fetchone()
        assert row is not None and row[0] == 0
    finally:
        conn.close()


def test_foreign_keys_enforced(tmp_path: Path) -> None:
    """foreign_keys=ON rejects child rows with unknown run_id."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with pytest.raises(sqlite3.IntegrityError), db.write_transaction(conn):
            conn.execute(
                "INSERT INTO recon_findings "
                "(finding_id, run_id, kind, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("f-1", "no-such-run", "note", "summary", db.utcnow_iso()),
            )
    finally:
        conn.close()


def test_utcnow_iso_fixed_width_utc() -> None:
    """Timestamps are fixed-width UTC ISO-8601 so TEXT comparison is chronological."""
    stamp = db.utcnow_iso()
    assert TS_RE.fullmatch(stamp) is not None
    earlier = "2026-01-01T00:00:00.000000+00:00"
    later = "2027-01-01T00:00:00.000000+00:00"
    assert earlier < stamp < later


def test_fts5_bm25_match_smoke(tmp_path: Path) -> None:
    """learnings_fts is an FTS5 external-content table over learnings (BM25 rank)."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO learnings (learning_id, pattern, polarity, confidence, "
                "failure_rate, sample_count, note, created_at, last_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "l-1",
                    "src/auth/**",
                    "negative",
                    0.9,
                    0.5,
                    4,
                    "lease lease lease lease lease conflict",
                    db.utcnow_iso(),
                    db.utcnow_iso(),
                ),
            )
            conn.execute(
                "INSERT INTO learnings (learning_id, pattern, polarity, confidence, "
                "failure_rate, sample_count, note, created_at, last_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "l-2",
                    "src/mod0/**",
                    "positive",
                    0.8,
                    0.1,
                    9,
                    "lease ok",
                    db.utcnow_iso(),
                    db.utcnow_iso(),
                ),
            )
        rows = conn.execute(
            "SELECT pattern FROM learnings_fts WHERE learnings_fts MATCH ? ORDER BY rank",
            ("lease",),
        ).fetchall()
        patterns = [row[0] for row in rows]
        assert sorted(patterns) == ["src/auth/**", "src/mod0/**"]
        # BM25: the note with the higher term frequency ranks first.
        assert patterns[0] == "src/auth/**"
        # No match for an absent term.
        empty = conn.execute(
            "SELECT pattern FROM learnings_fts WHERE learnings_fts MATCH ?", ("zebra",)
        ).fetchall()
        assert empty == []
    finally:
        conn.close()


def test_fts5_triggers_stay_in_sync(tmp_path: Path) -> None:
    """UPDATE and DELETE on learnings propagate to learnings_fts via triggers."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO learnings (learning_id, pattern, polarity, confidence, "
                "failure_rate, sample_count, note, created_at, last_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "l-1",
                    "src/a/**",
                    "negative",
                    0.5,
                    0.5,
                    1,
                    "alpha",
                    db.utcnow_iso(),
                    db.utcnow_iso(),
                ),
            )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM learnings_fts WHERE learnings_fts MATCH ?", ("alpha",)
            ).fetchone()[0]
            == 1
        )
        with db.write_transaction(conn):
            conn.execute("UPDATE learnings SET note = ? WHERE learning_id = ?", ("beta", "l-1"))
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM learnings_fts WHERE learnings_fts MATCH ?", ("alpha",)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM learnings_fts WHERE learnings_fts MATCH ?", ("beta",)
            ).fetchone()[0]
            == 1
        )
        with db.write_transaction(conn):
            conn.execute("DELETE FROM learnings WHERE learning_id = ?", ("l-1",))
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM learnings_fts WHERE learnings_fts MATCH ?", ("beta",)
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()
