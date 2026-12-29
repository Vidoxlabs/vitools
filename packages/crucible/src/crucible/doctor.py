"""Offline, NON-MUTATING environment doctor for Crucible (M1).

``run_doctor()`` PRODUCES a report; it never raises for a failed check;
the report carries per-check ``ok`` flags and the CLI maps an unhealthy
report to ``CRUCIBLE_DOCTOR_FAILED`` (exit 5). All checks are OFFLINE: no
network, no subprocess (git is probed with ``shutil.which``), and heavy
imports are probed with ``importlib.util.find_spec``.

NON-MUTATION contract (the visceral session lesson): the doctor NEVER
creates ``.crucible/`` (or any other file) in the probed root. The
``state_dir_writable`` check probes an EXISTING state dir with a temp file
it immediately deletes, and otherwise only tests ``os.access(root, W_OK)``;
first-use creation belongs to the explicit init action
(``crucible state init`` / ``crucible_session`` init), never to a read-only
command.

Checks (fixed names, in report order, pinned by ``CHECK_NAMES``):

1. ``python_version``     : ``sys.version_info >= (3, 12)``.
2. ``sqlite3_wal``        : open a tmp db (system temp), set WAL, read back.
3. ``session_root``       : explicit root must be an existing directory;
   otherwise :func:`crucible.paths.resolve_session_root` must succeed from
   ``start`` (default cwd) under ``env`` (default: the process environment,
   so ``CRUCIBLE_ROOT`` is honored).
4. ``state_dir_writable`` : non-mutating writability probe (see above);
   reported as not-run when no root resolved.
5. ``mcp_importable``     : ``importlib.util.find_spec("mcp")``.
6. ``pydantic_importable``: ``importlib.util.find_spec("pydantic")``.
7. ``yaml_importable``    : ``importlib.util.find_spec("yaml")``.
8. ``httpx_importable``   : ``importlib.util.find_spec("httpx")``.
9. ``git_available``      : ``shutil.which("git")``.
10. ``provider_credentials`` (M2): BOOLEAN presence (yes/no) of each
   retrieval provider credential (parallel/exa/brave/searxng/jina/
   firecrawl/semantic_scholar/openalex). Values are NEVER read into the
   report; absence is not a failure (providers are optional) but raises a
   warning when nothing is configured.

``healthy`` is True exactly when every check passed. Tests always inject
tmp_path roots; the only file the doctor ever writes is the system-temp WAL
probe, which it deletes.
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

from crucible import __version__, db
from crucible.errors import CrucibleError
from crucible.paths import resolve_session_root

#: Minimum supported CPython version (pyproject requires-python >= 3.12).
MIN_PYTHON = (3, 12)

#: Fixed check names in report order (drift-guarded by tests).
CHECK_NAMES: tuple[str, ...] = (
    "python_version",
    "sqlite3_wal",
    "session_root",
    "state_dir_writable",
    "mcp_importable",
    "pydantic_importable",
    "yaml_importable",
    "httpx_importable",
    "git_available",
    "provider_credentials",
)

#: Provider credential env vars probed as BOOLEAN presence only (M2).
#: (display name, env var) pairs in report order.
PROVIDER_ENV_VARS: tuple[tuple[str, str], ...] = (
    ("parallel", "PARALLEL_API_KEY"),
    ("exa", "EXA_API_KEY"),
    ("brave", "BRAVE_API_KEY"),
    ("searxng", "CRUCIBLE_SEARXNG_URL"),
    ("jina", "JINA_API_KEY"),
    ("firecrawl", "FIRECRAWL_API_KEY"),
    ("semantic_scholar", "SEMANTIC_SCHOLAR_API_KEY"),
    ("openalex", "OPENALEX_API_KEY"),
)


class CheckResult(BaseModel):
    """One offline doctor check: name, pass/fail, and a detail string."""

    model_config = ConfigDict(frozen=True)

    name: str
    ok: bool
    detail: str


class DoctorReport(BaseModel):
    """The structured crucible doctor payload (CLI ``--json`` / MCP tool)."""

    model_config = ConfigDict(frozen=True)

    tool: str = "crucible"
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
    """python >= 3.12 (Crucible requires 3.12+ syntax and stdlib APIs)."""
    ok = sys.version_info >= MIN_PYTHON
    detail = platform.python_version()
    if not ok:
        detail += f" (need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]})"
    return CheckResult(name="python_version", ok=ok, detail=detail)


def _check_sqlite_wal() -> CheckResult:
    """sqlite3 present with WAL support: set WAL on a tmp db, read it back."""
    fd, tmp_name = tempfile.mkstemp(prefix="crucible-doctor-", suffix=".db")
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
    """Non-mutating writability probe of the state dir under ``root``.

    An EXISTING ``.crucible`` is probed with a temp file that is immediately
    deleted; otherwise only ``os.access(root, W_OK)`` is tested. The doctor
    never creates ``.crucible/``; first-use creation belongs to the
    explicit init action (``crucible state init`` / ``crucible_session`` init).
    """
    directory = db.state_dir(root)
    if directory.is_dir():
        try:
            fd, probe_name = tempfile.mkstemp(prefix=".doctor-probe-", dir=directory)
            os.close(fd)
            with suppress(OSError):
                os.unlink(probe_name)
            return CheckResult(
                name="state_dir_writable", ok=True, detail="writable (existing state dir)"
            )
        except OSError as exc:
            return CheckResult(name="state_dir_writable", ok=False, detail=f"{exc}")
    try:
        if os.access(root, os.W_OK):
            return CheckResult(
                name="state_dir_writable",
                ok=True,
                detail="root writable; .crucible creatable on first use (not created by doctor)",
            )
        return CheckResult(
            name="state_dir_writable", ok=False, detail="session root is not writable"
        )
    except OSError as exc:
        return CheckResult(name="state_dir_writable", ok=False, detail=f"{exc}")


def _check_import(name: str, module: str) -> CheckResult:
    """One importable-dependency check via find_spec (no import side effects)."""
    ok = _find_spec_name(module)
    return CheckResult(
        name=name,
        ok=ok,
        detail="importable" if ok else f"{module} package not found",
    )


def _check_providers(env: Mapping[str, str]) -> CheckResult:
    """BOOLEAN presence of each provider credential; values are NEVER read.

    Always ok (providers are optional; absence is reported, not failed).
    The detail carries only ``name=yes|no`` tokens; no credential value,
    no URL value, ever.
    """
    detail = " ".join(
        f"{name}={'yes' if env.get(var, '').strip() else 'no'}" for name, var in PROVIDER_ENV_VARS
    )
    return CheckResult(name="provider_credentials", ok=True, detail=detail)


def run_doctor(
    *,
    root: Path | None = None,
    start: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> DoctorReport:
    """Produce the offline environment report; never raises for failed checks.

    ``root`` (default: resolved from ``start``/cwd under ``env`` via
    :func:`crucible.paths.resolve_session_root`) is the session root the
    state checks run against. An explicit ``root`` must be an existing
    directory. A resolution failure is reported as a failed ``session_root``
    check (root ``None``), not raised.

    ``env`` defaults to the PROCESS environment (``os.environ``), so the
    ``CRUCIBLE_ROOT`` override is honored in real use; tests inject an
    explicit mapping (``{}`` isolates from the process environment).
    """
    environment = dict(env) if env is not None else dict(os.environ)
    warnings: list[str] = []
    checks: list[CheckResult] = [_check_python(), _check_sqlite_wal()]

    resolved_root: Path | None = None
    if root is not None:
        candidate = root.expanduser().resolve()
        if candidate.is_dir():
            resolved_root = candidate
            checks.append(CheckResult(name="session_root", ok=True, detail=str(candidate)))
        else:
            checks.append(
                CheckResult(
                    name="session_root",
                    ok=False,
                    detail=f"explicit root {candidate} is not an existing directory",
                )
            )
    else:
        probe_start = start if start is not None else Path.cwd()
        try:
            resolved_root = resolve_session_root(probe_start, environment)
            checks.append(CheckResult(name="session_root", ok=True, detail=str(resolved_root)))
        except CrucibleError as exc:
            checks.append(
                CheckResult(name="session_root", ok=False, detail=f"[{exc.code}] {exc.message}")
            )

    if resolved_root is not None:
        checks.append(_check_state_dir(resolved_root))
    else:
        checks.append(
            CheckResult(
                name="state_dir_writable",
                ok=False,
                detail="not run: no session root resolved",
            )
        )

    checks.append(_check_import("mcp_importable", "mcp"))
    checks.append(_check_import("pydantic_importable", "pydantic"))
    checks.append(_check_import("yaml_importable", "yaml"))
    checks.append(_check_import("httpx_importable", "httpx"))
    git_path = shutil.which("git")
    checks.append(
        CheckResult(
            name="git_available",
            ok=git_path is not None,
            detail=git_path if git_path is not None else "git not found on PATH",
        )
    )
    checks.append(_check_providers(environment))

    for check in checks:
        if not check.ok and check.name.endswith("_importable"):
            warnings.append(f"{check.name} failed: {check.detail}")
    if git_path is None:
        warnings.append("git not found on PATH; session-root discovery will fail")
    rg_path = shutil.which("rg")
    if rg_path is None:
        warnings.append(
            "rg (ripgrep) not found on PATH; crucible enrich --mode ingest-repo "
            "directory ingestion will use the slower pure-Python fallback"
        )
    if not any(environment.get(var, "").strip() for _name, var in PROVIDER_ENV_VARS):
        warnings.append(
            "no retrieval provider credential configured; crucible_search / "
            "crucible_fetch / crucible_enrich will raise "
            "CRUCIBLE_PROVIDER_NOT_CONFIGURED until one is set (boolean "
            "presence only; values are never displayed)"
        )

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
        f"crucible {report.version} doctor",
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
