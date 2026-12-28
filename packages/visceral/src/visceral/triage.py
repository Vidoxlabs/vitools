"""Deterministic triage: the 0-12 Complexity Score and mode mapping (WO-V1a).

The Complexity Score is a PURE function of four inputs — no randomness, no
wall-clock, no I/O — so two runs on the same input always agree (a test
repeats the call 50x and compares full result models).

Scoring rubric (exact weights and caps; each factor contributes points,
the score is their sum, maximum 12):

- ``estimated_files`` (int >= 0): 0 points for 0-3 files, 1 point for
  4-8, 2 points for 9-20, 3 points for 21 or more (cap 3).
- ``cross_module`` (int level 0-3): points equal the level (cap 3).
  0 = single module, 3 = cross-cutting across many modules.
- ``ambiguity_level`` (int level 0-3): points equal the level (cap 3).
  0 = fully specified, 3 = highly ambiguous requirements.
- ``risk_level`` (int level 0-3): points equal the level (cap 3).
  0 = trivial blast radius, 3 = high-risk changes.

Mode mapping (score bands):

- 0-2  -> ``fast_path``   (no swarm; one worker in the shared root)
- 3-5  -> ``lite_swarm``  (small wave swarm)
- 6-12 -> ``full_swarm``  (full wave swarm + Red-Team critique gate)

Isolation mode: score >= 9 -> ``"git_worktree"`` (each worker gets an
isolated worktree); below 9 -> ``"shared_root"`` (workers share the
coordination root and rely on file-pattern leases). The threshold is the
:data:`WORKTREE_SCORE_THRESHOLD` constant.

Input validation: :func:`assess_complexity` builds a :class:`TriageInput`
pydantic model (strict ints: bools and floats are rejected, files >= 0,
levels in 0..3) and converts any :class:`pydantic.ValidationError` into a
clean :class:`visceral.errors.VisceralError` with code
``VISCERAL_TRIAGE_INVALID`` (exit 2).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from visceral.errors import VisceralError

#: Maximum value of each bounded level input (cross_module/ambiguity/risk).
MAX_LEVEL = 3

#: Highest score still mapped to ``fast_path`` (0-2).
FAST_PATH_MAX_SCORE = 2

#: Highest score still mapped to ``lite_swarm`` (3-5); 6-12 is ``full_swarm``.
LITE_SWARM_MAX_SCORE = 5

#: Score at or above which isolation switches to ``git_worktree``.
WORKTREE_SCORE_THRESHOLD = 9

#: estimated_files band edges: <=3 -> 0 pts, <=8 -> 1, <=20 -> 2, else 3.
_FILES_BAND_ONE_MAX = 3
_FILES_BAND_TWO_MAX = 8
_FILES_BAND_THREE_MAX = 20

Mode = Literal["fast_path", "lite_swarm", "full_swarm"]
IsolationMode = Literal["shared_root", "git_worktree"]


class TriageInput(BaseModel):
    """The four triage inputs, validated (strict ints, bounded levels)."""

    model_config = ConfigDict(frozen=True)

    estimated_files: int = Field(strict=True, ge=0)
    cross_module: int = Field(strict=True, ge=0, le=MAX_LEVEL)
    ambiguity_level: int = Field(strict=True, ge=0, le=MAX_LEVEL)
    risk_level: int = Field(strict=True, ge=0, le=MAX_LEVEL)


class FactorPoints(BaseModel):
    """Per-factor point contributions; always sums to :attr:`TriageResult.score`."""

    model_config = ConfigDict(frozen=True)

    estimated_files: int
    cross_module: int
    ambiguity_level: int
    risk_level: int


class TriageResult(BaseModel):
    """The deterministic outcome of triage: score, mode, isolation, points."""

    model_config = ConfigDict(frozen=True)

    score: int
    mode: Mode
    isolation_mode: IsolationMode
    points: FactorPoints


def _files_points(estimated_files: int) -> int:
    """Points for the estimated_files band (0-3, capped at 3)."""
    if estimated_files <= _FILES_BAND_ONE_MAX:
        return 0
    if estimated_files <= _FILES_BAND_TWO_MAX:
        return 1
    if estimated_files <= _FILES_BAND_THREE_MAX:
        return 2
    return 3


def _score(inputs: TriageInput) -> TriageResult:
    """Pure rubric application on an already-validated input model."""
    points = FactorPoints(
        estimated_files=_files_points(inputs.estimated_files),
        cross_module=inputs.cross_module,
        ambiguity_level=inputs.ambiguity_level,
        risk_level=inputs.risk_level,
    )
    score = (
        points.estimated_files + points.cross_module + points.ambiguity_level + points.risk_level
    )
    if score <= FAST_PATH_MAX_SCORE:
        mode: Mode = "fast_path"
    elif score <= LITE_SWARM_MAX_SCORE:
        mode = "lite_swarm"
    else:
        mode = "full_swarm"
    isolation: IsolationMode = (
        "git_worktree" if score >= WORKTREE_SCORE_THRESHOLD else "shared_root"
    )
    return TriageResult(score=score, mode=mode, isolation_mode=isolation, points=points)


def assess_complexity(
    *,
    estimated_files: int,
    cross_module: int,
    ambiguity_level: int,
    risk_level: int,
) -> TriageResult:
    """Score the four inputs and map to a mode; deterministic and pure.

    Raises :class:`VisceralError` with code ``VISCERAL_TRIAGE_INVALID``
    (exit 2) when any input fails validation (negative files, level outside
    0..3, non-integer values such as bools or floats).
    """
    try:
        inputs = TriageInput(
            estimated_files=estimated_files,
            cross_module=cross_module,
            ambiguity_level=ambiguity_level,
            risk_level=risk_level,
        )
    except ValidationError as exc:
        raise VisceralError.triage_invalid(
            f"invalid triage input: {_format_validation_error(exc)}"
        ) from exc
    return _score(inputs)


def _format_validation_error(exc: ValidationError) -> str:
    """Compact one-line summary of a pydantic ValidationError."""
    parts = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)
