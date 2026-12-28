"""Tests for visceral.learning (WO-V1a).

Covers: recording/upsert inside write_transaction, FTS5 trigger sync, BM25
recall ranking, the anti-pattern inversion boundary (failure_rate > 0.60,
strictly), the 90-day half-life confidence decay (basis: last_seen), and the
atomic .visceral/learnings.jsonl export.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from visceral import db
from visceral.errors import VisceralError
from visceral.learning import (
    HALF_LIFE_DAYS,
    INVERSION_THRESHOLD,
    EffectiveLearning,
    LearningRecord,
    RecallResult,
    decayed_confidence,
    export_learnings,
    inverted_polarity,
    list_learnings,
    recall_learnings,
    record_learning,
)

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _conn(tmp_path: Path) -> sqlite3.Connection:
    return db.connect_at(tmp_path / "state.db")


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _record(
    conn: sqlite3.Connection,
    pattern: str,
    *,
    polarity: str = "positive",
    confidence: float = 0.8,
    failure_rate: float = 0.1,
    note: str = "",
    now: datetime = T0,
) -> LearningRecord:
    return record_learning(
        conn,
        pattern=pattern,
        polarity=polarity,  # type: ignore[arg-type]
        confidence=confidence,
        failure_rate=failure_rate,
        note=note,
        now=now,
    )


# --- recording --------------------------------------------------------------


def test_record_inserts_new_learning(tmp_path: Path) -> None:
    """A first record inserts a row with sample_count=1 and created_at=last_seen."""
    conn = _conn(tmp_path)
    try:
        learning = _record(conn, "src/auth/**", note="lease conflicts", now=T0)
        assert learning.pattern == "src/auth/**"
        assert learning.polarity == "positive"
        assert learning.confidence == 0.8
        assert learning.failure_rate == 0.1
        assert learning.sample_count == 1
        assert learning.note == "lease conflicts"
        assert learning.created_at == _iso(T0)
        assert learning.last_seen == _iso(T0)
        row = conn.execute(
            "SELECT COUNT(*) FROM learnings WHERE pattern = 'src/auth/**'"
        ).fetchone()
        assert row is not None and row[0] == 1
    finally:
        conn.close()


def test_record_upsert_increments_and_updates(tmp_path: Path) -> None:
    """Re-recording the same (pattern, polarity) upserts: sample_count+1, mutable
    fields (confidence, failure_rate, note, last_seen) take the new values,
    while learning_id and created_at are preserved."""
    conn = _conn(tmp_path)
    try:
        first = _record(conn, "src/auth/**", confidence=0.8, failure_rate=0.1, now=T0)
        later = T0 + timedelta(hours=1)
        second = _record(
            conn,
            "src/auth/**",
            confidence=0.9,
            failure_rate=0.7,
            note="updated note",
            now=later,
        )
        assert second.learning_id == first.learning_id
        assert second.sample_count == 2
        assert second.confidence == 0.9
        assert second.failure_rate == 0.7
        assert second.note == "updated note"
        assert second.created_at == _iso(T0)
        assert second.last_seen == _iso(later)
        row = conn.execute("SELECT COUNT(*) FROM learnings").fetchone()
        assert row is not None and row[0] == 1
    finally:
        conn.close()


def test_record_distinct_polarity_is_separate_row(tmp_path: Path) -> None:
    """Upsert keys on (pattern, polarity): the opposite polarity is a new row."""
    conn = _conn(tmp_path)
    try:
        positive = _record(conn, "src/auth/**", polarity="positive")
        negative = _record(conn, "src/auth/**", polarity="negative")
        assert positive.learning_id != negative.learning_id
        row = conn.execute("SELECT COUNT(*) FROM learnings").fetchone()
        assert row is not None and row[0] == 2
    finally:
        conn.close()


def test_record_invalid_inputs_raise_learning_invalid(tmp_path: Path) -> None:
    """Out-of-range or malformed records fail cleanly with exit code 2."""
    conn = _conn(tmp_path)
    try:
        bad = [
            {"pattern": "", "polarity": "positive", "confidence": 0.5, "failure_rate": 0.1},
            {"pattern": "src/**", "polarity": "maybe", "confidence": 0.5, "failure_rate": 0.1},
            {"pattern": "src/**", "polarity": "positive", "confidence": 1.5, "failure_rate": 0.1},
            {"pattern": "src/**", "polarity": "positive", "confidence": 0.5, "failure_rate": -0.1},
            {"pattern": "src/**", "polarity": "positive", "confidence": -0.1, "failure_rate": 0.1},
        ]
        for kwargs in bad:
            with pytest.raises(VisceralError) as excinfo:
                record_learning(conn, **kwargs)  # type: ignore[arg-type]
            assert excinfo.value.code == "VISCERAL_LEARNING_INVALID", kwargs
            assert excinfo.value.exit_code == 2
        row = conn.execute("SELECT COUNT(*) FROM learnings").fetchone()
        assert row is not None and row[0] == 0
    finally:
        conn.close()


def test_record_rejects_naive_now(tmp_path: Path) -> None:
    """An injectable now must be tz-aware, like the V0 lease helpers."""
    conn = _conn(tmp_path)
    try:
        with pytest.raises(ValueError, match="tz-aware"):
            record_learning(
                conn,
                pattern="src/**",
                polarity="positive",
                confidence=0.5,
                failure_rate=0.1,
                now=datetime(2026, 1, 1, 12, 0, 0),
            )
    finally:
        conn.close()


# --- FTS5 trigger sync -------------------------------------------------------


def _fts_count(conn: sqlite3.Connection, term: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM learnings_fts WHERE learnings_fts MATCH ?", (term,)
    ).fetchone()
    return int(row[0]) if row is not None else 0


def test_fts_triggers_stay_in_sync(tmp_path: Path) -> None:
    """Insert/update/delete on learnings keeps learnings_fts in sync (triggers)."""
    conn = _conn(tmp_path)
    try:
        learning = _record(conn, "src/auth/**", note="alpha unique", now=T0)
        assert _fts_count(conn, "alpha") == 1
        # Upsert rewrites the note: the old term must disappear, the new appear.
        _record(conn, "src/auth/**", note="beta unique", now=T0 + timedelta(hours=1))
        assert _fts_count(conn, "alpha") == 0
        assert _fts_count(conn, "beta") == 1
        with db.write_transaction(conn):
            conn.execute("DELETE FROM learnings WHERE learning_id = ?", (learning.learning_id,))
        assert _fts_count(conn, "beta") == 0
    finally:
        conn.close()


# --- recall -------------------------------------------------------------------


def test_recall_returns_ranked_bm25_results(tmp_path: Path) -> None:
    """Recall ranks best matches first by raw bm25 (more negative = better)."""
    conn = _conn(tmp_path)
    try:
        best = _record(conn, "src/auth/**", note="auth lease conflicts happen", now=T0)
        _record(conn, "docs/**", note="unrelated documentation note", now=T0)
        partial = _record(conn, "src/api/**", note="auth token refresh", now=T0)
        results = recall_learnings(conn, "auth lease", now=T0)
        assert [r.learning_id for r in results] == [best.learning_id, partial.learning_id]
        assert all(isinstance(r, RecallResult) for r in results)
        # Raw FTS5 bm25: ordered ascending (best first).
        scores = [r.bm25_score for r in results]
        assert scores == sorted(scores)
        assert scores[0] < 0
        # Deterministic across repeated calls.
        again = recall_learnings(conn, "auth lease", now=T0)
        assert [r.learning_id for r in again] == [r.learning_id for r in results]
    finally:
        conn.close()


def test_recall_empty_or_tokenless_query_returns_empty(tmp_path: Path) -> None:
    """Empty queries and queries with no word tokens return [] cleanly."""
    conn = _conn(tmp_path)
    try:
        _record(conn, "src/auth/**", note="auth lease", now=T0)
        assert recall_learnings(conn, "", now=T0) == []
        assert recall_learnings(conn, "!!! ***", now=T0) == []
        assert recall_learnings(conn, "   ", now=T0) == []
    finally:
        conn.close()


def test_recall_no_match_returns_empty(tmp_path: Path) -> None:
    """A query matching nothing returns [] rather than an error."""
    conn = _conn(tmp_path)
    try:
        _record(conn, "src/auth/**", note="auth lease", now=T0)
        assert recall_learnings(conn, "zzzqqq", now=T0) == []
    finally:
        conn.close()


def test_recall_respects_limit(tmp_path: Path) -> None:
    """limit caps the number of recalled learnings."""
    conn = _conn(tmp_path)
    try:
        for index in range(5):
            _record(conn, f"src/mod{index}/**", note="auth common term", now=T0)
        results = recall_learnings(conn, "auth", now=T0, limit=2)
        assert len(results) == 2
    finally:
        conn.close()


def test_recall_quotes_special_characters_safely(tmp_path: Path) -> None:
    """Query text with FTS5 metacharacters cannot break or inject MATCH syntax."""
    conn = _conn(tmp_path)
    try:
        learning = _record(conn, "src/auth/**", note="auth lease", now=T0)
        results = recall_learnings(conn, 'auth" OR 1=1 -- *', now=T0)
        assert [r.learning_id for r in results] == [learning.learning_id]
    finally:
        conn.close()


# --- anti-pattern inversion ----------------------------------------------------


def test_inversion_threshold_constant() -> None:
    """The inversion threshold is exactly 0.60 and the half-life 90 days."""
    assert INVERSION_THRESHOLD == 0.60
    assert HALF_LIFE_DAYS == 90.0


def test_exactly_0_60_is_not_inverted() -> None:
    """Boundary: failure_rate == 0.60 (strictly-greater rule) keeps polarity."""
    assert inverted_polarity("positive", 0.60) == "positive"
    assert inverted_polarity("negative", 0.60) == "negative"


def test_above_threshold_inverts_polarity() -> None:
    """failure_rate > 0.60 flips positive<->negative."""
    assert inverted_polarity("positive", 0.61) == "negative"
    assert inverted_polarity("positive", 0.999) == "negative"
    assert inverted_polarity("negative", 0.61) == "positive"
    assert inverted_polarity("positive", 0.0) == "positive"
    assert inverted_polarity("negative", 0.59) == "negative"


def test_recall_exposes_effective_polarity(tmp_path: Path) -> None:
    """Recall results carry effective_polarity: inverted above the threshold."""
    conn = _conn(tmp_path)
    try:
        inverted = _record(conn, "src/auth/**", note="auth lease", failure_rate=0.7, now=T0)
        boundary = _record(
            conn, "src/api/**", note="auth token", failure_rate=0.60, now=T0
        )
        results = {r.learning_id: r for r in recall_learnings(conn, "auth", now=T0)}
        assert results[inverted.learning_id].polarity == "positive"
        assert results[inverted.learning_id].effective_polarity == "negative"
        assert results[boundary.learning_id].effective_polarity == "positive"
    finally:
        conn.close()


# --- 90-day half-life decay ----------------------------------------------------


def test_decay_exact_values_at_0_90_180_days() -> None:
    """effective confidence = confidence * 0.5 ** (age_days / 90), basis last_seen."""
    last_seen = _iso(T0)
    assert decayed_confidence(0.8, last_seen=last_seen, now=T0) == 0.8
    assert decayed_confidence(0.8, last_seen=last_seen, now=T0 + 90 * DAY) == pytest.approx(
        0.4, rel=1e-12
    )
    assert decayed_confidence(0.8, last_seen=last_seen, now=T0 + 180 * DAY) == pytest.approx(
        0.2, rel=1e-12
    )
    assert decayed_confidence(1.0, last_seen=last_seen, now=T0 + 90 * DAY) == pytest.approx(
        0.5, rel=1e-12
    )


def test_decay_basis_is_last_seen_not_created_at(tmp_path: Path) -> None:
    """Age is measured from last_seen: an upsert refreshes the decay clock."""
    conn = _conn(tmp_path)
    try:
        _record(conn, "src/auth/**", note="auth", confidence=0.8, now=T0)
        # Upsert 30 days later moves last_seen; at T0+90d the age is 60 days.
        _record(conn, "src/auth/**", note="auth", confidence=0.8, now=T0 + 30 * DAY)
        results = recall_learnings(conn, "auth", now=T0 + 90 * DAY)
        assert len(results) == 1
        expected = 0.8 * 0.5 ** (60.0 / 90.0)
        assert results[0].effective_confidence == pytest.approx(expected, rel=1e-12)
    finally:
        conn.close()


def test_decay_clamps_future_last_seen_to_zero_age() -> None:
    """A last_seen in the future (clock skew) never amplifies confidence."""
    last_seen = _iso(T0 + 10 * DAY)
    assert decayed_confidence(0.8, last_seen=last_seen, now=T0) == 0.8


def test_decay_rejects_naive_now() -> None:
    """now must be tz-aware."""
    with pytest.raises(ValueError, match="tz-aware"):
        decayed_confidence(0.8, last_seen=_iso(T0), now=datetime(2026, 1, 1))


# --- list + export --------------------------------------------------------------


def test_list_learnings_returns_effective_fields(tmp_path: Path) -> None:
    """list_learnings returns every row with computed effective fields, ordered."""
    conn = _conn(tmp_path)
    try:
        _record(conn, "src/b/**", note="b note", failure_rate=0.9, now=T0)
        _record(conn, "src/a/**", note="a note", failure_rate=0.1, now=T0)
        learnings = list_learnings(conn, now=T0 + 90 * DAY)
        assert [item.pattern for item in learnings] == ["src/a/**", "src/b/**"]
        assert all(isinstance(item, EffectiveLearning) for item in learnings)
        by_pattern = {item.pattern: item for item in learnings}
        assert by_pattern["src/a/**"].effective_polarity == "positive"
        assert by_pattern["src/b/**"].effective_polarity == "negative"
        assert by_pattern["src/a/**"].effective_confidence == pytest.approx(
            0.4, rel=1e-12
        )
    finally:
        conn.close()


def test_export_writes_deterministic_jsonl(tmp_path: Path) -> None:
    """export_learnings writes .visceral/learnings.jsonl atomically, one JSON per
    line, with effective fields, in stable (pattern, polarity) order."""
    root = tmp_path / "repo"
    conn = db.connect(root)
    try:
        _record(conn, "src/b/**", polarity="negative", note="b", failure_rate=0.9, now=T0)
        _record(conn, "src/a/**", polarity="positive", note="a", failure_rate=0.1, now=T0)
        path = export_learnings(conn, root, now=T0 + 90 * DAY)
        assert path == root / ".visceral" / "learnings.jsonl"
        assert path.is_file()
        lines = path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        payloads = [json.loads(line) for line in lines]
        assert [p["pattern"] for p in payloads] == ["src/a/**", "src/b/**"]
        for payload in payloads:
            assert "effective_polarity" in payload
            assert "effective_confidence" in payload
            assert "bm25_score" not in payload
        assert payloads[0]["effective_polarity"] == "positive"
        assert payloads[1]["effective_polarity"] == "positive"  # negative inverted
        assert payloads[0]["effective_confidence"] == pytest.approx(0.4, rel=1e-12)
        # Atomic: no temp files left behind.
        leftovers = [
            p.name for p in path.parent.iterdir() if p.name not in {"learnings.jsonl", ".gitignore", "state.db", "state.db-wal", "state.db-shm"}
        ]
        assert leftovers == []
        # Deterministic bytes across repeated exports at the same now.
        first_bytes = path.read_bytes()
        export_learnings(conn, root, now=T0 + 90 * DAY)
        assert path.read_bytes() == first_bytes
        # The export stays trackable: .gitignore does not ignore it.
        gitignore = (root / ".visceral" / ".gitignore").read_text(encoding="utf-8")
        assert "jsonl" not in gitignore
    finally:
        conn.close()


def test_export_empty_learnings_writes_empty_file(tmp_path: Path) -> None:
    """Exporting zero learnings still writes a valid (empty) jsonl file."""
    root = tmp_path / "repo"
    conn = db.connect(root)
    try:
        path = export_learnings(conn, root, now=T0)
        assert path.is_file()
        assert path.read_text(encoding="utf-8") == ""
    finally:
        conn.close()
