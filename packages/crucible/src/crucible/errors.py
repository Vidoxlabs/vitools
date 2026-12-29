"""Error taxonomy for crucible (M1 foundation).

Every domain failure raises :class:`CrucibleError` with a stable ``code``
that maps deterministically to a CLI exit code and to an MCP ``ToolError``.
The taxonomy mirrors the visceral/yt-md errors.py conventions:

Exit codes: 0 success, 1 unexpected internal error, 2 usage-class input
errors (unsafe paths, invalid session/claim/trial/eval input, duplicate
queries, bad URLs/seeds/notes), 3 domain blocked state (a capability absent
from the build or provider client, a retrieval blocked by external conditions
— an upstream provider failure or an exhausted fetch waterfall — or a
sandbox timeout / failed clean-room reproduction), 4 conflict (a claim or
aspect contest that fails closed), 5 doctor failures (one or more offline
environment checks failed), 6 missing optional prerequisite (the ``vectors``
or ``sandbox`` extra is not installed, or a requested provider's
credential is absent from the environment).

The taxonomy is extensible: add a code to :data:`ERROR_EXIT_CODES` and
:data:`DEFAULT_REMEDIATIONS` (both key sets must stay equal — a test
enforces this) plus a convenience constructor on :class:`CrucibleError`.
"""

from __future__ import annotations

EXIT_CODE_INTERNAL = 1

#: Exit code shared by every missing-optional-prerequisite failure.
EXIT_CODE_MISSING_PREREQUISITE = 6

#: The exact uvx install command for the [vectors] extra (M3). Keep the
#: package name, git ref, subdirectory, and MCP binary in sync with
#: packages/crucible/vitool.toml (a test in tests/test_crucible_errors.py
#: enforces this, mirroring yt-md's [asr] command test).
VECTORS_EXTRA_INSTALL_COMMAND = (
    'uvx --from "vitools-crucible[vectors] @ '
    "git+https://github.com/Vidoxlabs/vitools.git@crucible-v0.1.0"
    '#subdirectory=packages/crucible" crucible-mcp'
)

#: The exact uvx install command for the [sandbox] extra (M4). Keep the
#: package name, git ref, subdirectory, and MCP binary in sync with
#: packages/crucible/vitool.toml (a test in tests/test_crucible_errors.py
#: enforces this, mirroring the [vectors] command test).
SANDBOX_EXTRA_INSTALL_COMMAND = (
    'uvx --from "vitools-crucible[sandbox] @ '
    "git+https://github.com/Vidoxlabs/vitools.git@crucible-v0.1.0"
    '#subdirectory=packages/crucible" crucible-mcp'
)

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
    # M2 codes (bounded search, fetch waterfall, scholar/yt-md enrichment).
    "CRUCIBLE_PROVIDER_NOT_CONFIGURED": EXIT_CODE_MISSING_PREREQUISITE,
    "CRUCIBLE_PROVIDER_ERROR": 3,
    "CRUCIBLE_FETCH_FAILED": 3,
    "CRUCIBLE_DUPLICATE_QUERY": 2,
    "CRUCIBLE_INPUT_INVALID": 2,
    "CRUCIBLE_NOTE_INVALID": 2,
    # M4 codes (sandboxed trial runner, otel tracing, Hake-gain evaluator).
    "CRUCIBLE_TRIAL_INVALID": 2,
    "CRUCIBLE_SANDBOX_TIMEOUT": 3,
    "CRUCIBLE_REPRODUCTION_FAILED": 3,
    "CRUCIBLE_EVAL_INVALID": 2,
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
        "Pass an existing session id (a short slug); create the session first "
        "with crucible state init --session-id ID (MCP: crucible_session, "
        "action init) — every other command requires an existing session and "
        "creates nothing for an unknown id. CRUCIBLE_ROOT selects the session "
        "root; otherwise the nearest .git entry at or above the working "
        "directory resolves it."
    ),
    "CRUCIBLE_CLAIM_INVALID": (
        "Pass a unique claim id slug, an existing source id, a non-empty "
        "verbatim quote, and a stance of supports, refutes, or neutral."
    ),
    "CRUCIBLE_NOT_IMPLEMENTED": (
        "The requested capability is absent from this build or provider "
        "client (for example a remote sandbox client that does not expose "
        "fork() or write_file()). Use the local sandbox backend, or a "
        "provider client that implements the required method."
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
        "Install the [vectors] extra (lancedb + ONNX-based fastembed, NO "
        "torch) and re-run: " + VECTORS_EXTRA_INSTALL_COMMAND
    ),
    "CRUCIBLE_SANDBOX_NOT_INSTALLED": (
        "Install the sandbox extra (vitools-crucible[sandbox]: e2b or modal) "
        "to run technique trials against a remote provider; the base install "
        "runs trials only on the zero-dep local clean-env sandbox. Install "
        "with: " + SANDBOX_EXTRA_INSTALL_COMMAND
    ),
    "CRUCIBLE_PROVIDER_NOT_CONFIGURED": (
        "Set the provider's credential environment variable (PARALLEL_API_KEY, "
        "EXA_API_KEY, BRAVE_API_KEY, CRUCIBLE_SEARXNG_URL for search; "
        "OPENALEX_API_KEY / SEMANTIC_SCHOLAR_API_KEY are optional for "
        "enrichment) or choose a configured provider. Run crucible doctor to "
        "see which providers are configured (boolean presence only)."
    ),
    "CRUCIBLE_PROVIDER_ERROR": (
        "The upstream provider request failed (network error, non-2xx status, "
        "or malformed payload). Retry later, check the provider status page, "
        "or switch to another configured provider; no credential values are "
        "ever included in error text."
    ),
    "CRUCIBLE_FETCH_FAILED": (
        "Every fetch tier failed for the URL (Jina Reader, Firecrawl when "
        "configured, local fallback). Inspect the recorded fetch_attempts "
        "rows for per-tier outcomes, verify the URL is reachable, or fetch a "
        "different source."
    ),
    "CRUCIBLE_DUPLICATE_QUERY": (
        "This query duplicates (exactly or near-exactly, token-Jaccard >= "
        "0.8) a query already run in this session. Rephrase the query, or "
        "reuse the sources the earlier query already registered."
    ),
    "CRUCIBLE_INPUT_INVALID": (
        "Pass a valid input: an http(s) URL for fetch, a non-empty DOI / "
        "OpenAlex id / Semantic Scholar paper id seed for snowball, a known "
        "provider name, and a limit within 1..50."
    ),
    "CRUCIBLE_NOTE_INVALID": (
        "Pass a well-formed yt-md note (YAML frontmatter with video_id, "
        "source_url, title, sha256; body hash must match) and, when present, "
        "a well-formed <note-stem>.timeline.json beside it. The error names "
        "the offending file."
    ),
    # M4 remediations.
    "CRUCIBLE_TRIAL_INVALID": (
        "Pass a valid trial input: an existing trial id, a readable items "
        "file (JSON array or JSONL, 1-100 items), a script path inside the "
        "session root, and stage transitions in order (no skipping)."
    ),
    "CRUCIBLE_SANDBOX_TIMEOUT": (
        "The sandboxed child exceeded its wall-clock timeout and its whole "
        "process tree was killed. Raise the timeout for legitimately long "
        "running scripts, or fix the hang in the script under trial."
    ),
    "CRUCIBLE_REPRODUCTION_FAILED": (
        "The clean-room reproduce.sh run failed; read the recorded "
        "classification (author_ambiguity_or_missing_data vs "
        "extraction_or_build_error) and the wrapped stdout/stderr artifact "
        "to see whether the paper authors left data ambiguous or the "
        "extraction/build produced broken code."
    ),
    "CRUCIBLE_EVAL_INVALID": (
        "Pass well-formed evaluator input: hake-gain needs two result files "
        "whose case-id sets match exactly (exact pairing) with pass_without < "
        "1.0 (g is undefined at 1.0), and fact-check needs a report whose "
        "[claim:...] citations resolve against the session ledger."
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
        """A capability absent from the build or provider client was requested."""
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

    # M2 convenience constructors.

    @classmethod
    def provider_not_configured(cls, message: str) -> MissingPrerequisiteError:
        """A requested provider's credential is absent (exit 6, M2)."""
        return MissingPrerequisiteError(
            "CRUCIBLE_PROVIDER_NOT_CONFIGURED",
            message,
            DEFAULT_REMEDIATIONS["CRUCIBLE_PROVIDER_NOT_CONFIGURED"],
            EXIT_CODE_MISSING_PREREQUISITE,
        )

    @classmethod
    def provider_error(cls, message: str) -> CrucibleError:
        """An upstream provider request failed (exit 3, M2)."""
        return cls.of("CRUCIBLE_PROVIDER_ERROR", message)

    @classmethod
    def fetch_failed(cls, message: str) -> CrucibleError:
        """Every fetch waterfall tier failed for a URL (exit 3, M2)."""
        return cls.of("CRUCIBLE_FETCH_FAILED", message)

    @classmethod
    def duplicate_query(cls, message: str) -> CrucibleError:
        """A query duplicates one already run in this session (exit 2, M2)."""
        return cls.of("CRUCIBLE_DUPLICATE_QUERY", message)

    @classmethod
    def input_invalid(cls, message: str) -> CrucibleError:
        """Invalid M2 input (bad URL/seed/provider/limit; exit 2)."""
        return cls.of("CRUCIBLE_INPUT_INVALID", message)

    @classmethod
    def note_invalid(cls, message: str) -> CrucibleError:
        """A malformed yt-md note or timeline file (exit 2, M2)."""
        return cls.of("CRUCIBLE_NOTE_INVALID", message)

    # M4 convenience constructors.

    @classmethod
    def trial_invalid(cls, message: str) -> CrucibleError:
        """Invalid trial input or an out-of-order stage transition (exit 2, M4)."""
        return cls.of("CRUCIBLE_TRIAL_INVALID", message)

    @classmethod
    def sandbox_timeout(cls, message: str) -> CrucibleError:
        """A sandboxed child exceeded its wall-clock timeout (exit 3, M4)."""
        return cls.of("CRUCIBLE_SANDBOX_TIMEOUT", message)

    @classmethod
    def reproduction_failed(cls, message: str) -> CrucibleError:
        """The clean-room reproduction run failed (exit 3, M4)."""
        return cls.of("CRUCIBLE_REPRODUCTION_FAILED", message)

    @classmethod
    def eval_invalid(cls, message: str) -> CrucibleError:
        """Invalid evaluator input (hake-gain edge, malformed results; exit 2, M4)."""
        return cls.of("CRUCIBLE_EVAL_INVALID", message)


class MissingPrerequisiteError(CrucibleError):
    """A required optional prerequisite is missing (exit 6).

    Covers the not-installed extras (``CRUCIBLE_VECTORS_NOT_INSTALLED`` M3,
    ``CRUCIBLE_SANDBOX_NOT_INSTALLED`` M4) and the absent provider credential
    (``CRUCIBLE_PROVIDER_NOT_CONFIGURED`` M2) so callers can catch every
    missing-prerequisite failure with one ``except`` clause.
    """
