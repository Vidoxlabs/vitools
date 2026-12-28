"""Sandboxed trial execution boundary for Crucible (M4).

``SandboxBackend`` is the mission-mandated external-boundary Protocol seam:
every technique trial (exec-script fan-outs, PaperCoder clean-room
reproduction, BFTS draft forks) executes through it, so tests inject fakes
and production swaps providers without touching trial logic.

``LocalCleanEnvSandbox`` (the default, zero-dep backend)
---------------------------------------------------------
- Disposable tempdir per instance (``tempfile.mkdtemp``); :meth:`fork`
  returns a fresh instance seeded with a copy of the parent's files
  (deterministic BFTS branching seam).
- Child processes spawn with ARGUMENT LISTS ONLY (``shell=False``
  everywhere — grep proof in tests), ``stdin=subprocess.DEVNULL`` (trial
  scripts get immediate EOF, never the harness's stdin), explicit
  wall-clock timeouts, and captured stdout/stderr.
- Environment: a minimal allowlist passes through from the parent env —
  exactly ``PATH`` and (on Windows) ``SYSTEMROOT`` — plus ``HOME`` forced
  to the sandbox tempdir and ``LANG`` forced to ``C.UTF-8``; everything
  else is dropped, and :func:`crucible.security.strip_secret_env` runs on
  the final mapping as defense in depth (declared secret vars never reach
  a trial child even if one is ever added to the allowlist). See
  :func:`build_child_env`.
- Python children run as ``sys.executable -I`` (isolated mode: no user
  site-packages, no ``PYTHONPATH``/``PYTHONSTARTUP`` influence) via
  :meth:`LocalCleanEnvSandbox.python_argv`.
- Timeout kill terminates the WHOLE process tree: on POSIX the child
  starts a new session (``start_new_session=True``) and the kill signals
  the process group (``os.killpg(..., SIGKILL)``), so grandchildren die
  too (mirroring ``vitools_core.smoke._kill_process``). Windows fallback:
  ``proc.kill()`` only — the stdlib offers no process-tree kill on
  Windows (``CREATE_NEW_PROCESS_GROUP`` + ``GenerateConsoleCtrlEvent``
  is console-attached and unreliable for detached trees), so
  Windows grandchildren are a documented best-effort limitation.
- NO host Docker socket mounts: this backend never references or mounts
  the host container-runtime socket; it is plain subprocess + tempdir
  containment (grep proof in tests).

Lazy E2B/Modal adapters (the ``[sandbox]`` extra)
-------------------------------------------------
``E2BSandbox`` / ``ModalSandbox`` import their provider SDKs lazily
inside ``__init__``, guarded by :func:`require_sandbox_extra` (find_spec,
no import). Requesting ``backend="e2b"|"modal"`` via :func:`make_sandbox`
WITHOUT the extra fails fast with ``CRUCIBLE_SANDBOX_NOT_INSTALLED``
(exit 6, remediation = :data:`crucible.errors.SANDBOX_EXTRA_INSTALL_COMMAND`)
BEFORE any network activity. Remote providers expose a command-STRING
exec API, so the adapters join the argument list with ``shlex.join``
(POSIX quoting) — the argument-lists-only rule governs LOCAL spawning,
which never invokes a shell. Their network behavior is exercised in
tests ONLY through injected fake clients (the ``client`` seam); a client
injected means the SDK is never looked up, let alone imported.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from crucible.errors import CrucibleError
from crucible.paths import validate_relative_path
from crucible.security import strip_secret_env

#: Environment variable names passed through from the parent environment
#: to trial children (everything else is dropped). ``PATH`` lets the
#: child find interpreters/tools; ``SYSTEMROOT`` is required by CPython
#: on Windows. Both then pass through ``strip_secret_env`` regardless.
SANDBOX_ENV_ALLOWLIST: tuple[str, ...] = ("PATH", "SYSTEMROOT")

#: Forced ``LANG`` for trial children (deterministic, ASCII-safe default).
SANDBOX_LANG = "C.UTF-8"

#: Grace period when reaping a killed child before giving up on wait().
_EXIT_GRACE_SECONDS = 5.0


@dataclass(frozen=True)
class SandboxResult:
    """One sandboxed execution's captured outcome.

    ``stdout``/``stderr`` are RAW captured text: any surface that shows
    them to a model must wrap them via
    :func:`crucible.security.wrap_untrusted` first (trial output is
    hostile data). ``timed_out`` marks a wall-clock timeout kill.
    """

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool


@runtime_checkable
class SandboxBackend(Protocol):
    """The external-boundary seam every trial execution goes through."""

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        cwd: Path | None = None,
    ) -> SandboxResult:
        """Execute ``argv`` (argument list, NO shell) with a wall-clock timeout."""
        ...

    def fork(self) -> SandboxBackend:
        """A fresh sandbox seeded with a copy of this one's files (BFTS seam)."""
        ...

    def write_file(self, relative: str, content: str) -> Path:
        """Seed a file into the sandbox workdir (trial input seeding)."""
        ...

    def python_argv(self, script: str, *args: str) -> list[str]:
        """The argument list for an isolated-mode Python child in this sandbox."""
        ...


def build_child_env(parent_env: Mapping[str, str], home: Path) -> dict[str, str]:
    """The minimal, secret-stripped environment for one trial child.

    Exactly :data:`SANDBOX_ENV_ALLOWLIST` names pass through from
    ``parent_env``; ``HOME`` is forced to ``home`` (the sandbox tempdir)
    and ``LANG`` to :data:`SANDBOX_LANG`; every other variable is
    dropped. :func:`strip_secret_env` runs on the result as defense in
    depth, so a declared secret can never reach a trial child even if it
    is ever added to the allowlist.
    """
    child = {key: parent_env[key] for key in SANDBOX_ENV_ALLOWLIST if key in parent_env}
    child["HOME"] = str(home)
    child["LANG"] = SANDBOX_LANG
    return strip_secret_env(child)


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Kill the whole process tree, reap the child; no orphans.

    POSIX: the child was started with ``start_new_session=True``, so it
    leads its own process group and ``os.killpg`` SIGKILLs the group —
    grandchildren included. Windows fallback: ``proc.kill()`` only (the
    stdlib has no process-tree kill there; documented limitation).
    """
    with contextlib.suppress(OSError):
        if sys.platform != "win32":  # POSIX-only attrs; mypy skips on win32
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=_EXIT_GRACE_SECONDS)


class LocalCleanEnvSandbox:
    """The default zero-dep backend: tempdir + stripped env + tree kill.

    ``workdir`` defaults to a fresh disposable tempdir; pass an explicit
    directory to reuse one (tests). ``env`` defaults to ``os.environ``
    and is filtered through :func:`build_child_env` for every child.
    """

    def __init__(
        self,
        workdir: Path | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if workdir is not None:
            self._workdir = workdir
        else:
            self._workdir = Path(tempfile.mkdtemp(prefix="crucible-sandbox-"))
        self._workdir.mkdir(parents=True, exist_ok=True)
        self._env: dict[str, str] = dict(env) if env is not None else dict(os.environ)

    @property
    def workdir(self) -> Path:
        """The disposable working directory children run in."""
        return self._workdir

    def write_file(self, relative: str, content: str) -> Path:
        """Seed a file into the sandbox workdir; return its path.

        ``relative`` must be a plain relative POSIX-style path inside the
        workdir (no ``..``, no absolute) — validated fail-closed.
        """
        validate_relative_path(relative)
        target = self._workdir.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        return target

    def python_argv(self, script: str, *args: str) -> list[str]:
        """``sys.executable -I <script> <args>`` — isolated-mode Python child."""
        return [sys.executable, "-I", script, *args]

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        cwd: Path | None = None,
    ) -> SandboxResult:
        """Execute ``argv`` with argument lists only, a timeout, and tree kill.

        ``shell=False`` (the default and never overridden), ``stdin`` is
        ``DEVNULL``, the environment is :func:`build_child_env`, and on
        POSIX the child leads a new session so a timeout kill signals the
        whole process group. Captured stdout/stderr are returned RAW —
        wrap via ``wrap_untrusted`` before surfacing them to a model.
        """
        if timeout_seconds <= 0:
            raise CrucibleError.trial_invalid(
                f"timeout_seconds must be positive, got {timeout_seconds}"
            )
        child_env = build_child_env(self._env, self._workdir)
        kwargs: dict[str, Any] = {}
        if sys.platform != "win32":  # mypy narrows sys.platform per target
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd if cwd is not None else self._workdir),
            env=child_env,
            text=True,
            errors="replace",
            **kwargs,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
            return SandboxResult(
                returncode=int(proc.returncode),
                stdout=stdout,
                stderr=stderr,
                timed_out=False,
            )
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            stdout, stderr = proc.communicate()
            return SandboxResult(
                returncode=int(proc.returncode if proc.returncode is not None else -1),
                stdout=stdout if stdout is not None else "",
                stderr=stderr if stderr is not None else "",
                timed_out=True,
            )

    def fork(self) -> LocalCleanEnvSandbox:
        """A fresh disposable tempdir seeded with a copy of this one's files."""
        forked = LocalCleanEnvSandbox(env=self._env)
        for entry in sorted(self._workdir.iterdir()):
            target = forked.workdir / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target)
            else:
                shutil.copy2(entry, target)
        return forked

    def cleanup(self) -> None:
        """Remove the disposable tempdir tree (best-effort)."""
        shutil.rmtree(self._workdir, ignore_errors=True)


def require_sandbox_extra(provider: str) -> None:
    """Fail fast with CRUCIBLE_SANDBOX_NOT_INSTALLED (exit 6) when missing.

    Checks ``find_spec`` for the provider's SDK module WITHOUT importing
    it; raises :class:`MissingPrerequisiteError` whose remediation names
    the exact install command
    (:data:`crucible.errors.SANDBOX_EXTRA_INSTALL_COMMAND`). Called
    BEFORE any network activity when the real remote backend is requested
    without an injected client.
    """
    if find_spec(provider) is None:
        raise CrucibleError.sandbox_not_installed(
            f"backend={provider!r} requires the [sandbox] extra; the SDK module "
            f"{provider!r} is not importable in this install. The base install "
            "runs trials on the zero-dep local clean-env sandbox only."
        )


class _RemoteSandboxBase:
    """Shared machinery for the lazy provider adapters (E2B, Modal).

    The provider SDK is imported lazily in ``__init__`` ONLY when no
    client is injected; tests always inject a fake client, so the SDK is
    never looked up or imported in the test suite. Remote providers
    expose a command-string exec API, so ``run`` joins the argument list
    with ``shlex.join`` (POSIX quoting); the argument-lists-only rule
    governs LOCAL spawning, which never invokes a shell.
    """

    provider: str = ""

    def __init__(self, client: Any | None = None) -> None:
        if client is None:
            require_sandbox_extra(self.provider)
            client = self._connect()
        self._client = client

    def _connect(self) -> Any:
        """Import the provider SDK lazily and open a remote sandbox."""
        raise NotImplementedError

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        cwd: Path | None = None,
    ) -> SandboxResult:
        """Execute via the provider client seam (fake in tests, SDK in prod)."""
        command = shlex.join([str(part) for part in argv])
        raw = self._client.run_command(command, timeout=timeout_seconds)
        return SandboxResult(
            returncode=int(raw.get("exit_code", 1)),
            stdout=str(raw.get("stdout", "")),
            stderr=str(raw.get("stderr", "")),
            timed_out=bool(raw.get("timed_out", False)),
        )

    def fork(self) -> SandboxBackend:
        """Branch via the provider client seam (``client.fork()``)."""
        fork_method = getattr(self._client, "fork", None)
        if not callable(fork_method):
            raise CrucibleError.not_implemented(
                f"backend={self.provider!r} client does not expose fork(); "
                "BFTS branching needs a provider with sandbox forking"
            )
        return type(self)(client=fork_method())

    def write_file(self, relative: str, content: str) -> Path:
        """Seed a file via the provider client seam (``client.write_file``)."""
        validate_relative_path(relative)
        write_method = getattr(self._client, "write_file", None)
        if not callable(write_method):
            raise CrucibleError.not_implemented(
                f"backend={self.provider!r} client does not expose write_file(); "
                "trial input seeding needs a provider with file upload"
            )
        write_method(relative, content)
        return Path(relative)

    def python_argv(self, script: str, *args: str) -> list[str]:
        """``python3 -I`` — remote images provide Python on PATH (documented)."""
        return ["python3", "-I", script, *args]


class E2BSandbox(_RemoteSandboxBase):
    """The lazy E2B adapter ([sandbox] extra); tests inject fake clients."""

    provider = "e2b"

    def _connect(self) -> Any:
        import e2b  # lazy: guarded by require_sandbox_extra in __init__

        return e2b.Sandbox()


class ModalSandbox(_RemoteSandboxBase):
    """The lazy Modal adapter ([sandbox] extra); tests inject fake clients."""

    provider = "modal"

    def _connect(self) -> Any:
        import modal  # lazy: guarded by require_sandbox_extra in __init__

        return modal.Sandbox.create()


def make_sandbox(
    backend: str,
    *,
    client: Any | None = None,
    env: Mapping[str, str] | None = None,
) -> SandboxBackend:
    """Build the requested backend; remote backends fail fast without the extra.

    ``backend="local"`` returns a :class:`LocalCleanEnvSandbox` (zero
    dep). ``"e2b"`` / ``"modal"`` require the ``[sandbox]`` extra UNLESS
    a client is injected (the test seam): without the extra they raise
    ``CRUCIBLE_SANDBOX_NOT_INSTALLED`` (exit 6) BEFORE any network
    activity. Unknown backends raise ``CRUCIBLE_TRIAL_INVALID`` (exit 2).
    """
    if backend == "local":
        return LocalCleanEnvSandbox(env=env)
    if backend == "e2b":
        return E2BSandbox(client=client)
    if backend == "modal":
        return ModalSandbox(client=client)
    raise CrucibleError.trial_invalid(
        f"unknown sandbox backend {backend!r}; expected one of: local, e2b, modal"
    )


__all__ = [
    "SANDBOX_ENV_ALLOWLIST",
    "SANDBOX_LANG",
    "E2BSandbox",
    "LocalCleanEnvSandbox",
    "ModalSandbox",
    "SandboxBackend",
    "SandboxResult",
    "build_child_env",
    "make_sandbox",
    "require_sandbox_extra",
]
