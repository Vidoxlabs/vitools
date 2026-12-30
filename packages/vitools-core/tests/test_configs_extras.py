"""Tests for ``vitools configs --extra <tool>:<extra>`` (round-2 M2).

The extra is threaded through the adapter command construction: with no
``--extra`` the printed standalone configs are byte-identical to the committed
base-install configs; with ``--extra yt-md:asr`` every harness that has a
server entry for the tool prints the PEP 508 direct-reference install form
``<package>[<extra>] @ git+<repo>@<ref>#subdirectory=<dir>``. Unknown tools,
undeclared extras, and malformed specs exit 2 with a clear message.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path, PurePosixPath

import pytest
from vitools_core.cli import main
from vitools_core.errors import CommandError
from vitools_core.generator import standalone_configs

from vt_helpers import (
    EXTRAS_TOML,
    make_bundle,
    make_skill,
    make_tool,
    make_valid_repo,
    write_file,
)

#: The direct-reference source string the fixture tool must produce.
DEMO_EXTRA_SOURCE = (
    "vitools-demo-tool[asr] @ "
    "git+https://example.com/repo.git@demo-tool-v0.1.0#subdirectory=packages/demo-tool"
)
DEMO_BASE_SOURCE = (
    "git+https://example.com/repo.git@demo-tool-v0.1.0#subdirectory=packages/demo-tool"
)
#: Standalone config paths that carry a server entry for an MCP tool.
SERVER_ENTRY_PATHS: tuple[PurePosixPath, ...] = tuple(
    PurePosixPath(path)
    for path in (
        "adapters/configs/antigravity.mcp_config.json",
        "adapters/configs/claude-code.mcp.json",
        "adapters/configs/codex.config.toml",
        "adapters/configs/cursor.mcp.json",
        "adapters/configs/mistral-vibe.config.toml",
        "adapters/configs/opencode.jsonc",
    )
)
DEEPLINKS_PATH = PurePosixPath("adapters/configs/cursor-deeplinks.md")


def make_repo_with_extras(root: Path) -> Path:
    """A valid repo whose demo-tool declares the [runtime.extras.asr] table."""
    make_valid_repo(root)
    manifest_path = root / "packages" / "demo-tool" / "vitool.toml"
    write_file(manifest_path, manifest_path.read_text(encoding="utf-8") + EXTRAS_TOML)
    return root


def test_base_configs_unchanged_without_extras(tmp_path: Path) -> None:
    """No extras -> the base-install form, identical for None and {}."""
    root = make_repo_with_extras(tmp_path)
    base = standalone_configs(root)
    assert base == standalone_configs(root, None)
    assert base == standalone_configs(root, {})
    for path, data in base.items():
        text = data.decode("utf-8")
        assert "[asr] @" not in text
        if path == DEEPLINKS_PATH:
            # The deeplink carries the source base64-encoded; decode and check.
            match = re.search(r"config=([A-Za-z0-9_=-]+)", text)
            assert match is not None
            payload = json.loads(base64.urlsafe_b64decode(match.group(1)))
            assert payload["args"][1] == DEMO_BASE_SOURCE
            continue
        assert DEMO_BASE_SOURCE in text


def test_extra_form_in_every_harness_server_entry(tmp_path: Path) -> None:
    """With the extra, EVERY harness server entry uses the direct-reference form."""
    root = make_repo_with_extras(tmp_path)
    files = standalone_configs(root, {"demo-tool": "asr"})
    for path in SERVER_ENTRY_PATHS:
        text = files[path].decode("utf-8")
        assert DEMO_EXTRA_SOURCE in text, f"{path} lacks the direct-reference form"
    # The Cursor deeplink encodes the same form inside its base64 payload.
    deeplinks = files[DEEPLINKS_PATH].decode("utf-8")
    match = re.search(r"config=([A-Za-z0-9_=-]+)", deeplinks)
    assert match is not None
    payload = json.loads(base64.urlsafe_b64decode(match.group(1)))
    assert payload["args"][1] == DEMO_EXTRA_SOURCE


def test_extra_leaves_other_tools_unchanged(tmp_path: Path) -> None:
    """An extra for one tool must not alter another tool's server entries."""
    root = make_repo_with_extras(tmp_path)
    make_tool(root, "other-tool", version="0.2.0")
    base = standalone_configs(root)
    with_extra = standalone_configs(root, {"demo-tool": "asr"})
    assert set(base) == set(with_extra)
    for path in SERVER_ENTRY_PATHS:
        base_text = base[path].decode("utf-8")
        extra_text = with_extra[path].decode("utf-8")
        assert DEMO_EXTRA_SOURCE not in base_text
        # The other tool's lines are byte-identical; only demo-tool's changed.
        assert _lines_mentioning(base_text, "other-tool") == _lines_mentioning(
            extra_text, "other-tool"
        )
        assert _lines_mentioning(base_text, "other-tool")


def _lines_mentioning(text: str, slug: str) -> list[str]:
    """Extract the lines mentioning one server slug from a config text."""
    return [line for line in text.splitlines() if slug in line]


def test_unknown_tool_raises_exit_2(tmp_path: Path) -> None:
    root = make_repo_with_extras(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        standalone_configs(root, {"nope": "asr"})
    assert excinfo.value.code == 2
    assert "unknown tool 'nope'" in str(excinfo.value)


def test_undeclared_extra_raises_exit_2(tmp_path: Path) -> None:
    root = make_repo_with_extras(tmp_path)
    with pytest.raises(CommandError) as excinfo:
        standalone_configs(root, {"demo-tool": "nope"})
    assert excinfo.value.code == 2
    assert "does not declare an extra named 'nope'" in str(excinfo.value)
    assert "asr" in str(excinfo.value)  # names the declared extras


def test_bundle_slug_rejected(tmp_path: Path) -> None:
    """A bundle has no runtime and therefore no extras."""
    root = make_repo_with_extras(tmp_path)
    make_skill(root, "bundle-skill")
    make_bundle(
        root,
        "demo-bundle",
        skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")],
    )
    with pytest.raises(CommandError) as excinfo:
        standalone_configs(root, {"demo-bundle": "asr"})
    assert excinfo.value.code == 2
    assert "demo-bundle" in str(excinfo.value)


# --- CLI-level tests ---------------------------------------------------------


def test_cli_configs_extra_exit_0_and_form_everywhere(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    code = main(["configs", "--root", str(root), "--extra", "demo-tool:asr"])
    assert code == 0
    out = capsys.readouterr().out
    for path in SERVER_ENTRY_PATHS:
        assert f"# --- {path.as_posix()} ---" in out
    # One direct occurrence per server-entry file (the deeplink carries the
    # form base64-encoded, verified in test_extra_form_in_every_harness_server_entry).
    assert out.count(DEMO_EXTRA_SOURCE) == len(SERVER_ENTRY_PATHS)


def test_cli_configs_no_extra_is_base_form(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    assert main(["configs", "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "[asr] @" not in out
    assert DEMO_BASE_SOURCE in out


def test_cli_configs_unknown_tool_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    code = main(["configs", "--root", str(root), "--extra", "nope:asr"])
    assert code == 2
    assert "unknown tool 'nope'" in capsys.readouterr().err


def test_cli_configs_undeclared_extra_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    code = main(["configs", "--root", str(root), "--extra", "demo-tool:nope"])
    assert code == 2
    assert "does not declare an extra named 'nope'" in capsys.readouterr().err


def test_cli_configs_malformed_spec_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    for spec in ("demo-tool", ":asr", "demo-tool:", "a:b:c"):
        code = main(["configs", "--root", str(root), "--extra", spec])
        assert code == 2, spec
        assert "malformed --extra" in capsys.readouterr().err


def test_cli_configs_undeclared_repeated_extra_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Multi-extra support never bypasses per-name manifest validation."""
    root = make_repo_with_extras(tmp_path)
    code = main(
        ["configs", "--root", str(root), "--extra", "demo-tool:asr", "--extra", "demo-tool:x"]
    )
    assert code == 2
    assert "does not declare an extra named 'x'" in capsys.readouterr().err


def test_cli_configs_repeated_declared_extras_exit_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Repeated flags for one tool render one ordered PEP 508 extra list."""
    root = make_repo_with_extras(tmp_path)
    manifest_path = root / "packages" / "demo-tool" / "vitool.toml"
    write_file(
        manifest_path,
        manifest_path.read_text(encoding="utf-8")
        + """
[runtime.extras.vectors]
name = "Vector index"
purpose = "Local vector search."
approximate_installed_size_mb = 10
""",
    )
    code = main(
        [
            "configs",
            "--root",
            str(root),
            "--extra",
            "demo-tool:asr",
            "--extra",
            "demo-tool:vectors",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    expected = DEMO_EXTRA_SOURCE.replace("[asr]", "[asr,vectors]")
    assert out.count(expected) == len(SERVER_ENTRY_PATHS)
    files = standalone_configs(root, {"demo-tool": "asr,vectors"})
    deeplinks = files[DEEPLINKS_PATH].decode("utf-8")
    match = re.search(r"config=([A-Za-z0-9_=-]+)", deeplinks)
    assert match is not None
    payload = json.loads(base64.urlsafe_b64decode(match.group(1)))
    assert payload["args"][1] == expected


def test_cli_configs_local_plus_extra_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo_with_extras(tmp_path)
    code = main(["configs", "--root", str(root), "--local", "--extra", "demo-tool:asr"])
    assert code == 2
    assert "cannot be combined with --local" in capsys.readouterr().err


# --- The real repo: yt-md's [sheets] extra (round-3 M5) --------------------------------

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_real_yt_md_sheets_extra_configs() -> None:
    """Round-3 M5: ``vitools configs --extra yt-md:sheets`` works on the real repo.

    Every harness server entry carries the PEP 508 direct-reference form
    built from the real vitool.toml (package_name/git_repo/git_ref/
    package_dir), so a version bump that forgets the declaration fails here.
    """
    import tomllib

    manifest = tomllib.loads(
        (REPO_ROOT / "packages" / "yt-md" / "vitool.toml").read_text(encoding="utf-8")
    )
    runtime = manifest["runtime"]
    assert "sheets" in runtime.get("extras", {}), "vitool.toml must declare [runtime.extras.sheets]"
    expected = (
        f"{runtime['package_name']}[sheets] @ git+{runtime['git_repo']}@{runtime['git_ref']}"
        f"#subdirectory={runtime['package_dir']}"
    )
    files = standalone_configs(REPO_ROOT, {"yt-md": "sheets"})
    for path in SERVER_ENTRY_PATHS:
        assert expected in files[path].decode("utf-8"), f"{path} lacks the [sheets] form"
    # The base form (no extra) keeps working and does not carry [sheets].
    base = standalone_configs(REPO_ROOT)
    for path in SERVER_ENTRY_PATHS:
        assert "[sheets]" not in base[path].decode("utf-8")
