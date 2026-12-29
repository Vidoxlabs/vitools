"""Embedded stdlib sqlite3 state store for Crucible (M1 foundation).

Crucible is zero-daemon: every harness agent opens the same database file
directly. All state lives under ``<root>/.crucible/`` where ``root`` is the
session root resolved by :mod:`crucible.paths`:

- ``.crucible/.gitignore``      — auto-written, ignoring ONLY the database
  files (``state.db*``: the db plus ``-wal``/``-shm``/``-journal`` sidecars;
  the pattern has no slash so it matches at any depth under ``.crucible/``)
  so session plans, findings, and traces stay trackable.
- ``.crucible/sessions/<id>/``  — one directory per research session:
  ``plan.md``, ``todo.md``, ``checklist.md``, ``findings/``, ``corpus/``,
  ``trials/``, ``logs/``, ``traces.jsonl`` (created by
  :func:`crucible.paths.ensure_session_layout`) and the WAL ``state.db``.

Connection contract (every read-write connection from :func:`connect_at`
/ :func:`connect_session` / :func:`connect_existing_session`):
``journal_mode=WAL``, ``synchronous=NORMAL``, ``foreign_keys=ON``,
``busy_timeout=5000`` ms set BEFORE ``journal_mode=WAL``,
autocommit mode (``isolation_level=None``) with EXPLICIT ``BEGIN IMMEDIATE``
for every write transaction via :func:`write_transaction`. ``BEGIN
IMMEDIATE`` takes the write lock up front, so concurrent writers serialize
at BEGIN (waiting up to ``busy_timeout``) instead of deadlocking on a
deferred read-to-write upgrade. Connections carry
``row_factory=sqlite3.Row``. A bounded connect retry covers residual lock
errors (WAL-switch contention) that even a busy timeout cannot wait out.
:func:`connect_session` is the explicit CREATE primitive (layout + database
+ ``sessions`` row; only the init action calls it);
:func:`connect_existing_session` is the require-existing open used by every
other command — it never creates files or directories, and its
``read_only=True`` form opens the database through the sqlite URI
``mode=ro`` form for pure-read commands.

Timestamp contract: every ``*_at`` column stores fixed-width UTC ISO-8601
with microseconds (:func:`utcnow_iso`), so TEXT comparison is chronological.

Schema versioning: ``PRAGMA user_version`` + the :data:`MIGRATIONS` pattern
from the start (visceral schema-v2 style). Fresh databases (version 0) get
the full :data:`SCHEMA_STATEMENTS` and are stamped :data:`SCHEMA_VERSION`;
older versioned databases walk :data:`MIGRATIONS` one version at a time
inside ONE write transaction; a database NEWER than :data:`SCHEMA_VERSION`
is used as-is (forward compatibility).

Tables (all runtime SQL lives in this package, so standalone
``uvx --from git+...#subdirectory=packages/crucible`` installs never depend
on repo-root ``schemas/``):

- ``sessions(session_id PK, root, objective, status, created_at, updated_at,
  meta_json)`` — one row per research session.
- ``dag_nodes(node_id PK, session_id FK->sessions CASCADE, parent_ids,
  objective, negative_boundaries, sufficiency_criteria, effort_tier
  (solo|comparison|broad), status, reliability_score, brief_task,
  brief_context, brief_constraints, brief_deliverable, created_at,
  updated_at)`` — research DAG nodes; ``parent_ids`` / ``negative_boundaries``
  / ``sufficiency_criteria`` are JSON arrays; the four ``brief_*`` columns
  are the 4-part worker brief (task, context, constraints, deliverable).
- ``sources(source_id PK, session_id FK CASCADE, url, doi, modality
  (web|pdf|youtube|repo), domain_authority_tier, citation_count,
  published_at, local_path, sha256, created_at)`` — retrieved evidence.
- ``claims(claim_id PK, session_id FK CASCADE, source_id FK->sources
  CASCADE, node_id FK->dag_nodes SET NULL, verbatim_quote, locator, stance
  (supports|refutes|neutral), aspect_tag, sha256_lineage_hash, created_at)``
  — atomic claim ledger rows (see :mod:`crucible.claims`).
- ``conflicts(conflict_id PK, session_id FK CASCADE, aspect_tag, claim_ids,
  status, psi_score, label, detail_json, created_at, resolved_at)`` —
  scored aspect conflicts (Psi; see :mod:`crucible.claims`).
- ``gaps(gap_id PK, session_id FK CASCADE, node_id, description, status,
  created_at, claimed_at, closed_at)`` — FIFO gap queue, indexed on
  ``(session_id, status, created_at)``.
- ``read_chunks(chunk_id PK, session_id FK CASCADE, agent_id, source_id,
  chunk_index, sha256, read_at, token_count, UNIQUE(session_id, agent_id,
  source_id, chunk_index))`` — per-agent Context Tracker preventing duplicate
  token re-reads. ``chunk_id`` is the READ-RECORD id (not the corpus chunk
  id); ``token_count`` (schema v3, M3) records the tokens the read consumed
  so per-agent accounting can SUM it without double-counting re-reads.
- ``trials(trial_id PK, session_id FK CASCADE, node_id, technique,
  sandbox_provider, status, config_json, result_json, created_at,
  finished_at)`` — sandboxed technique trial runs (M4 fills these; see
  :mod:`crucible.trial`). ``technique`` is the trial kind
  (``exec-script`` | ``replicate`` | ``bfts``), ``status`` the persisted
  state-machine state, ``config_json``/``result_json`` the run's
  parameters and structured summary.
- ``trial_nodes(node_id PK, trial_id FK->trials CASCADE, session_id FK
  CASCADE, parent_id, stage, status, metrics_json, debug_depth,
  created_at, updated_at)`` — the BFTS best-first tree state (schema v4,
  M4; see :mod:`crucible.trial`). ``parent_id`` is NULL for root drafts;
  ``debug_depth`` counts tuning-stage debug generations below a node;
  ``metrics_json`` holds the node's deterministic metric record.
- ``trial_events(event_id PK, trial_id FK->trials CASCADE, session_id FK
  CASCADE, from_status, to_status, detail_json, created_at)`` — every
  validated trial stage transition, recorded in order (schema v4, M4).
- ``compressions(compression_id PK, session_id FK CASCADE, node_id,
  conclusions, verified_provenance, pruned_dead_end_queries, created_at)``
  — RE-TRAC 3-facet trajectory compression: facet 1 conclusions, facet 2
  verified provenance, facet 3 pruned dead-end queries (all JSON arrays).
  Chosen as a SEPARATE table (rather than columns on ``dag_nodes``) so one
  node can accumulate multiple compression generations without widening the
  hot node row; recorded in docs/decisions.md.
- ``search_queries(query_id PK, session_id FK CASCADE, normalized, raw,
  provider, created_at, UNIQUE(session_id, normalized))`` — per-session
  record of every EXECUTED search query in normalized form (M2); the
  UNIQUE constraint is the race-safe backstop for near-duplicate query
  blocking (see :mod:`crucible.search`).
- ``fetch_attempts(attempt_id PK, session_id FK CASCADE, source_id, url,
  tier, outcome, detail, created_at)`` — one row per fetch waterfall tier
  attempt (M2; see :mod:`crucible.fetch`). ``source_id`` is plain TEXT (no
  FK): on total failure no source row exists yet. ``outcome`` vocabulary:
  ok | http_error | empty_body | challenge | network_error |
  malformed_payload | skipped_not_configured.
- ``corpus_chunks(chunk_id PK, session_id FK CASCADE, source_id FK->sources
  CASCADE, chunk_index, token_count, text, sha256, created_at,
  UNIQUE(session_id, source_id, chunk_index))`` — the A-RAG parent chunks
  (schema v3, M3; see :mod:`crucible.corpus`). ``text`` stores the chunk
  RAW (no untrusted-content markers); every tool/CLI output that surfaces
  it re-wraps via :func:`crucible.security.wrap_untrusted`.
- ``corpus_chunks_fts`` — FTS5 EXTERNAL-CONTENT virtual table over
  ``corpus_chunks(text)`` (``content='corpus_chunks'``,
  ``content_rowid='rowid'``, tokenizer ``unicode61 tokenchars '_'`` so
  identifiers like ``foo_bar`` stay single tokens and match exactly).
  Kept in sync by the ``corpus_chunks_ai``/``_ad``/``_au`` triggers, so
  every insert/delete/update of ``corpus_chunks`` inside a write
  transaction updates the index atomically (schema v3, M3).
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

from crucible.errors import CrucibleError
from crucible.paths import (
    STATE_DIR_NAME,
    ensure_session_layout,
    session_dir,
    validate_session_id,
)

#: Name of the sqlite3 database file inside a session directory.
DB_FILENAME = "state.db"

#: Name of the auto-written ignore file inside the state directory.
GITIGNORE_FILENAME = ".gitignore"

#: Current schema version, stored in ``PRAGMA user_version``.
SCHEMA_VERSION = 4

#: Incremental migrations keyed by the version being upgraded FROM. Each
#: entry holds the statements that bring a database from version N to N+1;
#: they run inside ONE write transaction at connect time (see
#: :func:`_apply_schema`). Fresh databases (version 0) skip migrations
#: entirely: SCHEMA_STATEMENTS already describes the latest shape. v1->v2
#: (M2) adds the ``search_queries`` and ``fetch_attempts`` tables; v2->v3
#: (M3) adds the A-RAG corpus tables (``corpus_chunks`` + the external-content
#: FTS5 virtual table ``corpus_chunks_fts`` with its sync triggers) and the
#: ``read_chunks.token_count`` column for Context Tracker token accounting;
#: v3->v4 (M4) adds the sandboxed-trial tables (``trial_nodes`` for the BFTS
#: tree state + ``trial_events`` for recorded stage transitions).
MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        """CREATE TABLE IF NOT EXISTS search_queries (
            query_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
            normalized TEXT NOT NULL,
            raw TEXT NOT NULL DEFAULT '',
            provider TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (session_id, normalized)
        )""",
        """CREATE TABLE IF NOT EXISTS fetch_attempts (
            attempt_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
            source_id TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL,
            tier TEXT NOT NULL,
            outcome TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS fetch_attempts_session_idx
            ON fetch_attempts(session_id, created_at)""",
    ),
    2: (
        """CREATE TABLE IF NOT EXISTS corpus_chunks (
            chunk_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
            source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
            chunk_index INTEGER NOT NULL,
            token_count INTEGER NOT NULL,
            text TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (session_id, source_id, chunk_index)
        )""",
        """CREATE INDEX IF NOT EXISTS corpus_chunks_source_idx
            ON corpus_chunks(session_id, source_id, chunk_index)""",
        """CREATE VIRTUAL TABLE IF NOT EXISTS corpus_chunks_fts USING fts5(
            text,
            content='corpus_chunks',
            content_rowid='rowid',
            tokenize="unicode61 tokenchars '_'"
        )""",
        """CREATE TRIGGER IF NOT EXISTS corpus_chunks_ai AFTER INSERT ON corpus_chunks BEGIN
            INSERT INTO corpus_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS corpus_chunks_ad AFTER DELETE ON corpus_chunks BEGIN
            INSERT INTO corpus_chunks_fts(corpus_chunks_fts, rowid, text)
            VALUES ('delete', old.rowid, old.text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS corpus_chunks_au AFTER UPDATE ON corpus_chunks BEGIN
            INSERT INTO corpus_chunks_fts(corpus_chunks_fts, rowid, text)
            VALUES ('delete', old.rowid, old.text);
            INSERT INTO corpus_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
        END""",
        """ALTER TABLE read_chunks ADD COLUMN token_count INTEGER NOT NULL DEFAULT 0""",
    ),
    3: (
        """CREATE TABLE IF NOT EXISTS trial_nodes (
            node_id TEXT PRIMARY KEY,
            trial_id TEXT NOT NULL REFERENCES trials(trial_id) ON DELETE CASCADE,
            session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
            parent_id TEXT,
            stage TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            metrics_json TEXT NOT NULL DEFAULT '{}',
            debug_depth INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS trial_nodes_trial_idx
            ON trial_nodes(trial_id, stage)""",
        """CREATE TABLE IF NOT EXISTS trial_events (
            event_id TEXT PRIMARY KEY,
            trial_id TEXT NOT NULL REFERENCES trials(trial_id) ON DELETE CASCADE,
            session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS trial_events_trial_idx
            ON trial_events(trial_id, created_at)""",
    ),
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

#: Ignore rules for the state directory: database files only. No slash, so
#: the pattern matches ``state.db*`` at any depth under ``.crucible/``
#: (including ``sessions/<id>/state.db`` and its sidecars).
GITIGNORE_CONTENT = "# Crucible local session state: database files only.\nstate.db*\n"

#: Every DDL statement of the schema, in dependency order. Idempotent
#: (``IF NOT EXISTS`` everywhere) so reconnects are no-ops.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        root TEXT NOT NULL,
        objective TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}'
    )""",
    """CREATE TABLE IF NOT EXISTS dag_nodes (
        node_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        parent_ids TEXT NOT NULL DEFAULT '[]',
        objective TEXT NOT NULL,
        negative_boundaries TEXT NOT NULL DEFAULT '[]',
        sufficiency_criteria TEXT NOT NULL DEFAULT '[]',
        effort_tier TEXT NOT NULL DEFAULT 'solo',
        status TEXT NOT NULL DEFAULT 'pending',
        reliability_score REAL,
        brief_task TEXT NOT NULL DEFAULT '',
        brief_context TEXT NOT NULL DEFAULT '',
        brief_constraints TEXT NOT NULL DEFAULT '',
        brief_deliverable TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS dag_nodes_session_idx ON dag_nodes(session_id)""",
    """CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        url TEXT NOT NULL DEFAULT '',
        doi TEXT NOT NULL DEFAULT '',
        modality TEXT NOT NULL DEFAULT 'web',
        domain_authority_tier TEXT NOT NULL DEFAULT 'C',
        citation_count INTEGER NOT NULL DEFAULT 0,
        published_at TEXT,
        local_path TEXT,
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS sources_session_idx ON sources(session_id)""",
    """CREATE TABLE IF NOT EXISTS claims (
        claim_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
        node_id TEXT REFERENCES dag_nodes(node_id) ON DELETE SET NULL,
        verbatim_quote TEXT NOT NULL,
        locator TEXT NOT NULL DEFAULT '',
        stance TEXT NOT NULL DEFAULT 'neutral',
        aspect_tag TEXT NOT NULL DEFAULT '',
        sha256_lineage_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS claims_session_aspect_idx
        ON claims(session_id, aspect_tag)""",
    """CREATE TABLE IF NOT EXISTS conflicts (
        conflict_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        aspect_tag TEXT NOT NULL,
        claim_ids TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'open',
        psi_score REAL,
        label TEXT,
        detail_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        resolved_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS gaps (
        gap_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        node_id TEXT,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        created_at TEXT NOT NULL,
        claimed_at TEXT,
        closed_at TEXT
    )""",
    """CREATE INDEX IF NOT EXISTS gaps_fifo_idx ON gaps(session_id, status, created_at)""",
    """CREATE TABLE IF NOT EXISTS read_chunks (
        chunk_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        agent_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        sha256 TEXT NOT NULL DEFAULT '',
        read_at TEXT NOT NULL,
        token_count INTEGER NOT NULL DEFAULT 0,
        UNIQUE (session_id, agent_id, source_id, chunk_index)
    )""",
    """CREATE TABLE IF NOT EXISTS trials (
        trial_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        node_id TEXT,
        technique TEXT NOT NULL,
        sandbox_provider TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        config_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        finished_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS trial_nodes (
        node_id TEXT PRIMARY KEY,
        trial_id TEXT NOT NULL REFERENCES trials(trial_id) ON DELETE CASCADE,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        parent_id TEXT,
        stage TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        metrics_json TEXT NOT NULL DEFAULT '{}',
        debug_depth INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS trial_nodes_trial_idx
        ON trial_nodes(trial_id, stage)""",
    """CREATE TABLE IF NOT EXISTS trial_events (
        event_id TEXT PRIMARY KEY,
        trial_id TEXT NOT NULL REFERENCES trials(trial_id) ON DELETE CASCADE,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        from_status TEXT NOT NULL DEFAULT '',
        to_status TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS trial_events_trial_idx
        ON trial_events(trial_id, created_at)""",
    """CREATE TABLE IF NOT EXISTS compressions (
        compression_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        node_id TEXT NOT NULL,
        conclusions TEXT NOT NULL DEFAULT '[]',
        verified_provenance TEXT NOT NULL DEFAULT '[]',
        pruned_dead_end_queries TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS compressions_node_idx ON compressions(session_id, node_id)""",
    """CREATE TABLE IF NOT EXISTS search_queries (
        query_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        normalized TEXT NOT NULL,
        raw TEXT NOT NULL DEFAULT '',
        provider TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE (session_id, normalized)
    )""",
    """CREATE TABLE IF NOT EXISTS fetch_attempts (
        attempt_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL,
        tier TEXT NOT NULL,
        outcome TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS fetch_attempts_session_idx
        ON fetch_attempts(session_id, created_at)""",
    """CREATE TABLE IF NOT EXISTS corpus_chunks (
        chunk_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        token_count INTEGER NOT NULL,
        text TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (session_id, source_id, chunk_index)
    )""",
    """CREATE INDEX IF NOT EXISTS corpus_chunks_source_idx
        ON corpus_chunks(session_id, source_id, chunk_index)""",
    """CREATE VIRTUAL TABLE IF NOT EXISTS corpus_chunks_fts USING fts5(
        text,
        content='corpus_chunks',
        content_rowid='rowid',
        tokenize="unicode61 tokenchars '_'"
    )""",
    """CREATE TRIGGER IF NOT EXISTS corpus_chunks_ai AFTER INSERT ON corpus_chunks BEGIN
        INSERT INTO corpus_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
    END""",
    """CREATE TRIGGER IF NOT EXISTS corpus_chunks_ad AFTER DELETE ON corpus_chunks BEGIN
        INSERT INTO corpus_chunks_fts(corpus_chunks_fts, rowid, text)
        VALUES ('delete', old.rowid, old.text);
    END""",
    """CREATE TRIGGER IF NOT EXISTS corpus_chunks_au AFTER UPDATE ON corpus_chunks BEGIN
        INSERT INTO corpus_chunks_fts(corpus_chunks_fts, rowid, text)
        VALUES ('delete', old.rowid, old.text);
        INSERT INTO corpus_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
    END""",
)


def utcnow_iso() -> str:
    """Current UTC time as fixed-width ISO-8601 (microseconds, ``+00:00``).

    Every timestamp Crucible stores uses this format, so TEXT comparison is
    chronological (fixed width, single timezone designator).
    """
    return datetime.now(UTC).isoformat(timespec="microseconds")


def state_dir(root: Path) -> Path:
    """Return ``<root>/.crucible`` without creating it."""
    return root / STATE_DIR_NAME


def ensure_state_dir(root: Path) -> Path:
    """Create ``<root>/.crucible`` and its ``.gitignore`` when missing.

    The ``.gitignore`` ignores only the database files (``state.db*``) so
    plans, findings, and traces stay trackable. Creation uses EXCLUSIVE
    create (``open "x"``) rather than temp-file + rename: exactly one racing
    first-connect creates the file and the others respect the existing file
    (never read back, stalled on, or rewritten), so no ``os.replace`` onto an
    existing destination is ever attempted in the common path. That matters
    on Windows, which denies concurrent replaces of one destination with
    ``PermissionError(13, 'Access is denied')``.
    """
    directory = state_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    _ensure_gitignore(directory / GITIGNORE_FILENAME)
    return directory


def _ensure_gitignore(gitignore: Path) -> None:
    """Create ``.gitignore`` exactly once; an existing file is respected.

    A losing racer gets ``FileExistsError`` and returns IMMEDIATELY: an
    existing .gitignore — including operator-edited content — is never read
    back, stalled on, or rewritten.
    """
    try:
        with gitignore.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(GITIGNORE_CONTENT)
    except FileExistsError:
        return


def write_file_atomic(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` via a temp file + atomic rename.

    Concurrent or interrupted writers never leave a partially written file,
    and deterministic content makes racing writers converge on identical
    bytes. The rename is retried a BOUNDED number of times because Windows
    can transiently deny a replace (``PermissionError``) when another thread
    is replacing the same destination concurrently.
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


def connect_at(db_path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database at ``db_path``.

    Applies the Crucible pragma contract (WAL, synchronous=NORMAL,
    foreign_keys=ON, busy_timeout=5000, autocommit + explicit transactions)
    and the schema when the database is fresh. Parent directories are
    created. The caller owns the returned connection.

    ``busy_timeout`` is set BEFORE ``journal_mode=WAL``: switching a fresh
    database into WAL briefly takes an exclusive lock, and with the default
    zero timeout a concurrent first-connect fails instantly with
    ``database is locked``. A bounded retry covers residual lock errors that
    even a busy timeout cannot wait out; every retried step is idempotent
    (``IF NOT EXISTS`` DDL + ``user_version`` re-check).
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


def connect_session(root: Path, session_id: str) -> sqlite3.Connection:
    """Explicitly CREATE one session and open its WAL ``state.db``.

    This is the creation primitive: it creates ``<root>/.crucible/`` (with its
    ``.gitignore``), the full session directory layout,
    ``<root>/.crucible/sessions/<session_id>/state.db``, and the ``sessions``
    row (``INSERT OR IGNORE`` — an existing row is respected).  The CLI
    ``state init`` command and the MCP ``crucible_session`` init action are
    its only surface callers; every other command uses
    :func:`connect_existing_session`, which never creates anything.  The
    caller owns the returned connection and must close it.
    """
    ensure_state_dir(root)
    layout = ensure_session_layout(root, session_id)
    conn = connect_at(layout / DB_FILENAME)
    try:
        now = utcnow_iso()
        with write_transaction(conn):
            conn.execute(
                "INSERT OR IGNORE INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (session_id, str(root), now, now),
            )
    except BaseException:
        conn.close()
        raise
    return conn


def connect_existing_session(
    root: Path, session_id: str, *, read_only: bool = False
) -> sqlite3.Connection:
    """Open the WAL ``state.db`` of an EXISTING session; never create anything.

    Fail-closed require-existing semantics (M5b): the session id is validated,
    then ``<root>/.crucible/sessions/<session_id>/state.db`` must already be a
    file AND carry the ``sessions`` row for ``session_id`` — otherwise
    ``CRUCIBLE_SESSION_INVALID`` (exit 2) is raised NAMING the session id and
    no file or directory is created (the existence check runs before any
    open).  With ``read_only=True`` the database is opened through the sqlite
    URI ``mode=ro`` form (pure SELECT capability; no pragma or schema writes),
    which pure-read commands use.  The caller owns the returned connection and
    must close it.
    """
    validate_session_id(session_id)
    db_path = session_dir(root, session_id) / DB_FILENAME
    if not db_path.is_file():
        raise CrucibleError.session_invalid(
            f"unknown session id {session_id!r}; run crucible state init first"
        )
    if read_only:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    else:
        conn = connect_at(db_path)
    try:
        row = conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    except sqlite3.Error as exc:
        conn.close()
        raise CrucibleError.session_invalid(
            f"session {session_id!r} state.db is unreadable: {exc}"
        ) from exc
    if row is None:
        conn.close()
        raise CrucibleError.session_invalid(
            f"unknown session id {session_id!r}; run crucible state init first"
        )
    return conn


def _schema_version(conn: sqlite3.Connection) -> int:
    """The database's ``PRAGMA user_version`` (0 for a fresh database)."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def _apply_schema(conn: sqlite3.Connection) -> None:
    """Bring the database to SCHEMA_VERSION, once, at connect time.

    The version check runs outside the write lock first so that connects to
    an initialized database never take the write lock; it is re-checked
    inside ``BEGIN IMMEDIATE`` so concurrent first-connects cannot interleave
    DDL. A fresh database (version 0) gets the full SCHEMA_STATEMENTS (every
    statement is ``IF NOT EXISTS``) and is stamped SCHEMA_VERSION directly.
    An older versioned database walks :data:`MIGRATIONS` one version at a
    time inside the same transaction. A database NEWER than SCHEMA_VERSION
    is used as-is (forward compatibility).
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
    concurrent writers serialize at BEGIN (waiting up to ``busy_timeout``)
    instead of failing on a deferred read-to-write upgrade. On any exception
    the transaction rolls back; on clean exit it commits. Not reentrant:
    nesting raises ``sqlite3.OperationalError``.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


__all__ = [
    "BUSY_TIMEOUT_MS",
    "DB_FILENAME",
    "GITIGNORE_CONTENT",
    "GITIGNORE_FILENAME",
    "MIGRATIONS",
    "SCHEMA_STATEMENTS",
    "SCHEMA_VERSION",
    "STATE_DIR_NAME",
    "connect_at",
    "connect_existing_session",
    "connect_session",
    "ensure_state_dir",
    "session_dir",
    "state_dir",
    "utcnow_iso",
    "write_file_atomic",
    "write_transaction",
]
