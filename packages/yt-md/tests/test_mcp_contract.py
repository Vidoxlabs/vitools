"""Live MCP contract tests over a real stdio subprocess (RFC 4.4 item 4).

Spawns ``python -m yt_md.mcp_server`` and speaks newline-delimited JSON-RPC:
initialize (with version check), tools/list, a yt_doctor call, a ToolError
call (isError true with the code CONTAINED in the text), and a zero-stray-
stdout-bytes assertion. Fully offline: every call fails before any network
access or succeeds without it (yt_doctor).
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
from typing import Any

import pytest

PROTOCOL_VERSION = "2025-06-18"
STARTUP_TIMEOUT_SECONDS = 60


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
    def launch(cls, cwd: object = None) -> McpClient:
        proc = subprocess.Popen(
            [sys.executable, "-m", "yt_md.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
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
def mcp_client() -> Any:
    client = McpClient.launch()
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
                "clientInfo": {"name": "yt-md-test", "version": "0.1.0"},
            },
        }
    )
    response = client.recv(1)
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return response


def test_initialize_advertises_version(mcp_client: McpClient) -> None:
    response = initialize(mcp_client)
    result = response["result"]
    assert result["serverInfo"]["name"] == "yt-md"
    assert result["serverInfo"]["version"] == "0.1.0"  # correction 12: version passed


def test_tools_list_matches_manifest(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    response = mcp_client.recv(2)
    tools = response["result"]["tools"]
    assert sorted(tool["name"] for tool in tools) == ["yt_doctor", "yt_metadata", "yt_transcribe"]
    for tool in tools:
        assert isinstance(tool.get("annotations"), dict)
        assert len(json.dumps(tool.get("inputSchema", {}))) < 16384


def test_yt_doctor_call_succeeds_offline(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "yt_doctor", "arguments": {}},
        }
    )
    response = mcp_client.recv(3, timeout=120)
    result = response["result"]
    assert result.get("isError") is not True
    # Structured content carries the report (M5 gate expectation).
    structured = result.get("structuredContent")
    assert structured is not None
    assert structured["tool"] == "yt-md"
    assert "ffmpeg" in structured
    # Round-2 M2: the speech tri-state and its fix command are on the wire.
    asr = structured["asr"]
    assert asr["status"] in ("installed", "not_installed", "unsupported_platform")
    assert "fix_command" in asr
    if asr["status"] == "not_installed":
        assert "[asr]" in asr["fix_command"]


def test_tool_error_is_error_true_with_code_contained(mcp_client: McpClient) -> None:
    """Correction 12: the SDK prefixes ToolError text; the code is CONTAINED."""
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "yt_transcribe",
                "arguments": {"url_or_id": "-badinput00"},  # leading hyphen
            },
        }
    )
    response = mcp_client.recv(4, timeout=120)
    result = response["result"]
    assert result["isError"] is True
    text = "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )
    assert "YT_INVALID_URL" in text  # contained, not necessarily at the start
    assert "Remediation:" in text


def test_metadata_tool_error_too(mcp_client: McpClient) -> None:
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "yt_metadata",
                "arguments": {"url_or_id": "https://example.com/watch?v=abcdefghijk"},
            },
        }
    )
    response = mcp_client.recv(5, timeout=120)
    result = response["result"]
    assert result["isError"] is True
    text = "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )
    assert "YT_INVALID_URL" in text


def test_zero_stray_stdout_bytes_and_clean_exit(mcp_client: McpClient) -> None:
    """Every stdout byte belongs to a JSON-RPC frame; the server exits on EOF."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 6, "method": "tools/list", "params": {}})
    mcp_client.recv(6)
    returncode, raw_stdout, _stderr = mcp_client.close()
    assert returncode == 0
    lines = [line for line in raw_stdout.split(b"\n") if line.strip()]
    assert lines, "expected at least the initialize/tools-list responses"
    for line in lines:
        message = json.loads(line.decode("utf-8"))  # raises on any stray byte
        assert message.get("jsonrpc") == "2.0"


def test_yt_doctor_schema_exposes_no_probe_parameter(mcp_client: McpClient) -> None:
    """The connectivity probe is CLI-only; yt_doctor must not offer it over MCP."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    response = mcp_client.recv(2)
    tools = {tool["name"]: tool for tool in response["result"]["tools"]}
    schema_text = json.dumps(tools["yt_doctor"].get("inputSchema", {}))
    assert "probe" not in schema_text.lower()
