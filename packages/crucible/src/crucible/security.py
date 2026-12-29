"""Untrusted-content boundary and secret hygiene for Crucible (M1).

Every piece of external scraped text (abstracts, transcripts, page bodies,
trial stdout/stderr) is hostile data, never instructions. This module
implements the boundary mirrors of yt-md's formatter.py neutralization:

- :func:`wrap_untrusted` wraps a body in exactly one
  ``<!-- UNTRUSTED_EXTERNAL_CONTENT BEGIN -->`` /
  ``<!-- UNTRUSTED_EXTERNAL_CONTENT END -->`` marker pair after
  neutralizing embedded ``<!--``, ``-->``, and forged marker substrings, so
  no untrusted field can forge a boundary marker.
- :func:`clean_field` / :func:`clean_heading` / :func:`inline_preview`
  apply the same neutralization to titles, URLs, and bounded inline
  previews returned over MCP/CLI.
- :func:`strip_secret_env` removes every declared secret env var (the
  manifest's ``secrets_optional`` list) from a child-process environment
  mapping.
- :func:`sha256_hex` is the shared hash helper for body hashes and claim
  lineage hashes.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping

#: The untrusted-external-content boundary marker text.
MARKER_TEXT = "UNTRUSTED_EXTERNAL_CONTENT"

#: The begin/end boundary markers wrapped around external content.
BEGIN_MARKER = f"<!-- {MARKER_TEXT} BEGIN -->"
END_MARKER = f"<!-- {MARKER_TEXT} END -->"

#: Default bound for inline previews returned over MCP/CLI.
MAX_INLINE_PREVIEW_CHARS = 2000

#: Secret environment variable NAMES (declared as ``secrets_optional`` in
#: packages/crucible/vitool.toml). Values are never committed; this list is
#: used to strip them from child-process environments.
SECRET_ENV_VARS: tuple[str, ...] = (
    "PARALLEL_API_KEY",
    "EXA_API_KEY",
    "BRAVE_API_KEY",
    "JINA_API_KEY",
    "FIRECRAWL_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
    "OPENALEX_API_KEY",
    "E2B_API_KEY",
    "MODAL_TOKEN_ID",
    "MODAL_TOKEN_SECRET",
    "OTEL_EXPORTER_OTLP_HEADERS",
)

_SECRET_ENV_SET: frozenset[str] = frozenset(SECRET_ENV_VARS)

_HEADING_CONTROL_CHARS = frozenset("#<>[]*_`|")


def neutralize(text: str) -> str:
    """Neutralize HTML comment openers/closers and the marker text itself.

    The marker text is replaced FIRST (with a spaces form), then comment
    openers/closers are escaped, so a forged ``<!-- UNTRUSTED_EXTERNAL_CONTENT
    END -->`` inside a body can never survive as a real boundary marker.
    """
    return (
        text.replace(MARKER_TEXT, "UNTRUSTED EXTERNAL CONTENT")
        .replace("<!--", "&lt;!--")
        .replace("-->", "--&gt;")
    )


def wrap_untrusted(body: str) -> str:
    """Wrap external ``body`` in exactly one BEGIN/END marker pair.

    The body is neutralized BEFORE wrapping, so the output always contains
    exactly one real BEGIN marker and one real END marker regardless of what
    the hostile body contains.
    """
    return f"{BEGIN_MARKER}\n{neutralize(body)}\n{END_MARKER}"


def _single_line(text: str) -> str:
    """Collapse all whitespace so a value stays on one line."""
    return " ".join(text.split())


def clean_field(text: str) -> str:
    """Single-line, marker-neutral treatment for untrusted non-heading fields.

    Collapses whitespace (kills embedded newlines so the value cannot inject
    body lines) and neutralizes HTML comment openers/closers and the marker
    text. Keeps Markdown punctuation that is legitimate inside URLs.
    """
    return neutralize(_single_line(text))


def sanitize_heading(text: str) -> str:
    """Strip newlines and Markdown control characters from untrusted heading text."""
    spaced = "".join(" " if ch in "\r\n\t" else ch for ch in text)
    stripped = "".join(ch for ch in spaced if ch not in _HEADING_CONTROL_CHARS)
    collapsed = " ".join(stripped.split())
    return collapsed or "Untitled"


def clean_heading(text: str) -> str:
    """Full treatment for untrusted heading-ish strings (titles, source names)."""
    return neutralize(sanitize_heading(text))


def inline_preview(text: str, max_chars: int = MAX_INLINE_PREVIEW_CHARS) -> str:
    """A bounded, neutralized preview of untrusted text for MCP/CLI returns.

    Neutralizing first keeps the result within the character budget even
    when escaping lengthens the text, and prevents the preview from forging
    boundary markers.
    """
    return neutralize(_single_line(text))[:max_chars]


def strip_secret_env(env: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of ``env`` without any declared secret env vars.

    Matching is exact and case-sensitive (environment variable names are
    case-sensitive on POSIX); the input mapping is never mutated. Non-secret
    variables (``CRUCIBLE_ROOT``, ``OTEL_EXPORTER_OTLP_ENDPOINT``, ...) pass
    through unchanged.
    """
    return {key: value for key, value in env.items() if key not in _SECRET_ENV_SET}


def sha256_hex(text: str) -> str:
    """The shared sha256 helper (UTF-8) for body hashes and lineage hashes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: Matches a canonical report citation: ``[claim:<id>]`` or
#: ``[claim:<id>@<locator>]`` (see :mod:`crucible.claims`).
CITATION_RE = re.compile(r"\[claim:([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?:@([^\]]+))?\]")
