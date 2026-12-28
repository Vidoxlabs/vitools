"""Error taxonomy for crucible (M1 foundation).

Every domain failure raises :class:`CrucibleError` with a stable ``code``
that maps deterministically to a CLI exit code and to an MCP ``ToolError``.
The taxonomy mirrors the visceral/yt-md errors.py conventions:

Exit codes: 0 success, 1 unexpected internal error, 2 usage-class input
errors (unsafe paths, invalid session/claim input), 3 domain blocked state
(a milestone-gated capability not yet implemented), 4 conflict (a claim or
aspect contest that fails closed), 5 doctor failures (one or more offline
environment checks failed), 6 missing optional prerequisite (the ``vectors``
or ``sandbox`` extra is not installed; raised from M3/M4).

The taxonomy is extensible: add a code to :data:`ERROR_EXIT_CODES` and
:data:`DEFAULT_REMEDIATIONS` (both key sets must stay equal — a test
enforces this) plus a convenience constructor on :class:`CrucibleError`.
"""

from __future__ import annotations

EXIT_CODE_INTERNAL = 1

#: Exit code shared by every missing-optional-prerequisite failure.
EXIT_CODE_MISSING_PREREQUISITE = 6

#: Deterministic mapping of every error code to its CLI exit code.
ERROR_EXIT_CODES: dict[str, int] = {
    "CRUCIBLE_PATH_UNSAFE": 2,
    "CRUCIBLE_SESSION_INVALID": 2,
    "CRUCIBLE_CLAIM_INVALID": 2,
    "CRUCIBLE_NOT_IMPLEMENTED": 3,
    "CRUCIBLE_CONFLICT": 4,
    "CRUCIBLE_DOCTOR_FAILED": 5,
    "CRUCIBLE_VECTORS_NOT_INSTALLED": EXIT_CODE_MISSING_PREREQUISITE,
    "CRUCIBLE_SANDBOX_NOT_INSTALLED": EXIT_CODE_MISSING_PREREQUISITE,
}

#: Default remediation guidance per error code.
DEFAULT_REMEDIATIONS: dict[str, str] = {
    "CRUCIBLE_PATH_UNSAFE": (
        "Use a relative POSIX-style path inside the session root without '..' "
        "segments, absolute escapes, symlink escapes, or VCS/harness config "
        "folders (.git, .claude, .codex, .cursor, .agents, .vibe, .opencode, "
        ".ssh — matched after NFKC + casefold folding)."
    ),
    "CRUCIBLE_SESSION_INVALID": (
        "Pass an existing session id (a short slug) and run crucible inside a "
        "git repository, or set CRUCIBLE_ROOT to the session root."
    ),
    "CRUCIBLE_CLAIM_INVALID": (
        "Pass a unique claim id slug, an existing source id, a non-empty "
        "verbatim quote, and a stance of supports, refutes, or neutral."
    ),
    "CRUCIBLE_NOT_IMPLEMENTED": (
        "This capability is milestone-gated and not implemented in M1; use the "
        "Python API modules that exist (paths, security, db, claims, handoff) "
        "or wait for the milestone that wires the command."
    ),
    "CRUCIBLE_CONFLICT": (
        "The aspect is contested by independent evidence; review the "
        "conflicting claims in the ledger and resolve the conflict explicitly "
        "instead of forcing consensus."
    ),
    "CRUCIBLE_DOCTOR_FAILED": (
        "Read the failing check(s) in the doctor report and fix the "
        "environment (python >= 3.12, sqlite3 WAL, writable session root, mcp "
        "and pydantic importable)."
    ),
    "CRUCIBLE_VECTORS_NOT_INSTALLED": (
        "Install the vectors extra (vitools-crucible[vectors]: lancedb + "
        "fastembed) to use corpus vector search; the base install stays "
        "keyword-only."
    ),
    "CRUCIBLE_SANDBOX_NOT_INSTALLED": (
        "Install the sandbox extra (vitools-crucible[sandbox]: e2b or modal) "
        "to run technique trials; the base install cannot execute trials."
    ),
}


class CrucibleError(Exception):
    """A domain failure with a stable code, remediation, and CLI exit code."""

    def __init__(self, code: str, message: str, remediation: str, exit_code: int) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.remediation = remediation
        self.exit_code = exit_code

    @classmethod
    def of(cls, code: str, message: str, remediation: str | None = None) -> CrucibleError:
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
    def path_unsafe(cls, message: str) -> CrucibleError:
        """A path failed the fail-closed containment checks."""
        return cls.of("CRUCIBLE_PATH_UNSAFE", message)

    @classmethod
    def session_invalid(cls, message: str) -> CrucibleError:
        """Invalid session input (bad id, unresolvable session root)."""
        return cls.of("CRUCIBLE_SESSION_INVALID", message)

    @classmethod
    def claim_invalid(cls, message: str) -> CrucibleError:
        """Invalid claim input (bad id, unknown source, empty quote)."""
        return cls.of("CRUCIBLE_CLAIM_INVALID", message)

    @classmethod
    def not_implemented(cls, message: str) -> CrucibleError:
        """A milestone-gated capability was called before its milestone."""
        return cls.of("CRUCIBLE_NOT_IMPLEMENTED", message)

    @classmethod
    def conflict(cls, message: str) -> CrucibleError:
        """A claim/aspect conflict that must fail closed (exit 4)."""
        return cls.of("CRUCIBLE_CONFLICT", message)

    @classmethod
    def doctor_failed(cls, message: str) -> CrucibleError:
        """One or more offline doctor checks failed (exit 5)."""
        return cls.of("CRUCIBLE_DOCTOR_FAILED", message)

    @classmethod
    def vectors_not_installed(cls, message: str) -> MissingPrerequisiteError:
        """The ``vectors`` extra is required but not installed (exit 6, M3)."""
        return MissingPrerequisiteError(
            "CRUCIBLE_VECTORS_NOT_INSTALLED",
            message,
            DEFAULT_REMEDIATIONS["CRUCIBLE_VECTORS_NOT_INSTALLED"],
            EXIT_CODE_MISSING_PREREQUISITE,
        )

    @classmethod
    def sandbox_not_installed(cls, message: str) -> MissingPrerequisiteError:
        """The ``sandbox`` extra is required but not installed (exit 6, M4)."""
        return MissingPrerequisiteError(
            "CRUCIBLE_SANDBOX_NOT_INSTALLED",
            message,
            DEFAULT_REMEDIATIONS["CRUCIBLE_SANDBOX_NOT_INSTALLED"],
            EXIT_CODE_MISSING_PREREQUISITE,
        )


class MissingPrerequisiteError(CrucibleError):
    """A required optional extra is not installed (exit 6; raised from M3/M4).

    Shared class for ``CRUCIBLE_VECTORS_NOT_INSTALLED`` and
    ``CRUCIBLE_SANDBOX_NOT_INSTALLED`` so callers can catch every
    missing-prerequisite failure with one ``except`` clause.
    """
