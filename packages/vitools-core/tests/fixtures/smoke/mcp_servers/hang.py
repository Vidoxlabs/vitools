"""Bad fake MCP server: accepts the connection but NEVER responds.

The smoke client must kill it on timeout and leave no orphan process.
"""

from __future__ import annotations

import time


def main() -> int:
    """Sleep forever; never read stdin, never write stdout."""
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
