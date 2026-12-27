"""The ``vitools check`` aggregate gate.

Runs, in order: ``ruff check .``, ``ruff format --check .``, ``mypy`` over
every ``packages/*/src`` tree, ``pytest`` over the whole workspace,
``vitools validate --strict``, the generated-file drift check, and
``smoke --all``. Prints ONE pass/fail table (one row per gate) and exits 0
iff every row passes, 1 otherwise.

Validation, drift, and smoke call their Python functions directly; ruff,
mypy, and pytest run as real subprocesses (argument lists, always a timeout,
children always killed) via ``sys.executable -m <tool>`` — the same
environment ``uv run vitools check`` provides, without nesting ``uv run``
(recorded in docs/decisions.md). Tests inject a fake :class:`GateRunner`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from vitools_core.generator import GenerationError
from vitools_core.generator import check_drift as detect_drift
from vitools_core.manifest import resolve_root
from vitools_core.smoke import CommandBuilder, _kill_process, run_smoke
from vitools_core.validator import run_validation

GATE_TIMEOUT_SECONDS = 600.0


class GateRunner(Protocol):
    """Runs one external tool gate; returns (exit code, combined output)."""

    def run(self, command: list[str], *, cwd: Path, timeout: float) -> tuple[int, str]: ...


@dataclass(frozen=True)
class GateResult:
    """One row of the check table."""

    gate: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class CheckReport:
    """The outcome of a whole ``vitools check`` run."""

    root: Path
    gates: tuple[GateResult, ...]

    @property
    def ok(self) -> bool:
        return all(gate.ok for gate in self.gates)


class SubprocessGateRunner:
    """The default runner: real subprocesses, argument lists, timeouts, kills."""

    def run(self, command: list[str], *, cwd: Path, timeout: float) -> tuple[int, str]:
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            # Own process group on POSIX so a timeout kills the whole tree (the
            # same process-group approach as smoke.py's _spawn/_kill_process);
            # a plain proc.kill() would orphan any grandchildren.
            start_new_session=(os.name == "posix"),
        )
        try:
            output, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process(proc)
            return 124, f"timeout after {timeout}s (killed): {' '.join(command)}"
        text = output.decode("utf-8", errors="replace") if output else ""
        return proc.returncode, text


def _last_line(output: str, *, limit: int = 90) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return "(no output)"
    tail = lines[-1]
    return tail if len(tail) <= limit else tail[: limit - 1] + "…"


def _subprocess_gate(
    runner: GateRunner, root: Path, gate: str, command: list[str], timeout: float
) -> GateResult:
    code, output = runner.run(command, cwd=root, timeout=timeout)
    return GateResult(gate, code == 0, _last_line(output))


def _src_dirs(root: Path) -> list[str]:
    """Repo-relative ``packages/*/src`` trees that exist (mypy targets)."""
    packages = root / "packages"
    if not packages.is_dir():
        return []
    return [
        f"packages/{child.name}/src"
        for child in sorted(packages.iterdir())
        if child.is_dir() and (child / "src").is_dir()
    ]


def run_check(
    root: Path | None,
    *,
    runner: GateRunner | None = None,
    smoke_builder: CommandBuilder | None = None,
) -> CheckReport:
    """Run every gate in order and return the report (never raises)."""
    resolved = resolve_root(root)
    run = runner if runner is not None else SubprocessGateRunner()
    gates: list[GateResult] = []

    gates.append(
        _subprocess_gate(
            run,
            resolved,
            "ruff check",
            [sys.executable, "-m", "ruff", "check", "."],
            GATE_TIMEOUT_SECONDS,
        )
    )
    gates.append(
        _subprocess_gate(
            run,
            resolved,
            "ruff format",
            [sys.executable, "-m", "ruff", "format", "--check", "."],
            GATE_TIMEOUT_SECONDS,
        )
    )
    src_dirs = _src_dirs(resolved)
    if src_dirs:
        gates.append(
            _subprocess_gate(
                run,
                resolved,
                "mypy",
                [sys.executable, "-m", "mypy", *src_dirs],
                GATE_TIMEOUT_SECONDS,
            )
        )
    else:
        gates.append(GateResult("mypy", True, "no packages/*/src trees"))
    gates.append(
        _subprocess_gate(
            run,
            resolved,
            "pytest",
            [sys.executable, "-m", "pytest", "-q"],
            GATE_TIMEOUT_SECONDS,
        )
    )

    report = run_validation(resolved, strict=True)
    error_count = len(report.errors)
    detail = f"{error_count} error(s), {len(report.warnings)} warning(s)"
    if error_count:
        detail = report.errors[0].format()
    gates.append(GateResult("validate --strict", report.ok, detail))

    try:
        drift = detect_drift(resolved)
    except GenerationError as exc:
        gates.append(GateResult("drift", False, str(exc)))
    else:
        drift_detail = "generated files match disk"
        if not drift.ok:
            names = [str(path) for path in (*drift.drifted, *drift.unexpected)]
            drift_detail = f"{len(names)} drifted/unexpected: {', '.join(names[:3])}"
        gates.append(GateResult("drift", drift.ok, drift_detail))

    try:
        smoke = run_smoke(resolved, all_units=True, builder=smoke_builder)
    except Exception as exc:  # CommandError and unexpected probe failures
        gates.append(GateResult("smoke --all", False, f"{type(exc).__name__}: {exc}"))
    else:
        passed = sum(1 for unit in smoke.units for result in unit.results if result.ok)
        failed = [result for unit in smoke.units for result in unit.results if not result.ok]
        skipped = sum(1 for unit in smoke.units if unit.skipped is not None)
        if failed:
            gates.append(
                GateResult("smoke --all", False, f"{failed[0].target}: {failed[0].detail}")
            )
        else:
            gates.append(GateResult("smoke --all", True, f"{passed} passed, {skipped} skipped"))
    return CheckReport(root=resolved, gates=tuple(gates))


def format_check_table(report: CheckReport) -> str:
    """Render the ONE pass/fail table (one row per gate)."""
    headers = ("GATE", "STATUS", "DETAIL")
    rows = [(gate.gate, "PASS" if gate.ok else "FAIL", gate.detail) for gate in report.gates]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines = ["  ".join(header.ljust(widths[i]) for i, header in enumerate(headers))]
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    verdict = "OK: all gates passed" if report.ok else "FAILED: see FAIL rows above"
    lines.append(verdict)
    return "\n".join(lines)
