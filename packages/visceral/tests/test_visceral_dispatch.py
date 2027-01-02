"""Unit and integration tests for visceral.dispatch (headless CLI & cross-lab verify).

Covers:
- Ambient harness-detection environment scrubbing (build_clean_child_env),
- Headless CLI command builders for all 6 harnesses (including codex read-only
  sandbox on recon/verify and antigravity --mode plan rejection),
- HTTP 429 / quota-exhaustion detection, SQLite cooldown recording, and
  automatic fallback from primary to secondary provider,
- Cross-vendor verifier selection (anthropic worker -> non-anthropic verifier)
  plus shell=False deterministic check_cmd execution,
- Lease-containment violation detection leaving the working tree intact,
- End-to-end `visceral dispatch --backend subprocess` and `visceral quota`
  with fake local CLI scripts (zero network or billable LLM calls),
- Lazy-import guarantee that `visceral --help` / `--version` never import
  `visceral.providers` or `visceral.dispatch`.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from visceral import db
from visceral.cli import main
from visceral.dispatch import (
    HARNESS_DETECTION_ENV_VARS,
    CrossLabVerifier,
    SubprocessResult,
    SubprocessWorker,
    TaskProviderAssignment,
    build_clean_child_env,
    build_provider_command,
    detect_rate_limit,
    dispatch_waterfall,
    run_check_command,
    run_spec_advisory,
    task_requests_spec_synthesis,
)
from visceral.errors import VisceralError
from visceral.orchestrator import plan, run, verify
from visceral.planner import HandoffPacket, TaskSpec
from visceral.providers import ProviderSpec, RoutingPolicy, load_provider_states


def _git_repo(tmp_path: Path, name: str = "repo") -> Path:
    """Initialize a real temporary git repository with one tracked file."""
    root = tmp_path / name
    root.mkdir()
    git_env = {
        **os.environ,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_AUTHOR_NAME": "Test Bot",
        "GIT_AUTHOR_EMAIL": "bot@example.invalid",
        "GIT_COMMITTER_NAME": "Test Bot",
        "GIT_COMMITTER_EMAIL": "bot@example.invalid",
    }
    subprocess.run(
        ["git", "init", "-q"],
        cwd=root,
        env=git_env,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "src/app.py", "docs/guide.md"],
        cwd=root,
        env=git_env,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "initial"],
        cwd=root,
        env=git_env,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return root


def _write_executable(path: Path, body: str) -> Path:
    """Write an executable Python helper script for portable offline CLI mocking."""
    script = f"#!{sys.executable}\n" + body
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------------------------------------------------------------------------
# 1. Child environment scrubbing
# ---------------------------------------------------------------------------


def test_build_clean_child_env_strips_all_harness_markers_and_preserves_runtime_vars() -> None:
    """All 7 harness markers are stripped while PATH, HOME, USER, TMPDIR, and XDG stay."""
    dirty_env = {
        "PATH": "/usr/local/bin:/usr/bin",
        "HOME": "/tmp/test-home",
        "USER": "tester",
        "LANG": "en_US.UTF-8",
        "TMPDIR": "/tmp",
        "XDG_CONFIG_HOME": "/tmp/xdg-config",
        "XDG_DATA_HOME": "/tmp/xdg-data",
        "OAUTH_CACHE_DIR": "/tmp/oauth",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CODEX_HOME": "/tmp/fake-codex",
        "CURSOR_AGENT": "1",
        "VIBE_HOME": "/tmp/fake-vibe",
        "ANTIGRAVITY_AGENT": "1",
        "OPENCODE": "1",
    }
    cleaned = build_clean_child_env(dirty_env)
    for marker in HARNESS_DETECTION_ENV_VARS:
        assert marker not in cleaned, f"{marker} should have been stripped"

    assert cleaned["PATH"] == "/usr/local/bin:/usr/bin"
    assert cleaned["HOME"] == "/tmp/test-home"
    assert cleaned["USER"] == "tester"
    assert cleaned["LANG"] == "en_US.UTF-8"
    assert cleaned["TMPDIR"] == "/tmp"
    assert cleaned["XDG_CONFIG_HOME"] == "/tmp/xdg-config"
    assert cleaned["XDG_DATA_HOME"] == "/tmp/xdg-data"
    assert cleaned["OAUTH_CACHE_DIR"] == "/tmp/oauth"


def test_build_clean_child_env_honors_spec_preserve_env() -> None:
    """Markers explicitly listed in spec.preserve_env are retained."""
    spec = ProviderSpec(
        provider_id="codex-default",
        vendor="openai",
        harness="codex",
        binary="codex",
        stages=["implement"],
        preserve_env=("CODEX_HOME",),
    )
    dirty_env = {
        "PATH": "/usr/bin",
        "CLAUDECODE": "1",
        "CODEX_HOME": "/tmp/custom-codex-home",
        "OPENCODE": "1",
    }
    cleaned = build_clean_child_env(dirty_env, spec=spec)
    assert cleaned["CODEX_HOME"] == "/tmp/custom-codex-home"
    assert "CLAUDECODE" not in cleaned
    assert "OPENCODE" not in cleaned


# ---------------------------------------------------------------------------
# 2. Headless CLI command builders
# ---------------------------------------------------------------------------


def test_command_builders_cover_all_six_harnesses(tmp_path: Path) -> None:
    """Every supported harness builds its verified non-interactive argv."""
    msg_file = tmp_path / "last.txt"

    claude = ProviderSpec(
        provider_id="claude-architect",
        vendor="anthropic",
        harness="claude-code",
        binary="claude",
        model="claude-sonnet-4-6",
        stages=["implement"],
        extra_args=["--no-session-persistence"],
    )
    assert build_provider_command(claude, "ship feature") == [
        "claude",
        "-p",
        "ship feature",
        "--output-format",
        "json",
        "--model",
        "claude-sonnet-4-6",
        "--no-session-persistence",
    ]

    codex = ProviderSpec(
        provider_id="codex-default",
        vendor="openai",
        harness="codex",
        binary="codex",
        model="gpt-5-codex",
        stages=["recon", "implement", "verify"],
        extra_args=["--ephemeral"],
    )
    assert build_provider_command(
        codex, "implement task", stage="implement", output_last_message_path=msg_file
    ) == [
        "codex",
        "exec",
        "--sandbox",
        "workspace-write",
        "--json",
        "-o",
        str(msg_file),
        "--model",
        "gpt-5-codex",
        "--ephemeral",
        "implement task",
    ]
    for ro_stage in ("recon", "verify"):
        ro_cmd = build_provider_command(
            codex, "audit diff", stage=ro_stage, output_last_message_path=msg_file
        )
        assert ro_cmd[:5] == ["codex", "exec", "--sandbox", "read-only", "--json"]
        assert ro_cmd[-1] == "audit diff"

    vibe = ProviderSpec(
        provider_id="vibe-workhorse",
        vendor="mistral",
        harness="mistral-vibe",
        binary="vibe",
        stages=["implement"],
    )
    assert build_provider_command(vibe, "draft tests") == ["vibe", "--prompt", "draft tests"]

    agy = ProviderSpec(
        provider_id="agy-recon",
        vendor="google",
        harness="antigravity",
        binary="agy",
        model="gemini-3-pro",
        stages=["recon"],
    )
    assert build_provider_command(agy, "scan workspace", stage="recon") == [
        "agy",
        "-p",
        "--mode",
        "accept-edits",
        "--model",
        "gemini-3-pro",
        "scan workspace",
    ]

    grok = ProviderSpec(
        provider_id="grok-audit",
        vendor="xai",
        harness="grok-build",
        binary="grok",
        stages=["verify"],
    )
    assert build_provider_command(grok, "verify invariants", stage="verify") == [
        "grok",
        "-p",
        "verify invariants",
    ]

    opencode = ProviderSpec(
        provider_id="opencode-router",
        vendor="open-weight",
        harness="opencode",
        binary="opencode",
        model="open-provider/model-a",
        stages=["implement"],
    )
    assert build_provider_command(opencode, "scaffold module") == [
        "opencode",
        "run",
        "--model",
        "open-provider/model-a",
        "scaffold module",
    ]


def test_antigravity_rejects_plan_mode_in_extra_args() -> None:
    """Antigravity headless command builder forbids --mode plan and --mode=plan."""
    for bad_args in (["--mode", "plan"], ["--mode=plan"]):
        spec = ProviderSpec(
            provider_id="agy-bad",
            vendor="google",
            harness="antigravity",
            binary="agy",
            stages=["recon"],
            extra_args=bad_args,
        )
        with pytest.raises(VisceralError) as exc_info:
            build_provider_command(spec, "scan")
        assert exc_info.value.code == "VISCERAL_CONFIG_INVALID"


# ---------------------------------------------------------------------------
# 3. Rate-limit detection & automatic fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_code", "stdout", "stderr", "expected"),
    [
        (429, "", "", True),
        (1, "", "Error: HTTP 429 Too Many Requests", True),
        (1, "", "rate_limit_error: usage limit reached", True),
        (1, "", "RESOURCE_EXHAUSTED: quota exceeded for model", True),
        (1, '{"error": "rate limit exceeded"}', "", True),
        (0, '{"is_error": true, "result": "429 usage limit"}', "", True),
        (0, '{"type": "turn.failed", "error": "quota reached"}', "", True),
        (0, "Implemented quota command and updated docs.", "", False),
        (1, "", "SyntaxError: invalid syntax", False),
    ],
)
def test_detect_rate_limit_patterns(
    exit_code: int,
    stdout: str,
    stderr: str,
    expected: bool,
) -> None:
    """All 7 quota/429 patterns trigger fallback without false positives on exit 0 prose."""
    matched, _ = detect_rate_limit(exit_code, stdout, stderr)
    assert matched is expected


def test_subprocess_worker_429_fallback_records_cooldown_and_succeeds_on_secondary(
    tmp_path: Path,
) -> None:
    """Primary provider hits 429 -> cooldown persisted -> secondary executes task."""
    root = _git_repo(tmp_path)
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="claude-primary",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["implement"],
                priority=10,
                cooldown_seconds_on_limit=1800,
            ),
            ProviderSpec(
                provider_id="codex-secondary",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement"],
                priority=20,
                cooldown_seconds_on_limit=1800,
            ),
        )
    )
    fixed_now = datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC)
    captured_envs: list[dict[str, str]] = []
    invocations: list[tuple[str, ...]] = []

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        captured_envs.append(dict(env))
        invocations.append(tuple(argv))
        if argv[0] == "claude":
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=1,
                stdout="",
                stderr="HTTP 429: rate_limit exceeded (too many requests)",
            )
        (cwd / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout='{"type":"turn.completed"}\n',
            stderr="",
        )

    plan(
        root,
        run_id="run-fallback",
        tasks=[TaskSpec(task_id="task-a", title="Update app", patterns=["src/**"])],
        estimated_files=1,
        cross_module=0,
        ambiguity_level=0,
        risk_level=0,
        now=fixed_now,
    )

    dirty_parent_env = {
        **os.environ,
        "CLAUDECODE": "1",
        "OPENCODE": "1",
        "CODEX_HOME": "/fake/codex",
        "ANTIGRAVITY_AGENT": "1",
    }
    worker = SubprocessWorker(
        root,
        policy=policy,
        env=dirty_parent_env,
        runner=fake_runner,
        which=lambda binary: f"/fake/bin/{binary}",
        now_fn=lambda: fixed_now,
    )
    summary = run(root, run_id="run-fallback", worker=worker, now=fixed_now)
    assert summary.executed == ["task-a"]
    assert summary.failed == []
    assert len(invocations) == 2
    assert invocations[0][0] == "claude"
    assert invocations[1][0] == "codex"

    for child_env in captured_envs:
        for marker in HARNESS_DETECTION_ENV_VARS:
            assert marker not in child_env

    conn = db.connect(root)
    try:
        states = load_provider_states(conn)
        assert states["claude-primary"].cooldown_until == "2027-01-02T12:30:00.000000+00:00"
        assert states["claude-primary"].consecutive_failures == 1
        assert states["codex-secondary"].cooldown_until is None
        assert states["codex-secondary"].window_requests == 1
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. Cross-vendor verifier selection & shell=False check_cmd
# ---------------------------------------------------------------------------


def test_cross_lab_verifier_excludes_worker_vendor_and_runs_check_cmd_without_shell(
    tmp_path: Path,
) -> None:
    """Anthropic worker task is verified by non-anthropic lab regardless of priority."""
    root = _git_repo(tmp_path)
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["implement", "verify"],
                priority=10,
            ),
            ProviderSpec(
                provider_id="codex-verifier",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["verify"],
                priority=50,
            ),
        )
    )
    worker_calls: list[str] = []
    verifier_calls: list[tuple[str, ...]] = []

    def worker_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        worker_calls.append(argv[0])
        (cwd / "src" / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout='{"result": "updated VALUE"}',
            stderr="",
        )

    def verifier_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        verifier_calls.append(tuple(argv))
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout='{"verdict": "passed", "reason": "all acceptance checks met"}',
            stderr="",
        )

    plan(
        root,
        run_id="run-cross",
        tasks=[
            TaskSpec(
                task_id="task-a",
                title="Set VALUE to 42",
                patterns=["src/**"],
                acceptance=["VALUE equals 42"],
            )
        ],
        estimated_files=1,
        cross_module=0,
        ambiguity_level=0,
        risk_level=0,
    )
    worker = SubprocessWorker(
        root,
        policy=policy,
        runner=worker_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    exec_summary = run(root, run_id="run-cross", worker=worker)
    assert exec_summary.executed == ["task-a"]
    assert worker_calls == ["claude"]

    check_cmd = (
        f'{sys.executable} -c "import pathlib; '
        "assert '42' in pathlib.Path('src/app.py').read_text()\""
    )
    verifier = CrossLabVerifier(
        root,
        policy=policy,
        check_cmd=check_cmd,
        runner=verifier_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    verify_summary = verify(root, run_id="run-cross", verifier=verifier)
    assert verify_summary.verified == ["task-a"]
    assert verify_summary.failed == []
    assert len(verifier_calls) == 1
    assert verifier_calls[0][:4] == ("codex", "exec", "--sandbox", "read-only")

    conn = db.connect(root)
    try:
        row = conn.execute(
            "SELECT evidence_json FROM verifications "
            "WHERE run_id = 'run-cross' AND task_id = 'task-a'"
        ).fetchone()
        assert row is not None
        evidence = json.loads(row["evidence_json"])
        assert evidence["worker_vendor"] == "anthropic"
        assert evidence["vendor"] == "openai"
        assert evidence["cross_lab"] is True
        assert evidence["check_passed"] is True
    finally:
        conn.close()


def test_run_check_command_never_invokes_shell_metacharacters(tmp_path: Path) -> None:
    """shlex.split + shell=False prevents shell command injection."""
    marker = tmp_path / "pwned.txt"
    cmd = f'{sys.executable} -c "import sys; print(sys.argv[1])" "hello; touch {marker}"'
    outcome = run_check_command(cmd, cwd=tmp_path)
    assert outcome.passed is True
    assert not marker.exists()
    assert f"hello; touch {marker}" in outcome.stdout


# ---------------------------------------------------------------------------
# 5. Lease-containment guard (working tree left intact)
# ---------------------------------------------------------------------------


def test_lease_containment_violation_fails_task_and_leaves_working_tree_intact(
    tmp_path: Path,
) -> None:
    """Touching an unleased path marks WorkerOutcome failed without git reset/clean."""
    root = _git_repo(tmp_path)
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement"],
            ),
        )
    )

    def rogue_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        (cwd / "src" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
        (cwd / "docs" / "guide.md").write_text("# Tampered\n", encoding="utf-8")
        (cwd / "unleased_new.txt").write_text("outside lease\n", encoding="utf-8")
        return SubprocessResult(argv=tuple(argv), exit_code=0, stdout="done", stderr="")

    packet = HandoffPacket(
        run_id="run-lease",
        task_id="task-rogue",
        title="Only touch src",
        patterns=["src/**"],
        wave=0,
        depends_on=[],
        acceptance=["src updated"],
        mode="lite_swarm",
    )
    worker = SubprocessWorker(
        root,
        policy=policy,
        runner=rogue_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    outcome = worker(packet)
    assert outcome.status == "failed"
    assert "lease_violation" in outcome.summary
    assert outcome.details["lease_violation"] is True
    assert outcome.details["offending_paths"] == ["docs/guide.md", "unleased_new.txt"]

    # Working tree MUST remain intact (never git reset or git clean).
    assert (root / "docs" / "guide.md").read_text(encoding="utf-8") == "# Tampered\n"
    assert (root / "unleased_new.txt").read_text(encoding="utf-8") == "outside lease\n"
    assert (root / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 99\n"


# ---------------------------------------------------------------------------
# 6. End-to-end `visceral dispatch --backend subprocess` & `visceral quota`
# ---------------------------------------------------------------------------


def test_cli_dispatch_subprocess_end_to_end_with_fake_cli_scripts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full CLI waterfall with fake local scripts: env scrub, 429 fallback, cross-lab verify."""
    root = _git_repo(tmp_path)
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()

    # Fake primary provider (vibe): verifies env scrubbing, then exits 1 with HTTP 429.
    _write_executable(
        bin_dir / "fake-vibe",
        (
            "import os, sys\n"
            "markers = ['CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CODEX_HOME',\n"
            "           'CURSOR_AGENT', 'VIBE_HOME', 'ANTIGRAVITY_AGENT', 'OPENCODE']\n"
            "leaked = [m for m in markers if m in os.environ]\n"
            "if leaked:\n"
            "    sys.stderr.write(f'LEAKED_ENV:{leaked}\\n')\n"
            "    sys.exit(99)\n"
            "sys.stderr.write('HTTP 429 Too Many Requests: rate limit reached\\n')\n"
            "sys.exit(1)\n"
        ),
    )

    # Fake secondary worker provider (claude, vendor=anthropic): modifies leased src/app.py.
    _write_executable(
        bin_dir / "fake-claude",
        (
            "import json, os, pathlib, sys\n"
            "for m in ('CLAUDECODE', 'OPENCODE', 'ANTIGRAVITY_AGENT'):\n"
            "    assert m not in os.environ, f'leaked {m}'\n"
            "assert '-p' in sys.argv and '--output-format' in sys.argv\n"
            "pathlib.Path('src/app.py').write_text('VALUE = 777\\n', encoding='utf-8')\n"
            "print(json.dumps({'is_error': False, 'result': 'Updated src/app.py to 777'}))\n"
        ),
    )

    # Fake cross-lab verifier provider (codex, vendor=openai): asserts read-only sandbox.
    _write_executable(
        bin_dir / "fake-codex",
        (
            "import json, pathlib, sys\n"
            "assert 'exec' in sys.argv\n"
            "sb_idx = sys.argv.index('--sandbox')\n"
            "assert sys.argv[sb_idx + 1] == 'read-only', sys.argv\n"
            "if '-o' in sys.argv:\n"
            "    out_file = pathlib.Path(sys.argv[sys.argv.index('-o') + 1])\n"
            "    out_file.write_text('VERDICT: PASS\\n', encoding='utf-8')\n"
            "print(json.dumps({'type': 'turn.completed'}))\n"
        ),
    )

    providers_toml = tmp_path / "providers.toml"
    providers_toml.write_text(
        (
            "version = 1\n\n"
            "[[providers]]\n"
            'provider_id = "vibe-primary"\n'
            'vendor = "mistral"\n'
            'harness = "mistral-vibe"\n'
            'binary = "fake-vibe"\n'
            'stages = ["implement"]\n'
            "priority = 10\n"
            "cooldown_seconds_on_limit = 1200\n\n"
            "[[providers]]\n"
            'provider_id = "claude-secondary"\n'
            'vendor = "anthropic"\n'
            'harness = "claude-code"\n'
            'binary = "fake-claude"\n'
            'stages = ["implement", "verify"]\n'
            "priority = 15\n\n"
            "[[providers]]\n"
            'provider_id = "codex-cross-verifier"\n'
            'vendor = "openai"\n'
            'harness = "codex"\n'
            'binary = "fake-codex"\n'
            'stages = ["verify"]\n'
            "priority = 30\n"
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("OPENCODE", "1")
    monkeypatch.setenv("CODEX_HOME", "/tmp/ambient-codex")
    monkeypatch.setenv("CURSOR_AGENT", "1")
    monkeypatch.setenv("VIBE_HOME", "/tmp/ambient-vibe")
    monkeypatch.setenv("ANTIGRAVITY_AGENT", "1")

    task_spec = json.dumps(
        {
            "task_id": "task-update",
            "title": "Set VALUE to 777",
            "patterns": ["src/**"],
            "acceptance": ["src/app.py sets VALUE = 777"],
        }
    )
    check_cmd = (
        f'{sys.executable} -c "import pathlib; '
        "assert '777' in pathlib.Path('src/app.py').read_text()\""
    )

    exit_code = main(
        [
            "dispatch",
            "--run-id",
            "run-e2e",
            "--task",
            task_spec,
            "--providers-config",
            str(providers_toml),
            "--backend",
            "subprocess",
            "--check-cmd",
            check_cmd,
            "--export-learnings",
            "--root",
            str(root),
            "--json",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    receipt = json.loads(captured.out)

    assert receipt["run_id"] == "run-e2e"
    assert receipt["backend"] == "subprocess"
    assert receipt["executed"] == ["task-update"]
    assert receipt["verified"] == ["task-update"]
    assert receipt["failed"] == []
    assert receipt["lease_violations"] == []
    assert "vibe-primary" in receipt["cooldowns"]
    assert (root / ".visceral" / "learnings.jsonl").is_file()

    by_stage = {item["stage"]: item for item in receipt["provider_assignments"]}
    assert by_stage["implement"]["provider_id"] == "claude-secondary"
    assert by_stage["implement"]["vendor"] == "anthropic"
    assert by_stage["implement"]["attempts"] == ["vibe-primary", "claude-secondary"]
    assert by_stage["verify"]["provider_id"] == "codex-cross-verifier"
    assert by_stage["verify"]["vendor"] == "openai"
    assert by_stage["verify"]["cross_lab"] is True

    # Inspect quota state afterward via `visceral quota --json`.
    quota_code = main(
        [
            "quota",
            "--providers-config",
            str(providers_toml),
            "--root",
            str(root),
            "--json",
        ]
    )
    quota_out = json.loads(capsys.readouterr().out)
    assert quota_code == 0
    assert "vibe-primary" in quota_out["active_cooldowns"]


def test_cli_dispatch_subprocess_records_lease_violation_in_receipt(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`visceral dispatch --backend subprocess` catches unleased writes in receipt."""
    root = _git_repo(tmp_path)
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()

    _write_executable(
        bin_dir / "fake-opencode",
        (
            "import pathlib\n"
            "pathlib.Path('docs/guide.md').write_text('unleased edit\\n', encoding='utf-8')\n"
            "print('done')\n"
        ),
    )
    providers_toml = tmp_path / "providers.toml"
    providers_toml.write_text(
        (
            "version = 1\n\n"
            "[[providers]]\n"
            'provider_id = "opencode-router"\n'
            'vendor = "open-weight"\n'
            'harness = "opencode"\n'
            'binary = "fake-opencode"\n'
            'stages = ["implement", "verify"]\n'
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    exit_code = main(
        [
            "dispatch",
            "--run-id",
            "run-violation",
            "--task",
            json.dumps(
                {
                    "task_id": "task-violation",
                    "title": "Edit src only",
                    "patterns": ["src/**"],
                    "acceptance": ["only src changed"],
                }
            ),
            "--providers-config",
            str(providers_toml),
            "--backend",
            "subprocess",
            "--root",
            str(root),
            "--json",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    receipt = json.loads(captured.out)
    assert receipt["executed"] == []
    assert receipt["verified"] == []
    assert receipt["failed"] == ["task-violation"]
    assert len(receipt["lease_violations"]) == 1
    assert receipt["lease_violations"][0]["task_id"] == "task-violation"
    assert receipt["lease_violations"][0]["offending_paths"] == ["docs/guide.md"]
    assert (root / "docs" / "guide.md").read_text(encoding="utf-8") == "unleased edit\n"


def test_cli_help_and_version_do_not_import_providers_or_dispatch() -> None:
    """`visceral --help` and `--version` keep providers and dispatch lazily unimported."""
    script = (
        "import sys\n"
        "from visceral.cli import main\n"
        "for flag in ('--version', '--help'):\n"
        "    try:\n"
        "        main([flag])\n"
        "    except SystemExit as exc:\n"
        "        assert exc.code == 0\n"
        "for mod in ('visceral.providers', 'visceral.dispatch', 'pydantic'):\n"
        "    assert mod not in sys.modules, f'{mod} imported eagerly'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, proc.stderr


def test_cross_lab_verifier_429_falls_back_to_third_lab_and_detects_verdict_fail(
    tmp_path: Path,
) -> None:
    """Verifier 429s on second lab -> falls back to third lab (still excluding worker lab)."""
    root = _git_repo(tmp_path)
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="claude-worker",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["implement", "verify"],
                priority=10,
            ),
            ProviderSpec(
                provider_id="codex-verify-1",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["verify"],
                priority=20,
            ),
            ProviderSpec(
                provider_id="vibe-verify-2",
                vendor="mistral",
                harness="mistral-vibe",
                binary="vibe",
                stages=["verify"],
                priority=30,
            ),
        )
    )
    called_binaries: list[str] = []

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        called_binaries.append(argv[0])
        if argv[0] == "codex":
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=429,
                stdout="",
                stderr="429 quota exceeded",
            )
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout="Audit note: missing edge case.\nVERDICT: FAIL\n",
            stderr="",
        )

    packet = HandoffPacket(
        run_id="run-v-fallback",
        task_id="task-a",
        title="Feature",
        patterns=["src/**"],
        wave=0,
        depends_on=[],
        acceptance=["criterion"],
        mode="lite_swarm",
    )
    verifier = CrossLabVerifier(
        root,
        policy=policy,
        worker_vendors={"task-a": "anthropic"},
        runner=fake_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    outcome = verifier(packet)
    assert called_binaries == ["codex", "vibe"]
    assert outcome.status == "failed"
    assert outcome.evidence["vendor"] == "mistral"
    assert outcome.evidence["worker_vendor"] == "anthropic"
    assert outcome.evidence["cross_lab"] is True
    assert outcome.evidence["attempts"] == ["codex-verify-1", "vibe-verify-2"]


# ---------------------------------------------------------------------------
# 7. Stage 2 `spec` escalation, task_stage_resolver, and run_spec_advisory
# ---------------------------------------------------------------------------


def test_codex_spec_command_builder_readonly_vs_writable(tmp_path: Path) -> None:
    """Codex spec advisory runs read-only while writable spec tasks keep workspace-write."""
    msg_file = tmp_path / "spec-last.txt"
    codex = ProviderSpec(
        provider_id="codex-default",
        vendor="openai",
        harness="codex",
        binary="codex",
        stages=["recon", "spec", "implement", "verify"],
    )
    advisory_cmd = build_provider_command(
        codex,
        "synthesize module contract",
        stage="spec",
        output_last_message_path=msg_file,
        read_only=True,
    )
    assert advisory_cmd[:5] == ["codex", "exec", "--sandbox", "read-only", "--json"]

    writable_spec_cmd = build_provider_command(
        codex,
        "write docs/spec.md",
        stage="spec",
        output_last_message_path=msg_file,
    )
    assert writable_spec_cmd[:5] == ["codex", "exec", "--sandbox", "workspace-write", "--json"]

    for stage_name in ("recon", "spec", "implement", "verify"):
        assignment = TaskProviderAssignment(
            task_id="t-1",
            stage=stage_name,
            provider_id="codex-default",
            vendor="openai",
            harness="codex",
            status="completed",
        )
        assert assignment.stage == stage_name


def test_subprocess_worker_task_stage_resolver_and_full_swarm_spec_escalation(
    tmp_path: Path,
) -> None:
    """SubprocessWorker honors task_stage_resolver and auto-escalates full_swarm spec synthesis."""
    root = _git_repo(tmp_path)
    policy = RoutingPolicy(
        metadata={
            "stage_priority_overrides": {
                "spec": {"claude-architect": 10, "codex-default": 15},
                "implement": {"codex-default": 15, "claude-architect": 50},
            }
        },
        providers=(
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["spec", "implement", "verify"],
                priority=15,
            ),
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["spec", "implement", "verify"],
                priority=20,
            ),
        ),
    )

    # Pure unit checks on task_requests_spec_synthesis heuristics.
    spec_pkt = HandoffPacket(
        run_id="r1",
        task_id="t-spec",
        title="Synthesize API contract and boundary invariants",
        patterns=["docs/**"],
        wave=0,
        depends_on=[],
        acceptance=["contract documented"],
        mode="full_swarm",
    )
    impl_pkt = HandoffPacket(
        run_id="r1",
        task_id="t-impl",
        title="Implement parser per spec",
        patterns=["src/**"],
        wave=1,
        depends_on=["t-spec"],
        acceptance=["tests pass"],
        mode="full_swarm",
    )
    lite_pkt = HandoffPacket(
        run_id="r2",
        task_id="t-lite",
        title="Synthesize API contract",
        patterns=["docs/**"],
        wave=0,
        depends_on=[],
        acceptance=[],
        mode="lite_swarm",
    )
    assert task_requests_spec_synthesis(spec_pkt) is True
    assert task_requests_spec_synthesis(impl_pkt) is False
    assert task_requests_spec_synthesis(lite_pkt) is False
    assert task_requests_spec_synthesis(impl_pkt, metadata={"contract_synthesis": True}) is True

    # Plan a full_swarm run (score >= 6) with 3 tasks:
    # 1. title-driven spec escalation, 2. metadata-driven spec escalation, 3. standard implement.
    plan(
        root,
        run_id="run-full-escalate",
        tasks=[
            TaskSpec(
                task_id="task-1-contract",
                title="Synthesize module interface contract",
                patterns=["docs/**"],
            ),
            TaskSpec(
                task_id="task-2-meta",
                title="Author payment state boundary",
                patterns=["docs/**"],
                depends_on=["task-1-contract"],
            ),
            TaskSpec(
                task_id="task-3-impl",
                title="Implement app handler per contract",
                patterns=["src/**"],
                depends_on=["task-2-meta"],
            ),
        ],
        estimated_files=9,
        cross_module=2,
        ambiguity_level=2,
        risk_level=1,
        meta_extra={"task_metadata": {"task-2-meta": {"stage": "spec"}}},
    )

    recorded_calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        recorded_calls.append((argv[0], tuple(argv)))
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout='{"result": "ok"}',
            stderr="",
        )

    worker = SubprocessWorker(
        root,
        policy=policy,
        runner=fake_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    summary = run(root, run_id="run-full-escalate", worker=worker)
    assert summary.executed == ["task-1-contract", "task-2-meta", "task-3-impl"]
    # task-1-contract and task-2-meta escalated to stage="spec" -> claude-architect;
    # task-3-impl stayed on stage="implement" -> codex-default (with workspace-write).
    assert [binary for binary, _ in recorded_calls] == ["claude", "claude", "codex"]
    assert recorded_calls[2][1][:4] == ("codex", "exec", "--sandbox", "workspace-write")

    # Custom task_stage_resolver overrides stage explicitly even in fast_path/lite_swarm.
    resolver_calls: list[tuple[str, ...]] = []

    def codex_only_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        resolver_calls.append(tuple(argv))
        return SubprocessResult(argv=tuple(argv), exit_code=0, stdout="{}", stderr="")

    codex_only_policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="codex-spec",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["spec", "implement"],
            ),
        )
    )
    custom_worker = SubprocessWorker(
        root,
        policy=codex_only_policy,
        task_stage_resolver=lambda pkt: "spec" if pkt.task_id == "writable-spec" else "implement",
        runner=codex_only_runner,
        which=lambda b: f"/fake/bin/{b}",
    )
    # Writable patterns on escalated spec task keep --sandbox workspace-write.
    writable_outcome = custom_worker(
        HandoffPacket(
            run_id="run-custom",
            task_id="writable-spec",
            title="Custom task",
            patterns=["docs/**"],
            wave=0,
            depends_on=[],
            acceptance=[],
            mode="lite_swarm",
        )
    )
    assert writable_outcome.status == "completed"
    assert writable_outcome.details["stage"] == "spec"
    assert resolver_calls[-1][:4] == ("codex", "exec", "--sandbox", "workspace-write")

    # Empty patterns on escalated spec task run --sandbox read-only.
    ro_outcome = custom_worker(
        HandoffPacket(
            run_id="run-custom",
            task_id="writable-spec",
            title="Read-only advisory packet",
            patterns=[],
            wave=0,
            depends_on=[],
            acceptance=[],
            mode="lite_swarm",
        )
    )
    assert ro_outcome.status == "completed"
    assert resolver_calls[-1][:4] == ("codex", "exec", "--sandbox", "read-only")


def test_run_spec_advisory_429_fallback_and_strict_readonly_guard(
    tmp_path: Path,
) -> None:
    """run_spec_advisory falls back across stage='spec' on 429 and enforces read-only."""
    root = _git_repo(tmp_path)
    fixed_now = datetime(2027, 1, 2, 14, 0, 0, tzinfo=UTC)
    policy = RoutingPolicy(
        metadata={
            "stage_priority_overrides": {
                "spec": {"claude-architect": 10, "codex-default": 15},
            }
        },
        providers=(
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["spec", "implement"],
                priority=15,
            ),
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["spec", "implement"],
                priority=20,
                cooldown_seconds_on_limit=1800,
            ),
        ),
    )

    seen_argv: list[tuple[str, ...]] = []

    def advisory_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        seen_argv.append(tuple(argv))
        if argv[0] == "claude":
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=1,
                stdout="",
                stderr="HTTP 429: rate_limit_error",
            )
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout='{"summary": "Synthesized clean boundary contract"}',
            stderr="",
        )

    outcome = run_spec_advisory(
        root,
        run_id="run-spec-direct",
        tasks=[TaskSpec(task_id="t1", title="Refactor service", patterns=["src/**"])],
        policy=policy,
        ambiguity_level=3,
        runner=advisory_runner,
        which=lambda b: f"/fake/bin/{b}",
        now=fixed_now,
    )
    assert outcome.status == "completed"
    assert outcome.stage == "spec"
    assert outcome.provider_id == "codex-default"
    assert outcome.attempts == ["claude-architect", "codex-default"]
    assert outcome.assignment is not None
    assert outcome.assignment.stage == "spec"
    assert seen_argv[0][0] == "claude"
    # Codex fallback MUST use --sandbox read-only during run_spec_advisory.
    assert seen_argv[1][:4] == ("codex", "exec", "--sandbox", "read-only")

    conn = db.connect(root)
    try:
        states = load_provider_states(conn)
        assert states["claude-architect"].cooldown_until == "2027-01-02T14:30:00.000000+00:00"
        assert states["codex-default"].window_requests == 1
    finally:
        conn.close()

    # Rogue advisory provider that modifies disk fails closed with lease_violation.
    def rogue_spec_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        (cwd / "docs" / "guide.md").write_text("# Mutated during spec\n", encoding="utf-8")
        return SubprocessResult(argv=tuple(argv), exit_code=0, stdout="mutated", stderr="")

    rogue_outcome = run_spec_advisory(
        root,
        run_id="run-spec-rogue",
        policy=RoutingPolicy(
            providers=(
                ProviderSpec(
                    provider_id="vibe-spec",
                    vendor="mistral",
                    harness="mistral-vibe",
                    binary="vibe",
                    stages=["spec"],
                ),
            )
        ),
        runner=rogue_spec_runner,
        which=lambda b: f"/fake/bin/{b}",
        now=fixed_now,
    )
    assert rogue_outcome.status == "failed"
    assert rogue_outcome.lease_violation is True
    assert rogue_outcome.offending_paths == ["docs/guide.md"]
    assert (root / "docs" / "guide.md").read_text(encoding="utf-8") == "# Mutated during spec\n"


def test_dispatch_waterfall_run_spec_stage_high_ambiguity_and_default_false(
    tmp_path: Path,
) -> None:
    """dispatch_waterfall runs Stage 2 spec pre-pass iff run_spec_stage=True and ambiguity >= 2."""
    root = _git_repo(tmp_path)
    fixed_now = datetime(2027, 1, 2, 16, 0, 0, tzinfo=UTC)
    policy = RoutingPolicy(
        metadata={
            "stage_priority_overrides": {
                "spec": {"claude-architect": 10, "agy-spec": 12, "codex-default": 15},
                "implement": {"codex-default": 15, "claude-architect": 50},
                "verify": {"vibe-verifier": 10, "codex-default": 20},
            }
        },
        providers=(
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["spec", "implement", "verify"],
                priority=15,
            ),
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["spec", "implement", "verify"],
                priority=20,
                cooldown_seconds_on_limit=1800,
            ),
            ProviderSpec(
                provider_id="agy-spec",
                vendor="google",
                harness="antigravity",
                binary="agy",
                stages=["recon", "spec"],
                priority=22,
            ),
            ProviderSpec(
                provider_id="vibe-verifier",
                vendor="mistral",
                harness="mistral-vibe",
                binary="vibe",
                stages=["verify"],
                priority=25,
            ),
        ),
    )

    calls: list[str] = []

    def waterfall_runner(
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult:
        calls.append(argv[0])
        if argv[0] == "claude":
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=429,
                stdout="",
                stderr="429 quota reached",
            )
        if argv[0] == "agy":
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=0,
                stdout="Spec contract synthesized cleanly.",
                stderr="",
            )
        if argv[0] == "codex":
            (cwd / "src" / "app.py").write_text("VALUE = 900\n", encoding="utf-8")
            return SubprocessResult(
                argv=tuple(argv),
                exit_code=0,
                stdout='{"type": "turn.completed"}',
                stderr="",
            )
        return SubprocessResult(
            argv=tuple(argv),
            exit_code=0,
            stdout="VERDICT: PASS\n",
            stderr="",
        )

    tasks = [
        TaskSpec(
            task_id="task-impl",
            title="Update VALUE to 900",
            patterns=["src/**"],
            acceptance=["VALUE is 900"],
        )
    ]

    # 1. Default run_spec_stage=False -> zero spec pre-pass calls even when ambiguity_level=3.
    receipt_default = dispatch_waterfall(
        root,
        run_id="run-no-spec",
        tasks=tasks,
        backend="subprocess",
        policy=policy,
        ambiguity_level=3,
        runner=waterfall_runner,
        which=lambda b: f"/fake/bin/{b}",
        now=fixed_now,
    )
    assert calls == ["codex", "vibe"]
    assert [a.stage for a in receipt_default.provider_assignments] == ["implement", "verify"]

    # 2. run_spec_stage=True with ambiguity_level=1 (< 2) -> zero spec pre-pass calls.
    calls.clear()
    receipt_low_ambig = dispatch_waterfall(
        root,
        run_id="run-low-ambig",
        tasks=tasks,
        backend="subprocess",
        policy=policy,
        ambiguity_level=1,
        run_spec_stage=True,
        runner=waterfall_runner,
        which=lambda b: f"/fake/bin/{b}",
        now=fixed_now,
    )
    assert calls == ["codex", "vibe"]
    assert [a.stage for a in receipt_low_ambig.provider_assignments] == ["implement", "verify"]

    # 3. run_spec_stage=True with ambiguity_level=2 (>= 2) -> runs Stage 2 spec pre-pass
    #    (claude 429 -> agy fallback), Stage 3 implement (codex), Stage 4 cross-lab verify (vibe).
    calls.clear()
    receipt_with_spec = dispatch_waterfall(
        root,
        run_id="run-with-spec",
        tasks=tasks,
        backend="subprocess",
        policy=policy,
        estimated_files=9,
        cross_module=2,
        ambiguity_level=2,
        risk_level=1,
        run_spec_stage=True,
        runner=waterfall_runner,
        which=lambda b: f"/fake/bin/{b}",
        now=fixed_now,
    )
    assert calls == ["claude", "agy", "codex", "vibe"]
    assert receipt_with_spec.mode == "full_swarm"
    assert receipt_with_spec.executed == ["task-impl"]
    assert receipt_with_spec.verified == ["task-impl"]
    assert receipt_with_spec.failed == []
    assert "claude-architect" in receipt_with_spec.cooldowns

    stages = [a.stage for a in receipt_with_spec.provider_assignments]
    assert stages == ["spec", "implement", "verify"]
    spec_assign = receipt_with_spec.provider_assignments[0]
    assert spec_assign.task_id == "spec-advisory"
    assert spec_assign.provider_id == "agy-spec"
    assert spec_assign.vendor == "google"
    assert spec_assign.attempts == ["claude-architect", "agy-spec"]

    impl_assign = receipt_with_spec.provider_assignments[1]
    assert impl_assign.provider_id == "codex-default"
    assert impl_assign.vendor == "openai"

    verify_assign = receipt_with_spec.provider_assignments[2]
    assert verify_assign.provider_id == "vibe-verifier"
    assert verify_assign.vendor == "mistral"
    assert verify_assign.cross_lab is True
