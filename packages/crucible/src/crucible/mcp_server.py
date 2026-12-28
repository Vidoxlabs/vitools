"""The ``crucible-mcp`` stdio MCP server (M1 foundation).

Exposes EXACTLY the 8 tools declared in packages/crucible/vitool.toml
(``crucible_doctor``, ``crucible_session``, ``crucible_search``,
``crucible_fetch``, ``crucible_enrich``, ``crucible_corpus``,
``crucible_claim``, ``crucible_trial``) on
``MCPServer(name="crucible", version=__version__)``, mirroring the
yt-md/visceral mcp_server.py pattern: tools registered with
``ToolAnnotations``, pydantic-annotated compact inputs, domain failures
raised as ``ToolError`` with the error code CONTAINED in the text, and ALL
logging to ``sys.stderr`` (nothing but JSON-RPC frames on stdout).

M1 stub strategy: ``crucible_doctor`` is REAL (offline, non-mutating
environment report); the other seven tools are registered with their final
compact input models but their bodies raise ``CRUCIBLE_NOT_IMPLEMENTED``
(exit-3 domain error mapped to ``ToolError``) until M2-M4 wire them. This
keeps CI green from the moment the manifest registers crucible: smoke and
the release dry-run rehearse initialize -> tools/list with exact tool
parity.

Every input and output schema stays <= :data:`MAX_SCHEMA_BYTES` (16 KiB,
owner-mandated budget; asserted by the stdio contract test).
"""

from __future__ import annotations

import logging
import sys
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from crucible import __version__
from crucible.doctor import DoctorReport, run_doctor
from crucible.errors import CrucibleError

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
    """The M1 stub failure for a milestone-gated tool."""
    return _tool_error(CrucibleError.not_implemented(f"{tool} is not implemented in M1"))


@server.tool(
    name="crucible_doctor",
    description=(
        "Run the offline environment checks (python >= 3.12, sqlite3 WAL, "
        "resolvable session root, non-mutating state-dir writability probe, "
        "mcp/pydantic/yaml/httpx importable, git on PATH) and return the "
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
        "Not implemented in M1: raises CRUCIBLE_NOT_IMPLEMENTED."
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
    """Milestone-gated stub (M2 wires the body)."""
    raise _not_implemented("crucible_session")


@server.tool(
    name="crucible_search",
    description=(
        "Multi-provider evidence search across the configured retrieval "
        "providers. Not implemented in M1: raises CRUCIBLE_NOT_IMPLEMENTED."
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
    limit: Annotated[int, Field(description="Maximum results to return.")] = 10,
) -> dict[str, str]:
    """Milestone-gated stub (M2 wires the body)."""
    raise _not_implemented("crucible_search")


@server.tool(
    name="crucible_fetch",
    description=(
        "Fetch and extract one source into the session corpus. Not "
        "implemented in M1: raises CRUCIBLE_NOT_IMPLEMENTED."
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
    url: Annotated[str, Field(min_length=1, description="Source URL or DOI to fetch.")],
) -> dict[str, str]:
    """Milestone-gated stub (M2 wires the body)."""
    raise _not_implemented("crucible_fetch")


@server.tool(
    name="crucible_enrich",
    description=(
        "Enrich a stored source with citation counts, authority tier, and "
        "publication metadata. Not implemented in M1: raises "
        "CRUCIBLE_NOT_IMPLEMENTED."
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
    source_id: Annotated[str, Field(min_length=1, description="Stored source id.")],
) -> dict[str, str]:
    """Milestone-gated stub (M2 wires the body)."""
    raise _not_implemented("crucible_enrich")


@server.tool(
    name="crucible_corpus",
    description=(
        "Query the local A-RAG corpus (add/query/stats). Not implemented in "
        "M1: raises CRUCIBLE_NOT_IMPLEMENTED (vectors extra lands in M3)."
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
        "Log an atomic evidence claim against the ledger. Not implemented in "
        "M1 over MCP (the Python API crucible.claims.log_claims exists): "
        "raises CRUCIBLE_NOT_IMPLEMENTED."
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
    """Milestone-gated stub (M2 wires the MCP body)."""
    raise _not_implemented("crucible_claim")


@server.tool(
    name="crucible_trial",
    description=(
        "Run a sandboxed technique trial against the corpus. Not implemented "
        "in M1: raises CRUCIBLE_NOT_IMPLEMENTED (sandbox extra lands in M4)."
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
