"""Tests for `vitools clients` (round-2 M3) — ALL OFFLINE via a fake runner.

The real client subprocesses are exercised by the command itself (and the CI
`clients` job); the suite never downloads a client. Canned outputs below are
modeled on the real pinned clients' observed output (2026-12-27).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from vitools_core.cli import main
from vitools_core.clients import (
    RESULT_FAIL,
    RESULT_NOT_AVAILABLE,
    RESULT_NOT_VERIFIED,
    RESULT_PASS,
    ClientCheck,
    ClientSpec,
    ClientsReport,
    RunOutcome,
    format_clients_table,
    isolated_env,
    load_client_specs,
    run_client_checks,
    strip_ansi,
)
from vitools_core.errors import CommandError

from vt_helpers import make_base, make_bundle, make_skill, make_tool, write_file

CLIENTS_TOML = """schema_version = "1.0"

[clients.claude-code]
package = "@anthropic-ai/claude-code"
version = "2.1.358"
registry = "npm"
binary = "claude"

[clients.codex]
package = "@openai/codex"
version = "0.180.0"
registry = "npm"
binary = "codex"

[clients.opencode]
package = "opencode-ai"
version = "1.19.6"
registry = "npm"
binary = "opencode"

[clients.mistral-vibe]
package = "mistral-vibe"
version = "3.2.9"
registry = "pypi"
binary = "vibe"
"""

Matcher = Callable[[Sequence[str], Path], bool]


class FakeRunner:
    """Records every call; returns the first matching canned outcome."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path, dict[str, str], float]] = []
        self.responses: list[tuple[Matcher, RunOutcome]] = []
        self.cwd_opencode_jsonc: dict[str, bytes] = {}
        """opencode.jsonc bytes captured AT CALL TIME (the temp tree is cleaned up)."""

    def respond(self, matcher: Matcher, outcome: RunOutcome) -> None:
        self.responses.append((matcher, outcome))

    def respond_argv(
        self, *tokens: str, outcome: RunOutcome, cwd_contains: str | None = None
    ) -> None:
        def matcher(argv: Sequence[str], cwd: Path) -> bool:
            if not all(token in argv for token in tokens):
                return False
            return cwd_contains is None or cwd_contains in str(cwd)

        self.responses.append((matcher, outcome))

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: float,
    ) -> RunOutcome:
        self.calls.append((list(argv), cwd, dict(env), timeout))
        candidate = cwd / "opencode.jsonc"
        if candidate.is_file():
            self.cwd_opencode_jsonc[str(cwd)] = candidate.read_bytes()
        # Last registered response wins, so tests can override a shared fake.
        for matcher, outcome in reversed(self.responses):
            if matcher(argv, cwd):
                return outcome
        return RunOutcome(0, "", "")


def _argv_with(*tokens: str) -> Matcher:
    return lambda argv, cwd: all(token in argv for token in tokens)


def make_client_repo(root: Path) -> Path:
    """A fixture repo with catalog, one MCP tool, one bundle, and clients.toml."""
    make_base(root)
    make_skill(root, "demo-skill")
    make_tool(root, "demo-tool", skills=[("demo-skill", "skills/demo-skill", "tool-usage")])
    make_skill(root, "bundle-skill")
    make_bundle(
        root, "demo-bundle", skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")]
    )
    write_file(root / "clients.toml", CLIENTS_TOML)
    write_file(
        root / "adapters/configs/opencode.jsonc",
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "mcp": {
                    "servers": {
                        "demo-tool": {
                            "type": "local",
                            "command": [
                                "uvx",
                                "--from",
                                "git+https://example.com/repo.git@demo-tool-v0.1.0#subdirectory=packages/demo-tool",
                                "demo-tool-mcp",
                            ],
                            "codemode": False,
                        }
                    }
                },
            }
        )
        + "\n",
    )
    write_file(
        root / "adapters/configs/mistral-vibe.config.toml",
        "[[mcp_servers]]\n"
        'name = "demo-tool"\n'
        'transport = "stdio"\n'
        'command = "uvx"\n'
        'args = ["--from", "git+https://example.com/repo.git@demo-tool-v0.1.0'
        '#subdirectory=packages/demo-tool", "demo-tool-mcp"]\n'
        "startup_timeout_sec = 60\n"
        "tool_timeout_sec = 300\n",
    )
    return root


# ---------------------------------------------------------------------------
# clients.toml loading
# ---------------------------------------------------------------------------


def test_load_client_specs_reads_all_four(tmp_path: Path) -> None:
    write_file(tmp_path / "clients.toml", CLIENTS_TOML)
    specs = load_client_specs(tmp_path)
    assert sorted(specs) == ["claude-code", "codex", "mistral-vibe", "opencode"]
    assert specs["claude-code"].base_argv() == [
        "npx",
        "-y",
        "@anthropic-ai/claude-code@2.1.358",
    ]
    assert specs["mistral-vibe"].base_argv() == [
        "uvx",
        "--from",
        "mistral-vibe==3.2.9",
        "vibe",
    ]


def test_load_client_specs_missing_file_exits_1(tmp_path: Path) -> None:
    with pytest.raises(CommandError) as excinfo:
        load_client_specs(tmp_path)
    assert excinfo.value.code == 1
    assert "clients.toml" in str(excinfo.value)


def test_load_client_specs_bad_registry_exits_1(tmp_path: Path) -> None:
    write_file(
        tmp_path / "clients.toml",
        '[clients.x]\npackage = "p"\nversion = "1.0.0"\nregistry = "gem"\nbinary = "x"\n',
    )
    with pytest.raises(CommandError) as excinfo:
        load_client_specs(tmp_path)
    assert excinfo.value.code == 1


def test_load_client_specs_missing_key_exits_1(tmp_path: Path) -> None:
    write_file(
        tmp_path / "clients.toml",
        '[clients.x]\npackage = "p"\nversion = "1.0.0"\nregistry = "npm"\n',
    )
    with pytest.raises(CommandError) as excinfo:
        load_client_specs(tmp_path)
    assert excinfo.value.code == 1
    assert "binary" in str(excinfo.value)


def test_committed_clients_toml_pins_the_four_reference_clients() -> None:
    """The repo-root clients.toml is the single source of truth (guard test)."""
    repo_root = Path(__file__).resolve().parents[3]
    specs = load_client_specs(repo_root)
    assert sorted(specs) == ["claude-code", "codex", "mistral-vibe", "opencode"]
    assert specs["claude-code"].version == "2.1.358"
    assert specs["codex"].version == "0.180.0"
    assert specs["opencode"].version == "1.19.6"
    assert specs["mistral-vibe"].version == "3.2.9"
    assert specs["mistral-vibe"].registry == "pypi"


# ---------------------------------------------------------------------------
# Isolation environment
# ---------------------------------------------------------------------------


def test_isolated_env_redirects_every_config_var(tmp_path: Path) -> None:
    client_dir = tmp_path / "client"
    cache_dir = tmp_path / "caches"
    env = isolated_env(
        {"PATH": "/usr/bin", "HOME": "/real/home", "ANTHROPIC_API_KEY": "secret"},
        client_dir,
        cache_dir,
    )
    assert env["HOME"] == str(client_dir / "home")
    assert env["CLAUDE_CONFIG_DIR"] == str(client_dir / "claude-config")
    assert env["CODEX_HOME"] == str(client_dir / "codex-home")
    assert env["XDG_CONFIG_HOME"] == str(client_dir / "xdg-config")
    assert env["XDG_DATA_HOME"] == str(client_dir / "xdg-data")
    assert env["XDG_CACHE_HOME"] == str(client_dir / "xdg-cache")
    assert env["npm_config_cache"] == str(cache_dir / "npm-cache")
    assert env["UV_CACHE_DIR"] == str(cache_dir / "uv-cache")
    assert env["PATH"] == "/usr/bin"
    assert "ANTHROPIC_API_KEY" not in env
    assert (client_dir / "home").is_dir()


def test_isolated_env_strips_credential_like_variables(tmp_path: Path) -> None:
    base = {
        "PATH": "/usr/bin",
        "GH_TOKEN": "x",
        "SSH_AUTH_SOCK": "/tmp/agent",
        "AWS_SECRET_ACCESS_KEY": "x",
        "GIT_ASKPASS": "/usr/bin/true",
        "MISTRAL_API_KEY": "x",
        "NPM_CONFIG_CACHE": "/real/cache",
        "LANG": "en_US.UTF-8",
    }
    env = isolated_env(base, tmp_path / "c", tmp_path / "k")
    for name in (
        "GH_TOKEN",
        "SSH_AUTH_SOCK",
        "AWS_SECRET_ACCESS_KEY",
        "GIT_ASKPASS",
        "MISTRAL_API_KEY",
    ):
        assert name not in env, name
    assert env["LANG"] == "en_US.UTF-8"
    # Our own cache override wins over any inherited npm config.
    assert env["npm_config_cache"] == str(tmp_path / "k" / "npm-cache")


def test_isolated_env_redirects_windows_profile_vars_on_every_os(tmp_path: Path) -> None:
    """Regression test for Bugbot finding d9f7943e (Medium, PR #1).

    The finding: isolated_env redirected HOME and the XDG vars but NOT the
    Windows profile vars — Node, npm/npx, and many CLIs resolve the user home
    from USERPROFILE on Windows, so `vitools clients` could still read and
    write the real profile despite the isolation contract (owner limit 8).

    The test is platform-independent: it asserts on the CONSTRUCTED env dict
    (not the host OS), with a Windows-style real profile in the base env, so
    it fails before the fix on every OS and passes after it everywhere.
    """
    client_dir = tmp_path / "client"
    cache_dir = tmp_path / "caches"
    base = {
        "PATH": "C:\\Windows\\system32",
        "USERPROFILE": "C:\\Users\\real",
        "APPDATA": "C:\\Users\\real\\AppData\\Roaming",
        "LOCALAPPDATA": "C:\\Users\\real\\AppData\\Local",
        "HOMEDRIVE": "C:",
        "HOMEPATH": "\\Users\\real",
        "OneDrive": "C:\\Users\\real\\OneDrive",
        "OneDriveConsumer": "C:\\Users\\real\\OneDrive",
        "TEMP": "C:\\Users\\real\\AppData\\Local\\Temp",
        "TMP": "C:\\Users\\real\\AppData\\Local\\Temp",
        "PROGRAMDATA": "C:\\ProgramData",
    }
    env = isolated_env(base, client_dir, cache_dir)
    home = str(client_dir / "home")

    # The user profile itself: USERPROFILE must point at the temp home.
    assert env["USERPROFILE"] == home
    # Per-user config/cache dirs must live inside the temp tree.
    assert env["APPDATA"] == str(client_dir / "appdata-roaming")
    assert env["LOCALAPPDATA"] == str(client_dir / "appdata-local")
    # HOMEDRIVE+HOMEPATH must reconstruct the TEMP home (os.path.splitdrive
    # semantics: ("", path) on POSIX, ("C:", "\\...") on Windows) — asserted
    # as a concatenation so it holds on every host OS.
    assert env["HOMEDRIVE"] + env["HOMEPATH"] == home
    # The user-specific cloud-sync folder must not point at the real OneDrive.
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        assert env[name] == str(client_dir / "onedrive"), name
    # Windows defaults TEMP/TMP inside the real profile; temp writes stay in
    # the per-run tree too.
    for name in ("TEMP", "TMP", "TMPDIR"):
        assert env[name] == str(client_dir / "tmp"), name
    # Machine-wide dirs are deliberately NOT redirected (documented choice:
    # not the user's private profile, read-only for standard users).
    assert env["PROGRAMDATA"] == "C:\\ProgramData"
    # No redirected value may leak the real profile path.
    for name in (
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "HOMEPATH",
        "OneDrive",
        "OneDriveConsumer",
        "OneDriveCommercial",
        "TEMP",
        "TMP",
        "TMPDIR",
    ):
        assert "real" not in env[name], name
    # Every redirected path lives inside the per-run temp tree (HOMEPATH is
    # covered by the concatenation assertion above: on Windows it is
    # drive-relative, on POSIX it is the full temp path).
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "OneDrive", "TEMP", "TMP", "TMPDIR"):
        assert env[name].startswith(str(client_dir)), name
    # The redirected directories exist so clients can write immediately.
    for folder in ("home", "appdata-roaming", "appdata-local", "onedrive", "tmp"):
        assert (client_dir / folder).is_dir(), folder


def test_isolated_env_redirects_windows_vars_with_posix_style_base(tmp_path: Path) -> None:
    """Same invariants when the inherited env carries POSIX-style real paths."""
    client_dir = tmp_path / "client"
    env = isolated_env(
        {
            "PATH": "/usr/bin",
            "USERPROFILE": "/Users/real",
            "APPDATA": "/Users/real/Library/Application Support",
            "LOCALAPPDATA": "/Users/real/Library/Caches",
            "HOMEDRIVE": "",
            "HOMEPATH": "/Users/real",
            "TEMP": "/Users/real/tmp",
        },
        client_dir,
        tmp_path / "caches",
    )
    home = str(client_dir / "home")
    assert env["USERPROFILE"] == home
    assert env["HOMEDRIVE"] + env["HOMEPATH"] == home
    assert env["APPDATA"].startswith(str(client_dir))
    assert env["LOCALAPPDATA"].startswith(str(client_dir))
    assert env["TEMP"].startswith(str(client_dir))
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEPATH", "TEMP"):
        assert "real" not in env[name], name


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def test_strip_ansi_removes_color_sequences() -> None:
    assert strip_ansi("\x1b[0m\u25cf  \x1b[32m\u2713 demo-tool \x1b[90mconnected\x1b[0m") == (
        "\u25cf  \u2713 demo-tool connected"
    )


def test_probed_version_variants(tmp_path: Path) -> None:
    from vitools_core.clients import _probed_version

    ok, reason = _probed_version(RunOutcome(0, "2.1.358 (Claude Code)\n", ""), "2.1.358")
    assert (ok, reason) == ("2.1.358", None)
    ok, reason = _probed_version(RunOutcome(0, "codex-cli 0.180.0\n", ""), "0.180.0")
    assert (ok, reason) == ("0.180.0", None)
    _, reason = _probed_version(RunOutcome(0, "vibe 3.2.8\n", ""), "3.2.9")
    assert reason is not None and "3.2.8" in reason
    _, reason = _probed_version(RunOutcome(1, "", "auth required"), "3.2.9")
    assert reason is not None and "exited 1" in reason
    _, reason = _probed_version(RunOutcome(None, "", "", "cannot spawn 'npx'"), "3.2.9")
    assert reason is not None and "cannot spawn" in reason


# ---------------------------------------------------------------------------
# Claude Code check
# ---------------------------------------------------------------------------


def _claude_fakes(runner: FakeRunner) -> None:
    runner.respond_argv(
        "--version",
        "@anthropic-ai/claude-code@2.1.358",
        outcome=RunOutcome(0, "2.1.358 (Claude Code)\n", ""),
    )
    runner.respond_argv(
        "plugin",
        "list",
        "--json",
        "@anthropic-ai/claude-code@2.1.358",
        outcome=RunOutcome(
            0,
            json.dumps(
                [
                    {
                        "id": "demo-bundle@vitools",
                        "version": "0.1.0",
                        "enabled": True,
                    },
                    {
                        "id": "demo-tool@vitools",
                        "version": "0.1.0",
                        "enabled": True,
                        "mcpServers": {"demo-tool": {"command": "uvx", "args": []}},
                    },
                ]
            ),
            "",
        ),
    )
    runner.respond_argv(
        "details",
        "demo-tool@vitools",
        outcome=RunOutcome(0, "Component inventory\n  Skills (1)  demo-skill\n", ""),
    )
    runner.respond_argv(
        "details",
        "demo-bundle@vitools",
        outcome=RunOutcome(0, "Component inventory\n  Skills (1)  bundle-skill\n", ""),
    )


def test_claude_code_check_passes_with_realistic_client_output(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _claude_fakes(runner)
    report = run_client_checks(
        root, only="claude-code", runner=runner, base_env={"PATH": "/usr/bin"}
    )
    assert len(report.checks) == 1
    check = report.checks[0]
    assert check.result == RESULT_PASS, check.detail
    assert check.version == "2.1.358"
    # The marketplace add and both installs ran against the repo root.
    argv_flat = [" ".join(call[0]) for call in runner.calls]
    assert any("marketplace add" in line and str(root) in line for line in argv_flat)
    assert any("install demo-tool@vitools" in line for line in argv_flat)
    assert any("install demo-bundle@vitools" in line for line in argv_flat)
    # Every call ran with the isolated environment.
    for _, _, env, _ in runner.calls:
        assert "vitools-clients-" in env["HOME"]
        assert "ANTHROPIC_API_KEY" not in env


def test_claude_code_validate_failure_fails_the_row(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _claude_fakes(runner)
    runner.respond_argv(
        "validate", outcome=RunOutcome(1, "", "error: invalid manifest"), cwd_contains=None
    )
    report = run_client_checks(root, only="claude-code", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "validate" in report.checks[0].detail
    assert not report.ok


def test_claude_code_list_missing_plugin_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _claude_fakes(runner)
    runner.respond_argv(
        "plugin",
        "list",
        "--json",
        "@anthropic-ai/claude-code@2.1.358",
        outcome=RunOutcome(0, json.dumps([{"id": "other@vitools"}]), ""),
    )
    report = run_client_checks(root, only="claude-code", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "not installed" in report.checks[0].detail


def test_claude_code_unrunnable_client_is_not_available(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    runner.respond_argv(
        "--version",
        "@anthropic-ai/claude-code@2.1.358",
        outcome=RunOutcome(None, "", "", "cannot spawn 'npx': No such file"),
    )
    report = run_client_checks(root, only="claude-code", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_NOT_AVAILABLE
    assert report.ok  # not available is NOT a failure


# ---------------------------------------------------------------------------
# Codex check
# ---------------------------------------------------------------------------


def _codex_fakes(runner: FakeRunner) -> None:
    runner.respond_argv(
        "--version", "@openai/codex@0.180.0", outcome=RunOutcome(0, "codex-cli 0.180.0\n", "")
    )
    runner.respond_argv(
        "plugin",
        "list",
        "--json",
        "@openai/codex@0.180.0",
        outcome=RunOutcome(
            0,
            json.dumps(
                {
                    "installed": [
                        {
                            "pluginId": "demo-tool@vitools",
                            "version": "0.1.0",
                            "enabled": True,
                        },
                        {
                            "pluginId": "demo-bundle@vitools",
                            "version": "0.1.0",
                            "enabled": True,
                        },
                    ],
                    "available": [],
                }
            ),
            "",
        ),
        cwd_contains=None,
    )
    runner.respond_argv(
        "mcp",
        "list",
        "--json",
        "@openai/codex@0.180.0",
        outcome=RunOutcome(
            0,
            json.dumps(
                [
                    {
                        "name": "demo-tool",
                        "enabled": True,
                        "transport": {"type": "stdio", "command": "uvx", "args": []},
                    }
                ]
            ),
            "",
        ),
    )


def test_codex_check_passes(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _codex_fakes(runner)
    report = run_client_checks(root, only="codex", runner=runner, base_env={})
    check = report.checks[0]
    assert check.result == RESULT_PASS, check.detail
    assert check.version == "0.180.0"
    argv_flat = [" ".join(call[0]) for call in runner.calls]
    assert any("marketplace add" in line for line in argv_flat)
    assert any("add demo-tool@vitools" in line for line in argv_flat)


def test_codex_mcp_server_missing_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _codex_fakes(runner)
    runner.respond_argv(
        "mcp", "list", "--json", "@openai/codex@0.180.0", outcome=RunOutcome(0, "[]", "")
    )
    report = run_client_checks(root, only="codex", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "demo-tool" in report.checks[0].detail


# ---------------------------------------------------------------------------
# OpenCode check
# ---------------------------------------------------------------------------


def _opencode_fakes(runner: FakeRunner) -> None:
    runner.respond_argv("--version", "opencode-ai@1.19.6", outcome=RunOutcome(0, "1.19.6\n", ""))
    # Generated-config project: server registered (connection may fail pre-release).
    runner.respond_argv(
        "mcp",
        "list",
        outcome=RunOutcome(0, "\u25cf  \u2717 demo-tool failed\n", ""),
        cwd_contains="project-generated",
    )
    # Local-override project: server CONNECTED.
    runner.respond_argv(
        "mcp",
        "list",
        outcome=RunOutcome(
            0, "\x1b[0m\u25cf  \x1b[32m\u2713 demo-tool \x1b[90mconnected\x1b[0m\n", ""
        ),
        cwd_contains="project-local",
    )


def test_opencode_check_passes_and_connects_locally(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _opencode_fakes(runner)
    report = run_client_checks(root, only="opencode", runner=runner, base_env={})
    check = report.checks[0]
    assert check.result == RESULT_PASS, check.detail
    assert "accepted" in check.detail and "connected" in check.detail
    # The generated config was copied into a temp project as opencode.jsonc.
    generated_calls = [call for call in runner.calls if "project-generated" in str(call[1])]
    assert generated_calls, "no mcp list run in the generated-config project"
    generated_config = json.loads(
        runner.cwd_opencode_jsonc[str(generated_calls[0][1])].decode("utf-8")
    )
    assert "demo-tool" in generated_config["mcp"]["servers"]
    # The local project config carries the local override argv.
    local_calls = [call for call in runner.calls if "project-local" in str(call[1])]
    assert local_calls
    local_config = json.loads(runner.cwd_opencode_jsonc[str(local_calls[0][1])].decode("utf-8"))
    command = local_config["mcp"]["servers"]["demo-tool"]["command"]
    assert command[:3] == ["uv", "run", "--directory"]
    assert str(root) in command


def test_opencode_unaccepted_config_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _opencode_fakes(runner)
    runner.respond_argv(
        "mcp",
        "list",
        outcome=RunOutcome(0, "\u25b2  No MCP servers configured\n", ""),
        cwd_contains="project-generated",
    )
    report = run_client_checks(root, only="opencode", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "not accepted" in report.checks[0].detail


def test_opencode_connection_failure_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _opencode_fakes(runner)
    runner.respond_argv(
        "mcp",
        "list",
        outcome=RunOutcome(0, "\u25cf  \u2717 demo-tool failed\n", ""),
        cwd_contains="project-local",
    )
    report = run_client_checks(root, only="opencode", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "not connected" in report.checks[0].detail


# ---------------------------------------------------------------------------
# Mistral Vibe check
# ---------------------------------------------------------------------------


VIBE_SCHEMA = {
    "type": "object",
    "properties": {
        "mcp_servers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "transport": {"const": "stdio"},
                    "command": {},
                    "args": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "transport", "command"],
            },
        }
    },
}


def _vibe_fakes(runner: FakeRunner, schema: object = VIBE_SCHEMA) -> None:
    runner.respond_argv(
        "--version", "mistral-vibe==3.2.9", outcome=RunOutcome(0, "vibe 3.2.9\n", "")
    )
    runner.respond_argv("config", "schema", outcome=RunOutcome(0, json.dumps(schema), ""))


def test_vibe_check_reports_not_verified_with_schema_evidence(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _vibe_fakes(runner)
    report = run_client_checks(root, only="mistral-vibe", runner=runner, base_env={})
    check = report.checks[0]
    assert check.result == RESULT_NOT_VERIFIED, check.detail
    assert "VALID" in check.detail
    assert report.ok  # not verified is NOT a failure


def test_vibe_invalid_generated_config_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    # Break the generated config: drop the required "name" key.
    write_file(
        root / "adapters/configs/mistral-vibe.config.toml",
        '[[mcp_servers]]\ntransport = "stdio"\ncommand = "uvx"\n',
    )
    runner = FakeRunner()
    _vibe_fakes(runner)
    report = run_client_checks(root, only="mistral-vibe", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL
    assert "INVALID" in report.checks[0].detail
    assert not report.ok


def test_vibe_schema_command_failure_fails(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _vibe_fakes(runner)
    runner.respond_argv("config", "schema", outcome=RunOutcome(1, "", "boom"))
    report = run_client_checks(root, only="mistral-vibe", runner=runner, base_env={})
    assert report.checks[0].result == RESULT_FAIL


# ---------------------------------------------------------------------------
# Orchestration, table, CLI
# ---------------------------------------------------------------------------


def test_run_all_clients_prints_one_row_each(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _claude_fakes(runner)
    _codex_fakes(runner)
    _opencode_fakes(runner)
    _vibe_fakes(runner)
    report = run_client_checks(root, runner=runner, base_env={})
    assert [check.client for check in report.checks] == [
        "claude-code",
        "codex",
        "mistral-vibe",
        "opencode",
    ]
    assert report.ok
    table = format_clients_table(report)
    assert "CLIENT" in table and "RESULT" in table and "DETAIL" in table
    assert "OK: no available client failed" in table


def test_unknown_client_id_exits_2(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        run_client_checks(root, only="netscape", runner=FakeRunner(), base_env={})
    assert excinfo.value.code == 2


def test_client_without_check_implementation_is_not_available(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    write_file(
        root / "clients.toml",
        '[clients.curseforge]\npackage = "p"\nversion = "1.0.0"\nregistry = "npm"\nbinary = "p"\n',
    )
    report = run_client_checks(root, runner=FakeRunner(), base_env={})
    assert report.checks[0].result == RESULT_NOT_AVAILABLE
    assert "no check implemented" in report.checks[0].detail


def test_table_marks_failures(tmp_path: Path) -> None:
    report = ClientsReport(
        root=tmp_path,
        checks=(
            ClientCheck("codex", "0.180.0", RESULT_PASS, "ok"),
            ClientCheck("opencode", "1.19.6", RESULT_FAIL, "broken"),
        ),
    )
    table = format_clients_table(report)
    assert "FAILED: opencode" in table
    assert not report.ok


def test_cli_clients_unknown_client_exits_2(tmp_path: Path) -> None:
    root = make_client_repo(tmp_path)
    assert main(["clients", "--client", "bogus", "--root", str(root)]) == 2


def test_cli_clients_missing_clients_toml_exits_1(tmp_path: Path) -> None:
    make_base(tmp_path)
    assert main(["clients", "--root", str(tmp_path)]) == 1


def test_cli_clients_prints_table_and_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_client_repo(tmp_path)
    runner = FakeRunner()
    _codex_fakes(runner)

    real_run_client_checks = run_client_checks

    def fake_run(
        root_arg: Path | None, *, only: str | None = None, **kwargs: object
    ) -> ClientsReport:
        return real_run_client_checks(root_arg, only=only, runner=runner, base_env={})

    monkeypatch.setattr("vitools_core.cli.run_client_checks", fake_run)
    assert main(["clients", "--client", "codex", "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "codex" in out and "pass" in out
    assert "OK: no available client failed" in out


def test_client_spec_base_argv_rejects_unknown_registry() -> None:
    spec = ClientSpec(id="x", package="p", version="1.0.0", registry="gem", binary="x")
    with pytest.raises(CommandError) as excinfo:
        spec.base_argv()
    assert excinfo.value.code == 1
