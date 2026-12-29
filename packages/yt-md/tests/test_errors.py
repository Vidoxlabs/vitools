"""Error taxonomy tests: every code maps deterministically to its exit code."""

from __future__ import annotations

import tomllib

import pytest
from yt_md.errors import (
    ASR_EXTRA_INSTALL_COMMAND,
    DEFAULT_REMEDIATIONS,
    ERROR_EXIT_CODES,
    SHEETS_EXTRA_INSTALL_COMMAND,
    YtMdError,
)
from ytmd_testkit import REPO_ROOT

#: The RFC Section 4.4 table, restated independently of the implementation,
#: plus the round-2 M2 owner-specified YT_ASR_NOT_INSTALLED (exit 6, sharing
#: the "missing prerequisite" class with YT_MISSING_FFMPEG/JS_RUNTIME) and the
#: round-3 M2 YT_BATCH_MANIFEST_INVALID (exit 2, sharing the usage-error class
#: with YT_INVALID_URL/YT_OUTPUT_PATH_UNSAFE) for malformed batch manifests
#: and unreadable batch state files, and the round-3 M5 sheets codes:
#: YT_SHEETS_CONFIG_INVALID (exit 2, usage class), YT_SHEETS_NOT_INSTALLED
#: (exit 6, missing-prerequisite class), YT_SHEETS_SYNC_FAILED (exit 7,
#: present-but-failed class, like YT_ASR_FAILED), and the round-4 M1
#: YT_TRANSCRIPT_QUALITY_FAILED (exit 7, present-but-failed class, like
#: YT_ASR_FAILED) for transcripts that fail the quality gate.
EXPECTED_EXIT_CODES = {
    "YT_INVALID_URL": 2,
    "YT_OUTPUT_PATH_UNSAFE": 2,
    "YT_BATCH_MANIFEST_INVALID": 2,
    "YT_SHEETS_CONFIG_INVALID": 2,
    "YT_VIDEO_UNAVAILABLE": 3,
    "YT_CAPTIONS_UNAVAILABLE": 4,
    "YT_IP_BLOCKED": 5,
    "YT_MISSING_FFMPEG": 6,
    "YT_MISSING_JS_RUNTIME": 6,
    "YT_ASR_NOT_INSTALLED": 6,
    "YT_SHEETS_NOT_INSTALLED": 6,
    "YT_ASR_FAILED": 7,
    "YT_SHEETS_SYNC_FAILED": 7,
    "YT_TRANSCRIPT_QUALITY_FAILED": 7,
}


def test_error_exit_codes_match_rfc_table() -> None:
    assert ERROR_EXIT_CODES == EXPECTED_EXIT_CODES


@pytest.mark.parametrize("code", sorted(EXPECTED_EXIT_CODES))
def test_every_code_maps_to_its_exit_code(code: str) -> None:
    error = YtMdError.of(code, "example message")
    assert error.code == code
    assert error.exit_code == EXPECTED_EXIT_CODES[code]
    assert error.remediation == DEFAULT_REMEDIATIONS[code]
    assert error.message == "example message"


def test_unknown_code_rejected() -> None:
    with pytest.raises(ValueError):
        YtMdError.of("YT_NOT_A_CODE", "message")


def test_convenience_constructors() -> None:
    assert YtMdError.invalid_url("m").exit_code == 2
    assert YtMdError.output_path_unsafe("m").exit_code == 2
    assert YtMdError.batch_manifest_invalid("m").exit_code == 2
    assert YtMdError.sheets_config_invalid("m").exit_code == 2
    assert YtMdError.video_unavailable("m").exit_code == 3
    assert YtMdError.captions_unavailable("m").exit_code == 4
    assert YtMdError.ip_blocked("m").exit_code == 5
    assert YtMdError.missing_ffmpeg("m").exit_code == 6
    assert YtMdError.missing_js_runtime("m").exit_code == 6
    assert YtMdError.asr_not_installed("m").exit_code == 6
    assert YtMdError.sheets_not_installed("m").exit_code == 6
    assert YtMdError.asr_failed("m").exit_code == 7
    assert YtMdError.sheets_sync_failed("m").exit_code == 7
    assert YtMdError.transcript_quality_failed("m").exit_code == 7


def test_error_code_and_remediation_key_sets_stay_identical() -> None:
    """Every exit-code entry needs a remediation and vice versa (taxonomy invariant)."""
    assert set(ERROR_EXIT_CODES) == set(DEFAULT_REMEDIATIONS)


def test_transcript_quality_failed_remediation_mentions_allow_low_quality() -> None:
    """Round-4 M1: the remediation names the explicit override flag."""
    remediation = DEFAULT_REMEDIATIONS["YT_TRANSCRIPT_QUALITY_FAILED"]
    assert "--allow-low-quality" in remediation


def test_str_includes_code() -> None:
    assert "[YT_INVALID_URL]" in str(YtMdError.invalid_url("bad url"))


def test_asr_not_installed_remediation_gives_the_exact_install_command() -> None:
    """Round-2 M2: the remediation names the uvx [asr] direct-reference form."""
    remediation = DEFAULT_REMEDIATIONS["YT_ASR_NOT_INSTALLED"]
    assert ASR_EXTRA_INSTALL_COMMAND in remediation
    assert 'uvx --from "vitools-yt-md[asr] @ git+' in ASR_EXTRA_INSTALL_COMMAND
    assert "#subdirectory=packages/yt-md" in ASR_EXTRA_INSTALL_COMMAND


def test_asr_install_command_stays_in_sync_with_vitool_manifest() -> None:
    """The remediation's package/ref/subdirectory must match vitool.toml."""
    manifest = tomllib.loads(
        (REPO_ROOT / "packages" / "yt-md" / "vitool.toml").read_text(encoding="utf-8")
    )
    runtime = manifest["runtime"]
    mcp_binary = manifest["entrypoints"]["mcp"]["binary"]
    expected = (
        f'uvx --from "{runtime["package_name"]}[asr] @ '
        f"git+{runtime['git_repo']}@{runtime['git_ref']}"
        f'#subdirectory={runtime["package_dir"]}" {mcp_binary}'
    )
    assert expected == ASR_EXTRA_INSTALL_COMMAND


def test_sheets_not_installed_remediation_gives_the_exact_install_command() -> None:
    """Round-3 M5: the remediation names the uvx [sheets] direct-reference form."""
    remediation = DEFAULT_REMEDIATIONS["YT_SHEETS_NOT_INSTALLED"]
    assert SHEETS_EXTRA_INSTALL_COMMAND in remediation
    assert 'uvx --from "vitools-yt-md[sheets] @ git+' in SHEETS_EXTRA_INSTALL_COMMAND
    assert "#subdirectory=packages/yt-md" in SHEETS_EXTRA_INSTALL_COMMAND


def test_sheets_install_command_stays_in_sync_with_vitool_manifest() -> None:
    """The [sheets] remediation must match vitool.toml; CLI binary (CLI-only)."""
    manifest = tomllib.loads(
        (REPO_ROOT / "packages" / "yt-md" / "vitool.toml").read_text(encoding="utf-8")
    )
    runtime = manifest["runtime"]
    cli_binary = manifest["entrypoints"]["cli"]["binary"]
    expected = (
        f'uvx --from "{runtime["package_name"]}[sheets] @ '
        f"git+{runtime['git_repo']}@{runtime['git_ref']}"
        f'#subdirectory={runtime["package_dir"]}" {cli_binary}'
    )
    assert expected == SHEETS_EXTRA_INSTALL_COMMAND


def test_ip_blocked_remediation_tells_the_user_to_stop_retrying() -> None:
    """Owner report 2026-12-27: an agent retried a blocked IP across a link
    batch. The remediation must say to stop, why, and what actually helps."""
    remediation = DEFAULT_REMEDIATIONS["YT_IP_BLOCKED"]
    assert "Do not retry immediately" in remediation
    assert "per-IP" in remediation
    assert "YT_MD_WEBSHARE_USER" in remediation and "YT_MD_PROXY_URL" in remediation
    assert "yt-md doctor" in remediation
    assert "stop" in remediation.lower()
    assert "batch" in remediation.lower()
    assert "cookies" in remediation
