"""Generator and adapter tests (M2): golden files, determinism, targets,
stale-file safety, drift detection, deeplink round-trip, and the binding
harness-format corrections (1, 2, 3, 4, 5, 6, 7, 8, 9, 10).
"""

from __future__ import annotations

import base64
import inspect
import json
import re
import tomllib
from pathlib import Path, PurePosixPath

import pytest
from vitools_core.adapters import ADAPTERS
from vitools_core.adapters.cursor import deeplink_config_json
from vitools_core.cli import main as cli_main
from vitools_core.generator import (
    GenerationError,
    check_drift,
    compute_adapter_files,
    compute_all_files,
    sync,
)
from vitools_core.manifest import load_catalog, load_units
from vitools_core.png import brand_tile_png_bytes, parse_brand_color

from vt_helpers import (
    collect_golden_files,
    make_base,
    make_bundle,
    make_golden_repo,
    make_skill,
    make_tool,
    make_valid_repo,
    skill_markdown,
    tool_toml,
    write_file,
)

GOLDEN_ROOT = Path(__file__).parent / "fixtures" / "golden"


def _load(root: Path):
    catalog = load_catalog(root)
    units, errors = load_units(root)
    assert not errors, errors
    return units, catalog


# ---------------------------------------------------------------------------
# Golden files
# ---------------------------------------------------------------------------


def test_golden_files_match_committed(tmp_path: Path) -> None:
    """Every adapter's output matches the committed golden files byte-for-byte."""
    root = make_golden_repo(tmp_path)
    grouped = collect_golden_files(root)
    assert GOLDEN_ROOT.is_dir(), "golden fixtures missing; run regenerate_golden.py"
    for owner in sorted(grouped):
        produced = grouped[owner]
        owner_dir = GOLDEN_ROOT / owner
        golden = (
            {
                p.relative_to(owner_dir).as_posix(): p.read_bytes()
                for p in sorted(owner_dir.rglob("*"))
                if p.is_file()
            }
            if owner_dir.is_dir()
            else {}
        )
        assert set(produced) == set(golden), (
            f"owner {owner!r} path mismatch: "
            f"produced-only={sorted(set(produced) - set(golden))} "
            f"golden-only={sorted(set(golden) - set(produced))}"
        )
        for rel_path, data in produced.items():
            assert data == golden[rel_path], f"owner {owner!r} {rel_path} differs from golden"


def test_golden_covers_all_eight_harnesses(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    grouped = collect_golden_files(root)
    for harness_id in ADAPTERS:
        assert harness_id in grouped, f"harness {harness_id!r} produced no golden grouping"
    assert "core" in grouped


def test_every_adapter_module_matches_protocol_signatures() -> None:
    """Pin the HarnessAdapter module signatures (round-2 M5 newcomer finding).

    mypy --strict does NOT catch a module whose function signatures diverge
    from the protocol (verified 2026-12-27: an adapter whose
    ``standalone_files`` lacks the ``extras`` parameter passes mypy, sync, and
    validate, but crashes ``vitools configs`` with a TypeError when the
    generator calls it with three arguments). This test is the guard: it
    asserts the exact parameter names every registered adapter module must
    expose.
    """
    for harness_id, adapter in ADAPTERS.items():
        plugin_params = list(inspect.signature(adapter.plugin_files).parameters)
        assert plugin_params == ["unit", "catalog"], harness_id
        catalog_params = list(inspect.signature(adapter.catalog_files).parameters)
        assert catalog_params == ["units", "catalog"], harness_id
        standalone_params = list(inspect.signature(adapter.standalone_files).parameters.values())
        assert [p.name for p in standalone_params] == ["units", "catalog", "extras"], harness_id
        assert standalone_params[2].default is None, harness_id


# ---------------------------------------------------------------------------
# Determinism / idempotence
# ---------------------------------------------------------------------------


def test_sync_is_idempotent(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    first = sync(root)
    assert first.written, "first sync should write files"
    snapshot = {p: (root / p).read_bytes() for p in first.written}
    second = sync(root)
    assert second.written == (), f"second sync rewrote: {second.written}"
    assert second.removed == ()
    for path, data in snapshot.items():
        assert (root / path).read_bytes() == data, f"{path} changed between runs"


def test_sync_dry_run_writes_nothing(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    result = sync(root, dry_run=True)
    assert result.dry_run is True
    assert result.written, "dry-run should report what it would write"
    assert not (root / "plugins").exists(), "dry-run must not create plugins/"


def test_no_symlinks_and_lf_only(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    # Binary media suffixes per .gitattributes (*.png binary etc.): the LF rule
    # governs TEXT files; image bytes legitimately contain \r\n (PNG magic).
    binary_suffixes = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".wav", ".mp3", ".mp4"}
    for folder in ("plugins", "adapters/configs", ".claude-plugin", ".cursor-plugin"):
        folder_path = root / folder
        if not folder_path.is_dir():
            continue
        for entry in folder_path.rglob("*"):
            assert not entry.is_symlink(), f"symlink found: {entry}"
            if entry.is_file():
                if entry.suffix.lower() in binary_suffixes:
                    continue
                assert b"\r\n" not in entry.read_bytes(), f"CRLF found in {entry}"


def test_no_timestamps_in_output(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    date_re = re.compile(
        rb"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}:\d{2}|generated at|timestamp", re.IGNORECASE
    )
    for path, data in files.items():
        if path.suffix in (".png", ".sha256"):
            continue
        assert not date_re.search(data), f"date-like content in {path}"


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------


def _repo_with_tool_targets(root: Path, targets_csv: str) -> Path:
    """Build a valid repo whose tool targets exactly ``targets_csv``."""
    make_base(root)
    make_skill(root, "demo-skill")
    manifest = tool_toml(
        "demo-tool", "0.1.0", skills=[("demo-skill", "skills/demo-skill", "tool-usage")]
    )
    # Replace the [adapters] targets block with the requested set.
    manifest = re.sub(
        r"targets = \[[^\]]*\]",
        f"targets = [{targets_csv}]",
        manifest,
    )
    make_tool(root, "demo-tool", manifest=manifest)
    return root


def test_respects_targets_no_cursor(tmp_path: Path) -> None:
    """A tool that leaves out `cursor` gets no Cursor files and no Cursor entry."""
    root = _repo_with_tool_targets(
        tmp_path,
        '"claude-code", "codex", "mistral-vibe", "antigravity", '
        '"opencode", "agent-plugins", "skills-sh"',
    )
    files = compute_all_files(root)
    paths = {p.as_posix() for p in files}
    # No unit-level Cursor file for the tool (the catalog-level marketplace file
    # still exists because cursor is catalog-enabled, but the tool gets no entry).
    assert not any(p.startswith("plugins/demo-tool/.cursor-plugin") for p in paths), sorted(paths)
    # Claude Code (still targeted) IS present, proving the exclusion is specific.
    assert "plugins/demo-tool/.claude-plugin/plugin.json" in paths
    # No Cursor catalog entry for the tool.
    cursor_market = json.loads(files[PurePosixPath(".cursor-plugin/marketplace.json")])
    assert all(entry["name"] != "demo-tool" for entry in cursor_market["plugins"])
    # No Cursor standalone server entry and no deeplink.
    cursor_mcp = json.loads(files[PurePosixPath("adapters/configs/cursor.mcp.json")])
    assert "demo-tool" not in cursor_mcp["mcpServers"]
    deeplinks = files[PurePosixPath("adapters/configs/cursor-deeplinks.md")].decode()
    assert "demo-tool" not in deeplinks


def test_targets_include_cursor_when_targeted(tmp_path: Path) -> None:
    root = _repo_with_tool_targets(tmp_path, '"claude-code", "cursor"')
    files = compute_all_files(root)
    paths = {p.as_posix() for p in files}
    assert "plugins/demo-tool/.cursor-plugin/plugin.json" in paths
    cursor_market = json.loads(files[PurePosixPath(".cursor-plugin/marketplace.json")])
    assert any(entry["name"] == "demo-tool" for entry in cursor_market["plugins"])


def test_catalog_disabled_harness_emits_no_catalog_file(tmp_path: Path) -> None:
    """A harness removed from catalog enabled_harnesses gets no catalog file."""
    root = make_valid_repo(tmp_path)
    # Remove "cursor" from the catalog's enabled_harnesses.
    catalog_path = root / "catalog.toml"
    text = catalog_path.read_text()
    catalog_path.write_text(text.replace('  "cursor",\n', ""))
    files = compute_all_files(root)
    paths = {p.as_posix() for p in files}
    assert ".cursor-plugin/marketplace.json" not in paths
    assert "adapters/configs/cursor.mcp.json" not in paths
    # claude-code (still enabled) is present.
    assert ".claude-plugin/marketplace.json" in paths


# ---------------------------------------------------------------------------
# Stale-file safety (correction 28)
# ---------------------------------------------------------------------------


def test_stale_files_removed_when_unit_deleted(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    assert (root / "plugins/demo-bundle").is_dir()
    # Delete the bundle unit, then re-sync.
    import shutil

    shutil.rmtree(root / "bundles/demo-bundle")
    result = sync(root)
    removed = {p.as_posix() for p in result.removed}
    assert "plugins/demo-bundle/plugin.json" in removed
    assert "plugins/demo-bundle/.generated.sha256" in removed
    assert not (root / "plugins/demo-bundle").exists(), "bundle dir should be removed"
    # The tool's files are untouched.
    assert (root / "plugins/demo-tool/plugin.json").is_file()


def test_unknown_file_stops_sync_and_deletes_nothing(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    unknown = root / "plugins/demo-tool/handoff-notes.txt"
    unknown.write_text("hand-written, not generated\n")
    with pytest.raises(GenerationError) as excinfo:
        sync(root)
    assert "handoff-notes.txt" in str(excinfo.value)
    # The unknown file is NOT deleted, and nothing else was removed.
    assert unknown.is_file()
    assert (root / "plugins/demo-tool/plugin.json").is_file()


def test_unknown_file_in_configs_folder_stops(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    unknown = root / "adapters/configs/notes.txt"
    unknown.write_text("not generated\n")
    with pytest.raises(GenerationError) as excinfo:
        sync(root)
    assert "notes.txt" in str(excinfo.value)
    assert unknown.is_file()


# ---------------------------------------------------------------------------
# .generated.sha256 integrity manifest
# ---------------------------------------------------------------------------


def test_generated_sha256_covers_every_bundle_file(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    import hashlib

    for slug in ("demo-tool", "demo-bundle"):
        bundle = root / "plugins" / slug
        manifest = bundle / ".generated.sha256"
        assert manifest.is_file()
        listed: dict[str, str] = {}
        for line in manifest.read_text().splitlines():
            if not line.strip():
                continue
            digest, rel = line.split(None, 1)
            listed[rel.strip()] = digest
        # Every file in the bundle except the manifest itself is listed.
        on_disk = {
            p.relative_to(bundle).as_posix(): p
            for p in bundle.rglob("*")
            if p.is_file() and p.name != ".generated.sha256"
        }
        assert set(listed) == set(on_disk), (
            f"{slug}: listed-only={sorted(set(listed) - set(on_disk))} "
            f"disk-only={sorted(set(on_disk) - set(listed))}"
        )
        # Each listed hash verifies against the file bytes.
        for rel, digest in listed.items():
            actual = hashlib.sha256(on_disk[rel].read_bytes()).hexdigest()
            assert actual == digest, f"{slug}/{rel} hash mismatch"


# ---------------------------------------------------------------------------
# Drift detection (correction 22)
# ---------------------------------------------------------------------------


def test_check_drift_detects_edited_byte(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    assert check_drift(root).ok
    target = root / "plugins/demo-tool/plugin.json"
    original = target.read_bytes()
    target.write_bytes(original + b" ")
    result = check_drift(root)
    assert not result.ok
    assert PurePosixPath("plugins/demo-tool/plugin.json") in result.drifted
    target.write_bytes(original)
    assert check_drift(root).ok


def test_check_drift_detects_missing_file(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    (root / "plugins/demo-tool/mcp.json").unlink()
    result = check_drift(root)
    assert not result.ok
    assert PurePosixPath("plugins/demo-tool/mcp.json") in result.drifted


def test_validate_check_drift_cli_names_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    target = root / "plugins/demo-tool/.mcp.json"
    target.write_bytes(target.read_bytes() + b" ")
    code = cli_main(["validate", "--check-drift", "--root", str(root)])
    captured = capsys.readouterr()
    assert code == 1
    assert "plugins/demo-tool/.mcp.json" in captured.out


def test_validate_check_drift_cli_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_golden_repo(tmp_path)
    sync(root)
    code = cli_main(["validate", "--strict", "--check-drift", "--root", str(root)])
    assert code == 0, capsys.readouterr().out


# ---------------------------------------------------------------------------
# Cursor deeplink round-trip
# ---------------------------------------------------------------------------


def test_cursor_deeplink_roundtrip(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    deeplinks = files[PurePosixPath("adapters/configs/cursor-deeplinks.md")].decode()
    match = re.search(r"config=([A-Za-z0-9_\-=]+)", deeplinks)
    assert match, "no config param found in deeplinks"
    encoded = match.group(1)
    decoded = base64.urlsafe_b64decode(encoded).decode("utf-8")
    units, _ = _load(root)
    tool = next(u for u in units if u.slug == "demo-tool")
    assert decoded == deeplink_config_json(tool)
    payload = json.loads(decoded)
    assert payload["command"] == "uvx"
    assert payload["args"][0] == "--from"
    assert payload["args"][-1] == "demo-tool-mcp"


# ---------------------------------------------------------------------------
# Launch command (RFC 1.3)
# ---------------------------------------------------------------------------


def test_launch_command_bare_uvx_no_plugin_root(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    for path, data in files.items():
        if path.suffix not in (".json", ".jsonc", ".toml", ".md"):
            continue
        text = data.decode("utf-8")
        assert "${PLUGIN_ROOT}" not in text, f"{path} uses PLUGIN_ROOT"
        assert "${CLAUDE_PLUGIN_ROOT}" not in text, f"{path} uses CLAUDE_PLUGIN_ROOT"
    # Every MCP server entry launches via bare uvx with --from git+... args.
    mcp = json.loads(files[PurePosixPath("plugins/demo-tool/mcp.json")])
    server = mcp["mcpServers"]["demo-tool"]
    assert server["command"] == "uvx"
    assert server["args"][0] == "--from"
    assert server["args"][1].startswith("git+https://")
    assert "#subdirectory=packages/demo-tool" in server["args"][1]
    assert server["args"][2] == "demo-tool-mcp"


# ---------------------------------------------------------------------------
# Correction regression tests
# ---------------------------------------------------------------------------


def test_correction_1_vibe_extension_shape(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    plugin = json.loads(files[PurePosixPath("plugins/demo-tool/plugin.json")])
    vibe = plugin["extensions"]["ai.mistral.vibe"]
    assert vibe["schemaVersion"] == 1
    assert vibe["displayName"] == "Demo Tool"
    assert vibe["toolNamespace"] == "demo_tool"  # hyphens -> underscores


def test_correction_2_codex_interface_nested_and_identical(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    root_plugin = json.loads(files[PurePosixPath("plugins/demo-tool/plugin.json")])
    codex_plugin = json.loads(files[PurePosixPath("plugins/demo-tool/.codex-plugin/plugin.json")])
    # Nested under extensions["com.openai"].interface, NOT directly under com.openai.
    com_openai = root_plugin["extensions"]["com.openai"]
    assert set(com_openai) == {"interface"}, f"unexpected keys: {set(com_openai)}"
    interface = com_openai["interface"]
    assert interface["displayName"] == "Demo Tool"
    # Identical between the root envelope and .codex-plugin/plugin.json.
    assert codex_plugin["interface"] == interface
    # Asset paths start with ./
    assert interface["logo"].startswith("./")


def test_correction_3_opencode_timeout_object(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    config = json.loads(files[PurePosixPath("adapters/configs/opencode.jsonc")])
    server = config["mcp"]["servers"]["demo-tool"]
    assert server["type"] == "local"
    assert server["codemode"] is False
    assert isinstance(server["command"], list)
    timeout = server["timeout"]
    assert isinstance(timeout, dict), "timeout must be an object, not a number"
    assert set(timeout) == {"startup", "catalog", "execution"}
    # startup/catalog = startup_timeout_seconds*1000 (60), execution = timeout*1000 (300)
    assert timeout == {"startup": 60000, "catalog": 60000, "execution": 300000}


def test_correction_4_vibe_standalone_timeouts(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    text = files[PurePosixPath("adapters/configs/mistral-vibe.config.toml")].decode()
    data = tomllib.loads(text)
    entry = data["mcp_servers"][0]
    assert entry["startup_timeout_sec"] == 60
    assert entry["tool_timeout_sec"] == 300
    assert entry["transport"] == "stdio"
    assert entry["command"] == "uvx"
    assert "name" in entry and "args" in entry


def test_correction_5_claude_timeout_only_in_claude_files(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    # Claude-format files DO carry the ms timeout.
    claude_mcp = json.loads(files[PurePosixPath("plugins/demo-tool/.mcp.json")])
    assert claude_mcp["mcpServers"]["demo-tool"]["timeout"] == 300000
    standalone = json.loads(files[PurePosixPath("adapters/configs/claude-code.mcp.json")])
    assert standalone["mcpServers"]["demo-tool"]["timeout"] == 300000
    # Agent Plugins mcp.json does NOT (correction 7).
    ap_mcp = json.loads(files[PurePosixPath("plugins/demo-tool/mcp.json")])
    assert "timeout" not in ap_mcp["mcpServers"]["demo-tool"]
    assert ap_mcp["mcpServers"]["demo-tool"]["type"] == "stdio"
    # Cursor files do NOT.
    cursor_mcp = json.loads(files[PurePosixPath("adapters/configs/cursor.mcp.json")])
    assert "timeout" not in cursor_mcp["mcpServers"]["demo-tool"]


def test_correction_6_claude_marketplace_no_entry_version(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    market = json.loads(files[PurePosixPath(".claude-plugin/marketplace.json")])
    assert "version" in market  # top-level keeps its version
    for entry in market["plugins"]:
        assert "version" not in entry, f"entry {entry['name']} must not set version"


def test_correction_8_antigravity_timeout_is_max(tmp_path: Path) -> None:
    # Build a tool where startup_timeout_seconds > timeout_seconds so max() is
    # distinguishable from simply using timeout_seconds.
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    manifest = tool_toml(
        "demo-tool", "0.1.0", skills=[("demo-skill", "skills/demo-skill", "tool-usage")]
    )
    manifest = manifest.replace("startup_timeout_seconds = 60", "startup_timeout_seconds = 120")
    manifest = manifest.replace("timeout_seconds = 300", "timeout_seconds = 30")
    make_tool(tmp_path, "demo-tool", manifest=manifest)
    files = compute_all_files(tmp_path)
    config = json.loads(files[PurePosixPath("plugins/demo-tool/mcp_config.json")])
    # max(120, 30) = 120, NOT 30.
    assert config["mcpServers"]["demo-tool"]["timeoutSeconds"] == 120


def test_correction_9_cursor_marketplace_shape(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    market = json.loads(files[PurePosixPath(".cursor-plugin/marketplace.json")])
    assert "name" in market
    assert "name" in market["owner"]
    for entry in market["plugins"]:
        assert "name" in entry and "source" in entry
        assert "description" in entry["metadata"] and "version" in entry["metadata"]


def test_correction_10_skills_sh_shape(tmp_path: Path) -> None:
    """Correction 10 + the published skills.sh schema (fetched 2026-12-26):
    groupings[] carry title/description/skills, and skills[] items are slug
    STRINGS (the schema rejects objects), minItems 1."""
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    registry = json.loads(files[PurePosixPath("skills.sh.json")])
    assert registry["$schema"] == "https://skills.sh/schemas/skills.sh.schema.json"
    assert registry["groupings"]
    for grouping in registry["groupings"]:
        assert "title" in grouping and "description" in grouping and "skills" in grouping
        assert grouping["skills"], "schema requires minItems 1 on skills"
        for skill in grouping["skills"]:
            assert isinstance(skill, str) and 1 <= len(skill) <= 120


# ---------------------------------------------------------------------------
# Conflict rejection
# ---------------------------------------------------------------------------


class _ConflictingStub:
    """A stub adapter that writes different bytes to a claude_code-owned path."""

    id = "stub"

    def plugin_files(self, unit, catalog):  # type: ignore[no-untyped-def]
        return {PurePosixPath("plugins", unit.slug, ".mcp.json"): b"CONFLICTING-BYTES"}

    def catalog_files(self, units, catalog):  # type: ignore[no-untyped-def]
        return {}

    def standalone_files(self, units, catalog):  # type: ignore[no-untyped-def]
        return {}


def test_conflict_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_valid_repo(tmp_path)
    units, catalog = _load(root)
    monkeypatch.setitem(ADAPTERS, "stub", _ConflictingStub())
    with pytest.raises(GenerationError) as excinfo:
        compute_adapter_files(units, catalog)
    assert "conflict" in str(excinfo.value).lower()
    assert ".mcp.json" in str(excinfo.value)


def test_identical_bytes_same_path_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two adapters writing IDENTICAL bytes to one path is allowed."""
    root = make_valid_repo(tmp_path)
    units, catalog = _load(root)
    files = compute_adapter_files(units, catalog)
    # Pick a real path and have a stub reproduce it byte-for-byte.
    some_path = next(iter(files))
    some_bytes = files[some_path]

    class _IdenticalStub:
        id = "identical-stub"

        def plugin_files(self, unit, catalog):  # type: ignore[no-untyped-def]
            return {some_path: some_bytes}

        def catalog_files(self, units, catalog):  # type: ignore[no-untyped-def]
            return {}

        def standalone_files(self, units, catalog):  # type: ignore[no-untyped-def]
            return {}

    monkeypatch.setitem(ADAPTERS, "identical-stub", _IdenticalStub())
    # Should not raise.
    compute_adapter_files(units, catalog)


# ---------------------------------------------------------------------------
# JSON / TOML parseability
# ---------------------------------------------------------------------------


def test_every_json_and_toml_file_parses(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    files = compute_all_files(root)
    checked_json = 0
    checked_toml = 0
    for path, data in files.items():
        suffix = path.suffix
        if suffix in (".json", ".jsonc"):
            json.loads(data.decode("utf-8"))
            checked_json += 1
        elif suffix == ".toml":
            tomllib.loads(data.decode("utf-8"))
            checked_toml += 1
    assert checked_json > 0, "expected some JSON files"
    assert checked_toml > 0, "expected some TOML files"


# ---------------------------------------------------------------------------
# Bundled schema refresh
# ---------------------------------------------------------------------------


def test_sync_refreshes_bundled_schemas(tmp_path: Path) -> None:
    root = make_golden_repo(tmp_path)
    # Corrupt a bundled copy, then sync should restore it from the root schema.
    bundled = root / "packages/vitools-core/src/vitools_core/schemas/vitool.schema.json"
    bundled.parent.mkdir(parents=True, exist_ok=True)
    bundled.write_bytes(b"{}")
    sync(root)
    root_schema = (root / "schemas/vitool.schema.json").read_bytes()
    assert bundled.read_bytes() == root_schema


# ---------------------------------------------------------------------------
# Round-2 M1 Task 3: an empty bundle must not ship
# ---------------------------------------------------------------------------


def _empty_bundle_repo(root: Path) -> Path:
    """A valid repo with one tool (with skill) and one EMPTY bundle."""
    make_valid_repo(root)  # catalog + schemas + demo-tool + demo-skill
    make_bundle(root, "empty-bundle", skills=[])  # no [[skills]] entries
    return root


def _generated_text(files: dict[PurePosixPath, bytes], prefix: str) -> str:
    """Concatenated text of every generated file under ``prefix``."""
    return "\n".join(
        data.decode("utf-8") for path, data in files.items() if path.as_posix().startswith(prefix)
    )


def test_empty_bundle_produces_zero_generated_files(tmp_path: Path) -> None:
    """A skill-less bundle ships nothing: no plugin dir, no catalog entries."""
    root = _empty_bundle_repo(tmp_path)
    files = compute_all_files(root)
    paths = {p.as_posix() for p in files}

    assert not any(p.startswith("plugins/empty-bundle/") for p in paths), (
        "an empty bundle must not produce a plugin directory"
    )
    # No marketplace entry, no skills.sh grouping, no standalone config entry,
    # no docs/catalog.md listing may name the empty bundle.
    for prefix in (
        ".claude-plugin/",
        ".cursor-plugin/",
        ".agents/plugins/",
        "adapters/configs/",
    ):
        assert "empty-bundle" not in _generated_text(files, prefix), prefix
    assert "empty-bundle" not in _generated_text(files, "skills.sh.json")
    assert "empty-bundle" not in files[PurePosixPath("docs/catalog.md")].decode("utf-8")
    # The tool (which has a skill) still ships everything.
    assert "plugins/demo-tool/plugin.json" in paths


def test_sync_writes_nothing_for_empty_bundle(tmp_path: Path) -> None:
    """sync() writes zero files for the empty bundle and creates no directory."""
    root = _empty_bundle_repo(tmp_path)
    result = sync(root)
    written = {p.as_posix() for p in result.written}
    assert not any(p.startswith("plugins/empty-bundle") for p in written)
    assert not (root / "plugins/empty-bundle").exists()
    assert (root / "plugins/demo-tool/plugin.json").is_file()


def test_list_still_shows_the_authored_empty_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`vitools list` still shows the bundle: it exists as an authored unit.

    Recorded choice (docs/decisions.md): only GENERATED output skips
    skill-less bundles; the authored unit remains visible in `list`.
    """
    root = _empty_bundle_repo(tmp_path)
    assert cli_main(["list", "--root", str(root)]) == 0
    assert "empty-bundle" in capsys.readouterr().out


def test_adding_a_skill_makes_the_bundle_ship(tmp_path: Path) -> None:
    """Adding a skill via the manifest makes the bundle appear again."""
    root = _empty_bundle_repo(tmp_path)
    sync(root)
    assert not (root / "plugins/empty-bundle").exists()

    make_skill(root, "bundle-skill")
    make_bundle(
        root, "empty-bundle", skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")]
    )
    result = sync(root)
    written = {p.as_posix() for p in result.written}
    assert any(p.startswith("plugins/empty-bundle/") for p in written)
    assert (root / "plugins/empty-bundle/plugin.json").is_file()
    marketplace = (root / ".claude-plugin/marketplace.json").read_text(encoding="utf-8")
    assert "empty-bundle" in marketplace


def test_removing_all_skills_unships_the_bundle(tmp_path: Path) -> None:
    """Dropping every skill removes the previously generated files (stale)."""
    root = _empty_bundle_repo(tmp_path)
    make_skill(root, "bundle-skill")
    make_bundle(
        root, "empty-bundle", skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")]
    )
    sync(root)
    assert (root / "plugins/empty-bundle/plugin.json").is_file()

    make_bundle(root, "empty-bundle", skills=[])
    result = sync(root)
    removed = {p.as_posix() for p in result.removed}
    assert "plugins/empty-bundle/plugin.json" in removed
    assert not (root / "plugins/empty-bundle").exists(), "bundle dir should be removed"
    # The tool's files are untouched.
    assert (root / "plugins/demo-tool/plugin.json").is_file()


# ---------------------------------------------------------------------------
# Round-2 M6 review finding: manifest-declared read paths must be contained
# ---------------------------------------------------------------------------


def test_sync_refuses_skill_path_outside_the_repo(tmp_path: Path) -> None:
    """Round-2 M6 review finding: a resolvable '../outside' [[skills]] path
    passed validate green while sync vendored files from OUTSIDE the repository
    into committed generated output (demonstrated live in the M6 session).
    sync must refuse it (fail closed), not vendor it."""
    root = tmp_path / "repo"
    make_valid_repo(root)
    make_tool(root, "demo-tool", skills=[("demo-skill", "../outside/demo-skill", "tool-usage")])
    write_file(tmp_path / "outside" / "demo-skill" / "SKILL.md", skill_markdown("demo-skill"))
    with pytest.raises(GenerationError, match="escapes"):
        sync(root)


def test_icon_logo_outside_the_package_dir_is_refused(tmp_path: Path) -> None:
    """Round-2 M6 review finding: a declared logo is read from
    ``package_dir / logo`` with no containment check, so '../x.png' read outside
    the package. The generator must refuse it (fail closed)."""
    root = make_golden_repo(tmp_path)
    # A compliant PNG one level above the package dir (inside the repo, but
    # outside the package the manifest belongs to).
    (root / "packages" / "outside-logo.png").write_bytes(
        brand_tile_png_bytes(512, parse_brand_color("#1A2B3C"))
    )
    manifest = root / "packages" / "demo-tool" / "vitool.toml"
    text = manifest.read_text(encoding="utf-8")
    assert 'logo = "assets/logo.png"' in text
    manifest.write_text(
        text.replace('logo = "assets/logo.png"', 'logo = "../outside-logo.png"'),
        encoding="utf-8",
    )
    with pytest.raises(GenerationError, match="escapes"):
        sync(root)
