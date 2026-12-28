"""Tests for crucible.handoff (M1): the visceral handoff manifest writer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from crucible import db
from crucible.errors import CrucibleError
from crucible.handoff import (
    HANDOFF_FILENAME,
    HandoffTask,
    build_handoff_manifest,
    handoff_json,
    write_handoff_manifest,
)
from crucible.paths import ensure_session_layout

GENERATED_AT = "2026-12-28T12:00:00.000000+00:00"


def _tasks() -> list[HandoffTask]:
    return [
        HandoffTask(
            task_id="task-1",
            objective="Verify the auth module claims",
            file_patterns=["src/auth/**", "tests/auth/**"],
            acceptance_criteria=["all claims cited", "psi scored"],
        ),
        HandoffTask(
            task_id="task-2",
            objective="Mine the corpus for counter-evidence",
            file_patterns=["corpus/**"],
            acceptance_criteria=["at least 3 independent lineages"],
        ),
    ]


def test_build_handoff_manifest_structure() -> None:
    manifest = build_handoff_manifest(
        session_id="s1",
        objective="Research the auth question",
        tasks=_tasks(),
        generated_at=GENERATED_AT,
    )
    assert manifest["schema_version"] == "1.0"
    assert manifest["tool"] == "crucible"
    assert manifest["session_id"] == "s1"
    assert manifest["objective"] == "Research the auth question"
    assert manifest["generated_at"] == GENERATED_AT
    plan = manifest["visceral_plan"]
    assert plan["target"] == "visceral"
    tasks = plan["tasks"]
    assert [t["task_id"] for t in tasks] == ["task-1", "task-2"]
    assert tasks[0]["file_patterns"] == ["src/auth/**", "tests/auth/**"]
    assert tasks[0]["acceptance_criteria"] == ["all claims cited", "psi scored"]


def test_handoff_json_deterministic() -> None:
    """Same input -> byte-identical JSON (sorted keys, fixed indent)."""
    kwargs = dict(
        session_id="s1",
        objective="obj",
        tasks=_tasks(),
        generated_at=GENERATED_AT,
    )
    first = handoff_json(build_handoff_manifest(**kwargs))
    second = handoff_json(build_handoff_manifest(**kwargs))
    assert first == second
    assert first.endswith("\n")
    # Round-trips as JSON.
    assert json.loads(first)["session_id"] == "s1"


def test_write_handoff_manifest_atomic_and_deterministic(tmp_path: Path) -> None:
    session = ensure_session_layout(tmp_path, "s1")
    manifest = build_handoff_manifest(
        session_id="s1", objective="obj", tasks=_tasks(), generated_at=GENERATED_AT
    )
    path = write_handoff_manifest(session, manifest)
    assert path == session / HANDOFF_FILENAME
    assert path.is_file()
    assert path.read_text(encoding="utf-8") == handoff_json(manifest)
    # Atomic write leaves no temp files behind.
    leftovers = [p.name for p in session.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    # Rewriting with the same manifest converges on identical bytes.
    again = write_handoff_manifest(session, manifest)
    assert again.read_text(encoding="utf-8") == handoff_json(manifest)


def test_build_handoff_manifest_rejects_bad_input() -> None:
    with pytest.raises(CrucibleError):
        build_handoff_manifest(
            session_id="../escape", objective="obj", tasks=_tasks(), generated_at=GENERATED_AT
        )
    with pytest.raises(CrucibleError):
        build_handoff_manifest(
            session_id="s1",
            objective="obj",
            tasks=[HandoffTask("bad id!", "obj", ["src/**"], ["c"])],
            generated_at=GENERATED_AT,
        )
    with pytest.raises(CrucibleError):
        build_handoff_manifest(
            session_id="s1",
            objective="obj",
            tasks=[HandoffTask("t1", "obj", [".git/**"], ["c"])],
            generated_at=GENERATED_AT,
        )
    with pytest.raises(CrucibleError):
        build_handoff_manifest(
            session_id="s1", objective="", tasks=_tasks(), generated_at=GENERATED_AT
        )


def test_write_handoff_manifest_uses_db_atomic_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The handoff write goes through db.write_file_atomic (bounded retry)."""
    session = ensure_session_layout(tmp_path, "s1")
    calls: list[Path] = []
    real = db.write_file_atomic

    def spy(path: Path, content: str) -> None:
        calls.append(path)
        real(path, content)

    monkeypatch.setattr(db, "write_file_atomic", spy)
    manifest = build_handoff_manifest(
        session_id="s1", objective="obj", tasks=_tasks(), generated_at=GENERATED_AT
    )
    write_handoff_manifest(session, manifest)
    assert calls == [session / HANDOFF_FILENAME]
