# MCP Python SDK v2 rules (verified against mcp 2.4.1)

Verified by running mcp 2.4.1 on the build machine (2026-12-26): imports,
wire format, annotations serialization, and `ToolError` behavior were all
exercised live. Items marked "not verified" were not exercised.

## Imports (verified)

```text
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
```

Never import `mcp.server.fastmcp` (removed in SDK v2). Dependency range:
`mcp>=2.2.0,<3.0.0` (correction 11).

## Server construction (verified)

```text
server = MCPServer(name="<slug>", version=__version__)
```

`version=` is passed to `MCPServer` and surfaces in `serverInfo` on the
wire. `server.run()` serves stdio by default and exits 0 when stdin closes.

## Tool registration (verified)

```text
@server.tool(
    name="<pkg>_doctor",
    description="Report <slug> readiness.",
    annotations=ToolAnnotations(
        title="<Display Name> Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def <pkg>_doctor(check: str = "all") -> dict[str, str]:
    ...
```

- Pass `ToolAnnotations` kwargs in snake_case (`read_only_hint`); pydantic
  aliases serialize them camelCase on the wire (`readOnlyHint`). mypy
  rejects the camelCase kwargs.
- The return annotation drives `outputSchema`; parameters drive
  `inputSchema`.
- Tool names: 1-44 chars matching `^[a-zA-Z0-9_-]{1,44}$` (schema + smoke
  gate).

## Wire contract (verified)

- Stdio transport is newline-delimited JSON-RPC 2.0: one JSON object per
  line, nothing else on stdout. All logging goes to stderr.
- Handshake: `initialize` (protocolVersion `2025-06-18` accepted by
  mcp 2.4.1) -> `notifications/initialized` -> `tools/list`.
- `tools/list` returns `result.tools[]` with `name`, `description`,
  `inputSchema`, `outputSchema`, and `annotations` (omitted entirely when a
  tool declares none — the smoke gate requires the key on every tool).
- Schema size bound: `inputSchema`/`outputSchema` must serialize to at most
  16 KiB (16384 bytes); the smoke gate enforces this.
- `ToolError("message")` inside a tool call returns `isError: true` with
  text `Error executing tool <name>: message` (verified). Inspector exits 5
  on `isError` (correction 12).
- A well-behaved stdio server exits when stdin closes; the smoke gate treats
  a server that does not exit within 5 s of stdin close as a failure and
  kills it.

## Smoke gate assertions (implemented in vitools_core/smoke.py)

1. Zero stray non-JSON bytes on stdout — every line must parse as JSON-RPC
   2.0. (Correction 13: with mcp SDK 2.4.1 a `print` inside a tool call does
   not reach stdout, so stray-output fixtures must print at import time.)
2. Tool-list parity with `entrypoints.mcp.tools` (exact set equality).
3. `ToolAnnotations` present on every advertised tool.
4. `inputSchema`/`outputSchema` <= 16384 bytes serialized.
5. Tool names <= 44 chars.

## Not verified

- Behavior of SDK versions other than 2.4.1 (the resolved version on the
  build machine).
- Streamable-HTTP transport (reserved, not implemented).
- Inspector-driven `tools/call` flows against a real ViTools tool (no tool
  exists yet; M4/M5 will exercise this).
