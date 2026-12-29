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


# --- M2 codes (bounded search, fetch waterfall, scholar/yt-md enrichment) ---


def test_m2_error_codes_map_to_exit_codes() -> None:
    """The M2 codes follow the taxonomy: usage=2, blocked=3, prerequisite=6."""
    assert ERROR_EXIT_CODES["CRUCIBLE_PROVIDER_NOT_CONFIGURED"] == 6
    assert ERROR_EXIT_CODES["CRUCIBLE_PROVIDER_ERROR"] == 3
    assert ERROR_EXIT_CODES["CRUCIBLE_FETCH_FAILED"] == 3
    assert ERROR_EXIT_CODES["CRUCIBLE_DUPLICATE_QUERY"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_INPUT_INVALID"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_NOTE_INVALID"] == 2


def test_m2_convenience_constructors() -> None:
    not_configured = CrucibleError.provider_not_configured("set EXA_API_KEY")
    assert not_configured.code == "CRUCIBLE_PROVIDER_NOT_CONFIGURED"
    assert not_configured.exit_code == 6
    assert isinstance(not_configured, MissingPrerequisiteError)
    assert CrucibleError.provider_error("upstream 500").exit_code == 3
    assert CrucibleError.fetch_failed("all tiers failed").exit_code == 3
    assert CrucibleError.duplicate_query("dup").exit_code == 2
    assert CrucibleError.input_invalid("bad url").exit_code == 2
    assert CrucibleError.note_invalid("bad note").exit_code == 2


def test_m2_remediations_present_and_key_sets_equal() -> None:
    """Drift guard: every M2 code has a remediation; key sets stay equal."""
    for code in (
        "CRUCIBLE_PROVIDER_NOT_CONFIGURED",
        "CRUCIBLE_PROVIDER_ERROR",
        "CRUCIBLE_FETCH_FAILED",
        "CRUCIBLE_DUPLICATE_QUERY",
        "CRUCIBLE_INPUT_INVALID",
        "CRUCIBLE_NOTE_INVALID",
    ):
        assert DEFAULT_REMEDIATIONS[code], code
    assert set(DEFAULT_REMEDIATIONS) == set(ERROR_EXIT_CODES)


# --- M3 codes (A-RAG corpus, [vectors] guard) ---


def test_vectors_remediation_names_the_exact_install_command() -> None:
    """M3: the remediation names the uvx [vectors] direct-reference form."""
    from crucible.errors import VECTORS_EXTRA_INSTALL_COMMAND

    remediation = DEFAULT_REMEDIATIONS["CRUCIBLE_VECTORS_NOT_INSTALLED"]
    assert VECTORS_EXTRA_INSTALL_COMMAND in remediation
    assert 'uvx --from "vitools-crucible[vectors] @ git+' in VECTORS_EXTRA_INSTALL_COMMAND
    assert "#subdirectory=packages/crucible" in VECTORS_EXTRA_INSTALL_COMMAND


def test_vectors_install_command_stays_in_sync_with_vitool_manifest() -> None:
    """The remediation's package/ref/subdirectory/binary must match vitool.toml."""
    import tomllib
    from pathlib import Path

    from crucible.errors import VECTORS_EXTRA_INSTALL_COMMAND

    repo_root = Path(__file__).resolve().parents[3]
    manifest = tomllib.loads(
        (repo_root / "packages" / "crucible" / "vitool.toml").read_text(encoding="utf-8")
    )
    runtime = manifest["runtime"]
    command = VECTORS_EXTRA_INSTALL_COMMAND
    assert runtime["package_name"] in command
    assert runtime["git_ref"] in command
    assert runtime["package_dir"] in command
    assert manifest["entrypoints"]["mcp"]["binary"] in command
    assert "vectors" in runtime["extras"]
    assert f"{runtime['package_name']}[vectors]" in command


# --- M4 codes (sandboxed trial runner, otel tracing, evaluator) ---


def test_m4_error_codes_map_to_exit_codes() -> None:
    """The M4 codes follow the taxonomy: usage=2, blocked=3, prerequisite=6."""
    assert ERROR_EXIT_CODES["CRUCIBLE_TRIAL_INVALID"] == 2
    assert ERROR_EXIT_CODES["CRUCIBLE_SANDBOX_TIMEOUT"] == 3
    assert ERROR_EXIT_CODES["CRUCIBLE_REPRODUCTION_FAILED"] == 3
    assert ERROR_EXIT_CODES["CRUCIBLE_EVAL_INVALID"] == 2


def test_m4_convenience_constructors() -> None:
    assert CrucibleError.trial_invalid("bad items file").code == "CRUCIBLE_TRIAL_INVALID"
    assert CrucibleError.trial_invalid("x").exit_code == 2
    assert CrucibleError.sandbox_timeout("hang").code == "CRUCIBLE_SANDBOX_TIMEOUT"
    assert CrucibleError.sandbox_timeout("x").exit_code == 3
    assert CrucibleError.reproduction_failed("build broke").code == "CRUCIBLE_REPRODUCTION_FAILED"
    assert CrucibleError.reproduction_failed("x").exit_code == 3
    assert CrucibleError.eval_invalid("pass_without=1.0").code == "CRUCIBLE_EVAL_INVALID"
    assert CrucibleError.eval_invalid("x").exit_code == 2


def test_m4_remediations_present_and_key_sets_equal() -> None:
    """Drift guard: every M4 code has a remediation; key sets stay equal."""
    for code in (
        "CRUCIBLE_TRIAL_INVALID",
        "CRUCIBLE_SANDBOX_TIMEOUT",
        "CRUCIBLE_REPRODUCTION_FAILED",
        "CRUCIBLE_EVAL_INVALID",
    ):
        assert DEFAULT_REMEDIATIONS[code], code
    assert set(DEFAULT_REMEDIATIONS) == set(ERROR_EXIT_CODES)


def test_sandbox_remediation_names_the_exact_install_command() -> None:
    """M4: the remediation names the uvx [sandbox] direct-reference form."""
    from crucible.errors import SANDBOX_EXTRA_INSTALL_COMMAND

    remediation = DEFAULT_REMEDIATIONS["CRUCIBLE_SANDBOX_NOT_INSTALLED"]
    assert SANDBOX_EXTRA_INSTALL_COMMAND in remediation
    assert 'uvx --from "vitools-crucible[sandbox] @ git+' in SANDBOX_EXTRA_INSTALL_COMMAND
    assert "#subdirectory=packages/crucible" in SANDBOX_EXTRA_INSTALL_COMMAND


def test_sandbox_install_command_stays_in_sync_with_vitool_manifest() -> None:
    """The remediation's package/ref/subdirectory/binary must match vitool.toml."""
    import tomllib
    from pathlib import Path

    from crucible.errors import SANDBOX_EXTRA_INSTALL_COMMAND

    repo_root = Path(__file__).resolve().parents[3]
    manifest = tomllib.loads(
        (repo_root / "packages" / "crucible" / "vitool.toml").read_text(encoding="utf-8")
    )
    runtime = manifest["runtime"]
    command = SANDBOX_EXTRA_INSTALL_COMMAND
    assert runtime["package_name"] in command
    assert runtime["git_ref"] in command
    assert runtime["package_dir"] in command
    assert manifest["entrypoints"]["mcp"]["binary"] in command
    assert "sandbox" in runtime["extras"]
    assert f"{runtime['package_name']}[sandbox]" in command


# --- M5b: remediation strings must match the implemented behavior ---


def test_eval_remediation_names_exact_case_pairing_not_disjoint_cases() -> None:
    """M5b Finding 1: eval.py enforces EXACT case-id pairing, not disjoint cases."""
    remediation = DEFAULT_REMEDIATIONS["CRUCIBLE_EVAL_INVALID"]
    assert "disjoint" not in remediation.lower()
    assert "case-id" in remediation
    assert "match exactly" in remediation or "exact" in remediation


def test_session_invalid_remediation_names_the_explicit_init_command() -> None:
    """M5b Finding 2: sessions are created only via explicit init."""
    remediation = DEFAULT_REMEDIATIONS["CRUCIBLE_SESSION_INVALID"]
    assert "crucible state init" in remediation


def test_not_implemented_remediation_describes_the_real_mechanism() -> None:
    """M5b Finding 1: no stale M1/milestone wording; names the real seam."""
    remediation = DEFAULT_REMEDIATIONS["CRUCIBLE_NOT_IMPLEMENTED"]
    lowered = remediation.lower()
    assert "m1" not in lowered
    assert "milestone" not in lowered
    assert "wait for" not in lowered
    assert "fork" in lowered  # the real raise site: sandbox client without fork()


def test_every_crucible_command_reference_in_remediations_exists() -> None:
    """Grep-proof: any 'crucible <word>' in a remediation names a real command group."""
    import re

    from crucible.cli import COMMAND_GROUPS

    pattern = re.compile(r"crucible ([a-z][a-z-]*)")
    for code, remediation in DEFAULT_REMEDIATIONS.items():
        for match in pattern.finditer(remediation):
            word = match.group(1)
            assert word in COMMAND_GROUPS, (
                f"{code}: remediation references unknown command {word!r}"
            )
