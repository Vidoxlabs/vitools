"""Manifest loading and JSON Schema validation tests (validator rule "schema")."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from vitools_core.manifest import (
    ManifestError,
    discover_skills,
    load_bundle_manifest,
    load_catalog,
    load_tool_manifest,
    load_units,
)

from vt_helpers import (
    EXTRAS_TOML,
    bundle_toml,
    make_base,
    make_bundle,
    make_skill,
    make_tool,
    make_valid_repo,
    skill_markdown,
    tool_toml,
    write_file,
)


def test_valid_tool_manifest_loads(tmp_path: Path) -> None:
    path = write_file(tmp_path / "vitool.toml", tool_toml("demo-tool", "0.1.0"))
    manifest = load_tool_manifest(path)
    assert manifest.tool.name == "demo-tool"
    assert manifest.tool.version == "0.1.0"
    assert manifest.runtime.launch_strategy == "uvx-git"
    assert manifest.runtime.git_ref == "demo-tool-v0.1.0"
    assert manifest.permissions.env_optional == ["DEMO_WORKSPACE"]
    assert manifest.entrypoints.mcp is not None
    assert manifest.entrypoints.mcp.timeout_seconds == 300
    assert manifest.entrypoints.mcp.startup_timeout_seconds == 60
    assert "skills-sh" in manifest.adapters.targets


def test_valid_bundle_manifest_loads(tmp_path: Path) -> None:
    path = write_file(tmp_path / "bundle.toml", bundle_toml("demo-bundle", "0.1.0"))
    manifest = load_bundle_manifest(path)
    assert manifest.bundle.name == "demo-bundle"
    assert manifest.bundle.license == "MIT"
    assert manifest.skills[0].role == "meta-authoring"
    assert "skills-sh" in manifest.adapters.targets


def test_valid_catalog_loads(tmp_path: Path) -> None:
    make_base(tmp_path)
    catalog = load_catalog(tmp_path)
    assert catalog.marketplace.name == "vitools"
    assert catalog.marketplace.display_name == "ViTools"
    assert len(catalog.marketplace.enabled_harnesses) == 8
    assert catalog.owner.name == "ViTools Tests"


def test_load_units_exposes_tool_and_bundle_fields(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_skill(tmp_path, "bundle-skill")
    make_bundle(tmp_path, "demo-bundle")
    units, errors = load_units(tmp_path)
    assert errors == []
    assert [unit.kind for unit in units] == ["bundle", "tool"]

    bundle = units[0]
    assert bundle.slug == "demo-bundle"
    assert bundle.version == "0.1.0"
    assert bundle.display_name == "Demo Bundle"
    assert bundle.description.startswith("A demonstration skills-only bundle")
    assert bundle.adapter_targets == ["claude-code", "agent-plugins", "skills-sh"]
    assert [(ref.name, ref.role) for ref in bundle.skills] == [("bundle-skill", "meta-authoring")]
    assert bundle.runtime is None

    tool = units[1]
    assert tool.slug == "demo-tool"
    assert tool.runtime is not None
    assert tool.runtime.git_ref == "demo-tool-v0.1.0"
    assert tool.entrypoints is not None and tool.entrypoints.mcp is not None
    assert tool.entrypoints.mcp.transport == "stdio"
    assert tool.permissions is not None
    assert tool.permissions.env_optional == ["DEMO_WORKSPACE"]
    assert tool.permissions.untrusted_output is True
    assert [(ref.name, ref.role) for ref in tool.skills] == [("demo-skill", "tool-usage")]


def test_load_units_collects_errors_per_file(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    make_tool(tmp_path, "broken-tool", manifest="schema_version = '1.0'\n")
    units, errors = load_units(tmp_path)
    assert [unit.slug for unit in units] == ["demo-tool"]
    assert len(errors) == 1
    assert errors[0].path.name == "vitool.toml"


_TOOL_MUTATIONS: list[tuple[str, Callable[[str], str]]] = [
    (
        "bad slug",
        lambda t: t.replace('name = "demo-tool"\ndisplay_name', 'name = "Demo_Tool"\ndisplay_name'),
    ),
    ("non-MIT license", lambda t: t.replace('license = "MIT"', 'license = "Apache-2.0"')),
    (
        "Antigravity display_name prefix",
        lambda t: t.replace('display_name = "Demo Tool"', 'display_name = "Antigravity Tool"'),
    ),
    (
        "display_name Plugin suffix",
        lambda t: t.replace('display_name = "Demo Tool"', 'display_name = "Demo Plugin"'),
    ),
    ("bad semver", lambda t: t.replace('version = "0.1.0"', 'version = "1.0"', 1)),
    ("bad adapter target", lambda t: t.replace('"skills-sh"', '"netscape"')),
    ("missing required field", lambda t: t.replace('license = "MIT"\n', "", 1)),
    (
        "additional property",
        lambda t: t.replace(
            'category = "Developer Tools"', 'category = "Developer Tools"\nbogus = 1'
        ),
    ),
    (
        "env_optional not an array",
        lambda t: t.replace('env_optional = ["DEMO_WORKSPACE"]', 'env_optional = "DEMO_WORKSPACE"'),
    ),
    ("bad skill role", lambda t: t.replace('role = "tool-usage"', 'role = "superpower"')),
]


@pytest.mark.parametrize(
    "label,mutate",
    [pytest.param(label, mutate, id=label) for label, mutate in _TOOL_MUTATIONS],
)
def test_invalid_tool_manifests_fail_schema(
    tmp_path: Path, label: str, mutate: Callable[[str], str]
) -> None:
    del label  # used only as the parametrization id
    text = tool_toml(
        "demo-tool",
        "0.1.0",
        skills=[("demo-skill", "skills/demo-skill", "tool-usage")],
    )
    mutated = mutate(text)
    assert mutated != text
    path = write_file(tmp_path / "vitool.toml", mutated)
    with pytest.raises(ManifestError):
        load_tool_manifest(path)


def test_reserved_values_still_pass_schema(tmp_path: Path) -> None:
    """Reserved enum values are schema-valid; the validator reports them (rule reserved)."""
    path = write_file(
        tmp_path / "vitool.toml",
        tool_toml(
            "demo-tool",
            "0.1.0",
            language="node",
            launch_strategy="npx",
            transport="streamable-http",
        ),
    )
    manifest = load_tool_manifest(path)
    assert manifest.runtime.language == "node"


def test_invalid_bundle_manifest_fails_schema(tmp_path: Path) -> None:
    text = bundle_toml("demo-bundle", "0.1.0").replace(
        'role = "meta-authoring"', 'role = "superpower"'
    )
    path = write_file(tmp_path / "bundle.toml", text)
    with pytest.raises(ManifestError):
        load_bundle_manifest(path)


def test_bundle_without_skills_loads_empty(tmp_path: Path) -> None:
    """M3 contract: ``vitools new-bundle`` scaffolds a bundle before any skill
    exists, so a bundle manifest with no ``skills`` key is valid and loads with
    an empty skill list (schema change recorded in docs/decisions.md)."""
    text = bundle_toml("demo-bundle", "0.1.0", skills=[])
    path = write_file(tmp_path / "bundle.toml", text)
    manifest = load_bundle_manifest(path)
    assert manifest.skills == []


def test_bundle_with_skills_still_loads(tmp_path: Path) -> None:
    path = write_file(tmp_path / "bundle.toml", bundle_toml("demo-bundle", "0.1.0"))
    manifest = load_bundle_manifest(path)
    assert [ref.name for ref in manifest.skills] == ["bundle-skill"]


def test_invalid_catalog_fails_schema(tmp_path: Path) -> None:
    make_base(tmp_path)
    catalog_path = tmp_path / "catalog.toml"
    catalog_path.write_text(
        catalog_path.read_text(encoding="utf-8").replace('"skills-sh",\n]', '"netscape",\n]'),
        encoding="utf-8",
    )
    with pytest.raises(ManifestError):
        load_catalog(tmp_path)


def test_discover_skills_parses_frontmatter(tmp_path: Path) -> None:
    make_valid_repo(tmp_path)
    docs = discover_skills(tmp_path)
    assert len(docs) == 1
    doc = docs[0]
    assert doc.dir_name == "demo-skill"
    assert doc.error is None
    assert doc.frontmatter is not None
    assert doc.frontmatter["name"] == "demo-skill"
    assert doc.body_lines == len(doc.body.splitlines())
    assert doc.body_lines > 0


def test_discover_skills_flags_structural_errors(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "broken-skill", content="# No frontmatter here\n")
    docs = discover_skills(tmp_path)
    assert len(docs) == 1
    assert docs[0].error is not None
    assert docs[0].frontmatter is None


def test_skill_markdown_helper_is_valid(tmp_path: Path) -> None:
    make_base(tmp_path)
    path = make_skill(tmp_path, "demo-skill", content=skill_markdown("demo-skill"))
    docs = discover_skills(tmp_path)
    assert docs[0].error is None
    assert path.is_file()


def test_malformed_toml_tool_manifest_is_a_load_error_not_a_crash(tmp_path: Path) -> None:
    """Malformed TOML must surface as a ManifestError, not a raw TOMLDecodeError.

    Regression (Task 2c): _load_toml let tomllib.TOMLDecodeError escape, so a
    malformed vitool.toml crashed every vitools command with a traceback
    (exit 1) instead of a clean manifest error.
    """
    make_base(tmp_path)
    make_tool(tmp_path, "broken-tool", manifest="schema_version = '1.0'\n[tool\nname = 'x'\n")
    units, errors = load_units(tmp_path)
    assert units == []
    assert len(errors) == 1
    assert isinstance(errors[0], ManifestError)
    assert "broken-tool" in str(errors[0])


def test_malformed_toml_catalog_raises_manifest_error(tmp_path: Path) -> None:
    """A malformed catalog.toml raises ManifestError (never TOMLDecodeError)."""
    make_base(tmp_path)
    write_file(tmp_path / "catalog.toml", "schema_version = '1.0'\n[marketplace\n")
    with pytest.raises(ManifestError):
        load_catalog(tmp_path)


# --- [runtime.extras] table (round-2 M2) ------------------------------------


def test_runtime_extras_table_loads(tmp_path: Path) -> None:
    """A tool manifest may declare install extras with name/purpose/size."""
    path = write_file(tmp_path / "vitool.toml", tool_toml("demo-tool", "0.1.0") + EXTRAS_TOML)
    manifest = load_tool_manifest(path)
    spec = manifest.runtime.extras["asr"]
    assert spec.name == "Local Whisper ASR"
    assert spec.approximate_installed_size_mb == 1100
    assert "speech-to-text" in spec.purpose


def test_runtime_extras_minimal_form_loads(tmp_path: Path) -> None:
    """``name`` is optional; purpose + approximate_installed_size_mb are required."""
    text = (
        tool_toml("demo-tool", "0.1.0")
        + """
[runtime.extras.asr]
purpose = "Local speech-to-text fallback used when captions are unavailable."
approximate_installed_size_mb = 12.5
"""
    )
    path = write_file(tmp_path / "vitool.toml", text)
    manifest = load_tool_manifest(path)
    spec = manifest.runtime.extras["asr"]
    assert spec.name is None
    assert spec.approximate_installed_size_mb == 12.5


def test_runtime_without_extras_loads_empty(tmp_path: Path) -> None:
    path = write_file(tmp_path / "vitool.toml", tool_toml("demo-tool", "0.1.0"))
    manifest = load_tool_manifest(path)
    assert manifest.runtime.extras == {}


#: Round-3 M5: the owner-mandated extra metadata fields (permissions,
#: secrets_optional, env_optional) on top of the round-2 M2 base fields.
EXTRAS_METADATA_TOML = """
[runtime.extras.sheets]
name = "Google Sheets/Drive RRT sync"
purpose = "Sync the Research Reference Table to Google Sheets and Drive."
approximate_installed_size_mb = 12.5
secrets_optional = ["YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"]
env_optional = ["YT_MD_SHEETS_SPREADSHEET_ID", "YT_MD_DRIVE_FOLDER_ID"]

[runtime.extras.sheets.permissions]
network_outbound = true
"""


def test_runtime_extras_metadata_fields_load(tmp_path: Path) -> None:
    """Round-3 M5: permissions.network_outbound + secrets/env optional load."""
    path = write_file(
        tmp_path / "vitool.toml", tool_toml("demo-tool", "0.1.0") + EXTRAS_METADATA_TOML
    )
    manifest = load_tool_manifest(path)
    spec = manifest.runtime.extras["sheets"]
    assert spec.permissions is not None
    assert spec.permissions.network_outbound is True
    assert spec.secrets_optional == ["YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"]
    assert spec.env_optional == ["YT_MD_SHEETS_SPREADSHEET_ID", "YT_MD_DRIVE_FOLDER_ID"]


def test_runtime_extras_metadata_fields_default_empty(tmp_path: Path) -> None:
    """The new fields are optional; the round-2 M2 minimal form is unchanged."""
    path = write_file(tmp_path / "vitool.toml", tool_toml("demo-tool", "0.1.0") + EXTRAS_TOML)
    manifest = load_tool_manifest(path)
    spec = manifest.runtime.extras["asr"]
    assert spec.permissions is None
    assert spec.secrets_optional == []
    assert spec.env_optional == []


_EXTRAS_METADATA_MUTATIONS: list[tuple[str, str, str]] = [
    (
        "permissions not an object",
        "approximate_installed_size_mb = 12.5",
        'approximate_installed_size_mb = 12.5\npermissions = "yes"',
    ),
    (
        "network_outbound not a boolean",
        "network_outbound = true",
        'network_outbound = "yes"',
    ),
    (
        "permissions unknown field",
        "network_outbound = true",
        "network_outbound = true\nunexpected_field = 1",
    ),
    (
        "secrets_optional not an array",
        'secrets_optional = ["YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"]',
        'secrets_optional = "YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"',
    ),
    (
        "secrets_optional non-string item",
        'secrets_optional = ["YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"]',
        "secrets_optional = [1]",
    ),
    (
        "env_optional not an array",
        'env_optional = ["YT_MD_SHEETS_SPREADSHEET_ID", "YT_MD_DRIVE_FOLDER_ID"]',
        'env_optional = "YT_MD_SHEETS_SPREADSHEET_ID"',
    ),
]


@pytest.mark.parametrize(
    "label,old,new",
    [pytest.param(label, old, new, id=label) for label, old, new in _EXTRAS_METADATA_MUTATIONS],
)
def test_invalid_runtime_extras_metadata_fail_schema(
    tmp_path: Path, label: str, old: str, new: str
) -> None:
    """Round-3 M5: every malformed extra-metadata shape is rejected."""
    del label  # used only as the parametrization id
    text = tool_toml("demo-tool", "0.1.0") + EXTRAS_METADATA_TOML
    mutated = text.replace(old, new)
    assert mutated != text
    path = write_file(tmp_path / "vitool.toml", mutated)
    with pytest.raises(ManifestError):
        load_tool_manifest(path)


_EXTRAS_MUTATIONS: list[tuple[str, str, str]] = [
    (
        "missing purpose",
        'purpose = "Local speech-to-text fallback used when captions are unavailable."\n',
        "",
    ),
    ("missing size", "approximate_installed_size_mb = 1100\n", ""),
    ("zero size", "approximate_installed_size_mb = 1100", "approximate_installed_size_mb = 0"),
    (
        "negative size",
        "approximate_installed_size_mb = 1100",
        "approximate_installed_size_mb = -5",
    ),
    (
        "unknown field",
        'name = "Local Whisper ASR"',
        'name = "Local Whisper ASR"\nunexpected_field = "x"',
    ),
    (
        "short purpose",
        'purpose = "Local speech-to-text fallback used when captions are unavailable."',
        'purpose = "too short"',
    ),
    ("bad extra key", "[runtime.extras.asr]", "[runtime.extras.ASR]"),
]


@pytest.mark.parametrize(
    "label,old,new",
    [pytest.param(label, old, new, id=label) for label, old, new in _EXTRAS_MUTATIONS],
)
def test_invalid_runtime_extras_fail_schema(tmp_path: Path, label: str, old: str, new: str) -> None:
    """Every malformed [runtime.extras] shape is rejected by the schema."""
    del label  # used only as the parametrization id
    text = tool_toml("demo-tool", "0.1.0") + EXTRAS_TOML
    mutated = text.replace(old, new)
    assert mutated != text
    path = write_file(tmp_path / "vitool.toml", mutated)
    with pytest.raises(ManifestError):
        load_tool_manifest(path)
