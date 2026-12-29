"""Crucible handoff.json ingestion for visceral (R4-M2).

Parses and validates the handoff manifest written by crucible's
``state handoff-visceral`` command (``.crucible/sessions/<id>/handoff.json``)
into a list of :class:`visceral.planner.TaskSpec` models that the visceral
planner can execute. The manifest schema (version ``"1.0"``)::

    {
      "schema_version": "1.0",
      "tool": "crucible",
      "session_id": str,
      "objective": str,
      "generated_at": str,
      "visceral_plan": {
        "target": "visceral",
        "instruction": str,
        "tasks": [
          {
            "task_id": str,
            "objective": str,
            "file_patterns": list[str],
            "acceptance_criteria": list[str]
          }
        ]
      }
    }

Fail-closed validation (every rejection raises
:class:`visceral.errors.VisceralError` with code
``VISCERAL_INVALID_HANDOFF``, exit 2):

- The handoff file must exist, be readable JSON, and resolve INSIDE the
  coordination root (no symlink escapes, no outside-root paths).
- ``schema_version`` must be exactly ``"1.0"``.
- ``visceral_plan.target`` must be exactly ``"visceral"``.
- ``visceral_plan.tasks`` must be non-empty.
- Every ``file_patterns`` entry must pass
  :func:`visceral.paths.validate_rel_pattern` root-aware validation (no
  traversal, absolute paths, blocked folders, or symlink escapes).

Zero cross-package imports: the schema is validated locally with pydantic
models mirroring the crucible writer's output shape; no ``crucible``
package import is needed or permitted.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from visceral.errors import VisceralError
from visceral.paths import VisceralPathError, validate_rel_pattern
from visceral.planner import TaskSpec

#: Expected schema_version of a crucible handoff manifest.
HANDOFF_SCHEMA_VERSION = "1.0"

#: Expected tool field value.
HANDOFF_TOOL = "crucible"

#: Expected visceral_plan.target value.
HANDOFF_TARGET = "visceral"


class HandoffTaskItem(BaseModel):
    """One task item inside ``visceral_plan.tasks`` of a handoff manifest."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    objective: str = Field(min_length=1)
    file_patterns: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)


class HandoffVisceralPlan(BaseModel):
    """The ``visceral_plan`` object inside a handoff manifest."""

    model_config = ConfigDict(frozen=True)

    target: str
    instruction: str = ""
    tasks: list[HandoffTaskItem]


class HandoffManifest(BaseModel):
    """The full crucible handoff.json manifest."""

    model_config = ConfigDict(frozen=True)

    schema_version: str
    tool: str
    session_id: str
    objective: str
    generated_at: str
    visceral_plan: HandoffVisceralPlan


class HandoffProvenance(BaseModel):
    """Provenance metadata extracted from a handoff manifest."""

    model_config = ConfigDict(frozen=True)

    tool: str
    session_id: str
    source_path: str


def _resolve_handoff_path(path: Path, root: Path) -> Path:
    """Resolve the handoff path and verify it sits inside the root.

    Raises ``VISCERAL_INVALID_HANDOFF`` when the path is missing, is a
    symlink escaping the root, or resolves outside the root.
    """
    resolved_root = root.expanduser().resolve()
    if not path.exists():
        raise VisceralError.invalid_handoff(f"handoff file not found: {path}")
    resolved_path = path.expanduser().resolve()
    try:
        resolved_path.relative_to(resolved_root)
    except ValueError:
        raise VisceralError.invalid_handoff(
            f"handoff file {path} resolves outside the coordination root {resolved_root}"
        ) from None
    return resolved_path


def read_handoff_manifest(path: Path, root: Path) -> HandoffManifest:
    """Read, parse, and validate a crucible handoff.json manifest.

    Raises ``VISCERAL_INVALID_HANDOFF`` (exit 2) on any validation
    failure: missing/unreadable/malformed file, path outside the root,
    wrong schema_version, wrong target, or empty tasks.
    """
    resolved_path = _resolve_handoff_path(path, root)
    try:
        raw = json.loads(resolved_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VisceralError.invalid_handoff(
            f"handoff file {resolved_path} is not readable JSON: {exc}"
        ) from exc
    try:
        manifest = HandoffManifest.model_validate(raw)
    except ValidationError as exc:
        raise VisceralError.invalid_handoff(
            f"handoff file {resolved_path} fails schema validation: {exc}"
        ) from exc
    if manifest.schema_version != HANDOFF_SCHEMA_VERSION:
        raise VisceralError.invalid_handoff(
            f"handoff schema_version {manifest.schema_version!r} is not "
            f"{HANDOFF_SCHEMA_VERSION!r}"
        )
    if manifest.visceral_plan.target != HANDOFF_TARGET:
        raise VisceralError.invalid_handoff(
            f"handoff visceral_plan.target {manifest.visceral_plan.target!r} "
            f"is not {HANDOFF_TARGET!r}"
        )
    if not manifest.visceral_plan.tasks:
        raise VisceralError.invalid_handoff("handoff visceral_plan.tasks is empty")
    return manifest


def _manifest_to_tasks(manifest: HandoffManifest, root: Path) -> list[TaskSpec]:
    """Map validated manifest tasks to TaskSpec models with path safety."""
    resolved_root = root.expanduser().resolve()
    tasks: list[TaskSpec] = []
    for item in manifest.visceral_plan.tasks:
        for pattern in item.file_patterns:
            try:
                validate_rel_pattern(pattern, resolved_root)
            except VisceralPathError as exc:
                raise VisceralError.invalid_handoff(
                    f"handoff task {item.task_id!r}: file pattern {pattern!r} "
                    f"rejected [{exc.code}]: {exc.message}"
                ) from exc
        tasks.append(
            TaskSpec(
                task_id=item.task_id,
                title=item.objective,
                patterns=list(item.file_patterns),
                depends_on=[],
                acceptance=list(item.acceptance_criteria),
            )
        )
    return tasks


def load_handoff(path: Path, root: Path) -> list[TaskSpec]:
    """Parse a crucible handoff.json into a list of TaskSpec models.

    Raises ``VISCERAL_INVALID_HANDOFF`` (exit 2) on any invalid input.
    """
    manifest = read_handoff_manifest(path, root)
    return _manifest_to_tasks(manifest, root)


def load_handoff_provenance(path: Path, root: Path) -> HandoffProvenance:
    """Extract provenance metadata from a crucible handoff.json.

    Raises ``VISCERAL_INVALID_HANDOFF`` (exit 2) on any invalid input.
    """
    manifest = read_handoff_manifest(path, root)
    resolved_path = _resolve_handoff_path(path, root)
    return HandoffProvenance(
        tool=manifest.tool,
        session_id=manifest.session_id,
        source_path=str(resolved_path),
    )
