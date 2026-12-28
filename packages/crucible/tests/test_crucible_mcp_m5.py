"""M5 stdio tests for the formerly stubbed session and claim tools."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from crucible import db
from crucible.sources import SourceInput, register_sources
from test_crucible_mcp_contract import McpClient, init_session, initialize


@pytest.fixture()
def mcp_client(tmp_path: Path) -> Any:
    env = dict(os.environ)
    env["CRUCIBLE_ROOT"] = str(tmp_path)
    client = McpClient.launch(cwd=tmp_path, env=env)
    try:
        yield client
    finally:
        if client.process.poll() is None:
            client.process.kill()


def call_tool(client: McpClient, request_id: int, name: str, arguments: dict[str, Any]) -> Any:
    client.send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    return client.recv(request_id, timeout=120)["result"]


def text(result: Any) -> str:
    return "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )


def structured(result: Any) -> dict[str, Any]:
    value = result.get("structuredContent")
    assert isinstance(value, dict), text(result)
    return value


def test_session_tool_real_dag_gap_and_compression_actions(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    initialize(mcp_client)
    initialized = call_tool(
        mcp_client,
        1,
        "crucible_session",
        {"session_id": "s1", "action": "init", "objective": "research"},
    )
    assert initialized.get("isError") is not True, text(initialized)
    initialized_summary = structured(initialized)
    assert initialized_summary["session_id"] == "s1"
    assert initialized_summary["created_at"]
    assert initialized_summary["updated_at"]

    added = call_tool(
        mcp_client,
        2,
        "crucible_session",
        {
            "session_id": "s1",
            "action": "node-add",
            "node_id": "n1",
            "objective": "investigate",
            "effort_tier": "solo",
            "sufficiency_criteria": ["one cited source"],
            "brief_task": "investigate",
            "brief_context": "search only",
            "brief_constraints": "no unsourced claims",
            "brief_deliverable": "findings/n1.md",
        },
    )
    assert added.get("isError") is not True, text(added)
    assert structured(added)["node_id"] == "n1"

    completed = call_tool(
        mcp_client,
        3,
        "crucible_session",
        {
            "session_id": "s1",
            "action": "node-complete",
            "node_id": "n1",
            "reliability_score": 0.8,
        },
    )
    assert completed.get("isError") is not True, text(completed)
    assert structured(completed)["status"] == "completed"

    for request_id, description in ((4, "gap one"), (5, "gap two")):
        pushed = call_tool(
            mcp_client,
            request_id,
            "crucible_session",
            {
                "session_id": "s1",
                "action": "gap-push",
                "node_id": "n1",
                "description": description,
            },
        )
        assert pushed.get("isError") is not True, text(pushed)
    popped = call_tool(mcp_client, 6, "crucible_session", {"session_id": "s1", "action": "gap-pop"})
    assert popped.get("isError") is not True, text(popped)
    assert structured(popped)["gap"]["description"] == "gap one"
    second = call_tool(mcp_client, 8, "crucible_session", {"session_id": "s1", "action": "gap-pop"})
    assert structured(second)["gap"]["description"] == "gap two"
    drained = call_tool(
        mcp_client, 9, "crucible_session", {"session_id": "s1", "action": "gap-pop"}
    )
    assert structured(drained)["empty"] is True
    assert structured(drained)["gap"] is None

    compressed = call_tool(
        mcp_client,
        10,
        "crucible_session",
        {
            "session_id": "s1",
            "action": "compress",
            "node_id": "n1",
            "conclusions": ["done"],
            "verified_provenance": ["src-1"],
            "pruned_dead_end_queries": ["old"],
        },
    )
    assert compressed.get("isError") is not True, text(compressed)
    assert structured(compressed)["compression_id"].startswith("cmp-")

    inspected = call_tool(
        mcp_client, 11, "crucible_session", {"session_id": "s1", "action": "status"}
    )
    assert inspected.get("isError") is not True, text(inspected)
    inspected_summary = structured(inspected)
    assert inspected_summary["counts"]["dag_nodes"] == 1
    assert inspected_summary["created_at"] == initialized_summary["created_at"]
    assert inspected_summary["updated_at"]


def test_claim_tool_real_batch_adjudicate_and_read_only_audit(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        source_id = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://example.com/x", url="https://example.com/x")],
        )[0]
    finally:
        conn.close()
    initialize(mcp_client)
    added = call_tool(
        mcp_client,
        10,
        "crucible_claim",
        {
            "session_id": "s1",
            "action": "add",
            "claims_json": json.dumps(
                [
                    {
                        "claim_id": "c1",
                        "source_id": source_id,
                        "quote": "quote one",
                        "stance": "supports",
                        "aspect_tag": "aspect",
                        "locator": "https://example.com/x",
                    }
                ]
            ),
        },
    )
    assert added.get("isError") is not True, text(added)
    assert structured(added)["claim_ids"] == ["c1"]

    adjudicated = call_tool(
        mcp_client,
        11,
        "crucible_claim",
        {"session_id": "s1", "action": "adjudicate", "aspect_tag": "aspect"},
    )
    assert adjudicated.get("isError") is not True, text(adjudicated)
    assert structured(adjudicated)["verdicts"][0]["label"] in {
        "Supported",
        "Contested",
        "Refuted",
    }

    audited = call_tool(
        mcp_client,
        12,
        "crucible_claim",
        {
            "session_id": "s1",
            "action": "verify-report",
            "report_text": "Evidence [claim:c1@https://example.com/x].",
        },
    )
    assert audited.get("isError") is not True, text(audited)
    assert structured(audited)["ok"] is True
    conn = db.connect_session(tmp_path, "s1")
    try:
        assert int(conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]) == 1
    finally:
        conn.close()


def test_session_and_claim_domain_failures_are_tool_errors(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    # M5b: init s1 so the claim add reaches its domain check (unknown source);
    # an unknown session now fails earlier with CRUCIBLE_SESSION_INVALID.
    init_session(mcp_client, 90)
    bad_session = call_tool(
        mcp_client,
        20,
        "crucible_session",
        {"session_id": "../bad", "action": "init"},
    )
    assert bad_session["isError"] is True
    assert "CRUCIBLE_SESSION_INVALID" in text(bad_session)
    assert "Traceback" not in text(bad_session)
    bad_claim = call_tool(
        mcp_client,
        21,
        "crucible_claim",
        {
            "session_id": "s1",
            "action": "add",
            "claim_id": "c1",
            "source_id": "missing",
            "quote": "q",
            "aspect_tag": "a",
        },
    )
    assert bad_claim["isError"] is True
    assert "CRUCIBLE_CLAIM_INVALID" in text(bad_claim)
    assert "CRUCIBLE_NOT_IMPLEMENTED" not in text(bad_claim)
