"""The ``crucible-mcp`` stdio MCP server (M1 foundation + M2 wiring).

Exposes EXACTLY the 8 tools declared in packages/crucible/vitool.toml
(``crucible_doctor``, ``crucible_session``, ``crucible_search``,
``crucible_fetch``, ``crucible_enrich``, ``crucible_corpus``,
``crucible_claim``, ``crucible_trial``) on
``MCPServer(name="crucible", version=__version__)``, mirroring the
yt-md/visceral mcp_server.py pattern: tools registered with
``ToolAnnotations``, pydantic-annotated compact inputs, domain failures
raised as ``ToolError`` with the error code CONTAINED in the text, and ALL
logging to ``sys.stderr`` (nothing but JSON-RPC frames on stdout).

Milestone status: ``crucible_doctor`` is real (offline, non-mutating);
``crucible_search`` / ``crucible_fetch`` / ``crucible_enrich`` are REAL
since M2 (bounded multi-provider search, the three-stage fetch waterfall,
scholar snowballing + yt-md ingestion — all over injectable transports,
so the server's default real transport is used in production and fakes in
tests); ``crucible_session`` / ``crucible_corpus`` / ``crucible_claim`` /
``crucible_trial`` remain milestone-gated stubs raising
``CRUCIBLE_NOT_IMPLEMENTED`` (exit 3) until M3-M5. CLI subcommands stay
stubs until M5 (recorded in docs/decisions.md).

M2 tools auto-provision session state on first use
(:func:`crucible.db.connect_session` creates the layout) because
``crucible_session`` is still a stub; outputs are disk pointers + ids
only. Every input and output schema stays <= :data:`MAX_SCHEMA_BYTES`
(16 KiB, owner-mandated budget; asserted by the stdio contract test).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from crucible import __version__, db, enrich, fetch, search, sources
from crucible.doctor import DoctorReport, run_doctor
from crucible.errors import CrucibleError
from crucible.paths import resolve_session_root

#: Owner-mandated serialized schema-size budget per tool (input and output).
MAX_SCHEMA_BYTES = 16384

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("crucible")

server = MCPServer(name="crucible", version=__version__)


def _tool_error(exc: CrucibleError) -> ToolError:
    """ToolError text CONTAINS the code (the SDK prefixes its own text)."""
    return ToolError(f"[{exc.code}] {exc.message} Remediation: {exc.remediation}")


def _not_implemented(tool: str) -> ToolError:
    """The stub failure for a milestone-gated tool."""
    return _tool_error(CrucibleError.not_implemented(f"{tool} is not implemented yet"))


def _session_root() -> Path:
    """Resolve the session root from the server cwd, honoring CRUCIBLE_ROOT."""
    return resolve_session_root(Path.cwd(), os.environ)


def _connect(session_id: str) -> tuple[Path, sqlite3.Connection]:
    """Resolve the root and open the session db (auto-provisions layout)."""
    root = _session_root()
    return root, db.connect_session(root, session_id)


class SearchToolOutput(BaseModel):
    """Compact search return: provider + source ids + SERP file pointers."""

    model_config = ConfigDict(frozen=True)

    provider: str
    source_ids: list[str]
    serp_paths: list[str]


class FetchAttemptModel(BaseModel):
    """One recorded waterfall attempt (tier + classified outcome)."""

    model_config = ConfigDict(frozen=True)

    tier: str
    outcome: str


class FetchToolOutput(BaseModel):
    """Compact fetch return: disk pointer + content hash + tier attempts."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    path: str
    sha256: str
    tier: str
    title: str
    attempts: list[FetchAttemptModel]


class EnrichToolOutput(BaseModel):
    """Compact enrich return (snowball rounds or yt-md ingest pointers)."""

    model_config = ConfigDict(frozen=True)

    mode: str
    source_ids: list[str]
    rounds_run: int
    converged: bool
    video_id: str = ""
    note_path: str = ""
    chapter_locators: list[str] = []


@server.tool(
    name="crucible_doctor",
    description=(
        "Run the offline environment checks (python >= 3.12, sqlite3 WAL, "
        "resolvable session root, non-mutating state-dir writability probe, "
        "mcp/pydantic/yaml/httpx importable, git on PATH, provider "
        "credential presence as booleans only) and return the "
        "structured report. The report is returned even when checks fail; "
        "read the per-check ok flags. The doctor never creates .crucible/."
    ),
    annotations=ToolAnnotations(
        title="Crucible Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def crucible_doctor(
    root: Annotated[
        str | None,
        Field(
            description=(
                "Session root path (default: resolved from the server cwd, honoring CRUCIBLE_ROOT)."
            )
        ),
    ] = None,
) -> DoctorReport:
    """Report environment readiness; raise ToolError on path failures."""
    try:
        from pathlib import Path

        return run_doctor(root=Path(root).expanduser() if root else None)
    except CrucibleError as exc:
        log.info("crucible_doctor failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_session",
    description=(
        "Manage a deep-research session on the blackboard (init/status/list). "
        "Milestone-gated until M5: raises CRUCIBLE_NOT_IMPLEMENTED."
    ),
    annotations=ToolAnnotations(
        title="Crucible Session",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def crucible_session(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    action: Annotated[
        Literal["init", "status", "list"],
        Field(description="Session action to perform."),
    ] = "status",
    objective: Annotated[str, Field(description="Research objective (used by init).")] = "",
) -> dict[str, str]:
    """Milestone-gated stub (M5 wires the body)."""
    raise _not_implemented("crucible_session")


@server.tool(
    name="crucible_search",
    description=(
        "Bounded multi-provider evidence search (parallel/exa/brave/searxng; "
        "auto = first configured). Enforces the 8,192-token per-query budget, "
        "blocks duplicate/near-duplicate queries per session, scores and "
        "diversifies results across distinct hostnames, registers hits as "
        "sources, and returns ONLY source ids + SERP file pointers."
    ),
    annotations=ToolAnnotations(
        title="Crucible Search",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def crucible_search(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    query: Annotated[str, Field(min_length=1, description="Search query.")],
    limit: Annotated[int, Field(ge=1, le=50, description="Maximum results to return (1-50).")] = 10,
    provider: Annotated[
        Literal["auto", "parallel", "exa", "brave", "searxng"],
        Field(description="Search provider (auto = first configured)."),
    ] = "auto",
) -> SearchToolOutput:
    """Run the bounded search; raise ToolError on domain failures."""
    try:
        root, conn = _connect(session_id)
        try:
            result = search.search(conn, root, session_id, [query], provider=provider, limit=limit)
        finally:
            conn.close()
        return SearchToolOutput(
            provider=result.provider,
            source_ids=result.source_ids,
            serp_paths=[query_result.serp_path for query_result in result.queries],
        )
    except CrucibleError as exc:
        log.info("crucible_search failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_fetch",
    description=(
        "Fetch one URL into the session corpus via the three-stage waterfall "
        "(Jina Reader -> Firecrawl when configured -> local HTML-to-text). "
        "Classified per-tier failures escalate; output is wrapped in "
        "untrusted-content markers and returned as a disk pointer + sha256."
    ),
    annotations=ToolAnnotations(
        title="Crucible Fetch",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def crucible_fetch(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    url: Annotated[str, Field(min_length=1, description="http(s) URL to fetch.")],
) -> FetchToolOutput:
    """Run the fetch waterfall; raise ToolError on domain failures."""
    try:
        root, conn = _connect(session_id)
        try:
            result = fetch.fetch_url(conn, root, session_id, url)
        finally:
            conn.close()
        return FetchToolOutput(
            source_id=result.source_id,
            path=result.path,
            sha256=result.sha256,
            tier=result.tier,
            title=result.title,
            attempts=[
                FetchAttemptModel(tier=attempt.tier, outcome=attempt.outcome)
                for attempt in result.attempts
            ],
        )
    except CrucibleError as exc:
        log.info("crucible_fetch failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_enrich",
    description=(
        "Enrich via scholarly snowballing (OpenAlex/Semantic Scholar: "
        "backward references, forward citations, bibliographic coupling; "
        "bounded rounds) from a seed DOI/id or a stored source_id, or ingest "
        "a yt-md note (mode=ingest-yt, note_path) as a youtube source with "
        "second-accurate chapter locators. Returns ids + pointers only."
    ),
    annotations=ToolAnnotations(
        title="Crucible Enrich",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def crucible_enrich(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    mode: Annotated[
        Literal["snowball", "ingest-yt"],
        Field(description="Enrichment mode."),
    ] = "snowball",
    source_id: Annotated[
        str, Field(description="Stored source id whose doi/url seeds the snowball.")
    ] = "",
    seed: Annotated[
        str, Field(description="Explicit seed: DOI, OpenAlex W-id, or S2 paper id.")
    ] = "",
    provider: Annotated[
        Literal["auto", "openalex", "semantic_scholar"],
        Field(description="Scholar provider (auto = openalex)."),
    ] = "auto",
    max_rounds: Annotated[
        int, Field(ge=1, le=10, description="Maximum snowball rounds (1-10).")
    ] = 3,
    note_path: Annotated[
        str, Field(description="Session-relative yt-md note path (ingest-yt mode).")
    ] = "",
) -> EnrichToolOutput:
    """Run snowball or yt-md ingest; raise ToolError on domain failures."""
    try:
        root, conn = _connect(session_id)
        try:
            if mode == "ingest-yt":
                if not note_path.strip():
                    raise CrucibleError.input_invalid("note_path is required for ingest-yt mode")
                ingest_result = enrich.ingest_yt_note(conn, root, session_id, note_path)
                return EnrichToolOutput(
                    mode="ingest-yt",
                    source_ids=[ingest_result.source_id],
                    rounds_run=0,
                    converged=True,
                    video_id=ingest_result.video_id,
                    note_path=ingest_result.note_path,
                    chapter_locators=[chapter.locator for chapter in ingest_result.chapters],
                )
            effective_seed = seed.strip()
            if not effective_seed and source_id.strip():
                row = sources.get_source(conn, session_id, source_id.strip())
                if row is None:
                    raise CrucibleError.input_invalid(
                        f"unknown source id {source_id.strip()!r} in session {session_id!r}"
                    )
                effective_seed = str(row["doi"] or row["url"] or "")
            if not effective_seed:
                raise CrucibleError.input_invalid(
                    "snowball mode needs a seed or a source_id with a doi/url"
                )
            snowball_result = enrich.snowball(
                conn,
                root,
                session_id,
                effective_seed,
                provider=provider,
                max_rounds=max_rounds,
            )
            return EnrichToolOutput(
                mode="snowball",
                source_ids=snowball_result.source_ids,
                rounds_run=len(snowball_result.rounds),
                converged=snowball_result.converged,
            )
        finally:
            conn.close()
    except CrucibleError as exc:
        log.info("crucible_enrich failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_corpus",
    description=(
        "Query the local A-RAG corpus (add/query/stats). Milestone-gated "
        "until M3: raises CRUCIBLE_NOT_IMPLEMENTED (vectors extra lands in M3)."
    ),
    annotations=ToolAnnotations(
        title="Crucible Corpus",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def crucible_corpus(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    action: Annotated[
        Literal["add", "query", "stats"],
        Field(description="Corpus action to perform."),
    ] = "stats",
    query: Annotated[str, Field(description="Query text (used by query).")] = "",
) -> dict[str, str]:
    """Milestone-gated stub (M3 wires the body)."""
    raise _not_implemented("crucible_corpus")


@server.tool(
    name="crucible_claim",
    description=(
        "Log an atomic evidence claim against the ledger. Milestone-gated "
        "over MCP until M5 (the Python API crucible.claims.log_claims "
        "exists): raises CRUCIBLE_NOT_IMPLEMENTED."
    ),
    annotations=ToolAnnotations(
        title="Crucible Claim",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def crucible_claim(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    source_id: Annotated[str, Field(min_length=1, description="Stored source id.")],
    quote: Annotated[str, Field(min_length=1, description="Verbatim quote from the source.")],
    stance: Annotated[
        Literal["supports", "refutes", "neutral"],
        Field(description="Claim stance toward the aspect."),
    ] = "neutral",
    aspect_tag: Annotated[str, Field(description="Aspect tag for clustering.")] = "",
) -> dict[str, str]:
    """Milestone-gated stub (M5 wires the MCP body)."""
    raise _not_implemented("crucible_claim")


@server.tool(
    name="crucible_trial",
    description=(
        "Run a sandboxed technique trial against the corpus. Milestone-gated "
        "until M4: raises CRUCIBLE_NOT_IMPLEMENTED (sandbox extra lands in M4)."
    ),
    annotations=ToolAnnotations(
        title="Crucible Trial",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def crucible_trial(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    technique: Annotated[str, Field(min_length=1, description="Technique name to trial.")],
    node_id: Annotated[
        str | None, Field(description="Optional DAG node id the trial serves.")
    ] = None,
) -> dict[str, str]:
    """Milestone-gated stub (M4 wires the body)."""
    raise _not_implemented("crucible_trial")


def main() -> None:
    """Run the stdio server; never print anything to stdout."""
    server.run()


if __name__ == "__main__":
    main()
