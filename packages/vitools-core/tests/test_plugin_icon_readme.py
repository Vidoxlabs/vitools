"""Plugin icon + README install-line tests (round-2 M3, owner requirement).

The real Claude Code 2.1.358 validator looks for a plugin icon at
``.claude-plugin/icon.png`` (square PNG, 512-2048 px per side, under 2 MB) and
advises a README install line ``/plugin install <name> --marketplace
<owner>/<repo>`` when it is missing. The generator now emits both; these tests
lock the behavior offline.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest
from vitools_core.adapters.common import marketplace_repo_slug
from vitools_core.generator import GenerationError, compute_all_files
from vitools_core.manifest import load_catalog
from vitools_core.png import (
    MAX_ICON_BYTES,
    PNG_MAGIC,
    brand_tile_png_bytes,
    encode_png_rgba,
    parse_brand_color,
    png_dimensions,
)

from vt_helpers import make_base, make_bundle, make_skill, make_tool, tool_toml

ICON_REL = PurePosixPath(".claude-plugin", "icon.png")


def _tool_manifest_with_logo(slug: str = "demo-tool", targets: str | None = None) -> str:
    """A tool manifest declaring a logo asset (inserted into the [tool] table)."""
    manifest = tool_toml(slug, "0.1.0")
    manifest = manifest.replace(
        "[author]", 'logo = "assets/logo.png"\nbrand_color = "#1A2B3C"\n\n[author]', 1
    )
    if targets is not None:
        old_targets = """targets = [
  "claude-code", "codex", "cursor", "mistral-vibe",
  "antigravity", "opencode", "agent-plugins", "skills-sh",
]"""
        assert old_targets in manifest
        manifest = manifest.replace(old_targets, f"targets = {targets}", 1)
    return manifest


def _write_logo(root: Path, slug: str, data: bytes) -> None:
    assets = root / "packages" / slug / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "logo.png").write_bytes(data)


def _icon_bytes(root: Path, slug: str) -> bytes:
    files = compute_all_files(root)
    return files[PurePosixPath("plugins", slug, *ICON_REL.parts)]


# ---------------------------------------------------------------------------
# Icon emission
# ---------------------------------------------------------------------------


def test_icon_emitted_for_claude_code_targeted_tool_with_compliant_logo(
    tmp_path: Path,
) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    logo = brand_tile_png_bytes(512, (0x1A, 0x2B, 0x3C))
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    _write_logo(tmp_path, "demo-tool", logo)
    files = compute_all_files(tmp_path)
    icon_path = PurePosixPath("plugins", "demo-tool", ".claude-plugin", "icon.png")
    assert icon_path in files
    # A compliant declared logo is copied BYTE-IDENTICAL (never re-encoded).
    assert files[icon_path] == logo


def test_icon_not_emitted_when_claude_code_not_targeted(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(
        tmp_path,
        "demo-tool",
        manifest=_tool_manifest_with_logo(targets='["codex", "opencode"]'),
    )
    _write_logo(tmp_path, "demo-tool", brand_tile_png_bytes(512, (1, 2, 3)))
    files = compute_all_files(tmp_path)
    assert PurePosixPath("plugins", "demo-tool", ".claude-plugin", "icon.png") not in files
    # ...but the codex plugin.json still is.
    assert PurePosixPath("plugins", "demo-tool", ".codex-plugin", "plugin.json") in files


def test_bundle_without_logo_gets_deterministic_placeholder_icon(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "bundle-skill")
    make_bundle(
        tmp_path, "demo-bundle", skills=[("bundle-skill", "skills/bundle-skill", "meta-authoring")]
    )
    first = _icon_bytes(tmp_path, "demo-bundle")
    second = _icon_bytes(tmp_path, "demo-bundle")
    assert first == second  # deterministic
    assert first.startswith(PNG_MAGIC)
    assert png_dimensions(first) == (512, 512)  # square, within 512-2048
    assert len(first) < MAX_ICON_BYTES


def test_placeholder_icon_uses_declared_brand_color(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "bundle-skill")
    manifest = tool_toml("demo-tool", "0.1.0").replace(
        "[author]", 'brand_color = "#FF0033"\n\n[author]', 1
    )
    # A tool with a brand color but NO logo also gets the placeholder.
    make_tool(tmp_path, "demo-tool", manifest=manifest)
    icon = _icon_bytes(tmp_path, "demo-tool")
    assert icon == brand_tile_png_bytes(512, (0xFF, 0x00, 0x33))


def test_non_png_logo_is_a_generation_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    _write_logo(tmp_path, "demo-tool", b"not a png at all\n")
    with pytest.raises(GenerationError) as excinfo:
        compute_all_files(tmp_path)
    assert "not a PNG" in str(excinfo.value)
    assert "demo-tool" in str(excinfo.value)


def test_non_square_logo_is_a_generation_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    wide = encode_png_rgba(512, 256, lambda x, y: (1, 2, 3, 255))
    _write_logo(tmp_path, "demo-tool", wide)
    with pytest.raises(GenerationError) as excinfo:
        compute_all_files(tmp_path)
    assert "not square" in str(excinfo.value)


def test_too_small_logo_is_a_generation_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    small = encode_png_rgba(256, 256, lambda x, y: (1, 2, 3, 255))
    _write_logo(tmp_path, "demo-tool", small)
    with pytest.raises(GenerationError) as excinfo:
        compute_all_files(tmp_path)
    assert "outside 512-2048" in str(excinfo.value)


def test_missing_logo_file_is_a_generation_error(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    with pytest.raises(GenerationError) as excinfo:
        compute_all_files(tmp_path)
    assert "unreadable" in str(excinfo.value)


def test_icon_listed_in_generated_sha256_manifest(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool", manifest=_tool_manifest_with_logo())
    _write_logo(tmp_path, "demo-tool", brand_tile_png_bytes(512, (1, 2, 3)))
    files = compute_all_files(tmp_path)
    manifest = files[PurePosixPath("plugins", "demo-tool", ".generated.sha256")].decode()
    assert ".claude-plugin/icon.png" in manifest


# ---------------------------------------------------------------------------
# README install line
# ---------------------------------------------------------------------------


def test_readme_carries_marketplace_install_line_with_catalog_values(tmp_path: Path) -> None:
    make_base(tmp_path)
    make_skill(tmp_path, "demo-skill")
    make_tool(tmp_path, "demo-tool")
    files = compute_all_files(tmp_path)
    readme = files[PurePosixPath("plugins", "demo-tool", "README.md")].decode("utf-8")
    # Fixture catalog repository is https://example.com/repo -> example.com/repo.
    assert "/plugin install demo-tool --marketplace example.com/repo" in readme


def test_readme_install_line_uses_real_catalog_values() -> None:
    """The committed repo's generated READMEs carry the real owner/repo."""
    repo_root = Path(__file__).resolve().parents[3]
    files = compute_all_files(repo_root)
    for slug in ("yt-md", "vitools-meta"):
        readme = files[PurePosixPath("plugins", slug, "README.md")].decode("utf-8")
        assert f"/plugin install {slug} --marketplace Vidoxlabs/vitools" in readme


# ---------------------------------------------------------------------------
# marketplace_repo_slug + png helpers
# ---------------------------------------------------------------------------


def _catalog_with_repository(tmp_path: Path, repository: str):
    make_base(tmp_path)
    catalog_path = tmp_path / "catalog.toml"
    text = catalog_path.read_text(encoding="utf-8")
    catalog_path.write_text(
        text.replace('repository = "https://example.com/repo"', f'repository = "{repository}"'),
        encoding="utf-8",
    )
    return load_catalog(tmp_path)


def test_marketplace_repo_slug_github_https(tmp_path: Path) -> None:
    catalog = _catalog_with_repository(tmp_path, "https://github.com/Vidoxlabs/vitools")
    assert marketplace_repo_slug(catalog) == "Vidoxlabs/vitools"


def test_marketplace_repo_slug_strips_git_suffix(tmp_path: Path) -> None:
    catalog = _catalog_with_repository(tmp_path, "https://github.com/Vidoxlabs/vitools.git")
    assert marketplace_repo_slug(catalog) == "Vidoxlabs/vitools"


def test_marketplace_repo_slug_ssh_form(tmp_path: Path) -> None:
    catalog = _catalog_with_repository(tmp_path, "git@github.com:Vidoxlabs/vitools.git")
    assert marketplace_repo_slug(catalog) == "Vidoxlabs/vitools"


def test_marketplace_repo_slug_single_segment_uses_host(tmp_path: Path) -> None:
    catalog = _catalog_with_repository(tmp_path, "https://example.com/repo")
    assert marketplace_repo_slug(catalog) == "example.com/repo"


def test_marketplace_repo_slug_fallback(tmp_path: Path) -> None:
    catalog = _catalog_with_repository(tmp_path, "not a url at all")
    assert marketplace_repo_slug(catalog) == "ViTools Tests/vitools"


def test_png_dimensions_parses_ihdr_and_rejects_garbage() -> None:
    data = brand_tile_png_bytes(512, (1, 2, 3))
    assert png_dimensions(data) == (512, 512)
    assert png_dimensions(b"garbage") is None
    assert png_dimensions(PNG_MAGIC + b"\x00" * 10) is None


def test_parse_brand_color_variants() -> None:
    assert parse_brand_color("#FF0033") == (0xFF, 0x00, 0x33)
    assert parse_brand_color(None) == (0x1A, 0x73, 0xE8)
    assert parse_brand_color("red") == (0x1A, 0x73, 0xE8)
    assert parse_brand_color("#12345") == (0x1A, 0x73, 0xE8)


def test_brand_tile_png_is_deterministic() -> None:
    assert brand_tile_png_bytes(512, (1, 2, 3)) == brand_tile_png_bytes(512, (1, 2, 3))
    assert brand_tile_png_bytes(512, (1, 2, 3)) != brand_tile_png_bytes(512, (3, 2, 1))
