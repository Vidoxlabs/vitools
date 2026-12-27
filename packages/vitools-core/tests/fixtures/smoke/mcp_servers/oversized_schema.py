"""Bad fake MCP server: an inputSchema larger than 16 KiB (16384 bytes).

alpha_tool's inputSchema embeds a ~17000-char description, so the schema-size
check must fail naming alpha_tool and inputSchema.
"""

from __future__ import annotations

import json
import sys
from typing import Any

OVERSIZED_DESCRIPTION = "x" * 17_000


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> int:
    """Serve JSON-RPC frames until stdin closes, with an oversized schema."""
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
                        "serverInfo": {"name": "oversized-schema", "version": "0.1.0"},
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
                                "description": "Alpha tool with a huge schema.",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {
                                        "payload": {
                                            "type": "string",
                                            "description": OVERSIZED_DESCRIPTION,
                                        }
                                    },
                                },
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
