"""Embedded stdlib sqlite3 state store for Visceral (WO-V0 foundation).

Visceral is zero-daemon: every harness subagent opens the same database
file directly. All coordination state lives under ``<root>/.visceral/``
where ``root`` is the canonical coordination root resolved by
:mod:`visceral.paths` (main checkouts and linked worktrees share it):

- ``state.db``   — the sqlite3 database (WAL mode, so readers never block
  writers and many subagents can hold read snapshots concurrently).
- ``.gitignore`` — auto-written, ignoring ONLY the database files
  (``state.db*``: the db itself plus ``-wal``/``-shm``/``-journal``
  sidecars) so ``plans/*.md`` and ``learnings.jsonl`` stay trackable.

Connection contract (every connection from :func:`connect` /
:func:`connect_at`): ``journal_mode=WAL``, ``synchronous=NORMAL``,
``foreign_keys=ON``, ``busy_timeout=5000`` ms, autocommit mode
(``isolation_level=None``) with EXPLICIT ``BEGIN IMMEDIATE`` for every
write transaction via :func:`write_transaction`. ``BEGIN IMMEDIATE``
takes the write lock up front, so concurrent writers serialize at BEGIN
(waiting up to ``busy_timeout``) instead of deadlocking on a deferred
read-to-write upgrade — this is what makes the lease race in
``tests/test_db_concurrency.py`` produce exactly one winner with zero
SQLITE_BUSY errors. Connections carry ``row_factory=sqlite3.Row``.

Timestamp contract: every ``*_at`` / ``ts`` column stores fixed-width UTC
ISO-8601 with microseconds (``utcnow_iso()``), so TEXT comparison is
chronological and lease expiry needs no parsing.

Schema (WO-V1 builds on these tables; the vocabularies for ``mode``/
``status``/``kind``/``verdict``/``polarity`` are defined by WO-V1a/V1b —
see :mod:`visceral.planner` and :mod:`visceral.learning`):

- ``runs(run_id PK, repo_root, mode, status, created_at, updated_at,
  meta_json)`` — one row per swarm run; ``repo_root`` is the canonical
  coordination root, ``meta_json`` carries free-form run metadata
  (WO-V1a stores the triage result and plan-file path there).
- ``tasks(run_id FK->runs ON DELETE CASCADE, task_id, title, wave,
  status, assignee, created_at, updated_at, meta_json, PK(run_id,
  task_id))`` — planned work items; ``wave`` orders execution waves,
  ``assignee`` names the holding subagent, and ``meta_json`` (added in
  schema v2) carries the per-task Worker Handoff Packet JSON
  (``visceral.planner.HandoffPacket``).
- ``recon_findings(finding_id PK, run_id FK->runs CASCADE, kind, path,
  summary, detail_json, created_at)`` — reconnaissance output feeding
  planning; ``path`` is a repo-relative file path when applicable.
- ``plan_critiques(critique_id PK, run_id FK->runs CASCADE, task_id,
  critic, verdict, detail_json, created_at, resolved_at)`` — critic
  reviews of the plan; ``task_id`` is logical (no FK) so critiques can
  target not-yet-inserted tasks. WO-V1a defines ``verdict`` as the
  severity class ``blocker``/``warning``/``info`` and uses
  ``resolved_at`` (added in schema v2; NULL = unresolved) to record
  blocker resolution for the fail-closed finalize gate.
- ``leases(lease_id PK, path_pattern, holder, run_id, task_id,
  acquired_at, expires_at)`` — file-pattern leases; deliberately NO FK to
  ``runs`` so external holders can lease before a run row exists and
  lease rows survive run cleanup. See :mod:`visceral.leases`.
- ``verifications(verification_id PK, run_id FK->runs CASCADE, task_id,
  verifier, status, evidence_json, created_at)`` — verification outcomes
  backing task completion claims.
- ``events(event_id INTEGER PK AUTOINCREMENT, run_id, ts, kind,
  payload_json)`` — append-only run event log; no FK so events can
  outlive run rows. Indexed on ``(run_id, ts)``.
- ``learnings(learning_id PK, pattern, polarity, confidence,
  failure_rate, sample_count, note, created_at, last_seen)`` — learned
  pattern-level heuristics (e.g. "leases on ``src/auth/**`` conflict
  often"); ``polarity`` is ``positive``/``negative``,
  ``confidence``/``failure_rate`` are REAL in [0, 1].
- ``learnings_fts`` — FTS5 external-content virtual table over
  ``learnings(pattern, note)`` (BM25 ranking via ``ORDER BY rank``),
  kept in sync by the ``learnings_ai``/``learnings_ad``/``learnings_au``
  triggers, so keyword search over learnings needs no application-side
  index maintenance.
- ``provider_state(provider_id PK, vendor, window_started_at,
  window_requests, cooldown_until, consecutive_failures, last_exit_code,
  last_error, meta_json, updated_at)`` — per-provider rolling 5-hour
  request window, rate-limit cooldown, and consecutive-failure ledger
  (added in schema v3; see :mod:`visceral.providers`).

All runtime SQL lives in this package (``SCHEMA_STATEMENTS`` below):
standalone ``uvx --from git+...#subdirectory=packages/visceral`` installs
must never depend on repo-root ``schemas/``.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

#: Name of the per-root coordination state directory.
STATE_DIR_NAME = ".visceral"

#: Name of the sqlite3 database file inside the state directory.
DB_FILENAME = "state.db"

#: Name of the auto-written ignore file inside the state directory.
GITIGNORE_FILENAME = ".gitignore"

#: Current schema version, stored in ``PRAGMA user_version``.
SCHEMA_VERSION = 3

_PROVIDER_STATE_DDL = """CREATE TABLE IF NOT EXISTS provider_state (
        provider_id TEXT PRIMARY KEY,
        vendor TEXT NOT NULL,
        window_started_at TEXT,
        window_requests INTEGER NOT NULL DEFAULT 0,
        cooldown_until TEXT,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_exit_code INTEGER,
        last_error TEXT NOT NULL DEFAULT '',
        meta_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    )"""

#: Incremental migrations keyed by the version being upgraded FROM. Each
#: entry holds the statements that bring a database from version N to
#: N+1; they run inside ONE write transaction at connect time (see
#: :func:`_apply_schema`). Fresh databases (version 0) skip migrations
#: entirely: SCHEMA_STATEMENTS already describes the latest shape.
#:
#: v1 -> v2 (WO-V1a): plan_critiques gains ``resolved_at`` (NULL while a
#: critique is unresolved) and tasks gains ``meta_json`` (Worker Handoff
#: Packet JSON persisted by visceral.planner).
#: v2 -> v3: adds ``provider_state`` for rolling quota windows, rate-limit
#: cooldowns, and provider failure tracking (visceral.providers).
MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        "ALTER TABLE plan_critiques ADD COLUMN resolved_at TEXT",
        "ALTER TABLE tasks ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'",
    ),
    2: (_PROVIDER_STATE_DDL,),
}

#: ``busy_timeout`` pragma value in milliseconds (owner contract: 5000).
BUSY_TIMEOUT_MS = 5000

#: Bounded retry for residual "database is locked" errors during connect
#: (WAL-switch contention that even a busy timeout cannot wait out).
_CONNECT_LOCK_RETRY_ATTEMPTS = 5
_CONNECT_LOCK_RETRY_DELAY_SECONDS = 0.025

#: Bounded retry for transient OS replace denials in write_file_atomic
#: (Windows denies concurrent replaces of one destination).
_ATOMIC_WRITE_RETRY_ATTEMPTS = 5
_ATOMIC_WRITE_RETRY_DELAY_SECONDS = 0.025

#: Ignore rules for the state directory: database files only.
GITIGNORE_CONTENT = "# Visceral local coordination state: database files only.\nstate.db*\n"

#: Every DDL statement of the schema, in dependency order. Idempotent
#: (``IF NOT EXISTS`` everywhere) so reconnects are no-ops.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        repo_root TEXT NOT NULL,
        mode TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}'
    )""",
    """CREATE TABLE IF NOT EXISTS tasks (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        title TEXT NOT NULL,
        wave INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        assignee TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (run_id, task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS recon_findings (
        finding_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        path TEXT,
        summary TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS plan_critiques (
        critique_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT,
        critic TEXT NOT NULL,
        verdict TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        resolved_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS leases (
        lease_id TEXT PRIMARY KEY,
        path_pattern TEXT NOT NULL,
        holder TEXT NOT NULL,
        run_id TEXT NOT NULL,
        task_id TEXT,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS leases_expires_at_idx ON leases(expires_at)""",
    """CREATE TABLE IF NOT EXISTS verifications (
        verification_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        task_id TEXT,
        verifier TEXT NOT NULL,
        status TEXT NOT NULL,
        evidence_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        ts TEXT NOT NULL,
        kind TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}'
    )""",
    """CREATE INDEX IF NOT EXISTS events_run_ts_idx ON events(run_id, ts)""",
    """CREATE TABLE IF NOT EXISTS learnings (
        learning_id TEXT PRIMARY KEY,
        pattern TEXT NOT NULL,
        polarity TEXT NOT NULL,
        confidence REAL NOT NULL,
        failure_rate REAL NOT NULL,
        sample_count INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        last_seen TEXT NOT NULL
    )""",
    """CREATE VIRTUAL TABLE IF NOT EXISTS learnings_fts USING fts5(
        pattern,
        note,
        content='learnings',
        content_rowid='rowid'
    )""",
    """CREATE TRIGGER IF NOT EXISTS learnings_ai AFTER INSERT ON learnings BEGIN
        INSERT INTO learnings_fts(rowid, pattern, note)
        VALUES (new.rowid, new.pattern, new.note);
    END""",
    """CREATE TRIGGER IF NOT EXISTS learnings_ad AFTER DELETE ON learnings BEGIN
        INSERT INTO learnings_fts(learnings_fts, rowid, pattern, note)
        VALUES ('delete', old.rowid, old.pattern, old.note);
    END""",
    """CREATE TRIGGER IF NOT EXISTS learnings_au AFTER UPDATE ON learnings BEGIN
        INSERT INTO learnings_fts(learnings_fts, rowid, pattern, note)
        VALUES ('delete', old.rowid, old.pattern, old.note);
        INSERT INTO learnings_fts(rowid, pattern, note)
        VALUES (new.rowid, new.pattern, new.note);
    END""",
    _PROVIDER_STATE_DDL,
)


def utcnow_iso() -> str:
    """Current UTC time as fixed-width ISO-8601 (microseconds, ``+00:00``).

    Every timestamp Visceral stores uses this format, so TEXT comparison
    is chronological (fixed width, single timezone designator).
    """
    return datetime.now(UTC).isoformat(timespec="microseconds")


def state_dir(root: Path) -> Path:
    """Return ``<root>/.visceral`` without creating it."""
    return root / STATE_DIR_NAME


def state_db_path(root: Path) -> Path:
    """Return ``<root>/.visceral/state.db`` without creating it."""
    return state_dir(root) / DB_FILENAME


def ensure_state_dir(root: Path) -> Path:
    """Create ``<root>/.visceral`` and its ``.gitignore`` when missing.

    The ``.gitignore`` ignores only the database files (``state.db*``) so
    plans and learnings files stay trackable. Creation uses EXCLUSIVE
    create (``open "x"``) rather than temp-file + rename: exactly one
    racing first-connect creates the file and the others respect the
    existing file (never read back, stalled on, or rewritten), so no
    ``os.replace`` onto an existing destination is ever attempted in the
    common path. That matters on Windows, which denies concurrent
    replaces of one destination with ``PermissionError(13,
    'Access is denied')`` (observed on windows-latest CI when 8 threads
    connected to a fresh root simultaneously).
    """
    directory = state_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    _ensure_gitignore(directory / GITIGNORE_FILENAME)
    return directory


def _ensure_gitignore(gitignore: Path) -> None:
    """Create ``.gitignore`` exactly once; an existing file is respected.

    Exclusive creation (``open "x"``) means no replace-onto-existing in the
    common path, which is what keeps concurrent first-connects safe on
    Windows (which denies concurrent replaces of one destination). A losing
    racer gets ``FileExistsError`` and returns IMMEDIATELY: an existing
    .gitignore — including operator-edited content — is never read back,
    stalled on, or rewritten (WO-V3b review finding 4). The old
    verify-and-rewrite fallback is dropped deliberately: GITIGNORE_CONTENT
    is a single ~60-byte write, so a crashed writer's partial file is
    cosmetic, and operator-respecting behavior wins (trade-off recorded in
    docs/decisions.md).
    """
    try:
        with gitignore.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(GITIGNORE_CONTENT)
    except FileExistsError:
        return


def write_file_atomic(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` via a temp file + atomic rename.

    Public so WO-V1 modules (planner plan documents, learning exports)
    share the same crash-safe write path as the auto-written .gitignore:
    concurrent or interrupted writers never leave a partially written
    file, and deterministic content makes racing writers converge on
    identical bytes. The rename is retried a BOUNDED number of times
    because Windows can transiently deny a replace (``PermissionError``)
    when another thread is replacing the same destination concurrently.
    """
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        for attempt in range(_ATOMIC_WRITE_RETRY_ATTEMPTS):
            try:
                os.replace(tmp_name, path)
                break
            except OSError:
                if attempt == _ATOMIC_WRITE_RETRY_ATTEMPTS - 1:
                    raise
                time.sleep(_ATOMIC_WRITE_RETRY_DELAY_SECONDS * (attempt + 1))
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def connect(root: Path) -> sqlite3.Connection:
    """Open the coordination database for canonical ``root``.

    Creates ``<root>/.visceral/`` (with its ``.gitignore``) and the
    database when missing. The caller owns the returned connection and
    must close it.
    """
    directory = ensure_state_dir(root)
    return connect_at(directory / DB_FILENAME)


def connect_at(db_path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database at ``db_path``.

    Applies the Visceral pragma contract (WAL, synchronous=NORMAL,
    foreign_keys=ON, busy_timeout=5000, autocommit + explicit
    transactions) and the schema when the database is fresh. Parent
    directories are created. The caller owns the returned connection.

    ``busy_timeout`` is set BEFORE ``journal_mode=WAL``: switching a fresh
    database into WAL briefly takes an exclusive lock, and with the default
    zero timeout a concurrent first-connect fails instantly with
    ``database is locked`` (observed as a flake in
    ``test_concurrent_fresh_connect_initializes_schema``). A bounded retry
    covers residual lock errors that even a busy timeout cannot wait out
    (e.g. WAL-switch contention across processes); every retried step is
    idempotent (``IF NOT EXISTS`` DDL + ``user_version`` re-check).
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        for attempt in range(_CONNECT_LOCK_RETRY_ATTEMPTS):
            try:
                conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.execute("PRAGMA foreign_keys = ON")
                _apply_schema(conn)
                break
            except sqlite3.OperationalError as exc:
                last_attempt = attempt == _CONNECT_LOCK_RETRY_ATTEMPTS - 1
                if last_attempt or "locked" not in str(exc).lower():
                    raise
                time.sleep(_CONNECT_LOCK_RETRY_DELAY_SECONDS * (attempt + 1))
    except BaseException:
        conn.close()
        raise
    return conn


def _schema_version(conn: sqlite3.Connection) -> int:
    """The database's ``PRAGMA user_version`` (0 for a fresh database)."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def _apply_schema(conn: sqlite3.Connection) -> None:
    """Bring the database to SCHEMA_VERSION, once, at connect time.

    The version check runs outside the write lock first so that connects
    to an initialized database never take the write lock; it is re-checked
    inside ``BEGIN IMMEDIATE`` so concurrent first-connects cannot
    interleave DDL. A fresh database (version 0) gets the full
    SCHEMA_STATEMENTS (every statement is ``IF NOT EXISTS``) and is
    stamped SCHEMA_VERSION directly. An older versioned database walks
    :data:`MIGRATIONS` one version at a time inside the same transaction,
    so a v1 database upgrades to v2 in place with its rows preserved. A
    database NEWER than SCHEMA_VERSION is used as-is (forward
    compatibility, same rule as WO-V0).
    """
    if _schema_version(conn) >= SCHEMA_VERSION:
        return
    with write_transaction(conn):
        version = _schema_version(conn)
        if version >= SCHEMA_VERSION:
            return
        if version == 0:
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)
            version = SCHEMA_VERSION
        else:
            while version < SCHEMA_VERSION:
                if version not in MIGRATIONS:
                    raise RuntimeError(
                        f"no migration path from schema version {version} "
                        f"to {SCHEMA_VERSION}; refusing to open the database"
                    )
                for statement in MIGRATIONS[version]:
                    conn.execute(statement)
                version += 1
        conn.execute(f"PRAGMA user_version = {version}")


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run the block inside one explicit ``BEGIN IMMEDIATE`` transaction.

    ``BEGIN IMMEDIATE`` acquires the database write lock up front, so
    concurrent writers serialize at BEGIN (waiting up to
    ``busy_timeout``) instead of failing on a deferred read-to-write
    upgrade. On any exception the transaction rolls back; on clean exit
    it commits. Not reentrant: nesting raises
    ``sqlite3.OperationalError``.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
