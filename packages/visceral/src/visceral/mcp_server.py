"""MCP server for visceral (MCP Python SDK v2, stdio transport).

WO-V0 stub: the entry point resolves so packaging and manifest checks pass.
WO-V1 replaces this module with the real stdio server exposing the eight
tools declared in packages/visceral/vitool.toml. All logging goes to
stderr; stdout carries JSON-RPC frames only.
"""

from __future__ import annotations

import sys


def main() -> None:
    """Run the stdio server stub; never print to stdout."""
    print(
        "visceral-mcp: WO-V0 stub server; the real MCP server lands in WO-V1",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
