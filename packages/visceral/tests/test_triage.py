"""Tests for visceral.triage (WO-V1a): the deterministic 0-12 Complexity Score.

Rubric under test (mirrored from the module docstring):
- estimated_files: 0-3 -> 0 pts, 4-8 -> 1 pt, 9-20 -> 2 pts, >=21 -> 3 pts (cap 3)
- cross_module / ambiguity_level / risk_level: int level 0-3, points equal the level
- score = sum of the four factor points (0-12)
- mode: 0-2 fast_path, 3-5 lite_swarm, 6-12 full_swarm
- isolation_mode: score >= 9 -> "git_worktree", else "shared_root"
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from visceral.errors import VisceralError
from visceral.triage import (
    FAST_PATH_MAX_SCORE,
    LITE_SWARM_MAX_SCORE,
    WORKTREE_SCORE_THRESHOLD,
    TriageInput,
    TriageResult,
    assess_complexity,
)


def _assess(files: int, cross: int, ambiguity: int, risk: int) -> TriageResult:
    return assess_complexity(
        estimated_files=files,
        cross_module=cross,
        ambiguity_level=ambiguity,
        risk_level=risk,
    )


def test_zero_input_is_fast_path_on_shared_root() -> None:
    """All-zero input scores 0: fast_path, shared_root."""
    result = _assess(0, 0, 0, 0)
    assert result.score == 0
    assert result.mode == "fast_path"
    assert result.isolation_mode == "shared_root"


def test_estimated_files_bands() -> None:
    """estimated_files contributes 0/1/2/3 points across the 3/8/20 bands."""
    for files, expected in [(0, 0), (3, 0), (4, 1), (8, 1), (9, 2), (20, 2), (21, 3), (500, 3)]:
        result = _assess(files, 0, 0, 0)
        assert result.points.estimated_files == expected, f"files={files}"
        assert result.score == expected, f"files={files}"


def test_level_factors_contribute_their_level() -> None:
    """Each 0-3 level factor contributes exactly its level in points (cap 3)."""
    for level in (0, 1, 2, 3):
        result = _assess(0, level, level, level)
        assert result.points.cross_module == level
        assert result.points.ambiguity_level == level
        assert result.points.risk_level == level
        assert result.score == 3 * level


def test_points_breakdown_sums_to_score() -> None:
    """The published per-factor points always sum to the total score."""
    result = _assess(15, 2, 1, 3)
    points = result.points
    total = (
        points.estimated_files + points.cross_module + points.ambiguity_level + points.risk_level
    )
    assert total == result.score


def test_mode_boundaries() -> None:
    """Score 0-2 fast_path, 3-5 lite_swarm, 6-12 full_swarm (boundary values)."""
    cases = [
        ((1, 0, 0, 0), 0, "fast_path"),
        ((4, 1, 0, 0), 2, "fast_path"),  # 1 + 1
        ((4, 1, 1, 0), 3, "lite_swarm"),  # 1 + 1 + 1
        ((9, 2, 1, 0), 5, "lite_swarm"),  # 2 + 2 + 1
        ((9, 2, 2, 0), 6, "full_swarm"),  # 2 + 2 + 2
        ((21, 3, 3, 3), 12, "full_swarm"),  # 3 + 3 + 3 + 3
    ]
    for args, score, mode in cases:
        result = _assess(*args)
        assert result.score == score, f"args={args}"
        assert result.mode == mode, f"args={args}"
    assert FAST_PATH_MAX_SCORE == 2
    assert LITE_SWARM_MAX_SCORE == 5


def test_isolation_mode_threshold() -> None:
    """score >= 9 isolates in a git worktree; below that the root is shared."""
    assert _assess(21, 3, 2, 0).score == 8
    assert _assess(21, 3, 2, 0).isolation_mode == "shared_root"
    assert _assess(21, 3, 3, 0).score == 9
    assert _assess(21, 3, 3, 0).isolation_mode == "git_worktree"
    assert _assess(21, 3, 3, 3).isolation_mode == "git_worktree"
    assert WORKTREE_SCORE_THRESHOLD == 9


def test_max_score_is_twelve() -> None:
    """The rubric caps at 12 (3 points per factor, four factors)."""
    result = _assess(10_000, 3, 3, 3)
    assert result.score == 12
    assert result.mode == "full_swarm"


def test_deterministic_across_repeated_runs() -> None:
    """Same input -> identical result model across many repeated runs."""
    first = _assess(12, 2, 3, 1)
    for _ in range(50):
        assert _assess(12, 2, 3, 1) == first
    assert first.model_dump() == _assess(12, 2, 3, 1).model_dump()


def test_triage_input_model_validates_bounds() -> None:
    """TriageInput enforces non-negative files and 0-3 levels at model level."""
    inputs = TriageInput(estimated_files=5, cross_module=1, ambiguity_level=2, risk_level=3)
    assert inputs.estimated_files == 5
    with pytest.raises(ValidationError):
        TriageInput(estimated_files=-1, cross_module=0, ambiguity_level=0, risk_level=0)
    with pytest.raises(ValidationError):
        TriageInput(estimated_files=0, cross_module=4, ambiguity_level=0, risk_level=0)


def test_invalid_inputs_raise_clean_visceral_error() -> None:
    """Bad inputs raise VisceralError VISCERAL_TRIAGE_INVALID (exit 2), not a traceback."""
    bad_calls = [
        {"estimated_files": -1, "cross_module": 0, "ambiguity_level": 0, "risk_level": 0},
        {"estimated_files": 0, "cross_module": -1, "ambiguity_level": 0, "risk_level": 0},
        {"estimated_files": 0, "cross_module": 0, "ambiguity_level": 4, "risk_level": 0},
        {"estimated_files": 0, "cross_module": 0, "ambiguity_level": 0, "risk_level": 99},
        {"estimated_files": True, "cross_module": 0, "ambiguity_level": 0, "risk_level": 0},
        {"estimated_files": 1.5, "cross_module": 0, "ambiguity_level": 0, "risk_level": 0},
    ]
    for kwargs in bad_calls:
        with pytest.raises(VisceralError) as excinfo:
            assess_complexity(**kwargs)  # type: ignore[arg-type]
        assert excinfo.value.code == "VISCERAL_TRIAGE_INVALID", kwargs
        assert excinfo.value.exit_code == 2
        assert excinfo.value.remediation
