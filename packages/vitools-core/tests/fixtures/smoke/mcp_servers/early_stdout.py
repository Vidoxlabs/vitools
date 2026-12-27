"""Bad fake MCP server: prints to stdout AT IMPORT TIME (correction 13).

With mcp SDK 2.4.1 a print inside a tool call does not reach stdout, so the
negative stray-output test must print at import time, before any run loop.
Everything else behaves like the good server.
"""

from __future__ import annotations

import json
import sys
from typing import Any

print("STRAY IMPORT-TIME OUTPUT")  # deliberate fixture violation (correction 13)


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> int:
    """Serve JSON-RPC frames until stdin closes (after the stray print)."""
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
                        "capabilities": {},
                        "serverInfo": {"name": "early-stdout", "version": "0.1.0"},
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
                            {
                                "name": "alpha_tool",
                                "description": "Alpha tool.",
                                "inputSchema": {"type": "object", "properties": {}},
                                "annotations": {"title": "Alpha"},
                            },
                            {
                                "name": "beta_tool",
                                "description": "Beta tool.",
                                "inputSchema": {"type": "object", "properties": {}},
                                "annotations": {"title": "Beta"},
                            },
                        ]
                    },
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
