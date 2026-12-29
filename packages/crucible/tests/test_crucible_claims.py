"""Tests for crucible.claims (M1): atomic logging, Psi scorer, citation audit."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from crucible import db
from crucible.claims import (
    CORROBORATION_FULL_LINEAGES,
    REFUTED_THRESHOLD,
    SUPPORTED_THRESHOLD,
    TIER_WEIGHTS,
    AspectVerdict,
    CitationAudit,
    ClaimEvidence,
    ClaimInput,
    audit_report_citations,
    compute_lineage_hash,
    load_aspect_evidence,
    log_claims,
    recency_score,
    score_aspect,
    score_session_aspects,
    tier_weight,
)
from crucible.errors import CrucibleError

REFERENCE = datetime(2026, 12, 28, tzinfo=UTC)


def _conn(tmp_path: Path) -> sqlite3.Connection:
    conn = db.connect_at(tmp_path / "state.db")
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO sessions (session_id, root, created_at, updated_at) "
            "VALUES ('s1', ?, ?, ?)",
            (str(tmp_path), now, now),
        )
    return conn


def _add_source(
    conn: sqlite3.Connection,
    source_id: str,
    *,
    url: str = "",
    tier: str = "C",
    sha256: str = "deadbeef",
    published_at: str | None = None,
) -> None:
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO sources (source_id, session_id, url, domain_authority_tier, "
            "sha256, published_at, created_at) VALUES (?, 's1', ?, ?, ?, ?, ?)",
            (source_id, url, tier, sha256, published_at, db.utcnow_iso()),
        )


def test_compute_lineage_hash_deterministic() -> None:
    h1 = compute_lineage_hash("abc", "p.3", "quote")
    h2 = compute_lineage_hash("abc", "p.3", "quote")
    assert h1 == h2
    assert len(h1) == 64
    assert compute_lineage_hash("abc", "p.4", "quote") != h1
    assert compute_lineage_hash("abd", "p.3", "quote") != h1


def test_log_claims_atomic_insert(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1", url="https://a.example/x", sha256="aaaa")
        ids = log_claims(
            conn,
            "s1",
            [
                ClaimInput(
                    "c1",
                    "src1",
                    verbatim_quote="q1",
                    locator="p.1",
                    stance="supports",
                    aspect_tag="aspect-a",
                ),
                ClaimInput(
                    "c2",
                    "src1",
                    verbatim_quote="q2",
                    locator="p.2",
                    stance="refutes",
                    aspect_tag="aspect-a",
                ),
            ],
        )
        assert ids == ["c1", "c2"]
        rows = conn.execute(
            "SELECT claim_id, sha256_lineage_hash FROM claims ORDER BY claim_id"
        ).fetchall()
        assert [str(r[0]) for r in rows] == ["c1", "c2"]
        assert str(rows[0][1]) == compute_lineage_hash("aaaa", "p.1", "q1")
    finally:
        conn.close()


def test_log_claims_rolls_back_entire_batch_on_failure(tmp_path: Path) -> None:
    """One bad claim fails the WHOLE batch atomically (no partial ledger)."""
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1")
        with pytest.raises(CrucibleError) as excinfo:
            log_claims(
                conn,
                "s1",
                [
                    ClaimInput(
                        "c1", "src1", verbatim_quote="q1", stance="supports", aspect_tag="a"
                    ),
                    ClaimInput(
                        "c2",
                        "no-such-source",
                        verbatim_quote="q2",
                        stance="supports",
                        aspect_tag="a",
                    ),
                ],
            )
        assert excinfo.value.code == "CRUCIBLE_CLAIM_INVALID"
        count = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        assert int(count) == 0
    finally:
        conn.close()


@pytest.mark.parametrize(
    "bad",
    [
        ClaimInput("", "src1", verbatim_quote="q", stance="supports", aspect_tag="a"),
        ClaimInput("bad id!", "src1", verbatim_quote="q", stance="supports", aspect_tag="a"),
        ClaimInput("c1", "", verbatim_quote="q", stance="supports", aspect_tag="a"),
        ClaimInput("c1", "src1", verbatim_quote="", stance="supports", aspect_tag="a"),
        ClaimInput("c1", "src1", verbatim_quote="q", stance="maybe", aspect_tag="a"),
        ClaimInput("c1", "src1", verbatim_quote="q", stance="supports", aspect_tag=""),
    ],
)
def test_log_claims_rejects_invalid_input(tmp_path: Path, bad: ClaimInput) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1")
        with pytest.raises(CrucibleError) as excinfo:
            log_claims(conn, "s1", [bad])
        assert excinfo.value.code == "CRUCIBLE_CLAIM_INVALID"
        assert excinfo.value.exit_code == 2
    finally:
        conn.close()


def test_log_claims_rejects_duplicate_id_atomically(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1")
        log_claims(
            conn,
            "s1",
            [ClaimInput("c1", "src1", verbatim_quote="q", stance="supports", aspect_tag="a")],
        )
        with pytest.raises(CrucibleError):
            log_claims(
                conn,
                "s1",
                [ClaimInput("c1", "src1", verbatim_quote="q2", stance="supports", aspect_tag="a")],
            )
        count = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        assert int(count) == 1
    finally:
        conn.close()


def test_tier_weight_mapping() -> None:
    assert TIER_WEIGHTS == {"A": 1.0, "B": 0.7, "C": 0.4, "D": 0.1}
    assert tier_weight("A") == 1.0
    assert tier_weight("d") == 0.1  # case-insensitive
    assert tier_weight("?") == 0.0  # unknown tiers fail closed to zero


def test_recency_score() -> None:
    assert recency_score(None, REFERENCE) == 0.0
    assert recency_score("not-a-date", REFERENCE) == 0.0
    # Published at the reference instant -> full recency.
    assert recency_score("2026-12-28T00:00:00.000000+00:00", REFERENCE) == 1.0
    # Future-dated -> clamped to full recency.
    assert recency_score("2027-01-01T00:00:00.000000+00:00", REFERENCE) == 1.0
    # 5 years old -> zero (linear window).
    assert recency_score("2021-12-28T00:00:00.000000+00:00", REFERENCE) == 0.0
    # 2.5 years old -> half.
    mid = recency_score("2024-06-28T00:00:00.000000+00:00", REFERENCE)
    assert 0.4 < mid < 0.6


def _ev(
    claim_id: str,
    stance: str,
    tier: str,
    lineage: str,
    published: str | None = "2026-12-01T00:00:00.000000+00:00",
) -> ClaimEvidence:
    return ClaimEvidence(
        claim_id=claim_id,
        stance=stance,
        aspect_tag="aspect-a",
        authority_tier=tier,
        lineage_key=lineage,
        published_at=published,
    )


def test_psi_strong_independent_support_is_supported() -> None:
    evidence = [
        _ev("c1", "supports", "A", "domain-a"),
        _ev("c2", "supports", "B", "domain-b"),
        _ev("c3", "supports", "B", "domain-c"),
    ]
    verdict = score_aspect("aspect-a", evidence, REFERENCE)
    assert verdict.label == "Supported"
    assert verdict.psi >= SUPPORTED_THRESHOLD
    assert verdict.support_lineages == 3


def test_psi_circular_repetition_discounted() -> None:
    """Same-lineage sources count ONCE: 5 copies of one domain != corroboration."""
    circular = [_ev(f"c{i}", "supports", "A", "same-domain") for i in range(5)]
    verdict = score_aspect("aspect-a", circular, REFERENCE)
    assert verdict.support_lineages == 1
    # One lineage cannot reach full corroboration credit.
    assert verdict.psi < 0.5 * 1.0 + 0.3 * 1.0 + 0.2 * 1.0


def test_psi_strong_refutation_is_refuted() -> None:
    evidence = [
        _ev("c1", "refutes", "A", "domain-a"),
        _ev("c2", "refutes", "A", "domain-b"),
        _ev("c3", "refutes", "A", "domain-c"),
    ]
    verdict = score_aspect("aspect-a", evidence, REFERENCE)
    assert verdict.label == "Refuted"
    assert verdict.psi <= REFUTED_THRESHOLD


def test_psi_unresolved_tie_stays_contested() -> None:
    """Equal support and refutation never forces synthetic consensus."""
    evidence = [
        _ev("c1", "supports", "A", "domain-a"),
        _ev("c2", "refutes", "A", "domain-b"),
    ]
    verdict = score_aspect("aspect-a", evidence, REFERENCE)
    assert verdict.label == "Contested"
    assert abs(verdict.psi) < SUPPORTED_THRESHOLD


def test_psi_no_evidence_is_contested() -> None:
    verdict = score_aspect("aspect-a", [], REFERENCE)
    assert verdict.label == "Contested"
    assert verdict.psi == 0.0


def test_psi_neutral_claims_counted_not_scored() -> None:
    evidence = [
        _ev("c1", "neutral", "A", "domain-a"),
        _ev("c2", "supports", "A", "domain-b"),
        _ev("c3", "supports", "A", "domain-c"),
        _ev("c4", "supports", "A", "domain-d"),
    ]
    verdict = score_aspect("aspect-a", evidence, REFERENCE)
    assert verdict.neutral == 1
    assert verdict.label == "Supported"


def test_psi_deterministic() -> None:
    evidence = [_ev("c1", "supports", "B", "d1"), _ev("c2", "refutes", "C", "d2")]
    assert score_aspect("aspect-a", evidence, REFERENCE) == score_aspect(
        "aspect-a", evidence, REFERENCE
    )


def test_psi_formula_weights_documented() -> None:
    """Pin the exact formula: S = 0.5*A + 0.3*C + 0.2*R per stance group."""
    # One A-tier, single-lineage support published AT the reference instant:
    # A=1, C=1/3, R=1 exactly.
    evidence = [
        _ev("c1", "supports", "A", "only-domain", published="2026-12-28T00:00:00.000000+00:00")
    ]
    verdict = score_aspect("aspect-a", evidence, REFERENCE)
    expected_support = 0.5 * 1.0 + 0.3 * (1.0 / CORROBORATION_FULL_LINEAGES) + 0.2 * 1.0
    assert verdict.support_score == pytest.approx(expected_support)
    assert verdict.refute_score == 0.0
    assert verdict.psi == pytest.approx(expected_support)


def test_load_aspect_evidence_and_session_scoring(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(
            conn,
            "src1",
            url="https://WWW.Example.com/a",
            tier="A",
            sha256="aaaa",
            published_at="2026-12-01T00:00:00.000000+00:00",
        )
        _add_source(
            conn,
            "src2",
            url="https://example.com/b",
            tier="A",
            sha256="bbbb",
            published_at="2026-12-01T00:00:00.000000+00:00",
        )
        _add_source(
            conn,
            "src3",
            url="https://other.example/c",
            tier="A",
            sha256="cccc",
            published_at="2026-12-01T00:00:00.000000+00:00",
        )
        log_claims(
            conn,
            "s1",
            [
                ClaimInput(
                    "c1", "src1", verbatim_quote="q1", stance="supports", aspect_tag="aspect-a"
                ),
                ClaimInput(
                    "c2", "src2", verbatim_quote="q2", stance="supports", aspect_tag="aspect-a"
                ),
                ClaimInput(
                    "c3", "src3", verbatim_quote="q3", stance="supports", aspect_tag="aspect-b"
                ),
            ],
        )
        evidence = load_aspect_evidence(conn, "s1", "aspect-a")
        assert len(evidence) == 2
        # Same domain (case/www-insensitive) folds to ONE lineage key.
        assert evidence[0].lineage_key == evidence[1].lineage_key == "example.com"
        verdicts = score_session_aspects(conn, "s1", REFERENCE)
        assert [v.aspect_tag for v in verdicts] == ["aspect-a", "aspect-b"]
        by_tag = {v.aspect_tag: v for v in verdicts}
        # aspect-a: 2 claims but 1 lineage (circular) -> weaker than aspect-b.
        assert by_tag["aspect-a"].support_lineages == 1
        assert by_tag["aspect-b"].support_lineages == 1
        assert isinstance(by_tag["aspect-a"], AspectVerdict)
    finally:
        conn.close()


def test_audit_report_citations_verified(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1")
        log_claims(
            conn,
            "s1",
            [
                ClaimInput(
                    "c1",
                    "src1",
                    verbatim_quote="q",
                    locator="p.3",
                    stance="supports",
                    aspect_tag="a",
                )
            ],
        )
        report = "See [claim:c1] and [claim:c1@p.3] for evidence."
        audit = audit_report_citations(conn, "s1", report)
        assert isinstance(audit, CitationAudit)
        assert audit.ok is True
        assert audit.verified == ["c1"]
        assert audit.issues == []
        # Read-only: the ledger is untouched.
        count = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        assert int(count) == 1
    finally:
        conn.close()


def test_audit_report_citations_flags_unknown_and_mismatch(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        _add_source(conn, "src1")
        log_claims(
            conn,
            "s1",
            [
                ClaimInput(
                    "c1",
                    "src1",
                    verbatim_quote="q",
                    locator="p.3",
                    stance="supports",
                    aspect_tag="a",
                )
            ],
        )
        report = "[claim:c1@p.99] [claim:ghost] [claim:c1]"
        audit = audit_report_citations(conn, "s1", report)
        assert audit.ok is False
        kinds = {(issue.claim_id, issue.kind) for issue in audit.issues}
        assert ("c1", "locator_mismatch") in kinds
        assert ("ghost", "unknown_claim") in kinds
        assert audit.verified == ["c1"]
    finally:
        conn.close()


def test_audit_report_citations_ignores_non_citation_brackets(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        report = "A [markdown](https://x.example) link and [note] text."
        audit = audit_report_citations(conn, "s1", report)
        assert audit.ok is True
        assert audit.cited == []
    finally:
        conn.close()
