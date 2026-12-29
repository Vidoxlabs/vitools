"""Atomic claim ledger and the deterministic Psi conflict scorer (M1).

Claim logging
-------------
:func:`log_claims` inserts a batch of claim rows in ONE ``BEGIN IMMEDIATE``
write transaction (via :func:`crucible.db.write_transaction`): either the
whole batch lands or nothing does. Each row's ``sha256_lineage_hash`` is
computed from the source's content sha256 + the claim's locator + the
verbatim quote (:func:`compute_lineage_hash`), giving every claim a stable
lineage identity for circularity discounting and tamper detection.

The Psi conflict scorer
-----------------------
Psi scores one aspect tag across three facets, deterministically:

- **A — source authority tier**: ``TIER_WEIGHTS`` maps A=1.0, B=0.7, C=0.4,
  D=0.1 (unknown tiers fail closed to 0.0). Per stance group, A is the MAX
  tier weight in the group (the strongest evidence drives the group).
- **C — independent non-circular corroboration**: distinct ``lineage_key``
  values in the group, normalized as ``min(1, lineages /
  CORROBORATION_FULL_LINEAGES)`` (3+ independent lineages = full credit).
  The lineage key is the source's folded domain (case/www-insensitive) when
  a URL exists, else ``sha256:<content hash>`` — so same-domain or
  same-content sources (circular repetition) count ONCE.
- **R — publication recency**: per claim, ``max(0, 1 - age_days /
  RECENCY_WINDOW_DAYS)`` against a caller-supplied reference instant
  (5-year linear window; missing/unparseable/future dates clamp to 0/1).
  Per group, R is the MAX recency in the group.

Per stance group g in {supports, refutes} (neutral claims are counted but
never scored)::

    S_g = W_AUTHORITY * A_g + W_CORROBORATION * C_g + W_RECENCY * R_g
    psi = S_supports - S_refutes          # in [-1, 1]

Label thresholds: ``psi >= SUPPORTED_THRESHOLD`` -> ``Supported``;
``psi <= REFUTED_THRESHOLD`` -> ``Refuted``; anything in between —
including exact ties and empty evidence — stays ``Contested``. Unresolved
ties are PRESERVED as Contested; the scorer never forces synthetic
consensus. Weights/thresholds are owner choices recorded in
docs/decisions.md (2026-12-28, Crucible M1).

Citation audit
--------------
:func:`audit_report_citations` verifies every ``[claim:<id>]`` /
``[claim:<id>@<locator>]`` citation in a draft report against the claims
ledger (READ-ONLY: SELECTs only, prose is never mutated). Unknown claim ids
and locator mismatches are reported as issues; wired as ``claim
verify-report`` (CLI) and ``crucible_claim`` action ``verify-report`` (MCP).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from crucible.db import utcnow_iso, write_transaction
from crucible.errors import CrucibleError
from crucible.security import CITATION_RE, sha256_hex

#: Allowed claim stances.
STANCES: tuple[str, ...] = ("supports", "refutes", "neutral")

#: Authority-tier weights (facet A). Unknown tiers fail closed to 0.0.
TIER_WEIGHTS: dict[str, float] = {"A": 1.0, "B": 0.7, "C": 0.4, "D": 0.1}

#: Psi facet weights (sum to 1.0).
W_AUTHORITY = 0.5
W_CORROBORATION = 0.3
W_RECENCY = 0.2

#: Distinct lineages needed for full corroboration credit (facet C).
CORROBORATION_FULL_LINEAGES = 3

#: Linear recency window in days (facet R): 5 years.
RECENCY_WINDOW_DAYS = 1825.0

#: Label thresholds on psi.
SUPPORTED_THRESHOLD = 0.15
REFUTED_THRESHOLD = -0.15

#: Claim ids are short slugs (same shape as session ids).
_CLAIM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class ClaimInput:
    """One claim to log atomically."""

    claim_id: str
    source_id: str
    verbatim_quote: str
    stance: str = "neutral"
    aspect_tag: str = ""
    locator: str = ""
    node_id: str | None = None


@dataclass(frozen=True)
class ClaimEvidence:
    """One claim joined with its source, ready for Psi scoring."""

    claim_id: str
    stance: str
    aspect_tag: str
    authority_tier: str
    lineage_key: str
    published_at: str | None


@dataclass(frozen=True)
class AspectVerdict:
    """The deterministic Psi verdict for one aspect tag."""

    aspect_tag: str
    psi: float
    label: str  # "Supported" | "Contested" | "Refuted"
    support_score: float
    refute_score: float
    supporting: int
    refuting: int
    neutral: int
    support_lineages: int
    refute_lineages: int


@dataclass(frozen=True)
class CitationIssue:
    """One citation problem found by the read-only audit."""

    citation: str
    claim_id: str
    kind: str  # "unknown_claim" | "locator_mismatch"
    detail: str


@dataclass(frozen=True)
class CitationAudit:
    """The read-only citation-audit result for one draft report."""

    session_id: str
    cited: list[str]
    verified: list[str]
    issues: list[CitationIssue]

    @property
    def ok(self) -> bool:
        """True exactly when every citation verified cleanly."""
        return not self.issues


def compute_lineage_hash(source_sha256: str, locator: str, quote: str) -> str:
    """The claim lineage hash: sha256 over ``source_sha256\nlocator\nquote``.

    Canonical newline-joined UTF-8 input, so the hash is deterministic
    across platforms and processes.
    """
    return sha256_hex(f"{source_sha256}\n{locator}\n{quote}")


def _validate_claim(claim: ClaimInput) -> None:
    """Fail-closed validation of one claim input (raises CRUCIBLE_CLAIM_INVALID)."""
    if not claim.claim_id or not _CLAIM_ID_RE.match(claim.claim_id):
        raise CrucibleError.claim_invalid(
            f"claim id {claim.claim_id!r} must match {_CLAIM_ID_RE.pattern}"
        )
    if not claim.source_id:
        raise CrucibleError.claim_invalid(f"claim {claim.claim_id!r} has an empty source id")
    if not claim.verbatim_quote:
        raise CrucibleError.claim_invalid(f"claim {claim.claim_id!r} has an empty verbatim quote")
    if claim.stance not in STANCES:
        raise CrucibleError.claim_invalid(
            f"claim {claim.claim_id!r} stance {claim.stance!r} must be one of {STANCES}"
        )
    if not claim.aspect_tag:
        raise CrucibleError.claim_invalid(f"claim {claim.claim_id!r} has an empty aspect tag")


def log_claims(conn: sqlite3.Connection, session_id: str, claims: list[ClaimInput]) -> list[str]:
    """Insert a batch of claims in ONE write transaction; return the claim ids.

    All inputs are validated BEFORE the transaction; the inserts (plus the
    source sha256 lookups needed for lineage hashes) run inside a single
    ``BEGIN IMMEDIATE`` transaction, so a failure anywhere rolls the whole
    batch back — the ledger never holds a partial batch. Unknown source ids,
    unknown session ids, and duplicate claim ids raise
    ``CRUCIBLE_CLAIM_INVALID`` (exit 2).
    """
    for claim in claims:
        _validate_claim(claim)
    claim_ids = [claim.claim_id for claim in claims]
    if len(set(claim_ids)) != len(claim_ids):
        raise CrucibleError.claim_invalid("duplicate claim id within the batch")
    try:
        with write_transaction(conn):
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if row is None:
                raise CrucibleError.claim_invalid(f"unknown session id {session_id!r}")
            for claim in claims:
                source = conn.execute(
                    "SELECT sha256 FROM sources WHERE source_id = ? AND session_id = ?",
                    (claim.source_id, session_id),
                ).fetchone()
                if source is None:
                    raise CrucibleError.claim_invalid(
                        f"claim {claim.claim_id!r} references unknown source "
                        f"{claim.source_id!r} in session {session_id!r}"
                    )
                if claim.node_id is not None:
                    node = conn.execute(
                        "SELECT 1 FROM dag_nodes WHERE node_id = ? AND session_id = ?",
                        (claim.node_id, session_id),
                    ).fetchone()
                    if node is None:
                        raise CrucibleError.claim_invalid(
                            f"claim {claim.claim_id!r} references unknown node "
                            f"{claim.node_id!r} in session {session_id!r}"
                        )
                lineage = compute_lineage_hash(str(source[0]), claim.locator, claim.verbatim_quote)
                conn.execute(
                    "INSERT INTO claims (claim_id, session_id, source_id, node_id, "
                    "verbatim_quote, locator, stance, aspect_tag, "
                    "sha256_lineage_hash, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        claim.claim_id,
                        session_id,
                        claim.source_id,
                        claim.node_id,
                        claim.verbatim_quote,
                        claim.locator,
                        claim.stance,
                        claim.aspect_tag,
                        lineage,
                        utcnow_iso(),
                    ),
                )
    except sqlite3.IntegrityError as exc:
        raise CrucibleError.claim_invalid(f"claim insert failed: {exc}") from exc
    return claim_ids


def tier_weight(tier: str) -> float:
    """The facet-A weight for an authority tier (unknown tiers -> 0.0)."""
    return TIER_WEIGHTS.get(tier.strip().upper(), 0.0)


def recency_score(published_at: str | None, reference: datetime) -> float:
    """The facet-R recency score of one publication date in [0, 1].

    Linear over :data:`RECENCY_WINDOW_DAYS` (5 years): published at the
    reference instant scores 1.0, at or beyond the window scores 0.0.
    Missing or unparseable dates score 0.0 (fail closed); future-dated
    publications clamp to 1.0. ``reference`` must be timezone-aware.
    """
    if not published_at:
        return 0.0
    try:
        published = datetime.fromisoformat(published_at)
    except ValueError:
        return 0.0
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    age_days = (reference - published).total_seconds() / 86400.0
    if age_days <= 0:
        return 1.0
    return max(0.0, 1.0 - age_days / RECENCY_WINDOW_DAYS)


def domain_lineage_key(url: str, sha256: str) -> str:
    """The circularity-discount lineage key for one source.

    The folded domain (lowercased, ``www.`` stripped) when a URL exists —
    same-domain sources count ONCE — else ``sha256:<hash>`` so identical
    content retrieved from different URLs still counts once.
    """
    if url:
        try:
            host = urlsplit(url).netloc or urlsplit(url).path
        except ValueError:
            host = ""
        host = host.strip().lower()
        if host.startswith("www."):
            host = host[len("www.") :]
        if host:
            return host
    return f"sha256:{sha256}"


def _group_score(group: list[ClaimEvidence], reference: datetime) -> tuple[float, int]:
    """The Psi group score S_g and the distinct lineage count for one stance."""
    if not group:
        return 0.0, 0
    authority = max(tier_weight(item.authority_tier) for item in group)
    lineages = {item.lineage_key for item in group}
    corroboration = min(1.0, len(lineages) / CORROBORATION_FULL_LINEAGES)
    recency = max(recency_score(item.published_at, reference) for item in group)
    score = W_AUTHORITY * authority + W_CORROBORATION * corroboration + W_RECENCY * recency
    return score, len(lineages)


def score_aspect(
    aspect_tag: str, evidence: list[ClaimEvidence], reference: datetime
) -> AspectVerdict:
    """Score one aspect tag deterministically; see the module docstring for Psi.

    Neutral-stance claims are counted but never scored. Unresolved ties
    (including empty evidence) stay ``Contested``.
    """
    supports = [item for item in evidence if item.stance == "supports"]
    refutes = [item for item in evidence if item.stance == "refutes"]
    neutral = [item for item in evidence if item.stance == "neutral"]
    support_score, support_lineages = _group_score(supports, reference)
    refute_score, refute_lineages = _group_score(refutes, reference)
    psi = support_score - refute_score
    if psi >= SUPPORTED_THRESHOLD:
        label = "Supported"
    elif psi <= REFUTED_THRESHOLD:
        label = "Refuted"
    else:
        label = "Contested"
    return AspectVerdict(
        aspect_tag=aspect_tag,
        psi=psi,
        label=label,
        support_score=support_score,
        refute_score=refute_score,
        supporting=len(supports),
        refuting=len(refutes),
        neutral=len(neutral),
        support_lineages=support_lineages,
        refute_lineages=refute_lineages,
    )


def load_aspect_evidence(
    conn: sqlite3.Connection, session_id: str, aspect_tag: str
) -> list[ClaimEvidence]:
    """Load one aspect's claims joined with their sources (read-only)."""
    rows = conn.execute(
        "SELECT c.claim_id, c.stance, c.aspect_tag, s.domain_authority_tier, "
        "s.url, s.sha256, s.published_at "
        "FROM claims c JOIN sources s ON c.source_id = s.source_id "
        "WHERE c.session_id = ? AND c.aspect_tag = ? ORDER BY c.claim_id",
        (session_id, aspect_tag),
    ).fetchall()
    return [
        ClaimEvidence(
            claim_id=str(row[0]),
            stance=str(row[1]),
            aspect_tag=str(row[2]),
            authority_tier=str(row[3]),
            lineage_key=domain_lineage_key(str(row[4] or ""), str(row[5] or "")),
            published_at=str(row[6]) if row[6] is not None else None,
        )
        for row in rows
    ]


def score_session_aspects(
    conn: sqlite3.Connection, session_id: str, reference: datetime
) -> list[AspectVerdict]:
    """Score every non-empty aspect tag of a session, sorted by tag (read-only)."""
    rows = conn.execute(
        "SELECT DISTINCT aspect_tag FROM claims "
        "WHERE session_id = ? AND aspect_tag <> '' ORDER BY aspect_tag",
        (session_id,),
    ).fetchall()
    return [
        score_aspect(str(row[0]), load_aspect_evidence(conn, session_id, str(row[0])), reference)
        for row in rows
    ]


def audit_report_citations(
    conn: sqlite3.Connection, session_id: str, report_text: str
) -> CitationAudit:
    """Verify every ``[claim:<id>][@<locator>]`` citation against the ledger.

    READ-ONLY: only SELECTs run and the report prose is never mutated (the
    function returns an audit, not a rewritten report). A citation verifies
    when the claim id exists in this session's ledger and — when a locator
    is given — matches the stored locator exactly. Unknown ids and locator
    mismatches are reported as issues; bracketed text that is not in the
    canonical ``[claim:...]`` form is ignored.
    """
    cited: list[str] = []
    verified: list[str] = []
    issues: list[CitationIssue] = []
    for match in CITATION_RE.finditer(report_text):
        claim_id = match.group(1)
        locator = match.group(2)
        citation = match.group(0)
        if claim_id not in cited:
            cited.append(claim_id)
        row = conn.execute(
            "SELECT locator FROM claims WHERE claim_id = ? AND session_id = ?",
            (claim_id, session_id),
        ).fetchone()
        if row is None:
            issues.append(
                CitationIssue(
                    citation=citation,
                    claim_id=claim_id,
                    kind="unknown_claim",
                    detail=f"claim {claim_id!r} is not in session {session_id!r}'s ledger",
                )
            )
            continue
        stored_locator = str(row[0])
        if locator is not None and locator.strip() != stored_locator:
            issues.append(
                CitationIssue(
                    citation=citation,
                    claim_id=claim_id,
                    kind="locator_mismatch",
                    detail=(
                        f"claim {claim_id!r} locator {locator.strip()!r} does not match "
                        f"the ledger locator {stored_locator!r}"
                    ),
                )
            )
            continue
        if claim_id not in verified:
            verified.append(claim_id)
    return CitationAudit(session_id=session_id, cited=cited, verified=verified, issues=issues)
