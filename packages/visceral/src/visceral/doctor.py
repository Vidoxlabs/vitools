"""Offline environment doctor for Visceral (WO-V1b).

``run_doctor()`` PRODUCES a report; it never raises for a failed check —
the report carries per-check ``ok`` flags and the CLI maps an unhealthy
report to ``VISCERAL_DOCTOR_FAILED`` (exit 5). All checks are OFFLINE: no
network, no subprocess (git is probed with ``shutil.which``), and heavy
imports are probed with ``importlib.util.find_spec`` (mirroring yt-md's
doctor, correction 16).

Checks (fixed names, in report order)
--------------------------------------
1. ``python_version``   — ``sys.version_info >= (3, 12)``.
2. ``sqlite3_wal``      — open a tmp db, ``PRAGMA journal_mode = WAL``,
   read the mode back; ok when it returns ``wal``.
3. ``coordination_root``— worktree-isolation feasibility: with no explicit
   root, :func:`visceral.paths.resolve_coordination_root` must succeed from
   ``start`` (default cwd) under ``env``; with an explicit root the same
   resolution is probed FROM that root and reported (the explicit root
   still wins for the state checks below).
4. ``state_dir_writable``— ``<root>/.visceral`` creatable + a probe file
   writable inside it (skipped-fail when no root resolved).
5. ``schema_version``   — ``PRAGMA user_version`` readable via
   :func:`visceral.db.connect`; a version != ``SCHEMA_VERSION`` adds a
   warning (newer databases stay forward-compatible per the V0 rule).
6. ``mcp_importable``   — ``importlib.util.find_spec("mcp")``.
7. ``pydantic_importable``— ``importlib.util.find_spec("pydantic")``.
8. ``git_available``    — ``shutil.which("git")`` (permissions-minimal).

``healthy`` is True exactly when every check passed. Tests always inject
tmp_path fake roots; the doctor never writes outside the coordination
root's own ``.visceral`` state directory (plus a system-temp WAL probe).
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from visceral import __version__, db
from visceral.paths import VisceralPathError, resolve_coordination_root

#: Minimum supported CPython version (pyproject requires-python >= 3.12).
MIN_PYTHON = (3, 12)


class CheckResult(BaseModel):
    """One offline doctor check: name, pass/fail, and a detail string."""

    model_config = ConfigDict(frozen=True)

    name: str
    ok: bool
    detail: str


class DoctorReport(BaseModel):
    """The structured visceral doctor payload (CLI ``--json`` / MCP tool)."""

    model_config = ConfigDict(frozen=True)

    tool: str = "visceral"
    version: str
    python_version: str
    root: str | None
    checks: list[CheckResult]
    warnings: list[str]

    @property
    def healthy(self) -> bool:
        """True exactly when every check passed."""
        return all(check.ok for check in self.checks)


def _find_spec_name(module: str) -> bool:
    """Whether a top-level module is importable, without importing it."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _check_python() -> CheckResult:
    """python >= 3.12 (Visceral requires 3.12+ syntax and stdlib APIs)."""
    ok = sys.version_info >= MIN_PYTHON
    detail = platform.python_version()
    if not ok:
        detail += f" (need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]})"
    return CheckResult(name="python_version", ok=ok, detail=detail)


def _check_sqlite_wal() -> CheckResult:
    """sqlite3 present with WAL support: set WAL on a tmp db, read it back."""
    fd, tmp_name = tempfile.mkstemp(prefix="visceral-doctor-", suffix=".db")
    os.close(fd)
    try:
        conn = sqlite3.connect(tmp_name)
        try:
            row = conn.execute("PRAGMA journal_mode = WAL").fetchone()
            mode = str(row[0]).lower() if row is not None else ""
        finally:
            conn.close()
        return CheckResult(
            name="sqlite3_wal",
            ok=mode == "wal",
            detail=f"journal_mode={mode or 'unknown'}",
        )
    except sqlite3.Error as exc:
        return CheckResult(name="sqlite3_wal", ok=False, detail=f"sqlite3 error: {exc}")
    finally:
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                os.unlink(tmp_name + suffix)


def _check_state_dir(root: Path) -> CheckResult:
    """The state dir is creatable and writable under the coordination root."""
    try:
        directory = db.ensure_state_dir(root)
        fd, probe_name = tempfile.mkstemp(prefix=".doctor-probe-", dir=directory)
        os.close(fd)
        with suppress(OSError):
            os.unlink(probe_name)
        return CheckResult(name="state_dir_writable", ok=True, detail=f"writable: {directory}")
    except OSError as exc:
        return CheckResult(name="state_dir_writable", ok=False, detail=f"{exc}")


def _check_schema_version(root: Path, warnings: list[str]) -> CheckResult:
    """The schema version is readable from the coordination database."""
    conn: sqlite3.Connection | None = None
    try:
        conn = db.connect(root)
        row = conn.execute("PRAGMA user_version").fetchone()
        version = int(row[0]) if row is not None else 0
        if version != db.SCHEMA_VERSION:
            warnings.append(
                f"schema user_version={version} differs from expected "
                f"{db.SCHEMA_VERSION} (newer databases are forward-compatible)"
            )
        return CheckResult(
            name="schema_version",
            ok=True,
            detail=f"user_version={version} (expected {db.SCHEMA_VERSION})",
        )
    except (sqlite3.Error, OSError) as exc:
        return CheckResult(name="schema_version", ok=False, detail=f"{exc}")
    finally:
        if conn is not None:
            conn.close()


def run_doctor(
    *,
    root: Path | None = None,
    start: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> DoctorReport:
    """Produce the offline environment report; never raises for failed checks.

    ``root`` (default: resolved from ``start``/cwd under ``env`` via
    :func:`visceral.paths.resolve_coordination_root`) is the coordination
    root the state checks run against. A resolution failure is reported as
    a failed ``coordination_root`` check (root ``None``), not raised.

    ``env`` defaults to the PROCESS environment (``os.environ``), so the
    ``VISCERAL_ROOT`` override is honored in real use; tests inject an
    explicit mapping (``{}`` isolates from the process environment). This
    mirrors yt-md's doctor (correction 16) — passing ``env=None`` straight
    through to resolve_coordination_root would skip the override entirely
    (the V0 paths contract treats ``None`` as "do not consult env").
    """
    environment = dict(env) if env is not None else dict(os.environ)
    warnings: list[str] = []
    checks: list[CheckResult] = [_check_python(), _check_sqlite_wal()]

    resolved_root: Path | None = None
    root_detail = ""
    root_ok = False
    if root is not None:
        resolved_root = root.expanduser().resolve()
        probe_start = resolved_root
    else:
        probe_start = start if start is not None else Path.cwd()
    try:
        probed = resolve_coordination_root(probe_start, environment)
        root_ok = True
        root_detail = str(probed)
        if resolved_root is None:
            resolved_root = probed
    except VisceralPathError as exc:
        root_detail = f"[{exc.code}] {exc.message}"
    checks.append(CheckResult(name="coordination_root", ok=root_ok, detail=root_detail))

    if resolved_root is not None:
        checks.append(_check_state_dir(resolved_root))
        checks.append(_check_schema_version(resolved_root, warnings))
    else:
        checks.append(
            CheckResult(
                name="state_dir_writable",
                ok=False,
                detail="not run: no coordination root resolved",
            )
        )
        checks.append(
            CheckResult(
                name="schema_version", ok=False, detail="not run: no coordination root resolved"
            )
        )

    mcp_ok = _find_spec_name("mcp")
    checks.append(
        CheckResult(
            name="mcp_importable",
            ok=mcp_ok,
            detail="importable" if mcp_ok else "mcp package not found",
        )
    )
    pydantic_ok = _find_spec_name("pydantic")
    checks.append(
        CheckResult(
            name="pydantic_importable",
            ok=pydantic_ok,
            detail="importable" if pydantic_ok else "pydantic package not found",
        )
    )
    git_path = shutil.which("git")
    checks.append(
        CheckResult(
            name="git_available",
            ok=git_path is not None,
            detail=git_path if git_path is not None else "git not found on PATH",
        )
    )
    if not mcp_ok:
        warnings.append("the mcp package is not importable; the MCP server will not start")
    if not pydantic_ok:
        warnings.append("pydantic is not importable; planning and learning will fail")
    if git_path is None:
        warnings.append("git not found on PATH; worktree isolation will fail")

    return DoctorReport(
        version=__version__,
        python_version=platform.python_version(),
        root=str(resolved_root) if resolved_root is not None else None,
        checks=checks,
        warnings=warnings,
    )


def report_summary(report: DoctorReport) -> str:
    """A short human-readable summary (CLI non-JSON output)."""
    lines = [
        f"visceral {report.version} doctor",
        f"python: {report.python_version}",
        f"root: {report.root or '(none resolved)'}",
    ]
    for check in report.checks:
        status = "ok" if check.ok else "FAIL"
        lines.append(f"{check.name}: {status} ({check.detail})")
    for warning in report.warnings:
        lines.append(f"warning: {warning}")
    lines.append(f"healthy: {'yes' if report.healthy else 'no'}")
    return "\n".join(lines)
