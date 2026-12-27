"""Good fake MCP stdio server (stdlib only) for the smoke tests.

Speaks newline-delimited JSON-RPC 2.0: initialize -> result,
notifications/initialized -> no response, tools/list -> two annotated tools.
Exits 0 when stdin closes. Logs nothing to stdout beyond JSON-RPC frames.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _tool(name: str, title: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": f"{title} tool for the smoke fixture.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"title": title, "readOnlyHint": True},
    }


def main() -> int:
    """Serve JSON-RPC frames until stdin closes."""
    for line in sys.stdin:
        request = json.loads(line)
        method = request.get("method")
        if method == "initialize":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {
                        "protocolVersion": request["params"]["protocolVersion"],
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "good-server", "version": "0.1.0"},
                    },
                }
            )
        elif method == "tools/list":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {
                        "tools": [
                            _tool("alpha_tool", "Alpha"),
                            _tool("beta_tool", "Beta"),
                        ]
                    },
                }
            )
        # Notifications (no id) deliberately get no response.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
