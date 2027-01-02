"""Tests for visceral.db: connection pragmas, schema, .gitignore, FTS5, transactions."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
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


def test_existing_operator_edited_gitignore_is_respected(tmp_path: Path) -> None:
    """WO-V3b finding 4: an existing .gitignore — including operator-edited
    content — is respected byte-for-byte and connect returns fast; the old
    code stalled ~2s on a read-retry loop and then REWROTE the file."""
    root = tmp_path / "repo"
    state = root / ".visceral"
    state.mkdir(parents=True)
    gitignore = state / ".gitignore"
    operator_content = b"# operator rules\n*.log\n"
    gitignore.write_bytes(operator_content)
    started = time.monotonic()
    db.connect(root).close()
    elapsed = time.monotonic() - started
    assert gitignore.read_bytes() == operator_content
    assert elapsed < 1.0, f"connect stalled {elapsed:.2f}s on an existing .gitignore"


def test_existing_unreadable_gitignore_does_not_fail_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WO-V3b finding 4: an existing-but-unreadable .gitignore (Windows
    indexer/AV lock) must not fail the connect — the old code read-retried
    ~2s and then tried to REWRITE via os.replace, which the same lock
    denies, failing the whole connect. Simulated deterministically on every
    OS: Path.read_text raises OSError and os.replace raises PermissionError."""
    root = tmp_path / "repo"
    state = root / ".visceral"
    state.mkdir(parents=True)
    gitignore = state / ".gitignore"
    operator_content = b"# operator rules\n*.log\n"
    gitignore.write_bytes(operator_content)

    def raising_read_text(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError("simulated indexer/AV lock")

    def denied_replace(src: str, dst: str) -> None:
        raise PermissionError(13, "Access is denied", dst)

    monkeypatch.setattr(Path, "read_text", raising_read_text)
    monkeypatch.setattr(os, "replace", denied_replace)
    started = time.monotonic()
    db.connect(root).close()
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"connect stalled {elapsed:.2f}s on an unreadable .gitignore"
    assert gitignore.read_bytes() == operator_content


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
    later = "2100-01-01T00:00:00.000000+00:00"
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


def test_ensure_state_dir_creates_gitignore_without_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression (windows-latest CI): racing first-connects failed with
    PermissionError(13, 'Access is denied') because every connect ran
    os.replace onto the same .gitignore and Windows denies concurrent
    replaces of one destination. Simulate that denial deterministically on
    every OS: os.replace always raises PermissionError. Creating a MISSING
    .gitignore must not need os.replace at all (exclusive create)."""
    calls: list[tuple[str, str]] = []

    def denied_replace(src: str, dst: str) -> None:
        calls.append((src, dst))
        raise PermissionError(13, "Access is denied", dst)

    monkeypatch.setattr(os, "replace", denied_replace)
    root = tmp_path / "repo"
    db.ensure_state_dir(root)
    gitignore = db.state_dir(root) / db.GITIGNORE_FILENAME
    assert gitignore.read_text(encoding="utf-8") == db.GITIGNORE_CONTENT
    assert calls == [], f"os.replace must not be needed to create a missing .gitignore: {calls}"


def test_ensure_state_dir_concurrent_first_connects_under_replace_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """8 threads x 10 fresh roots under unconditional replace denial: the
    exclusive-create path lets exactly one writer create the .gitignore and
    the rest verify content, so no os.replace is ever attempted."""

    def denied_replace(src: str, dst: str) -> None:
        raise PermissionError(13, "Access is denied", dst)

    monkeypatch.setattr(os, "replace", denied_replace)
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker(root: Path) -> None:
        try:
            db.ensure_state_dir(root)
        except Exception as exc:  # captured; asserted below
            with lock:
                errors.append(exc)

    for iteration in range(10):
        root = tmp_path / f"repo-{iteration}"
        threads = [threading.Thread(target=worker, args=(root,)) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert all(not thread.is_alive() for thread in threads), "a worker thread hung"
        assert errors == [], f"iteration {iteration}: {errors}"
        gitignore = db.state_dir(root) / db.GITIGNORE_FILENAME
        assert gitignore.read_text(encoding="utf-8") == db.GITIGNORE_CONTENT


def test_write_file_atomic_retries_transient_replace_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """write_file_atomic must ride out transient Windows replace denials
    (bounded retry) instead of failing the whole write."""
    real_replace = os.replace
    attempts = 0

    def flaky_replace(src: str, dst: str) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise PermissionError(13, "Access is denied", dst)
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    target = tmp_path / "out.txt"
    db.write_file_atomic(target, "payload\n")
    assert target.read_text(encoding="utf-8") == "payload\n"
    assert attempts == 3


def test_write_file_atomic_gives_up_after_bounded_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A permanently denied replace must raise after a BOUNDED number of
    attempts (never hang, never retry forever)."""
    attempts = 0

    def denied_replace(src: str, dst: str) -> None:
        nonlocal attempts
        attempts += 1
        raise PermissionError(13, "Access is denied", dst)

    monkeypatch.setattr(os, "replace", denied_replace)
    with pytest.raises(PermissionError):
        db.write_file_atomic(tmp_path / "out.txt", "payload\n")
    assert 1 < attempts <= 10, f"retry bound not respected: {attempts} attempts"
