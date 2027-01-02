"""Tests for the visceral CLI (WO-V1b): commands, exit codes, output shapes.

Covers: --version/--help, usage errors (exit 2), the doctor healthy/unhealthy
mapping (0/5), init-agents, unlock-stale, the full recon -> plan -> run ->
verify -> learn -> status pipeline through the CLI, domain error exit codes
(2/3/4) with clean stderr (never tracebacks), and the argparse choices drift
guards against bootstrap/orchestrator. All tests use tmp_path fake roots.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from visceral import __version__, db
from visceral.bootstrap import HARNESSES
from visceral.cli import (
    BACKEND_CHOICES,
    CHECKPOINT_STATUSES,
    INIT_AGENTS_TARGETS,
    QUOTA_STAGES,
    main,
)
from visceral.dispatch import BACKEND_MODES
from visceral.leases import acquire_lease
from visceral.orchestrator import TASK_STATUSES
from visceral.providers import PROVIDER_STAGES


def _repo(tmp_path: Path) -> Path:
    """A tmp repo root with a .git dir and a small src/ tree."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    return root


def _task_json(task_id: str = "task-a", patterns: list[str] | None = None) -> str:
    return json.dumps(
        {
            "task_id": task_id,
            "title": f"Title {task_id}",
            "patterns": patterns if patterns is not None else ["src/**"],
            "acceptance": [f"{task_id} done"],
        }
    )


# --- version / help / usage ----------------------------------------------------


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """--version prints 'visceral <version>' and exits 0."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"visceral {__version__}"


def test_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """--help exits 0 and lists every subcommand."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for command in (
        "doctor",
        "status",
        "init-agents",
        "unlock-stale",
        "recon",
        "plan",
        "run",
        "claim",
        "checkpoint",
        "verify",
        "learn",
        "resolve-critique",
        "quota",
        "dispatch",
    ):
        assert command in out


def test_no_command_exits_2_with_help_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    """Bare `visceral` prints help to stderr and returns 2."""
    assert main([]) == 2
    assert "usage" in capsys.readouterr().err.lower()


def test_argparse_usage_error_exits_2(tmp_path: Path) -> None:
    """Unknown commands / bad choices are argparse usage errors (exit 2)."""
    with pytest.raises(SystemExit) as excinfo:
        main(["no-such-command"])
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        main(["init-agents", "--target", "no-such-harness", "--root", str(tmp_path)])
    assert excinfo.value.code == 2


# --- doctor -----------------------------------------------------------------------


def test_doctor_json_maps_health_to_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """doctor --json prints the report; exit 0 when healthy, 5 otherwise."""
    root = _repo(tmp_path)
    code = main(["doctor", "--json", "--root", str(root)])
    payload = json.loads(capsys.readouterr().out)
    assert payload["tool"] == "visceral"
    healthy = all(check["ok"] for check in payload["checks"])
    assert code == (0 if healthy else 5)


def test_doctor_unhealthy_root_exits_5_deterministically(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A root that is a plain file fails state checks -> exit 5, clean stderr."""
    root = tmp_path / "afile"
    root.write_text("not a directory", encoding="utf-8")
    code = main(["doctor", "--json", "--root", str(root)])
    captured = capsys.readouterr()
    assert code == 5
    assert "VISCERAL_DOCTOR_FAILED" in captured.err
    assert "Traceback" not in captured.err
    payload = json.loads(captured.out)
    assert "healthy" not in payload  # healthy is a property, not a serialized field


def test_doctor_human_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """doctor without --json prints the human-readable summary."""
    root = _repo(tmp_path)
    main(["doctor", "--root", str(root)])
    out = capsys.readouterr().out
    assert "visceral" in out
    assert "python_version" in out
    assert "healthy:" in out


# --- init-agents / unlock-stale ------------------------------------------------------


def test_init_agents_writes_files_and_json_lists_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """init-agents materializes role files; --json lists written files."""
    root = _repo(tmp_path)
    code = main(["init-agents", "--target", "claude-code", "--root", str(root), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["targets"] == ["claude-code"]
    assert {f["path"] for f in payload["files"]} == {
        f".claude/agents/{role}.md"
        for role in ("visceral-scout", "visceral-critic", "visceral-worker", "visceral-verifier")
    }
    assert all(f["status"] == "written" for f in payload["files"])
    # Idempotent re-run reports unchanged.
    code = main(["init-agents", "--target", "claude-code", "--root", str(root), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert all(f["status"] == "unchanged" for f in payload["files"])


def test_init_agents_auto_without_detection_is_clean_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """auto with no detected harness -> exit 2 (bootstrap invalid), no traceback."""
    root = _repo(tmp_path)
    code = main(["init-agents", "--root", str(root)])
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_BOOTSTRAP_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_unlock_stale_json_on_fresh_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """unlock-stale on a fresh root reaps 0 and creates no state dir."""
    root = _repo(tmp_path)
    code = main(["unlock-stale", "--root", str(root), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reaped"] == 0
    assert not (root / ".visceral").exists()


# --- full pipeline through the CLI -----------------------------------------------------


def test_full_pipeline_through_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """recon -> plan -> run -> verify -> learn -> status all exit 0 via the CLI."""
    root = _repo(tmp_path)
    capsys.readouterr()

    assert main(["recon", "--run-id", "run-1", "--root", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == "run-1"
    assert payload["files_scanned"] == 1

    assert (
        main(
            [
                "plan",
                "--run-id",
                "run-1",
                "--task",
                _task_json(),
                "--root",
                str(root),
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == "run-1"
    assert payload["mode"] == "lite_swarm"  # default triage inputs score 4

    assert main(["run", "--run-id", "run-1", "--root", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["executed"] == ["task-a"]

    assert main(["verify", "--run-id", "run-1", "--root", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verified"] == ["task-a"]

    assert main(["learn", "--run-id", "run-1", "--export", "--root", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["recorded"] == 1
    assert payload["export_path"] is not None
    assert (root / ".visceral" / "learnings.jsonl").is_file()

    assert main(["status", "--run-id", "run-1", "--root", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["runs"][0]["status"] == "ready"
    assert payload["runs"][0]["tasks"][0]["status"] == "verified"
    assert payload["verifications"] == 1


def test_status_json_on_fresh_root_creates_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """status --json on a fresh root: empty report, no .visceral created."""
    root = _repo(tmp_path)
    code = main(["status", "--root", str(root), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["runs"] == []
    assert not (root / ".visceral").exists()


# --- domain error exit codes ------------------------------------------------------------


def test_claim_conflict_exits_4_with_clean_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An overlapping external lease -> exit 4, code in stderr, no traceback."""
    root = _repo(tmp_path)
    capsys.readouterr()
    main(["plan", "--run-id", "run-1", "--task", _task_json(), "--root", str(root)])
    capsys.readouterr()
    conn = db.connect(root)
    try:
        acquire_lease(conn, path_pattern="src/**", holder="external", run_id="other")
    finally:
        conn.close()
    code = main(
        [
            "claim",
            "--run-id",
            "run-1",
            "--task-id",
            "task-a",
            "--holder",
            "worker-1",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 4
    assert "VISCERAL_LEASE_CONFLICT" in captured.err
    assert "Traceback" not in captured.err


def test_claim_unknown_run_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Unknown run id -> exit 2 (task unknown) with the code in stderr."""
    root = _repo(tmp_path)
    code = main(
        [
            "claim",
            "--run-id",
            "nope",
            "--task-id",
            "task-a",
            "--holder",
            "w",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_TASK_UNKNOWN" in captured.err
    assert "Traceback" not in captured.err


def test_checkpoint_invalid_transition_exits_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """pending -> completed via checkpoint -> exit 3 (task state)."""
    root = _repo(tmp_path)
    capsys.readouterr()
    main(["plan", "--run-id", "run-1", "--task", _task_json(), "--root", str(root)])
    capsys.readouterr()
    code = main(
        [
            "checkpoint",
            "--run-id",
            "run-1",
            "--task-id",
            "task-a",
            "--status",
            "completed",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 3
    assert "VISCERAL_TASK_STATE" in captured.err
    assert "Traceback" not in captured.err


def test_plan_invalid_triage_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--estimated-files -1 -> exit 2 with VISCERAL_TRIAGE_INVALID."""
    root = _repo(tmp_path)
    code = main(
        [
            "plan",
            "--run-id",
            "run-1",
            "--task",
            _task_json(),
            "--estimated-files",
            "-1",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_TRIAGE_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_plan_without_tasks_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """plan with no --task/--tasks-file -> exit 2, clean plan-invalid error."""
    root = _repo(tmp_path)
    code = main(["plan", "--run-id", "run-1", "--root", str(root)])
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_PLAN_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_plan_bad_task_json_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Malformed --task JSON -> exit 2, clean error, no traceback."""
    root = _repo(tmp_path)
    code = main(["plan", "--run-id", "run-1", "--task", "{not json", "--root", str(root)])
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_PLAN_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_recon_outside_repo_exits_2_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No --root and no .git above cwd -> exit 2 with VISCERAL_NOT_A_REPO."""
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    monkeypatch.delenv("VISCERAL_ROOT", raising=False)
    code = main(["recon", "--run-id", "run-1"])
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_NOT_A_REPO" in captured.err
    assert "Traceback" not in captured.err


def test_visceral_root_env_override_honored_by_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """VISCERAL_ROOT in the process environment wins over cwd resolution
    (regression: the CLI initially passed env=None, skipping the override)."""
    root = _repo(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    monkeypatch.setenv("VISCERAL_ROOT", str(root))
    code = main(["status", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["root"] == str(root.resolve())
    code = main(["doctor", "--json"])
    assert code in (0, 5)  # health depends on the machine; the root must be right
    payload = json.loads(capsys.readouterr().out)
    assert payload["root"] == str(root.resolve())


# --- plan --from-handoff -------------------------------------------------------------------


def _write_crucible_handoff(root: Path, *, session_id: str = "sess-abc123") -> Path:
    """Write a valid crucible handoff.json into the root; return its path."""
    manifest = {
        "schema_version": "1.0",
        "tool": "crucible",
        "session_id": session_id,
        "objective": "Build the feature",
        "generated_at": "2026-01-01T12:00:00.000000+00:00",
        "visceral_plan": {
            "target": "visceral",
            "instruction": "Execute each task spec with a visceral swarm.",
            "tasks": [
                {
                    "task_id": "task-a",
                    "objective": "Implement feature A",
                    "file_patterns": ["src/**"],
                    "acceptance_criteria": ["A works"],
                },
            ],
        },
    }
    path = root / "handoff.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_plan_from_handoff_creates_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """plan --from-handoff loads tasks from a crucible handoff.json."""
    root = _repo(tmp_path)
    handoff_path = _write_crucible_handoff(root)
    code = main(
        [
            "plan",
            "--run-id",
            "run-h",
            "--from-handoff",
            str(handoff_path),
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == "run-h"
    assert len(payload["tasks"]) == 1
    assert payload["tasks"][0]["task_id"] == "task-a"
    assert payload["tasks"][0]["title"] == "Implement feature A"
    assert payload["tasks"][0]["patterns"] == ["src/**"]
    assert payload["tasks"][0]["acceptance"] == ["A works"]


def test_plan_from_handoff_records_provenance(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """plan --from-handoff records handoff provenance in runs.meta_json."""
    root = _repo(tmp_path)
    handoff_path = _write_crucible_handoff(root, session_id="sess-xyz789")
    capsys.readouterr()
    code = main(
        [
            "plan",
            "--run-id",
            "run-h",
            "--from-handoff",
            str(handoff_path),
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    capsys.readouterr()
    conn = db.connect(root)
    try:
        row = conn.execute("SELECT meta_json FROM runs WHERE run_id = 'run-h'").fetchone()
        assert row is not None
        meta = json.loads(row["meta_json"])
        assert "handoff" in meta
        assert meta["handoff"]["tool"] == "crucible"
        assert meta["handoff"]["session_id"] == "sess-xyz789"
        assert "source_path" in meta["handoff"]
    finally:
        conn.close()


def test_plan_from_handoff_composable_with_task(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """plan --from-handoff composes with --task (both task sources merge)."""
    root = _repo(tmp_path)
    handoff_path = _write_crucible_handoff(root)
    code = main(
        [
            "plan",
            "--run-id",
            "run-h",
            "--from-handoff",
            str(handoff_path),
            "--task",
            _task_json("task-b"),
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    task_ids = {t["task_id"] for t in payload["tasks"]}
    assert task_ids == {"task-a", "task-b"}


def test_plan_from_handoff_invalid_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """plan --from-handoff with an invalid handoff -> exit 2, clean error."""
    root = _repo(tmp_path)
    bad_path = root / "bad-handoff.json"
    bad_path.write_text('{"schema_version": "99.0"}', encoding="utf-8")
    code = main(
        [
            "plan",
            "--run-id",
            "run-h",
            "--from-handoff",
            str(bad_path),
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_INVALID_HANDOFF" in captured.err
    assert "Traceback" not in captured.err


def test_plan_from_handoff_missing_file_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """plan --from-handoff with a missing file -> exit 2, clean error."""
    root = _repo(tmp_path)
    code = main(
        [
            "plan",
            "--run-id",
            "run-h",
            "--from-handoff",
            str(root / "nonexistent.json"),
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_INVALID_HANDOFF" in captured.err
    assert "Traceback" not in captured.err


# --- resolve-critique --------------------------------------------------------------------


def _full_swarm_plan_with_blocker(root: Path) -> str:
    """Create a full_swarm plan with one blocker critique; return critique_id."""
    from visceral.planner import Critique, PlanSpec, TaskSpec, create_plan, list_critiques
    from visceral.triage import assess_complexity

    triage = assess_complexity(estimated_files=21, cross_module=3, ambiguity_level=3, risk_level=0)

    def critic(request: object) -> list[Critique]:
        return [Critique(critic="red-team", verdict="blocker", detail="too broad")]

    spec = PlanSpec(
        run_id="run-full",
        triage=triage,
        tasks=[TaskSpec(task_id="task-a", title="A", patterns=["src/**"])],
    )
    create_plan(root, spec, critic=critic)  # type: ignore[arg-type]
    conn = db.connect(root)
    try:
        return list_critiques(conn, run_id="run-full")[0].critique_id
    finally:
        conn.close()


def test_resolve_critique_cli_resolves_and_finalizes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """resolve-critique resolves the blocker and finalizes the run (exit 0)."""
    root = _repo(tmp_path)
    critique_id = _full_swarm_plan_with_blocker(root)
    capsys.readouterr()
    code = main(
        [
            "resolve-critique",
            "--run-id",
            "run-full",
            "--critique-id",
            critique_id,
            "--note",
            "scope narrowed",
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == "run-full"
    assert payload["critiques"][0]["resolved_at"] is not None
    assert payload["critiques"][0]["resolution_note"] == "scope narrowed"


def test_resolve_critique_cli_no_finalize(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--no-finalize resolves the critique but leaves the run in planning."""
    root = _repo(tmp_path)
    critique_id = _full_swarm_plan_with_blocker(root)
    capsys.readouterr()
    code = main(
        [
            "resolve-critique",
            "--run-id",
            "run-full",
            "--critique-id",
            critique_id,
            "--no-finalize",
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["critiques"][0]["resolved_at"] is not None
    conn = db.connect(root)
    try:
        run = conn.execute("SELECT status FROM runs WHERE run_id = 'run-full'").fetchone()
        assert run is not None and run["status"] == "planning"
    finally:
        conn.close()


def test_resolve_critique_cli_unknown_run_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unknown run_id -> exit 2 with VISCERAL_PLAN_INVALID, no traceback."""
    root = _repo(tmp_path)
    code = main(
        [
            "resolve-critique",
            "--run-id",
            "nope",
            "--critique-id",
            "x",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_PLAN_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_resolve_critique_cli_unknown_critique_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unknown critique_id -> exit 2 with VISCERAL_PLAN_INVALID."""
    root = _repo(tmp_path)
    capsys.readouterr()
    main(["plan", "--run-id", "run-1", "--task", _task_json(), "--root", str(root)])
    capsys.readouterr()
    code = main(
        [
            "resolve-critique",
            "--run-id",
            "run-1",
            "--critique-id",
            "no-such-critique",
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_PLAN_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_resolve_critique_in_help_output(capsys: pytest.CaptureFixture[str]) -> None:
    """--help lists the resolve-critique subcommand."""
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    assert "resolve-critique" in capsys.readouterr().out


# --- drift guards ------------------------------------------------------------------------


def test_init_agents_targets_match_bootstrap_harnesses() -> None:
    """The CLI's hardcoded target choices stay in sync with bootstrap.HARNESSES."""
    assert list(INIT_AGENTS_TARGETS) == ["auto", *HARNESSES]


def test_checkpoint_statuses_match_orchestrator() -> None:
    """The CLI's hardcoded status choices stay in sync with TASK_STATUSES."""
    assert list(CHECKPOINT_STATUSES) == list(TASK_STATUSES)


def test_backend_and_quota_stage_choices_match_dispatch_and_providers() -> None:
    """The CLI's backend and quota stage tuples match dispatch/providers constants."""
    assert list(BACKEND_CHOICES) == list(BACKEND_MODES)
    assert list(QUOTA_STAGES) == list(PROVIDER_STAGES)


def test_quota_json_on_fresh_root_creates_no_state_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`visceral quota --json` is read-only on a fresh root (no .visceral created)."""
    root = _repo(tmp_path)
    code = main(["quota", "--stage", "implement", "--root", str(root), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["policy_source"] == "builtin"
    assert payload["stage"] == "implement"
    assert isinstance(payload["providers"], list)
    assert not (root / ".visceral").exists()


def test_quota_invalid_providers_config_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing --providers-config file exits 2 with VISCERAL_CONFIG_INVALID."""
    root = _repo(tmp_path)
    code = main(
        [
            "quota",
            "--providers-config",
            str(root / "missing-providers.toml"),
            "--root",
            str(root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "VISCERAL_CONFIG_INVALID" in captured.err
    assert "Traceback" not in captured.err


def test_dispatch_noop_pipeline_through_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`visceral dispatch` with default --backend noop runs full waterfall offline."""
    root = _repo(tmp_path)
    code = main(
        [
            "dispatch",
            "--run-id",
            "run-dispatch-noop",
            "--task",
            _task_json(),
            "--export-learnings",
            "--root",
            str(root),
            "--json",
        ]
    )
    assert code == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["run_id"] == "run-dispatch-noop"
    assert receipt["backend"] == "noop"
    assert receipt["executed"] == ["task-a"]
    assert receipt["verified"] == ["task-a"]
    assert receipt["failed"] == []
    assert receipt["provider_assignments"] == []
    assert receipt["lease_violations"] == []
    assert (root / ".visceral" / "learnings.jsonl").is_file()
