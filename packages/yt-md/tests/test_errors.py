"""Error taxonomy tests: every code maps deterministically to its exit code."""

from __future__ import annotations

import pytest
from yt_md.errors import DEFAULT_REMEDIATIONS, ERROR_EXIT_CODES, YtMdError

#: The RFC Section 4.4 table, restated independently of the implementation.
EXPECTED_EXIT_CODES = {
    "YT_INVALID_URL": 2,
    "YT_OUTPUT_PATH_UNSAFE": 2,
    "YT_VIDEO_UNAVAILABLE": 3,
    "YT_CAPTIONS_UNAVAILABLE": 4,
    "YT_IP_BLOCKED": 5,
    "YT_MISSING_FFMPEG": 6,
    "YT_MISSING_JS_RUNTIME": 6,
    "YT_ASR_FAILED": 7,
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
    assert YtMdError.video_unavailable("m").exit_code == 3
    assert YtMdError.captions_unavailable("m").exit_code == 4
    assert YtMdError.ip_blocked("m").exit_code == 5
    assert YtMdError.missing_ffmpeg("m").exit_code == 6
    assert YtMdError.missing_js_runtime("m").exit_code == 6
    assert YtMdError.asr_failed("m").exit_code == 7


def test_str_includes_code() -> None:
    assert "[YT_INVALID_URL]" in str(YtMdError.invalid_url("bad url"))
