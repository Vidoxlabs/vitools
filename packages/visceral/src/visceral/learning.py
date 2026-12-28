"""Learnings: record, recall (FTS5 BM25), anti-pattern inversion, decay (WO-V1a).

Visceral learns pattern-level heuristics (e.g. "leases on ``src/auth/**``
conflict often") into the ``learnings`` table; the V0 ``learnings_fts``
FTS5 external-content table (kept in sync by triggers) provides BM25
keyword recall with no application-side index maintenance.

Rules implemented here (exact, deterministic)
---------------------------------------------
- **Recording** (:func:`record_learning`): upsert keyed on
  ``(pattern, polarity)`` inside one :func:`visceral.db.write_transaction`.
  A first record inserts with ``sample_count = 1``; a re-record of the
  same key increments ``sample_count`` by 1 and sets the mutable fields
  (``confidence``, ``failure_rate``, ``note``, ``last_seen``) to the
  passed values, preserving ``learning_id`` and ``created_at``. The FTS
  triggers keep ``learnings_fts`` in sync automatically (test-verified
  for insert, update, and delete).
- **Anti-pattern inversion** (:func:`inverted_polarity`): when a
  learning's ``failure_rate`` is STRICTLY greater than
  :data:`INVERSION_THRESHOLD` (0.60), its effective polarity is INVERTED
  — a "do X" learning becomes "avoid X". Exactly 0.60 is NOT inverted
  (boundary tested). The stored polarity never changes; inversion is
  exposed as ``effective_polarity`` on recall/list/export results.
- **90-day half-life decay** (:func:`decayed_confidence`): effective
  confidence = ``confidence * 0.5 ** (age_days / 90)`` where ``age_days``
  is measured from ``last_seen`` (the freshness of the latest
  observation — chosen over ``created_at`` so a re-record refreshes the
  decay clock) to ``now``; negative ages (clock skew) clamp to 0 so
  confidence is never amplified. ``now`` is injectable for deterministic
  tests; exact values are tested at age 0, 90, and 180 days.
- **Recall** (:func:`recall_learnings`): the free-text query is tokenized
  into word tokens (``\\w+``), each token is phrase-quoted, and tokens
  are combined with OR into an FTS5 MATCH expression — metacharacters in
  the query cannot break or inject MATCH syntax. Results are ranked by
  the raw ``bm25()`` score ascending (FTS5 convention: more negative is
  a better match), tie-broken by ``(pattern, polarity)`` for
  determinism. Empty or tokenless queries and no-match queries return
  ``[]`` cleanly.
- **Export** (:func:`export_learnings`): writes
  ``.visceral/learnings.jsonl`` — one JSON object per line, every
  learning with its computed effective fields, ordered by
  ``(pattern, polarity)``, via :func:`visceral.db.write_file_atomic`
  (temp + os.replace). The V0 ``.visceral/.gitignore`` ignores only
  ``state.db*``, so the export stays trackable in git.

All DB writes run inside ``write_transaction``; all timestamps derive
from :func:`visceral.db.utcnow_iso` with an injectable tz-aware ``now``.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from visceral import db
from visceral.errors import VisceralError

#: failure_rate strictly above this inverts the effective polarity.
INVERSION_THRESHOLD = 0.60

#: Half-life of learning confidence, in days (basis: last_seen).
HALF_LIFE_DAYS = 90.0

#: Name of the JSONL export file inside the state directory.
LEARNINGS_FILENAME = "learnings.jsonl"

#: Polarity vocabulary stored in learnings.polarity.
Polarity = Literal["positive", "negative"]

_LEARNING_COLUMNS = (
    "learning_id, pattern, polarity, confidence, failure_rate,"
    " sample_count, note, created_at, last_seen"
)

_SECONDS_PER_DAY = 86400.0


class LearningRecord(BaseModel):
    """One row of the learnings table."""

    model_config = ConfigDict(frozen=True)

    learning_id: str
    pattern: str
    polarity: Polarity
    confidence: float
    failure_rate: float
    sample_count: int
    note: str
    created_at: str
    last_seen: str


class EffectiveLearning(LearningRecord):
    """A learning plus its computed effective fields (inversion + decay)."""

    model_config = ConfigDict(frozen=True)

    effective_polarity: Polarity
    effective_confidence: float


class RecallResult(EffectiveLearning):
    """An EffectiveLearning plus its raw FTS5 BM25 score (lower = better)."""

    model_config = ConfigDict(frozen=True)

    bm25_score: float


class _LearningInput(BaseModel):
    """Validated input for record_learning (errors become VISCERAL_LEARNING_INVALID)."""

    pattern: str = Field(min_length=1)
    polarity: Polarity
    confidence: float = Field(ge=0.0, le=1.0)
    failure_rate: float = Field(ge=0.0, le=1.0)
    note: str = ""


# --- pure rules ----------------------------------------------------------------


def inverted_polarity(polarity: str, failure_rate: float) -> str:
    """Effective polarity after the anti-pattern inversion rule.

    ``failure_rate > 0.60`` (strictly) inverts positive<->negative;
    exactly 0.60 does not. Raises ``VISCERAL_LEARNING_INVALID`` for an
    unknown polarity.
    """
    if polarity not in ("positive", "negative"):
        raise VisceralError.learning_invalid(f"unknown polarity {polarity!r}")
    if failure_rate > INVERSION_THRESHOLD:
        return "negative" if polarity == "positive" else "positive"
    return polarity


def decayed_confidence(confidence: float, *, last_seen: str, now: datetime) -> float:
    """Confidence after the 90-day half-life decay, aged from ``last_seen``.

    ``effective = confidence * 0.5 ** (age_days / 90)``; negative ages
    clamp to 0. ``now`` must be tz-aware; ``last_seen`` must be an ISO
    timestamp with a timezone offset (the db.utcnow_iso format).
    """
    if now.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    seen = datetime.fromisoformat(last_seen)
    if seen.tzinfo is None:
        raise ValueError("last_seen must carry a timezone offset")
    age_days = (now.astimezone(UTC) - seen.astimezone(UTC)).total_seconds() / _SECONDS_PER_DAY
    age_days = max(0.0, age_days)
    # math.pow (not 0.5 ** x): float ** float is typed Any by typeshed.
    return confidence * math.pow(0.5, age_days / HALF_LIFE_DAYS)


# --- helpers ----------------------------------------------------------------------


def _now_utc(now: datetime | None) -> datetime:
    """The injectable ``now`` as a tz-aware UTC datetime (default: current)."""
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    return now.astimezone(UTC)


def _format_validation_error(exc: ValidationError) -> str:
    """Compact one-line summary of a pydantic ValidationError."""
    parts = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def _row_to_record(row: sqlite3.Row) -> LearningRecord:
    """Map a learnings row (from a db.connect* connection) to a LearningRecord."""
    return LearningRecord(
        learning_id=cast(str, row["learning_id"]),
        pattern=cast(str, row["pattern"]),
        polarity=cast(Polarity, row["polarity"]),
        confidence=cast(float, row["confidence"]),
        failure_rate=cast(float, row["failure_rate"]),
        sample_count=cast(int, row["sample_count"]),
        note=cast(str, row["note"]),
        created_at=cast(str, row["created_at"]),
        last_seen=cast(str, row["last_seen"]),
    )


def _with_effective(record: LearningRecord, now: datetime) -> EffectiveLearning:
    """Attach the computed effective fields to a stored record."""
    return EffectiveLearning(
        **record.model_dump(),
        effective_polarity=cast(Polarity, inverted_polarity(record.polarity, record.failure_rate)),
        effective_confidence=decayed_confidence(
            record.confidence, last_seen=record.last_seen, now=now
        ),
    )


# --- public API ---------------------------------------------------------------------


def record_learning(
    conn: sqlite3.Connection,
    *,
    pattern: str,
    polarity: str,
    confidence: float,
    failure_rate: float,
    note: str = "",
    now: datetime | None = None,
    learning_id: str | None = None,
) -> LearningRecord:
    """Insert or update a learning (upsert by ``(pattern, polarity)``).

    Runs inside one ``write_transaction``; the FTS triggers keep
    ``learnings_fts`` in sync. On conflict, ``sample_count`` increments
    by 1 and ``confidence``/``failure_rate``/``note``/``last_seen`` take
    the passed values while ``learning_id``/``created_at`` are preserved.
    Invalid inputs raise ``VISCERAL_LEARNING_INVALID`` (exit 2); a naive
    ``now`` raises ``ValueError``. Returns the authoritative stored row.
    """
    moment = _now_utc(now)
    try:
        data = _LearningInput(
            pattern=pattern,
            polarity=polarity,  # type: ignore[arg-type]
            confidence=confidence,
            failure_rate=failure_rate,
            note=note,
        )
    except ValidationError as exc:
        raise VisceralError.learning_invalid(
            f"invalid learning record: {_format_validation_error(exc)}"
        ) from exc
    now_iso = moment.isoformat(timespec="microseconds")
    with db.write_transaction(conn):
        existing = conn.execute(
            "SELECT learning_id FROM learnings WHERE pattern = ? AND polarity = ?",
            (data.pattern, data.polarity),
        ).fetchone()
        if existing is None:
            new_id = learning_id if learning_id is not None else uuid.uuid4().hex
            conn.execute(
                "INSERT INTO learnings (learning_id, pattern, polarity, confidence,"
                " failure_rate, sample_count, note, created_at, last_seen)"
                " VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    new_id,
                    data.pattern,
                    data.polarity,
                    data.confidence,
                    data.failure_rate,
                    data.note,
                    now_iso,
                    now_iso,
                ),
            )
            stored_id = new_id
        else:
            stored_id = cast(str, existing["learning_id"])
            conn.execute(
                "UPDATE learnings SET confidence = ?, failure_rate = ?, note = ?,"
                " sample_count = sample_count + 1, last_seen = ?"
                " WHERE learning_id = ?",
                (
                    data.confidence,
                    data.failure_rate,
                    data.note,
                    now_iso,
                    stored_id,
                ),
            )
        row = conn.execute(
            f"SELECT {_LEARNING_COLUMNS} FROM learnings WHERE learning_id = ?",
            (stored_id,),
        ).fetchone()
    if row is None:  # pragma: no cover - the row was just written
        raise VisceralError.learning_invalid("learning row vanished during record")
    return _row_to_record(row)


def recall_learnings(
    conn: sqlite3.Connection,
    query: str,
    *,
    now: datetime | None = None,
    limit: int = 10,
) -> list[RecallResult]:
    """Recall relevant past learnings for a free-text query, BM25-ranked.

    The query is tokenized to word tokens, each phrase-quoted and OR-ed
    into a safe FTS5 MATCH expression. Results carry the raw ``bm25()``
    score (ascending: more negative is better) plus the computed
    effective fields at ``now``. Empty/tokenless/no-match queries return
    ``[]``. ``limit`` must be >= 1.
    """
    moment = _now_utc(now)
    if limit < 1:
        raise VisceralError.learning_invalid(f"limit must be >= 1, got {limit}")
    tokens = re.findall(r"\w+", query)
    if not tokens:
        return []
    match = " OR ".join(f'"{token}"' for token in tokens)
    rows = conn.execute(
        "SELECT l.learning_id, l.pattern, l.polarity, l.confidence, l.failure_rate,"
        " l.sample_count, l.note, l.created_at, l.last_seen,"
        " bm25(learnings_fts) AS bm25_score"
        " FROM learnings_fts JOIN learnings l ON l.rowid = learnings_fts.rowid"
        " WHERE learnings_fts MATCH ?"
        " ORDER BY bm25_score ASC, l.pattern ASC, l.polarity ASC"
        " LIMIT ?",
        (match, limit),
    ).fetchall()
    results: list[RecallResult] = []
    for row in rows:
        effective = _with_effective(_row_to_record(row), moment)
        results.append(
            RecallResult.model_validate(
                {**effective.model_dump(), "bm25_score": cast(float, row["bm25_score"])}
            )
        )
    return results


def list_learnings(
    conn: sqlite3.Connection, *, now: datetime | None = None
) -> list[EffectiveLearning]:
    """Every learning with computed effective fields, ordered by (pattern, polarity)."""
    moment = _now_utc(now)
    rows = conn.execute(
        f"SELECT {_LEARNING_COLUMNS} FROM learnings ORDER BY pattern ASC, polarity ASC"
    ).fetchall()
    return [_with_effective(_row_to_record(row), moment) for row in rows]


def export_learnings(conn: sqlite3.Connection, root: Path, *, now: datetime | None = None) -> Path:
    """Write ``.visceral/learnings.jsonl`` atomically; return its path.

    One JSON object per line (sorted keys), every learning with its
    computed effective fields at ``now``, ordered by ``(pattern,
    polarity)`` — deterministic bytes for identical database state and
    ``now``. The file stays trackable: the state-dir ``.gitignore``
    ignores only ``state.db*``.
    """
    moment = _now_utc(now)
    entries = list_learnings(conn, now=moment)
    content = "".join(
        json.dumps(entry.model_dump(mode="json"), sort_keys=True) + "\n" for entry in entries
    )
    directory = db.ensure_state_dir(root)
    path = directory / LEARNINGS_FILENAME
    db.write_file_atomic(path, content)
    return path
