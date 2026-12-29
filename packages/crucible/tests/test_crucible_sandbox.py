"""Tests for crucible.sandbox (M4): the sandboxed trial execution boundary.

Covers the zero-dep ``LocalCleanEnvSandbox`` (disposable tempdir per
instance, argument-lists-only spawning, wall-clock timeouts with
process-tree kill, stdin closed, secret-stripped minimal env, ``fork()``
seeding), the lazy E2B/Modal adapters behind the ``[sandbox]`` extra
(guard fires CRUCIBLE_SANDBOX_NOT_INSTALLED exit 6 BEFORE any network;
network behavior exercised ONLY through injected fake clients under a
socket booby-trap), and the subprocess-hygiene proofs (no shell
interpretation, grandchild kill on timeout).
"""

from __future__ import annotations

import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from crucible.errors import CrucibleError, MissingPrerequisiteError
from crucible.sandbox import (
    E2BSandbox,
    LocalCleanEnvSandbox,
    ModalSandbox,
    SandboxResult,
    build_child_env,
    make_sandbox,
)

SECRET_VALUE = "s3cr3t-sandbox-proof-value"


def _python(script: Path, *args: str) -> list[str]:
    return [sys.executable, "-I", str(script), *args]


def _write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


# --- LocalCleanEnvSandbox: basics --------------------------------------------


def test_run_captures_stdout_stderr_and_returncode(tmp_path: Path) -> None:
    script = _write(
        tmp_path / "ok.py",
        "import sys\nprint('out-line')\nprint('err-line', file=sys.stderr)\nsys.exit(3)\n",
    )
    sandbox = LocalCleanEnvSandbox()
    try:
        result = sandbox.run(_python(script), timeout_seconds=30)
        assert isinstance(result, SandboxResult)
        assert result.returncode == 3
        assert "out-line" in result.stdout
        assert "err-line" in result.stderr
        assert result.timed_out is False
    finally:
        sandbox.cleanup()


def test_workdir_is_a_disposable_tempdir(tmp_path: Path) -> None:
    sandbox = LocalCleanEnvSandbox()
    try:
        assert sandbox.workdir.is_dir()
        assert sandbox.workdir != tmp_path
        # The caller can seed files into the disposable workdir.
        seeded = sandbox.write_file("seed.txt", "hello\n")
        assert seeded.read_text(encoding="utf-8") == "hello\n"
        assert seeded.parent == sandbox.workdir
    finally:
        sandbox.cleanup()
    assert not sandbox.workdir.exists()


def test_no_shell_interpretation_of_arguments(tmp_path: Path) -> None:
    """Argument lists only: metacharacters are inert argv elements."""
    marker = tmp_path / "pwned"
    script = _write(tmp_path / "weird;name $(touch pwned).py", "print('ran')\n")
    sandbox = LocalCleanEnvSandbox()
    try:
        result = sandbox.run(
            [sys.executable, "-I", str(script), "; touch " + str(marker), "$(id)"],
            timeout_seconds=30,
        )
        assert result.returncode == 0, result.stderr
        assert "ran" in result.stdout
        assert not marker.exists()
    finally:
        sandbox.cleanup()


def test_stdin_is_closed(tmp_path: Path) -> None:
    """stdin=DEVNULL: a script reading stdin gets immediate EOF, never blocks."""
    script = _write(
        tmp_path / "stdin.py",
        "import sys\ndata = sys.stdin.read()\nprint(f'stdin-bytes:{len(data)}')\n",
    )
    sandbox = LocalCleanEnvSandbox()
    try:
        result = sandbox.run(_python(script), timeout_seconds=15)
        assert result.returncode == 0, result.stderr
        assert "stdin-bytes:0" in result.stdout
    finally:
        sandbox.cleanup()


# --- Environment hygiene ------------------------------------------------------


def test_build_child_env_allowlist_and_secret_strip(tmp_path: Path) -> None:
    """Exactly PATH/SYSTEMROOT pass through; HOME/LANG forced; secrets stripped."""
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/real/home",
        "LANG": "en_US.UTF-8",
        "E2B_API_KEY": SECRET_VALUE,
        "AWS_SECRET_ACCESS_KEY": SECRET_VALUE,
        "RANDOM_HOST_VAR": "nope",
    }
    child = build_child_env(env, tmp_path)
    assert child["PATH"] == "/usr/bin:/bin"
    assert child["HOME"] == str(tmp_path)
    assert child["LANG"] == "C.UTF-8"
    assert "E2B_API_KEY" not in child
    assert "AWS_SECRET_ACCESS_KEY" not in child
    assert "RANDOM_HOST_VAR" not in child


def test_secret_env_stripping_proof_script_cannot_see_secrets(tmp_path: Path) -> None:
    """A trial script that prints env vars must NOT see stripped secrets."""
    script = _write(
        tmp_path / "env.py",
        "import os\n"
        "print('key:' + str(os.environ.get('E2B_API_KEY')))\n"
        "print('home:' + str(os.environ.get('HOME')))\n"
        "print('hostvar:' + str(os.environ.get('RANDOM_HOST_VAR')))\n",
    )
    env = dict(os.environ)
    env["E2B_API_KEY"] = SECRET_VALUE
    env["RANDOM_HOST_VAR"] = "host-value"
    sandbox = LocalCleanEnvSandbox(env=env)
    try:
        result = sandbox.run(_python(script), timeout_seconds=30)
        assert result.returncode == 0, result.stderr
        assert SECRET_VALUE not in result.stdout
        assert SECRET_VALUE not in result.stderr
        assert "key:None" in result.stdout
        assert "hostvar:None" in result.stdout
        assert f"home:{sandbox.workdir}" in result.stdout
    finally:
        sandbox.cleanup()


def test_strip_secret_env_applied_even_inside_allowlist(tmp_path: Path) -> None:
    """Defense in depth: strip_secret_env runs on the final child env."""
    from crucible.security import strip_secret_env

    env = {"PATH": "/usr/bin", "OTEL_EXPORTER_OTLP_HEADERS": SECRET_VALUE}
    child = build_child_env(env, tmp_path)
    assert strip_secret_env(child) == child  # already clean
    assert "OTEL_EXPORTER_OTLP_HEADERS" not in child


# --- Timeout + process-tree kill ----------------------------------------------


def test_timeout_kills_hanging_script(tmp_path: Path) -> None:
    script = _write(tmp_path / "hang.py", "import time\ntime.sleep(60)\n")
    sandbox = LocalCleanEnvSandbox()
    try:
        started = time.monotonic()
        result = sandbox.run(_python(script), timeout_seconds=1.5)
        elapsed = time.monotonic() - started
        assert result.timed_out is True
        assert elapsed < 30  # killed promptly, not after the full sleep
    finally:
        sandbox.cleanup()


@pytest.mark.skipif(sys.platform == "win32", reason="process-group kill is POSIX")
def test_timeout_kills_the_whole_process_tree_incl_grandchild(tmp_path: Path) -> None:
    """A hanging script's GRANDCHILD must die with the process-group kill.

    The script spawns a grandchild that writes a marker file after 3s, then
    hangs itself. The sandbox timeout (1.5s) kills the process group; if the
    grandchild survived it would write the marker at 3s. The test waits past
    3s and asserts the marker is absent.
    """
    marker = tmp_path / "grandchild-survived"
    grandchild_code = "import time; time.sleep(3); open(" + repr(str(marker)) + ", 'w').write('x')"
    script = _write(
        tmp_path / "tree.py",
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', " + repr(grandchild_code) + "])\n"
        "time.sleep(60)\n",
    )
    sandbox = LocalCleanEnvSandbox()
    try:
        result = sandbox.run(_python(script), timeout_seconds=1.5)
        assert result.timed_out is True
        time.sleep(3.5)  # past the grandchild's marker deadline
        assert not marker.exists(), "grandchild survived the process-tree kill"
    finally:
        sandbox.cleanup()


# --- fork() -------------------------------------------------------------------


def test_fork_seeds_a_fresh_tempdir_with_parent_files(tmp_path: Path) -> None:
    parent = LocalCleanEnvSandbox()
    try:
        parent.write_file("a.txt", "alpha\n")
        sub = parent.workdir / "sub"
        sub.mkdir()
        (sub / "b.txt").write_text("beta\n", encoding="utf-8")
        child = parent.fork()
        try:
            assert child.workdir != parent.workdir
            assert (child.workdir / "a.txt").read_text(encoding="utf-8") == "alpha\n"
            assert (child.workdir / "sub" / "b.txt").read_text(encoding="utf-8") == "beta\n"
            # The fork is independent: writes to one do not appear in the other.
            child.write_file("c.txt", "gamma\n")
            assert not (parent.workdir / "c.txt").exists()
        finally:
            child.cleanup()
    finally:
        parent.cleanup()


# --- Lazy E2B/Modal adapters + the [sandbox] guard ----------------------------


def test_e2b_backend_without_extra_fails_fast_exit_6(tmp_path: Path) -> None:
    """Requesting backend='e2b' without the extra raises exit 6 BEFORE network."""
    import crucible.sandbox as sandbox_mod

    real_find_spec = sandbox_mod.find_spec

    def fake_find_spec(name: str, package: str | None = None) -> Any:
        if name in ("e2b", "modal"):
            return None
        return real_find_spec(name, package)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(sandbox_mod, "find_spec", fake_find_spec)
    try:
        with pytest.raises(MissingPrerequisiteError) as excinfo:
            make_sandbox("e2b")
        assert excinfo.value.code == "CRUCIBLE_SANDBOX_NOT_INSTALLED"
        assert excinfo.value.exit_code == 6
        from crucible.errors import SANDBOX_EXTRA_INSTALL_COMMAND

        assert SANDBOX_EXTRA_INSTALL_COMMAND in excinfo.value.remediation
        with pytest.raises(MissingPrerequisiteError) as excinfo2:
            make_sandbox("modal")
        assert excinfo2.value.code == "CRUCIBLE_SANDBOX_NOT_INSTALLED"
    finally:
        monkeypatch.undo()


def test_unknown_backend_rejected(tmp_path: Path) -> None:
    with pytest.raises(CrucibleError) as excinfo:
        make_sandbox("carrier-pigeon")
    assert excinfo.value.code == "CRUCIBLE_TRIAL_INVALID"


def test_local_backend_needs_no_extra(tmp_path: Path) -> None:
    sandbox = make_sandbox("local")
    assert isinstance(sandbox, LocalCleanEnvSandbox)
    sandbox.cleanup()


class _FakeRemoteClient:
    """Fake provider client: the ONLY way tests exercise remote adapters."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.forked = 0

    def run_command(self, command: str, timeout: float) -> dict[str, Any]:
        self.commands.append([command])
        return {"exit_code": 0, "stdout": "remote-out", "stderr": ""}

    def fork(self) -> _FakeRemoteClient:
        self.forked += 1
        return _FakeRemoteClient()


def test_e2b_adapter_runs_only_through_injected_fake(tmp_path: Path) -> None:
    """The e2b adapter's network behavior is exercised ONLY via the fake seam."""
    fake = _FakeRemoteClient()
    sandbox = E2BSandbox(client=fake)
    result = sandbox.run(["python", "-I", "script.py"], timeout_seconds=5)
    assert result.returncode == 0
    assert result.stdout == "remote-out"
    assert len(fake.commands) == 1
    forked = sandbox.fork()
    assert isinstance(forked, E2BSandbox)
    assert fake.forked == 1


def test_modal_adapter_runs_only_through_injected_fake(tmp_path: Path) -> None:
    fake = _FakeRemoteClient()
    sandbox = ModalSandbox(client=fake)
    result = sandbox.run(["python", "script.py"], timeout_seconds=5)
    assert result.returncode == 0
    assert len(fake.commands) == 1


def test_remote_adapters_never_import_sdk_when_client_injected(tmp_path: Path) -> None:
    """With an injected client the lazy SDK import never happens."""
    import crucible.sandbox as sandbox_mod

    real_find_spec = sandbox_mod.find_spec

    def boom_find_spec(name: str, package: str | None = None) -> Any:
        if name in ("e2b", "modal"):
            raise AssertionError("SDK lookup attempted despite injected client")
        return real_find_spec(name, package)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(sandbox_mod, "find_spec", boom_find_spec)
    try:
        E2BSandbox(client=_FakeRemoteClient())
        ModalSandbox(client=_FakeRemoteClient())
    finally:
        monkeypatch.undo()


# --- Offline booby trap --------------------------------------------------------


@pytest.fixture()
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raise on any real socket activity (mirrors test_crucible_offline.py)."""

    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("REAL NETWORK I/O ATTEMPTED during an offline test")

    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def test_booby_trap_negative_control(no_network: None) -> None:
    with pytest.raises(AssertionError, match="REAL NETWORK I/O"):
        socket.create_connection(("127.0.0.1", 9), timeout=1)


def test_local_sandbox_and_remote_fakes_are_offline(tmp_path: Path, no_network: None) -> None:
    """Local runs + fake-client remote adapters perform zero network I/O."""
    script = _write(tmp_path / "ok.py", "print('local-ok')\n")
    sandbox = LocalCleanEnvSandbox()
    try:
        result = sandbox.run(_python(script), timeout_seconds=30)
        assert result.returncode == 0
    finally:
        sandbox.cleanup()
    fake = _FakeRemoteClient()
    remote = E2BSandbox(client=fake)
    assert remote.run(["python", "x.py"], timeout_seconds=5).returncode == 0
    # The guard path (no extra) also fires before any network.
    import crucible.sandbox as sandbox_mod

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(sandbox_mod, "find_spec", lambda name, package=None: None)
    try:
        with pytest.raises(MissingPrerequisiteError):
            make_sandbox("e2b")
    finally:
        monkeypatch.undo()


def test_subprocess_hygiene_grep_proof() -> None:
    """sandbox.py spawns subprocesses with argument lists only, never shell=True."""
    import inspect

    import crucible.sandbox as sandbox_mod

    source = inspect.getsource(sandbox_mod)
    assert "shell=True" not in source
    assert "stdin=subprocess.DEVNULL" in source
    assert "start_new_session" in source
    assert "docker.sock" not in source


# --- Seam extension (M4 trial seeding): write_file / python_argv --------------


def test_protocol_seam_exposes_write_file_and_python_argv(tmp_path: Path) -> None:
    """SandboxBackend carriers provide write_file + python_argv for seeding."""
    from crucible.sandbox import SandboxBackend

    sandbox = LocalCleanEnvSandbox()
    try:
        assert isinstance(sandbox, SandboxBackend)
        assert callable(sandbox.write_file)
        assert callable(sandbox.python_argv)
        argv = sandbox.python_argv("script.py", "a", "b")
        assert argv[0] == sys.executable
        assert argv[1] == "-I"
        assert argv[2:] == ["script.py", "a", "b"]
    finally:
        sandbox.cleanup()


class _FakeRemoteClientWithFiles(_FakeRemoteClient):
    def __init__(self) -> None:
        super().__init__()
        self.files: dict[str, str] = {}

    def write_file(self, relative: str, content: str) -> None:
        self.files[relative] = content


def test_remote_adapter_write_file_delegates_to_client_seam(tmp_path: Path) -> None:
    fake = _FakeRemoteClientWithFiles()
    sandbox = E2BSandbox(client=fake)
    sandbox.write_file("items.json", "[]\n")
    assert fake.files == {"items.json": "[]\n"}
    argv = sandbox.python_argv("script.py", "item-0.json")
    assert argv[1] == "-I"
    assert argv[2:] == ["script.py", "item-0.json"]


def test_remote_adapter_write_file_without_client_support_fails_clean(tmp_path: Path) -> None:
    sandbox = E2BSandbox(client=_FakeRemoteClient())  # no write_file on the fake
    with pytest.raises(CrucibleError) as excinfo:
        sandbox.write_file("x.txt", "y")
    assert excinfo.value.code == "CRUCIBLE_NOT_IMPLEMENTED"
