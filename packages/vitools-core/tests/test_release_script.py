"""Tests for scripts/release.py and scripts/verify_release_tag.py.

Both scripts are loaded from the repo root via importlib (they are not
installed packages). ``release.py`` does ``from verify_release_tag import
...``, so the loader registers each module in ``sys.modules`` BEFORE
exec_module: the sibling import resolves through ``sys.modules``, and
dataclasses resolve string annotations through ``sys.modules[cls.__module__]``.

The subprocess seam is faked (like tests/test_ci_verify.py): no real ``uv``,
``gh``, wheel build, or release ever runs, and no test creates a tag or a
release. Tag-verification tests use a programmatic fixture repo (conftest
helpers) in ``tmp_path``, never the real repository.
"""

from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from vitools_core.smoke import SmokeResult

from vt_helpers import make_base, make_bundle, make_skill, make_tool

REPO_ROOT = Path(__file__).parents[3]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str) -> ModuleType:
    """Import scripts/<name>.py by path, registered in sys.modules first."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def verify_module() -> ModuleType:
    """scripts/verify_release_tag.py loaded once for this test module."""
    return _load_script("verify_release_tag")


@pytest.fixture(scope="module")
def release_module(verify_module: ModuleType) -> ModuleType:
    """scripts/release.py loaded once (verify_release_tag already registered)."""
    return _load_script("release")


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Path:
    """A hermetic repo: catalog+schemas, one tool (demo-tool 0.1.0), one bundle."""
    root = tmp_path / "repo"
    make_base(root)
    make_skill(root, "demo-skill")
    make_tool(
        root, "demo-tool", "0.1.0", skills=[("demo-skill", "skills/demo-skill", "tool-usage")]
    )
    make_skill(root, "bundle-skill")
    make_bundle(
        root,
        "demo-bundle",
        "0.1.0",
        skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")],
    )
    return root


@pytest.fixture()
def two_tool_repo(tmp_path: Path) -> Path:
    """A hermetic repo with TWO tools (alpha-tool 0.1.0, beta-tool 0.2.0)."""
    root = tmp_path / "repo"
    make_base(root)
    make_skill(root, "alpha-skill")
    make_tool(
        root, "alpha-tool", "0.1.0", skills=[("alpha-skill", "skills/alpha-skill", "tool-usage")]
    )
    make_skill(root, "beta-skill")
    make_tool(
        root, "beta-tool", "0.2.0", skills=[("beta-skill", "skills/beta-skill", "tool-usage")]
    )
    return root


# ---------------------------------------------------------------------------
# Tag parsing and verification (scripts/verify_release_tag.py logic)
# ---------------------------------------------------------------------------


def test_parse_release_tag_valid(verify_module: ModuleType) -> None:
    parts = verify_module.parse_release_tag("demo-tool-v0.1.0")
    assert parts is not None
    assert parts.tool == "demo-tool"
    assert parts.version == "0.1.0"


@pytest.mark.parametrize(
    "tag",
    [
        "v0.1.0",  # no tool name
        "demo-tool-0.1.0",  # missing the -v separator
        "demo-tool-v0.1",  # two-component version
        "demo_tool-v0.1.0",  # underscore in the tool name
        "Demo-Tool-v0.1.0",  # uppercase tool name
        "demo-tool-V0.1.0",  # uppercase V separator
        "",  # empty
        "demo-tool-v0.1.0 ",  # trailing space
    ],
)
def test_parse_release_tag_malformed(verify_module: ModuleType, tag: str) -> None:
    assert verify_module.parse_release_tag(tag) is None


def test_verify_tag_valid(verify_module: ModuleType, fixture_repo: Path) -> None:
    result = verify_module.verify_tag(fixture_repo, "demo-tool-v0.1.0")
    assert result.ok
    assert result.error is None
    assert result.unit is not None
    assert result.unit.slug == "demo-tool"
    assert result.unit.version == "0.1.0"
    assert result.unit.kind == "tool"


def test_verify_tag_wrong_version_refused(verify_module: ModuleType, fixture_repo: Path) -> None:
    result = verify_module.verify_tag(fixture_repo, "demo-tool-v9.9.9")
    assert not result.ok
    assert result.unit is None
    assert result.error is not None and "version mismatch" in result.error
    assert "0.1.0" in result.error  # names the manifest's real version


def test_verify_tag_unknown_tool_refused(verify_module: ModuleType, fixture_repo: Path) -> None:
    result = verify_module.verify_tag(fixture_repo, "no-such-tool-v0.1.0")
    assert not result.ok
    assert result.error is not None and "unknown tool" in result.error


def test_verify_tag_bundle_slug_refused(verify_module: ModuleType, fixture_repo: Path) -> None:
    """A bundle slug is not a tool: bundles never get release tags."""
    result = verify_module.verify_tag(fixture_repo, "demo-bundle-v0.1.0")
    assert not result.ok
    assert result.error is not None and "bundle" in result.error


def test_verify_tag_malformed_refused(verify_module: ModuleType, fixture_repo: Path) -> None:
    result = verify_module.verify_tag(fixture_repo, "v0.1.0")
    assert not result.ok
    assert result.error is not None and "malformed" in result.error


def test_verify_release_tag_cli_usage_exit_2(verify_module: ModuleType) -> None:
    """The standalone CLI keeps its contract: bad usage exits 2."""
    assert verify_module.main(["verify_release_tag.py"]) == 2
    assert verify_module.main(["verify_release_tag.py", "a", "b"]) == 2


# ---------------------------------------------------------------------------
# Digest correctness (pure, real files)
# ---------------------------------------------------------------------------


def test_write_digests_recompute_and_compare(release_module: ModuleType, tmp_path: Path) -> None:
    """SHA256SUMS lines must match an independent recomputation, sha256sum format."""
    wheel = tmp_path / "demo-0.1.0-py3-none-any.whl"
    sbom = tmp_path / "demo.sbom.cdx.json"
    wheel.write_bytes(b"fake wheel bytes\x00\x01")
    sbom.write_bytes(b'{"bomFormat": "CycloneDX", "specVersion": "1.5"}')

    digests = release_module.write_digests([wheel, sbom], tmp_path)

    expected = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (wheel, sbom)}
    raw = digests.read_bytes()
    assert b"\r" not in raw, "digests file must use LF endings on every OS"
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == 2
    # sha256sum format: '<64 hex>  <name>' (two spaces), sorted by file name.
    assert lines == sorted(lines, key=lambda line: line.split("  ", 1)[1])
    for line in lines:
        hex_digest, name = line.split("  ", 1)
        assert len(hex_digest) == 64 and all(c in "0123456789abcdef" for c in hex_digest)
        assert expected[name] == hex_digest, f"digest mismatch for {name}"


# ---------------------------------------------------------------------------
# Dry-run orchestration with a faked subprocess seam
# ---------------------------------------------------------------------------


def _make_fake_run(
    calls: list[list[str]], *, wheel_name: str, fail_on: str | None = None
) -> Callable[..., subprocess.CompletedProcess[bytes]]:
    """A subprocess.run fake: simulates uv build / uv export, records every call.

    Every call asserts the repo subprocess hygiene rules (argument list,
    timeout set, stdin detached). ``fail_on`` names a command prefix whose
    exit code is forced non-zero to exercise failure paths.
    """

    def fake_run(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        argv = list(command)
        calls.append(argv)
        assert isinstance(command, list), "subprocess calls must use argument lists"
        assert kwargs.get("stdin") is subprocess.DEVNULL, "stdin must be detached"
        assert kwargs.get("timeout") is not None, "every call needs a timeout"
        assert kwargs.get("shell") in (None, False), "shell=True is forbidden"
        if fail_on is not None and argv[: len(fail_on.split())] == fail_on.split():
            return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"boom\n")
        if argv[:2] == ["uv", "build"]:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / wheel_name).write_bytes(b"fake wheel bytes")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "export"]:
            output = Path(argv[argv.index("--output-file") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b'{"bomFormat": "CycloneDX"}')
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        raise AssertionError(f"unexpected command: {argv}")

    return fake_run


def _make_fake_run_per_package(
    calls: list[list[str]],
) -> Callable[..., subprocess.CompletedProcess[bytes]]:
    """A subprocess.run fake that names each built wheel after its ``--package``.

    Lets a multi-tool dry-run produce a distinct wheel per tool so tests can
    tell the per-tool output directories apart.
    """

    def fake_run(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        argv = list(command)
        calls.append(argv)
        assert isinstance(command, list), "subprocess calls must use argument lists"
        assert kwargs.get("stdin") is subprocess.DEVNULL, "stdin must be detached"
        assert kwargs.get("timeout") is not None, "every call needs a timeout"
        assert kwargs.get("shell") in (None, False), "shell=True is forbidden"
        if argv[:2] == ["uv", "build"]:
            package = argv[argv.index("--package") + 1]
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{package}-py3-none-any.whl").write_bytes(b"wheel:" + package.encode())
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "export"]:
            output = Path(argv[argv.index("--output-file") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b'{"bomFormat": "CycloneDX"}')
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        raise AssertionError(f"unexpected command: {argv}")

    return fake_run


def test_dry_run_produces_all_artifacts(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dry-run: wheel + SBOM + digests produced, digests verify, NO gh call."""
    calls: list[list[str]] = []
    fake = _make_fake_run(calls, wheel_name="vitools-demo-tool-0.1.0-py3-none-any.whl")
    monkeypatch.setattr(subprocess, "run", fake)
    out_dir = tmp_path / "dist"
    github_output = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(github_output))

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--dry-run",
            "--out-dir",
            str(out_dir),
            "demo-tool-v0.1.0",
        ]
    )

    assert exit_code == 0
    wheel = out_dir / "vitools-demo-tool-0.1.0-py3-none-any.whl"
    sbom = out_dir / "demo-tool.sbom.cdx.json"
    digests = out_dir / "SHA256SUMS"
    assert wheel.is_file() and sbom.is_file() and digests.is_file()
    # Digests recomputed independently over the produced files.
    lines = digests.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    for line in lines:
        hex_digest, name = line.split("  ", 1)
        assert hashlib.sha256((out_dir / name).read_bytes()).hexdigest() == hex_digest
    # The build and export ran with the manifest's package name.
    assert [
        "uv",
        "build",
        "--wheel",
        "--package",
        "vitools-demo-tool",
        "--out-dir",
        str(out_dir),
    ] in calls
    export_call = next(c for c in calls if c[:2] == ["uv", "export"])
    assert "--format" in export_call and "cyclonedx1.5" in export_call
    assert "--frozen" in export_call
    # Dry-run NEVER creates a release: no gh invocation at all.
    assert not any(c[0] == "gh" for c in calls), f"dry-run must not call gh: {calls}"
    # GITHUB_OUTPUT received the step outputs.
    output_text = github_output.read_text(encoding="utf-8")
    assert "tool=demo-tool\n" in output_text
    assert "package=vitools-demo-tool\n" in output_text
    assert "version=0.1.0\n" in output_text


def test_dry_run_derives_synthetic_tag_from_manifest(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No tag argument in dry-run: the tag is derived from the first tool manifest."""
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _make_fake_run(calls, wheel_name="w.whl"))
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)

    exit_code = release_module.main(
        ["release.py", "--root", str(fixture_repo), "--dry-run", "--out-dir", str(tmp_path / "d")]
    )

    assert exit_code == 0
    assert "derived synthetic tag 'demo-tool-v0.1.0'" in capsys.readouterr().err


def test_resolve_targets_no_arg_dry_run_derives_all_tools(
    release_module: ModuleType, two_tool_repo: Path, tmp_path: Path
) -> None:
    """No-arg dry-run resolves ONE target per tool manifest (every tool, slug order)."""
    targets = release_module.resolve_targets(
        None, dry_run=True, root=two_tool_repo, env={}, out_dir=tmp_path / "dist"
    )
    assert [target.tag for target in targets] == ["alpha-tool-v0.1.0", "beta-tool-v0.2.0"]
    # Each tool writes into its OWN subdirectory so artifacts never collide.
    assert [target.out_dir for target in targets] == [
        tmp_path / "dist" / "alpha-tool",
        tmp_path / "dist" / "beta-tool",
    ]


def test_resolve_targets_explicit_tag_is_single_and_flat(
    release_module: ModuleType, two_tool_repo: Path, tmp_path: Path
) -> None:
    """An explicit tag resolves to a SINGLE target writing flat into out_dir."""
    targets = release_module.resolve_targets(
        "beta-tool-v0.2.0", dry_run=True, root=two_tool_repo, env={}, out_dir=tmp_path / "dist"
    )
    assert [target.tag for target in targets] == ["beta-tool-v0.2.0"]
    assert targets[0].out_dir == tmp_path / "dist"


def test_resolve_targets_no_tag_real_mode_is_usage_error(
    release_module: ModuleType, two_tool_repo: Path, tmp_path: Path
) -> None:
    """No tag and not a dry-run: UsageError (real mode always needs a tag)."""
    with pytest.raises(release_module.UsageError):
        release_module.resolve_targets(
            None, dry_run=False, root=two_tool_repo, env={}, out_dir=tmp_path / "dist"
        )


def test_dry_run_no_arg_processes_every_tool(
    release_module: ModuleType,
    two_tool_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No-arg dry-run runs the full pipeline for EVERY tool, not just tools[0]."""
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _make_fake_run_per_package(calls))
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    out_dir = tmp_path / "dist"

    exit_code = release_module.main(
        ["release.py", "--root", str(two_tool_repo), "--dry-run", "--out-dir", str(out_dir)]
    )

    assert exit_code == 0
    err = capsys.readouterr().err
    assert "alpha-tool-v0.1.0" in err, "first tool's synthetic tag is derived"
    assert "beta-tool-v0.2.0" in err, "second tool's tag is derived too (not just tools[0])"
    # Each tool produced wheel + SBOM + digests in its OWN subdirectory.
    for slug in ("alpha-tool", "beta-tool"):
        tool_dir = out_dir / slug
        assert len(list(tool_dir.glob("*.whl"))) == 1, f"{slug}: expected one wheel in {tool_dir}"
        assert (tool_dir / f"{slug}.sbom.cdx.json").is_file(), f"{slug}: SBOM present"
        assert (tool_dir / "SHA256SUMS").is_file(), f"{slug}: digests present"
    # Both packages were built, in slug order; dry-run never calls gh.
    built = [c[c.index("--package") + 1] for c in calls if c[:2] == ["uv", "build"]]
    assert built == ["vitools-alpha-tool", "vitools-beta-tool"]
    assert not any(c[0] == "gh" for c in calls), f"dry-run must not call gh: {calls}"


def test_dry_run_refuses_wrong_tag_before_building(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A wrong tag exits 1 with a clear message and builds NOTHING."""
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _make_fake_run(calls, wheel_name="w.whl"))

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--dry-run",
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v9.9.9",
        ]
    )

    assert exit_code == 1
    assert "version mismatch" in capsys.readouterr().err
    assert calls == [], "refusal must happen before any subprocess runs"


def test_real_mode_without_tag_is_usage_error(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    exit_code = release_module.main(
        ["release.py", "--root", str(fixture_repo), "--out-dir", str(tmp_path / "d")]
    )
    assert exit_code == 2


def test_tag_from_tag_event_environment(
    release_module: ModuleType, fixture_repo: Path, tmp_path: Path
) -> None:
    """GITHUB_REF_TYPE=tag + GITHUB_REF_NAME supplies the tag when argv has none."""
    env = {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "demo-tool-v0.1.0"}
    targets = release_module.resolve_targets(
        None, dry_run=False, root=fixture_repo, env=env, out_dir=tmp_path / "d"
    )
    assert [target.tag for target in targets] == ["demo-tool-v0.1.0"]
    assert targets[0].out_dir == tmp_path / "d"  # single explicit tag: flat out_dir


def test_argv_tag_wins_over_environment(
    release_module: ModuleType, fixture_repo: Path, tmp_path: Path
) -> None:
    env = {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "demo-tool-v9.9.9"}
    targets = release_module.resolve_targets(
        "demo-tool-v0.1.0", dry_run=False, root=fixture_repo, env=env, out_dir=tmp_path / "d"
    )
    assert [target.tag for target in targets] == ["demo-tool-v0.1.0"]


# ---------------------------------------------------------------------------
# Real mode: draft release only, token guard, never executed against real gh
# ---------------------------------------------------------------------------


def test_real_mode_creates_draft_release_with_token(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real mode (faked gh): the release command carries --draft and --verify-tag."""
    calls: list[list[str]] = []

    def fake_run(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        argv = list(command)
        calls.append(argv)
        if argv[:2] == ["uv", "build"]:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "w.whl").write_bytes(b"wheel")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "export"]:
            Path(argv[argv.index("--output-file") + 1]).write_bytes(b"{}")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[0] == "gh":
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("GH_TOKEN", "test-token-placeholder")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v0.1.0",
        ]
    )

    assert exit_code == 0
    gh_calls = [c for c in calls if c[0] == "gh"]
    assert len(gh_calls) == 1
    gh_command = gh_calls[0]
    assert gh_command[:3] == ["gh", "release", "create"]
    assert "demo-tool-v0.1.0" in gh_command
    assert "--draft" in gh_command, "real mode must only ever create DRAFT releases"
    assert "--verify-tag" in gh_command
    # The wheel, SBOM, and digests are attached.
    attached = [Path(a).name for a in gh_command[gh_command.index("--notes") + 2 :]]
    assert "w.whl" in attached
    assert any(name.endswith(".sbom.cdx.json") for name in attached)
    assert "SHA256SUMS" in attached


def test_real_mode_without_token_refuses_before_gh(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _make_fake_run(calls, wheel_name="w.whl"))
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v0.1.0",
        ]
    )

    assert exit_code == 1
    assert "GH_TOKEN" in capsys.readouterr().err
    assert not any(c[0] == "gh" for c in calls), "no token means no gh call"


def test_build_failure_exits_1_with_message(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        _make_fake_run(calls, wheel_name="w.whl", fail_on="uv build"),
    )
    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--dry-run",
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v0.1.0",
        ]
    )
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "command failed" in err and "boom" in err


# ---------------------------------------------------------------------------
# --verify-install orchestration (faked subprocess + faked handshake)
# ---------------------------------------------------------------------------


def test_verify_install_runs_version_and_handshake(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The install proof installs the wheel in a clean venv, runs --version, handshakes."""
    calls: list[list[str]] = []
    handshake_calls: list[dict[str, Any]] = []

    def fake_run(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        argv = list(command)
        calls.append(argv)
        assert kwargs.get("stdin") is subprocess.DEVNULL
        assert kwargs.get("timeout") is not None
        if argv[:2] == ["uv", "build"]:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "w.whl").write_bytes(b"wheel")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "export"]:
            Path(argv[argv.index("--output-file") + 1]).write_bytes(b"{}")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "venv"]:
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:3] == ["uv", "pip", "install"]:
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, stdout=b"demo-tool 0.1.0\n", stderr=b"")
        raise AssertionError(f"unexpected command: {argv}")

    def fake_handshake(command: Any, **kwargs: Any) -> SmokeResult:
        handshake_calls.append({"command": list(command), **kwargs})
        return SmokeResult(target="wheel-mcp", ok=True, detail="ok")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(release_module, "smoke_mcp_command", fake_handshake)

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--dry-run",
            "--verify-install",
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v0.1.0",
        ]
    )

    assert exit_code == 0
    # A clean venv was created and the BUILT wheel installed into it.
    venv_call = next(c for c in calls if c[:2] == ["uv", "venv"])
    venv_dir = Path(venv_call[2])
    install_call = next(c for c in calls if c[:3] == ["uv", "pip", "install"])
    assert install_call[-1].endswith("w.whl"), "the built wheel file is installed"
    assert str(venv_dir) in install_call[install_call.index("--python") + 1]
    # --version ran against the venv's CLI binary and exited 0.
    version_call = next(c for c in calls if c[-1] == "--version")
    assert str(venv_dir) in version_call[0]
    # ".exe" suffix on Windows; release.py builds Scripts/<name>.exe there
    assert Path(version_call[0]).stem == "demo-tool"
    # The MCP handshake ran against the venv's server binary with the
    # manifest's declared tools.
    assert len(handshake_calls) == 1
    handshake = handshake_calls[0]
    assert str(venv_dir) in handshake["command"][0]
    assert Path(handshake["command"][0]).stem == "demo-tool-mcp"  # ".exe" on Windows
    assert handshake["declared_tools"] == ["demo_run"]
    out = capsys.readouterr().out
    assert "demo-tool 0.1.0" in out
    assert "handshake ok" in out


def test_verify_install_handshake_failure_exits_1(
    release_module: ModuleType,
    fixture_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_run(command: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        argv = list(command)
        if argv[:2] == ["uv", "build"]:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "w.whl").write_bytes(b"wheel")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "export"]:
            Path(argv[argv.index("--output-file") + 1]).write_bytes(b"{}")
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[:2] == ["uv", "venv"] or argv[:3] == ["uv", "pip", "install"]:
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, stdout=b"demo-tool 0.1.0\n", stderr=b"")
        raise AssertionError(f"unexpected command: {argv}")

    def fake_handshake(command: Any, **kwargs: Any) -> SmokeResult:
        return SmokeResult(target="wheel-mcp", ok=False, detail="timeout waiting for id=1")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(release_module, "smoke_mcp_command", fake_handshake)

    exit_code = release_module.main(
        [
            "release.py",
            "--root",
            str(fixture_repo),
            "--dry-run",
            "--verify-install",
            "--out-dir",
            str(tmp_path / "d"),
            "demo-tool-v0.1.0",
        ]
    )

    assert exit_code == 1
    assert "handshake failed" in capsys.readouterr().err
