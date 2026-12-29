"""Error taxonomy for yt-md (RFC Section 4.4, correction 27).

Every domain failure raises :class:`YtMdError` with a stable ``code`` that
maps deterministically to a CLI exit code and to an MCP ``ToolError``.
Exit codes: 0 success, 1 unexpected internal error, 2-7 per the taxonomy.
"""

from __future__ import annotations

EXIT_CODE_INTERNAL = 1

#: Deterministic mapping of every error code to its CLI exit code.
ERROR_EXIT_CODES: dict[str, int] = {
    "YT_INVALID_URL": 2,
    "YT_OUTPUT_PATH_UNSAFE": 2,
    # Round-3 M2: malformed batch manifest rows / unreadable batch state file
    # (yt-md batch). Shares the exit-2 usage-error class.
    "YT_BATCH_MANIFEST_INVALID": 2,
    # Round-3 M5: missing/invalid sheets-sync configuration (IDs, credentials
    # path). Shares the exit-2 usage-error class.
    "YT_SHEETS_CONFIG_INVALID": 2,
    "YT_VIDEO_UNAVAILABLE": 3,
    "YT_CAPTIONS_UNAVAILABLE": 4,
    "YT_IP_BLOCKED": 5,
    "YT_MISSING_FFMPEG": 6,
    "YT_MISSING_JS_RUNTIME": 6,
    "YT_ASR_NOT_INSTALLED": 6,
    # Round-3 M5: the [sheets] extra is absent. Shares the exit-6
    # missing-prerequisite class with YT_MISSING_FFMPEG/JS_RUNTIME/ASR.
    "YT_SHEETS_NOT_INSTALLED": 6,
    "YT_ASR_FAILED": 7,
    # Round-3 M5: the [sheets] extra is installed but the Google API call
    # failed (auth, HTTP 403/429/5xx, network). Exit-7 present-but-failed
    # class, like YT_ASR_FAILED.
    "YT_SHEETS_SYNC_FAILED": 7,
    # Round-4 M1: the transcript failed the quality gate (repetition loops,
    # coverage dropouts, ultra-low lexical density) and --allow-low-quality
    # was not passed. Exit-7 present-but-failed class, like YT_ASR_FAILED.
    "YT_TRANSCRIPT_QUALITY_FAILED": 7,
}

#: The exact uvx install command for the [asr] speech extra (round-2 M2).
#: Keep the git ref in sync with packages/yt-md/vitool.toml [runtime] git_ref
#: (a test in tests/test_errors.py enforces this).
ASR_EXTRA_INSTALL_COMMAND = (
    'uvx --from "vitools-yt-md[asr] @ '
    "git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0"
    '#subdirectory=packages/yt-md" yt-md-mcp'
)

#: The exact uvx install command for the [sheets] sync extra (round-3 M5).
#: CLI-only command, so the binary is the CLI entrypoint (yt-md), not the MCP
#: server. Keep in sync with packages/yt-md/vitool.toml (enforced by a test in
#: tests/test_errors.py, same pattern as the asr constant above).
SHEETS_EXTRA_INSTALL_COMMAND = (
    'uvx --from "vitools-yt-md[sheets] @ '
    "git+https://github.com/Vidoxlabs/vitools.git@yt-md-v0.1.0"
    '#subdirectory=packages/yt-md" yt-md'
)

#: Default remediation guidance per error code (RFC Section 4.4 table).
DEFAULT_REMEDIATIONS: dict[str, str] = {
    "YT_INVALID_URL": (
        "Pass a valid YouTube watch, shorts, live, or youtu.be URL, "
        "or a bare 11-character video ID."
    ),
    "YT_OUTPUT_PATH_UNSAFE": (
        "Write inside a safe workspace directory such as ./notes/transcripts, "
        "set YT_MD_WORKSPACE to the workspace root, or pass "
        "--allow-external-output to override."
    ),
    "YT_BATCH_MANIFEST_INVALID": (
        "Fix the named manifest row (every row needs a YouTube url or "
        "video_id) or the named state file, then re-run the same command; "
        "delete .yt-md-batch-state.json in the output directory to start the "
        "batch fresh."
    ),
    "YT_SHEETS_CONFIG_INVALID": (
        "Pass --spreadsheet-id, --drive-folder-id, and --credentials (or set "
        "YT_MD_SHEETS_SPREADSHEET_ID, YT_MD_DRIVE_FOLDER_ID, and "
        "YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON) with valid values, then re-run "
        "the same command."
    ),
    "YT_VIDEO_UNAVAILABLE": ("Confirm the video is public and reachable in the current region."),
    "YT_CAPTIONS_UNAVAILABLE": (
        'Retry with max_tier="asr" (--max-tier asr) or set allow_translation=True.'
    ),
    "YT_IP_BLOCKED": (
        "Do not retry immediately: the block is per-IP and usually temporary, and "
        "each retry adds load that can extend it. Wait and resume later, or set a "
        "proxy (YT_MD_WEBSHARE_USER/PASS or YT_MD_PROXY_URL) and verify with "
        "`yt-md doctor` (proxy_configured). If processing a batch or list of "
        "links, stop on this error and resume after the block clears or a proxy "
        "is configured. The ASR fallback also needs to reach YouTube, so it "
        "usually fails too. Never use account cookies."
    ),
    "YT_MISSING_FFMPEG": (
        "Install ffmpeg (brew install ffmpeg, apt install ffmpeg, or winget install Gyan.FFmpeg)."
    ),
    "YT_MISSING_JS_RUNTIME": "Install deno (recommended) or node on PATH.",
    "YT_ASR_NOT_INSTALLED": (
        "Install the [asr] speech extra and re-run: " + ASR_EXTRA_INSTALL_COMMAND
    ),
    "YT_SHEETS_NOT_INSTALLED": (
        "Install the [sheets] sync extra and re-run: " + SHEETS_EXTRA_INSTALL_COMMAND
    ),
    "YT_ASR_FAILED": (
        "Run yt_doctor / yt-md doctor to check disk space, HF_TOKEN/network "
        "reachability, and the Whisper installation."
    ),
    "YT_SHEETS_SYNC_FAILED": (
        "Check that the spreadsheet and the Drive folder are shared with the "
        "service-account email, that the network can reach Google APIs, and "
        "that the API quota is not exhausted (HTTP 429), then re-run the same "
        "command."
    ),
    "YT_TRANSCRIPT_QUALITY_FAILED": (
        "The transcript failed the quality gate (repetition loops, coverage "
        "dropouts, or ultra-low lexical density), so no note was written. "
        "Re-extract with a different tier or model, or pass --allow-low-quality "
        "to write the note anyway (the quality status is recorded in the note "
        "frontmatter and the .timeline.json sidecar)."
    ),
}


class YtMdError(Exception):
    """A domain failure with a stable code, remediation, and CLI exit code."""

    def __init__(self, code: str, message: str, remediation: str, exit_code: int) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.remediation = remediation
        self.exit_code = exit_code

    @classmethod
    def of(cls, code: str, message: str, remediation: str | None = None) -> YtMdError:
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
    def invalid_url(cls, message: str) -> YtMdError:
        return cls.of("YT_INVALID_URL", message)

    @classmethod
    def output_path_unsafe(cls, message: str) -> YtMdError:
        return cls.of("YT_OUTPUT_PATH_UNSAFE", message)

    @classmethod
    def batch_manifest_invalid(cls, message: str) -> YtMdError:
        return cls.of("YT_BATCH_MANIFEST_INVALID", message)

    @classmethod
    def sheets_config_invalid(cls, message: str) -> YtMdError:
        return cls.of("YT_SHEETS_CONFIG_INVALID", message)

    @classmethod
    def video_unavailable(cls, message: str) -> YtMdError:
        return cls.of("YT_VIDEO_UNAVAILABLE", message)

    @classmethod
    def captions_unavailable(cls, message: str) -> YtMdError:
        return cls.of("YT_CAPTIONS_UNAVAILABLE", message)

    @classmethod
    def ip_blocked(cls, message: str) -> YtMdError:
        return cls.of("YT_IP_BLOCKED", message)

    @classmethod
    def missing_ffmpeg(cls, message: str) -> YtMdError:
        return cls.of("YT_MISSING_FFMPEG", message)

    @classmethod
    def missing_js_runtime(cls, message: str) -> YtMdError:
        return cls.of("YT_MISSING_JS_RUNTIME", message)

    @classmethod
    def asr_not_installed(cls, message: str) -> YtMdError:
        return cls.of("YT_ASR_NOT_INSTALLED", message)

    @classmethod
    def sheets_not_installed(cls, message: str) -> YtMdError:
        return cls.of("YT_SHEETS_NOT_INSTALLED", message)

    @classmethod
    def asr_failed(cls, message: str) -> YtMdError:
        return cls.of("YT_ASR_FAILED", message)

    @classmethod
    def sheets_sync_failed(cls, message: str) -> YtMdError:
        return cls.of("YT_SHEETS_SYNC_FAILED", message)

    @classmethod
    def transcript_quality_failed(cls, message: str) -> YtMdError:
        return cls.of("YT_TRANSCRIPT_QUALITY_FAILED", message)
