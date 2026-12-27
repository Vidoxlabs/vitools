"""Allow ``python -m vitools_core`` to run the CLI."""

import sys

from vitools_core.cli import main

if __name__ == "__main__":
    sys.exit(main())
