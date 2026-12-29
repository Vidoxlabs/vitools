"""The three-stage web-to-Markdown fetch waterfall (M2).

Waterfall order (``fetch_url``): **Tier 1 Jina Reader** -> on classified
failure **Tier 2 Firecrawl Cloud v2** (only when ``FIRECRAWL_API_KEY`` is
present; otherwise a ``skipped_not_configured`` attempt is recorded) ->
**Tier 3 local fallback** (plain httpx GET + stdlib HTML-to-text). Each
tier's attempt is recorded immediately in the ``fetch_attempts`` table
(schema v2) in its own write transaction, so the audit trail survives a
crash between tiers; attempt ``detail`` strings never contain response
bodies or credentials.

Tiers (each a :class:`FetchProvider` over an INJECTABLE httpx transport):

- ``jina`` — GET ``https://r.jina.ai/<url>`` with the exact header
  ``X-Remove-Selector: nav, header, footer`` and ``Authorization: Bearer
  <JINA_API_KEY>`` ONLY when the key is present. Explicit failure
  classification (structured outcome field, documented): non-2xx ->
  ``http_error``; HTTP 2xx with empty/whitespace body -> ``empty_body``;
  challenge/CAPTCHA marker text in the body -> ``challenge`` (markers:
  :data:`CHALLENGE_MARKERS`, case-insensitive substring match); transport
  failure -> ``network_error``. Any classified failure escalates.
- ``firecrawl`` — POST ``https://api.firecrawl.dev/v2/scrape`` with
  ``Authorization: Bearer <FIRECRAWL_API_KEY>`` and body
  ``{"url": ..., "formats": ["markdown"]}``; REST client only (Firecrawl
  server code is AGPL and is never vendored — docs/security.md). Outcomes:
  ``http_error`` / ``network_error`` / ``malformed_payload`` (non-JSON,
  ``success`` not true) / ``empty_body`` (missing markdown).
- ``local`` — plain GET of the URL; the body goes through
  :func:`html_to_text` (stdlib ``html.parser``: script/style/noscript/
  template removal, entity decoding, block tags become newlines,
  whitespace collapsed). Limits (documented): no main-content/readability
  extraction, no table structure, JSON APIs come back as raw-ish text.

Output contract: the tier's markdown is wrapped with
:func:`crucible.security.wrap_untrusted` (exactly one BEGIN/END pair
survives, forged markers inside the body are neutralized), written
atomically to ``corpus/fetched/<source_id>.md``, and its sha256 is recorded
on the ``sources`` row (upserted via ``register_sources(update_content=
True)``) together with the session-relative ``local_path``. Titles/URLs pass
through ``clean_heading``/``clean_field``. The return value carries disk
pointers only. When every tier fails, ``CRUCIBLE_FETCH_FAILED`` (exit 3)
raises AFTER all attempts are recorded.

M3 seam: :class:`CorpusIndexer` is the chunking/indexing Protocol;
``fetch_url`` calls it after the file write + source upsert. The default
:class:`NoOpCorpusIndexer` does nothing, so M3 plugs in a real indexer
without refactoring fetch.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx

from crucible.db import utcnow_iso, write_file_atomic, write_transaction
from crucible.errors import CrucibleError
from crucible.paths import session_dir, validate_session_id
from crucible.security import clean_field, clean_heading, sha256_hex, wrap_untrusted
from crucible.sources import (
    SourceInput,
    domain_tier,
    fold_host,
    register_sources,
    require_session,
    source_id_for,
)

#: Jina Reader base URL; the target URL is appended raw after it.
JINA_READER_BASE = "https://r.jina.ai/"

#: The exact mandated Jina header name and value.
JINA_REMOVE_SELECTOR_HEADER = "X-Remove-Selector"
JINA_REMOVE_SELECTOR_VALUE = "nav, header, footer"

#: Firecrawl Cloud v2 scrape endpoint (REST client only; AGPL server code
#: is never vendored — see docs/security.md).
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"

#: Challenge/CAPTCHA marker substrings (casefolded) that classify a Jina
#: HTTP-200 body as a ``challenge`` failure. Owner-chosen heuristic list.
CHALLENGE_MARKERS: tuple[str, ...] = (
    "captcha",
    "g-recaptcha",
    "h-captcha",
    "hcaptcha",
    "cf-challenge",
    "cf-chl",
    "challenge-platform",
    "verify you are human",
    "verify that you are human",
    "please confirm you are a human",
    "enable javascript and cookies",
    "attention required!",
    "ddos protection by",
    "checking your browser",
    "just a moment...",
)

#: Default HTTP timeouts per tier (seconds).
DEFAULT_TIMEOUT_SECONDS = 60.0
LOCAL_TIMEOUT_SECONDS = 30.0

#: Outcome vocabulary recorded in fetch_attempts.outcome.
OUTCOMES: tuple[str, ...] = (
    "ok",
    "http_error",
    "empty_body",
    "challenge",
    "network_error",
    "malformed_payload",
    "skipped_not_configured",
)


@dataclass(frozen=True)
class TierAttempt:
    """One recorded waterfall attempt (tier, classified outcome, detail)."""

    tier: str
    outcome: str
    detail: str = ""


@dataclass(frozen=True)
class FetchTierOutput:
    """One tier's raw result; ``markdown`` is set only when outcome == ok."""

    tier: str
    outcome: str
    markdown: str = ""
    detail: str = ""


class FetchProvider(Protocol):
    """The tier seam: fetch one URL to markdown with classified failures."""

    name: str

    def fetch_markdown(self, url: str) -> FetchTierOutput:
        """Attempt the tier; failures are CLASSIFIED, never raised."""
        ...


def _contains_challenge_marker(body: str) -> bool:
    """Case-insensitive substring match of the challenge markers."""
    folded = body.casefold()
    return any(marker in folded for marker in CHALLENGE_MARKERS)


class JinaReaderProvider:
    """Tier 1: Jina Reader (GET r.jina.ai/<url>, exact remove-selector header)."""

    name = "jina"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def fetch_markdown(self, url: str) -> FetchTierOutput:
        headers = {JINA_REMOVE_SELECTOR_HEADER: JINA_REMOVE_SELECTOR_VALUE}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            response = self._client.get(f"{JINA_READER_BASE}{url}", headers=headers)
        except httpx.HTTPError as exc:
            return FetchTierOutput(
                tier=self.name, outcome="network_error", detail=type(exc).__name__
            )
        if not 200 <= response.status_code < 300:
            return FetchTierOutput(
                tier=self.name,
                outcome="http_error",
                detail=f"status={response.status_code}",
            )
        body = response.text
        if not body.strip():
            return FetchTierOutput(
                tier=self.name, outcome="empty_body", detail="HTTP 2xx with empty body"
            )
        if _contains_challenge_marker(body):
            return FetchTierOutput(
                tier=self.name, outcome="challenge", detail="challenge marker in body"
            )
        return FetchTierOutput(tier=self.name, outcome="ok", markdown=body)


class FirecrawlProvider:
    """Tier 2: Firecrawl Cloud v2 REST (POST /v2/scrape, Bearer key)."""

    name = "firecrawl"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def fetch_markdown(self, url: str) -> FetchTierOutput:
        try:
            response = self._client.post(
                FIRECRAWL_SCRAPE_URL,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={"url": url, "formats": ["markdown"]},
            )
        except httpx.HTTPError as exc:
            return FetchTierOutput(
                tier=self.name, outcome="network_error", detail=type(exc).__name__
            )
        if not 200 <= response.status_code < 300:
            return FetchTierOutput(
                tier=self.name,
                outcome="http_error",
                detail=f"status={response.status_code}",
            )
        try:
            payload: object = response.json()
        except ValueError:
            return FetchTierOutput(
                tier=self.name, outcome="malformed_payload", detail="non-JSON body"
            )
        if not isinstance(payload, dict) or payload.get("success") is not True:
            return FetchTierOutput(
                tier=self.name, outcome="malformed_payload", detail="success is not true"
            )
        data = payload.get("data")
        markdown = data.get("markdown") if isinstance(data, dict) else None
        if not isinstance(markdown, str) or not markdown.strip():
            return FetchTierOutput(
                tier=self.name, outcome="empty_body", detail="missing markdown field"
            )
        return FetchTierOutput(tier=self.name, outcome="ok", markdown=markdown)


_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "hr",
        "li",
        "ul",
        "ol",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "tr",
        "table",
        "section",
        "article",
        "header",
        "footer",
        "blockquote",
        "pre",
    }
)


class _TextExtractor(HTMLParser):
    """Deterministic stdlib HTML-to-text collector (no readability algorithm)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
        elif self._skip_depth == 0 and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Deterministic stdlib HTML-to-text heuristic.

    Removes script/style/noscript/template content, decodes entities, turns
    block-level tags into newlines, and collapses whitespace per line.
    Limits: no main-content extraction, no table structure, no readability
    scoring; non-HTML bodies pass through as text.
    """
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    return "\n".join(line for line in lines if line)


class LocalFallbackProvider:
    """Tier 3: plain httpx GET + the stdlib HTML-to-text heuristic."""

    name = "local"

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = LOCAL_TIMEOUT_SECONDS,
    ) -> None:
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def fetch_markdown(self, url: str) -> FetchTierOutput:
        try:
            response = self._client.get(url, headers={"Accept": "text/html, text/plain, */*"})
        except httpx.HTTPError as exc:
            return FetchTierOutput(
                tier=self.name, outcome="network_error", detail=type(exc).__name__
            )
        if not 200 <= response.status_code < 300:
            return FetchTierOutput(
                tier=self.name,
                outcome="http_error",
                detail=f"status={response.status_code}",
            )
        text = html_to_text(response.text)
        if not text.strip():
            return FetchTierOutput(
                tier=self.name, outcome="empty_body", detail="no text after HTML stripping"
            )
        return FetchTierOutput(tier=self.name, outcome="ok", markdown=text)


def build_tier_plan(
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[tuple[str, FetchProvider | None]]:
    """The waterfall plan: jina always, firecrawl only when keyed, local always.

    A ``None`` provider marks a skipped tier (recorded as
    ``skipped_not_configured`` when the waterfall reaches it).
    """
    jina_key = env.get("JINA_API_KEY", "").strip() or None
    firecrawl_key = env.get("FIRECRAWL_API_KEY", "").strip() or None
    return [
        ("jina", JinaReaderProvider(jina_key, transport=transport)),
        (
            "firecrawl",
            FirecrawlProvider(firecrawl_key, transport=transport) if firecrawl_key else None,
        ),
        ("local", LocalFallbackProvider(transport=transport)),
    ]


@runtime_checkable
class CorpusIndexer(Protocol):
    """The M3 chunking/indexing seam; fetch calls it after a successful write."""

    def index_source(
        self, *, session_id: str, source_id: str, local_path: str, sha256: str
    ) -> None:
        """Index one fetched source file (chunking + FTS5/TF-IDF; see crucible.corpus)."""
        ...


class NoOpCorpusIndexer:
    """The Python-API default indexer: a deliberate no-op.

    The CLI and MCP surfaces pass the real :class:`crucible.corpus.SqliteCorpusIndexer`;
    API callers that want indexing pass one explicitly.
    """

    def index_source(
        self, *, session_id: str, source_id: str, local_path: str, sha256: str
    ) -> None:
        """Do nothing (pass a real indexer to chunk + index)."""
        return None


@dataclass(frozen=True)
class FetchResult:
    """The disk-pointer-only fetch return."""

    source_id: str
    path: str
    sha256: str
    tier: str
    title: str
    attempts: list[TierAttempt]


def _record_attempt(
    conn: sqlite3.Connection,
    session_id: str,
    source_id: str,
    url: str,
    attempt: TierAttempt,
    created_at: str,
) -> None:
    """Record one tier attempt in its own write transaction (durable audit)."""
    with write_transaction(conn):
        conn.execute(
            "INSERT INTO fetch_attempts (attempt_id, session_id, source_id, url, tier, "
            "outcome, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"att-{uuid.uuid4().hex[:16]}",
                session_id,
                source_id,
                url,
                attempt.tier,
                attempt.outcome,
                attempt.detail,
                created_at,
            ),
        )


def _extract_title(markdown: str) -> str:
    """The first ATX heading of the markdown, cleaned; '' when absent."""
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return clean_heading(heading)
    return ""


def _validate_fetch_url(url: str) -> str:
    """Clean + validate an http(s) URL; raise CRUCIBLE_INPUT_INVALID otherwise."""
    cleaned = clean_field(url)
    if not cleaned:
        raise CrucibleError.input_invalid("fetch URL must not be empty")
    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise CrucibleError.input_invalid(f"fetch URL {cleaned!r} is not parseable") from exc
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CrucibleError.input_invalid(f"fetch URL {cleaned!r} must be an absolute http(s) URL")
    return cleaned


def fetch_url(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    url: str,
    *,
    transport: httpx.BaseTransport | None = None,
    env: Mapping[str, str] | None = None,
    now: Callable[[], str] = utcnow_iso,
    indexer: CorpusIndexer | None = None,
) -> FetchResult:
    """Run the fetch waterfall for one URL; return disk pointers only.

    ``conn`` must come from :func:`crucible.db.connect_existing_session`
    (caller owns it) and the session row must already exist. ``env`` defaults
    to the process environment. Raises ``CRUCIBLE_INPUT_INVALID`` (bad URL),
    ``CRUCIBLE_SESSION_INVALID`` (bad
    session id), or ``CRUCIBLE_FETCH_FAILED`` (exit 3) after every tier
    failed — with all attempts already recorded in ``fetch_attempts``.
    """
    validate_session_id(session_id)
    cleaned_url = _validate_fetch_url(url)
    environment = dict(env) if env is not None else dict(os.environ)
    require_session(conn, session_id)
    source_id = source_id_for(session_id, cleaned_url)

    attempts: list[TierAttempt] = []
    markdown: str | None = None
    used_tier = ""
    for tier_name, provider in build_tier_plan(environment, transport=transport):
        if provider is None:
            attempt = TierAttempt(
                tier=tier_name,
                outcome="skipped_not_configured",
                detail="credential not set in the environment",
            )
        else:
            output = provider.fetch_markdown(cleaned_url)
            attempt = TierAttempt(tier=tier_name, outcome=output.outcome, detail=output.detail)
            if output.outcome == "ok" and output.markdown.strip():
                markdown = output.markdown
                used_tier = tier_name
        attempts.append(attempt)
        _record_attempt(conn, session_id, source_id, cleaned_url, attempt, now())
        if markdown is not None:
            break

    if markdown is None:
        summary = "; ".join(f"{a.tier}={a.outcome}" for a in attempts)
        raise CrucibleError.fetch_failed(f"all fetch tiers failed for {cleaned_url!r} ({summary})")

    body = wrap_untrusted(markdown)
    digest = sha256_hex(body)
    fetched_dir = session_dir(root, session_id) / "corpus" / "fetched"
    fetched_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{source_id}.md"
    write_file_atomic(fetched_dir / filename, body)
    relative_path = f"corpus/fetched/{filename}"
    register_sources(
        conn,
        root,
        session_id,
        [
            SourceInput(
                key=cleaned_url,
                url=cleaned_url,
                modality="web",
                domain_authority_tier=domain_tier(fold_host(cleaned_url)),
                local_path=relative_path,
                sha256=digest,
            )
        ],
        update_content=True,
    )
    active_indexer = indexer if indexer is not None else NoOpCorpusIndexer()
    active_indexer.index_source(
        session_id=session_id,
        source_id=source_id,
        local_path=relative_path,
        sha256=digest,
    )
    return FetchResult(
        source_id=source_id,
        path=relative_path,
        sha256=digest,
        tier=used_tier,
        title=_extract_title(markdown),
        attempts=attempts,
    )


__all__ = [
    "CHALLENGE_MARKERS",
    "DEFAULT_TIMEOUT_SECONDS",
    "FIRECRAWL_SCRAPE_URL",
    "JINA_READER_BASE",
    "JINA_REMOVE_SELECTOR_HEADER",
    "JINA_REMOVE_SELECTOR_VALUE",
    "LOCAL_TIMEOUT_SECONDS",
    "OUTCOMES",
    "CorpusIndexer",
    "FetchProvider",
    "FetchResult",
    "FetchTierOutput",
    "FirecrawlProvider",
    "JinaReaderProvider",
    "LocalFallbackProvider",
    "NoOpCorpusIndexer",
    "TierAttempt",
    "build_tier_plan",
    "fetch_url",
    "html_to_text",
]
