"""The Hake-gain evaluator and the offline fact-check validator (M4).

``hake-gain`` (paired skill verifier)
--------------------------------------
:func:`hake_gain` computes the paired gain ``g = (pass_with -
pass_without) / (1 - pass_without)`` from two deterministic result sets
(pass rates as fractions of paired cases). Edge cases (documented, all
fail closed with ``CRUCIBLE_EVAL_INVALID``, exit 2):

- ``pass_without == 1.0`` -> ``g`` is UNDEFINED (division by zero); the
  baseline already passes everything, so no skill can show gain —
  rejected with a clear error rather than a silent inf/nan.
- rates outside ``[0, 1]`` -> rejected.
- empty result sets -> rejected (a pass rate of zero cases is undefined).
- mismatched case-id sets between baseline and candidate -> rejected
  (the pairing must be exact).

:func:`evaluate_promotion` applies the promotion rule: **PROMOTION
REQUIRES ``g > 0`` AND zero regressions** (no previously-passing case
may fail with the candidate skill); otherwise the verdict is rejected
with structured reasons. Input is two result files (JSON
``{"cases": [{"case_id": str, "passed": bool}, ...]}``) via
:func:`evaluate_promotion_files`, or in-memory :class:`CaseResult`
lists — fully offline and deterministic.

``fact-check`` (offline claim-citation STRUCTURE validator)
-----------------------------------------------------------
:func:`validate_report_structure` validates a draft report's
claim-citation structure against the claims ledger WITHOUT any LLM or
network: every ``[claim:...]`` reference must resolve (via M1's
:func:`crucible.claims.audit_report_citations` / ``CITATION_RE`` —
unknown ids are reported as ``orphan_citation``), every citation
locator must be well-formed for the claim's source modality, every
cited claim's stance label must be valid, and locator mismatches against
the ledger are reported. Locator well-formedness per modality (M4's
documented choice; M1-M3 stored locators as free text except youtube):

- ``youtube``: ``<watch-url>?t=<seconds>`` (or ``&t=``) — the form
  :func:`crucible.enrich.youtube_locator` produces;
- ``web``: an ``http(s)://`` URL (optionally with a ``#L<n>`` fragment);
- ``pdf``: ``page <n>`` or ``#page=<n>``;
- ``repo``: a path with a ``#L<n>`` line anchor or ``path:<n>``.

A citation carrying NO locator is structurally fine (the audit verifies
id resolution only). The verdict is ``valid`` exactly when there are no
structural violations.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from crucible import claims
from crucible.errors import CrucibleError
from crucible.security import CITATION_RE

#: Locator well-formedness patterns per source modality (M4 choice).
YOUTUBE_LOCATOR_RE = re.compile(r"^https?://\S+[?&]t=\d+(\.\d+)?$")
WEB_LOCATOR_RE = re.compile(r"^https?://\S+$")
PDF_LOCATOR_RE = re.compile(r"^(page \d+|#page=\d+)$")
REPO_LOCATOR_RE = re.compile(r"^(?:\S+#L\d+|\S+:\d+)$")

_LOCATOR_RES: dict[str, re.Pattern[str]] = {
    "youtube": YOUTUBE_LOCATOR_RE,
    "web": WEB_LOCATOR_RE,
    "pdf": PDF_LOCATOR_RE,
    "repo": REPO_LOCATOR_RE,
}

_LOCATOR_HINTS: dict[str, str] = {
    "youtube": "a <watch-url>?t=<seconds> locator",
    "web": "an http(s):// URL locator",
    "pdf": "a 'page <n>' or '#page=<n>' locator",
    "repo": "a path#L<n> or path:<n> locator",
}


# ---------------------------------------------------------------------------
# hake-gain
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseResult:
    """One paired case outcome."""

    case_id: str
    passed: bool


@dataclass(frozen=True)
class PromotionVerdict:
    """The structured promotion verdict (promoted exactly per the rule)."""

    promoted: bool
    g: float
    pass_with: float
    pass_without: float
    regressions: list[str]
    reasons: list[str]


def _validate_rate(rate: float, label: str) -> None:
    if not (0.0 <= rate <= 1.0):
        raise CrucibleError.eval_invalid(f"{label} pass rate {rate} outside [0.0, 1.0]")


def hake_gain(pass_with: float, pass_without: float) -> float:
    """``g = (pass_with - pass_without) / (1 - pass_without)``.

    ``pass_without == 1.0`` makes ``g`` undefined (the baseline already
    passes everything) and raises ``CRUCIBLE_EVAL_INVALID`` with a clear
    message — documented edge, fail closed.
    """
    _validate_rate(pass_with, "pass_with")
    _validate_rate(pass_without, "pass_without")
    if pass_without == 1.0:
        raise CrucibleError.eval_invalid(
            "hake-gain is undefined when pass_without = 1.0 (the baseline "
            "already passes every case, so no candidate can show gain); "
            "re-baseline against a harder case set"
        )
    return (pass_with - pass_without) / (1.0 - pass_without)


def load_results(path: Path) -> list[CaseResult]:
    """Load one result file (JSON ``{"cases": [...]}``); fail closed."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CrucibleError.eval_invalid(f"result file {path.name!r} unreadable: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CrucibleError.eval_invalid(f"result file {path.name!r} is malformed: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise CrucibleError.eval_invalid(
            f"result file {path.name!r} must be a JSON object with a 'cases' array"
        )
    results: list[CaseResult] = []
    for index, item in enumerate(data["cases"]):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("case_id"), str)
            or not isinstance(item.get("passed"), bool)
        ):
            raise CrucibleError.eval_invalid(
                f"result file {path.name!r} case {index} must be {{'case_id': str, 'passed': bool}}"
            )
        results.append(CaseResult(case_id=item["case_id"], passed=item["passed"]))
    return results


def _pass_rate(results: Sequence[CaseResult]) -> float:
    if not results:
        raise CrucibleError.eval_invalid(
            "empty result set: a pass rate over zero cases is undefined"
        )
    return sum(1 for r in results if r.passed) / len(results)


def evaluate_promotion(
    baseline: Sequence[CaseResult], candidate: Sequence[CaseResult]
) -> PromotionVerdict:
    """The paired promotion verdict: ``g > 0`` AND zero regressions.

    The case-id sets must match exactly (exact pairing); regressions are
    the case ids passing in the baseline but failing in the candidate.
    """
    baseline_ids = [r.case_id for r in baseline]
    candidate_ids = [r.case_id for r in candidate]
    if set(baseline_ids) != set(candidate_ids) or len(baseline_ids) != len(candidate_ids):
        raise CrucibleError.eval_invalid(
            "baseline and candidate case-id sets must match exactly for paired "
            f"hake-gain (baseline-only: {sorted(set(baseline_ids) - set(candidate_ids))}, "
            f"candidate-only: {sorted(set(candidate_ids) - set(baseline_ids))})"
        )
    pass_without = _pass_rate(baseline)
    pass_with = _pass_rate(candidate)
    g = hake_gain(pass_with, pass_without)
    candidate_by_id = {r.case_id: r.passed for r in candidate}
    regressions = sorted(r.case_id for r in baseline if r.passed and not candidate_by_id[r.case_id])
    reasons: list[str] = []
    if g <= 0:
        reasons.append(f"g = {g:.6f} is not > 0 (promotion requires g > 0)")
    if regressions:
        reasons.append(
            f"{len(regressions)} regression(s): previously-passing cases now fail: "
            + ", ".join(regressions)
        )
    return PromotionVerdict(
        promoted=not reasons,
        g=g,
        pass_with=pass_with,
        pass_without=pass_without,
        regressions=regressions,
        reasons=reasons,
    )


def evaluate_promotion_files(baseline_path: Path, candidate_path: Path) -> PromotionVerdict:
    """Load two result files and evaluate the paired promotion verdict."""
    return evaluate_promotion(load_results(baseline_path), load_results(candidate_path))


# ---------------------------------------------------------------------------
# fact-check
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FactViolation:
    """One structural violation of a draft report's citation structure."""

    kind: str  # orphan_citation | locator_mismatch | malformed_locator | invalid_stance
    citation: str
    claim_id: str
    detail: str


@dataclass(frozen=True)
class FactCheckVerdict:
    """The structured fact-check verdict (valid exactly when no violations)."""

    valid: bool
    cited: list[str]
    verified: list[str]
    violations: list[FactViolation]


def validate_report_structure(
    conn: sqlite3.Connection, session_id: str, report_text: str
) -> FactCheckVerdict:
    """Validate a draft report's claim-citation STRUCTURE against the ledger.

    Read-only (SELECTs only; the report prose is never mutated). Every
    ``[claim:<id>][@<locator>]`` reference must resolve in this session's
    ledger (unknown ids -> ``orphan_citation``), a carried locator must
    match the stored one (``locator_mismatch``) and be well-formed for
    the claim's source modality (``malformed_locator``), and the cited
    claim's stance label must be one of ``claims.STANCES``
    (``invalid_stance``). No LLM, no network.
    """
    audit = claims.audit_report_citations(conn, session_id, report_text)
    violations: list[FactViolation] = []
    for issue in audit.issues:
        kind = "orphan_citation" if issue.kind == "unknown_claim" else issue.kind
        violations.append(
            FactViolation(
                kind=kind,
                citation=issue.citation,
                claim_id=issue.claim_id,
                detail=issue.detail,
            )
        )
    # Structural hygiene over every RESOLVED citation: stance labels and
    # per-modality locator well-formedness (joined claims -> sources).
    for match in CITATION_RE.finditer(report_text):
        claim_id = match.group(1)
        locator = match.group(2)
        citation = match.group(0)
        row = conn.execute(
            "SELECT c.stance, c.locator, s.modality FROM claims c "
            "JOIN sources s ON c.source_id = s.source_id "
            "WHERE c.claim_id = ? AND c.session_id = ?",
            (claim_id, session_id),
        ).fetchone()
        if row is None:
            continue  # already reported as orphan_citation above
        stance, _stored_locator, modality = str(row[0]), str(row[1]), str(row[2])
        if stance not in claims.STANCES:
            violations.append(
                FactViolation(
                    kind="invalid_stance",
                    citation=citation,
                    claim_id=claim_id,
                    detail=(
                        f"claim {claim_id!r} carries stance {stance!r}, outside the "
                        f"valid labels {list(claims.STANCES)}"
                    ),
                )
            )
        if locator is not None:
            pattern = _LOCATOR_RES.get(modality)
            if pattern is not None and not pattern.match(locator.strip()):
                violations.append(
                    FactViolation(
                        kind="malformed_locator",
                        citation=citation,
                        claim_id=claim_id,
                        detail=(
                            f"locator {locator.strip()!r} is not well-formed for "
                            f"modality {modality!r}: expected {_LOCATOR_HINTS[modality]}"
                        ),
                    )
                )
    return FactCheckVerdict(
        valid=not violations,
        cited=audit.cited,
        verified=audit.verified,
        violations=violations,
    )


__all__ = [
    "CaseResult",
    "FactCheckVerdict",
    "FactViolation",
    "PromotionVerdict",
    "evaluate_promotion",
    "evaluate_promotion_files",
    "hake_gain",
    "load_results",
    "validate_report_structure",
]
