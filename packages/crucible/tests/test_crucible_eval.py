"""Tests for crucible.eval (M4): the Hake-gain promoter + fact-check validator.

Covers the paired skill verifier at every boundary (g = 0 exactly ->
reject; g > 0 with one regression -> reject; g > 0 with zero regressions
-> promote; pass_without = 1.0 -> undefined -> clear error; malformed /
mismatched result files -> clear error) and the offline claim-citation
STRUCTURE validator (valid report; orphan citation; locator mismatch;
malformed locator per modality incl. youtube ?t=; invalid stance label).
Fully offline and deterministic — no LLM, no network.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from crucible import claims, db, sources
from crucible.errors import CrucibleError
from crucible.eval import (
    CaseResult,
    evaluate_promotion,
    evaluate_promotion_files,
    hake_gain,
    load_results,
    validate_report_structure,
)

FIXED_NOW = "2026-12-28T12:00:00.000000+00:00"


def _now() -> str:
    return FIXED_NOW


def _write_results(path: Path, cases: list[tuple[str, bool]]) -> Path:
    path.write_text(
        json.dumps({"cases": [{"case_id": c, "passed": p} for c, p in cases]}),
        encoding="utf-8",
        newline="\n",
    )
    return path


def _results(cases: list[tuple[str, bool]]) -> list[CaseResult]:
    return [CaseResult(case_id=c, passed=p) for c, p in cases]


# --- hake-gain ------------------------------------------------------------------


def test_hake_gain_formula() -> None:
    # g = (pass_with - pass_without) / (1 - pass_without)
    assert hake_gain(0.8, 0.5) == pytest.approx(0.6)
    assert hake_gain(0.5, 0.5) == pytest.approx(0.0)
    assert hake_gain(0.4, 0.5) == pytest.approx(-0.2)
    assert hake_gain(1.0, 0.0) == pytest.approx(1.0)


def test_hake_gain_pass_without_one_is_undefined() -> None:
    """pass_without = 1.0 -> g undefined -> clear error (documented edge)."""
    with pytest.raises(CrucibleError) as excinfo:
        hake_gain(1.0, 1.0)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"
    assert "1.0" in excinfo.value.message


def test_hake_gain_rejects_out_of_range_rates() -> None:
    with pytest.raises(CrucibleError) as excinfo:
        hake_gain(1.5, 0.5)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"
    with pytest.raises(CrucibleError) as excinfo:
        hake_gain(0.5, -0.1)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"


def test_promotion_g_zero_exactly_rejects() -> None:
    """Boundary: g = 0 exactly -> reject (promotion requires g > 0)."""
    baseline = _results([("a", True), ("b", False)])
    candidate = _results([("a", True), ("b", False)])
    verdict = evaluate_promotion(baseline, candidate)
    assert verdict.g == pytest.approx(0.0)
    assert verdict.promoted is False
    assert any("g > 0" in reason for reason in verdict.reasons)


def test_promotion_positive_g_with_one_regression_rejects() -> None:
    """Boundary: g > 0 but a previously-passing case regressed -> reject."""
    baseline = _results([("a", True), ("b", True), ("c", False), ("d", False)])
    candidate = _results([("a", False), ("b", True), ("c", True), ("d", True)])
    verdict = evaluate_promotion(baseline, candidate)
    # pass_without = 0.5, pass_with = 0.75 -> g = 0.5 > 0, but "a" regressed.
    assert verdict.g == pytest.approx(0.5)
    assert verdict.promoted is False
    assert verdict.regressions == ["a"]
    assert any("regression" in reason.lower() for reason in verdict.reasons)


def test_promotion_positive_g_zero_regressions_promotes() -> None:
    """Boundary: g > 0 AND zero regressions -> promote."""
    baseline = _results([("a", True), ("b", False), ("c", False), ("d", False)])
    candidate = _results([("a", True), ("b", True), ("c", True), ("d", False)])
    verdict = evaluate_promotion(baseline, candidate)
    # pass_without = 0.25, pass_with = 0.75 -> g = 2/3 > 0, no regressions.
    assert verdict.g == pytest.approx(2.0 / 3.0)
    assert verdict.promoted is True
    assert verdict.regressions == []
    assert verdict.reasons == []


def test_promotion_negative_g_rejects() -> None:
    baseline = _results([("a", True), ("b", False)])
    candidate = _results([("a", False), ("b", False)])
    verdict = evaluate_promotion(baseline, candidate)
    assert verdict.g == pytest.approx(-1.0)
    assert verdict.promoted is False
    assert verdict.regressions == ["a"]


def test_promotion_mismatched_case_sets_rejected() -> None:
    baseline = _results([("a", True), ("b", False)])
    candidate = _results([("a", True), ("c", False)])
    with pytest.raises(CrucibleError) as excinfo:
        evaluate_promotion(baseline, candidate)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"


def test_promotion_empty_results_rejected() -> None:
    with pytest.raises(CrucibleError) as excinfo:
        evaluate_promotion([], [])
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"


def test_load_results_and_files_roundtrip(tmp_path: Path) -> None:
    baseline_path = _write_results(tmp_path / "without.json", [("a", True), ("b", False)])
    candidate_path = _write_results(tmp_path / "with.json", [("a", True), ("b", True)])
    loaded = load_results(baseline_path)
    assert loaded == [CaseResult(case_id="a", passed=True), CaseResult(case_id="b", passed=False)]
    verdict = evaluate_promotion_files(baseline_path, candidate_path)
    assert verdict.promoted is True
    assert verdict.pass_without == pytest.approx(0.5)
    assert verdict.pass_with == pytest.approx(1.0)


def test_load_results_malformed_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(CrucibleError) as excinfo:
        load_results(bad)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"
    wrong_shape = tmp_path / "shape.json"
    wrong_shape.write_text(json.dumps({"cases": [{"case_id": "a"}]}), encoding="utf-8")
    with pytest.raises(CrucibleError) as excinfo:
        load_results(wrong_shape)
    assert excinfo.value.code == "CRUCIBLE_EVAL_INVALID"


# --- fact-check -------------------------------------------------------------------


def _seed_ledger(conn: sqlite3.Connection, root: Path) -> dict[str, str]:
    """Register one source per modality + one claim each; return id maps."""
    source_ids = sources.register_sources(
        conn,
        root,
        "s1",
        [
            sources.SourceInput(
                key="https://example.com/web", url="https://example.com/web", modality="web"
            ),
            sources.SourceInput(
                key="https://youtu.be/abc", url="https://youtu.be/abc", modality="youtube"
            ),
            sources.SourceInput(
                key="https://example.com/paper.pdf",
                url="https://example.com/paper.pdf",
                modality="pdf",
            ),
            sources.SourceInput(
                key="https://github.com/x/y", url="https://github.com/x/y", modality="repo"
            ),
        ],
    )
    web_id, yt_id, pdf_id, repo_id = source_ids
    claims.log_claims(
        conn,
        "s1",
        [
            claims.ClaimInput(
                claim_id="c-web",
                source_id=web_id,
                verbatim_quote="web quote",
                stance="supports",
                aspect_tag="aspect",
                locator="https://example.com/web#L12",
            ),
            claims.ClaimInput(
                claim_id="c-yt",
                source_id=yt_id,
                verbatim_quote="yt quote",
                stance="neutral",
                aspect_tag="aspect",
                locator="https://youtu.be/abc?t=90",
            ),
            claims.ClaimInput(
                claim_id="c-pdf",
                source_id=pdf_id,
                verbatim_quote="pdf quote",
                stance="refutes",
                aspect_tag="aspect",
                locator="page 7",
            ),
            claims.ClaimInput(
                claim_id="c-repo",
                source_id=repo_id,
                verbatim_quote="repo quote",
                stance="supports",
                aspect_tag="aspect",
                locator="src/main.py#L42",
            ),
        ],
    )
    return {"web": web_id, "youtube": yt_id, "pdf": pdf_id, "repo": repo_id}


def test_fact_check_valid_report(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        _seed_ledger(conn, tmp_path)
        report = (
            "The web source says so [claim:c-web@https://example.com/web#L12].\n"
            "The video agrees at 90s [claim:c-yt@https://youtu.be/abc?t=90].\n"
            "The paper disagrees [claim:c-pdf@page 7].\n"
            "The repo implements it [claim:c-repo@src/main.py#L42].\n"
        )
        verdict = validate_report_structure(conn, "s1", report)
        assert verdict.valid is True
        assert verdict.violations == []
        assert sorted(verdict.verified) == ["c-pdf", "c-repo", "c-web", "c-yt"]
    finally:
        conn.close()


def test_fact_check_orphan_citation(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        _seed_ledger(conn, tmp_path)
        verdict = validate_report_structure(conn, "s1", "See [claim:c-ghost].\n")
        assert verdict.valid is False
        kinds = [v.kind for v in verdict.violations]
        assert kinds == ["orphan_citation"]
        assert verdict.violations[0].claim_id == "c-ghost"
    finally:
        conn.close()


def test_fact_check_locator_mismatch(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        _seed_ledger(conn, tmp_path)
        verdict = validate_report_structure(
            conn, "s1", "See [claim:c-web@https://example.com/other].\n"
        )
        assert verdict.valid is False
        assert [v.kind for v in verdict.violations] == ["locator_mismatch"]
    finally:
        conn.close()


def test_fact_check_malformed_locator_per_modality(tmp_path: Path) -> None:
    """A cited locator that matches the ledger but is malformed for the modality."""
    conn = db.connect_session(tmp_path, "s1")
    try:
        ids = _seed_ledger(conn, tmp_path)
        # Log a youtube claim whose STORED locator lacks the ?t= form.
        claims.log_claims(
            conn,
            "s1",
            [
                claims.ClaimInput(
                    claim_id="c-yt-bad",
                    source_id=ids["youtube"],
                    verbatim_quote="q",
                    stance="neutral",
                    aspect_tag="aspect",
                    locator="https://youtu.be/abc",  # no ?t= seconds
                )
            ],
        )
        verdict = validate_report_structure(
            conn, "s1", "See [claim:c-yt-bad@https://youtu.be/abc].\n"
        )
        assert verdict.valid is False
        assert [v.kind for v in verdict.violations] == ["malformed_locator"]
        assert "t=" in verdict.violations[0].detail
    finally:
        conn.close()


def test_fact_check_invalid_stance_label(tmp_path: Path) -> None:
    """A ledger row with a bogus stance label (corruption) is flagged."""
    conn = db.connect_session(tmp_path, "s1")
    try:
        ids = _seed_ledger(conn, tmp_path)
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO claims (claim_id, session_id, source_id, verbatim_quote, "
                "locator, stance, aspect_tag, sha256_lineage_hash, created_at) "
                "VALUES ('c-bad-stance', 's1', ?, 'q', '', 'maybe', 'aspect', 'x', ?)",
                (ids["web"], FIXED_NOW),
            )
        verdict = validate_report_structure(conn, "s1", "See [claim:c-bad-stance].\n")
        assert verdict.valid is False
        assert [v.kind for v in verdict.violations] == ["invalid_stance"]
    finally:
        conn.close()


def test_fact_check_no_citations_is_valid(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        _seed_ledger(conn, tmp_path)
        verdict = validate_report_structure(conn, "s1", "A report with no citations.\n")
        assert verdict.valid is True
        assert verdict.cited == []
    finally:
        conn.close()
