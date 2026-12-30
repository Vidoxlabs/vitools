"""Scaffolder tests: new / new-skill / new-bundle / bump + CLI exit codes.

The core acceptance criterion is asserted directly: after every scaffolder
runs, ``run_validation(root, strict=True)`` is clean AND the drift check is
clean (scaffolders re-run the generator), with no hand edits.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from vitools_core.cli import main
from vitools_core.errors import CommandError
from vitools_core.generator import check_drift
from vitools_core.manifest import load_bundle_manifest, load_tool_manifest
from vitools_core.scaffold import bump, new_bundle, new_skill, new_tool
from vitools_core.validator import run_validation

from vt_helpers import make_base, make_skill, write_file

DESCRIPTION = "Demonstrates the scaffolded workflow for the ViTools test suite."
SKILL_DESCRIPTION = "Provides the extra skill workflow for the ViTools test suite."
LICENSE_TEXT = "MIT License\n\nCopyright (c) 2026 ViTools Tests\n"


def make_scaffold_repo(root: Path) -> Path:
    """A fixture repo ready for scaffolders: catalog, schemas, and LICENSE."""
    make_base(root)
    write_file(root / "LICENSE", LICENSE_TEXT)
    return root


def _assert_strict_and_drift_clean(root: Path) -> None:
    """The M3 acceptance criterion: strict validation and drift both clean."""
    report = run_validation(root, strict=True)
    assert report.ok, [finding.format() for finding in report.findings]
    drift = check_drift(root)
    assert drift.ok, f"drifted={drift.drifted} unexpected={drift.unexpected}"


# ---------------------------------------------------------------------------
# PNG decoding helpers (the encoder uses filter 0, so scanlines are raw RGBA)
# ---------------------------------------------------------------------------


def _decode_png(data: bytes) -> tuple[int, int, bytes]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    width = height = 0
    idat = b""
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        if tag == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
            assert (bit_depth, color_type) == (8, 6)
        elif tag == b"IDAT":
            idat += payload
        pos += 12 + length
    return width, height, zlib.decompress(idat)


def _pixel(raw: bytes, width: int, x: int, y: int) -> tuple[int, int, int, int]:
    stride = 1 + width * 4
    offset = y * stride + 1 + x * 4
    r, g, b, a = raw[offset : offset + 4]
    return (r, g, b, a)


# ---------------------------------------------------------------------------
# vitools new
# ---------------------------------------------------------------------------


def test_new_tool_no_flags_scaffolds_package_and_skill(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    created = new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    package = tmp_path / "packages" / "demo-tool"
    assert (package / "pyproject.toml").is_file()
    assert (package / "vitool.toml").is_file()
    assert (package / "LICENSE").is_file()
    assert (package / "src" / "demo_tool" / "__init__.py").is_file()
    assert (package / "tests" / "test_demo_tool.py").is_file()
    assert (package / "assets" / "logo.png").is_file()
    assert (package / "assets" / "logo-antigravity.png").is_file()
    assert (tmp_path / "skills" / "demo-tool" / "SKILL.md").is_file()
    assert not (package / "src" / "demo_tool" / "cli.py").exists()
    assert not (package / "src" / "demo_tool" / "mcp_server.py").exists()
    assert len(created) == 8

    manifest = load_tool_manifest(package / "vitool.toml")
    assert manifest.tool.version == "0.1.0"
    assert manifest.runtime.git_ref == "demo-tool-v0.1.0"
    assert manifest.runtime.launch_strategy == "uvx-git"
    assert manifest.entrypoints.cli is None
    assert manifest.entrypoints.mcp is None
    assert manifest.permissions.env_optional == []
    assert len(manifest.adapters.targets) == 8
    assert [(ref.name, ref.role) for ref in manifest.skills] == [("demo-tool", "tool-usage")]
    pyproject = (package / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "vitools-demo-tool"' in pyproject
    assert "mcp>=" not in pyproject
    assert "[project.scripts]" not in pyproject
    _assert_strict_and_drift_clean(tmp_path)


def test_new_tool_with_flags_scaffolds_entrypoints(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION, with_mcp=True, with_cli=True)
    package = tmp_path / "packages" / "demo-tool"
    assert (package / "src" / "demo_tool" / "cli.py").is_file()
    assert (package / "src" / "demo_tool" / "mcp_server.py").is_file()

    manifest = load_tool_manifest(package / "vitool.toml")
    assert manifest.entrypoints.cli is not None
    assert manifest.entrypoints.cli.binary == "demo-tool"
    assert manifest.entrypoints.mcp is not None
    assert manifest.entrypoints.mcp.binary == "demo-tool-mcp"
    assert manifest.entrypoints.mcp.tools == ["demo_tool_doctor"]
    pyproject = (package / "pyproject.toml").read_text(encoding="utf-8")
    assert '"mcp>=2.2.0,<3.0.0"' in pyproject
    assert "[project.scripts]" in pyproject
    mcp_source = (package / "src" / "demo_tool" / "mcp_server.py").read_text(encoding="utf-8")
    assert "from mcp.server import MCPServer" in mcp_source
    assert "from mcp.server.mcpserver.exceptions import ToolError" in mcp_source
    assert "ToolAnnotations" in mcp_source
    assert "version=__version__" in mcp_source
    _assert_strict_and_drift_clean(tmp_path)


def test_new_tool_logos_are_valid_512_pngs_with_padding(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    assets = tmp_path / "packages" / "demo-tool" / "assets"

    width, height, raw = _decode_png((assets / "logo.png").read_bytes())
    assert (width, height) == (512, 512)
    assert _pixel(raw, width, 0, 0)[3] == 255  # opaque corner
    assert _pixel(raw, width, 256, 256) == (255, 255, 255, 255)  # white tile center

    width, height, raw = _decode_png((assets / "logo-antigravity.png").read_bytes())
    assert (width, height) == (512, 512)
    assert _pixel(raw, width, 0, 0)[3] == 0  # transparent padding corner
    assert _pixel(raw, width, 50, 256)[3] == 0  # still inside the ~10% pad
    assert _pixel(raw, width, 51, 256)[3] == 255  # first inner pixel is opaque
    assert _pixel(raw, width, 256, 256)[3] == 255  # center is opaque


def test_new_tool_refuses_existing_path(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    with pytest.raises(CommandError) as excinfo:
        new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    assert excinfo.value.code == 1
    assert "already exists" in str(excinfo.value)
    assert "demo-tool" in str(excinfo.value)


def test_new_tool_rejects_bad_slug(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        new_tool(tmp_path, "Bad_Slug", "Demo Tool", DESCRIPTION)
    assert excinfo.value.code == 2


def test_new_tool_rejects_antigravity_display_names(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    for bad_name in ("Claude Helper", "Gemini Tool", "Demo Plugin", "Demo MCP"):
        with pytest.raises(CommandError) as excinfo:
            new_tool(tmp_path, "demo-tool", bad_name, DESCRIPTION)
        assert excinfo.value.code == 2, bad_name


def test_new_tool_rejects_second_person_description(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        new_tool(tmp_path, "demo-tool", "Demo Tool", "Use this tool when you need help.")
    assert excinfo.value.code == 2
    assert "second-person" in str(excinfo.value)


def test_new_tool_rejects_short_description(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        new_tool(tmp_path, "demo-tool", "Demo Tool", "short")
    assert excinfo.value.code == 2


def test_new_tool_scaffolded_python_compiles(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION, with_mcp=True, with_cli=True)
    package = tmp_path / "packages" / "demo-tool"
    for source in sorted(package.rglob("*.py")):
        compile(source.read_text(encoding="utf-8"), str(source), "exec")


# ---------------------------------------------------------------------------
# vitools new-skill
# ---------------------------------------------------------------------------


def test_new_skill_into_tool_appends_tool_usage_claim(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    new_skill(tmp_path, "extra-skill", "demo-tool", SKILL_DESCRIPTION)
    assert (tmp_path / "skills" / "extra-skill" / "SKILL.md").is_file()
    manifest = load_tool_manifest(tmp_path / "packages" / "demo-tool" / "vitool.toml")
    roles = {ref.name: ref.role for ref in manifest.skills}
    assert roles["extra-skill"] == "tool-usage"
    assert roles["demo-tool"] == "tool-usage"
    _assert_strict_and_drift_clean(tmp_path)


def test_new_skill_into_bundle_appends_meta_authoring_claim(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    new_skill(tmp_path, "extra-skill", "demo-bundle", SKILL_DESCRIPTION)
    manifest = load_bundle_manifest(tmp_path / "bundles" / "demo-bundle" / "bundle.toml")
    assert [(ref.name, ref.role) for ref in manifest.skills] == [("extra-skill", "meta-authoring")]
    _assert_strict_and_drift_clean(tmp_path)


def test_new_skill_unknown_owner_is_usage_error(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        new_skill(tmp_path, "extra-skill", "nope", SKILL_DESCRIPTION)
    assert excinfo.value.code == 2


def test_new_skill_refuses_existing_skill(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    make_skill(tmp_path, "extra-skill")
    with pytest.raises(CommandError) as excinfo:
        new_skill(tmp_path, "extra-skill", "demo-tool", SKILL_DESCRIPTION)
    assert excinfo.value.code == 1
    assert "already exists" in str(excinfo.value)


def test_new_skill_refuses_already_claimed_name(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    new_skill(tmp_path, "extra-skill", "demo-tool", SKILL_DESCRIPTION)
    make_skill(tmp_path, "other-skill")
    # Claim the same folder name from a second owner must fail on ownership.
    with pytest.raises(CommandError) as excinfo:
        new_skill(tmp_path, "extra-skill", "demo-tool", SKILL_DESCRIPTION)
    assert excinfo.value.code == 1


def test_new_skill_rejects_second_person_description(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    with pytest.raises(CommandError) as excinfo:
        new_skill(tmp_path, "extra-skill", "demo-tool", "Run this when your tests fail.")
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Round-2 M5 newcomer findings: the scaffolded SKILL.md body must reference
# the OWNER's manifest and the OWNER's slug in its commands (with the skill's
# own slug they fail with "unknown slug" / point at a nonexistent file).
# ---------------------------------------------------------------------------


def test_new_skill_into_bundle_body_references_owner_manifest_and_commands(
    tmp_path: Path,
) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    new_skill(tmp_path, "extra-skill", "demo-bundle", SKILL_DESCRIPTION)
    body = (tmp_path / "skills" / "extra-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "bundles/demo-bundle/bundle.toml" in body
    assert "smoke demo-bundle" in body
    assert "bump demo-bundle" in body
    # The skill's own slug must not appear in the manifest path or commands.
    assert "bundles/extra-skill" not in body
    assert "packages/extra-skill" not in body
    assert "smoke extra-skill" not in body
    assert "bump extra-skill" not in body
    _assert_strict_and_drift_clean(tmp_path)


def test_new_skill_into_tool_body_references_tool_manifest_and_commands(
    tmp_path: Path,
) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    new_skill(tmp_path, "extra-skill", "demo-tool", SKILL_DESCRIPTION)
    body = (tmp_path / "skills" / "extra-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "packages/demo-tool/vitool.toml" in body
    assert "smoke demo-tool" in body
    assert "bump demo-tool" in body
    assert "smoke extra-skill" not in body
    assert "bump extra-skill" not in body
    _assert_strict_and_drift_clean(tmp_path)


def test_new_tool_companion_skill_body_references_only_the_tool_manifest(
    tmp_path: Path,
) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    body = (tmp_path / "skills" / "demo-tool" / "SKILL.md").read_text(encoding="utf-8")
    assert "packages/demo-tool/vitool.toml" in body
    # The old template also listed a bundles/<slug>/bundle.toml alternative
    # that never exists for a tool's companion skill.
    assert "bundles/demo-tool" not in body
    assert "smoke demo-tool" in body
    _assert_strict_and_drift_clean(tmp_path)


def test_new_skill_returns_created_and_updated_paths_separately(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    created, updated = new_skill(tmp_path, "extra-skill", "demo-bundle", SKILL_DESCRIPTION)
    assert created == [tmp_path / "skills" / "extra-skill" / "SKILL.md"]
    assert updated == [tmp_path / "bundles" / "demo-bundle" / "bundle.toml"]


def test_new_skill_cli_reports_created_skill_and_updated_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    capsys.readouterr()
    argv = [
        "new-skill",
        "extra-skill",
        "--into",
        "demo-bundle",
        "--description",
        SKILL_DESCRIPTION,
        "--root",
        str(tmp_path),
    ]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert f"created {tmp_path / 'skills' / 'extra-skill' / 'SKILL.md'}" in out
    assert f"updated {tmp_path / 'bundles' / 'demo-bundle' / 'bundle.toml'}" in out
    assert f"created {tmp_path / 'bundles' / 'demo-bundle' / 'bundle.toml'}" not in out


# ---------------------------------------------------------------------------
# vitools new-bundle
# ---------------------------------------------------------------------------


def test_new_bundle_scaffolds_empty_valid_bundle(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    created = new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    manifest_path = tmp_path / "bundles" / "demo-bundle" / "bundle.toml"
    assert created == [manifest_path]
    manifest = load_bundle_manifest(manifest_path)
    assert manifest.bundle.version == "0.1.0"
    assert manifest.skills == []
    assert len(manifest.adapters.targets) == 8
    _assert_strict_and_drift_clean(tmp_path)


def test_new_bundle_refuses_existing_path(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    with pytest.raises(CommandError) as excinfo:
        new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    assert excinfo.value.code == 1


def test_new_bundle_rejects_slug_collision_with_tool(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    with pytest.raises(CommandError) as excinfo:
        new_bundle(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    assert excinfo.value.code == 1


# ---------------------------------------------------------------------------
# vitools bump
# ---------------------------------------------------------------------------


def test_bump_tool_updates_every_version_field(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION, with_cli=True)
    changed = bump(tmp_path, "demo-tool", "0.2.0")
    package = tmp_path / "packages" / "demo-tool"
    assert package / "vitool.toml" in changed
    assert package / "pyproject.toml" in changed
    assert package / "src" / "demo_tool" / "__init__.py" in changed

    manifest = load_tool_manifest(package / "vitool.toml")
    assert manifest.tool.version == "0.2.0"
    assert manifest.runtime.git_ref == "demo-tool-v0.2.0"
    pyproject = (package / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.2.0"' in pyproject
    init = (package / "src" / "demo_tool" / "__init__.py").read_text(encoding="utf-8")
    assert '__version__ = "0.2.0"' in init
    _assert_strict_and_drift_clean(tmp_path)


def test_bump_bundle_updates_manifest_version(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_bundle(tmp_path, "demo-bundle", "Demo Bundle", DESCRIPTION)
    bump(tmp_path, "demo-bundle", "1.0.0")
    manifest = load_bundle_manifest(tmp_path / "bundles" / "demo-bundle" / "bundle.toml")
    assert manifest.bundle.version == "1.0.0"
    _assert_strict_and_drift_clean(tmp_path)


def test_bump_unknown_slug_is_usage_error(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        bump(tmp_path, "nope", "0.2.0")
    assert excinfo.value.code == 2


def test_bump_rejects_malformed_version(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    for bad in ("1.0", "abc", "1.0.0.0", "v1.0.0"):
        with pytest.raises(CommandError) as excinfo:
            bump(tmp_path, "demo-tool", bad)
        assert excinfo.value.code == 2, bad


def test_bump_rejects_not_greater_version(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    for not_greater in ("0.1.0", "0.0.9"):
        with pytest.raises(CommandError) as excinfo:
            bump(tmp_path, "demo-tool", not_greater)
        assert excinfo.value.code == 1, not_greater


def test_bump_semver_prerelease_ordering(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    bump(tmp_path, "demo-tool", "0.2.0-alpha")
    # A prerelease of the same triple is NOT greater than itself...
    with pytest.raises(CommandError) as excinfo:
        bump(tmp_path, "demo-tool", "0.2.0-alpha")
    assert excinfo.value.code == 1
    # ...but the plain release sorts after its prerelease.
    bump(tmp_path, "demo-tool", "0.2.0")
    manifest = load_tool_manifest(tmp_path / "packages" / "demo-tool" / "vitool.toml")
    assert manifest.tool.version == "0.2.0"


# ---------------------------------------------------------------------------
# CLI exit codes for the M3 commands
# ---------------------------------------------------------------------------


def test_cli_new_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_scaffold_repo(tmp_path)
    argv = [
        "new",
        "demo-tool",
        "--display-name",
        "Demo Tool",
        "--description",
        DESCRIPTION,
        "--root",
        str(tmp_path),
    ]
    assert main(argv) == 0
    assert "created" in capsys.readouterr().out
    assert main(argv) == 1  # existing path
    bad_slug_argv = [
        "new",
        "Bad_Slug",
        "--display-name",
        "X",
        "--description",
        DESCRIPTION,
        "--root",
        str(tmp_path),
    ]
    assert main(bad_slug_argv) == 2


def test_cli_new_skill_and_bundle_exit_codes(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    assert (
        main(
            [
                "new-bundle",
                "demo-bundle",
                "--display-name",
                "Demo Bundle",
                "--description",
                DESCRIPTION,
                "--root",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "new-skill",
                "extra-skill",
                "--into",
                "demo-bundle",
                "--description",
                SKILL_DESCRIPTION,
                "--root",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "new-skill",
                "extra-skill",
                "--into",
                "nope",
                "--description",
                SKILL_DESCRIPTION,
                "--root",
                str(tmp_path),
            ]
        )
        == 2
    )


def test_cli_bump_exit_codes(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    new_tool(tmp_path, "demo-tool", "Demo Tool", DESCRIPTION)
    assert main(["bump", "demo-tool", "0.2.0", "--root", str(tmp_path)]) == 0
    assert main(["bump", "demo-tool", "0.2.0", "--root", str(tmp_path)]) == 1
    assert main(["bump", "demo-tool", "bad", "--root", str(tmp_path)]) == 2
    assert main(["bump", "nope", "0.2.0", "--root", str(tmp_path)]) == 2


def test_cli_smoke_usage_errors(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    assert main(["smoke", "--root", str(tmp_path)]) == 2  # no target
    assert main(["smoke", "demo-tool", "--all", "--root", str(tmp_path)]) == 2  # both
    assert main(["smoke", "nope", "--root", str(tmp_path)]) == 2  # unknown slug


def test_cli_smoke_all_on_empty_repo_passes(tmp_path: Path) -> None:
    make_scaffold_repo(tmp_path)
    assert main(["smoke", "--all", "--root", str(tmp_path)]) == 0
