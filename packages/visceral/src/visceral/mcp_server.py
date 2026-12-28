"""MCP server for the Visceral tool (MCP Python SDK v2, stdio transport).

All logging goes to stderr; stdout carries JSON-RPC frames only.
"""

from __future__ import annotations

import logging
import platform
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from visceral import __version__

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
log = logging.getLogger("visceral")

server = MCPServer(name="visceral", version=__version__)

_CHECKS = ("all", "runtime", "version")


@server.tool(
    name="visceral_doctor",
    description="Report visceral readiness and runtime diagnostics.",
    annotations=ToolAnnotations(
        title="Visceral Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_doctor(check: str = "all") -> dict[str, str]:
    """Report readiness; raise ToolError on an unknown check name."""
    if check not in _CHECKS:
        expected = ", ".join(_CHECKS)
        raise ToolError(f"unknown check {check!r}; expected one of: {expected}")
    log.info("doctor called with check=%s", check)
    return {
        "status": "ok",
        "version": __version__,
        "python": platform.python_version(),
        "check": check,
    }


def main() -> None:
    """Run the stdio server; never print to stdout."""
    server.run()


if __name__ == "__main__":
    main()
