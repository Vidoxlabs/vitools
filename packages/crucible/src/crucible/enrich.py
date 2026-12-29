"""Scholarly snowballing + yt-md note ingestion (M2).

Scholar providers
-----------------
:class:`ScholarProvider` is the typing.Protocol seam with four operations:
``resolve`` (seed -> provider-native work id), ``referenced_works``
(backward references), ``citing_works`` (forward citations), and
``coupled_works`` (bibliographic coupling — works sharing references with
the seed, which surfaces zero-citation preprints). Two REST
implementations over INJECTABLE httpx transports:

- ``openalex`` (https://api.openalex.org): resolve via
  ``GET /works/<ref>?select=id`` (``ref`` = ``W<id>`` or ``doi:<doi>``);
  backward ``GET /works?filter=cited_by:<wid>``, forward
  ``filter=cites:<wid>``, coupling ``filter=cites:<ref1>|<ref2>|...`` over
  the seed's first :data:`OPENALEX_COUPLING_REFS` references (seed
  excluded); ``per-page`` + ``select`` params; ``api_key`` param ONLY when
  ``OPENALEX_API_KEY`` is present.
- ``semantic_scholar`` (https://api.semanticscholar.org/graph/v1): resolve
  via ``GET /paper/<ref>?fields=...`` (``ref`` = 40-hex paperId, ``DOI:``/
  ``CorpusId:``/``ARXIV:`` prefixed id, or a bare DOI mapped to
  ``DOI:<doi>``); backward ``GET /paper/<pid>/references``, forward
  ``GET /paper/<pid>/citations`` (``data[].citedPaper`` /
  ``data[].citingPaper``, nulls skipped); coupling = a bounded per-reference
  citations loop (:data:`S2_COUPLING_REFS` refs, seed excluded, deduped);
  ``x-api-key`` header ONLY when ``SEMANTIC_SCHOLAR_API_KEY`` is present.

Both APIs work keyless; keys are sent when present, presence-checked,
never logged or echoed. Unlike the search providers (key-gated), scholar
providers are always constructible — ``auto`` resolves to ``openalex``
(documented order :data:`SCHOLAR_PROVIDER_ORDER`); an unresolvable seed
(HTTP 404 on resolve) raises ``CRUCIBLE_INPUT_INVALID``, other upstream
failures ``CRUCIBLE_PROVIDER_ERROR``. Work parsing is deterministic:
``publication_year``/``year`` Y maps to ``published_at`` ``Y-01-01``; DOI
URLs are stripped to the bare DOI; ``pdf_url`` comes from
``primary_location``/``best_oa_location`` (OpenAlex) or ``openAccessPdf``
(S2).

Snowball loop (``snowball``)
----------------------------
Breadth rounds from the seed: each round expands the frontier via all
three relations, dedups candidates against already-registered sources (any
shared identifier — doi, url, pdf url — counts as a duplicate) and within
the round, applies the deterministic relevance rule (non-empty title AND a
locatable url), registers new sources in ONE write transaction per round
(modality ``pdf`` when a pdf url exists else ``web``), and stops when a
round yields zero new includes (``converged``) or at ``max_rounds``
(default :data:`DEFAULT_MAX_ROUNDS` = 3). The seed itself is never
auto-registered and is excluded from candidates. A provider failure
mid-snowball raises ``CRUCIBLE_PROVIDER_ERROR``; earlier rounds'
registrations persist (per-round transactions).

yt-md ingestion (``ingest_yt_note``)
------------------------------------
Parses REAL yt-md note Markdown (the format emitted by
``packages/yt-md/src/yt_md/formatter.py``: YAML frontmatter between ``---``
lines + body; NOT imported, format-reference only). Required frontmatter
fields: ``video_id``, ``source_url``, ``title``, ``sha256`` (64 lowercase
hex). The body hash is RECOMPUTED (sha256 over everything after the
closing ``---``, text-mode read so CRLF checkouts still match yt-md's
LF-canonical hash) and must match — a mismatch is a clean
``CRUCIBLE_NOTE_INVALID`` naming the file, never a traceback. The note
registers as a ``sources`` row with ``modality = "youtube"``, the
session-relative ``local_path``, and the verified body sha256. An optional
``<note-stem>.timeline.json`` beside the note is parsed when present
(minimal deterministic schema: ``{"schema_version": "1.0", "video_id":
<must match the note>, "chapters": [{"title": str, "start_seconds":
number}]}``); chapter locators use :func:`youtube_locator`.

Claim locators for youtube sources use ``<watch-url>?t=<seconds>`` —
:func:`youtube_locator` appends ``&t=`` when the watch URL already carries
a query string (``?v=...``) so the locator stays a valid URL, strips
fragments, rounds seconds half-up, and clamps at 0.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import httpx
import yaml

from crucible.corpus import SqliteCorpusIndexer
from crucible.db import utcnow_iso, write_file_atomic
from crucible.errors import CrucibleError
from crucible.fetch import CorpusIndexer
from crucible.paths import (
    BLOCKED_FOLDER_NAMES,
    fold_folder_name,
    resolve_within_root,
    session_dir,
    validate_relative_path,
    validate_session_id,
)
from crucible.security import clean_field, clean_heading, sha256_hex, wrap_untrusted
from crucible.sources import (
    SourceInput,
    domain_tier,
    fold_host,
    load_source_keys,
    register_sources,
    require_session,
    source_id_for,
)

#: Default bound on snowball rounds.
DEFAULT_MAX_ROUNDS = 3

#: Hard cap on max_rounds (fail-closed input validation).
MAX_MAX_ROUNDS = 10

#: Default per-relation result limit.
DEFAULT_RELATION_LIMIT = 10

#: Cap on relation_limit (fail-closed input validation).
MAX_RELATION_LIMIT = 50

#: Coupling breadth bounds per provider.
OPENALEX_COUPLING_REFS = 10
S2_COUPLING_REFS = 5

#: Scholar auto-selection order (both work keyless; openalex first).
SCHOLAR_PROVIDER_ORDER: tuple[str, ...] = ("openalex", "semantic_scholar")

#: Provider base URLs.
OPENALEX_BASE = "https://api.openalex.org"
SEMANTIC_SCHOLAR_BASE = "https://api.semanticscholar.org/graph/v1"

#: Env vars holding the optional scholar credentials.
OPENALEX_ENV_KEY = "OPENALEX_API_KEY"
SEMANTIC_SCHOLAR_ENV_KEY = "SEMANTIC_SCHOLAR_API_KEY"

#: OpenAlex select fields for relation queries.
OPENALEX_SELECT = "id,doi,title,publication_year,cited_by_count,primary_location,best_oa_location"

#: Semantic Scholar fields for paper queries.
S2_FIELDS = "externalIds,title,year,citationCount,url,openAccessPdf"

#: Timeline sidecar suffix and schema version.
TIMELINE_SUFFIX = ".timeline.json"
TIMELINE_SCHEMA_VERSION = "1.0"

#: Default HTTP timeout for scholar clients (seconds).
DEFAULT_TIMEOUT_SECONDS = 30.0

_DOI_PREFIXES = ("https://doi.org/", "http://doi.org/", "doi:")
_OPENALEX_ID_RE = re.compile(r"^W\d+$")
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_S2_PAPER_ID_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ScholarWork:
    """One scholarly work normalized across providers."""

    work_id: str
    doi: str = ""
    title: str = ""
    url: str = ""
    pdf_url: str = ""
    published_at: str | None = None
    citation_count: int = 0


class ScholarProvider(Protocol):
    """The scholar seam: resolve + three snowball relations."""

    name: str

    def resolve(self, seed: str) -> str:
        """Map a seed (DOI / provider id) to the provider-native work id."""
        ...

    def referenced_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        """Backward references (works this work cites)."""
        ...

    def citing_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        """Forward citations (works citing this work)."""
        ...

    def coupled_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        """Bibliographic coupling (works sharing references with the seed)."""
        ...


def _year_to_published(year: Any) -> str | None:
    """Map a publication year to ``Y-01-01`` (deterministic; else None)."""
    if isinstance(year, bool) or not isinstance(year, int):
        return None
    if not 1000 <= year <= 9999:
        return None
    return f"{year:04d}-01-01"


def _int_or_zero(value: Any) -> int:
    """Coerce a JSON count to int deterministically."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def _text(value: Any) -> str:
    """Coerce a JSON value to text (non-strings -> '')."""
    return value if isinstance(value, str) else ""


def _strip_doi_prefix(value: str) -> str:
    """Strip a doi.org/doi: prefix from a DOI URL, returning the bare DOI."""
    lowered = value.lower()
    for prefix in _DOI_PREFIXES:
        if lowered.startswith(prefix):
            return value[len(prefix) :]
    return value


class OpenAlexProvider:
    """OpenAlex REST implementation (keyless-ok; api_key param when set)."""

    name = "openalex"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def _params(self, extra: dict[str, Any]) -> dict[str, Any]:
        params: dict[str, Any] = dict(extra)
        if self._api_key:
            params["api_key"] = self._api_key
        return params

    def _get(self, path: str, params: dict[str, Any], *, seed: str | None = None) -> Any:
        """GET + status/JSON handling; 404 on resolve -> input_invalid."""
        try:
            response = self._client.get(f"{OPENALEX_BASE}{path}", params=params)
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"openalex request failed ({type(exc).__name__})"
            ) from exc
        if response.status_code == 404 and seed is not None:
            raise CrucibleError.input_invalid(f"seed {seed!r} does not resolve to an OpenAlex work")
        if not 200 <= response.status_code < 300:
            raise CrucibleError.provider_error(f"openalex returned HTTP {response.status_code}")
        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise CrucibleError.provider_error("openalex returned malformed JSON") from exc
        if not isinstance(payload, dict):
            raise CrucibleError.provider_error("openalex returned a non-object payload")
        return payload

    def _seed_ref(self, seed: str) -> str:
        """Normalize a seed to an OpenAlex path ref (W-id or doi:<doi>)."""
        text = seed.strip()
        if not text:
            raise CrucibleError.input_invalid("seed must not be empty")
        for prefix in ("https://openalex.org/", "http://openalex.org/"):
            if text.startswith(prefix):
                text = text[len(prefix) :]
                break
        if _OPENALEX_ID_RE.match(text):
            return text
        lowered = text.lower()
        for prefix in _DOI_PREFIXES:
            if lowered.startswith(prefix):
                text = text[len(prefix) :]
                break
        if _DOI_RE.match(text):
            return f"doi:{text}"
        raise CrucibleError.input_invalid(
            f"seed {seed!r} is not a DOI, doi: form, or OpenAlex W-id"
        )

    def resolve(self, seed: str) -> str:
        ref = self._seed_ref(seed)
        payload = self._get(f"/works/{ref}", self._params({"select": "id"}), seed=seed)
        raw_id = _text(payload.get("id"))
        if not raw_id:
            raise CrucibleError.provider_error("openalex resolve payload missing id")
        return raw_id.rsplit("/", 1)[-1]

    def _parse_work(self, item: Any) -> ScholarWork | None:
        if not isinstance(item, dict):
            return None
        raw_id = _text(item.get("id"))
        if not raw_id:
            return None
        doi = _strip_doi_prefix(_text(item.get("doi")))
        primary = item.get("primary_location")
        best_oa = item.get("best_oa_location")
        pdf_url = ""
        for location in (primary, best_oa):
            if isinstance(location, dict):
                candidate = _text(location.get("pdf_url"))
                if candidate:
                    pdf_url = candidate
                    break
        url = f"https://doi.org/{doi}" if doi else raw_id
        return ScholarWork(
            work_id=raw_id.rsplit("/", 1)[-1],
            doi=doi,
            title=_text(item.get("title")) or _text(item.get("display_name")),
            url=url,
            pdf_url=pdf_url,
            published_at=_year_to_published(item.get("publication_year")),
            citation_count=_int_or_zero(item.get("cited_by_count")),
        )

    def _works(self, filter_value: str, limit: int) -> list[ScholarWork]:
        payload = self._get(
            "/works",
            self._params({"filter": filter_value, "per-page": limit, "select": OPENALEX_SELECT}),
        )
        results = payload.get("results")
        if not isinstance(results, list):
            raise CrucibleError.provider_error("openalex payload missing results list")
        works: list[ScholarWork] = []
        for item in results:
            work = self._parse_work(item)
            if work is not None:
                works.append(work)
        return works

    def referenced_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        return self._works(f"cited_by:{work_id}", limit)

    def citing_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        return self._works(f"cites:{work_id}", limit)

    def coupled_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        payload = self._get(f"/works/{work_id}", self._params({"select": "referenced_works"}))
        raw_refs = payload.get("referenced_works")
        if not isinstance(raw_refs, list):
            raise CrucibleError.provider_error("openalex payload missing referenced_works")
        ref_ids = [
            _text(ref).rsplit("/", 1)[-1] for ref in raw_refs[:OPENALEX_COUPLING_REFS] if _text(ref)
        ]
        if not ref_ids:
            return []
        works = self._works(f"cites:{'|'.join(ref_ids)}", limit)
        return [work for work in works if work.work_id != work_id]


class SemanticScholarProvider:
    """Semantic Scholar Graph v1 REST (keyless-ok; x-api-key when set)."""

    name = "semantic_scholar"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._api_key} if self._api_key else {}

    def _get(self, path: str, params: dict[str, Any], *, seed: str | None = None) -> Any:
        try:
            response = self._client.get(
                f"{SEMANTIC_SCHOLAR_BASE}{path}", params=params, headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise CrucibleError.provider_error(
                f"semantic_scholar request failed ({type(exc).__name__})"
            ) from exc
        if response.status_code == 404 and seed is not None:
            raise CrucibleError.input_invalid(
                f"seed {seed!r} does not resolve to a Semantic Scholar paper"
            )
        if not 200 <= response.status_code < 300:
            raise CrucibleError.provider_error(
                f"semantic_scholar returned HTTP {response.status_code}"
            )
        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise CrucibleError.provider_error("semantic_scholar returned malformed JSON") from exc
        if not isinstance(payload, dict):
            raise CrucibleError.provider_error("semantic_scholar returned a non-object payload")
        return payload

    def _seed_ref(self, seed: str) -> str:
        """Normalize a seed to an S2 path ref (paperId / DOI:... / bare DOI)."""
        text = seed.strip()
        if not text:
            raise CrucibleError.input_invalid("seed must not be empty")
        if _S2_PAPER_ID_RE.match(text):
            return text
        upper = text.upper()
        if upper.startswith(("DOI:", "CORPUSID:", "ARXIV:")):
            return text
        if _DOI_RE.match(text):
            return f"DOI:{text}"
        raise CrucibleError.input_invalid(
            f"seed {seed!r} is not a paperId, DOI, CorpusId, or ARXIV id"
        )

    def resolve(self, seed: str) -> str:
        ref = self._seed_ref(seed)
        payload = self._get(f"/paper/{ref}", {"fields": S2_FIELDS}, seed=seed)
        paper_id = _text(payload.get("paperId"))
        if not paper_id:
            raise CrucibleError.provider_error("semantic_scholar resolve payload missing paperId")
        return paper_id

    def _parse_paper(self, item: Any) -> ScholarWork | None:
        if not isinstance(item, dict):
            return None
        paper_id = _text(item.get("paperId"))
        if not paper_id:
            return None
        external = item.get("externalIds")
        doi = _text(external.get("DOI")) if isinstance(external, dict) else ""
        open_access = item.get("openAccessPdf")
        pdf_url = _text(open_access.get("url")) if isinstance(open_access, dict) else ""
        url = _text(item.get("url")) or f"https://www.semanticscholar.org/paper/{paper_id}"
        return ScholarWork(
            work_id=paper_id,
            doi=doi,
            title=_text(item.get("title")),
            url=url,
            pdf_url=pdf_url,
            published_at=_year_to_published(item.get("year")),
            citation_count=_int_or_zero(item.get("citationCount")),
        )

    def _relation(self, work_id: str, relation: str, key: str, limit: int) -> list[ScholarWork]:
        payload = self._get(f"/paper/{work_id}/{relation}", {"fields": S2_FIELDS, "limit": limit})
        data = payload.get("data")
        if not isinstance(data, list):
            raise CrucibleError.provider_error(
                f"semantic_scholar {relation} payload missing data list"
            )
        works: list[ScholarWork] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            work = self._parse_paper(entry.get(key))
            if work is not None:
                works.append(work)
        return works

    def referenced_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        return self._relation(work_id, "references", "citedPaper", limit)

    def citing_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        return self._relation(work_id, "citations", "citingPaper", limit)

    def coupled_works(self, work_id: str, limit: int) -> list[ScholarWork]:
        refs = self.referenced_works(work_id, S2_COUPLING_REFS)
        coupled: list[ScholarWork] = []
        seen_ids: set[str] = set()
        for ref in refs[:S2_COUPLING_REFS]:
            for work in self._relation(ref.work_id, "citations", "citingPaper", limit):
                if work.work_id == work_id or work.work_id in seen_ids:
                    continue
                seen_ids.add(work.work_id)
                coupled.append(work)
                if len(coupled) >= limit:
                    return coupled
        return coupled


def resolve_scholar_provider(
    name: str,
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> ScholarProvider:
    """Resolve a scholar provider; ``auto`` = first of SCHOLAR_PROVIDER_ORDER.

    Both providers work keyless (keys are sent when present), so unlike
    search providers an absent key never blocks construction.
    """
    if name != "auto" and name not in SCHOLAR_PROVIDER_ORDER:
        raise CrucibleError.input_invalid(
            f"unknown scholar provider {name!r}; expected one of {SCHOLAR_PROVIDER_ORDER} or 'auto'"
        )
    chosen = SCHOLAR_PROVIDER_ORDER[0] if name == "auto" else name
    if chosen == "openalex":
        key = env.get(OPENALEX_ENV_KEY, "").strip() or None
        return OpenAlexProvider(key, transport=transport, timeout=timeout)
    key = env.get(SEMANTIC_SCHOLAR_ENV_KEY, "").strip() or None
    return SemanticScholarProvider(key, transport=transport, timeout=timeout)


@dataclass(frozen=True)
class RoundResult:
    """One snowball round's outcome."""

    round: int
    candidates: int
    new_source_ids: list[str]


@dataclass(frozen=True)
class SnowballResult:
    """The snowball return: provider, seed, per-round detail, source ids."""

    provider: str
    seed: str
    rounds: list[RoundResult]
    source_ids: list[str]
    converged: bool


def _work_identifiers(work: ScholarWork, provider_name: str) -> set[str]:
    """All identity strings of a work used for dedup matching."""
    identifiers = {work.doi, work.url, work.pdf_url, f"{provider_name}:{work.work_id}"}
    return {value for value in identifiers if value}


def _work_source_input(work: ScholarWork, provider_name: str) -> SourceInput | None:
    """Map a work to a SourceInput; None when it fails the relevance rule.

    Relevance (deterministic): non-empty title AND a locatable url. The
    registered url is the pdf url when present (modality ``pdf``) else the
    work url (modality ``web``); the identity key is the doi when present,
    else the url, else ``<provider>:<work_id>``.
    """
    if not work.title.strip():
        return None
    if work.pdf_url:
        url, modality = work.pdf_url, "pdf"
    else:
        url, modality = work.url, "web"
    if not url:
        return None
    key = work.doi or url
    return SourceInput(
        key=key,
        url=url,
        doi=work.doi,
        modality=modality,
        domain_authority_tier=domain_tier(fold_host(url)),
        citation_count=work.citation_count,
        published_at=work.published_at,
    )


def snowball(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    seed: str,
    *,
    provider: str = "auto",
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    relation_limit: int = DEFAULT_RELATION_LIMIT,
    transport: httpx.BaseTransport | None = None,
    env: Mapping[str, str] | None = None,
    now: Callable[[], str] = utcnow_iso,
) -> SnowballResult:
    """Run the bounded snowball loop from a seed; register new sources.

    ``conn`` must come from :func:`crucible.db.connect_existing_session`
    (caller owns it) and the session row must already exist. Raises
    ``CRUCIBLE_INPUT_INVALID`` (bad seed/bounds/unknown provider/unresolvable
    seed), ``CRUCIBLE_PROVIDER_ERROR`` (upstream
    failure; earlier rounds stay registered), ``CRUCIBLE_SESSION_INVALID``.
    """
    validate_session_id(session_id)
    if not seed.strip():
        raise CrucibleError.input_invalid("seed must not be empty")
    if not 1 <= max_rounds <= MAX_MAX_ROUNDS:
        raise CrucibleError.input_invalid(f"max_rounds must be within 1..{MAX_MAX_ROUNDS}")
    if not 1 <= relation_limit <= MAX_RELATION_LIMIT:
        raise CrucibleError.input_invalid(f"relation_limit must be within 1..{MAX_RELATION_LIMIT}")
    environment = dict(env) if env is not None else dict(os.environ)
    resolved = resolve_scholar_provider(provider, environment, transport=transport)
    seed_id = resolved.resolve(seed)
    require_session(conn, session_id)

    seen = load_source_keys(conn, session_id)
    frontier = [seed_id]
    rounds: list[RoundResult] = []
    all_ids: list[str] = []
    converged = False
    for round_index in range(1, max_rounds + 1):
        candidates: list[ScholarWork] = []
        for work_id in frontier:
            candidates.extend(resolved.referenced_works(work_id, relation_limit))
            candidates.extend(resolved.citing_works(work_id, relation_limit))
            candidates.extend(resolved.coupled_works(work_id, relation_limit))
        new_works: list[ScholarWork] = []
        round_keys: set[str] = set()
        for work in candidates:
            if work.work_id == seed_id:
                continue  # the seed is never re-registered
            identifiers = _work_identifiers(work, resolved.name)
            if identifiers & seen or identifiers & round_keys:
                continue
            source_input = _work_source_input(work, resolved.name)
            if source_input is None:
                continue  # fails the deterministic relevance rule
            round_keys.update(identifiers)
            new_works.append(work)
        if not new_works:
            converged = True
            rounds.append(
                RoundResult(round=round_index, candidates=len(candidates), new_source_ids=[])
            )
            break
        inputs = [
            source_input
            for work in new_works
            if (source_input := _work_source_input(work, resolved.name)) is not None
        ]
        ids = register_sources(conn, root, session_id, inputs)  # one transaction per round
        for work in new_works:
            seen.update(_work_identifiers(work, resolved.name))
        all_ids.extend(ids)
        rounds.append(
            RoundResult(round=round_index, candidates=len(candidates), new_source_ids=ids)
        )
        frontier = [work.work_id for work in new_works]
    return SnowballResult(
        provider=resolved.name,
        seed=seed,
        rounds=rounds,
        source_ids=all_ids,
        converged=converged,
    )


def youtube_locator(url: str, seconds: float) -> str:
    """The youtube claim locator: ``<watch-url>?t=<seconds>``.

    Uses ``&t=`` when the watch URL already carries a query string
    (``?v=...``) so the locator stays a valid URL; strips fragments;
    rounds seconds half-up; clamps at 0.
    """
    base = clean_field(url).split("#", 1)[0]
    secs = max(0, int(seconds + 0.5))
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}t={secs}"


@dataclass(frozen=True)
class YtChapter:
    """One timeline chapter with its second-accurate locator."""

    title: str
    start_seconds: float
    locator: str


@dataclass(frozen=True)
class YtIngestResult:
    """The yt-md ingest return (disk pointers + ids only)."""

    source_id: str
    note_path: str
    video_id: str
    title: str
    sha256: str
    chapters: list[YtChapter]


def _split_frontmatter(text: str, display: str) -> tuple[dict[str, Any], str]:
    """Split a yt-md note into (frontmatter mapping, body); note_invalid on error."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise CrucibleError.note_invalid(f"{display}: does not open with a frontmatter '---' line")
    close = -1
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            close = index
            break
    if close < 0:
        raise CrucibleError.note_invalid(f"{display}: frontmatter is not closed by a '---' line")
    try:
        data: Any = yaml.safe_load("".join(lines[1:close]))
    except yaml.YAMLError as exc:
        raise CrucibleError.note_invalid(f"{display}: frontmatter YAML does not parse") from exc
    if not isinstance(data, dict):
        raise CrucibleError.note_invalid(f"{display}: frontmatter is not a mapping")
    return data, "".join(lines[close + 1 :])


def _require_str(frontmatter: Mapping[str, Any], field: str, display: str) -> str:
    """Require a non-empty string frontmatter field; note_invalid otherwise."""
    value = frontmatter.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CrucibleError.note_invalid(
            f"{display}: frontmatter field {field!r} must be a non-empty string"
        )
    return value


def _load_timeline(
    layout: Path,
    note_path: str,
    video_id: str,
    source_url: str,
) -> list[YtChapter]:
    """Parse the optional <note-stem>.timeline.json sidecar; [] when absent."""
    note_rel = PurePosixPath(note_path)
    timeline_rel = str(note_rel.parent / f"{note_rel.stem}{TIMELINE_SUFFIX}")
    timeline_file = resolve_within_root(layout, timeline_rel)
    if not timeline_file.is_file():
        return []
    try:
        data: Any = json.loads(timeline_file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise CrucibleError.note_invalid(f"{timeline_rel}: timeline JSON does not parse") from exc
    if not isinstance(data, dict):
        raise CrucibleError.note_invalid(f"{timeline_rel}: timeline is not an object")
    if data.get("schema_version") != TIMELINE_SCHEMA_VERSION:
        raise CrucibleError.note_invalid(
            f"{timeline_rel}: unsupported schema_version (expected {TIMELINE_SCHEMA_VERSION!r})"
        )
    timeline_video = data.get("video_id")
    if timeline_video is not None and timeline_video != video_id:
        raise CrucibleError.note_invalid(
            f"{timeline_rel}: video_id {timeline_video!r} does not match the note's {video_id!r}"
        )
    raw_chapters = data.get("chapters")
    if not isinstance(raw_chapters, list):
        raise CrucibleError.note_invalid(f"{timeline_rel}: chapters must be a list")
    chapters: list[YtChapter] = []
    for entry in raw_chapters:
        if not isinstance(entry, dict):
            raise CrucibleError.note_invalid(f"{timeline_rel}: chapter entries must be objects")
        title = entry.get("title")
        start = entry.get("start_seconds")
        if (
            not isinstance(title, str)
            or isinstance(start, bool)
            or not isinstance(start, (int, float))
        ):
            raise CrucibleError.note_invalid(
                f"{timeline_rel}: each chapter needs a string title and numeric start_seconds"
            )
        start_seconds = float(start)
        chapters.append(
            YtChapter(
                title=clean_heading(title),
                start_seconds=start_seconds,
                locator=youtube_locator(source_url, start_seconds),
            )
        )
    return chapters


def ingest_yt_note(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    note_path: str,
    *,
    now: Callable[[], str] = utcnow_iso,
) -> YtIngestResult:
    """Ingest one yt-md note as a youtube source; return disk pointers.

    ``note_path`` is a session-relative POSIX path inside the session
    directory (fail-closed containment). Malformed notes/timelines raise
    ``CRUCIBLE_NOTE_INVALID`` naming the file (session-relative, never an
    absolute path); unsafe paths raise ``CRUCIBLE_PATH_UNSAFE``.
    """
    validate_session_id(session_id)
    validate_relative_path(note_path)
    layout = session_dir(root, session_id)
    note_file = resolve_within_root(layout, note_path)
    display = note_path
    if not note_file.is_file():
        raise CrucibleError.note_invalid(f"{display}: file not found")
    try:
        text = note_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CrucibleError.note_invalid(f"{display}: unreadable as UTF-8 text") from exc
    frontmatter, body = _split_frontmatter(text, display)
    video_id = _require_str(frontmatter, "video_id", display)
    source_url = clean_field(_require_str(frontmatter, "source_url", display))
    title = _require_str(frontmatter, "title", display)
    digest = _require_str(frontmatter, "sha256", display)
    if not _SHA256_RE.match(digest):
        raise CrucibleError.note_invalid(
            f"{display}: frontmatter sha256 must be 64 lowercase hex characters"
        )
    if sha256_hex(body) != digest:
        raise CrucibleError.note_invalid(
            f"{display}: body sha256 mismatch (note tampered with or corrupt)"
        )
    upload_date = frontmatter.get("upload_date")
    published_at = upload_date if isinstance(upload_date, str) and upload_date else None
    chapters = _load_timeline(layout, note_path, video_id, source_url)
    require_session(conn, session_id)
    register_sources(
        conn,
        root,
        session_id,
        [
            SourceInput(
                key=source_url,
                url=source_url,
                modality="youtube",
                domain_authority_tier=domain_tier(fold_host(source_url)),
                published_at=published_at,
                local_path=note_path,
                sha256=digest,
            )
        ],
    )
    return YtIngestResult(
        source_id=source_id_for(session_id, source_url),
        note_path=note_path,
        video_id=video_id,
        title=clean_heading(title),
        sha256=digest,
        chapters=chapters,
    )


# ---------------------------------------------------------------------------
# Repo file ingestion (R4-M3): local repo/docs enrichment with modality="repo"
# ---------------------------------------------------------------------------

#: Maximum size of a single repo file accepted for ingestion (1 MiB).
MAX_REPO_FILE_BYTES = 1_048_576

#: Blocked folder names for repo ingestion: the standard set PLUS the
#: tool-state directories (.crucible, .visceral) that paths.py deliberately
#: omits from its write-target blocklist but that must never be read as
#: evidence sources.
REPO_BLOCKED_FOLDER_NAMES: frozenset[str] = BLOCKED_FOLDER_NAMES | frozenset(
    {".crucible", ".visceral"}
)

_REPO_BLOCKED_FOLDED: frozenset[str] = frozenset(
    fold_folder_name(name) for name in REPO_BLOCKED_FOLDER_NAMES
)


@dataclass(frozen=True)
class RepoIngestResult:
    """The repo-file ingest return (disk pointers + ids only)."""

    source_id: str
    repo_path: str
    stored_path: str
    sha256: str
    line_count: int
    indexed_chunks: int
    sample_locator: str


def _check_repo_segment_not_blocked(segment: str, context: str) -> None:
    """Raise CRUCIBLE_PATH_UNSAFE when a segment folds to a repo-blocked name."""
    if fold_folder_name(segment) in _REPO_BLOCKED_FOLDED:
        raise CrucibleError.path_unsafe(
            f"{context} targets the blocked folder {segment!r} (VCS, agent "
            "configuration, and tool-state directories are never valid "
            "evidence sources)"
        )


def _resolve_repo_file(root: Path, repo_path: str) -> Path:
    """Validate and resolve a repo-relative file path fail-closed.

    Extends :func:`crucible.paths.resolve_within_root` with the repo-specific
    blocked-folder set (which adds ``.crucible`` and ``.visceral`` to the
    standard list). Both the input segments and the RESOLVED (symlink-
    collapsed) root-relative segments are checked, so a symlink into a
    blocked folder is refused just like a direct reference.
    """
    validate_relative_path(repo_path)
    for segment in repo_path.split("/"):
        _check_repo_segment_not_blocked(segment, f"repo path {repo_path!r}")
    resolved = resolve_within_root(root, repo_path)
    resolved_root = root.expanduser().resolve()
    inner = resolved.relative_to(resolved_root)
    for part in inner.parts:
        _check_repo_segment_not_blocked(part, f"repo path {repo_path!r}")
    return resolved


def _render_line_anchored(text: str) -> str:
    """Render text with ``#L<n>: `` line anchors (1-based) for repo locators."""
    return "\n".join(f"#L{index + 1}: {line}" for index, line in enumerate(text.splitlines()))


def ingest_repo_file(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    repo_path: str,
    *,
    indexer: CorpusIndexer | None = None,
) -> RepoIngestResult:
    """Ingest one repo file as a ``repo``-modality source; return disk pointers.

    ``repo_path`` is a repo-root-relative POSIX path (fail-closed containment:
    no ``..``, no absolute paths, no symlink escapes, no blocked folders
    including ``.crucible``/``.visceral``). Binary/non-UTF-8 files and files
    over :data:`MAX_REPO_FILE_BYTES` raise ``CRUCIBLE_INPUT_INVALID``; unsafe
    paths raise ``CRUCIBLE_PATH_UNSAFE``.

    The file's text is rendered line-anchored (``#L1: ...``, ``#L2: ...``),
    wrapped in untrusted-content markers, and written atomically to
    ``corpus/repo-<source_id>.md`` inside the session directory. The source
    registers with ``modality="repo"``, ``key=url="repo:<path>"``, tier ``A``,
    and the raw content sha256. The default indexer
    (:class:`crucible.corpus.SqliteCorpusIndexer`) chunks the line-anchored
    text into the FTS5 corpus; pass ``indexer`` to override the seam.
    """
    validate_session_id(session_id)
    require_session(conn, session_id)
    resolved = _resolve_repo_file(root, repo_path)
    if not resolved.is_file():
        raise CrucibleError.input_invalid(f"{repo_path}: not a regular file")
    size = resolved.stat().st_size
    if size > MAX_REPO_FILE_BYTES:
        raise CrucibleError.input_invalid(
            f"{repo_path}: file is {size} bytes, over the {MAX_REPO_FILE_BYTES}-byte limit"
        )
    try:
        raw = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CrucibleError.input_invalid(f"{repo_path}: unreadable as UTF-8 text") from exc
    digest = sha256_hex(raw)
    key = f"repo:{repo_path}"
    source_id = source_id_for(session_id, key)
    anchored = _render_line_anchored(raw)
    body = wrap_untrusted(anchored)
    corpus_dir = session_dir(root, session_id) / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    filename = f"repo-{source_id}.md"
    write_file_atomic(corpus_dir / filename, body)
    stored_rel = f"corpus/{filename}"
    register_sources(
        conn,
        root,
        session_id,
        [
            SourceInput(
                key=key,
                url=key,
                modality="repo",
                domain_authority_tier="A",
                local_path=stored_rel,
                sha256=digest,
            )
        ],
        update_content=True,
    )
    active_indexer = indexer if indexer is not None else SqliteCorpusIndexer(conn, root)
    active_indexer.index_source(
        session_id=session_id,
        source_id=source_id,
        local_path=stored_rel,
        sha256=digest,
    )
    row = conn.execute(
        "SELECT COUNT(*) FROM corpus_chunks WHERE session_id = ? AND source_id = ?",
        (session_id, source_id),
    ).fetchone()
    indexed_chunks = int(row[0]) if row is not None else 0
    return RepoIngestResult(
        source_id=source_id,
        repo_path=repo_path,
        stored_path=stored_rel,
        sha256=digest,
        line_count=len(raw.splitlines()),
        indexed_chunks=indexed_chunks,
        sample_locator=f"{repo_path}#L1",
    )


# ---------------------------------------------------------------------------
# Directory ingestion (R4-M3 Step 5): injectable rg seam + pure-Python fallback
# ---------------------------------------------------------------------------

#: Maximum number of files ingested from one directory (fail-closed cap).
MAX_REPO_DIR_FILES = 25


class RgRunner(Protocol):
    """The injectable file-matching seam for directory ingestion.

    Implementations return repo-root-relative POSIX paths of UTF-8 text
    files under ``dir_rel_path`` matching the glob ``pattern`` (empty
    pattern matches all files). The pure-Python fallback
    (:class:`PurePythonRgRunner`) is always available; an rg-subprocess
    implementation can be injected for speed.
    """

    def match_files(self, root: Path, dir_rel_path: str, pattern: str) -> list[str]:
        """Return repo-root-relative paths of matching files under a directory."""
        ...


class PurePythonRgRunner:
    """Pure-Python (stdlib-only) file matcher: the always-available fallback.

    Walks the directory tree with :meth:`pathlib.Path.rglob`, skips blocked
    folders (NFKC+casefold matched), skips binary/non-UTF-8 and oversized
    files, and matches basenames against the glob pattern via
    :mod:`fnmatch`. Results are sorted for deterministic output.
    """

    def match_files(self, root: Path, dir_rel_path: str, pattern: str) -> list[str]:
        import fnmatch

        resolved_dir = _resolve_repo_file(root, dir_rel_path)
        if not resolved_dir.is_dir():
            return []
        resolved_root = root.expanduser().resolve()
        results: list[str] = []
        for path in sorted(resolved_dir.rglob("*")):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(resolved_root).as_posix()
            except ValueError:
                continue  # symlink escape: skip
            # Skip blocked folders in the relative path.
            if any(fold_folder_name(segment) in _REPO_BLOCKED_FOLDED for segment in rel.split("/")):
                continue
            # Match the basename against the glob pattern.
            if pattern and not fnmatch.fnmatch(path.name, pattern):
                continue
            # Skip oversized and non-UTF-8 files.
            try:
                if path.stat().st_size > MAX_REPO_FILE_BYTES:
                    continue
                path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            results.append(rel)
            if len(results) >= MAX_REPO_DIR_FILES:
                break
        return results


def find_repo_files(
    root: Path,
    dir_rel_path: str,
    pattern: str = "",
    *,
    rg_runner: RgRunner | None = None,
) -> list[str]:
    """Find matching UTF-8 text files under a repo directory (cap: 25).

    Uses the injected ``rg_runner`` seam when provided, otherwise the
    pure-Python fallback. Returns repo-root-relative POSIX paths sorted
    deterministically, capped at :data:`MAX_REPO_DIR_FILES`.
    """
    runner = rg_runner if rg_runner is not None else PurePythonRgRunner()
    return runner.match_files(root, dir_rel_path, pattern)


def ingest_repo_path(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    repo_path: str,
    *,
    pattern: str = "",
    indexer: CorpusIndexer | None = None,
    rg_runner: RgRunner | None = None,
) -> list[RepoIngestResult]:
    """Ingest a repo file OR directory; return a list of results.

    When ``repo_path`` resolves to a regular file, a single-element list
    with that file's :class:`RepoIngestResult` is returned. When it
    resolves to a directory, matching UTF-8 text files are found via
    :func:`find_repo_files` (using the ``pattern`` glob and the injected
    ``rg_runner`` seam) and each is ingested via :func:`ingest_repo_file`.
    Anything else raises ``CRUCIBLE_INPUT_INVALID``.
    """
    validate_session_id(session_id)
    require_session(conn, session_id)
    resolved = _resolve_repo_file(root, repo_path)
    if resolved.is_file():
        return [ingest_repo_file(conn, root, session_id, repo_path, indexer=indexer)]
    if resolved.is_dir():
        matched = find_repo_files(root, repo_path, pattern, rg_runner=rg_runner)
        return [ingest_repo_file(conn, root, session_id, rel, indexer=indexer) for rel in matched]
    raise CrucibleError.input_invalid(f"{repo_path}: not a regular file or directory")


__all__ = [
    "DEFAULT_MAX_ROUNDS",
    "DEFAULT_RELATION_LIMIT",
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_MAX_ROUNDS",
    "MAX_RELATION_LIMIT",
    "MAX_REPO_DIR_FILES",
    "MAX_REPO_FILE_BYTES",
    "OPENALEX_BASE",
    "OPENALEX_COUPLING_REFS",
    "OPENALEX_ENV_KEY",
    "OPENALEX_SELECT",
    "REPO_BLOCKED_FOLDER_NAMES",
    "S2_COUPLING_REFS",
    "S2_FIELDS",
    "SCHOLAR_PROVIDER_ORDER",
    "SEMANTIC_SCHOLAR_BASE",
    "SEMANTIC_SCHOLAR_ENV_KEY",
    "TIMELINE_SCHEMA_VERSION",
    "TIMELINE_SUFFIX",
    "OpenAlexProvider",
    "PurePythonRgRunner",
    "RepoIngestResult",
    "RgRunner",
    "RoundResult",
    "ScholarProvider",
    "ScholarWork",
    "SemanticScholarProvider",
    "SnowballResult",
    "YtChapter",
    "YtIngestResult",
    "find_repo_files",
    "ingest_repo_file",
    "ingest_repo_path",
    "ingest_yt_note",
    "resolve_scholar_provider",
    "snowball",
    "youtube_locator",
]
