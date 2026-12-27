"""Bad fake MCP server: one tool WITHOUT ToolAnnotations.

beta_tool carries no "annotations" key, so the annotations check must fail
naming beta_tool.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> int:
    """Serve JSON-RPC frames until stdin closes; beta_tool has no annotations."""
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
                        "serverInfo": {"name": "missing-annotations", "version": "0.1.0"},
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
                                "description": "Beta tool without annotations.",
                                "inputSchema": {"type": "object", "properties": {}},
                            },
                        ]
                    },
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
