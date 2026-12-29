"""Tests for ``vitools site export``, ``site_index.schema.json``, and packaging isolation."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from vitools_core.cli import main
from vitools_core.site_export import (
    BANNED_CLICHE_RE,
    DEFAULT_MAX_FILE_BYTES,
    EM_DASH,
    EMAIL_RE,
    HOME_PATH_RE,
    SiteExportError,
    export_site,
    extract_error_taxonomy,
    extract_mcp_tools,
    load_site_index_schema,
    normalize_visibility,
    validate_site_index,
)
from vitools_core.validator import SECRET_PATTERNS

REPO_ROOT = Path(__file__).resolve().parents[3]

MINIMAL_WEBP = (
    b"RIFF\x1a\x00\x00\x00WEBPVP8L\r\x00\x00\x00"
    b"/\x00\x00\x00\x10\x07\x10\x11\x11\x88\x88\xfe\x07\x00"
)
VALID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40">'
    "<title>Demo flow</title><desc>Two steps.</desc>"
    '<rect width="100" height="40" fill="currentColor"/>'
    "</svg>\n"
)


def _write(path: Path, data: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_bytes(data.replace("\r\n", "\n").encode("utf-8"))
    else:
        path.write_bytes(data)
    return path


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "vitools-test",
        "GIT_AUTHOR_EMAIL": "noreply" + "@" + "example.invalid",
        "GIT_COMMITTER_NAME": "vitools-test",
        "GIT_COMMITTER_EMAIL": "noreply" + "@" + "example.invalid",
        "GIT_AUTHOR_DATE": "2026-12-27T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-27T00:00:00Z",
    }
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return res.stdout


def _make_manifest_entry(
    rel: str,
    raw: bytes,
    *,
    tool: str = "demo-tool",
    vtype: str = "cover",
    alt: str = "Demo visual description",
    how_made: str = "hand-written-svg",
) -> dict[str, object]:
    entry: dict[str, object] = {
        "path": rel,
        "tool": tool,
        "type": vtype,
        "alt": alt,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
        "width": 100,
        "height": 40,
        "date": "2026-12-27",
        "how_made": how_made,
    }
    if how_made == "generated":
        entry["prompt"] = "Minimal studio still-life object."
        entry["references"] = []
        entry["model"] = "not shown"
    return entry


def _make_site_repo(root: Path, *, include_tool_guide: bool = True) -> None:
    _write(
        root / "catalog.toml",
        'schema_version = "1.0"\n'
        "[marketplace]\n"
        'name = "vitools"\n'
        'display_name = "ViTools"\n'
        'description = "Demo ViTools marketplace."\n'
        'version = "0.1.0"\n'
        'repository = "https://github.com/Vidoxlabs/vitools"\n'
        'enabled_harnesses = ["claude-code", "codex", "opencode", "mistral-vibe"]\n'
        "[owner]\n"
        'name = "Vioxniv"\n'
        'url = "https://github.com/Vioxniv"\n',
    )
    _write(root / "README.md", "# Demo ViTools\n\nOverview.\n")
    _write(root / "uv.lock", "version = 1\n")
    _write(root / "docs" / "guide.md", "# Public doc\n")
    _write(root / "docs" / "STATUS.md", "# Internal status\n")
    _write(root / "docs" / "reports" / "REPORT-01.md", "# Internal report\n")
    _write(root / "site" / "REPORT-01.md", "# Internal site report\n")
    _write(root / ".github" / "workflows" / "ci.yml", "name: ci\n")

    _write(
        root / "packages" / "demo-tool" / "pyproject.toml",
        '[project]\nname = "vitools-demo-tool"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
    )
    _write(
        root / "packages" / "demo-tool" / "README.md",
        "# Demo Tool\n",
    )
    _write(
        root / "packages" / "demo-tool" / "vitool.toml",
        'schema_version = "1.0"\n'
        "[tool]\n"
        'name = "demo-tool"\n'
        'display_name = "Demo Tool"\n'
        'version = "0.1.0"\n'
        'short_description = "A tiny demo tool"\n'
        'description = "Demonstrates site export extraction cleanly."\n'
        'license = "MIT"\n'
        'category = "Developer Tools"\n'
        'keywords = ["demo"]\n'
        "[author]\n"
        'name = "Vioxniv"\n'
        "[runtime]\n"
        'language = "python"\n'
        'requires_python = ">=3.12"\n'
        'package_name = "vitools-demo-tool"\n'
        'package_dir = "packages/demo-tool"\n'
        'launch_strategy = "uvx-git"\n'
        'git_repo = "https://github.com/Vidoxlabs/vitools.git"\n'
        'git_ref = "demo-tool-v0.1.0"\n'
        "[entrypoints.mcp]\n"
        'server_name = "demo-tool"\n'
        'binary = "demo-tool-mcp"\n'
        'module = "demo_tool.mcp_server:main"\n'
        'transport = "stdio"\n'
        'tools = ["demo_echo"]\n'
        "[permissions]\n"
        "network_outbound = []\n"
        'filesystem_read = ["workspace"]\n'
        'filesystem_write = ["workspace"]\n'
        "executes_subprocesses = []\n"
        "untrusted_output = false\n"
        'capabilities = ["Read"]\n'
        "[[skills]]\n"
        'name = "demo-skill"\n'
        'path = "skills/demo-skill"\n'
        'role = "tool-usage"\n'
        "[adapters]\n"
        'targets = ["claude-code", "codex", "opencode", "mistral-vibe"]\n',
    )
    _write(
        root / "packages" / "demo-tool" / "src" / "demo_tool" / "mcp_server.py",
        "from typing import Annotated\n"
        "from pydantic import Field\n"
        '@server.tool(name="demo_echo", description="Echo input text.")\n'
        "def demo_echo(\n"
        '    text: Annotated[str, Field(min_length=1, description="Input text.")],\n'
        "    upper: bool = False,\n"
        ") -> str:\n"
        "    return text\n",
    )
    _write(
        root / "packages" / "demo-tool" / "src" / "demo_tool" / "errors.py",
        'PREFIX = "Fix: "\n'
        'ERROR_EXIT_CODES = {"DEMO_BAD": 2}\n'
        'DEFAULT_REMEDIATIONS = {"DEMO_BAD": PREFIX + "pass valid input."}\n',
    )
    _write(
        root / "packages" / "demo-tool" / "tests" / "test_demo.py",
        "def test_ok():\n    assert True\n",
    )
    _write(
        root / "packages" / "demo-tool" / "tests" / "fixtures" / "sample.txt",
        "fixture\n",
    )
    _write(
        root / "skills" / "demo-skill" / "SKILL.md",
        "---\n"
        "name: demo-skill\n"
        "description: Runs the demo tool safely for testing exports.\n"
        "---\n\n"
        "# Demo Skill\n",
    )

    _write(
        root / "site" / "export.toml",
        'schema_version = "1.0"\n'
        "[files]\n"
        "include = [\n"
        '  "README.md",\n'
        '  "catalog.toml",\n'
        '  "docs/**/*.md",\n'
        '  "skills/**/*",\n'
        '  "packages/*/README.md",\n'
        '  "packages/*/vitool.toml",\n'
        '  "packages/*/src/**/*",\n'
        "]\n"
        "exclude = [\n"
        '  "docs/reports/**",\n'
        '  "docs/STATUS.md",\n'
        '  "site/REPORT-*.md",\n'
        '  "**/tests/**",\n'
        '  "**/fixtures/**",\n'
        '  ".github/**",\n'
        '  "uv.lock",\n'
        "]\n"
        f"max_file_bytes = {DEFAULT_MAX_FILE_BYTES}\n",
    )

    svg_bytes = VALID_SVG.encode("utf-8")
    _write(root / "site" / "visuals" / "vitools" / "cover.webp", MINIMAL_WEBP)
    _write(root / "site" / "visuals" / "demo-tool" / "flow.svg", svg_bytes)
    _write(
        root / "site" / "visuals" / "manifest.json",
        json.dumps(
            {
                "schema_version": "1.0",
                "visuals": [
                    _make_manifest_entry(
                        "vitools/cover.webp",
                        MINIMAL_WEBP,
                        tool="vitools",
                        vtype="cover",
                        alt="Minimal dark studio block",
                        how_made="generated",
                    ),
                    _make_manifest_entry(
                        "demo-tool/flow.svg",
                        svg_bytes,
                        tool="demo-tool",
                        vtype="diagram",
                        alt="Two-step demo flow diagram",
                        how_made="hand-written-svg",
                    ),
                ],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )

    _write(
        root / "site" / "guides" / "vitools.md",
        "---\n"
        "title: ViTools Overview\n"
        "summary: One authored core compiled across coding tools.\n"
        "status: pre-release\n"
        "reading_time: 2 min\n"
        "visuals:\n"
        "  - vitools/cover.webp\n"
        "---\n\n"
        "# ViTools\n\n"
        "![Cover](../visuals/vitools/cover.webp)\n",
    )
    if include_tool_guide:
        _write(
            root / "site" / "guides" / "demo-tool.md",
            "---\n"
            "title: Demo Tool\n"
            "summary: Demonstrates exporting a tool guide cleanly.\n"
            "status: pre-release\n"
            "reading_time: 1 min\n"
            "visuals:\n"
            "  - demo-tool/flow.svg\n"
            "---\n\n"
            "# Demo Tool\n\n"
            "![Flow](../visuals/demo-tool/flow.svg)\n",
        )

    _git(root, "init")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init fixture")


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def test_site_index_schema_is_valid() -> None:
    schema = load_site_index_schema()
    Draft202012Validator.check_schema(schema)


def test_export_determinism_and_checksums(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    _make_site_repo(repo)

    assert main(["site", "export", "--root", str(repo), "--out", str(out1)]) == 0
    assert main(["site", "export", "--root", str(repo), "--out", str(out2)]) == 0

    snap1 = _snapshot(out1)
    snap2 = _snapshot(out2)
    assert snap1 == snap2

    checksums = json.loads(snap1["checksums.json"].decode("utf-8"))
    assert set(checksums) == set(snap1) - {"checksums.json"}
    for rel, digest in checksums.items():
        assert hashlib.sha256(snap1[rel]).hexdigest() == digest

    index = json.loads(snap1["index.json"].decode("utf-8"))
    assert validate_site_index(index) == []
    assert index["visibility"] == "private"
    assert index["draft"] is False
    assert index["tools"][0]["installable_publicly"] is False
    assert index["tools"][0]["mcp_tools"][0]["name"] == "demo_echo"
    assert index["tools"][0]["mcp_tools"][0]["parameters"][0]["constraints"] == {"min_length": 1}
    assert index["tools"][0]["errors"] == [
        {"code": "DEMO_BAD", "exit_code": 2, "remediation": "Fix: pass valid input."}
    ]
    assert not any(k.startswith("files/") for k in snap1)


def test_mutated_index_fails_schema_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    export_site(repo, out)
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    index["visibility"] = "invalid"
    assert validate_site_index(index) != []


def test_dirty_tree_refused_unless_allow_dirty(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    _write(repo / "README.md", "# Changed\n")

    with pytest.raises(SiteExportError, match="dirty"):
        export_site(repo, out)
    assert not out.exists()

    result = export_site(repo, out, allow_dirty=True)
    assert result.draft is True
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert index["draft"] is True


def test_unknown_visibility_falls_back_to_private(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    assert normalize_visibility("something-else") == "private"
    assert normalize_visibility(None) == "private"
    assert normalize_visibility("public") == "public"

    res = export_site(repo, out, visibility="unrecognized")
    assert res.visibility == "private"
    assert res.exported_source_files == 0
    assert not any(k.startswith("files/") for k in _snapshot(out))


def test_public_mode_allowlist_and_hard_excludes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)

    res = export_site(repo, out, visibility="public")
    assert res.visibility == "public"
    snap = _snapshot(out)
    exported_files = sorted(k[len("files/") :] for k in snap if k.startswith("files/"))
    assert "README.md" in exported_files
    assert "catalog.toml" in exported_files
    assert "docs/guide.md" in exported_files
    assert "packages/demo-tool/src/demo_tool/mcp_server.py" in exported_files
    assert "skills/demo-skill/SKILL.md" in exported_files
    for forbidden in (
        "docs/STATUS.md",
        "docs/reports/REPORT-01.md",
        "site/REPORT-01.md",
        "uv.lock",
        ".github/workflows/ci.yml",
        "packages/demo-tool/tests/test_demo.py",
        "packages/demo-tool/tests/fixtures/sample.txt",
    ):
        assert forbidden not in exported_files


def test_planted_secret_email_and_home_paths_fail(tmp_path: Path) -> None:
    fake_secret = "ghp_" + "A" * 24
    fake_email = "person" + "@" + "example.com"
    fake_posix_home = "/Users/" + "alice/notes"
    fake_win_home = "C:\\Users\\" + "alice\\notes"

    for label, payload, needle in (
        ("secret", fake_secret, "secret"),
        ("email", fake_email, "email"),
        ("posix-home", fake_posix_home, "home-path"),
        ("win-home", fake_win_home, "home-path"),
    ):
        repo = tmp_path / f"repo-{label}"
        out = tmp_path / f"out-{label}"
        _make_site_repo(repo)
        guide = repo / "site" / "guides" / "demo-tool.md"
        _write(guide, guide.read_text(encoding="utf-8") + f"\nLeaked: {payload}\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", f"plant {label}")
        with pytest.raises(SiteExportError, match=needle):
            export_site(repo, out)
        assert not out.exists()


def test_guide_em_dash_and_cliche_fail_export(tmp_path: Path) -> None:
    cases = (
        ("em-dash", "demo-tool", "Wait \u2014 hold on.\n", "em-dash"),
        ("cliche", "demo-tool", "A seamless and robust experience.\n", "cliche"),
        ("overview-em-dash", "vitools", "Wait \u2014 hold on.\n", "em-dash"),
    )
    for label, guide_name, payload, needle in cases:
        repo = tmp_path / f"repo-{label}"
        out = tmp_path / f"out-{label}"
        _make_site_repo(repo)
        guide = repo / "site" / "guides" / f"{guide_name}.md"
        _write(guide, guide.read_text(encoding="utf-8") + "\n" + payload)
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", f"plant {label}")
        with pytest.raises(SiteExportError, match=needle):
            export_site(repo, out)
        assert not out.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need elevation on Windows")
def test_real_symlink_fails_export(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    os.symlink(repo / "README.md", repo / "linked.md")
    with pytest.raises(SiteExportError, match="symbolic link"):
        export_site(repo, out, allow_dirty=True)


def test_symlink_check_cross_platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    orig = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        if self.name == "guide.md":
            return True
        return orig(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    with pytest.raises(SiteExportError, match="symbolic link"):
        export_site(repo, out)


def test_oversized_public_file_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    _write(repo / "docs" / "huge.md", "a" * (DEFAULT_MAX_FILE_BYTES + 1))
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add huge doc")

    with pytest.raises(SiteExportError, match="max 200000 bytes"):
        export_site(repo, out, visibility="public")


def test_excluded_oversized_file_skipped_in_public_mode(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    _write(repo / "docs" / "decisions.md", "a" * (DEFAULT_MAX_FILE_BYTES + 1))
    cfg = repo / "site" / "export.toml"
    base_cfg = cfg.read_text(encoding="utf-8")
    assert '  "docs/STATUS.md",\n' in base_cfg
    _write(
        cfg,
        base_cfg.replace(
            '  "docs/STATUS.md",\n',
            '  "docs/STATUS.md",\n  "docs/decisions.md",\n',
        ),
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add oversized excluded doc")

    export_site(repo, out, visibility="public")
    exported = sorted(k[len("files/") :] for k in _snapshot(out) if k.startswith("files/"))
    assert "docs/decisions.md" not in exported
    assert "docs/guide.md" in exported


def test_visual_manifest_and_svg_checks(tmp_path: Path) -> None:
    # Missing from manifest
    repo1 = tmp_path / "repo1"
    _make_site_repo(repo1)
    _write(repo1 / "site" / "visuals" / "vitools" / "extra.webp", MINIMAL_WEBP)
    _git(repo1, "add", ".")
    _git(repo1, "commit", "-m", "unregistered visual")
    with pytest.raises(SiteExportError, match=r"missing from site/visuals/manifest\.json"):
        export_site(repo1, tmp_path / "out1")

    # Empty alt text
    repo2 = tmp_path / "repo2"
    _make_site_repo(repo2)
    mpath = repo2 / "site" / "visuals" / "manifest.json"
    mdata = json.loads(mpath.read_text(encoding="utf-8"))
    mdata["visuals"][0]["alt"] = "   "
    _write(mpath, json.dumps(mdata, indent=2) + "\n")
    _git(repo2, "add", ".")
    _git(repo2, "commit", "-m", "blank alt")
    with pytest.raises(SiteExportError, match="alt text"):
        export_site(repo2, tmp_path / "out2")

    # SVG missing title / with script / with external href
    for idx, (bad_svg, msg) in enumerate(
        (
            ('<svg xmlns="http://www.w3.org/2000/svg"><desc>d</desc></svg>\n', "<title>"),
            (
                '<svg xmlns="http://www.w3.org/2000/svg"><title>t</title><desc>d</desc>'
                "<script>alert(1)</script></svg>\n",
                "<script>",
            ),
            (
                '<svg xmlns="http://www.w3.org/2000/svg"><title>t</title><desc>d</desc>'
                '<image href="https://example.com/a.png"/></svg>\n',
                "external reference",
            ),
        )
    ):
        r = tmp_path / f"repo-svg-{idx}"
        _make_site_repo(r)
        raw = bad_svg.encode("utf-8")
        _write(r / "site" / "visuals" / "demo-tool" / "flow.svg", raw)
        mp = r / "site" / "visuals" / "manifest.json"
        md = json.loads(mp.read_text(encoding="utf-8"))
        for item in md["visuals"]:
            if item["path"] == "demo-tool/flow.svg":
                item["sha256"] = hashlib.sha256(raw).hexdigest()
                item["size_bytes"] = len(raw)
        _write(mp, json.dumps(md, indent=2) + "\n")
        _git(r, "add", ".")
        _git(r, "commit", "-m", f"bad svg {idx}")
        with pytest.raises(SiteExportError, match=msg):
            export_site(r, tmp_path / f"out-svg-{idx}")


def test_missing_guide_and_opt_out_rules(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _make_site_repo(repo, include_tool_guide=False)
    with pytest.raises(SiteExportError, match=r"site/guides/demo-tool\.md"):
        export_site(repo, tmp_path / "out-missing")

    # Opt-out without reason fails
    cfg = repo / "site" / "export.toml"
    base_cfg = cfg.read_text(encoding="utf-8")
    _write(cfg, base_cfg + '\n[tools.demo-tool]\nsite = false\nreason = "  "\n')
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "opt-out without reason")
    with pytest.raises(SiteExportError, match="without a non-empty reason"):
        export_site(repo, tmp_path / "out-noreason")

    # Opt-out with reason succeeds
    _write(cfg, base_cfg + '\n[tools.demo-tool]\nsite = false\nreason = "Internal prototype."\n')
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "opt-out with reason")
    res = export_site(repo, tmp_path / "out-optout")
    assert res.exported_guides == 1
    index = json.loads((tmp_path / "out-optout" / "index.json").read_text(encoding="utf-8"))
    assert index["tools"][0]["site_excluded"] is True
    assert index["tools"][0]["site_excluded_reason"] == "Internal prototype."
    assert index["tools"][0]["guide"] is None


def test_real_export_config_excludes_internal_engineering_logs() -> None:
    with (REPO_ROOT / "site" / "export.toml").open("rb") as handle:
        data = tomllib.load(handle)
    exclude = data["files"]["exclude"]
    assert "docs/STATUS.md" in exclude
    assert "docs/decisions.md" in exclude


def test_real_guides_meet_public_copy_bar() -> None:
    guides = sorted((REPO_ROOT / "site" / "guides").glob("*.md"))
    assert guides, "expected at least one site guide"
    for guide in guides:
        rel = guide.relative_to(REPO_ROOT).as_posix()
        text = guide.read_text(encoding="utf-8")
        assert EM_DASH not in text, f"{rel} contains an em-dash (U+2014)"
        cliche = BANNED_CLICHE_RE.search(text)
        assert cliche is None, f"{rel} contains banned cliche {cliche.group(0)!r}"
        assert EMAIL_RE.search(text) is None, f"{rel} contains an email address"
        assert HOME_PATH_RE.search(text) is None, f"{rel} contains a home-folder path"
        for pattern_name, pattern in SECRET_PATTERNS:
            assert pattern.search(text) is None, f"{rel} matches secret pattern {pattern_name}"


def test_real_yt_md_ast_extraction() -> None:
    yt_src = REPO_ROOT / "packages" / "yt-md" / "src"
    tools = extract_mcp_tools(yt_src, [])
    assert [t["name"] for t in tools] == ["yt_transcribe", "yt_metadata", "yt_doctor"]
    transcribe_params = [p["name"] for p in tools[0]["parameters"]]
    assert "url_or_id" in transcribe_params
    assert "max_tier" in transcribe_params

    errors = extract_error_taxonomy(yt_src)
    codes = {row["code"]: row["exit_code"] for row in errors}
    assert codes["YT_INVALID_URL"] == 2
    assert codes["YT_ASR_NOT_INSTALLED"] == 6
    assert codes["YT_ASR_FAILED"] == 7
    # 9 RFC/round-2 codes + round-3 M2's YT_BATCH_MANIFEST_INVALID (exit 2,
    # batch manifest/state usage errors) + round-3 M5's three sheets codes
    # (YT_SHEETS_CONFIG_INVALID exit 2, YT_SHEETS_NOT_INSTALLED exit 6,
    # YT_SHEETS_SYNC_FAILED exit 7) + round-4 M1's YT_TRANSCRIPT_QUALITY_FAILED
    # (exit 7) = 14.
    assert codes["YT_BATCH_MANIFEST_INVALID"] == 2
    assert codes["YT_SHEETS_CONFIG_INVALID"] == 2
    assert codes["YT_SHEETS_NOT_INSTALLED"] == 6
    assert codes["YT_SHEETS_SYNC_FAILED"] == 7
    assert codes["YT_TRANSCRIPT_QUALITY_FAILED"] == 7
    assert len(errors) == 14


def test_built_wheel_and_plugins_exclude_site_files(tmp_path: Path) -> None:
    plugins_dir = REPO_ROOT / "plugins"
    if plugins_dir.is_dir():
        for path in plugins_dir.rglob("*"):
            rel = path.relative_to(REPO_ROOT).as_posix()
            assert "/site/" not in f"/{rel}"
            assert not rel.endswith((".webp", ".svg"))

    wheel_out = tmp_path / "wheel"
    wheel_out.mkdir()
    res = subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(wheel_out),
            "packages/yt-md",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0:
        pytest.skip(f"uv build unavailable in this environment: {res.stderr.strip()}")
    wheels = list(wheel_out.glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as zf:
        names = zf.namelist()
    assert not any(
        name.startswith("site/") or "/site/" in name or name.endswith((".webp", ".svg"))
        for name in names
    )


def test_public_export_excludes_gitignored_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out_clean = tmp_path / "out-clean"
    out_draft = tmp_path / "out-draft"
    _make_site_repo(repo)
    _write(repo / ".gitignore", "docs/local-notes.md\nskills/demo-skill/scratch.md\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "add gitignore")

    fake_secret = "ghp_" + "B" * 24
    _write(repo / "docs" / "local-notes.md", f"Private token: {fake_secret}\n")
    _write(repo / "skills" / "demo-skill" / "scratch.md", "local scratch notes\n")

    # Clean commit export must ignore gitignored files (even with secrets inside)
    res_clean = export_site(repo, out_clean, visibility="public")
    assert res_clean.draft is False
    clean_files = sorted(k[len("files/") :] for k in _snapshot(out_clean) if k.startswith("files/"))
    assert "docs/guide.md" in clean_files
    assert "docs/local-notes.md" not in clean_files
    assert "skills/demo-skill/scratch.md" not in clean_files

    # Dirty draft export must also exclude gitignored files
    _write(repo / "README.md", "# Demo ViTools (draft)\n")
    res_draft = export_site(repo, out_draft, visibility="public", allow_dirty=True)
    assert res_draft.draft is True
    draft_files = sorted(k[len("files/") :] for k in _snapshot(out_draft) if k.startswith("files/"))
    assert "docs/local-notes.md" not in draft_files
    assert "skills/demo-skill/scratch.md" not in draft_files


def test_banner_and_theme_visual_schema(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    export_site(repo, out)
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    for theme in ("dark", "light"):
        sample = {
            **index["visuals"][0],
            "path": f"vitools/banner-{theme}.svg",
            "type": "banner",
            "theme": theme,
            "how_made": "hand-written-svg",
            "width": 1280,
            "height": 320,
        }
        sample.pop("prompt", None)
        sample.pop("references", None)
        sample.pop("model", None)
        index["visuals"].append(sample)
    assert validate_site_index(index) == []


ANNOTATED_MCP_SOURCE = """from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field


@server.tool(
    name="demo_read_open",
    description="Read a record (open world).",
    annotations=ToolAnnotations(
        title="Demo Read Open",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def demo_read_open(
    key: Annotated[str, Field(min_length=1, description="Record key.")],
) -> str:
    return key


@server.tool(
    name="demo_read_closed",
    description="Read a record (closed world).",
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def demo_read_closed(key: str) -> str:
    return key


@server.tool(
    name="demo_write",
    description="Write a record.",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def demo_write(value: str = "x") -> str:
    return value


@server.tool(
    name="demo_write_open",
    description="Write a record (open world).",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def demo_write_open(value: str = "x") -> str:
    return value


@server.tool(
    name="demo_destroy",
    description="Delete a record.",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
def demo_destroy(key: str) -> str:
    return key


@server.tool(name="demo_bare", description="No annotations keyword.")
def demo_bare() -> str:
    return "bare"
"""


def _write_annotated_mcp_server(root: Path) -> Path:
    src = root / "packages" / "demo-tool" / "src" / "demo_tool"
    _write(src / "mcp_server.py", ANNOTATED_MCP_SOURCE)
    return src


def test_extract_mcp_tools_emits_annotation_hints(tmp_path: Path) -> None:
    src = _write_annotated_mcp_server(tmp_path)
    tools = {t["name"]: t for t in extract_mcp_tools(src, [])}
    assert set(tools) == {
        "demo_read_open",
        "demo_read_closed",
        "demo_write",
        "demo_write_open",
        "demo_destroy",
        "demo_bare",
    }
    # Derivation mapping: read_only -> "read-only"; else destructive ->
    # "destructive"; else -> "workspace-write"; ", open-world" appended when
    # open_world_hint is true.
    assert tools["demo_read_open"]["readOnly"] is True
    assert tools["demo_read_open"]["capabilityRole"] == "read-only, open-world"
    assert tools["demo_read_closed"]["readOnly"] is True
    assert tools["demo_read_closed"]["capabilityRole"] == "read-only"
    assert tools["demo_write"]["readOnly"] is False
    assert tools["demo_write"]["capabilityRole"] == "workspace-write"
    assert tools["demo_write_open"]["readOnly"] is False
    assert tools["demo_write_open"]["capabilityRole"] == "workspace-write, open-world"
    assert tools["demo_destroy"]["readOnly"] is False
    assert tools["demo_destroy"]["capabilityRole"] == "destructive, open-world"
    # No annotations keyword -> null fields.
    assert tools["demo_bare"]["readOnly"] is None
    assert tools["demo_bare"]["capabilityRole"] is None


def test_real_mcp_tools_all_carry_annotations() -> None:
    expected_counts = {"yt-md": 3, "visceral": 8, "crucible": 8}
    for pkg, count in expected_counts.items():
        src = REPO_ROOT / "packages" / pkg / "src"
        tools = extract_mcp_tools(src, [])
        assert len(tools) == count, f"{pkg}: expected {count} tools, got {len(tools)}"
        for tool in tools:
            assert tool["readOnly"] is not None, f"{pkg}:{tool['name']} missing readOnly"
            assert tool["capabilityRole"] is not None, (
                f"{pkg}:{tool['name']} missing capabilityRole"
            )
            assert isinstance(tool["readOnly"], bool)
            assert isinstance(tool["capabilityRole"], str)
            assert EM_DASH not in tool["capabilityRole"]


def test_mcp_tool_annotation_fields_schema(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    _make_site_repo(repo)
    export_site(repo, out)
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    record = index["tools"][0]["mcp_tools"][0]
    # The demo fixture tool carries no annotations -> null fields, still valid.
    assert record["readOnly"] is None
    assert record["capabilityRole"] is None
    assert validate_site_index(index) == []
    record["readOnly"] = True
    record["capabilityRole"] = "read-only, open-world"
    assert validate_site_index(index) == []
    record["readOnly"] = "yes"
    assert validate_site_index(index) != []
    record["readOnly"] = None
    record["capabilityRole"] = 42
    assert validate_site_index(index) != []
