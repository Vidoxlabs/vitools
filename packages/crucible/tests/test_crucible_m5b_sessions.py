"""M5b tests: explicit-init-only session creation (Finding 2).

Session creation happens ONLY via explicit init (``crucible state init`` /
``crucible_session`` action ``init`` / the Python create primitives
``db.connect_session`` + ``state.init_session``).  Every other command
REQUIRES an existing session: an unknown session id fails cleanly with
``CRUCIBLE_SESSION_INVALID`` (exit 2) NAMING the id and creates ZERO files
or directories — read-only commands included.  Pure-read commands open the
existing ``state.db`` through the sqlite URI ``mode=ro`` form.

Fully offline; all state lives under tmp_path.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from crucible import db, state
from crucible.cli import main
from crucible.errors import CrucibleError
from crucible.sources import SourceInput, register_sources, require_session
from test_crucible_mcp_contract import McpClient, initialize

GHOST = "ghost-session"


def _call(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, dict[str, Any], str]:
    code = main(argv)
    captured = capsys.readouterr()
    payload = json.loads(captured.out) if captured.out.strip() else {}
    return code, payload, captured.err


def _init(root: Path, capsys: pytest.CaptureFixture[str], session: str = "s1") -> None:
    code, _payload, err = _call(
        capsys,
        ["state", "init", "--root", str(root), "--session-id", session, "--objective", "research"],
    )
    assert code == 0, err


# ---------------------------------------------------------------------------
# CLI: read-only commands on an unknown session fail cleanly, create nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv_tail",
    [
        ["state", "status"],
        ["state", "list"],
        ["corpus", "keyword", "--query", "q"],
        ["corpus", "semantic", "--query", "q"],
        ["claim", "verify-report", "--report-text", "prose"],
        ["trial", "status", "--trial-id", "tr-x"],
        ["eval", "fact-check", "--report-text", "prose"],
    ],
)
def test_cli_read_only_command_on_unknown_session_creates_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], argv_tail: list[str]
) -> None:
    """Read-only commands never auto-provision: exit 2, code, id named, zero files."""
    if argv_tail[:2] == ["state", "list"]:
        # `state list` takes no session id and never connects; it must stay
        # a clean empty success that creates nothing.
        code, payload, err = _call(capsys, ["state", "list", "--root", str(tmp_path)])
        assert code == 0, err
        assert payload["result"]["sessions"] == []
        assert not (tmp_path / ".crucible").exists()
        return
    argv = [*argv_tail, "--root", str(tmp_path), "--session-id", GHOST]
    code, payload, err = _call(capsys, argv)
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_SESSION_INVALID" in err
    assert GHOST in err  # the error names the session id
    assert "Traceback" not in err
    assert not (tmp_path / ".crucible").exists()  # ZERO files or directories


@pytest.mark.parametrize(
    "argv_tail",
    [
        ["state", "node-add", "--node-id", "n1", "--objective", "x"],
        ["state", "gap-push", "--description", "d"],
        ["state", "gap-pop"],
        ["state", "compress", "--node-id", "n1", "--conclusion", "c"],
        ["search", "--query", "q"],
        ["fetch", "--url", "https://example.com/x"],
        ["corpus", "index", "--source-id", "src-x"],
        ["corpus", "read", "--chunk-id", "chk-x"],
        ["claim", "add", "--claim-id", "c1", "--source-id", "src-x", "--quote", "q"],
        ["claim", "adjudicate"],
        ["trial", "exec-script", "--items-path", "items.json", "--script-path", "script.py"],
    ],
)
def test_cli_write_command_on_unknown_session_creates_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], argv_tail: list[str]
) -> None:
    """Write commands also require an existing session (no auto-provisioning)."""
    argv = [*argv_tail, "--root", str(tmp_path), "--session-id", GHOST]
    code, payload, err = _call(capsys, argv)
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_SESSION_INVALID" in err
    assert GHOST in err
    assert "Traceback" not in err
    assert not (tmp_path / ".crucible").exists()


def test_cli_init_is_the_only_creation_path_then_reads_succeed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """init creates the layout; afterwards read-only commands succeed."""
    assert not (tmp_path / ".crucible").exists()
    _init(tmp_path, capsys)
    layout = tmp_path / ".crucible" / "sessions" / "s1"
    assert (layout / "state.db").is_file()
    assert (layout / "plan.md").is_file()
    assert (layout / "findings").is_dir()

    code, payload, err = _call(
        capsys, ["state", "status", "--root", str(tmp_path), "--session-id", "s1"]
    )
    assert code == 0, err
    assert payload["result"]["session"]["session_id"] == "s1"

    code, payload, err = _call(
        capsys,
        ["corpus", "keyword", "--root", str(tmp_path), "--session-id", "s1", "--query", "q"],
    )
    assert code == 0, err
    assert payload["result"]["hits"] == []

    code, payload, err = _call(
        capsys,
        [
            "claim",
            "verify-report",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--report-text",
            "prose",
        ],
    )
    assert code == 0, err

    # An unknown TRIAL inside an EXISTING session is a trial-scoped error,
    # not a session error: the session check passed at connect time.
    code, payload, err = _call(
        capsys,
        ["trial", "status", "--root", str(tmp_path), "--session-id", "s1", "--trial-id", "tr-x"],
    )
    assert code == 2
    assert "CRUCIBLE_TRIAL_INVALID" in err
    assert "CRUCIBLE_SESSION_INVALID" not in err


# ---------------------------------------------------------------------------
# Module APIs: connect_existing_session / connect_session / require_session
# ---------------------------------------------------------------------------


def test_connect_existing_session_unknown_raises_and_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        db.connect_existing_session(tmp_path, GHOST)
    assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    assert excinfo.value.exit_code == 2
    assert GHOST in excinfo.value.message
    assert not (tmp_path / ".crucible").exists()


def test_connect_existing_session_rejects_bad_id_and_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        db.connect_existing_session(tmp_path, "../escape")
    assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    assert not (tmp_path / ".crucible").exists()


def test_connect_session_create_primitive_inserts_the_session_row(tmp_path: Path) -> None:
    """The explicit-create primitive completes the session state (row included)."""
    conn = db.connect_session(tmp_path, "s1")
    try:
        row = conn.execute("SELECT session_id FROM sessions WHERE session_id = 's1'").fetchone()
        assert row is not None
    finally:
        conn.close()


def test_connect_existing_session_opens_existing_read_only_and_read_write(tmp_path: Path) -> None:
    conn = db.connect_session(tmp_path, "s1")
    conn.close()

    ro = db.connect_existing_session(tmp_path, "s1", read_only=True)
    try:
        row = ro.execute("SELECT session_id FROM sessions WHERE session_id = 's1'").fetchone()
        assert row is not None
        with pytest.raises(sqlite3.OperationalError):
            ro.execute(
                "INSERT INTO sessions (session_id, root, created_at, updated_at) "
                "VALUES ('x', 'y', 'z', 'z')"
            )
    finally:
        ro.close()

    rw = db.connect_existing_session(tmp_path, "s1")
    try:
        rw.execute("UPDATE sessions SET objective = 'o' WHERE session_id = 's1'")
    finally:
        rw.close()


def test_connect_existing_session_without_session_row_fails_cleanly(tmp_path: Path) -> None:
    """A state.db file without its sessions row is not a usable session."""
    layout = db.session_dir(tmp_path, "s1")
    layout.mkdir(parents=True)
    conn = db.connect_at(layout / db.DB_FILENAME)  # schema only, NO sessions row
    conn.close()
    with pytest.raises(CrucibleError) as excinfo:
        db.connect_existing_session(tmp_path, "s1")
    assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    assert "s1" in excinfo.value.message


def test_require_session_raises_on_missing_row_and_passes_when_initialized(
    tmp_path: Path,
) -> None:
    conn = db.connect_at(tmp_path / "state.db")  # bare database, no session row
    try:
        with pytest.raises(CrucibleError) as excinfo:
            require_session(conn, "s1")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
        assert "s1" in excinfo.value.message
        state.init_session(conn, tmp_path, "s1")  # explicit init creates the row
        require_session(conn, "s1")  # now passes
        with pytest.raises(CrucibleError):
            require_session(conn, "bad id!")
    finally:
        conn.close()


def test_register_sources_requires_an_existing_session(tmp_path: Path) -> None:
    """Module-level writes no longer auto-provision the sessions row."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        with pytest.raises(CrucibleError) as excinfo:
            register_sources(
                conn,
                tmp_path,
                "s1",
                [SourceInput(key="https://example.com/x", url="https://example.com/x")],
            )
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
        state.init_session(conn, tmp_path, "s1")
        ids = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://example.com/x", url="https://example.com/x")],
        )
        assert len(ids) == 1
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# MCP over stdio: unknown session -> ToolError, zero files; init then reads OK
# ---------------------------------------------------------------------------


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


def _call_tool(client: McpClient, request_id: int, name: str, arguments: dict[str, Any]) -> Any:
    client.send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    return client.recv(request_id, timeout=120)["result"]


def _text(result: Any) -> str:
    return "".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )


def test_mcp_read_only_tools_on_unknown_session_create_nothing(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    initialize(mcp_client)
    calls = [
        (10, "crucible_session", {"session_id": GHOST, "action": "status"}),
        (11, "crucible_corpus", {"session_id": GHOST, "action": "keyword_search", "query": "q"}),
        (12, "crucible_corpus", {"session_id": GHOST, "action": "semantic_search", "query": "q"}),
        (
            13,
            "crucible_claim",
            {"session_id": GHOST, "action": "verify-report", "report_text": "p"},
        ),
        (14, "crucible_trial", {"session_id": GHOST, "operation": "status", "trial_id": "tr-x"}),
    ]
    for request_id, name, arguments in calls:
        result = _call_tool(mcp_client, request_id, name, arguments)
        assert result["isError"] is True, name
        text = _text(result)
        assert "CRUCIBLE_SESSION_INVALID" in text, name
        assert GHOST in text, name
        assert "Traceback" not in text, name
    assert not (tmp_path / ".crucible").exists()


def test_mcp_write_tools_on_unknown_session_create_nothing(
    mcp_client: McpClient, tmp_path: Path
) -> None:
    initialize(mcp_client)
    calls = [
        (
            20,
            "crucible_session",
            {"session_id": GHOST, "action": "node-add", "node_id": "n1", "objective": "x"},
        ),
        (21, "crucible_search", {"session_id": GHOST, "query": "q"}),
        (22, "crucible_fetch", {"session_id": GHOST, "url": "https://example.com/x"}),
        (
            23,
            "crucible_claim",
            {
                "session_id": GHOST,
                "action": "add",
                "claim_id": "c1",
                "source_id": "src-x",
                "quote": "q",
            },
        ),
    ]
    for request_id, name, arguments in calls:
        result = _call_tool(mcp_client, request_id, name, arguments)
        assert result["isError"] is True, name
        assert "CRUCIBLE_SESSION_INVALID" in _text(result), name
    assert not (tmp_path / ".crucible").exists()


def test_mcp_init_then_read_only_tools_succeed(mcp_client: McpClient, tmp_path: Path) -> None:
    initialize(mcp_client)
    initialized = _call_tool(
        mcp_client, 30, "crucible_session", {"session_id": "s1", "action": "init"}
    )
    assert initialized.get("isError") is not True, _text(initialized)
    assert (tmp_path / ".crucible" / "sessions" / "s1" / "state.db").is_file()

    status = _call_tool(
        mcp_client, 31, "crucible_session", {"session_id": "s1", "action": "status"}
    )
    assert status.get("isError") is not True, _text(status)

    keyword = _call_tool(
        mcp_client,
        32,
        "crucible_corpus",
        {"session_id": "s1", "action": "keyword_search", "query": "q"},
    )
    assert keyword.get("isError") is not True, _text(keyword)
    assert keyword["structuredContent"]["hits"] == []

    listing = _call_tool(mcp_client, 33, "crucible_session", {"session_id": "", "action": "list"})
    assert listing.get("isError") is not True, _text(listing)
    assert [s["session_id"] for s in listing["structuredContent"]["sessions"]] == ["s1"]
