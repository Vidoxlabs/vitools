"""Shared source registry and deterministic domain classification (M2).

Every M2 module (search, fetch, enrich) registers retrieved evidence through
this module so the ``sources`` table stays the single blackboard of record:

- :func:`source_id_for` derives a deterministic, session-scoped source id
  (``src-<16 hex>`` = sha256 of ``session_id\\n<canonical key>``) so
  re-registering the same URL/DOI/watch-URL in the same session converges on
  one row (the ``sources`` primary key is global, hence the session scope).
- :func:`require_session` verifies the ``sessions`` row already exists
  (fail-closed, M5b): session creation happens ONLY via explicit init
  (``crucible state init`` / ``crucible_session`` init / ``db.connect_session``),
  so every M2+ write requires an initialized session and raises
  ``CRUCIBLE_SESSION_INVALID`` naming the id when it does not exist.
- :func:`register_sources` inserts a batch in ONE ``BEGIN IMMEDIATE``
  transaction (all-or-nothing), ``INSERT OR IGNORE`` by default so existing
  rows (and their fetched content hashes) are never clobbered, or
  ``ON CONFLICT DO UPDATE`` of the content fields when ``update_content`` is
  set (the fetch waterfall refreshing a source).
- Before any content is fetched, ``sources.sha256`` holds the placeholder
  ``sha256_hex(canonical key)``; fetch overwrites it with the sha256 of the
  wrapped markdown file it writes.

Domain classification (deterministic, offline, owner-chosen builtin lists —
recorded in docs/decisions.md): :func:`fold_host` folds a URL to its host
(lowercase, ``www.`` and port stripped); :func:`domain_tier` maps a host to
the A/B/C/D authority tiers reused from :mod:`crucible.claims` (``.gov`` /
``.edu`` and the builtin scholarly set -> A, builtin news set -> B,
paywall hosts -> D, everything else -> C); :func:`path_depth` counts
non-empty URL path segments; :func:`is_paywall_or_login` detects paywall
hosts and login/auth path segments for scoring demotion.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from crucible.claims import TIER_WEIGHTS
from crucible.db import utcnow_iso, write_transaction
from crucible.errors import CrucibleError
from crucible.paths import validate_relative_path, validate_session_id
from crucible.security import clean_field, sha256_hex

#: Allowed ``sources.modality`` values (matches the M1 schema docstring).
MODALITIES: tuple[str, ...] = ("web", "pdf", "youtube", "repo")

#: Builtin paywall hosts (folded form). Owner-chosen, deterministic.
PAYWALL_HOSTS: frozenset[str] = frozenset(
    {
        "medium.com",
        "wsj.com",
        "ft.com",
        "nytimes.com",
        "economist.com",
        "washingtonpost.com",
        "bloomberg.com",
        "thetimes.co.uk",
        "theathletic.com",
        "newyorker.com",
        "foreignaffairs.com",
        "hbr.org",
    }
)

#: Builtin scholarly/institutional hosts (folded form) -> tier A.
SCHOLARLY_HOSTS: frozenset[str] = frozenset(
    {
        "arxiv.org",
        "biorxiv.org",
        "medrxiv.org",
        "doi.org",
        "nature.com",
        "science.org",
        "sciencedirect.com",
        "springer.com",
        "link.springer.com",
        "wiley.com",
        "onlinelibrary.wiley.com",
        "ieee.org",
        "ieeexplore.ieee.org",
        "acm.org",
        "dl.acm.org",
        "ncbi.nlm.nih.gov",
        "pubmed.ncbi.nlm.nih.gov",
        "nih.gov",
        "who.int",
        "semanticscholar.org",
        "openalex.org",
        "jstor.org",
        "tandfonline.com",
        "sagepub.com",
        "plos.org",
        "journals.plos.org",
        "ssrn.com",
        "core.ac.uk",
        "europepmc.org",
    }
)

#: Builtin reputable-news hosts (folded form) -> tier B.
NEWS_HOSTS: frozenset[str] = frozenset(
    {
        "reuters.com",
        "apnews.com",
        "bbc.com",
        "bbc.co.uk",
        "npr.org",
        "theguardian.com",
        "aljazeera.com",
    }
)

#: Login/auth path segments that demote a result in pre-crawl scoring.
LOGIN_PATH_MARKERS: tuple[str, ...] = ("login", "signin", "sign-in", "signup", "auth")


@dataclass(frozen=True)
class SourceInput:
    """One source to register; ``key`` is the canonical identity (url/doi/watch-url)."""

    key: str
    url: str = ""
    doi: str = ""
    modality: str = "web"
    domain_authority_tier: str = "C"
    citation_count: int = 0
    published_at: str | None = None
    local_path: str | None = None
    sha256: str = ""


def source_id_for(session_id: str, key: str) -> str:
    """Deterministic session-scoped source id: ``src-<sha256(session\\nkey)[:16]>``."""
    return f"src-{sha256_hex(session_id + chr(10) + key)[:16]}"


def fold_host(url: str) -> str:
    """Fold a URL to its comparison host: lowercase, ``www.`` and port stripped."""
    try:
        host = urlsplit(url).netloc or ""
    except ValueError:
        return ""
    host = host.strip().lower()
    if "@" in host:  # userinfo@host form
        host = host.rsplit("@", 1)[-1]
    if host.startswith("["):  # bracketed IPv6 literal: keep inside brackets
        end = host.find("]")
        host = host[1:end] if end > 0 else host
    elif ":" in host:  # strip port
        host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[len("www.") :]
    return host


def domain_tier(host: str) -> str:
    """Map a folded host to an authority tier (A/B/C/D); unknown -> C.

    Rules in order: paywall host -> D; ``.gov``/``.edu`` suffix or builtin
    scholarly host -> A; builtin news host -> B; otherwise -> C. The input
    is folded first, so callers may pass a raw host or URL host.
    """
    folded = fold_host(host if "://" in host else f"https://{host}") if host else ""
    if not folded:
        return "C"
    if folded in PAYWALL_HOSTS:
        return "D"
    if folded.endswith(".gov") or folded.endswith(".edu") or folded in SCHOLARLY_HOSTS:
        return "A"
    if folded in NEWS_HOSTS:
        return "B"
    return "C"


def path_depth(url: str) -> int:
    """Count non-empty URL path segments (root page -> 0)."""
    try:
        path = urlsplit(url).path
    except ValueError:
        return 0
    return sum(1 for segment in path.split("/") if segment)


def is_paywall_or_login(url: str) -> bool:
    """Whether a URL hits a paywall host or a login/auth path segment."""
    if fold_host(url) in PAYWALL_HOSTS:
        return True
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    segments = [segment for segment in path.split("/") if segment]
    return any(segment in LOGIN_PATH_MARKERS for segment in segments)


def require_session(conn: sqlite3.Connection, session_id: str) -> None:
    """Require the ``sessions`` row to already exist; raise when it does not.

    Fail-closed (M5b): session creation happens ONLY via explicit init, so
    module-level writes call this instead of auto-provisioning. Raises
    ``CRUCIBLE_SESSION_INVALID`` (exit 2) NAMING the session id when the row
    is missing; validates the session id fail-closed first.
    """
    validate_session_id(session_id)
    row = conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise CrucibleError.session_invalid(
            f"unknown session id {session_id!r}; run crucible state init first"
        )


def _validate_source(source: SourceInput) -> None:
    """Fail-closed validation of one source input (raises on the first problem)."""
    if not source.key:
        raise CrucibleError.input_invalid("source key must not be empty")
    if source.modality not in MODALITIES:
        raise CrucibleError.input_invalid(
            f"source modality {source.modality!r} must be one of {MODALITIES}"
        )
    tier = source.domain_authority_tier.strip().upper()
    if tier not in TIER_WEIGHTS:
        raise CrucibleError.input_invalid(
            f"source authority tier {source.domain_authority_tier!r} must be one of "
            f"{sorted(TIER_WEIGHTS)}"
        )
    if source.local_path is not None:
        validate_relative_path(source.local_path)


def insert_source_rows(
    conn: sqlite3.Connection, session_id: str, sources: list[SourceInput], *, update_content: bool
) -> list[str]:
    """Validate + insert source rows WITHOUT opening a transaction (caller owns it).

    Layered so :func:`register_sources` (own transaction) and
    :mod:`crucible.search` (one big transaction covering query rows + source
    rows) share the same insert logic. Validates every input first.
    """
    for source in sources:
        _validate_source(source)
    ids: list[str] = []
    now = utcnow_iso()
    for source in sources:
        source_id = source_id_for(session_id, source.key)
        digest = source.sha256 or sha256_hex(source.key)
        tier = source.domain_authority_tier.strip().upper()
        if update_content:
            conn.execute(
                "INSERT INTO sources (source_id, session_id, url, doi, modality, "
                "domain_authority_tier, citation_count, published_at, local_path, "
                "sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(source_id) DO UPDATE SET local_path = excluded.local_path, "
                "sha256 = excluded.sha256",
                (
                    source_id,
                    session_id,
                    clean_field(source.url),
                    clean_field(source.doi),
                    source.modality,
                    tier,
                    source.citation_count,
                    source.published_at,
                    source.local_path,
                    digest,
                    now,
                ),
            )
        else:
            conn.execute(
                "INSERT OR IGNORE INTO sources (source_id, session_id, url, doi, modality, "
                "domain_authority_tier, citation_count, published_at, local_path, "
                "sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    session_id,
                    clean_field(source.url),
                    clean_field(source.doi),
                    source.modality,
                    tier,
                    source.citation_count,
                    source.published_at,
                    source.local_path,
                    digest,
                    now,
                ),
            )
        ids.append(source_id)
    return ids


def register_sources(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    sources: list[SourceInput],
    *,
    update_content: bool = False,
) -> list[str]:
    """Register a batch of sources in ONE write transaction; return their ids.

    The session must ALREADY exist (M5b: :func:`require_session` fails closed
    with ``CRUCIBLE_SESSION_INVALID`` naming the id otherwise — creation is
    explicit-init-only). Default ``INSERT OR IGNORE``: re-registering an
    existing key is a no-op and never clobbers fetched content.
    ``update_content=True`` upserts ``local_path`` and ``sha256`` on conflict
    (the fetch waterfall refreshing a source). All inputs are validated BEFORE
    the transaction; any failure rolls the whole batch back.
    """
    validate_session_id(session_id)
    require_session(conn, session_id)
    with write_transaction(conn):
        return insert_source_rows(conn, session_id, sources, update_content=update_content)


def load_source_keys(conn: sqlite3.Connection, session_id: str) -> set[str]:
    """All registered identity keys (non-empty urls + dois) of a session (read-only).

    Used by the snowball loop for per-round dedup against already-registered
    sources.
    """
    rows = conn.execute(
        "SELECT url, doi FROM sources WHERE session_id = ?", (session_id,)
    ).fetchall()
    keys: set[str] = set()
    for row in rows:
        for value in (row[0], row[1]):
            if value:
                keys.add(str(value))
    return keys


def get_source(conn: sqlite3.Connection, session_id: str, source_id: str) -> sqlite3.Row | None:
    """One source row of a session (read-only); None when unknown."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM sources WHERE source_id = ? AND session_id = ?",
        (source_id, session_id),
    ).fetchone()
    return row


__all__ = [
    "LOGIN_PATH_MARKERS",
    "MODALITIES",
    "NEWS_HOSTS",
    "PAYWALL_HOSTS",
    "SCHOLARLY_HOSTS",
    "SourceInput",
    "domain_tier",
    "fold_host",
    "get_source",
    "insert_source_rows",
    "is_paywall_or_login",
    "load_source_keys",
    "path_depth",
    "register_sources",
    "require_session",
    "source_id_for",
]
