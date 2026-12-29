"""The ``crucible-mcp`` stdio MCP server (all eight tools real in M5).

Exposes EXACTLY the 8 tools declared in packages/crucible/vitool.toml on
``MCPServer(name="crucible", version=__version__)``: doctor, session, search,
fetch, enrich, corpus, claim, and trial.  Tools use ``ToolAnnotations`` and
compact pydantic inputs/outputs; domain failures become ``ToolError`` with the
stable error code contained in the text.  All logging goes to ``sys.stderr``;
stdout carries JSON-RPC frames only.

The session and claim tools share :mod:`crucible.state` with the M5 CLI, so
DAG nodes, effort tiers, four-part briefs, FIFO gaps, RE-TRAC compressions,
Psi adjudication, and read-only citation audits have one implementation.
Search/fetch/enrich retain their injectable transports; corpus retains the
lazy [vectors] guard; trial retains the M4 sandbox and caller-scripted policy
seams.  Outputs are ids, disk pointers, and structured summaries only.  Every
serialized input/output schema is asserted below :data:`MAX_SCHEMA_BYTES`
(16,384 bytes) by the live stdio contract test.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from crucible import __version__, claims, corpus, db, enrich, fetch, search, sources, state, trial
from crucible.doctor import DoctorReport, run_doctor
from crucible.errors import CrucibleError
from crucible.paths import resolve_session_root
from crucible.sandbox import make_sandbox
from crucible.security import wrap_untrusted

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


def _session_root() -> Path:
    """Resolve the session root from the server cwd, honoring CRUCIBLE_ROOT."""
    return resolve_session_root(Path.cwd(), os.environ)


def _connect(
    session_id: str, *, create: bool = False, read_only: bool = False
) -> tuple[Path, sqlite3.Connection]:
    """Resolve the root and open the session db (M5b explicit-init rule).

    ``create=True`` is the explicit-init path only (the ``crucible_session``
    init action -> :func:`crucible.db.connect_session`, the creation
    primitive).  Every other tool requires an existing session via
    :func:`crucible.db.connect_existing_session`, which fails closed with
    ``CRUCIBLE_SESSION_INVALID`` naming the id and creates no files or
    directories; ``read_only=True`` opens the existing db through the sqlite
    URI ``mode=ro`` form for pure-read actions.
    """
    root = _session_root()
    if create:
        return root, db.connect_session(root, session_id)
    return root, db.connect_existing_session(root, session_id, read_only=read_only)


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
    """Compact enrich return (snowball rounds, yt-md ingest, or repo ingest pointers)."""

    model_config = ConfigDict(frozen=True)

    mode: str
    source_ids: list[str]
    rounds_run: int
    converged: bool
    video_id: str = ""
    note_path: str = ""
    chapter_locators: list[str] = []
    repo_path: str = ""
    stored_path: str = ""
    line_count: int = 0
    indexed_chunks: int = 0
    sample_locator: str = ""


class CorpusClueModel(BaseModel):
    """One scored sentence clue within a semantic chunk hit."""

    model_config = ConfigDict(frozen=True)

    sentence_id: str
    sentence_index: int
    score: float


class CorpusHitModel(BaseModel):
    """One search hit: chunk identity + disk pointer + score (+ clues when semantic)."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    score: float
    source_path: str = ""
    clues: list[CorpusClueModel] = []


class CorpusChunkModel(BaseModel):
    """One chunk_read result; ``text`` is wrap_untrusted-wrapped external text."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    already_read: bool
    text: str


class CorpusToolOutput(BaseModel):
    """Compact corpus return: ids + scores + pointers; text only via chunk_read."""

    model_config = ConfigDict(frozen=True)

    action: str
    backend: str = ""
    source_id: str = ""
    indexed_chunks: int = 0
    hits: list[CorpusHitModel] = []
    chunks: list[CorpusChunkModel] = []
    agent_tokens_read: int = 0


class TrialToolOutput(BaseModel):
    """Compact trial return: run id + status + artifact pointers + summary.

    ``stdout_preview``/``stderr_preview`` are wrap_untrusted-wrapped
    bounded previews of hostile trial output (when the operation captured
    any); ``result_json`` carries the structured summary for status calls.
    """

    model_config = ConfigDict(frozen=True)

    operation: str
    trial_id: str = ""
    technique: str = ""
    status: str = ""
    artifact_path: str = ""
    items_total: int = 0
    processed: int = 0
    failed: int = 0
    timed_out: int = 0
    classification: str = ""
    nodes: int = 0
    delta: float = 0.0
    stdout_preview: str = ""
    stderr_preview: str = ""
    result_json: str = ""


class SessionSummaryModel(BaseModel):
    """Compact session row and root-relative disk pointers."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    objective: str
    status: str
    session_dir: str
    state_db: str
    created_at: str
    updated_at: str


class SessionNodeModel(BaseModel):
    """One DAG node and its four-part worker brief."""

    model_config = ConfigDict(frozen=True)

    node_id: str
    session_id: str
    parent_ids: list[str]
    objective: str
    negative_boundaries: list[str]
    sufficiency_criteria: list[str]
    effort_tier: str
    effort_agents: str
    status: str
    reliability_score: float | None
    brief_task: str
    brief_context: str
    brief_constraints: str
    brief_deliverable: str
    created_at: str
    updated_at: str


class SessionGapModel(BaseModel):
    """One FIFO gap entry."""

    model_config = ConfigDict(frozen=True)

    gap_id: str
    session_id: str
    node_id: str
    description: str
    status: str
    created_at: str
    claimed_at: str | None
    closed_at: str | None


class SessionCompressionModel(BaseModel):
    """One RE-TRAC three-facet compression."""

    model_config = ConfigDict(frozen=True)

    compression_id: str
    session_id: str
    node_id: str
    conclusions: list[str]
    verified_provenance: list[str]
    pruned_dead_end_queries: list[str]
    created_at: str


class SessionToolOutput(BaseModel):
    """Compact session return: ids, pointers, and structured summaries only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: str
    session_id: str = ""
    objective: str = ""
    status: str = ""
    session_dir: str = ""
    state_db: str = ""
    created_at: str = ""
    updated_at: str = ""
    node_id: str = ""
    effort_tier: str = ""
    effort_agents: str = ""
    node: SessionNodeModel | None = None
    gap: SessionGapModel | None = None
    empty: bool = False
    compression_id: str = ""
    compression: SessionCompressionModel | None = None
    nodes: list[SessionNodeModel] = []
    gaps: list[SessionGapModel] = []
    compressions: list[SessionCompressionModel] = []
    counts: dict[str, int] = {}
    layout: dict[str, str] = {}
    sessions: list[SessionSummaryModel] = []


class ClaimAspectModel(BaseModel):
    """One Psi verdict and its persisted conflict pointer."""

    model_config = ConfigDict(frozen=True)

    conflict_id: str
    aspect_tag: str
    psi: float
    label: str
    support_score: float
    refute_score: float
    supporting: int
    refuting: int
    neutral: int
    support_lineages: int
    refute_lineages: int
    claim_ids: list[str]
    status: str


class ClaimIssueModel(BaseModel):
    """One read-only citation audit issue."""

    model_config = ConfigDict(frozen=True)

    citation: str
    claim_id: str
    kind: str
    detail: str


class ClaimToolOutput(BaseModel):
    """Compact claim return: ids, verdicts, and audit structure only."""

    model_config = ConfigDict(frozen=True)

    action: str
    claim_ids: list[str] = []
    verdicts: list[ClaimAspectModel] = []
    ok: bool = True
    cited: list[str] = []
    verified: list[str] = []
    issues: list[ClaimIssueModel] = []


def _parse_json_object(raw: str, label: str) -> dict[str, Any]:
    """Parse a caller-scripted JSON object; malformed input fails closed."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CrucibleError.trial_invalid(f"{label} is malformed JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CrucibleError.trial_invalid(f"{label} must be a JSON object")
    return data


def _parse_json_array(raw: str, label: str) -> list[Any]:
    """Parse a caller-scripted JSON array; malformed input fails closed."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CrucibleError.trial_invalid(f"{label} is malformed JSON: {exc}") from exc
    if not isinstance(data, list):
        raise CrucibleError.trial_invalid(f"{label} must be a JSON array")
    return data


def _metric_record(raw: Any, label: str) -> dict[str, float]:
    """One caller-scripted metric record (string keys, numeric values)."""
    if not isinstance(raw, dict):
        raise CrucibleError.trial_invalid(f"{label} must be a JSON object")
    record: dict[str, float] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, (int, float)):
            raise CrucibleError.trial_invalid(
                f"{label} metric values must be numbers keyed by strings"
            )
        record[key] = float(value)
    return record


def _parse_plan(raw: str) -> trial.ReplicatePlan:
    """Parse plan_json into a ReplicatePlan (validated by the runner)."""
    data = _parse_json_object(raw, "plan_json")
    files_raw = data.get("files")
    if not isinstance(files_raw, list):
        raise CrucibleError.trial_invalid("plan_json must carry a 'files' array")
    files = []
    for item in files_raw:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise CrucibleError.trial_invalid("plan_json files must be {'path': str, ...}")
        depends = item.get("depends_on", [])
        if not isinstance(depends, list):
            raise CrucibleError.trial_invalid("plan_json depends_on must be an array")
        files.append(trial.PlanFile(path=item["path"], depends_on=[str(d) for d in depends]))
    config = data.get("config", {})
    if not isinstance(config, dict):
        raise CrucibleError.trial_invalid("plan_json config must be an object")
    data_files = data.get("data_files", [])
    if not isinstance(data_files, list):
        raise CrucibleError.trial_invalid("plan_json data_files must be an array")
    return trial.ReplicatePlan(
        files=files,
        config=config,
        data_files=[str(d) for d in data_files],
    )


def _parse_specs(raw: str) -> list[trial.FileSpec]:
    """Parse specs_json into FileSpec records."""
    items = _parse_json_array(raw, "specs_json")
    specs = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise CrucibleError.trial_invalid(
                "specs_json items must be {'path': str, 'spec_markdown': str, 'content': str}"
            )
        specs.append(
            trial.FileSpec(
                path=item["path"],
                spec_markdown=str(item.get("spec_markdown", "")),
                content=str(item.get("content", "")),
            )
        )
    return specs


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
        "Manage a deep-research session on the shared blackboard: init/status/list; "
        "dag node-add/node-complete with solo/comparison/broad effort tiers, "
        "sufficiency criteria and four-part briefs; FIFO gap-push/gap-pop; and "
        "RE-TRAC three-facet compress. Returns ids, root-relative disk pointers, "
        "and compact structured summaries. Domain failures raise ToolError."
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
    session_id: Annotated[str, Field(description="Session id slug (blank only for list).")] = "",
    action: Annotated[
        Literal[
            "init",
            "status",
            "inspect",
            "list",
            "node-add",
            "node-complete",
            "gap-push",
            "gap-pop",
            "compress",
        ],
        Field(description="Session action to perform."),
    ] = "status",
    objective: Annotated[str, Field(description="Research objective (init/node-add).")] = "",
    node_id: Annotated[str, Field(description="DAG node id (node/gap/compress actions).")] = "",
    parent_ids: Annotated[
        list[str] | None, Field(default=None, description="Parent node ids (node-add).")
    ] = None,
    negative_boundaries: Annotated[
        list[str] | None, Field(default=None, description="Negative boundaries (node-add).")
    ] = None,
    sufficiency_criteria: Annotated[
        list[str] | None, Field(default=None, description="Sufficiency predicates (node-add).")
    ] = None,
    effort_tier: Annotated[
        Literal["solo", "comparison", "broad"],
        Field(description="Effort tier: solo=1, comparison=2-4, broad=10+ agents."),
    ] = "solo",
    brief_task: Annotated[str, Field(description="Worker brief objective/task.")] = "",
    brief_context: Annotated[
        str, Field(description="Worker brief allowed tools and sources.")
    ] = "",
    brief_constraints: Annotated[str, Field(description="Worker brief negative constraints.")] = "",
    brief_deliverable: Annotated[
        str, Field(description="Worker brief output format/deliverable.")
    ] = "",
    reliability_score: Annotated[
        float | None,
        Field(default=None, ge=0.0, le=1.0, description="QueryDoc reliability (0..1)."),
    ] = None,
    description: Annotated[str, Field(description="Gap description (gap-push).")] = "",
    conclusions: Annotated[
        list[str] | None, Field(default=None, description="RE-TRAC conclusions facet.")
    ] = None,
    verified_provenance: Annotated[
        list[str] | None, Field(default=None, description="RE-TRAC provenance facet.")
    ] = None,
    pruned_dead_end_queries: Annotated[
        list[str] | None, Field(default=None, description="RE-TRAC pruned-query facet.")
    ] = None,
) -> SessionToolOutput:
    """Run one real session/blackboard action; raise ToolError on domain failure."""
    if parent_ids is None:
        parent_ids = []
    if negative_boundaries is None:
        negative_boundaries = []
    if sufficiency_criteria is None:
        sufficiency_criteria = []
    if conclusions is None:
        conclusions = []
    if verified_provenance is None:
        verified_provenance = []
    if pruned_dead_end_queries is None:
        pruned_dead_end_queries = []
    try:
        if action == "list":
            root = _session_root()
            return SessionToolOutput(
                action="list",
                sessions=[
                    SessionSummaryModel(**dataclasses.asdict(info))
                    for info in state.list_sessions(root)
                ],
            )
        root, conn = _connect(
            session_id, create=(action == "init"), read_only=(action in ("status", "inspect"))
        )
        try:
            if action == "init":
                info = state.init_session(conn, root, session_id, objective)
                return SessionToolOutput(action="init", **dataclasses.asdict(info))
            if action in ("status", "inspect"):
                inspected = state.session_status(conn, root, session_id)
                info = inspected["session"]
                return SessionToolOutput(
                    action=action,
                    **dataclasses.asdict(info),
                    nodes=[
                        SessionNodeModel(**dataclasses.asdict(node)) for node in inspected["nodes"]
                    ],
                    gaps=[SessionGapModel(**dataclasses.asdict(gap)) for gap in inspected["gaps"]],
                    compressions=[
                        SessionCompressionModel(**dataclasses.asdict(compression))
                        for compression in inspected["compressions"]
                    ],
                    counts=inspected["counts"],
                    layout=inspected["layout"],
                )
            if action == "node-add":
                node = state.add_node(
                    conn,
                    root,
                    session_id,
                    node_id=node_id,
                    objective=objective,
                    parent_ids=parent_ids,
                    negative_boundaries=negative_boundaries,
                    sufficiency_criteria=sufficiency_criteria,
                    effort_tier=effort_tier,
                    brief_task=brief_task,
                    brief_context=brief_context,
                    brief_constraints=brief_constraints,
                    brief_deliverable=brief_deliverable,
                    reliability_score=reliability_score,
                )
                return SessionToolOutput(
                    action=action,
                    session_id=session_id,
                    node_id=node.node_id,
                    effort_tier=node.effort_tier,
                    effort_agents=node.effort_agents,
                    status=node.status,
                    node=SessionNodeModel(**dataclasses.asdict(node)),
                )
            if action == "node-complete":
                node = state.complete_node(
                    conn,
                    root,
                    session_id,
                    node_id,
                    reliability_score=reliability_score,
                )
                return SessionToolOutput(
                    action=action,
                    session_id=session_id,
                    node_id=node.node_id,
                    status=node.status,
                    node=SessionNodeModel(**dataclasses.asdict(node)),
                )
            if action == "gap-push":
                gap = state.push_gap(
                    conn, root, session_id, node_id=node_id, description=description
                )
                return SessionToolOutput(
                    action=action,
                    session_id=session_id,
                    gap=SessionGapModel(**dataclasses.asdict(gap)),
                )
            if action == "gap-pop":
                popped_gap = state.pop_gap(conn, root, session_id)
                return SessionToolOutput(
                    action=action,
                    session_id=session_id,
                    gap=(SessionGapModel(**dataclasses.asdict(popped_gap)) if popped_gap else None),
                    empty=popped_gap is None,
                )
            if action == "compress":
                compression = state.compress_node(
                    conn,
                    root,
                    session_id,
                    node_id=node_id,
                    conclusions=conclusions,
                    verified_provenance=verified_provenance,
                    pruned_dead_end_queries=pruned_dead_end_queries,
                )
                return SessionToolOutput(
                    action=action,
                    session_id=session_id,
                    compression_id=compression.compression_id,
                    compression=SessionCompressionModel(**dataclasses.asdict(compression)),
                )
            raise CrucibleError.session_invalid(f"unknown session action {action!r}")
        finally:
            conn.close()
    except CrucibleError as exc:
        log.info("crucible_session failed: %s", exc.code)
        raise _tool_error(exc) from exc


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
    """Run the fetch waterfall; raise ToolError on domain failures.

    M3: session flows pass the real SqliteCorpusIndexer, so the fetched
    markdown is chunked + indexed into the corpus (FTS5 + TF-IDF) by
    default; the no-op indexer remains available via the Python API.
    """
    try:
        root, conn = _connect(session_id)
        try:
            result = fetch.fetch_url(
                conn,
                root,
                session_id,
                url,
                indexer=corpus.SqliteCorpusIndexer(conn, root),
            )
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
        "bounded rounds) from a seed DOI/id or a stored source_id, ingest "
        "a yt-md note (mode=ingest-yt, note_path) as a youtube source with "
        "second-accurate chapter locators, or ingest a local repo file "
        "(mode=ingest-repo, repo_path) as a repo source with line-anchored "
        "locators. Returns ids + pointers only."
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
        Literal["snowball", "ingest-yt", "ingest-repo"],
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
    repo_path: Annotated[
        str, Field(description="Repo-root-relative file path (ingest-repo mode).")
    ] = "",
) -> EnrichToolOutput:
    """Run snowball, yt-md ingest, or repo ingest; raise ToolError on domain failures."""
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
            if mode == "ingest-repo":
                if not repo_path.strip():
                    raise CrucibleError.input_invalid("repo_path is required for ingest-repo mode")
                repo_result = enrich.ingest_repo_file(conn, root, session_id, repo_path)
                return EnrichToolOutput(
                    mode="ingest-repo",
                    source_ids=[repo_result.source_id],
                    rounds_run=0,
                    converged=True,
                    repo_path=repo_result.repo_path,
                    stored_path=repo_result.stored_path,
                    line_count=repo_result.line_count,
                    indexed_chunks=repo_result.indexed_chunks,
                    sample_locator=repo_result.sample_locator,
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
        "Query the local A-RAG corpus: action='index' chunks a source's "
        "fetched markdown into ~1,000-token parents; action='keyword_search' "
        "runs FTS5 BM25 with exact symbol semantics (foo_bar() matches "
        "exactly); action='semantic_search' scores sentence clues grouped by "
        "parent chunk (backend='tfidf' deterministic default, or 'lancedb' "
        "with the [vectors] extra; without it, fails fast with "
        "CRUCIBLE_VECTORS_NOT_INSTALLED exit 6); action='chunk_read' returns "
        "a chunk plus same-source neighbors, records the read in the "
        "per-agent Context Tracker (re-reads return already_read=true and "
        "never double-count tokens), and wraps text in untrusted-content "
        "markers. Outputs are chunk ids + scores + pointers; bulk text only "
        "via chunk_read."
    ),
    annotations=ToolAnnotations(
        title="Crucible Corpus",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def crucible_corpus(
    session_id: Annotated[str, Field(min_length=1, description="Session id slug.")],
    action: Annotated[
        Literal["index", "keyword_search", "semantic_search", "chunk_read"],
        Field(description="Corpus operation to perform."),
    ] = "keyword_search",
    query: Annotated[str, Field(description="Query text (keyword_search / semantic_search).")] = "",
    source_id: Annotated[str, Field(description="Stored source id (index).")] = "",
    chunk_id: Annotated[str, Field(description="Chunk id to read (chunk_read).")] = "",
    agent_id: Annotated[
        str,
        Field(description="Agent id for the Context Tracker (chunk_read)."),
    ] = "mcp-caller",
    backend: Annotated[
        Literal["tfidf", "lancedb"],
        Field(description="Semantic backend (tfidf = deterministic default)."),
    ] = "tfidf",
    limit: Annotated[int, Field(ge=1, le=50, description="Maximum hits to return (1-50).")] = 10,
) -> CorpusToolOutput:
    """Run one corpus operation; raise ToolError on domain failures."""
    try:
        root, conn = _connect(
            session_id, read_only=(action in ("keyword_search", "semantic_search"))
        )
        try:
            if action == "index":
                if not source_id.strip():
                    raise CrucibleError.input_invalid("source_id is required for action='index'")
                row = sources.get_source(conn, session_id, source_id.strip())
                if row is None:
                    raise CrucibleError.input_invalid(
                        f"unknown source id {source_id.strip()!r} in session {session_id!r}"
                    )
                local_path = str(row["local_path"] or "")
                if not local_path:
                    raise CrucibleError.input_invalid(
                        f"source {source_id.strip()!r} has no fetched content to index"
                    )
                corpus.SqliteCorpusIndexer(conn, root).index_source(
                    session_id=session_id,
                    source_id=source_id.strip(),
                    local_path=local_path,
                    sha256=str(row["sha256"]),
                )
                count = conn.execute(
                    "SELECT COUNT(*) FROM corpus_chunks WHERE session_id = ? AND source_id = ?",
                    (session_id, source_id.strip()),
                ).fetchone()
                return CorpusToolOutput(
                    action="index",
                    source_id=source_id.strip(),
                    indexed_chunks=int(count[0]),
                )
            if action == "keyword_search":
                hits = corpus.keyword_search(conn, session_id, query, limit=limit)
                return CorpusToolOutput(
                    action="keyword_search",
                    hits=[
                        CorpusHitModel(
                            chunk_id=hit.chunk_id,
                            source_id=hit.source_id,
                            chunk_index=hit.chunk_index,
                            token_count=hit.token_count,
                            score=hit.score,
                            source_path=hit.source_path,
                        )
                        for hit in hits
                    ],
                )
            if action == "semantic_search":
                result = corpus.semantic_search(
                    conn, root, session_id, query, backend=backend, limit=limit
                )
                return CorpusToolOutput(
                    action="semantic_search",
                    backend=result.backend,
                    hits=[
                        CorpusHitModel(
                            chunk_id=hit.chunk_id,
                            source_id=hit.source_id,
                            chunk_index=hit.chunk_index,
                            token_count=hit.token_count,
                            score=hit.score,
                            source_path=hit.source_path,
                            clues=[
                                CorpusClueModel(
                                    sentence_id=clue.sentence_id,
                                    sentence_index=clue.sentence_index,
                                    score=clue.score,
                                )
                                for clue in hit.clues
                            ],
                        )
                        for hit in result.hits
                    ],
                )
            if not chunk_id.strip():
                raise CrucibleError.input_invalid("chunk_id is required for action='chunk_read'")
            read = corpus.chunk_read(conn, session_id, chunk_id.strip(), agent_id=agent_id)
            returned = [read.chunk, *read.neighbors]
            return CorpusToolOutput(
                action="chunk_read",
                chunks=[
                    CorpusChunkModel(
                        chunk_id=chunk.chunk_id,
                        source_id=chunk.source_id,
                        chunk_index=chunk.chunk_index,
                        token_count=chunk.token_count,
                        already_read=chunk.already_read,
                        text=wrap_untrusted(chunk.text),
                    )
                    for chunk in returned
                ],
                agent_tokens_read=read.agent_tokens_read,
            )
        finally:
            conn.close()
    except CrucibleError as exc:
        log.info("crucible_corpus failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_claim",
    description=(
        "Work with the atomic evidence ledger: action='add' inserts a batch "
        "from claims_json (or the single claim fields), action='adjudicate' "
        "scores one/all aspects with deterministic Psi and persists Supported/"
        "Contested/Refuted conflict summaries, and action='verify-report' "
        "performs a read-only [claim:id@locator] citation audit. Returns only "
        "ids, verdicts, and structured audit issues; domain failures are ToolError."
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
    action: Annotated[
        Literal["add", "adjudicate", "verify-report"],
        Field(description="Claim operation to perform."),
    ] = "add",
    claims_json: Annotated[
        str,
        Field(description="JSON array of claim objects for action='add'."),
    ] = "",
    claim_id: Annotated[str, Field(description="Claim id slug (single add).")] = "",
    source_id: Annotated[str, Field(description="Stored source id (single add).")] = "",
    quote: Annotated[str, Field(description="Verbatim source quote (single add).")] = "",
    stance: Annotated[
        Literal["supports", "refutes", "neutral"],
        Field(description="Claim stance toward the aspect."),
    ] = "neutral",
    aspect_tag: Annotated[str, Field(description="Aspect tag for add/adjudicate.")] = "",
    locator: Annotated[str, Field(description="Source locator for the claim.")] = "",
    node_id: Annotated[str, Field(description="Optional DAG node id for the claim.")] = "",
    report_text: Annotated[
        str | None,
        Field(description="Report prose for verify-report (alternative to report_path)."),
    ] = None,
    report_path: Annotated[
        str, Field(description="Session-relative report path for verify-report.")
    ] = "",
    reference: Annotated[
        str | None,
        Field(description="ISO-8601 reference instant for Psi recency (adjudicate)."),
    ] = None,
) -> ClaimToolOutput:
    """Run one real claim operation; raise ToolError on domain failures."""
    try:
        root, conn = _connect(session_id, read_only=(action == "verify-report"))
        try:
            if action == "add":
                raw_items: list[Any] = []
                if claims_json.strip():
                    try:
                        decoded = json.loads(claims_json)
                    except json.JSONDecodeError as exc:
                        raise CrucibleError.claim_invalid(
                            f"claims_json is malformed JSON: {exc}"
                        ) from exc
                    if not isinstance(decoded, list):
                        raise CrucibleError.claim_invalid("claims_json must be a JSON array")
                    raw_items.extend(decoded)
                else:
                    raw_items.append(
                        {
                            "claim_id": claim_id,
                            "source_id": source_id,
                            "quote": quote,
                            "stance": stance,
                            "aspect_tag": aspect_tag,
                            "locator": locator,
                            "node_id": node_id or None,
                        }
                    )
                inputs: list[claims.ClaimInput] = []
                for item in raw_items:
                    if not isinstance(item, dict):
                        raise CrucibleError.claim_invalid("each claim must be an object")
                    inputs.append(
                        claims.ClaimInput(
                            claim_id=str(item.get("claim_id", "")),
                            source_id=str(item.get("source_id", "")),
                            verbatim_quote=str(item.get("quote", item.get("verbatim_quote", ""))),
                            stance=str(item.get("stance", "neutral")),
                            aspect_tag=str(item.get("aspect_tag", "")),
                            locator=str(item.get("locator", "")),
                            node_id=(
                                str(item["node_id"]) if item.get("node_id") is not None else None
                            ),
                        )
                    )
                ids = claims.log_claims(conn, session_id, inputs)
                return ClaimToolOutput(action="add", claim_ids=ids)
            if action == "adjudicate":
                instant = None
                if reference:
                    try:
                        instant = datetime.fromisoformat(reference)
                    except ValueError as exc:
                        raise CrucibleError.claim_invalid(
                            "reference must be an ISO-8601 instant"
                        ) from exc
                verdicts = state.adjudicate_aspects(
                    conn,
                    root,
                    session_id,
                    aspect_tag=aspect_tag,
                    reference=instant,
                )
                return ClaimToolOutput(
                    action="adjudicate",
                    verdicts=[ClaimAspectModel(**verdict) for verdict in verdicts],
                )
            if action == "verify-report":
                if report_text is not None:
                    report = report_text
                else:
                    if not report_path.strip():
                        raise CrucibleError.claim_invalid(
                            "report_text or report_path is required for verify-report"
                        )
                    from crucible.paths import resolve_within_root, session_dir

                    path = resolve_within_root(session_dir(root, session_id), report_path.strip())
                    try:
                        report = path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError) as exc:
                        raise CrucibleError.claim_invalid(
                            f"report {report_path.strip()!r} is unreadable as UTF-8"
                        ) from exc
                audit = claims.audit_report_citations(conn, session_id, report)
                return ClaimToolOutput(
                    action="verify-report",
                    ok=audit.ok,
                    cited=audit.cited,
                    verified=audit.verified,
                    issues=[ClaimIssueModel(**dataclasses.asdict(issue)) for issue in audit.issues],
                )
            raise CrucibleError.claim_invalid(f"unknown claim action {action!r}")
        finally:
            conn.close()
    except CrucibleError as exc:
        log.info("crucible_claim failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="crucible_trial",
    description=(
        "Run a sandboxed technique trial: operation='exec-script' fans an "
        "UNTRUSTED script over an items file (JSON/JSONL, 1-100 items) one "
        "sandboxed python -I run per item with per-item timeouts and "
        "runner-authored statuses; operation='replicate' drives the PaperCoder "
        "3-stage state machine (stage='plan' with plan_json, stage='spec' with "
        "specs_json, stage='reproduce' with materials_json + reproduce_script, "
        "executed in a FRESH clean-room local sandbox with only the declared "
        "files, failures classified author_ambiguity_or_missing_data vs "
        "extraction_or_build_error); operation='bfts' drives the 4-stage "
        "best-first tree search (stage='preliminary' with num_drafts + "
        "decisions_json draft metrics, stage='tuning' with max_debug_depth / "
        "debug_prob + decisions_json debug metrics, stage='agenda' with "
        "max_steps + decisions_json child-metric lists, stage='ablation' with "
        "node_id + component + with_json/without_json); operation='status' "
        "returns the persisted trial state. Stage inputs are caller-scripted "
        "JSON (no LLM inside the tool); stage transitions are validated (no "
        "skipping) and recorded. backend='e2b'/'modal' requires the [sandbox] "
        "extra (fails fast with CRUCIBLE_SANDBOX_NOT_INSTALLED exit 6 before "
        "any network); the replicate clean room is always local. Outputs "
        "are run ids + artifact disk pointers + structured summaries; trial "
        "stdout/stderr previews are untrusted-content-wrapped."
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
    operation: Annotated[
        Literal["exec-script", "replicate", "bfts", "status"],
        Field(description="Trial operation to perform."),
    ],
    trial_id: Annotated[
        str, Field(description="Existing trial id (status; replicate/bfts stages after creation).")
    ] = "",
    stage: Annotated[
        str,
        Field(
            description=(
                "Stage for replicate (plan|spec|reproduce) or bfts "
                "(preliminary|tuning|agenda|ablation)."
            )
        ),
    ] = "",
    items_path: Annotated[
        str, Field(description="Session-relative items file, JSON array or JSONL (exec-script).")
    ] = "",
    script_path: Annotated[
        str, Field(description="Session-relative script path: UNTRUSTED input (exec-script).")
    ] = "",
    timeout_seconds: Annotated[
        float, Field(gt=0, le=600, description="Per-item / reproduce wall-clock timeout.")
    ] = 30.0,
    backend: Annotated[
        Literal["local", "e2b", "modal"],
        Field(description="Sandbox backend (local = zero-dep default; e2b/modal need [sandbox])."),
    ] = "local",
    plan_json: Annotated[
        str,
        Field(
            description="Caller-scripted plan JSON: {files:[{path,depends_on}],config,data_files}."
        ),
    ] = "",
    specs_json: Annotated[
        str, Field(description="Caller-scripted specs JSON: [{path,spec_markdown,content}].")
    ] = "",
    materials_json: Annotated[
        str,
        Field(description="Caller-scripted materials JSON: {path: content} for the clean room."),
    ] = "",
    reproduce_script: Annotated[
        str, Field(description="Caller-scripted reproduce.sh content (replicate reproduce stage).")
    ] = "",
    decisions_json: Annotated[
        str,
        Field(
            description=(
                "Caller-scripted BFTS decisions: draft/debug metric records, or "
                "agenda child-metric lists."
            )
        ),
    ] = "",
    num_drafts: Annotated[
        int, Field(ge=1, le=8, description="Root drafts for bfts preliminary (1-8).")
    ] = 1,
    max_debug_depth: Annotated[
        int, Field(ge=0, le=10, description="Max debug generations per node (0-10).")
    ] = 0,
    debug_prob: Annotated[
        float, Field(ge=0.0, le=1.0, description="Debug probability per generation (0.0-1.0).")
    ] = 0.0,
    max_steps: Annotated[
        int, Field(ge=1, le=100, description="Max agenda expansions (1-100).")
    ] = 1,
    node_id: Annotated[str, Field(description="Tree node id for bfts ablation.")] = "",
    component: Annotated[str, Field(description="Component name for bfts ablation.")] = "",
    with_json: Annotated[
        str, Field(description="Metric record WITH the component (bfts ablation).")
    ] = "",
    without_json: Annotated[
        str, Field(description="Metric record WITHOUT the component (bfts ablation).")
    ] = "",
) -> TrialToolOutput:
    """Run one trial operation; raise ToolError on domain failures.

    M4: real for exec-script / replicate / bfts / status. Stage inputs are
    caller-scripted JSON mapped onto trial.StaticReplicatePolicy /
    trial.QueueBFTSPolicy (the injectable policy seams); the runner owns
    validation, bounds, persistence, and sandbox execution.
    """
    try:
        root, conn = _connect(session_id, read_only=(operation == "status"))
        try:
            return _run_trial_operation(
                conn,
                root,
                session_id,
                operation=operation,
                trial_id=trial_id.strip(),
                stage=stage.strip(),
                items_path=items_path.strip(),
                script_path=script_path.strip(),
                timeout_seconds=timeout_seconds,
                backend=backend,
                plan_json=plan_json,
                specs_json=specs_json,
                materials_json=materials_json,
                reproduce_script=reproduce_script,
                decisions_json=decisions_json,
                num_drafts=num_drafts,
                max_debug_depth=max_debug_depth,
                debug_prob=debug_prob,
                max_steps=max_steps,
                node_id=node_id.strip(),
                component=component.strip(),
                with_json=with_json,
                without_json=without_json,
            )
        finally:
            conn.close()
    except CrucibleError as exc:
        log.info("crucible_trial failed: %s", exc.code)
        raise _tool_error(exc) from exc


def _remote_sandbox(backend: str) -> object | None:
    """Build a remote sandbox for the backend, or None for the local default.

    The local default is None so the runner creates + cleans up its own
    disposable sandbox; remote backends go through make_sandbox (the
    [sandbox] guard fires here, before any network).
    """
    if backend == "local":
        return None
    return make_sandbox(backend)


def _run_trial_operation(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    operation: str,
    trial_id: str,
    stage: str,
    items_path: str,
    script_path: str,
    timeout_seconds: float,
    backend: str,
    plan_json: str,
    specs_json: str,
    materials_json: str,
    reproduce_script: str,
    decisions_json: str,
    num_drafts: int,
    max_debug_depth: int,
    debug_prob: float,
    max_steps: int,
    node_id: str,
    component: str,
    with_json: str,
    without_json: str,
) -> TrialToolOutput:
    """Dispatch one crucible_trial operation (kept out of the tool body)."""
    if operation == "status":
        if not trial_id:
            raise CrucibleError.trial_invalid("trial_id is required for operation='status'")
        status = trial.trial_status(conn, root, session_id, trial_id)
        return TrialToolOutput(
            operation="status",
            trial_id=status.trial_id,
            technique=status.technique,
            status=status.status,
            artifact_path=status.artifact_dir,
            nodes=len(status.nodes),
            result_json=status.result_json,
        )
    if operation == "exec-script":
        if not items_path or not script_path:
            raise CrucibleError.trial_invalid(
                "items_path and script_path are required for operation='exec-script'"
            )
        summary = trial.run_exec_script(
            conn,
            root,
            session_id,
            items_path,
            script_path,
            timeout_seconds=timeout_seconds,
            sandbox=_remote_sandbox(backend),  # type: ignore[arg-type]
        )
        return TrialToolOutput(
            operation="exec-script",
            trial_id=summary.trial_id,
            technique="exec-script",
            status="completed",
            artifact_path=summary.artifact_path,
            items_total=summary.items_total,
            processed=summary.processed,
            failed=summary.failed,
            timed_out=summary.timed_out,
            stdout_preview=summary.stdout_preview,
            stderr_preview=summary.stderr_preview,
        )
    if operation == "replicate":
        return _run_replicate_stage(
            conn,
            root,
            session_id,
            trial_id=trial_id,
            stage=stage,
            timeout_seconds=timeout_seconds,
            plan_json=plan_json,
            specs_json=specs_json,
            materials_json=materials_json,
            reproduce_script=reproduce_script,
        )
    if operation == "bfts":
        return _run_bfts_stage(
            conn,
            root,
            session_id,
            trial_id=trial_id,
            stage=stage,
            backend=backend,
            decisions_json=decisions_json,
            num_drafts=num_drafts,
            max_debug_depth=max_debug_depth,
            debug_prob=debug_prob,
            max_steps=max_steps,
            node_id=node_id,
            component=component,
            with_json=with_json,
            without_json=without_json,
        )
    raise CrucibleError.trial_invalid(f"unknown trial operation {operation!r}")


def _run_replicate_stage(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    trial_id: str,
    stage: str,
    timeout_seconds: float,
    plan_json: str,
    specs_json: str,
    materials_json: str,
    reproduce_script: str,
) -> TrialToolOutput:
    """Drive one replicate stage over caller-scripted inputs."""
    if stage == "plan":
        policy = trial.StaticReplicatePolicy(plan=_parse_plan(plan_json))
        new_trial_id = trial.replicate_plan(conn, root, session_id, {}, policy=policy)
        return TrialToolOutput(
            operation="replicate",
            trial_id=new_trial_id,
            technique="replicate",
            status="planned",
            artifact_path=f"trials/{new_trial_id}/plan.json",
        )
    if not trial_id:
        raise CrucibleError.trial_invalid(f"trial_id is required for replicate stage={stage!r}")
    if stage == "spec":
        policy = trial.StaticReplicatePolicy(specs=_parse_specs(specs_json))
        spec_paths = trial.replicate_spec(conn, root, session_id, trial_id, policy=policy)
        return TrialToolOutput(
            operation="replicate",
            trial_id=trial_id,
            technique="replicate",
            status="specified",
            artifact_path=spec_paths[0] if spec_paths else "",
            result_json=json.dumps({"spec_paths": spec_paths}, sort_keys=True),
        )
    if stage == "reproduce":
        materials = _parse_json_object(materials_json, "materials_json")
        policy = trial.StaticReplicatePolicy(
            materials={str(k): str(v) for k, v in materials.items()},
            reproduce_script=reproduce_script,
        )
        result = trial.replicate_reproduce(
            conn,
            root,
            session_id,
            trial_id,
            policy=policy,
            timeout_seconds=timeout_seconds,
        )
        return TrialToolOutput(
            operation="replicate",
            trial_id=result.trial_id,
            technique="replicate",
            status=result.status,
            classification=result.classification,
            artifact_path=result.artifact_path,
            stdout_preview=result.stdout_preview,
            stderr_preview=result.stderr_preview,
        )
    raise CrucibleError.trial_invalid(
        f"unknown replicate stage {stage!r}; expected plan|spec|reproduce"
    )


def _run_bfts_stage(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    trial_id: str,
    stage: str,
    backend: str,
    decisions_json: str,
    num_drafts: int,
    max_debug_depth: int,
    debug_prob: float,
    max_steps: int,
    node_id: str,
    component: str,
    with_json: str,
    without_json: str,
) -> TrialToolOutput:
    """Drive one bfts stage over caller-scripted decision queues."""
    if stage == "preliminary":
        drafts = [
            _metric_record(item, "decisions_json")
            for item in _parse_json_array(decisions_json, "decisions_json")
        ]
        policy = trial.QueueBFTSPolicy(drafts=drafts)
        new_trial_id = trial.bfts_preliminary(
            conn,
            root,
            session_id,
            num_drafts=num_drafts,
            policy=policy,
            sandbox=_remote_sandbox(backend),  # type: ignore[arg-type]
        )
        return TrialToolOutput(
            operation="bfts",
            trial_id=new_trial_id,
            technique="bfts",
            status="preliminary",
            artifact_path=f"trials/{new_trial_id}",
            nodes=num_drafts,
        )
    if not trial_id:
        raise CrucibleError.trial_invalid(f"trial_id is required for bfts stage={stage!r}")
    if stage == "tuning":
        debug_metrics = [
            _metric_record(item, "decisions_json")
            for item in _parse_json_array(decisions_json, "decisions_json")
        ]
        policy = trial.QueueBFTSPolicy(debug_metrics=debug_metrics)
        trial.bfts_tuning(
            conn,
            root,
            session_id,
            trial_id,
            max_debug_depth=max_debug_depth,
            debug_prob=debug_prob,
            policy=policy,
        )
        nodes = trial.list_trial_nodes(conn, session_id, trial_id)
        return TrialToolOutput(
            operation="bfts",
            trial_id=trial_id,
            technique="bfts",
            status="tuning",
            artifact_path=f"trials/{trial_id}",
            nodes=len(nodes),
        )
    if stage == "agenda":
        expansions = [
            [_metric_record(child, "decisions_json") for child in item]
            for item in _parse_json_array(decisions_json, "decisions_json")
            if isinstance(item, list)
        ]
        policy = trial.QueueBFTSPolicy(expansions=expansions)
        trial.bfts_agenda(conn, root, session_id, trial_id, max_steps=max_steps, policy=policy)
        nodes = trial.list_trial_nodes(conn, session_id, trial_id)
        return TrialToolOutput(
            operation="bfts",
            trial_id=trial_id,
            technique="bfts",
            status="agenda",
            artifact_path=f"trials/{trial_id}",
            nodes=len(nodes),
        )
    if stage == "ablation":
        if not node_id or not component:
            raise CrucibleError.trial_invalid(
                "node_id and component are required for bfts stage='ablation'"
            )
        with_metrics = _metric_record(_parse_json_object(with_json, "with_json"), "with_json")
        without_metrics = _metric_record(
            _parse_json_object(without_json, "without_json"), "without_json"
        )
        policy = trial.QueueBFTSPolicy(ablation=(with_metrics, without_metrics))
        result = trial.bfts_ablation(
            conn,
            root,
            session_id,
            trial_id,
            node_id=node_id,
            component=component,
            policy=policy,
        )
        return TrialToolOutput(
            operation="bfts",
            trial_id=result.trial_id,
            technique="bfts",
            status="completed",
            artifact_path=f"trials/{trial_id}",
            delta=result.delta,
        )
    raise CrucibleError.trial_invalid(
        f"unknown bfts stage {stage!r}; expected preliminary|tuning|agenda|ablation"
    )


def main() -> None:
    """Run the stdio server; never print anything to stdout."""
    server.run()


if __name__ == "__main__":
    main()
