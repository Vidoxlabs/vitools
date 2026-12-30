"""Tests for the ``vitools check`` aggregate gate.

Subprocess gates (ruff/mypy/pytest) run through an injected fake
:class:`GateRunner`; validate, drift, and smoke run their real Python
functions against fixture repos.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from vitools_core.check import (
    CheckReport,
    GateResult,
    SubprocessGateRunner,
    format_check_table,
    run_check,
)
from vitools_core.cli import main
from vitools_core.generator import sync

from vt_helpers import make_base, make_skill, write_file

LICENSE_TEXT = "MIT License\n\nCopyright (c) 2026 ViTools Tests\n"


class FakeRunner:
    """Canned subprocess gate results, keyed by "<module> <subcommand>"."""

    def __init__(self, failures: dict[str, tuple[int, str]] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.failures = failures or {}

    def run(self, command: list[str], *, cwd: Path, timeout: float) -> tuple[int, str]:
        self.calls.append(command)
        key = " ".join(command[2:4])
        return self.failures.get(key, (0, f"ok: {key}"))


def make_check_repo(root: Path) -> Path:
    """A fixture repo whose real validate/drift/smoke gates all pass."""
    make_base(root)
    write_file(root / "LICENSE", LICENSE_TEXT)
    sync(root)  # generated files on disk so the drift gate is clean
    return root


def test_check_all_gates_green(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    runner = FakeRunner()
    report = run_check(tmp_path, runner=runner)
    assert report.ok
    gates = [gate.gate for gate in report.gates]
    assert gates == [
        "ruff check",
        "ruff format",
        "mypy",
        "pytest",
        "validate --strict",
        "drift",
        "smoke --all",
    ]
    # The subprocess gates ran with argument lists and the venv python.
    assert runner.calls[0][:3] == [sys.executable, "-m", "ruff"]
    assert any(call[1:3] == ["-m", "pytest"] for call in runner.calls)


def test_check_table_has_one_row_per_gate(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    report = run_check(tmp_path, runner=FakeRunner())
    table = format_check_table(report)
    lines = table.splitlines()
    assert lines[0].startswith("GATE")
    assert len(lines) == 1 + len(report.gates) + 1  # header + rows + verdict
    assert lines[-1] == "OK: all gates passed"
    assert table.count("PASS") == len(report.gates)


def test_check_failing_subprocess_gate(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    runner = FakeRunner({"ruff check": (1, "E501 line too long")})
    report = run_check(tmp_path, runner=runner)
    assert not report.ok
    table = format_check_table(report)
    assert "FAIL" in table
    assert "E501 line too long" in table
    assert table.splitlines()[-1].startswith("FAILED")


def test_check_validate_gate_fails_on_orphan_skill(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    make_skill(tmp_path, "orphan-skill")  # unclaimed: ownership error
    report = run_check(tmp_path, runner=FakeRunner())
    assert not report.ok
    validate = next(gate for gate in report.gates if gate.gate == "validate --strict")
    assert not validate.ok
    assert "ownership" in validate.detail


def test_check_drift_gate_fails_when_generated_files_stale(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    make_skill(tmp_path, "demo-skill")
    # A new unclaimed skill does not change generated output, so edit a
    # generated file directly to force drift.
    marketplace = tmp_path / ".claude-plugin" / "marketplace.json"
    marketplace.write_text("{}\n", encoding="utf-8")
    report = run_check(tmp_path, runner=FakeRunner())
    drift = next(gate for gate in report.gates if gate.gate == "drift")
    assert not drift.ok


def test_check_smoke_gate_fails_with_bad_builder(tmp_path: Path) -> None:
    make_check_repo(tmp_path)
    from vt_helpers import make_tool, tool_toml

    make_skill(tmp_path, "demo-skill")
    make_tool(
        tmp_path,
        "demo-tool",
        manifest=tool_toml(
            "demo-tool", "0.1.0", skills=[("demo-skill", "skills/demo-skill", "tool-usage")]
        ),
    )
    sync(tmp_path)

    def bad_builder(unit: object, binary: str) -> list[str]:
        return [sys.executable, "-c", "import sys; sys.exit(1)"]

    report = run_check(tmp_path, runner=FakeRunner(), smoke_builder=bad_builder)
    smoke = next(gate for gate in report.gates if gate.gate == "smoke --all")
    assert not smoke.ok


def test_check_cli_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_check_repo(tmp_path)

    def fake_run_check(root: Path | None, **kwargs: object) -> CheckReport:
        return CheckReport(
            root=tmp_path,
            gates=(GateResult("ruff check", True, "ok"),),
        )

    monkeypatch.setattr("vitools_core.cli.run_check", fake_run_check)
    assert main(["check", "--root", str(tmp_path)]) == 0

    def fake_failing_run_check(root: Path | None, **kwargs: object) -> CheckReport:
        return CheckReport(
            root=tmp_path,
            gates=(GateResult("ruff check", False, "boom"),),
        )

    monkeypatch.setattr("vitools_core.cli.run_check", fake_failing_run_check)
    assert main(["check", "--root", str(tmp_path)]) == 1


def test_subprocess_runner_times_out_and_returns_124(tmp_path: Path) -> None:
    """A hanging gate command is killed on timeout (exit 124), returning promptly."""
    runner = SubprocessGateRunner()
    start = time.monotonic()
    code, output = runner.run(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=tmp_path,
        timeout=2.0,
    )
    elapsed = time.monotonic() - start
    assert code == 124
    assert "timeout" in output
    assert elapsed < 30  # killed promptly; did not wait out the 60s sleep


@pytest.mark.skipif(os.name != "posix", reason="process-group kill is POSIX-specific")
def test_subprocess_runner_kills_process_group_on_timeout(tmp_path: Path) -> None:
    """On timeout the whole process group dies, including grandchildren.

    Regression: check.py used a plain ``proc.kill()``, which orphans any
    grandchildren the gate command spawned. It now spawns the child in its own
    process group and kills the group on timeout (the same approach as smoke.py).
    """
    pid_file = tmp_path / "grandchild.pid"
    grandchild_code = (
        f"import os,time;open({str(pid_file)!r},'w').write(str(os.getpid()));time.sleep(60)"
    )
    parent_code = (
        "import subprocess,sys,time\n"
        f"subprocess.Popen([sys.executable,'-c',{grandchild_code!r}])\n"
        "time.sleep(60)\n"
    )
    runner = SubprocessGateRunner()
    code, _ = runner.run([sys.executable, "-c", parent_code], cwd=tmp_path, timeout=3.0)
    assert code == 124

    # The grandchild recorded its PID before the kill; wait for the file to appear.
    pid: int | None = None
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and pid is None:
        if pid_file.exists():
            text = pid_file.read_text().strip()
            if text:
                pid = int(text)
        if pid is None:
            time.sleep(0.05)
    assert pid is not None, "grandchild never wrote its PID"

    # After the group kill the grandchild must be gone (allow a short zombie window
    # while init reaps the reparented child).
    alive = True
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
            break
        time.sleep(0.1)
    assert not alive, f"grandchild {pid} survived the process-group kill"
