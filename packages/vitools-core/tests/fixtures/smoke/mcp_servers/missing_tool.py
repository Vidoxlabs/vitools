"""Bad fake MCP server: advertises FEWER tools than the manifest declares.

The smoke test declares ["alpha_tool", "beta_tool"]; this server lists only
alpha_tool, so the parity check must fail naming beta_tool.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> int:
    """Serve JSON-RPC frames until stdin closes, listing only alpha_tool."""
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
                        "serverInfo": {"name": "missing-tool", "version": "0.1.0"},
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
                            }
                        ]
                    },
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
