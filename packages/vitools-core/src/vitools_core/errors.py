"""Shared exception type for maintainer commands.

Every M3 command (``new``, ``new-skill``, ``new-bundle``, ``bump``, ``smoke``,
``check``) raises :class:`CommandError` when it cannot proceed. The CLI maps
``code`` to the process exit code: 2 for bad usage, 1 for failed checks or
conflicts. Messages always name the file, the rule, and the fix.
"""

from __future__ import annotations


class CommandError(Exception):
    """A command cannot proceed; carries the process exit code."""

    def __init__(self, message: str, *, code: int = 1) -> None:
        self.code = code
        super().__init__(message)
