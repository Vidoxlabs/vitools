"""Tests for visceral.handoff (R4-M2): crucible handoff.json ingestion.

Covers: valid handoff parsing into TaskSpec list, schema_version rejection,
wrong target rejection, empty tasks rejection, path traversal rejection,
symlink escape rejection, and missing file handling. All tests use
tmp_path fake roots.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from visceral.errors import VisceralError
from visceral.handoff import load_handoff


def _write_handoff(root: Path, manifest: dict[str, object], name: str = "handoff.json") -> Path:
    """Write a handoff.json manifest into the root; return its path."""
    path = root / name
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _valid_manifest() -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "tool": "crucible",
        "session_id": "sess-abc123",
        "objective": "Build the feature",
        "generated_at": "2026-01-01T12:00:00.000000+00:00",
        "visceral_plan": {
            "target": "visceral",
            "instruction": "Execute each task spec with a visceral swarm.",
            "tasks": [
                {
                    "task_id": "task-a",
                    "objective": "Implement feature A",
                    "file_patterns": ["src/a/**"],
                    "acceptance_criteria": ["A works", "A is tested"],
                },
                {
                    "task_id": "task-b",
                    "objective": "Implement feature B",
                    "file_patterns": ["src/b/**"],
                    "acceptance_criteria": ["B works"],
                },
            ],
        },
    }


def test_load_handoff_valid_manifest(tmp_path: Path) -> None:
    """A valid crucible handoff.json parses into the expected TaskSpec list."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    path = _write_handoff(root, _valid_manifest())
    tasks = load_handoff(path, root)
    assert len(tasks) == 2
    assert tasks[0].task_id == "task-a"
    assert tasks[0].title == "Implement feature A"
    assert tasks[0].patterns == ["src/a/**"]
    assert tasks[0].depends_on == []
    assert tasks[0].acceptance == ["A works", "A is tested"]
    assert tasks[1].task_id == "task-b"
    assert tasks[1].title == "Implement feature B"
    assert tasks[1].patterns == ["src/b/**"]
    assert tasks[1].acceptance == ["B works"]


def test_load_handoff_rejects_wrong_schema_version(tmp_path: Path) -> None:
    """schema_version != '1.0' raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["schema_version"] = "2.0"
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"
    assert excinfo.value.exit_code == 2


def test_load_handoff_rejects_wrong_target(tmp_path: Path) -> None:
    """visceral_plan.target != 'visceral' raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["visceral_plan"] = {  # type: ignore[index]
        "target": "yt-md",
        "instruction": "...",
        "tasks": [],
    }
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_empty_tasks(tmp_path: Path) -> None:
    """Empty tasks list raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["visceral_plan"] = {  # type: ignore[index]
        "target": "visceral",
        "instruction": "...",
        "tasks": [],
    }
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_path_traversal(tmp_path: Path) -> None:
    """file_patterns with '..' traversal raise VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["visceral_plan"]["tasks"][0]["file_patterns"] = ["../etc/passwd"]  # type: ignore[index]
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_absolute_paths(tmp_path: Path) -> None:
    """Absolute file_patterns raise VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["visceral_plan"]["tasks"][0]["file_patterns"] = ["/etc/passwd"]  # type: ignore[index]
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_blocked_folder_patterns(tmp_path: Path) -> None:
    """file_patterns targeting blocked folders raise VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    manifest["visceral_plan"]["tasks"][0]["file_patterns"] = [".git/**"]  # type: ignore[index]
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_symlink_escape(tmp_path: Path) -> None:
    """A file_pattern whose literal prefix escapes via symlink is rejected."""
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (root / "link").symlink_to(outside)
    manifest = _valid_manifest()
    manifest["visceral_plan"]["tasks"][0]["file_patterns"] = ["link/**"]  # type: ignore[index]
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_missing_file(tmp_path: Path) -> None:
    """A nonexistent handoff path raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(root / "nonexistent.json", root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_malformed_json(tmp_path: Path) -> None:
    """Malformed JSON raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "handoff.json"
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_missing_visceral_plan(tmp_path: Path) -> None:
    """Missing visceral_plan key raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    manifest = _valid_manifest()
    del manifest["visceral_plan"]
    path = _write_handoff(root, manifest)
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"


def test_load_handoff_rejects_handoff_outside_root(tmp_path: Path) -> None:
    """A handoff.json path outside the root raises VISCERAL_INVALID_HANDOFF."""
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    path = _write_handoff(outside, _valid_manifest())
    with pytest.raises(VisceralError) as excinfo:
        load_handoff(path, root)
    assert excinfo.value.code == "VISCERAL_INVALID_HANDOFF"
