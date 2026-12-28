"""MCP contract tests for the M2-wired tools (search/fetch/enrich real).

Spawns ``python -m crucible.mcp_server`` with a SCRUBBED environment (no
provider credentials, CRUCIBLE_ROOT pointed at tmp_path so any session
state lands in the temp dir, never the checkout) and proves: the three
real tools fail with clean domain errors (never tracebacks, never
CRUCIBLE_NOT_IMPLEMENTED) when unconfigured/invalid; the M5 session/claim
tools return their real domain codes; and the input/output schemas stay well
under the 16 KiB budget. Fully offline. M5b: every tool call on an existing
session initializes it first over stdio (init is the only creation path).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from test_crucible_mcp_contract import MAX_SCHEMA_BYTES, McpClient, init_session, initialize

SCRUBBED_ENV_VARS = (
    "PARALLEL_API_KEY",
    "EXA_API_KEY",
    "BRAVE_API_KEY",
    "JINA_API_KEY",
    "FIRECRAWL_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
    "OPENALEX_API_KEY",
    "CRUCIBLE_SEARXNG_URL",
)

REAL_TOOLS = ("crucible_search", "crucible_fetch", "crucible_enrich", "crucible_corpus")
# M5 wires the final two tools; all eight are real now.
M5_TOOLS = ("crucible_session", "crucible_claim")


@pytest.fixture()
def mcp_client(tmp_path: Path) -> Any:
    env = {key: value for key, value in os.environ.items() if key not in SCRUBBED_ENV_VARS}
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
    response = client.recv(request_id, timeout=120)
    return response["result"]


def result_text(result: Any) -> str:
    return "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )


def test_search_unconfigured_is_clean_domain_error(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    init_session(mcp_client, 90)  # M5b: existing session required
    result = call_tool(mcp_client, 10, "crucible_search", {"session_id": "s1", "query": "q"})
    assert result["isError"] is True
    text = result_text(result)
    assert "CRUCIBLE_PROVIDER_NOT_CONFIGURED" in text
    assert "CRUCIBLE_NOT_IMPLEMENTED" not in text
    assert "Remediation:" in text
    assert "Traceback" not in text


def test_fetch_invalid_url_is_clean_domain_error(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    init_session(mcp_client, 91)  # M5b: existing session required
    result = call_tool(mcp_client, 11, "crucible_fetch", {"session_id": "s1", "url": "not-a-url"})
    assert result["isError"] is True
    text = result_text(result)
    assert "CRUCIBLE_INPUT_INVALID" in text
    assert "Traceback" not in text


def test_enrich_without_seed_is_clean_domain_error(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    init_session(mcp_client, 92)  # M5b: existing session required
    result = call_tool(mcp_client, 12, "crucible_enrich", {"session_id": "s1", "mode": "snowball"})
    assert result["isError"] is True
    assert "CRUCIBLE_INPUT_INVALID" in result_text(result)
    result = call_tool(mcp_client, 13, "crucible_enrich", {"session_id": "s1", "mode": "ingest-yt"})
    assert result["isError"] is True
    assert "CRUCIBLE_INPUT_INVALID" in result_text(result)


def test_enrich_unknown_source_is_clean_domain_error(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    init_session(mcp_client, 93)  # M5b: existing session required
    result = call_tool(
        mcp_client,
        14,
        "crucible_enrich",
        {"session_id": "s1", "mode": "snowball", "source_id": "src-unknown"},
    )
    assert result["isError"] is True
    assert "CRUCIBLE_INPUT_INVALID" in result_text(result)


def test_m5_tools_are_real_and_fail_with_domain_codes(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    # M5b: init s1 so the claim add reaches its domain check (unknown source);
    # the "../bad" session id is rejected by validation either way.
    init_session(mcp_client, 94)
    calls = {
        "crucible_session": {"session_id": "../bad", "action": "status"},
        "crucible_claim": {
            "session_id": "s1",
            "action": "add",
            "claim_id": "c1",
            "source_id": "src-x",
            "quote": "q",
            "aspect_tag": "aspect",
        },
    }
    expected = {
        "crucible_session": "CRUCIBLE_SESSION_INVALID",
        "crucible_claim": "CRUCIBLE_CLAIM_INVALID",
    }
    for index, name in enumerate(M5_TOOLS):
        result = call_tool(mcp_client, 20 + index, name, calls[name])
        assert result["isError"] is True, name
        assert expected[name] in result_text(result), name
        assert "CRUCIBLE_NOT_IMPLEMENTED" not in result_text(result), name


def test_real_tool_schemas_well_under_budget(mcp_client: McpClient) -> None:
    """The new real input/output models stay WELL under 16 KiB."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 30, "method": "tools/list", "params": {}})
    response = mcp_client.recv(30)
    tools = {tool["name"]: tool for tool in response["result"]["tools"]}
    for name in REAL_TOOLS:
        tool = tools[name]
        input_size = len(json.dumps(tool.get("inputSchema", {})))
        output_size = len(json.dumps(tool.get("outputSchema", {})))
        assert input_size <= MAX_SCHEMA_BYTES, (name, input_size)
        assert output_size <= MAX_SCHEMA_BYTES, (name, output_size)
        assert input_size <= 8192, (name, input_size)  # well under, not just under
        assert output_size <= 8192, (name, output_size)


def test_no_state_leaks_into_checkout(mcp_client: McpClient, tmp_path: Path) -> None:
    """State created by real-tool calls lands under CRUCIBLE_ROOT (tmp_path)."""
    initialize(mcp_client)
    init_session(mcp_client, 95)  # M5b: init creates the session under the root
    call_tool(mcp_client, 40, "crucible_search", {"session_id": "s1", "query": "q"})
    # Session state may exist under the temp root, never in the repo checkout.
    assert not (Path(__file__).resolve().parents[3] / ".crucible").exists()
