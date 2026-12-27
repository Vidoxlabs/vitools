"""Real harness-client checks (``vitools clients``) — round-2 M3.

Runs each pinned client (versions live in the repo-root ``clients.toml`` — the
single source of truth) against the REAL generated files of this repository,
inside an isolated temporary home, and prints ONE table:

    client | version | result (pass / fail / not available / not verified) | detail

Why this is separate from ``vitools check``: ``check`` is fully OFFLINE (lint,
types, tests, validate, drift, smoke against workspace packages). ``clients``
downloads the pinned client packages from their official registries (npm /
PyPI) and needs network — that is why CI runs it in a separate ``clients`` job
on ubuntu-latest only, never in the ``verify`` matrix.

Safety (owner limit 8): every client subprocess runs with ``HOME``,
``CLAUDE_CONFIG_DIR``, ``CODEX_HOME``, ``XDG_CONFIG_HOME``, ``XDG_DATA_HOME``
and ``XDG_CACHE_HOME`` pointing at a fresh per-run temporary directory, with
credential-like environment variables stripped. NO sign-in, NO API key, NO
token; the user's real config folders are never read or written. Temporary
directories are removed when the run ends.

Every subprocess call uses an argument list (never ``shell=True``), always has
a timeout, detaches stdin (``DEVNULL``), and kills the whole process group on
timeout (the smoke.py pattern). A client that cannot run here (missing
npx/uvx, network, or a registry without the pinned version) reports
"not available" — not a failure. Exit codes: 0 when no available client
failed, 1 when any available client failed, 2 on bad usage.

Tests inject a fake :class:`ClientRunner`; the suite never downloads clients.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import jsonschema

from vitools_core.adapters.common import is_targeted, mcp_entrypoint, server_name
from vitools_core.errors import CommandError
from vitools_core.generator import (
    GenerationError,
    local_override_entries,
    shippable_units,
)
from vitools_core.manifest import (
    CatalogManifest,
    Unit,
    load_catalog,
    load_units,
    resolve_root,
)
from vitools_core.smoke import _kill_process

RESULT_PASS = "pass"
RESULT_FAIL = "fail"
RESULT_NOT_AVAILABLE = "not available"
RESULT_NOT_VERIFIED = "not verified"

CLIENTS_TOML = "clients.toml"
"""Repo-root file pinning every client package + exact version (single source)."""

_VERSION_TIMEOUT_SECONDS = 600.0
"""Cold `npx -y`/`uvx` first runs download the pinned package: generous timeout."""
_STEP_TIMEOUT_SECONDS = 600.0
_CONNECT_TIMEOUT_SECONDS = 900.0
"""The OpenCode connection test syncs a workspace venv and starts a real server."""

_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
_CREDENTIAL_MARKERS = ("KEY", "TOKEN", "SECRET", "PASS", "AUTH", "CREDENTIAL", "COOKIE")


# ---------------------------------------------------------------------------
# Pinned client specs (clients.toml)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientSpec:
    """One pinned client from ``clients.toml``."""

    id: str
    package: str
    version: str
    registry: str  # "npm" | "pypi"
    binary: str

    def base_argv(self) -> list[str]:
        """The pinned invocation prefix (``npx -y pkg@ver`` / ``uvx --from pkg==ver bin``)."""
        if self.registry == "npm":
            return ["npx", "-y", f"{self.package}@{self.version}"]
        if self.registry == "pypi":
            return ["uvx", "--from", f"{self.package}=={self.version}", self.binary]
        raise CommandError(
            f"client {self.id!r} has unknown registry {self.registry!r} in "
            f'{CLIENTS_TOML} (fix: use "npm" or "pypi")',
            code=1,
        )


def load_client_specs(root: Path) -> dict[str, ClientSpec]:
    """Read ``<root>/clients.toml``; raise CommandError (exit 1) when absent/invalid."""
    path = root / CLIENTS_TOML
    if not path.is_file():
        raise CommandError(
            f"{CLIENTS_TOML} not found at {path}; `vitools clients` runs inside the "
            "ViTools repository, which pins its client versions there (fix: run from "
            "the repository root or pass --root)",
            code=1,
        )
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise CommandError(f"{CLIENTS_TOML} does not parse: {exc}", code=1) from exc
    table = document.get("clients")
    if not isinstance(table, dict) or not table:
        raise CommandError(
            f"{CLIENTS_TOML} has no [clients.<id>] tables (fix: pin at least one client)",
            code=1,
        )
    specs: dict[str, ClientSpec] = {}
    for client_id, entry in table.items():
        if not isinstance(entry, dict):
            raise CommandError(f"{CLIENTS_TOML} [clients.{client_id}] is not a table", code=1)
        try:
            spec = ClientSpec(
                id=client_id,
                package=str(entry["package"]),
                version=str(entry["version"]),
                registry=str(entry["registry"]),
                binary=str(entry["binary"]),
            )
        except KeyError as exc:
            raise CommandError(
                f"{CLIENTS_TOML} [clients.{client_id}] is missing key {exc} "
                "(fix: set package, version, registry, binary)",
                code=1,
            ) from exc
        if spec.registry not in ("npm", "pypi"):
            raise CommandError(
                f"{CLIENTS_TOML} [clients.{client_id}] registry {spec.registry!r} is not "
                '"npm" or "pypi"',
                code=1,
            )
        specs[client_id] = spec
    return specs


# ---------------------------------------------------------------------------
# Isolated environment + subprocess runner
# ---------------------------------------------------------------------------


def _credential_like(name: str) -> bool:
    """True when an env var NAME looks like a credential (stripped from child env)."""
    upper = name.upper()
    return any(marker in upper for marker in _CREDENTIAL_MARKERS)


def isolated_env(base: Mapping[str, str], client_dir: Path, cache_dir: Path) -> dict[str, str]:
    """Build the isolated child environment for one client run.

    Every config/cache variable points inside the per-run temporary tree;
    credential-like variables are stripped so no sign-in, API key, or token
    can reach a client. ``PATH`` and other benign variables are inherited.

    Windows profile vars are redirected on EVERY OS (Bugbot d9f7943e, round-2
    M3 follow-up): Node, npm/npx, and many CLIs resolve the user home from
    ``USERPROFILE`` (and ``%HOMEDRIVE%%HOMEPATH%``) on Windows, and
    ``APPDATA``/``LOCALAPPDATA`` hold per-user config and caches — leaving
    them inherited would let a client read or write the real profile despite
    the HOME/XDG redirection. ``HOMEDRIVE``/``HOMEPATH`` use
    :func:`os.path.splitdrive` semantics so their concatenation reconstructs
    the temp home on any OS. Machine-wide dirs (``PROGRAMDATA``, ``PUBLIC``,
    ``ProgramFiles``) are deliberately left inherited: they are not the
    user's private profile and are read-only for standard users (documented
    in docs/decisions.md).
    """
    env = {name: value for name, value in base.items() if not _credential_like(name)}
    home = client_dir / "home"
    roaming = client_dir / "appdata-roaming"
    local = client_dir / "appdata-local"
    onedrive = client_dir / "onedrive"
    tmp = client_dir / "tmp"
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["APPDATA"] = str(roaming)
    env["LOCALAPPDATA"] = str(local)
    drive, tail = os.path.splitdrive(str(home))
    env["HOMEDRIVE"] = drive
    env["HOMEPATH"] = tail
    # User-specific cloud-sync folder: redirected so nothing writes to the
    # real synced folder.
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        env[name] = str(onedrive)
    # Windows defaults TEMP/TMP inside the real profile; keep temp writes in
    # the per-run tree too.
    for name in ("TEMP", "TMP", "TMPDIR"):
        env[name] = str(tmp)
    env["CLAUDE_CONFIG_DIR"] = str(client_dir / "claude-config")
    env["CODEX_HOME"] = str(client_dir / "codex-home")
    env["XDG_CONFIG_HOME"] = str(client_dir / "xdg-config")
    env["XDG_DATA_HOME"] = str(client_dir / "xdg-data")
    env["XDG_CACHE_HOME"] = str(client_dir / "xdg-cache")
    env["npm_config_cache"] = str(cache_dir / "npm-cache")
    env["UV_CACHE_DIR"] = str(cache_dir / "uv-cache")
    for folder in (
        home,
        roaming,
        local,
        onedrive,
        tmp,
        client_dir / "claude-config",
        client_dir / "codex-home",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    return env


@dataclass(frozen=True)
class RunOutcome:
    """The result of one client subprocess."""

    code: int | None
    """Exit code, or None when the process could not be spawned at all."""

    stdout: str
    stderr: str
    error: str | None = None
    """Spawn/timeout error text when code is None or the run timed out."""


class ClientRunner(Protocol):
    """Runs one client command; tests inject a fake."""

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: float,
    ) -> RunOutcome: ...


class SubprocessClientRunner:
    """Real subprocesses: argument lists, DEVNULL stdin, timeouts, group kills."""

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: float,
    ) -> RunOutcome:
        try:
            proc = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=(sys.platform != "win32"),
            )
        except OSError as exc:
            return RunOutcome(None, "", "", f"cannot spawn {argv[0]!r}: {exc}")
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process(proc)
            return RunOutcome(
                None,
                "",
                "",
                f"timeout after {timeout}s (killed): {' '.join(argv)}",
            )
        return RunOutcome(
            proc.returncode,
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
        )


# ---------------------------------------------------------------------------
# Report model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientCheck:
    """One row of the clients table."""

    client: str
    version: str
    result: str
    detail: str


@dataclass(frozen=True)
class ClientsReport:
    """The outcome of a whole ``vitools clients`` run."""

    root: Path
    checks: tuple[ClientCheck, ...]

    @property
    def ok(self) -> bool:
        """True when no available client FAILED (not-available/verified don't fail)."""
        return all(check.result != RESULT_FAIL for check in self.checks)


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI sequences (client tables are colorized)."""
    return _CSI_RE.sub("", text).replace("\r", "")


def _tail(text: str, *, limit: int = 160) -> str:
    """The last non-empty line of ``text``, truncated (for failure details)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "(no output)"
    tail = lines[-1]
    return tail if len(tail) <= limit else tail[: limit - 1] + "…"


def _probed_version(outcome: RunOutcome, pinned: str) -> tuple[str, str | None]:
    """Extract the self-reported semver from a --version probe.

    Returns (version-for-the-table, failure-reason). The reason is None when
    the probe exited 0 and reported exactly the pinned version.
    """
    if outcome.code is None:
        return pinned, outcome.error or "client could not be spawned"
    combined = outcome.stdout + "\n" + outcome.stderr
    match = _VERSION_RE.search(combined)
    reported = match.group(0) if match else None
    if outcome.code != 0:
        return reported or pinned, f"--version exited {outcome.code}: {_tail(combined)}"
    if reported is None:
        return pinned, f"--version printed no semver: {_tail(combined)}"
    if reported != pinned:
        return reported, f"reported {reported}, pinned {pinned}"
    return reported, None


# ---------------------------------------------------------------------------
# Per-client check context
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Context:
    """Everything one client check needs (root data + isolated runner)."""

    spec: ClientSpec
    root: Path
    catalog: CatalogManifest
    units: tuple[Unit, ...]
    runner: ClientRunner
    env: Mapping[str, str]
    work_dir: Path

    def targeted_units(self) -> list[Unit]:
        """Shippable units whose effective targets include this client."""
        return [unit for unit in self.units if is_targeted(unit, self.catalog, self.spec.id)]

    def mcp_units(self) -> list[Unit]:
        """Targeted units that declare an MCP entrypoint."""
        return [unit for unit in self.targeted_units() if mcp_entrypoint(unit) is not None]

    def run(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        timeout: float = _STEP_TIMEOUT_SECONDS,
    ) -> RunOutcome:
        return self.runner.run(
            [*self.spec.base_argv(), *args],
            cwd=cwd if cwd is not None else self.root,
            env=self.env,
            timeout=timeout,
        )


def _fail(ctx: _Context, version: str, detail: str) -> ClientCheck:
    return ClientCheck(ctx.spec.id, version, RESULT_FAIL, detail)


def _step_failure(ctx: _Context, version: str, step: str, outcome: RunOutcome) -> ClientCheck:
    combined = (outcome.stdout + "\n" + outcome.stderr).strip()
    if outcome.code is None:
        return _fail(ctx, version, f"{step}: {outcome.error}")
    return _fail(ctx, version, f"{step} exited {outcome.code}: {_tail(combined)}")


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------


def _check_claude_code(ctx: _Context) -> ClientCheck:
    version, reason = _probed_version(
        ctx.run(["--version"], timeout=_VERSION_TIMEOUT_SECONDS), ctx.spec.version
    )
    if reason is not None:
        return ClientCheck(ctx.spec.id, version, RESULT_NOT_AVAILABLE, reason)
    units = ctx.targeted_units()
    marketplace = ctx.catalog.marketplace.name

    outcome = ctx.run(["plugin", "validate", "--strict", str(ctx.root)])
    if outcome.code != 0:
        return _step_failure(ctx, version, "plugin validate --strict <root>", outcome)
    for unit in units:
        outcome = ctx.run(["plugin", "validate", "--strict", str(ctx.root / "plugins" / unit.slug)])
        if outcome.code != 0:
            return _step_failure(
                ctx, version, f"plugin validate --strict plugins/{unit.slug}", outcome
            )

    outcome = ctx.run(["plugin", "marketplace", "add", str(ctx.root)])
    if outcome.code != 0:
        return _step_failure(ctx, version, "plugin marketplace add", outcome)
    for unit in units:
        outcome = ctx.run(["plugin", "install", f"{unit.slug}@{marketplace}"])
        if outcome.code != 0:
            return _step_failure(ctx, version, f"plugin install {unit.slug}@{marketplace}", outcome)

    outcome = ctx.run(["plugin", "list", "--json"])
    if outcome.code != 0:
        return _step_failure(ctx, version, "plugin list --json", outcome)
    try:
        listed = json.loads(outcome.stdout)
    except json.JSONDecodeError as exc:
        return _fail(ctx, version, f"plugin list --json did not parse: {exc}")
    if not isinstance(listed, list):
        return _fail(ctx, version, "plugin list --json did not return an array")
    by_id = {entry.get("id"): entry for entry in listed if isinstance(entry, dict)}
    for unit in units:
        entry = by_id.get(f"{unit.slug}@{marketplace}")
        if entry is None:
            return _fail(
                ctx, version, f"plugin list --json: {unit.slug}@{marketplace} not installed"
            )
        if entry.get("version") != unit.version:
            return _fail(
                ctx,
                version,
                f"plugin list --json: {unit.slug} version {entry.get('version')!r}"
                f" != manifest {unit.version}",
            )
        if entry.get("enabled") is not True:
            return _fail(ctx, version, f"plugin list --json: {unit.slug} not enabled")
        mcp = mcp_entrypoint(unit)
        if mcp is not None:
            servers = entry.get("mcpServers")
            if not isinstance(servers, dict) or mcp.server_name not in servers:
                return _fail(
                    ctx,
                    version,
                    f"plugin list --json: {unit.slug} reports no MCP server {mcp.server_name!r}",
                )

    skill_count = 0
    for unit in units:
        outcome = ctx.run(["plugin", "details", f"{unit.slug}@{marketplace}"])
        if outcome.code != 0:
            return _step_failure(ctx, version, f"plugin details {unit.slug}@{marketplace}", outcome)
        text = strip_ansi(outcome.stdout)
        for ref in unit.skills:
            if ref.name not in text:
                return _fail(
                    ctx, version, f"plugin details {unit.slug}: skill {ref.name!r} not reported"
                )
            skill_count += 1
    detail = (
        f"validate --strict ok (root + {len(units)} plugin(s)); marketplace added; "
        f"{len(units)} installed; list --json versions+enabled"
        f"{'+' + str(len(ctx.mcp_units())) + ' MCP server' if ctx.mcp_units() else ''} ok; "
        f"details reports {skill_count} skill(s)"
    )
    return ClientCheck(ctx.spec.id, version, RESULT_PASS, detail)


# ---------------------------------------------------------------------------
# Codex
# ---------------------------------------------------------------------------


def _check_codex(ctx: _Context) -> ClientCheck:
    version, reason = _probed_version(
        ctx.run(["--version"], timeout=_VERSION_TIMEOUT_SECONDS), ctx.spec.version
    )
    if reason is not None:
        return ClientCheck(ctx.spec.id, version, RESULT_NOT_AVAILABLE, reason)
    units = ctx.targeted_units()
    marketplace = ctx.catalog.marketplace.name

    outcome = ctx.run(["plugin", "marketplace", "add", str(ctx.root)])
    if outcome.code != 0:
        return _step_failure(ctx, version, "plugin marketplace add", outcome)
    for unit in units:
        outcome = ctx.run(["plugin", "add", f"{unit.slug}@{marketplace}"])
        if outcome.code != 0:
            return _step_failure(ctx, version, f"plugin add {unit.slug}@{marketplace}", outcome)

    outcome = ctx.run(["plugin", "list", "--json"])
    if outcome.code != 0:
        return _step_failure(ctx, version, "plugin list --json", outcome)
    try:
        payload = json.loads(outcome.stdout)
    except json.JSONDecodeError as exc:
        return _fail(ctx, version, f"plugin list --json did not parse: {exc}")
    installed = payload.get("installed") if isinstance(payload, dict) else None
    if not isinstance(installed, list):
        return _fail(ctx, version, "plugin list --json: no installed array")
    by_id = {entry.get("pluginId"): entry for entry in installed if isinstance(entry, dict)}
    for unit in units:
        entry = by_id.get(f"{unit.slug}@{marketplace}")
        if entry is None:
            return _fail(
                ctx, version, f"plugin list --json: {unit.slug}@{marketplace} not installed"
            )
        if entry.get("version") != unit.version:
            return _fail(
                ctx,
                version,
                f"plugin list --json: {unit.slug} version {entry.get('version')!r}"
                f" != manifest {unit.version}",
            )
        if entry.get("enabled") is not True:
            return _fail(ctx, version, f"plugin list --json: {unit.slug} not enabled")

    mcp_units = ctx.mcp_units()
    if mcp_units:
        outcome = ctx.run(["mcp", "list", "--json"])
        if outcome.code != 0:
            return _step_failure(ctx, version, "mcp list --json", outcome)
        try:
            servers = json.loads(outcome.stdout)
        except json.JSONDecodeError as exc:
            return _fail(ctx, version, f"mcp list --json did not parse: {exc}")
        if not isinstance(servers, list):
            return _fail(ctx, version, "mcp list --json did not return an array")
        by_name = {entry.get("name"): entry for entry in servers if isinstance(entry, dict)}
        for unit in mcp_units:
            name = server_name(unit)
            entry = by_name.get(name)
            if entry is None:
                return _fail(ctx, version, f"mcp list --json: server {name!r} not reported")
            if entry.get("enabled") is not True:
                return _fail(ctx, version, f"mcp list --json: server {name!r} not enabled")
            transport = entry.get("transport")
            if not isinstance(transport, dict) or transport.get("command") != "uvx":
                return _fail(ctx, version, f"mcp list --json: server {name!r} command is not uvx")
    detail = f"marketplace added; {len(units)} plugin(s) added; list --json versions+enabled ok" + (
        f"; mcp list --json reports {len(mcp_units)} server(s) via uvx" if mcp_units else ""
    )
    return ClientCheck(ctx.spec.id, version, RESULT_PASS, detail)


# ---------------------------------------------------------------------------
# OpenCode
# ---------------------------------------------------------------------------


def _write_opencode_project(project: Path, servers: Mapping[str, Mapping[str, object]]) -> None:
    """Write ``<project>/opencode.jsonc`` with the V2 ``mcp.servers`` shape."""
    project.mkdir(parents=True, exist_ok=True)
    payload = {"$schema": "https://opencode.ai/config.json", "mcp": {"servers": servers}}
    (project / "opencode.jsonc").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _opencode_server_lines(text: str, name: str) -> list[str]:
    """Stripped output lines that mention server ``name``."""
    return [line for line in strip_ansi(text).splitlines() if name in line]


def _check_opencode(ctx: _Context) -> ClientCheck:
    version, reason = _probed_version(
        ctx.run(["--version"], timeout=_VERSION_TIMEOUT_SECONDS), ctx.spec.version
    )
    if reason is not None:
        return ClientCheck(ctx.spec.id, version, RESULT_NOT_AVAILABLE, reason)
    mcp_units = ctx.mcp_units()

    # (1) The committed generated config is ACCEPTED (V2 mcp.servers shape):
    # copy adapters/configs/opencode.jsonc into a temp project and assert every
    # expected server is REGISTERED (appears in `mcp list`). Pre-release the
    # connection itself fails (private repo, no tag — correction 21), so this
    # step asserts registration, not connection.
    generated = ctx.root / "adapters" / "configs" / "opencode.jsonc"
    if not generated.is_file():
        return _fail(ctx, version, "adapters/configs/opencode.jsonc missing (run vitools sync)")
    project = ctx.work_dir / "project-generated"
    project.mkdir(parents=True, exist_ok=True)
    (project / "opencode.jsonc").write_bytes(generated.read_bytes())
    outcome = ctx.run(["mcp", "list"], cwd=project)
    if outcome.code != 0:
        return _step_failure(ctx, version, "mcp list (generated config)", outcome)
    for unit in mcp_units:
        if not _opencode_server_lines(outcome.stdout + outcome.stderr, server_name(unit)):
            return _fail(
                ctx,
                version,
                f"generated opencode.jsonc not accepted: server {server_name(unit)!r} "
                "not registered by `mcp list`",
            )

    # (2) Real connection test BEFORE any tag exists: the local override
    # commands (same source as `vitools configs --local`) point at the local
    # workspace; assert the client reports each server CONNECTED.
    try:
        overrides = local_override_entries(ctx.root)
    except GenerationError as exc:
        return _fail(ctx, version, f"local override commands unavailable: {exc}")
    if overrides:
        servers: dict[str, Mapping[str, object]] = {}
        for override in overrides:
            servers[override.server_name] = {
                "type": "local",
                "command": list(override.argv),
                "codemode": False,
                "timeout": {
                    "startup": override.startup_timeout_seconds * 1000,
                    "catalog": override.startup_timeout_seconds * 1000,
                    "execution": override.timeout_seconds * 1000,
                },
            }
        local_project = ctx.work_dir / "project-local"
        _write_opencode_project(local_project, servers)
        outcome = ctx.run(["mcp", "list"], cwd=local_project, timeout=_CONNECT_TIMEOUT_SECONDS)
        if outcome.code != 0:
            return _step_failure(ctx, version, "mcp list (local connection)", outcome)
        combined = outcome.stdout + outcome.stderr
        for override in overrides:
            lines = _opencode_server_lines(combined, override.server_name)
            if not lines:
                return _fail(
                    ctx, version, f"local connection: server {override.server_name!r} not listed"
                )
            if not any("connected" in line for line in lines):
                return _fail(
                    ctx,
                    version,
                    f"local connection: server {override.server_name!r} not connected "
                    f"({_tail(chr(10).join(lines))})",
                )
        connect_note = f"; local connection: {len(overrides)} server(s) connected"
    else:
        connect_note = "; no MCP tools to connect"
    detail = (
        f"generated opencode.jsonc accepted (V2 shape, {len(mcp_units)} server(s) registered)"
        + connect_note
    )
    return ClientCheck(ctx.spec.id, version, RESULT_PASS, detail)


# ---------------------------------------------------------------------------
# Mistral Vibe
# ---------------------------------------------------------------------------


def _check_mistral_vibe(ctx: _Context) -> ClientCheck:
    version, reason = _probed_version(
        ctx.run(["--version"], timeout=_VERSION_TIMEOUT_SECONDS), ctx.spec.version
    )
    if reason is not None:
        return ClientCheck(ctx.spec.id, version, RESULT_NOT_AVAILABLE, reason)

    # Supported no-account surface: `vibe config schema` prints Vibe's own
    # config JSON schema. There is NO supported plugin list/validate command
    # in 3.2.9, so plugin loading stays "not verified" (manual check in
    # docs/manual-checks.md); what IS machine-checked here is that the
    # generated standalone config conforms to the client's own schema.
    outcome = ctx.run(["config", "schema"])
    if outcome.code != 0:
        return _step_failure(ctx, version, "config schema", outcome)
    try:
        schema = json.loads(outcome.stdout)
    except json.JSONDecodeError as exc:
        return _fail(ctx, version, f"config schema did not parse as JSON: {exc}")
    if not isinstance(schema, dict):
        return _fail(ctx, version, "config schema did not return an object")

    generated = ctx.root / "adapters" / "configs" / "mistral-vibe.config.toml"
    if not generated.is_file():
        return _fail(
            ctx, version, "adapters/configs/mistral-vibe.config.toml missing (run vitools sync)"
        )
    try:
        config = tomllib.loads(generated.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        return _fail(ctx, version, f"generated mistral-vibe.config.toml does not parse: {exc}")
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(config),
        key=lambda error: error.json_path,
    )
    if errors:
        first = errors[0]
        return _fail(
            ctx,
            version,
            f"generated config INVALID per `vibe config schema`: {first.json_path} {first.message}",
        )
    expected = {server_name(unit) for unit in ctx.mcp_units()}
    declared = {
        entry.get("name") for entry in config.get("mcp_servers", []) if isinstance(entry, dict)
    }
    missing = expected - declared
    if missing:
        return _fail(
            ctx, version, f"generated config missing server(s): {', '.join(sorted(missing))}"
        )
    detail = (
        f"runs credential-free; generated standalone config VALID per `vibe config schema` "
        f"({len(declared)} server(s)); plugin loading NOT verifiable without sign-in "
        "(see docs/manual-checks.md)"
    )
    return ClientCheck(ctx.spec.id, version, RESULT_NOT_VERIFIED, detail)


# ---------------------------------------------------------------------------
# Whole-run orchestration
# ---------------------------------------------------------------------------

_CHECK_FUNCTIONS = {
    "claude-code": _check_claude_code,
    "codex": _check_codex,
    "opencode": _check_opencode,
    "mistral-vibe": _check_mistral_vibe,
}


def run_client_checks(
    root: Path | None,
    *,
    only: str | None = None,
    runner: ClientRunner | None = None,
    base_env: Mapping[str, str] | None = None,
) -> ClientsReport:
    """Run every selected client's checks in an isolated temporary home.

    ``only`` selects a single client id (``--client``); unknown ids raise
    CommandError with exit code 2. The temporary tree (per-client homes plus
    shared npm/uv caches) is removed when the run ends.
    """
    resolved = resolve_root(root)
    specs = load_client_specs(resolved)
    if only is not None:
        if only not in specs:
            known = ", ".join(sorted(specs))
            raise CommandError(
                f"unknown client {only!r} (rule: clients-usage; fix: pass one of: {known})",
                code=2,
            )
        selected = {only: specs[only]}
    else:
        selected = specs
    try:
        catalog = load_catalog(resolved)
        units, errors = load_units(resolved)
    except Exception as exc:  # ManifestError
        raise CommandError(f"repository manifests do not load: {exc}", code=1) from exc
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise CommandError(f"unit manifest(s) do not validate: {messages}", code=1)
    shippable = tuple(shippable_units(units))

    run = runner if runner is not None else SubprocessClientRunner()
    env_base = dict(base_env) if base_env is not None else dict(os.environ)
    checks: list[ClientCheck] = []
    with tempfile.TemporaryDirectory(prefix="vitools-clients-") as temp:
        temp_root = Path(temp)
        cache_dir = temp_root / "caches"
        cache_dir.mkdir(parents=True, exist_ok=True)
        for client_id in sorted(selected):
            spec = selected[client_id]
            check_fn = _CHECK_FUNCTIONS.get(client_id)
            client_dir = temp_root / client_id
            client_dir.mkdir(parents=True, exist_ok=True)
            env = isolated_env(env_base, client_dir, cache_dir)
            if check_fn is None:
                checks.append(
                    ClientCheck(
                        client_id,
                        spec.version,
                        RESULT_NOT_AVAILABLE,
                        "no check implemented for this client id yet",
                    )
                )
                continue
            ctx = _Context(
                spec=spec,
                root=resolved,
                catalog=catalog,
                units=shippable,
                runner=run,
                env=env,
                work_dir=client_dir / "work",
            )
            ctx.work_dir.mkdir(parents=True, exist_ok=True)
            try:
                checks.append(check_fn(ctx))
            except Exception as exc:  # a check bug must not lose the other rows
                checks.append(
                    ClientCheck(client_id, spec.version, RESULT_FAIL, f"internal error: {exc!r}")
                )
    return ClientsReport(root=resolved, checks=tuple(checks))


def format_clients_table(report: ClientsReport) -> str:
    """Render the ONE table: client | version | result | detail."""
    headers = ("CLIENT", "VERSION", "RESULT", "DETAIL")
    rows = [(check.client, check.version, check.result, check.detail) for check in report.checks]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines = ["  ".join(header.ljust(widths[i]) for i, header in enumerate(headers))]
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    failed = [check.client for check in report.checks if check.result == RESULT_FAIL]
    if failed:
        lines.append(f"FAILED: {', '.join(failed)}")
    else:
        lines.append("OK: no available client failed")
    return "\n".join(lines)


def log_client_diagnostics(report: ClientsReport) -> None:
    """Per-client one-line diagnostics to stderr (the table stays on stdout)."""
    for check in report.checks:
        print(f"{check.client}: {check.result} — {check.detail}", file=sys.stderr)
