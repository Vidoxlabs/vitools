"""Tests for visceral.errors: the WO-V1a error taxonomy (codes, exit codes, remediation)."""

from __future__ import annotations

import pytest
from visceral.errors import (
    DEFAULT_REMEDIATIONS,
    ERROR_EXIT_CODES,
    EXIT_CODE_INTERNAL,
    VisceralError,
)


def test_exit_code_taxonomy_conventions() -> None:
    """0 success / 1 internal; usage-class input errors exit 2; domain states exit >= 3."""
    assert EXIT_CODE_INTERNAL == 1
    assert ERROR_EXIT_CODES["VISCERAL_PLAN_INVALID"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_TRIAGE_INVALID"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_LEARNING_INVALID"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_UNRESOLVED_BLOCKERS"] == 3


def test_every_code_has_remediation_and_exit_code() -> None:
    """The taxonomy tables stay in sync: same key set, non-blank remediations."""
    assert set(ERROR_EXIT_CODES) == set(DEFAULT_REMEDIATIONS)
    for code, remediation in DEFAULT_REMEDIATIONS.items():
        assert remediation.strip(), f"empty remediation for {code}"


def test_of_builds_error_with_mapped_exit_code() -> None:
    """VisceralError.of maps the code to its exit code and default remediation."""
    err = VisceralError.of("VISCERAL_PLAN_INVALID", "bad plan")
    assert err.code == "VISCERAL_PLAN_INVALID"
    assert err.message == "bad plan"
    assert err.exit_code == 2
    assert err.remediation == DEFAULT_REMEDIATIONS["VISCERAL_PLAN_INVALID"]
    assert str(err) == "[VISCERAL_PLAN_INVALID] bad plan"


def test_of_rejects_unknown_code() -> None:
    """An unmapped code is a programming error, raised loudly."""
    with pytest.raises(ValueError, match="unknown error code"):
        VisceralError.of("VISCERAL_NOPE", "x")


def test_custom_remediation_overrides_default() -> None:
    """Callers can attach context-specific remediation guidance."""
    err = VisceralError.of("VISCERAL_PLAN_INVALID", "m", remediation="custom")
    assert err.remediation == "custom"
    assert err.exit_code == 2


def test_convenience_constructors() -> None:
    """Convenience constructors cannot mismatch code and exit code."""
    assert VisceralError.plan_invalid("m").code == "VISCERAL_PLAN_INVALID"
    assert VisceralError.triage_invalid("m").code == "VISCERAL_TRIAGE_INVALID"
    assert VisceralError.learning_invalid("m").code == "VISCERAL_LEARNING_INVALID"
    blockers = VisceralError.unresolved_blockers("m")
    assert blockers.code == "VISCERAL_UNRESOLVED_BLOCKERS"
    assert blockers.exit_code == 3


def test_error_raises_with_attributes() -> None:
    """VisceralError is an Exception carrying code/message/exit_code/remediation."""
    with pytest.raises(VisceralError) as excinfo:
        raise VisceralError.plan_invalid("cycle a -> b -> a")
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert excinfo.value.message == "cycle a -> b -> a"
    assert excinfo.value.exit_code == 2
    assert excinfo.value.remediation


def test_wo_v1b_codes_taxonomy() -> None:
    """WO-V1b codes: usage-class exit 2, domain blocked 3, reserved 4+ per code."""
    assert ERROR_EXIT_CODES["VISCERAL_BOOTSTRAP_INVALID"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_TASK_UNKNOWN"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_TASK_STATE"] == 3
    assert ERROR_EXIT_CODES["VISCERAL_LEASE_CONFLICT"] == 4
    assert ERROR_EXIT_CODES["VISCERAL_DOCTOR_FAILED"] == 5


def test_unresolved_blockers_remediation_references_cli_and_mcp() -> None:
    """R4-M2: the blocker remediation references the resolve-critique surfaces.

    The CLI `visceral resolve-critique` subcommand and the MCP
    `visceral_plan(resolve_critique_ids=[...])` parameter now exist, so
    the remediation points at them.
    """
    remediation = DEFAULT_REMEDIATIONS["VISCERAL_UNRESOLVED_BLOCKERS"]
    assert "resolve-critique" in remediation
    assert "resolve_critique_ids" in remediation
    assert "finalize" in remediation


def test_invalid_handoff_error_code() -> None:
    """R4-M2: VISCERAL_INVALID_HANDOFF is exit 2 with a constructor."""
    assert ERROR_EXIT_CODES["VISCERAL_INVALID_HANDOFF"] == 2
    err = VisceralError.invalid_handoff("bad handoff")
    assert err.code == "VISCERAL_INVALID_HANDOFF"
    assert err.exit_code == 2
    assert err.message == "bad handoff"
    assert err.remediation == DEFAULT_REMEDIATIONS["VISCERAL_INVALID_HANDOFF"]


def test_wo_v1b_convenience_constructors() -> None:
    """WO-V1b convenience constructors cannot mismatch code and exit code."""
    bootstrap = VisceralError.bootstrap_invalid("m")
    assert bootstrap.code == "VISCERAL_BOOTSTRAP_INVALID"
    assert bootstrap.exit_code == 2
    unknown = VisceralError.task_unknown("m")
    assert unknown.code == "VISCERAL_TASK_UNKNOWN"
    assert unknown.exit_code == 2
    state = VisceralError.task_state("m")
    assert state.code == "VISCERAL_TASK_STATE"
    assert state.exit_code == 3
    conflict = VisceralError.lease_conflict("m")
    assert conflict.code == "VISCERAL_LEASE_CONFLICT"
    assert conflict.exit_code == 4
    doctor = VisceralError.doctor_failed("m")
    assert doctor.code == "VISCERAL_DOCTOR_FAILED"
    assert doctor.exit_code == 5
