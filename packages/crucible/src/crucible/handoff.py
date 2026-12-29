"""The visceral handoff manifest writer (M1).

:func:`write_handoff_manifest` writes
``.crucible/sessions/<id>/handoff.json`` — a deterministic JSON manifest
whose ``visceral_plan`` pointer carries the verified task specs (file
patterns + acceptance criteria) so a visceral swarm can execute the
research plan. The write goes through :func:`crucible.db.write_file_atomic`
(temp file + bounded-retry atomic rename), and the JSON encoding is
deterministic (sorted keys, fixed indent, trailing newline) so racing
writers converge on identical bytes. Wired as the ``state handoff-visceral``
CLI subcommand (M5) and available through the Python API; the session must
already be initialized (M5b explicit-init-only).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from crucible import db
from crucible.errors import CrucibleError
from crucible.paths import validate_relative_path, validate_session_id

#: Schema version of the handoff manifest document.
HANDOFF_SCHEMA_VERSION = "1.0"

#: Name of the manifest file inside a session directory.
HANDOFF_FILENAME = "handoff.json"

#: Task ids are short slugs (same shape as session/claim ids).
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class HandoffTask:
    """One verified task spec handed to a visceral swarm."""

    task_id: str
    objective: str
    file_patterns: list[str]
    acceptance_criteria: list[str]


def _validate_task(task: HandoffTask) -> None:
    """Fail-closed validation of one handoff task spec."""
    if not _TASK_ID_RE.match(task.task_id):
        raise CrucibleError.session_invalid(
            f"handoff task id {task.task_id!r} must match {_TASK_ID_RE.pattern}"
        )
    if not task.objective:
        raise CrucibleError.session_invalid(f"handoff task {task.task_id!r} has an empty objective")
    for pattern in task.file_patterns:
        try:
            validate_relative_path(pattern)
        except CrucibleError as exc:
            raise CrucibleError.session_invalid(
                f"handoff task {task.task_id!r} file pattern {pattern!r} is unsafe: {exc.message}"
            ) from exc


def build_handoff_manifest(
    *,
    session_id: str,
    objective: str,
    tasks: list[HandoffTask],
    generated_at: str,
) -> dict[str, Any]:
    """Build the deterministic handoff manifest mapping for one session.

    ``generated_at`` is caller-supplied (a :func:`crucible.db.utcnow_iso`
    stamp in real use) so the manifest is a pure function of its inputs.
    Raises ``CRUCIBLE_SESSION_INVALID`` on unsafe ids, empty objectives, or
    unsafe file patterns (blocked folders, traversal, absolute paths).
    """
    validate_session_id(session_id)
    if not objective:
        raise CrucibleError.session_invalid("handoff objective must not be empty")
    for task in tasks:
        _validate_task(task)
    return {
        "schema_version": HANDOFF_SCHEMA_VERSION,
        "tool": "crucible",
        "session_id": session_id,
        "objective": objective,
        "generated_at": generated_at,
        "visceral_plan": {
            "target": "visceral",
            "instruction": (
                "Execute each task spec with a visceral swarm: file_patterns are "
                "the lease targets, acceptance_criteria are the verify gate."
            ),
            "tasks": [
                {
                    "task_id": task.task_id,
                    "objective": task.objective,
                    "file_patterns": list(task.file_patterns),
                    "acceptance_criteria": list(task.acceptance_criteria),
                }
                for task in tasks
            ],
        },
    }


def handoff_json(manifest: dict[str, Any]) -> str:
    """The deterministic JSON encoding of a handoff manifest."""
    return json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_handoff_manifest(session_dir: Path, manifest: dict[str, Any]) -> Path:
    """Write ``handoff.json`` into ``session_dir`` atomically; return its path."""
    path = session_dir / HANDOFF_FILENAME
    db.write_file_atomic(path, handoff_json(manifest))
    return path
