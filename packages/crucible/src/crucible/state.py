"""Shared session/blackboard operations for the M5 CLI and MCP surfaces.

The schema was created in M1; this module is the single authored implementation
of the operations exposed by ``crucible state`` and ``crucible_session``.  All
writes use the same explicit ``BEGIN IMMEDIATE`` transaction contract as the
rest of the package.  Returned pointers are root- or session-relative POSIX
paths, never absolute host paths.
"""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from crucible import claims, db
from crucible.errors import CrucibleError
from crucible.paths import validate_session_id
from crucible.security import sha256_hex

EFFORT_TIERS: tuple[str, ...] = ("solo", "comparison", "broad")
EFFORT_AGENT_SCALING: dict[str, str] = {
    "solo": "1 agent",
    "comparison": "2-4 agents",
    "broad": "10+ agents",
}
NODE_STATUSES: tuple[str, ...] = ("pending", "running", "completed", "failed")


@dataclass(frozen=True)
class SessionInfo:
    """One session row plus stable disk pointers."""

    session_id: str
    objective: str
    status: str
    session_dir: str
    state_db: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class NodeInfo:
    """One research DAG node, including its four-part worker brief."""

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


@dataclass(frozen=True)
class GapInfo:
    """One FIFO gap-queue entry."""

    gap_id: str
    session_id: str
    node_id: str
    description: str
    status: str
    created_at: str
    claimed_at: str | None
    closed_at: str | None


@dataclass(frozen=True)
class CompressionInfo:
    """One RE-TRAC three-facet compression generation."""

    compression_id: str
    session_id: str
    node_id: str
    conclusions: list[str]
    verified_provenance: list[str]
    pruned_dead_end_queries: list[str]
    created_at: str


def _pointer(root: Path, session_id: str, *parts: str) -> str:
    del root  # the pointer is intentionally relative; root is accepted for API symmetry
    return PurePosixPath(".crucible", "sessions", session_id, *parts).as_posix()


def _session_info(row: sqlite3.Row, root: Path) -> SessionInfo:
    session_id = str(row["session_id"])
    return SessionInfo(
        session_id=session_id,
        objective=str(row["objective"]),
        status=str(row["status"]),
        session_dir=_pointer(root, session_id),
        state_db=_pointer(root, session_id, "state.db"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _get_session_row(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    validate_session_id(session_id)
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    if row is None:
        raise CrucibleError.session_invalid(
            f"unknown session id {session_id!r}; run state init first"
        )
    return row


def init_session(
    conn: sqlite3.Connection, root: Path, session_id: str, objective: str = ""
) -> SessionInfo:
    """Explicitly provision a session and set its objective/status.

    This is the ONLY session-creation path at the module level (M5b): the
    original creation timestamp and operator-edited layout files are
    preserved, re-initialization updates the objective, reactivates the
    session, and refreshes ``updated_at``. Every other operation requires an
    existing session row and fails closed with ``CRUCIBLE_SESSION_INVALID``
    naming the id when it is missing.
    """
    validate_session_id(session_id)
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO sessions (session_id, root, objective, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'active', ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET objective = excluded.objective, "
            "status = 'active', updated_at = excluded.updated_at",
            (session_id, str(root), objective, now, now),
        )
    return _session_info(_get_session_row(conn, session_id), root)


def session_status(conn: sqlite3.Connection, root: Path, session_id: str) -> dict[str, Any]:
    """Inspect one session, its layout, and compact blackboard counts."""
    row = _get_session_row(conn, session_id)
    info = _session_info(row, root)
    counts = {
        "dag_nodes": _count(conn, "dag_nodes", session_id),
        "sources": _count(conn, "sources", session_id),
        "claims": _count(conn, "claims", session_id),
        "gaps": _count(conn, "gaps", session_id),
        "compressions": _count(conn, "compressions", session_id),
        "trials": _count(conn, "trials", session_id),
    }
    nodes = [
        _node_from_row(item)
        for item in conn.execute(
            "SELECT * FROM dag_nodes WHERE session_id = ? ORDER BY created_at, node_id",
            (session_id,),
        ).fetchall()
    ]
    gaps = [
        _gap_from_row(item)
        for item in conn.execute(
            "SELECT * FROM gaps WHERE session_id = ? ORDER BY created_at, rowid", (session_id,)
        ).fetchall()
    ]
    compressions = [
        _compression_from_row(item)
        for item in conn.execute(
            "SELECT * FROM compressions WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
    ]
    return {
        "session": info,
        "counts": counts,
        "nodes": nodes,
        "gaps": gaps,
        "compressions": compressions,
        "layout": {
            "plan_md": _pointer(root, session_id, "plan.md"),
            "todo_md": _pointer(root, session_id, "todo.md"),
            "checklist_md": _pointer(root, session_id, "checklist.md"),
            "traces_jsonl": _pointer(root, session_id, "traces.jsonl"),
            "findings": _pointer(root, session_id, "findings"),
            "corpus": _pointer(root, session_id, "corpus"),
            "trials": _pointer(root, session_id, "trials"),
            "logs": _pointer(root, session_id, "logs"),
        },
    }


def _count(conn: sqlite3.Connection, table: str, session_id: str) -> int:
    # Table names are fixed internal constants, never caller input.
    assert table in {"dag_nodes", "sources", "claims", "gaps", "compressions", "trials"}
    row = conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE session_id = ?", (session_id,)
    ).fetchone()
    return int(row[0])


def list_sessions(root: Path) -> list[SessionInfo]:
    """List existing session directories without creating or migrating state."""
    directory = db.state_dir(root) / "sessions"
    if not directory.is_dir():
        return []
    result: list[SessionInfo] = []
    for layout in sorted(directory.iterdir(), key=lambda path: path.name):
        if not layout.is_dir():
            continue
        try:
            validate_session_id(layout.name)
        except CrucibleError:
            continue
        path = layout / db.DB_FILENAME
        if not path.is_file():
            continue
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (layout.name,)
            ).fetchone()
            if row is not None:
                result.append(_session_info(row, root))
        except sqlite3.Error:
            # A corrupt/unreadable session is omitted from the compact listing;
            # direct status on that id still fails closed with a domain error.
            continue
        finally:
            if conn is not None:
                conn.close()
    return result


def _validate_node_id(node_id: str) -> str:
    try:
        return validate_session_id(node_id)
    except CrucibleError as exc:
        raise CrucibleError.session_invalid(f"invalid node id {node_id!r}: {exc.message}") from exc


def _string_list(values: list[str] | tuple[str, ...], label: str) -> list[str]:
    if any(not value.strip() for value in values):
        raise CrucibleError.session_invalid(f"{label} entries must not be blank")
    return [value.strip() for value in values]


def _validate_reliability(value: float | None) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise CrucibleError.session_invalid("reliability_score must be within 0.0..1.0")
    return value


def _node_from_row(row: sqlite3.Row) -> NodeInfo:
    tier = str(row["effort_tier"])
    return NodeInfo(
        node_id=str(row["node_id"]),
        session_id=str(row["session_id"]),
        parent_ids=[str(value) for value in json.loads(str(row["parent_ids"]))],
        objective=str(row["objective"]),
        negative_boundaries=[str(value) for value in json.loads(str(row["negative_boundaries"]))],
        sufficiency_criteria=[str(value) for value in json.loads(str(row["sufficiency_criteria"]))],
        effort_tier=tier,
        effort_agents=EFFORT_AGENT_SCALING.get(tier, "unknown"),
        status=str(row["status"]),
        reliability_score=(
            float(row["reliability_score"]) if row["reliability_score"] is not None else None
        ),
        brief_task=str(row["brief_task"]),
        brief_context=str(row["brief_context"]),
        brief_constraints=str(row["brief_constraints"]),
        brief_deliverable=str(row["brief_deliverable"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _get_node(conn: sqlite3.Connection, session_id: str, node_id: str) -> sqlite3.Row:
    _validate_node_id(node_id)
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM dag_nodes WHERE session_id = ? AND node_id = ?", (session_id, node_id)
    ).fetchone()
    if row is None:
        raise CrucibleError.session_invalid(
            f"unknown node id {node_id!r} in session {session_id!r}"
        )
    return row


def add_node(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    node_id: str,
    objective: str,
    parent_ids: list[str] | tuple[str, ...] = (),
    negative_boundaries: list[str] | tuple[str, ...] = (),
    sufficiency_criteria: list[str] | tuple[str, ...] = (),
    effort_tier: str = "solo",
    brief_task: str = "",
    brief_context: str = "",
    brief_constraints: str = "",
    brief_deliverable: str = "",
    reliability_score: float | None = None,
) -> NodeInfo:
    """Add a DAG node with effort, sufficiency predicates, and a 4-part brief.

    The public brief aliases map onto the schema's original columns as follows:
    objective -> ``brief_task``, allowed tools/sources -> ``brief_context``,
    negative boundaries -> ``brief_constraints``, and output format ->
    ``brief_deliverable``.  The same values remain available under their
    original column names for M1-M4 compatibility.
    """
    del root  # accepted for API symmetry; the session must already exist
    validate_session_id(session_id)
    _validate_node_id(node_id)
    if not objective.strip():
        raise CrucibleError.session_invalid("node objective must not be blank")
    if effort_tier not in EFFORT_TIERS:
        raise CrucibleError.session_invalid(
            f"effort_tier {effort_tier!r} must be one of {EFFORT_TIERS}"
        )
    parents = [_validate_node_id(value) for value in parent_ids]
    if node_id in parents:
        raise CrucibleError.session_invalid("a node cannot be its own parent")
    boundaries = _string_list(list(negative_boundaries), "negative_boundaries")
    criteria = _string_list(list(sufficiency_criteria), "sufficiency_criteria")
    score = _validate_reliability(reliability_score)
    task = brief_task.strip() or objective.strip()
    context = brief_context.strip()
    constraints = brief_constraints.strip() or "; ".join(boundaries)
    deliverable = brief_deliverable.strip() or f"findings/{node_id}.md"
    now = db.utcnow_iso()
    _get_session_row(conn, session_id)
    try:
        with db.write_transaction(conn):
            for parent in parents:
                _get_node(conn, session_id, parent)
            conn.execute(
                "INSERT INTO dag_nodes (node_id, session_id, parent_ids, objective, "
                "negative_boundaries, sufficiency_criteria, effort_tier, status, "
                "reliability_score, brief_task, brief_context, brief_constraints, "
                "brief_deliverable, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, "
                "'pending', ?, ?, ?, ?, ?, ?, ?)",
                (
                    node_id,
                    session_id,
                    json.dumps(parents),
                    objective,
                    json.dumps(boundaries),
                    json.dumps(criteria),
                    effort_tier,
                    score,
                    task,
                    context,
                    constraints,
                    deliverable,
                    now,
                    now,
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise CrucibleError.session_invalid(f"could not add node {node_id!r}: {exc}") from exc
    return _node_from_row(_get_node(conn, session_id, node_id))


def complete_node(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    node_id: str,
    *,
    reliability_score: float | None = None,
) -> NodeInfo:
    """Mark a node completed and optionally record its QueryDoc reliability."""
    del root
    _get_session_row(conn, session_id)
    _get_node(conn, session_id, node_id)
    score = _validate_reliability(reliability_score)
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        conn.execute(
            "UPDATE dag_nodes SET status = 'completed', reliability_score = "
            "COALESCE(?, reliability_score), updated_at = ? WHERE session_id = ? AND node_id = ?",
            (score, now, session_id, node_id),
        )
    return _node_from_row(_get_node(conn, session_id, node_id))


def _gap_from_row(row: sqlite3.Row) -> GapInfo:
    return GapInfo(
        gap_id=str(row["gap_id"]),
        session_id=str(row["session_id"]),
        node_id=str(row["node_id"] or ""),
        description=str(row["description"]),
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        claimed_at=str(row["claimed_at"]) if row["claimed_at"] is not None else None,
        closed_at=str(row["closed_at"]) if row["closed_at"] is not None else None,
    )


def push_gap(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    node_id: str = "",
    description: str,
) -> GapInfo:
    """Push one gap onto the session's FIFO queue."""
    del root  # accepted for API symmetry; the session must already exist
    validate_session_id(session_id)
    if not description.strip():
        raise CrucibleError.session_invalid("gap description must not be blank")
    if node_id:
        _validate_node_id(node_id)
    _get_session_row(conn, session_id)
    now = db.utcnow_iso()
    gap_id = f"gap-{uuid.uuid4().hex[:16]}"
    with db.write_transaction(conn):
        if node_id:
            _get_node(conn, session_id, node_id)
        conn.execute(
            "INSERT INTO gaps (gap_id, session_id, node_id, description, status, created_at) "
            "VALUES (?, ?, ?, ?, 'open', ?)",
            (gap_id, session_id, node_id, description, now),
        )
    row = conn.execute("SELECT * FROM gaps WHERE gap_id = ?", (gap_id,)).fetchone()
    assert row is not None
    return _gap_from_row(row)


def pop_gap(conn: sqlite3.Connection, root: Path, session_id: str) -> GapInfo | None:
    """Claim the oldest open gap atomically; return ``None`` when drained.

    ``claimed_at`` records the rotation lease.  A worker can finish the gap by
    calling :func:`close_gap`; an empty queue is a successful structured result,
    not an exceptional condition.
    """
    del root
    _get_session_row(conn, session_id)
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        row = conn.execute(
            "SELECT * FROM gaps WHERE session_id = ? AND status = 'open' "
            "ORDER BY created_at ASC, rowid ASC LIMIT 1",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        gap_id = str(row["gap_id"])
        conn.execute(
            "UPDATE gaps SET status = 'claimed', claimed_at = ? "
            "WHERE gap_id = ? AND status = 'open'",
            (now, gap_id),
        )
    claimed = conn.execute("SELECT * FROM gaps WHERE gap_id = ?", (gap_id,)).fetchone()
    assert claimed is not None
    return _gap_from_row(claimed)


def close_gap(conn: sqlite3.Connection, session_id: str, gap_id: str) -> GapInfo:
    """Close a claimed gap (the completion half of FIFO rotation)."""
    _get_session_row(conn, session_id)
    row = conn.execute(
        "SELECT * FROM gaps WHERE session_id = ? AND gap_id = ?", (session_id, gap_id)
    ).fetchone()
    if row is None:
        raise CrucibleError.session_invalid(f"unknown gap id {gap_id!r}")
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        conn.execute(
            "UPDATE gaps SET status = 'closed', closed_at = ? WHERE gap_id = ?", (now, gap_id)
        )
    closed = conn.execute("SELECT * FROM gaps WHERE gap_id = ?", (gap_id,)).fetchone()
    assert closed is not None
    return _gap_from_row(closed)


def _compression_from_row(row: sqlite3.Row) -> CompressionInfo:
    return CompressionInfo(
        compression_id=str(row["compression_id"]),
        session_id=str(row["session_id"]),
        node_id=str(row["node_id"]),
        conclusions=[str(value) for value in json.loads(str(row["conclusions"]))],
        verified_provenance=[str(value) for value in json.loads(str(row["verified_provenance"]))],
        pruned_dead_end_queries=[
            str(value) for value in json.loads(str(row["pruned_dead_end_queries"]))
        ],
        created_at=str(row["created_at"]),
    )


def compress_node(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    node_id: str,
    conclusions: list[str] | tuple[str, ...],
    verified_provenance: list[str] | tuple[str, ...],
    pruned_dead_end_queries: list[str] | tuple[str, ...],
) -> CompressionInfo:
    """Persist one RE-TRAC compression with all three facets intact."""
    del root
    _get_session_row(conn, session_id)
    _get_node(conn, session_id, node_id)
    facets = (
        _string_list(list(conclusions), "conclusions"),
        _string_list(list(verified_provenance), "verified_provenance"),
        _string_list(list(pruned_dead_end_queries), "pruned_dead_end_queries"),
    )
    compression_id = f"cmp-{uuid.uuid4().hex[:16]}"
    now = db.utcnow_iso()
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO compressions (compression_id, session_id, node_id, conclusions, "
            "verified_provenance, pruned_dead_end_queries, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                compression_id,
                session_id,
                node_id,
                json.dumps(facets[0]),
                json.dumps(facets[1]),
                json.dumps(facets[2]),
                now,
            ),
        )
    row = conn.execute(
        "SELECT * FROM compressions WHERE compression_id = ?", (compression_id,)
    ).fetchone()
    assert row is not None
    return _compression_from_row(row)


def adjudicate_aspects(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    aspect_tag: str = "",
    reference: datetime | None = None,
) -> list[dict[str, Any]]:
    """Score aspects with Psi and upsert one compact conflict row per aspect.

    Supported/Refuted verdicts resolve the conflict row; Contested verdicts
    stay open.  The verdict itself is returned for either case — ties are never
    converted into synthetic consensus or an exceptional control flow.
    """
    del root
    _get_session_row(conn, session_id)
    instant = reference if reference is not None else datetime.fromisoformat(db.utcnow_iso())
    if aspect_tag.strip():
        verdicts = [
            claims.score_aspect(
                aspect_tag.strip(),
                claims.load_aspect_evidence(conn, session_id, aspect_tag.strip()),
                instant,
            )
        ]
    else:
        verdicts = claims.score_session_aspects(conn, session_id, instant)
    output: list[dict[str, Any]] = []
    for verdict in verdicts:
        evidence = claims.load_aspect_evidence(conn, session_id, verdict.aspect_tag)
        claim_ids = sorted(item.claim_id for item in evidence)
        conflict_id = f"cfl-{sha256_hex(session_id + chr(10) + verdict.aspect_tag)[:16]}"
        now = db.utcnow_iso()
        status = "open" if verdict.label == "Contested" else "resolved"
        detail = {
            "support_score": verdict.support_score,
            "refute_score": verdict.refute_score,
            "supporting": verdict.supporting,
            "refuting": verdict.refuting,
            "neutral": verdict.neutral,
            "support_lineages": verdict.support_lineages,
            "refute_lineages": verdict.refute_lineages,
        }
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO conflicts (conflict_id, session_id, aspect_tag, claim_ids, status, "
                "psi_score, label, detail_json, created_at, resolved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(conflict_id) DO UPDATE SET claim_ids = excluded.claim_ids, "
                "status = excluded.status, psi_score = excluded.psi_score, label = excluded.label, "
                "detail_json = excluded.detail_json, resolved_at = excluded.resolved_at",
                (
                    conflict_id,
                    session_id,
                    verdict.aspect_tag,
                    json.dumps(claim_ids),
                    status,
                    verdict.psi,
                    verdict.label,
                    json.dumps(detail, sort_keys=True),
                    now,
                    None if status == "open" else now,
                ),
            )
        output.append(
            {
                "conflict_id": conflict_id,
                "aspect_tag": verdict.aspect_tag,
                "psi": verdict.psi,
                "label": verdict.label,
                "support_score": verdict.support_score,
                "refute_score": verdict.refute_score,
                "supporting": verdict.supporting,
                "refuting": verdict.refuting,
                "neutral": verdict.neutral,
                "support_lineages": verdict.support_lineages,
                "refute_lineages": verdict.refute_lineages,
                "claim_ids": claim_ids,
                "status": status,
            }
        )
    return output


__all__ = [
    "EFFORT_AGENT_SCALING",
    "EFFORT_TIERS",
    "NODE_STATUSES",
    "CompressionInfo",
    "GapInfo",
    "NodeInfo",
    "SessionInfo",
    "add_node",
    "adjudicate_aspects",
    "close_gap",
    "complete_node",
    "compress_node",
    "init_session",
    "list_sessions",
    "pop_gap",
    "push_gap",
    "session_status",
]
