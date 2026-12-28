"""Tests for crucible.errors (M1 foundation)."""

from __future__ import annotations

import pytest
from crucible.errors import (
    DEFAULT_REMEDIATIONS,
    ERROR_EXIT_CODES,
    CrucibleError,
    MissingPrerequisiteError,
)


def test_error_exit_codes_cover_expected_m1_codes() -> None:
    """The M1 codes map to their spec-mandated exit codes."""
    assert ERROR_EXIT_CODES["CRUCIBLE_PATH_UNSAFE"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_SESSION_INVALID"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_CLAIM_INVALID"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_CONFLICT"] == 4
    assert ERROR_EXIT_CODES["CRUCIBLE_VECTORS_NOT_INSTALLED"] == 6
    assert ERROR_EXIT_CODES["CRUCIBLE_SANDBOX_NOT_INSTALLED"] == 6


def test_remediations_key_set_matches_exit_codes() -> None:
    """Every code has a remediation and vice versa (drift guard)."""
    assert set(DEFAULT_REMEDIATIONS) == set(ERROR_EXIT_CODES)


def test_of_builds_error_with_mapped_exit_code() -> None:
    err = CrucibleError.of("CRUCIBLE_PATH_UNSAFE", "bad path")
    assert err.code == "CRUCIBLE_PATH_UNSAFE"
    assert err.message == "bad path"
    assert err.exit_code == 2
    assert err.remediation == DEFAULT_REMEDIATIONS["CRUCIBLE_PATH_UNSAFE"]
    assert "[CRUCIBLE_PATH_UNSAFE]" in str(err)


def test_of_rejects_unknown_code() -> None:
    with pytest.raises(ValueError, match="unknown error code"):
        CrucibleError.of("CRUCIBLE_NOPE", "x")


def test_missing_prerequisite_class_shared_by_exit_6_codes() -> None:
    """Both not-installed codes share the missing-prerequisite class (exit 6)."""
    vectors = CrucibleError.vectors_not_installed("lancedb missing")
    sandbox = CrucibleError.sandbox_not_installed("e2b missing")
    assert isinstance(vectors, MissingPrerequisiteError)
    assert isinstance(sandbox, MissingPrerequisiteError)
    assert isinstance(vectors, CrucibleError)
    assert vectors.exit_code == 6
    assert sandbox.exit_code == 6
    assert vectors.code == "CRUCIBLE_VECTORS_NOT_INSTALLED"
    assert sandbox.code == "CRUCIBLE_SANDBOX_NOT_INSTALLED"


def test_convenience_constructors_map_codes() -> None:
    assert CrucibleError.path_unsafe("x").code == "CRUCIBLE_PATH_UNSAFE"
    assert CrucibleError.session_invalid("x").exit_code == 2
    assert CrucibleError.claim_invalid("x").exit_code == 2
    assert CrucibleError.conflict("x").exit_code == 4
    assert CrucibleError.not_implemented("x").exit_code == 3
    assert CrucibleError.doctor_failed("x").exit_code == 5


def test_custom_remediation_overrides_default() -> None:
    err = CrucibleError.of("CRUCIBLE_CONFLICT", "m", remediation="custom")
    assert err.remediation == "custom"
