"""Error taxonomy for visceral (WO-V1a; extended by WO-V1b).

Every domain failure raises :class:`VisceralError` with a stable ``code``
that maps deterministically to a CLI exit code and to an MCP ``ToolError``
(WO-V1b wires that mapping). The taxonomy mirrors yt-md's errors.py
conventions:

Exit codes: 0 success, 1 unexpected internal error, 2 usage-class input
errors (invalid plan/triage/learning/bootstrap input, unknown run/task
ids), 3 domain blocked state (a plan finalize refused by unresolved
blocker critiques; an invalid task status transition), 4 lease contention
(a claim refused by an overlapping active lease), 5 doctor failures (one
or more offline environment checks failed).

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
    # WO-V1b additions:
    "VISCERAL_BOOTSTRAP_INVALID": 2,
    "VISCERAL_TASK_UNKNOWN": 2,
    "VISCERAL_TASK_STATE": 3,
    "VISCERAL_LEASE_CONFLICT": 4,
    "VISCERAL_DOCTOR_FAILED": 5,
    # R4-M2 additions:
    "VISCERAL_INVALID_HANDOFF": 2,
    # Provider routing & quota ledger additions:
    "VISCERAL_CONFIG_INVALID": 2,
    "VISCERAL_PROVIDER_UNAVAILABLE": 3,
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
        "Resolve every blocker-severity plan critique with "
        "'visceral resolve-critique --run-id <id> --critique-id <cid>' "
        "(CLI) or visceral_plan(resolve_critique_ids=[...]) (MCP), then "
        "re-run finalize; the gate fails closed until no blocker critique "
        "is left unresolved."
    ),
    "VISCERAL_BOOTSTRAP_INVALID": (
        "Pass a known --target (auto, claude-code, codex, cursor, mistral-vibe, "
        "antigravity, opencode) and a --root inside the repository; init-agents "
        "refuses to write outside the given root and refuses the user home."
    ),
    "VISCERAL_TASK_UNKNOWN": (
        "Pass an existing run_id (and task_id): create the run with "
        "visceral recon/plan first, then claim/checkpoint/verify against it."
    ),
    "VISCERAL_TASK_STATE": (
        "Check the task's current status with visceral status; claim requires a "
        "pending task and checkpoint/verify require the documented predecessor "
        "status (see visceral.orchestrator)."
    ),
    "VISCERAL_LEASE_CONFLICT": (
        "Another holder holds an overlapping file-pattern lease; wait for it to "
        "finish or expire (visceral unlock-stale reaps expired leases), then "
        "retry the claim."
    ),
    "VISCERAL_DOCTOR_FAILED": (
        "Read the failing check(s) in the doctor report and fix the environment "
        "(python >= 3.12, sqlite3 WAL, writable .visceral state dir, mcp and "
        "pydantic importable, git on PATH, resolvable coordination root)."
    ),
    "VISCERAL_INVALID_HANDOFF": (
        'Fix the crucible handoff.json: schema_version must be "1.0", '
        'visceral_plan.target must be "visceral", tasks must be non-empty, '
        "and every file pattern must be a safe relative POSIX path inside "
        "the coordination root (no traversal, absolute paths, or symlink "
        "escapes)."
    ),
    "VISCERAL_CONFIG_INVALID": (
        "Fix the provider routing policy (.visceral/providers.toml or "
        "--providers-config): supply a readable TOML file with version = 1 "
        "and [[providers]] entries declaring valid provider_id, vendor, "
        "harness, binary, and stages."
    ),
    "VISCERAL_PROVIDER_UNAVAILABLE": (
        "No eligible provider is available for the requested stage: ensure at "
        "least one configured CLI binary is installed on PATH, wait for active "
        "rate-limit cooldowns or 5-hour rolling request windows to reset, or "
        "adjust providers.toml."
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

    @classmethod
    def bootstrap_invalid(cls, message: str) -> VisceralError:
        """Invalid init-agents input (unknown target, root escape, home root)."""
        return cls.of("VISCERAL_BOOTSTRAP_INVALID", message)

    @classmethod
    def task_unknown(cls, message: str) -> VisceralError:
        """Unknown run_id or task_id passed to an orchestrator stage."""
        return cls.of("VISCERAL_TASK_UNKNOWN", message)

    @classmethod
    def task_state(cls, message: str) -> VisceralError:
        """Invalid task status transition (claim/checkpoint/verify ordering)."""
        return cls.of("VISCERAL_TASK_STATE", message)

    @classmethod
    def lease_conflict(cls, message: str) -> VisceralError:
        """A claim was refused by an overlapping active lease (WO-V1b)."""
        return cls.of("VISCERAL_LEASE_CONFLICT", message)

    @classmethod
    def doctor_failed(cls, message: str) -> VisceralError:
        """One or more offline doctor checks failed (WO-V1b)."""
        return cls.of("VISCERAL_DOCTOR_FAILED", message)

    @classmethod
    def invalid_handoff(cls, message: str) -> VisceralError:
        """Invalid crucible handoff.json input (R4-M2)."""
        return cls.of("VISCERAL_INVALID_HANDOFF", message)

    @classmethod
    def config_invalid(cls, message: str) -> VisceralError:
        """Invalid provider routing TOML path, syntax, or schema."""
        return cls.of("VISCERAL_CONFIG_INVALID", message)

    @classmethod
    def provider_unavailable(cls, message: str) -> VisceralError:
        """No eligible CLI provider available for the requested stage."""
        return cls.of("VISCERAL_PROVIDER_UNAVAILABLE", message)
