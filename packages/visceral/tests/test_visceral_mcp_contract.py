"""Live MCP contract tests over a real stdio subprocess (WO-V1b).

Spawns ``python -m visceral.mcp_server`` and speaks newline-delimited
JSON-RPC (stdin=PIPE is intentional and documented: it is the MCP stdio
transport): initialize (with version check), tools/list (EXACTLY the 8
manifest tools, annotations present, input+output schemas <= 16 KiB), a
visceral_doctor call (structured report), a domain-error call (isError
true with the code CONTAINED in the text), and a zero-stray-stdout-bytes
assertion with a clean exit on stdin close. Fully offline; timeouts
everywhere. Mirrors packages/yt-md/tests/test_mcp_contract.py.
"""

from __future__ import annotations

import json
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
        "visceral_doctor",
        "visceral_run",
        "visceral_recon",
        "visceral_plan",
        "visceral_claim",
        "visceral_checkpoint",
        "visceral_verify",
        "visceral_learn",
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
    def launch(cls, cwd: object = None) -> McpClient:
        proc = subprocess.Popen(
            [sys.executable, "-m", "visceral.mcp_server"],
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
                "clientInfo": {"name": "visceral-test", "version": "0.1.0"},
            },
        }
    )
    response = client.recv(1)
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return response


def test_initialize_advertises_name_and_version(mcp_client: McpClient) -> None:
    response = initialize(mcp_client)
    result = response["result"]
    assert result["serverInfo"]["name"] == "visceral"
    assert result["serverInfo"]["version"] == "0.1.0"


def test_tools_list_matches_manifest_and_schema_budget(mcp_client: McpClient) -> None:
    """EXACTLY the 8 manifest tools; annotations; schemas <= 16 KiB."""
    initialize(mcp_client)
    mcp_client.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    response = mcp_client.recv(2)
    tools = response["result"]["tools"]
    assert sorted(tool["name"] for tool in tools) == EXPECTED_TOOLS
    for tool in tools:
        assert isinstance(tool.get("annotations"), dict)
        input_size = len(json.dumps(tool.get("inputSchema", {})))
        assert input_size <= MAX_SCHEMA_BYTES, f"{tool['name']} input: {input_size}"
        output_schema = tool.get("outputSchema")
        if output_schema is not None:
            output_size = len(json.dumps(output_schema))
            assert output_size <= MAX_SCHEMA_BYTES, f"{tool['name']} output: {output_size}"


def test_doctor_call_returns_structured_report(mcp_client: McpClient, tmp_path: Path) -> None:
    """visceral_doctor succeeds offline and returns the structured report."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "visceral_doctor", "arguments": {"root": str(root)}},
        }
    )
    response = mcp_client.recv(3, timeout=120)
    result = response["result"]
    assert result.get("isError") is not True
    structured = result.get("structuredContent")
    assert structured is not None
    assert structured["tool"] == "visceral"
    assert [check["name"] for check in structured["checks"]] == [
        "python_version",
        "sqlite3_wal",
        "coordination_root",
        "state_dir_writable",
        "schema_version",
        "mcp_importable",
        "pydantic_importable",
        "git_available",
    ]


def test_domain_error_maps_to_tool_error_with_code_contained(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    """A domain failure surfaces as isError with the code CONTAINED in text."""
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "visceral_claim",
                "arguments": {
                    "run_id": "no-such-run",
                    "task_id": "task-a",
                    "holder": "worker-1",
                    "root": str(tmp_path),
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
    assert "VISCERAL_TASK_UNKNOWN" in text  # contained, not necessarily at the start
    assert "Remediation:" in text


def test_visceral_plan_resolve_critique_ids_dispatch(mcp_client: McpClient, tmp_path: Path) -> None:
    """R4-M2: visceral_plan with resolve_critique_ids (no tasks) resolves + finalizes."""
    import sqlite3

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")

    # Create a full_swarm plan with a blocker critique directly via the Python API.
    from visceral.planner import Critique, PlanSpec, TaskSpec, create_plan, list_critiques
    from visceral.triage import assess_complexity

    triage = assess_complexity(estimated_files=21, cross_module=3, ambiguity_level=3, risk_level=0)

    def critic(request: object) -> list[Critique]:
        return [Critique(critic="red-team", verdict="blocker", detail="too broad")]

    spec = PlanSpec(
        run_id="run-mcp",
        triage=triage,
        tasks=[TaskSpec(task_id="task-a", title="A", patterns=["src/**"])],
    )
    create_plan(root, spec, critic=critic)  # type: ignore[arg-type]
    conn = sqlite3.connect(str(root / ".visceral" / "state.db"))
    conn.row_factory = sqlite3.Row
    try:
        from visceral import db as visceral_db

        vconn = visceral_db.connect(root)
        try:
            critique_id = list_critiques(vconn, run_id="run-mcp")[0].critique_id
        finally:
            vconn.close()
    finally:
        conn.close()

    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "visceral_plan",
                "arguments": {
                    "run_id": "run-mcp",
                    "resolve_critique_ids": [critique_id],
                    "resolution_note": "fixed via MCP",
                    "root": str(root),
                },
            },
        }
    )
    response = mcp_client.recv(6, timeout=120)
    result = response["result"]
    assert result.get("isError") is not True
    structured = result.get("structuredContent")
    assert structured is not None
    assert structured["run_id"] == "run-mcp"
    assert structured["critiques"][0]["resolved_at"] is not None
    assert structured["critiques"][0]["resolution_note"] == "fixed via MCP"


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


def test_visceral_run_invalid_providers_config_maps_to_tool_error(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    """Invalid providers_config on visceral_run surfaces VISCERAL_CONFIG_INVALID ToolError."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    initialize(mcp_client)
    mcp_client.send(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "visceral_run",
                "arguments": {
                    "run_id": "run-bad-cfg",
                    "root": str(root),
                    "backend": "subprocess",
                    "providers_config": str(root / "nonexistent.toml"),
                },
            },
        }
    )
    response = mcp_client.recv(7, timeout=120)
    result = response["result"]
    assert result["isError"] is True
    text = "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )
    assert "VISCERAL_CONFIG_INVALID" in text
