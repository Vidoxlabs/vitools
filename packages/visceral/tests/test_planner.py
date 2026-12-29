"""Tests for visceral.planner (WO-V1a).

Covers: pattern validation wired through paths.validate_rel_pattern, Kahn
topological wave assignment, deterministic intra-wave overlap auto-deferral,
the full-swarm Red-Team blocker critique gate (fail-closed finalize), plan
document bytes, Worker Handoff Packet persistence, and run/task/event rows.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from visceral import db
from visceral.errors import VisceralError
from visceral.leases import patterns_overlap
from visceral.planner import (
    Critique,
    CritiqueInput,
    CritiqueRecord,
    HandoffPacket,
    PlannedTask,
    PlanResult,
    PlanSpec,
    TaskSpec,
    assign_waves,
    create_plan,
    finalize_plan,
    list_critiques,
    load_handoff_packets,
    load_plan,
    resolve_critique,
)
from visceral.triage import TriageResult, assess_complexity

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _triage(mode: str) -> TriageResult:
    """A triage result in the requested mode band (fast 0-2, lite 3-5, full 6-12)."""
    if mode == "fast_path":
        return assess_complexity(estimated_files=1, cross_module=0, ambiguity_level=0, risk_level=0)
    if mode == "lite_swarm":
        return assess_complexity(estimated_files=9, cross_module=2, ambiguity_level=1, risk_level=0)
    if mode == "full_swarm":
        return assess_complexity(
            estimated_files=21, cross_module=3, ambiguity_level=3, risk_level=0
        )
    raise ValueError(f"unknown mode {mode}")


def _task(
    task_id: str,
    patterns: list[str] | None = None,
    depends_on: list[str] | None = None,
) -> TaskSpec:
    return TaskSpec(
        task_id=task_id,
        title=f"Title {task_id}",
        patterns=patterns if patterns is not None else [f"src/{task_id}/**"],
        depends_on=depends_on if depends_on is not None else [],
        acceptance=[f"{task_id} acceptance"],
    )


def _spec(run_id: str, tasks: list[TaskSpec], mode: str = "lite_swarm") -> PlanSpec:
    return PlanSpec(run_id=run_id, triage=_triage(mode), tasks=tasks)


def _waves(planned: list[PlannedTask]) -> dict[str, int]:
    return {task.task_id: task.wave for task in planned}


def _conn(root: Path) -> sqlite3.Connection:
    return db.connect(root)


# --- pure wave assignment -------------------------------------------------


def test_linear_chain_gets_increasing_waves() -> None:
    """a -> b -> c assigns waves 0, 1, 2 (dependencies in earlier waves)."""
    planned = assign_waves([_task("a"), _task("b", depends_on=["a"]), _task("c", depends_on=["b"])])
    assert _waves(planned) == {"a": 0, "b": 1, "c": 2}


def test_diamond_dependencies() -> None:
    """Diamond: a; b,c depend on a; d depends on b,c -> waves 0,1,1,2."""
    planned = assign_waves(
        [
            _task("a"),
            _task("b", depends_on=["a"]),
            _task("c", depends_on=["a"]),
            _task("d", depends_on=["b", "c"]),
        ]
    )
    assert _waves(planned) == {"a": 0, "b": 1, "c": 1, "d": 2}


def test_independent_disjoint_tasks_share_wave_zero() -> None:
    """Independent tasks with disjoint patterns run concurrently in wave 0."""
    planned = assign_waves([_task("a"), _task("b")])
    assert _waves(planned) == {"a": 0, "b": 0}


def test_intra_wave_overlap_defers_later_task_id() -> None:
    """Overlapping patterns in one wave defer the lexicographically later task.

    Deferral ordering is stable by task_id, NOT input order: passing [b, a]
    still assigns a=0, b=1.
    """
    overlapping = ["src/**"]
    planned = assign_waves([_task("b", patterns=overlapping), _task("a", patterns=overlapping)])
    assert _waves(planned) == {"a": 0, "b": 1}


def test_overlap_deferral_chains_three_tasks() -> None:
    """Three mutually overlapping independent tasks serialize into waves 0,1,2."""
    planned = assign_waves([_task(t, patterns=["src/**"]) for t in ("c", "a", "b")])
    assert _waves(planned) == {"a": 0, "b": 1, "c": 2}


def test_deferral_respects_dependencies() -> None:
    """A deferred task's dependents start after it; disjoint tasks still pack.

    a(src/**) and b(src/**) are independent -> a=0, b=1 (deferred).
    c(docs/**, depends on a) -> base wave 1, disjoint from b -> stays wave 1.
    d(depends on b) -> base wave 2.
    """
    planned = assign_waves(
        [
            _task("a", patterns=["src/**"]),
            _task("b", patterns=["src/**"]),
            _task("c", patterns=["docs/**"], depends_on=["a"]),
            _task("d", patterns=["tests/**"], depends_on=["b"]),
        ]
    )
    assert _waves(planned) == {"a": 0, "b": 1, "c": 1, "d": 2}
    by_wave: dict[int, list[PlannedTask]] = {}
    for task in planned:
        by_wave.setdefault(task.wave, []).append(task)
    # No two tasks in the same wave may have overlapping patterns.
    for members in by_wave.values():
        for i, first in enumerate(members):
            for second in members[i + 1 :]:
                for pat_a in first.patterns:
                    for pat_b in second.patterns:
                        assert not patterns_overlap(pat_a, pat_b)


def test_assign_waves_is_deterministic() -> None:
    """Repeated runs on the same input produce identical wave assignments."""
    tasks = [
        _task("b", patterns=["src/**"]),
        _task("a", patterns=["src/**"]),
        _task("c", depends_on=["a"], patterns=["docs/**"]),
    ]
    first = assign_waves(tasks)
    for _ in range(20):
        assert assign_waves(tasks) == first


def test_dependency_cycle_raises_plan_invalid_naming_cycle() -> None:
    """A cycle fails cleanly with VISCERAL_PLAN_INVALID naming the cycle."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a", depends_on=["b"]), _task("b", depends_on=["a"])])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert excinfo.value.exit_code == 2
    message = excinfo.value.message
    assert "a" in message and "b" in message and "->" in message


def test_three_node_cycle_raises() -> None:
    """a -> b -> c -> a is reported as a cycle, never a hang."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves(
            [
                _task("a", depends_on=["c"]),
                _task("b", depends_on=["a"]),
                _task("c", depends_on=["b"]),
            ]
        )
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


def test_self_dependency_raises() -> None:
    """A task depending on itself is rejected cleanly."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a", depends_on=["a"])])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


def test_unknown_dependency_raises() -> None:
    """depends_on referencing a missing task id is a clean plan error."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a", depends_on=["ghost"])])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert "ghost" in excinfo.value.message


def test_duplicate_task_id_raises() -> None:
    """Duplicate task ids are rejected."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a"), _task("a")])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


def test_invalid_task_id_slug_raises() -> None:
    """task_id must be a path-safe slug."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a/b")])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


@pytest.mark.parametrize(
    "pattern",
    [
        "/absolute/**",
        "../traversal/**",
        "a/../b",
        ".git/config",
        ".visceral/**",
        ".visceral/state.db",
        "a//b",
        "",
    ],
)
def test_invalid_patterns_raise_plan_invalid(pattern: str) -> None:
    """Every pattern is validated through paths.validate_rel_pattern."""
    with pytest.raises(VisceralError) as excinfo:
        assign_waves([_task("a", patterns=[pattern])])
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


# --- create_plan: persistence, plan file, handoff packets ------------------


def test_create_plan_persists_run_tasks_and_events(tmp_path: Path) -> None:
    """create_plan inserts the runs row, tasks rows, and plan lifecycle events."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a"), _task("b", depends_on=["a"])])
    result = create_plan(root, spec, now=T0)
    assert isinstance(result, PlanResult)
    assert result.run_id == "run-1"
    assert result.mode == "lite_swarm"
    assert result.plan_file == ".visceral/plans/run-1.md"
    conn = _conn(root)
    try:
        run = conn.execute("SELECT mode, status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None
        assert run["mode"] == "lite_swarm"
        assert run["status"] == "planning"
        tasks = conn.execute(
            "SELECT task_id, wave, status FROM tasks WHERE run_id = 'run-1' ORDER BY task_id"
        ).fetchall()
        assert [(row["task_id"], row["wave"], row["status"]) for row in tasks] == [
            ("a", 0, "pending"),
            ("b", 1, "pending"),
        ]
        kinds = [
            row["kind"]
            for row in conn.execute(
                "SELECT kind FROM events WHERE run_id = 'run-1' ORDER BY event_id"
            ).fetchall()
        ]
        assert "plan_created" in kinds
    finally:
        conn.close()


def test_create_plan_writes_markdown_plan_file(tmp_path: Path) -> None:
    """The plan document lands at .visceral/plans/<run_id>.md with all sections."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a"), _task("b", depends_on=["a"])], mode="full_swarm")
    create_plan(root, spec, now=T0)
    plan_path = root / ".visceral" / "plans" / "run-1.md"
    assert plan_path.is_file()
    text = plan_path.read_text(encoding="utf-8")
    assert "run-1" in text
    assert "full_swarm" in text
    assert "git_worktree" in text  # score 9 -> worktree isolation
    assert "Wave 0" in text and "Wave 1" in text
    assert "`a`" in text and "`b`" in text
    assert "src/a/**" in text
    assert "a acceptance" in text
    assert "## Critiques" in text
    # Atomic write: no temp files left behind.
    leftovers = [p.name for p in plan_path.parent.iterdir() if p.name != "run-1.md"]
    assert leftovers == []


def test_plan_file_bytes_are_deterministic(tmp_path: Path) -> None:
    """Same input (incl. injected now and critic) -> identical plan bytes."""

    def critic(request: CritiqueInput) -> list[Critique]:
        return [Critique(task_id="a", critic="red-team", verdict="info", detail="looks fine")]

    spec = _spec("run-1", [_task("a"), _task("b", depends_on=["a"])], mode="full_swarm")
    root_one = tmp_path / "r1"
    root_two = tmp_path / "r2"
    result_one = create_plan(root_one, spec, critic=critic, now=T0)
    result_two = create_plan(root_two, spec, critic=critic, now=T0)
    bytes_one = (root_one / ".visceral" / "plans" / "run-1.md").read_bytes()
    bytes_two = (root_two / ".visceral" / "plans" / "run-1.md").read_bytes()
    assert bytes_one == bytes_two
    assert result_one == result_two


def test_handoff_packets_are_persisted_per_task(tmp_path: Path) -> None:
    """Each tasks.meta_json carries the Worker Handoff Packet for WO-V1b."""
    root = tmp_path / "repo"
    spec = _spec(
        "run-1",
        [_task("a", patterns=["src/a/**", "src/shared/**"]), _task("b", depends_on=["a"])],
        mode="full_swarm",
    )
    create_plan(root, spec, now=T0)
    conn = _conn(root)
    try:
        packets = load_handoff_packets(conn, run_id="run-1")
        assert [p.task_id for p in packets] == ["a", "b"]
        first = packets[0]
        assert isinstance(first, HandoffPacket)
        assert first.run_id == "run-1"
        assert first.title == "Title a"
        assert first.patterns == ["src/a/**", "src/shared/**"]
        assert first.wave == 0
        assert first.depends_on == []
        assert first.acceptance == ["a acceptance"]
        assert first.mode == "full_swarm"
        assert packets[1].wave == 1
        assert packets[1].depends_on == ["a"]
        # The raw column holds the packet JSON.
        row = conn.execute(
            "SELECT meta_json FROM tasks WHERE run_id = 'run-1' AND task_id = 'a'"
        ).fetchone()
        assert row is not None
        payload = json.loads(row["meta_json"])
        assert payload["task_id"] == "a"
        assert payload["wave"] == 0
    finally:
        conn.close()


@pytest.mark.skipif(sys.platform == "win32", reason="symlink needs privileges on win32")
def test_create_plan_rejects_symlink_escape(tmp_path: Path) -> None:
    """Root-aware pattern validation rejects literal prefixes escaping via symlink."""
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    spec = _spec("run-1", [_task("a", patterns=["link/evil/**"])])
    with pytest.raises(VisceralError) as excinfo:
        create_plan(root, spec, now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert not (root / ".visceral" / "plans" / "run-1.md").exists()


def test_create_plan_rejects_bad_run_id(tmp_path: Path) -> None:
    """run_id must be a path-safe slug (it becomes a file name)."""
    root = tmp_path / "repo"
    for bad in ("../evil", "a/b", "", ".hidden"):
        spec = PlanSpec(run_id=bad, triage=_triage("lite_swarm"), tasks=[_task("a")])
        with pytest.raises(VisceralError) as excinfo:
            create_plan(root, spec, now=T0)
        assert excinfo.value.code == "VISCERAL_PLAN_INVALID", bad


def test_load_plan_roundtrips(tmp_path: Path) -> None:
    """load_plan rebuilds the same PlanResult create_plan returned."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a"), _task("b", depends_on=["a"])])
    created = create_plan(root, spec, now=T0)
    conn = _conn(root)
    try:
        loaded = load_plan(conn, run_id="run-1")
        assert loaded == created
    finally:
        conn.close()


def test_load_plan_unknown_run_raises(tmp_path: Path) -> None:
    """load_plan on a missing run id is a clean plan error."""
    root = tmp_path / "repo"
    create_plan(root, _spec("run-1", [_task("a")]), now=T0)
    conn = _conn(root)
    try:
        with pytest.raises(VisceralError) as excinfo:
            load_plan(conn, run_id="nope")
        assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    finally:
        conn.close()


# --- full-swarm Red-Team blocker critique gate ------------------------------


def _blocker_critic(request: CritiqueInput) -> list[Critique]:
    return [
        Critique(
            task_id="a",
            critic="red-team",
            verdict="blocker",
            detail="pattern src/** is too broad",
        )
    ]


def test_full_swarm_blocker_gate_fails_closed(tmp_path: Path) -> None:
    """finalize raises VISCERAL_UNRESOLVED_BLOCKERS while a blocker is unresolved."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critiques = list_critiques(conn, run_id="run-1")
        assert len(critiques) == 1
        critique = critiques[0]
        assert isinstance(critique, CritiqueRecord)
        assert critique.verdict == "blocker"
        assert critique.critic == "red-team"
        assert critique.task_id == "a"
        assert critique.resolved_at is None
        assert critique.resolved is False
        with pytest.raises(VisceralError) as excinfo:
            finalize_plan(conn, run_id="run-1", now=T0)
        assert excinfo.value.code == "VISCERAL_UNRESOLVED_BLOCKERS"
        assert excinfo.value.exit_code == 3
        assert critique.critique_id in excinfo.value.message
        # Fail closed: the run stays in planning.
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "planning"
    finally:
        conn.close()


def test_gate_succeeds_once_blockers_resolved(tmp_path: Path) -> None:
    """Resolving every blocker lets finalize succeed and marks the run ready."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critique = list_critiques(conn, run_id="run-1")[0]
        assert resolve_critique(conn, critique_id=critique.critique_id, now=T0) is True
        # Resolution is recorded in the table.
        row = conn.execute(
            "SELECT resolved_at FROM plan_critiques WHERE critique_id = ?",
            (critique.critique_id,),
        ).fetchone()
        assert row is not None and row["resolved_at"] is not None
        # Resolving twice is a no-op returning False.
        assert resolve_critique(conn, critique_id=critique.critique_id, now=T0) is False
        result = finalize_plan(conn, run_id="run-1", now=T0)
        assert result.run_id == "run-1"
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "ready"
        kinds = [
            r["kind"]
            for r in conn.execute(
                "SELECT kind FROM events WHERE run_id = 'run-1' ORDER BY event_id"
            ).fetchall()
        ]
        assert "plan_finalized" in kinds
        assert "critique_resolved" in kinds
        # The resolved critique shows in the loaded plan.
        loaded = load_plan(conn, run_id="run-1")
        assert loaded.critiques[0].resolved is True
    finally:
        conn.close()


def test_non_blocker_verdicts_do_not_block(tmp_path: Path) -> None:
    """warning/info critiques never hold the gate."""

    def critic(request: CritiqueInput) -> list[Critique]:
        return [
            Critique(task_id="a", critic="red-team", verdict="warning", detail="w"),
            Critique(task_id=None, critic="red-team", verdict="info", detail="i"),
        ]

    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=critic, now=T0)
    conn = _conn(root)
    try:
        assert len(list_critiques(conn, run_id="run-1")) == 2
        result = finalize_plan(conn, run_id="run-1", now=T0)
        assert result.run_id == "run-1"
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "ready"
    finally:
        conn.close()


def test_critic_is_not_called_for_non_full_swarm(tmp_path: Path) -> None:
    """The Red-Team gate is skipped outside full_swarm: the critic never runs."""
    calls: list[CritiqueInput] = []

    def critic(request: CritiqueInput) -> list[Critique]:
        calls.append(request)
        return [Critique(task_id="a", critic="red-team", verdict="blocker", detail="b")]

    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="lite_swarm")
    create_plan(root, spec, critic=critic, now=T0)
    assert calls == []
    conn = _conn(root)
    try:
        assert list_critiques(conn, run_id="run-1") == []
        finalize_plan(conn, run_id="run-1", now=T0)
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "ready"
    finally:
        conn.close()


def test_gate_skipped_for_non_full_swarm_even_with_blocker_row(tmp_path: Path) -> None:
    """The gate keys off runs.mode: a lite_swarm run finalizes despite a blocker row."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="lite_swarm")
    create_plan(root, spec, now=T0)
    conn = _conn(root)
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO plan_critiques"
                " (critique_id, run_id, task_id, critic, verdict, detail_json,"
                " created_at, resolved_at)"
                " VALUES ('c-manual', 'run-1', 'a', 'red-team', 'blocker', '{}', ?, NULL)",
                (db.utcnow_iso(),),
            )
        result = finalize_plan(conn, run_id="run-1", now=T0)
        assert result.run_id == "run-1"
    finally:
        conn.close()


def test_critic_receives_planned_waves(tmp_path: Path) -> None:
    """The critic seam sees the final wave layout, mode, and score."""
    seen: list[CritiqueInput] = []

    def critic(request: CritiqueInput) -> list[Critique]:
        seen.append(request)
        return []

    root = tmp_path / "repo"
    spec = _spec(
        "run-1",
        [_task("b", patterns=["src/**"]), _task("a", patterns=["src/**"])],
        mode="full_swarm",
    )
    create_plan(root, spec, critic=critic, now=T0)
    assert len(seen) == 1
    request = seen[0]
    assert request.run_id == "run-1"
    assert request.mode == "full_swarm"
    assert request.score == 9
    assert _waves(request.tasks) == {"a": 0, "b": 1}


def test_full_swarm_without_critic_records_no_critiques(tmp_path: Path) -> None:
    """A full_swarm plan created without a critic has no critiques to block on."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, now=T0)
    conn = _conn(root)
    try:
        assert list_critiques(conn, run_id="run-1") == []
        finalize_plan(conn, run_id="run-1", now=T0)
    finally:
        conn.close()


def test_finalize_unknown_run_raises(tmp_path: Path) -> None:
    """finalize on a missing run id is a clean plan error."""
    root = tmp_path / "repo"
    create_plan(root, _spec("run-1", [_task("a")]), now=T0)
    conn = _conn(root)
    try:
        with pytest.raises(VisceralError) as excinfo:
            finalize_plan(conn, run_id="nope", now=T0)
        assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    finally:
        conn.close()


def test_resolve_critique_with_note_stores_resolution_note(tmp_path: Path) -> None:
    """R4-M2: resolve_critique(note=...) stores the note in detail_json."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critique = list_critiques(conn, run_id="run-1")[0]
        assert (
            resolve_critique(
                conn,
                critique_id=critique.critique_id,
                note="fixed pattern scope in revision 2",
                now=T0,
            )
            is True
        )
        # The note is stored inside detail_json alongside the original detail.
        row = conn.execute(
            "SELECT detail_json FROM plan_critiques WHERE critique_id = ?",
            (critique.critique_id,),
        ).fetchone()
        assert row is not None
        parsed = json.loads(row["detail_json"])
        assert parsed["resolution_note"] == "fixed pattern scope in revision 2"
        assert parsed["detail"] == "pattern src/** is too broad"
        # The loaded CritiqueRecord exposes resolution_note.
        loaded = list_critiques(conn, run_id="run-1")[0]
        assert loaded.resolution_note == "fixed pattern scope in revision 2"
        # The critique_resolved event payload carries the note.
        event = conn.execute(
            "SELECT payload_json FROM events WHERE run_id = 'run-1'"
            " AND kind = 'critique_resolved'"
        ).fetchone()
        assert event is not None
        payload = json.loads(event["payload_json"])
        assert payload["note"] == "fixed pattern scope in revision 2"
        assert payload["critique_id"] == critique.critique_id
    finally:
        conn.close()


def test_resolve_critique_without_note_keeps_empty_resolution_note(tmp_path: Path) -> None:
    """R4-M2: backward compat — no note means empty resolution_note everywhere."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critique = list_critiques(conn, run_id="run-1")[0]
        assert resolve_critique(conn, critique_id=critique.critique_id, now=T0) is True
        loaded = list_critiques(conn, run_id="run-1")[0]
        assert loaded.resolution_note == ""
        row = conn.execute(
            "SELECT detail_json FROM plan_critiques WHERE critique_id = ?",
            (critique.critique_id,),
        ).fetchone()
        parsed = json.loads(row["detail_json"])
        assert "resolution_note" not in parsed
        event = conn.execute(
            "SELECT payload_json FROM events WHERE run_id = 'run-1'"
            " AND kind = 'critique_resolved'"
        ).fetchone()
        payload = json.loads(event["payload_json"])
        assert payload["note"] == ""
    finally:
        conn.close()


def test_resolve_critiques_orchestrator_resolves_and_finalizes(tmp_path: Path) -> None:
    """R4-M2: orchestrator.resolve_critiques resolves blockers + finalizes."""
    from visceral.orchestrator import resolve_critiques

    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critique = list_critiques(conn, run_id="run-1")[0]
        critique_id = critique.critique_id
    finally:
        conn.close()
    # finalize=True (default): resolves then finalizes the plan.
    result = resolve_critiques(
        root,
        run_id="run-1",
        critique_ids=[critique_id],
        note="pattern scope fixed",
        now=T0,
    )
    assert result.run_id == "run-1"
    assert result.critiques[0].resolved is True
    assert result.critiques[0].resolution_note == "pattern scope fixed"
    conn = _conn(root)
    try:
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "ready"
        # The plan document was re-rendered with resolved status.
        plan_text = (root / ".visceral" / "plans" / "run-1.md").read_text(encoding="utf-8")
        assert "status: resolved" in plan_text
    finally:
        conn.close()


def test_resolve_critiques_no_finalize_leaves_run_planning(tmp_path: Path) -> None:
    """R4-M2: finalize=False resolves critiques but does not finalize."""
    from visceral.orchestrator import resolve_critiques

    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("a")], mode="full_swarm")
    create_plan(root, spec, critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        critique_id = list_critiques(conn, run_id="run-1")[0].critique_id
    finally:
        conn.close()
    result = resolve_critiques(
        root, run_id="run-1", critique_ids=[critique_id], finalize=False, now=T0
    )
    assert result.critiques[0].resolved is True
    conn = _conn(root)
    try:
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-1'").fetchone()
        assert run is not None and run["status"] == "planning"
    finally:
        conn.close()


def test_resolve_critiques_unknown_run_raises(tmp_path: Path) -> None:
    """R4-M2: unknown run_id raises VISCERAL_PLAN_INVALID."""
    from visceral.orchestrator import resolve_critiques

    root = tmp_path / "repo"
    create_plan(root, _spec("run-1", [_task("a")]), now=T0)
    with pytest.raises(VisceralError) as excinfo:
        resolve_critiques(root, run_id="nope", critique_ids=["x"], now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


def test_resolve_critiques_cross_run_critique_id_raises(tmp_path: Path) -> None:
    """R4-M2: a critique_id from another run raises VISCERAL_PLAN_INVALID."""
    from visceral.orchestrator import resolve_critiques

    root = tmp_path / "repo"
    create_plan(root, _spec("run-1", [_task("a")], mode="full_swarm"), critic=_blocker_critic, now=T0)
    create_plan(root, _spec("run-2", [_task("b")], mode="full_swarm"), critic=_blocker_critic, now=T0)
    conn = _conn(root)
    try:
        run2_critique_id = list_critiques(conn, run_id="run-2")[0].critique_id
    finally:
        conn.close()
    with pytest.raises(VisceralError) as excinfo:
        resolve_critiques(root, run_id="run-1", critique_ids=[run2_critique_id], now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"
    assert run2_critique_id in excinfo.value.message


def test_resolve_critiques_unknown_critique_id_raises(tmp_path: Path) -> None:
    """R4-M2: an unknown critique_id raises VISCERAL_PLAN_INVALID."""
    from visceral.orchestrator import resolve_critiques

    root = tmp_path / "repo"
    create_plan(root, _spec("run-1", [_task("a")]), now=T0)
    with pytest.raises(VisceralError) as excinfo:
        resolve_critiques(root, run_id="run-1", critique_ids=["no-such-critique"], now=T0)
    assert excinfo.value.code == "VISCERAL_PLAN_INVALID"


def test_create_plan_existing_run_ok_clears_leases_and_verifications(
    tmp_path: Path,
) -> None:
    """WO-V3b finding 2: re-planning over an existing run (existing_run_ok)
    deletes that run's leases and verifications inside the same write
    transaction, while the events audit log is preserved."""
    root = tmp_path / "repo"
    spec = _spec("run-1", [_task("task-a", patterns=["src/**"])])
    create_plan(root, spec, now=T0)
    acquired = T0.isoformat(timespec="microseconds")
    expires = (T0 + timedelta(hours=1)).isoformat(timespec="microseconds")
    conn = _conn(root)
    try:
        with db.write_transaction(conn):
            conn.execute(
                "INSERT INTO leases (lease_id, path_pattern, holder, run_id, task_id,"
                " acquired_at, expires_at) VALUES ('lease-1', 'src/**', 'worker-1',"
                " 'run-1', 'task-a', ?, ?)",
                (acquired, expires),
            )
            conn.execute(
                "INSERT INTO verifications (verification_id, run_id, task_id, verifier,"
                " status, evidence_json, created_at) VALUES ('ver-1', 'run-1', 'task-a',"
                " 'v', 'failed', '{}', ?)",
                (acquired,),
            )
    finally:
        conn.close()
    create_plan(root, spec, now=T0, existing_run_ok=True)
    conn = _conn(root)
    try:
        assert (
            conn.execute("SELECT COUNT(*) AS n FROM leases WHERE run_id = 'run-1'").fetchone()["n"]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM verifications WHERE run_id = 'run-1'"
            ).fetchone()["n"]
            == 0
        )
        # Tasks are replaced and the events audit log is preserved.
        assert (
            conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE run_id = 'run-1'").fetchone()["n"]
            == 1
        )
        kinds = [
            str(row["kind"])
            for row in conn.execute(
                "SELECT kind FROM events WHERE run_id = 'run-1' ORDER BY event_id"
            ).fetchall()
        ]
        assert kinds.count("plan_created") == 2
    finally:
        conn.close()
