"""Bounded multi-provider web search with pre-crawl scoring (M2).

Pipeline (``search()``): resolve provider -> normalize + dedup-check queries
-> call the provider per query (HTTP outside any write lock) -> clean fields
-> enforce the per-query token budget -> score hits -> explore-exploit
diverse selection -> write SERP payload files -> ONE write transaction
(session-row require + query rows + source rows) -> return disk pointers
only. Session creation is explicit-init-only (M5b): an unknown session id
raises CRUCIBLE_SESSION_INVALID before any provider call.

Providers
---------
:class:`SearchProvider` is the typing.Protocol seam; the four
implementations are thin REST clients over an INJECTABLE httpx transport
(constructor takes ``transport``; tests use ``httpx.MockTransport``):

- ``parallel``  POST https://api.parallel.ai/v1/search, ``x-api-key`` header,
  body ``{"objective", "search_queries": [q], "advanced_settings":
  {"max_results": n}}``; results at ``results[].url/title/excerpts``.
- ``exa``       POST https://api.exa.ai/search, ``x-api-key`` header, body
  ``{"query", "numResults", "contents": {"highlights": true}}``; results at
  ``results[].url/title/publishedDate/highlights``.
- ``brave``     GET https://api.search.brave.com/res/v1/web/search with
  ``q``/``count`` params, ``X-Subscription-Token`` + ``Accept: application/json``
  headers; results at ``web.results[].url/title/description/page_age``.
- ``searxng``   GET ``<CRUCIBLE_SEARXNG_URL>/search`` with ``q``/
  ``format=json`` params, NO auth header (self-hosted); results at
  ``results[].url/title/content``.

API keys are read from env (``PARALLEL_API_KEY``/``EXA_API_KEY``/
``BRAVE_API_KEY``; searxng needs ``CRUCIBLE_SEARXNG_URL``), presence-checked,
NEVER logged or echoed — error messages carry status codes and exception
CLASS names only. Selection: explicit provider name, else ``auto`` = first
configured provider in :data:`PROVIDER_ORDER`. A requested-but-unconfigured
provider (or auto with none configured) raises
``CRUCIBLE_PROVIDER_NOT_CONFIGURED`` (exit 6); upstream HTTP/protocol
failures raise ``CRUCIBLE_PROVIDER_ERROR`` (exit 3). Providers return RAW
hits; :func:`search` is the security boundary (clean_field + budget).

Token budget
------------
:data:`MAX_QUERY_TOKENS` = 8,192 per query. :func:`count_tokens` is
deterministic: tokens are maximal runs of Unicode word characters
(``\\w+``) or single non-word non-whitespace characters (``[^\\w\\s]``);
whitespace is free. :func:`enforce_token_budget` counts
title+snippet+url per hit on the CLEANED text; when a query's hits exceed
the budget it walks hits in provider order, truncating each snippet at a
token boundary (:func:`truncate_to_tokens`) and dropping hits whose
title+url alone cannot fit, so the stored payload is always <= budget
(exactly-at-budget passes through unchanged).

Near-duplicate query blocking
-----------------------------
:func:`normalize_query` casefolds, replaces every non-word non-whitespace
run with a space (punctuation stripped, Unicode letters kept), turns
underscores into spaces, and collapses whitespace. Executed queries persist
in the ``search_queries`` table (schema v2) keyed
``UNIQUE(session_id, normalized)``. A new query is blocked with
``CRUCIBLE_DUPLICATE_QUERY`` (exit 2) when its normalized form exactly
matches a prior query of the session, or when its token-Jaccard similarity
(:func:`token_jaccard`) against any prior query is >=
:data:`NEAR_DUP_JACCARD_THRESHOLD` (0.8). The check runs once before the
provider calls (fast fail) and again INSIDE the write transaction (the
BEGIN IMMEDIATE lock plus the UNIQUE constraint make it race-safe).

Pre-crawl composite scoring (deterministic; docs/decisions.md records it)::

    score = 0.35 * min(1, appearances/3)          # cross-query frequency
          + 0.30 * TIER_WEIGHTS[domain_tier(host)] # A=1.0 B=0.7 C=0.4 D=0.1
          + 0.15 * 1/(1 + path_depth)             # path-depth decay
          + 0.20 * recency_score(published_at)     # claims.py facet R
    if is_paywall_or_login(url): score *= 0.25    # paywall/login demotion

``appearances`` counts how many queries OF THE CALL's batch returned the
URL (the MCP tool issues one query per call, so it is 1 there; persisting
cross-call frequency needs the M3 corpus). Ties break by URL ascending.
:func:`select_diverse` then picks top-k greedily across DISTINCT hostnames
in score order, filling remaining slots in score order — two same-domain
hits never both make top-k while another domain is available.

Outputs: raw SERP payloads go to ``corpus/serp/serp-<sha256(normalized)[:16]>.json``
(atomic, deterministic name); hits register in ``sources``; the return value
carries ONLY compact source ids + session-relative file pointers (the
disk-pointer contract — no raw payloads over MCP/CLI).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from crucible.claims import recency_score, tier_weight
from crucible.db import utcnow_iso, write_file_atomic, write_transaction
from crucible.errors import CrucibleError
from crucible.paths import session_dir, validate_session_id
from crucible.security import clean_field, sha256_hex
from crucible.sources import (
    SourceInput,
    domain_tier,
    fold_host,
    insert_source_rows,
    is_paywall_or_login,
    path_depth,
    require_session,
)

#: Per-query token budget (owner-mandated bound).
MAX_QUERY_TOKENS = 8192

#: Token-Jaccard threshold at/above which a query is a blocked near-duplicate.
NEAR_DUP_JACCARD_THRESHOLD = 0.8

#: Limit bounds for one query's selection.
MAX_LIMIT = 50

#: Auto-selection order: first configured provider wins.
PROVIDER_ORDER: tuple[str, ...] = ("parallel", "exa", "brave", "searxng")

#: Env var holding each key-gated provider's credential.
PROVIDER_ENV_KEYS: dict[str, str] = {
    "parallel": "PARALLEL_API_KEY",
    "exa": "EXA_API_KEY",
    "brave": "BRAVE_API_KEY",
}

#: Env var holding the self-hosted SearxNG base URL (no credential).
SEARXNG_ENV_URL = "CRUCIBLE_SEARXNG_URL"

#: Composite scoring weights (sum to 1.0; docs/decisions.md).
W_FREQ = 0.35
W_TIER = 0.30
W_DEPTH = 0.15
W_FRESH = 0.20

#: Appearances needed for full frequency credit.
FREQ_FULL_APPEARANCES = 3

#: Multiplicative demotion for paywall/login-host hits.
PAYWALL_FACTOR = 0.25

#: Default HTTP timeout for provider clients (seconds).
DEFAULT_TIMEOUT_SECONDS = 30.0

#: Deterministic token definition: word runs or single punctuation chars.
TOKEN_RE = re.compile(r"\w+|[^\w\s]")

#: ISO date shape accepted for provider-supplied publication dates.
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def count_tokens(text: str) -> int:
    """Deterministic token count: ``\\w+`` runs + single ``[^\\w\\s]`` chars."""
    return len(TOKEN_RE.findall(text))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Cut ``text`` at a token boundary so the result has <= max_tokens tokens."""
    if max_tokens <= 0:
        return ""
    matches = list(TOKEN_RE.finditer(text))
    if len(matches) <= max_tokens:
        return text
    return text[: matches[max_tokens - 1].end()]


@dataclass(frozen=True)
class RawHit:
    """One raw provider hit (uncleaned; :func:`search` is the boundary)."""

    url: str
    title: str = ""
    snippet: str = ""
    published_at: str | None = None


def _hit_tokens(hit: RawHit) -> int:
    """Budget tokens of one hit: title + snippet + url (whitespace free)."""
    return count_tokens(hit.title) + count_tokens(hit.snippet) + count_tokens(hit.url)


def enforce_token_budget(hits: Sequence[RawHit], budget: int = MAX_QUERY_TOKENS) -> list[RawHit]:
    """Enforce the per-query token budget deterministically.

    At/under budget the hits pass through unchanged. Over budget: walk in
    given order, truncate each snippet at a token boundary to what remains,
    and drop hits whose title+url alone exceed the remaining budget (later,
    smaller hits may still fit).
    """
    if sum(_hit_tokens(hit) for hit in hits) <= budget:
        return list(hits)
    out: list[RawHit] = []
    remaining = budget
    for hit in hits:
        fixed = count_tokens(hit.title) + count_tokens(hit.url)
        if fixed > remaining:
            continue
        snippet = truncate_to_tokens(hit.snippet, remaining - fixed)
        out.append(
            RawHit(url=hit.url, title=hit.title, snippet=snippet, published_at=hit.published_at)
        )
        remaining -= fixed + count_tokens(snippet)
    return out


def normalize_query(query: str) -> str:
    """Canonical query form: casefold, strip punctuation, collapse whitespace."""
    folded = query.casefold()
    kept = re.sub(r"[^\w\s]", " ", folded)
    kept = kept.replace("_", " ")
    return " ".join(kept.split())


def token_jaccard(a_normalized: str, b_normalized: str) -> float:
    """Token-set Jaccard similarity of two NORMALIZED queries, in [0, 1]."""
    set_a = set(a_normalized.split())
    set_b = set(b_normalized.split())
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


class SearchProvider(Protocol):
    """The provider seam: a named bounded web search over HTTP."""

    name: str

    def search(self, query: str, limit: int) -> list[RawHit]:
        """Return raw hits for one query; raise CRUCIBLE_PROVIDER_ERROR on failure."""
        ...


def _json_object(response: httpx.Response, provider: str) -> dict[str, Any]:
    """Parse a 2xx response body as a JSON object or raise provider_error."""
    try:
        payload: Any = response.json()
    except ValueError as exc:
        raise CrucibleError.provider_error(f"{provider} returned a malformed JSON payload") from exc
    if not isinstance(payload, dict):
        raise CrucibleError.provider_error(f"{provider} returned a non-object JSON payload")
    return payload


def _check_status(response: httpx.Response, provider: str) -> None:
    """Raise provider_error on non-2xx (status code only, never body/key)."""
    if not 200 <= response.status_code < 300:
        raise CrucibleError.provider_error(f"{provider} returned HTTP {response.status_code}")


def _as_text(value: Any) -> str:
    """Coerce a JSON value to text deterministically (non-strings -> '')."""
    return value if isinstance(value, str) else ""


class ParallelProvider:
    """Parallel Web Systems search (POST /v1/search, x-api-key header)."""

    name = "parallel"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def search(self, query: str, limit: int) -> list[RawHit]:
        try:
            response = self._client.post(
                "https://api.parallel.ai/v1/search",
                headers={"x-api-key": self._api_key, "Content-Type": "application/json"},
                json={
                    "objective": query,
                    "search_queries": [query],
                    "advanced_settings": {"max_results": limit},
                },
            )
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"parallel request failed ({type(exc).__name__})"
            ) from exc
        _check_status(response, "parallel")
        payload = _json_object(response, "parallel")
        results = payload.get("results")
        if not isinstance(results, list):
            raise CrucibleError.provider_error("parallel payload missing results list")
        hits: list[RawHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = _as_text(item.get("url"))
            if not url:
                continue  # hits without a url are unusable; skipped deterministically
            excerpts = item.get("excerpts")
            if isinstance(excerpts, list):
                snippet = "\n".join(_as_text(part) for part in excerpts)
            else:
                snippet = _as_text(excerpts)
            hits.append(RawHit(url=url, title=_as_text(item.get("title")), snippet=snippet))
        return hits


class ExaProvider:
    """Exa search (POST /search, x-api-key header, highlights as snippets)."""

    name = "exa"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def search(self, query: str, limit: int) -> list[RawHit]:
        try:
            response = self._client.post(
                "https://api.exa.ai/search",
                headers={"x-api-key": self._api_key, "Content-Type": "application/json"},
                json={"query": query, "numResults": limit, "contents": {"highlights": True}},
            )
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"exa request failed ({type(exc).__name__})"
            ) from exc
        _check_status(response, "exa")
        payload = _json_object(response, "exa")
        results = payload.get("results")
        if not isinstance(results, list):
            raise CrucibleError.provider_error("exa payload missing results list")
        hits: list[RawHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = _as_text(item.get("url"))
            if not url:
                continue
            highlights = item.get("highlights")
            snippet = (
                " ".join(_as_text(part) for part in highlights)
                if isinstance(highlights, list)
                else ""
            )
            published = _as_text(item.get("publishedDate"))
            hits.append(
                RawHit(
                    url=url,
                    title=_as_text(item.get("title")),
                    snippet=snippet,
                    published_at=published or None,
                )
            )
        return hits


class BraveProvider:
    """Brave Search (GET /res/v1/web/search, X-Subscription-Token header)."""

    name = "brave"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def search(self, query: str, limit: int) -> list[RawHit]:
        try:
            response = self._client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": limit},
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": self._api_key,
                },
            )
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"brave request failed ({type(exc).__name__})"
            ) from exc
        _check_status(response, "brave")
        payload = _json_object(response, "brave")
        web = payload.get("web")
        results = web.get("results") if isinstance(web, dict) else None
        if not isinstance(results, list):
            raise CrucibleError.provider_error("brave payload missing web.results list")
        hits: list[RawHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = _as_text(item.get("url"))
            if not url:
                continue
            page_age = _as_text(item.get("page_age"))
            # Only ISO-shaped dates are kept; relative ages ("3 days ago") -> None.
            published = page_age if _ISO_DATE_RE.match(page_age) else None
            hits.append(
                RawHit(
                    url=url,
                    title=_as_text(item.get("title")),
                    snippet=_as_text(item.get("description")),
                    published_at=published,
                )
            )
        return hits


class SearxngProvider:
    """Self-hosted SearxNG (GET <base>/search, format=json, no auth header)."""

    name = "searxng"

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def search(self, query: str, limit: int) -> list[RawHit]:
        try:
            response = self._client.get(
                f"{self._base_url}/search",
                params={"q": query, "format": "json"},
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"searxng request failed ({type(exc).__name__})"
            ) from exc
        _check_status(response, "searxng")
        payload = _json_object(response, "searxng")
        results = payload.get("results")
        if not isinstance(results, list):
            raise CrucibleError.provider_error("searxng payload missing results list")
        hits: list[RawHit] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = _as_text(item.get("url"))
            if not url:
                continue
            hits.append(
                RawHit(
                    url=url,
                    title=_as_text(item.get("title")),
                    snippet=_as_text(item.get("content")),
                )
            )
        return hits[:limit]


def provider_configured(name: str, env: Mapping[str, str]) -> bool:
    """Whether a provider has its credential/URL configured (boolean presence)."""
    if name == "searxng":
        return bool(env.get(SEARXNG_ENV_URL, "").strip())
    key = PROVIDER_ENV_KEYS.get(name)
    if key is None:
        return False
    return bool(env.get(key, "").strip())


def resolve_provider(
    name: str,
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> SearchProvider:
    """Resolve a provider by explicit name or ``auto`` (first configured).

    Raises ``CRUCIBLE_INPUT_INVALID`` for an unknown name and
    ``CRUCIBLE_PROVIDER_NOT_CONFIGURED`` (exit 6) when the requested
    provider — or every provider under ``auto`` — lacks its credential.
    """
    if name != "auto" and name not in PROVIDER_ORDER:
        raise CrucibleError.input_invalid(
            f"unknown search provider {name!r}; expected one of {PROVIDER_ORDER} or 'auto'"
        )
    candidates = PROVIDER_ORDER if name == "auto" else (name,)
    for candidate in candidates:
        if not provider_configured(candidate, env):
            continue
        if candidate == "searxng":
            return SearxngProvider(
                env[SEARXNG_ENV_URL].strip(), transport=transport, timeout=timeout
            )
        key = PROVIDER_ENV_KEYS[candidate]
        api_key = env[key].strip()
        if candidate == "parallel":
            return ParallelProvider(api_key, transport=transport, timeout=timeout)
        if candidate == "exa":
            return ExaProvider(api_key, transport=transport, timeout=timeout)
        return BraveProvider(api_key, transport=transport, timeout=timeout)
    if name == "auto":
        raise CrucibleError.provider_not_configured(
            "no search provider is configured; set PARALLEL_API_KEY, EXA_API_KEY, "
            f"BRAVE_API_KEY, or {SEARXNG_ENV_URL}"
        )
    key_name = SEARXNG_ENV_URL if name == "searxng" else PROVIDER_ENV_KEYS[name]
    raise CrucibleError.provider_not_configured(
        f"search provider {name!r} is not configured; set {key_name}"
    )


def score_hit(hit: RawHit, appearances: int, reference: datetime) -> float:
    """The deterministic pre-crawl composite score (see module docstring)."""
    freq = min(1.0, appearances / FREQ_FULL_APPEARANCES)
    tier = tier_weight(domain_tier(fold_host(hit.url)))
    depth = 1.0 / (1.0 + path_depth(hit.url))
    fresh = recency_score(hit.published_at, reference)
    score = W_FREQ * freq + W_TIER * tier + W_DEPTH * depth + W_FRESH * fresh
    if is_paywall_or_login(hit.url):
        score *= PAYWALL_FACTOR
    return score


def select_diverse(scored: Sequence[tuple[RawHit, float]], k: int) -> list[RawHit]:
    """Explore-exploit selection: top-k across DISTINCT hostnames, then fill.

    Greedy first pass in score order (ties broken by URL ascending) takes at
    most one hit per hostname; a second pass fills remaining slots in the
    same order, so k hits are returned whenever at least k candidates exist.
    """
    ordered = sorted(scored, key=lambda pair: (-pair[1], pair[0].url))
    selected: list[RawHit] = []
    used_hosts: set[str] = set()
    for hit, _score in ordered:
        host = fold_host(hit.url)
        if host in used_hosts:
            continue
        selected.append(hit)
        used_hosts.add(host)
        if len(selected) >= k:
            return selected
    for hit, _score in ordered:
        if len(selected) >= k:
            break
        if hit not in selected:
            selected.append(hit)
    return selected


@dataclass(frozen=True)
class QueryResult:
    """One query's compact outcome: normalized form, SERP pointer, source ids."""

    query: str
    normalized: str
    serp_path: str
    source_ids: list[str]


@dataclass(frozen=True)
class SearchResult:
    """The disk-pointer-only search return (no raw payloads)."""

    provider: str
    queries: list[QueryResult]
    source_ids: list[str]


def _load_prior_normalized(conn: sqlite3.Connection, session_id: str) -> list[str]:
    """Prior executed queries' normalized forms for a session (read-only)."""
    rows = conn.execute(
        "SELECT normalized FROM search_queries WHERE session_id = ? ORDER BY created_at",
        (session_id,),
    ).fetchall()
    return [str(row[0]) for row in rows]


def _check_duplicate(normalized: str, prior: Sequence[str]) -> None:
    """Raise CRUCIBLE_DUPLICATE_QUERY on an exact or near (Jaccard >= 0.8) dup."""
    if normalized in prior:
        raise CrucibleError.duplicate_query(
            f"query normalizes to {normalized!r}, already run in this session"
        )
    for other in prior:
        similarity = token_jaccard(normalized, other)
        if similarity >= NEAR_DUP_JACCARD_THRESHOLD:
            raise CrucibleError.duplicate_query(
                f"query normalizes to {normalized!r}, a near-duplicate (token-Jaccard "
                f"{similarity:.3f} >= {NEAR_DUP_JACCARD_THRESHOLD}) of prior query {other!r}"
            )


def _serp_json(
    *,
    provider: str,
    query: str,
    normalized: str,
    fetched_at: str,
    hits: Sequence[RawHit],
    scored: Mapping[str, float],
    selected_urls: set[str],
) -> str:
    """The deterministic SERP payload document (sorted keys, fixed indent)."""
    entries = [
        {
            "url": hit.url,
            "title": hit.title,
            "snippet": hit.snippet,
            "published_at": hit.published_at,
            "score": round(scored.get(hit.url, 0.0), 6),
            "selected": hit.url in selected_urls,
        }
        for hit in hits
    ]
    document = {
        "provider": provider,
        "query": query,
        "normalized": normalized,
        "fetched_at": fetched_at,
        "token_count": sum(_hit_tokens(hit) for hit in hits),
        "hits": entries,
    }
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def search(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    queries: Sequence[str],
    *,
    provider: str = "auto",
    limit: int = 10,
    budget: int = MAX_QUERY_TOKENS,
    transport: httpx.BaseTransport | None = None,
    env: Mapping[str, str] | None = None,
    now: Callable[[], str] = utcnow_iso,
    reference: datetime | None = None,
) -> SearchResult:
    """Run a bounded multi-query search; register hits; return disk pointers.

    ``conn`` must come from :func:`crucible.db.connect_existing_session`
    (the caller owns it; this function never closes it) and the session row
    must already exist — :func:`crucible.sources.require_session` fails
    closed with CRUCIBLE_SESSION_INVALID naming the id otherwise. ``env`` defaults to the process
    environment. ``now`` injects the timestamp clock; ``reference`` injects
    the scoring instant (default: ``now()`` parsed). Raises
    ``CRUCIBLE_INPUT_INVALID`` (bad session/queries/limit),
    ``CRUCIBLE_PROVIDER_NOT_CONFIGURED`` (exit 6),
    ``CRUCIBLE_PROVIDER_ERROR`` (exit 3, fail-fast on the first failed
    query), or ``CRUCIBLE_DUPLICATE_QUERY`` (exit 2).
    """
    validate_session_id(session_id)
    require_session(conn, session_id)
    if not queries:
        raise CrucibleError.input_invalid("at least one query is required")
    if not 1 <= limit <= MAX_LIMIT:
        raise CrucibleError.input_invalid(f"limit must be within 1..{MAX_LIMIT}")
    if budget < 1:
        raise CrucibleError.input_invalid("budget must be a positive token count")
    environment = dict(env) if env is not None else dict(os.environ)
    resolved_reference = reference if reference is not None else datetime.fromisoformat(now())

    normalized_queries: list[str] = []
    for raw_query in queries:
        if not raw_query.strip():
            raise CrucibleError.input_invalid("query must not be blank")
        normalized = normalize_query(raw_query)
        if not normalized:
            raise CrucibleError.input_invalid(
                "query must contain at least one letter or digit after normalization"
            )
        normalized_queries.append(normalized)

    selected_provider = resolve_provider(provider, environment, transport=transport)

    # Fast-fail dedup pre-check (re-checked inside the write transaction).
    prior = _load_prior_normalized(conn, session_id)
    seen_this_batch: list[str] = []
    for normalized in normalized_queries:
        _check_duplicate(normalized, [*prior, *seen_this_batch])
        seen_this_batch.append(normalized)

    # Provider calls happen OUTSIDE any write lock; fail fast on error.
    per_query_hits: list[list[RawHit]] = []
    for raw_query in queries:
        raw_hits = selected_provider.search(raw_query, limit)
        cleaned = [
            RawHit(
                url=clean_field(hit.url),
                title=clean_field(hit.title),
                snippet=clean_field(hit.snippet),
                published_at=clean_field(hit.published_at) if hit.published_at else None,
            )
            for hit in raw_hits
            if clean_field(hit.url)
        ]
        per_query_hits.append(enforce_token_budget(cleaned, budget=budget))

    # Cross-query appearance frequency within this call's batch.
    appearances: dict[str, int] = {}
    for hits in per_query_hits:
        for url in {hit.url for hit in hits}:
            appearances[url] = appearances.get(url, 0) + 1

    scored_per_query: list[list[tuple[RawHit, float]]] = []
    for hits in per_query_hits:
        scored_per_query.append(
            [(hit, score_hit(hit, appearances.get(hit.url, 1), resolved_reference)) for hit in hits]
        )
    selected_per_query = [select_diverse(scored, limit) for scored in scored_per_query]

    # SERP payload files (atomic, deterministic names) BEFORE the transaction.
    layout = session_dir(root, session_id)
    serp_dir = layout / "corpus" / "serp"
    serp_dir.mkdir(parents=True, exist_ok=True)
    fetched_at = now()
    serp_paths: list[str] = []
    for raw_query, normalized, hits, scored, selected in zip(
        queries,
        normalized_queries,
        per_query_hits,
        scored_per_query,
        selected_per_query,
        strict=True,
    ):
        name = f"serp-{sha256_hex(normalized)[:16]}.json"
        scored_map = {hit.url: score for hit, score in scored}
        selected_urls = {hit.url for hit in selected}
        write_file_atomic(
            serp_dir / name,
            _serp_json(
                provider=selected_provider.name,
                query=raw_query,
                normalized=normalized,
                fetched_at=fetched_at,
                hits=hits,
                scored=scored_map,
                selected_urls=selected_urls,
            ),
        )
        serp_paths.append(f"corpus/serp/{name}")

    # ONE write transaction: query rows + sources (the session row already
    # exists — require_session checked it before any provider call).
    query_results: list[QueryResult] = []
    all_source_ids: list[str] = []
    try:
        with write_transaction(conn):
            stamp = now()
            # Race-safe re-check inside the BEGIN IMMEDIATE lock.
            prior_inside = _load_prior_normalized(conn, session_id)
            seen_inside: list[str] = []
            for normalized in normalized_queries:
                _check_duplicate(normalized, [*prior_inside, *seen_inside])
                seen_inside.append(normalized)
            for raw_query, normalized in zip(queries, normalized_queries, strict=True):
                conn.execute(
                    "INSERT INTO search_queries (query_id, session_id, normalized, raw, "
                    "provider, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        f"qry-{sha256_hex(session_id + chr(10) + normalized)[:16]}",
                        session_id,
                        normalized,
                        raw_query,
                        selected_provider.name,
                        stamp,
                    ),
                )
            for selected, serp_path, raw_query, normalized in zip(
                selected_per_query, serp_paths, queries, normalized_queries, strict=True
            ):
                source_inputs = [
                    SourceInput(
                        key=hit.url,
                        url=hit.url,
                        domain_authority_tier=domain_tier(fold_host(hit.url)),
                        published_at=hit.published_at,
                    )
                    for hit in selected
                ]
                ids = insert_source_rows(conn, session_id, source_inputs, update_content=False)
                all_source_ids.extend(ids)
                query_results.append(
                    QueryResult(
                        query=raw_query,
                        normalized=normalized,
                        serp_path=serp_path,
                        source_ids=ids,
                    )
                )
    except sqlite3.IntegrityError as exc:
        # The UNIQUE(session_id, normalized) backstop caught a raced duplicate.
        raise CrucibleError.duplicate_query(
            "a concurrent search registered the same normalized query first"
        ) from exc

    # Dedup the union while preserving order.
    unique_ids = list(dict.fromkeys(all_source_ids))
    return SearchResult(
        provider=selected_provider.name,
        queries=query_results,
        source_ids=unique_ids,
    )


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "FREQ_FULL_APPEARANCES",
    "MAX_LIMIT",
    "MAX_QUERY_TOKENS",
    "NEAR_DUP_JACCARD_THRESHOLD",
    "PAYWALL_FACTOR",
    "PROVIDER_ENV_KEYS",
    "PROVIDER_ORDER",
    "SEARXNG_ENV_URL",
    "W_DEPTH",
    "W_FREQ",
    "W_FRESH",
    "W_TIER",
    "BraveProvider",
    "ExaProvider",
    "ParallelProvider",
    "QueryResult",
    "RawHit",
    "SearchProvider",
    "SearchResult",
    "SearxngProvider",
    "count_tokens",
    "enforce_token_budget",
    "normalize_query",
    "provider_configured",
    "resolve_provider",
    "score_hit",
    "search",
    "select_diverse",
    "token_jaccard",
    "truncate_to_tokens",
]
