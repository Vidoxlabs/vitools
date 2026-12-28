"""Error taxonomy for visceral (WO-V1a; WO-V1b extends it).

Every domain failure raises :class:`VisceralError` with a stable ``code``
that maps deterministically to a CLI exit code and to an MCP ``ToolError``
(WO-V1b wires that mapping). The taxonomy mirrors yt-md's errors.py
conventions:

Exit codes: 0 success, 1 unexpected internal error, 2 usage-class input
errors (invalid plan/triage/learning input), 3 domain blocked state
(a plan finalize refused by unresolved blocker critiques). Codes 4+ are
reserved for WO-V1b (doctor failures, lease contention, verification).

The taxonomy is extensible: add a code to :data:`ERROR_EXIT_CODES` and
:data:`DEFAULT_REMEDIATIONS` (both key sets must stay equal — a test
enforces this) plus a convenience constructor on :class:`VisceralError`.
"""

from __future__ import annotations

EXIT_CODE_INTERNAL = 1

#: Deterministic mapping of every error code to its CLI exit code.
ERROR_EXIT_CODES: dict[str, int] = {
    "VISCERAL_PLAN_INVALID": 2,
    "VISCERAL_TRIAGE_INVALID": 2,
    "VISCERAL_LEARNING_INVALID": 2,
    "VISCERAL_UNRESOLVED_BLOCKERS": 3,
}

#: Default remediation guidance per error code.
DEFAULT_REMEDIATIONS: dict[str, str] = {
    "VISCERAL_PLAN_INVALID": (
        "Fix the plan input: task ids must be unique path-safe slugs, depends_on "
        "must reference existing tasks and be acyclic, and every file pattern "
        "must be a relative POSIX glob without '..', absolute paths, or blocked "
        "folders (see visceral.paths.validate_rel_pattern)."
    ),
    "VISCERAL_TRIAGE_INVALID": (
        "Pass non-negative integer inputs: estimated_files >= 0 and "
        "cross_module/ambiguity_level/risk_level each in 0..3."
    ),
    "VISCERAL_LEARNING_INVALID": (
        "Pass a non-empty pattern, polarity 'positive' or 'negative', and "
        "confidence/failure_rate as floats in [0, 1]."
    ),
    "VISCERAL_UNRESOLVED_BLOCKERS": (
        "Resolve every blocker-severity plan critique (visceral resolve) and "
        "re-run finalize; the gate fails closed until no blocker critique is "
        "left unresolved."
    ),
}


class VisceralError(Exception):
    """A domain failure with a stable code, remediation, and CLI exit code."""

    def __init__(self, code: str, message: str, remediation: str, exit_code: int) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.remediation = remediation
        self.exit_code = exit_code

    @classmethod
    def of(cls, code: str, message: str, remediation: str | None = None) -> VisceralError:
        """Build an error whose exit code comes from :data:`ERROR_EXIT_CODES`."""
        if code not in ERROR_EXIT_CODES:
            raise ValueError(f"unknown error code: {code}")
        return cls(
            code,
            message,
            remediation if remediation is not None else DEFAULT_REMEDIATIONS[code],
            ERROR_EXIT_CODES[code],
        )

    # Convenience constructors so call sites cannot mismatch code/exit code.

    @classmethod
    def plan_invalid(cls, message: str) -> VisceralError:
        """Invalid plan input (bad pattern, unknown dependency, cycle, ...)."""
        return cls.of("VISCERAL_PLAN_INVALID", message)

    @classmethod
    def triage_invalid(cls, message: str) -> VisceralError:
        """Invalid triage input (negative files, out-of-range level, ...)."""
        return cls.of("VISCERAL_TRIAGE_INVALID", message)

    @classmethod
    def learning_invalid(cls, message: str) -> VisceralError:
        """Invalid learning record input (bad polarity, out-of-range rate, ...)."""
        return cls.of("VISCERAL_LEARNING_INVALID", message)

    @classmethod
    def unresolved_blockers(cls, message: str) -> VisceralError:
        """Plan finalize refused: blocker-severity critiques remain unresolved."""
        return cls.of("VISCERAL_UNRESOLVED_BLOCKERS", message)
