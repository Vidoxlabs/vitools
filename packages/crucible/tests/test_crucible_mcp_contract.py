"""Live MCP contract tests over a real stdio subprocess (M1).

Spawns ``python -m crucible.mcp_server`` and speaks newline-delimited
JSON-RPC (stdin=PIPE is intentional and documented: it is the MCP stdio
transport): initialize (with version check), tools/list (EXACTLY the 8
manifest tools, annotations present, every input+output schema strictly
< 16 KiB), a crucible_doctor call (structured report), a real domain-error
call (isError true with its stable CRUCIBLE code in the text), and a
zero-stray-stdout-bytes assertion with a clean exit on stdin close. Fully
offline; timeouts everywhere. Mirrors packages/visceral's
test_visceral_mcp_contract.py.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

PROTOCOL_VERSION = "2025-06-18"
STARTUP_TIMEOUT_SECONDS = 60
MAX_SCHEMA_BYTES = 16384

EXPECTED_TOOLS = sorted(
    [
        "crucible_doctor",
        "crucible_session",
        "crucible_search",
        "crucible_fetch",
        "crucible_enrich",
        "crucible_corpus",
        "crucible_claim",
        "crucible_trial",
    ]
)


class McpClient:
    """Minimal newline-delimited JSON-RPC stdio client for tests.

    A daemon thread pumps stdout lines into a queue so reads work on every
    platform (``selectors`` does not support pipes on Windows).
    """

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self.raw_stdout = bytearray()
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._pump = threading.Thread(target=self._pump_stdout, daemon=True)
        self._pump.start()

    def _pump_stdout(self) -> None:
        assert self.process.stdout is not None
        while True:
            line = self.process.stdout.readline()
            if not line:
                return
            self.raw_stdout += line
            self._lines.put(line)

    @classmethod
    def launch(cls, cwd: object = None, env: dict[str, str] | None = None) -> McpClient:
        proc = subprocess.Popen(
            [sys.executable, "-m", "crucible.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        return cls(proc)

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def recv(self, request_id: int, timeout: float = STARTUP_TIMEOUT_SECONDS) -> dict[str, Any]:
        """Read lines until the response with the matching id arrives."""
        while True:
            try:
                line = self._lines.get(timeout=timeout)
            except queue.Empty:
                raise TimeoutError(f"no response for id {request_id} within {timeout}s") from None
            message = json.loads(line.decode("utf-8"))
            if message.get("id") == request_id:
                return message

    def close(self) -> tuple[int, bytes, bytes]:
        assert self.process.stdin is not None
        self.process.stdin.close()
        returncode = self.process.wait(timeout=15)
        self._pump.join(timeout=5)
        assert self.process.stderr is not None
        stderr = self.process.stderr.read()
        return returncode, bytes(self.raw_stdout), stderr


@pytest.fixture()
def mcp_client(tmp_path: Path) -> Any:
    # Every contract call is isolated from the checkout: CRUCIBLE_ROOT points
    # at tmp_path, and (M5b) no tool call auto-provisions a session — only the
    # explicit crucible_session init action creates state.
    env = dict(os.environ)
    env["CRUCIBLE_ROOT"] = str(tmp_path)
    client = McpClient.launch(cwd=tmp_path, env=env)
    try:
        yield client
    finally:
        if client.process.poll() is None:
            client.process.kill()


def initialize(client: McpClient) -> dict[str, Any]:
    client.send(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "crucible-test", "version": "0.1.0"},
            },
        }
    )
    response = client.recv(1)
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return response


def init_session(client: McpClient, request_id: int, session_id: str = "s1") -> dict[str, Any]:
    """Initialize a session over stdio (M5b: the ONLY session-creation path).

    Tests that exercise a tool on an existing session call this first; every
    other tool requires the initialized session and fails closed with
    CRUCIBLE_SESSION_INVALID (creating nothing) when it is missing.
    """
    client.send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "name": "crucible_session",
                "arguments": {"session_id": session_id, "action": "init"},
            },
        }
    )
    result = client.recv(request_id, timeout=120)["result"]
    assert result.get("isError") is not True, result
    return result


def test_initialize_advertises_name_and_version(mcp_client: McpClient) -> None:
    response = initialize(mcp_client)
    result = response["result"]
    assert result["serverInfo"]["name"] == "crucible"
    assert result["serverInfo"]["version"] == "0.1.0"


def test_tools_list_matches_manifest_and_schema_budget(mcp_client: McpClient) -> None:
    """EXACTLY the 8 manifest tools; every serialized schema is < 16 KiB."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    response = mcp_client.recv(2)
    tools = response["result"]["tools"]
    assert sorted(tool["name"] for tool in tools) == EXPECTED_TOOLS
    by_name = {tool["name"]: tool for tool in tools}
    # Enumerate every tool explicitly: a newly added stub must not escape the
    # byte-budget assertion by being omitted from a subset list.
    for name in (
        "crucible_doctor",
        "crucible_session",
        "crucible_search",
        "crucible_fetch",
        "crucible_enrich",
        "crucible_corpus",
        "crucible_claim",
        "crucible_trial",
    ):
        tool = by_name[name]
        assert isinstance(tool.get("annotations"), dict), name
        assert isinstance(tool.get("inputSchema"), dict), name
        assert isinstance(tool.get("outputSchema"), dict), name
        input_size = len(json.dumps(tool.get("inputSchema", {})))
        assert input_size < MAX_SCHEMA_BYTES, f"{name} input: {input_size}"
        output_size = len(json.dumps(tool.get("outputSchema", {})))
        assert output_size < MAX_SCHEMA_BYTES, f"{name} output: {output_size}"


def test_doctor_call_returns_structured_report(mcp_client: McpClient, tmp_path: Path) -> None:
    """crucible_doctor succeeds offline and returns the structured report."""
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "crucible_doctor", "arguments": {"root": str(tmp_path)}},
        }
    )
    response = mcp_client.recv(3, timeout=120)
    result = response["result"]
    assert result.get("isError") is not True
    structured = result.get("structuredContent")
    assert structured is not None
    assert structured["tool"] == "crucible"
    assert next(check["name"] for check in structured["checks"]) == "python_version"
    # The doctor never creates .crucible/ in the probed root.
    assert not (tmp_path / ".crucible").exists()


def test_domain_call_maps_to_tool_error_with_code_contained(mcp_client: McpClient) -> None:
    """A real tool surfaces domain failure as isError with its code contained."""
    initialize(mcp_client)
    # M5b: the session must exist before the claim add reaches its domain
    # check (unknown source); init is the only creation path.
    init_session(mcp_client, 90)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "crucible_claim",
                "arguments": {
                    "session_id": "s1",
                    "action": "add",
                    "claim_id": "c1",
                    "source_id": "src-x",
                    "quote": "q",
                    "aspect_tag": "aspect",
                },
            },
        }
    )
    response = mcp_client.recv(4, timeout=120)
    result = response["result"]
    assert result["isError"] is True
    text = "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )
    assert "CRUCIBLE_CLAIM_INVALID" in text
    assert "CRUCIBLE_NOT_IMPLEMENTED" not in text
    assert "Remediation:" in text


def test_zero_stray_stdout_bytes_and_clean_exit(mcp_client: McpClient) -> None:
    """Every stdout byte belongs to a JSON-RPC frame; the server exits on EOF."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}})
    mcp_client.recv(5)
    returncode, raw_stdout, _stderr = mcp_client.close()
    assert returncode == 0
    lines = [line for line in raw_stdout.split(b"\n") if line.strip()]
    assert lines, "expected at least the initialize/tools-list responses"
    for line in lines:
        message = json.loads(line.decode("utf-8"))  # raises on any stray byte
        assert message.get("jsonrpc") == "2.0"
