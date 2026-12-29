"""Tests for the Visceral Part A2 Option 3 visuals, guide, and manifest entries.

Validates the four dual-theme SVG files under ``site/visuals/visceral/``
(geometry parity, accessibility attributes, forbidden constructs, privacy),
the site guide ``site/guides/visceral.md`` (frontmatter, public copy bar,
privacy, visual references), the removal of the ``[tools.visceral]`` opt-out
in ``site/export.toml``, and the matching ``site/visuals/manifest.json``
entries (exact SHA-256, byte size, dimensions, key set).
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import tomllib
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
VISUALS_DIR = REPO_ROOT / "site" / "visuals" / "visceral"
MANIFEST_PATH = REPO_ROOT / "site" / "visuals" / "manifest.json"
GUIDE_PATH = REPO_ROOT / "site" / "guides" / "visceral.md"
EXPORT_TOML_PATH = REPO_ROOT / "site" / "export.toml"
ASSETS_DIR = REPO_ROOT / "packages" / "visceral" / "assets"

SVG_FILES = (
    "cover-dark.svg",
    "cover-light.svg",
    "how-it-works-dark.svg",
    "how-it-works-light.svg",
)
PNG_FILES = ("logo.png", "logo-antigravity.png")

SVG_NS = "{http://www.w3.org/2000/svg}"

# Option 3 tokens (site/STYLE.md).
DARK_TOKENS = {
    "canvas": "#080A10",
    "plate": "#10121A",
    "card": "#181A23",
    "ink": "#F2F3F8",
    "muted": "#AEB1BA",
    "border": "#656876",
    "accent": "#7F49EC",
}
LIGHT_TOKENS = {
    "canvas": "#F3F4F9",
    "plate": "#FFFFFF",
    "card": "#F3F4F9",
    "ink": "#10121B",
    "muted": "#41434E",
    "border": "#7D808B",
    "accent": "#6519CE",
}
STRIPE_BARS = ("#8B5CF6", "#B4A7F2", "#D92B3A", "#F0A020", "#E13D9E")
LIGHT_CHIP = "#121214"

MANIFEST_KEYS = frozenset(
    {
        "alt",
        "date",
        "height",
        "how_made",
        "path",
        "sha256",
        "size_bytes",
        "theme",
        "tool",
        "type",
        "width",
    }
)

# Privacy: forbidden strings in any visual file or guide.
FORBIDDEN_PATTERNS = (
    re.compile(r"/Users/", re.IGNORECASE),
    re.compile(r"/home/", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # email
    re.compile(r"viotic", re.IGNORECASE),
)

# Public copy bar for guides (mirrors vitools_core.site_export, Part A1).
EM_DASH = "—"  # U+2014 em-dash, banned in guides by the public copy bar
BANNED_CLICHE_RE = re.compile(
    r"\b(?:seamless|robust|empower\w*|leverage\w*|unlock\w*|cutting-edge"
    r"|revolutionary|synergistic)\b",
    re.IGNORECASE,
)

GUIDE_VISUALS = [
    "visceral/cover-dark.svg",
    "visceral/cover-light.svg",
    "visceral/how-it-works-dark.svg",
    "visceral/how-it-works-light.svg",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_svg(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _png_chunks(data: bytes) -> list[str]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    chunks: list[str] = []
    off = 8
    while off < len(data):
        length = struct.unpack(">I", data[off : off + 4])[0]
        ctype = data[off + 4 : off + 8].decode("ascii")
        chunks.append(ctype)
        off += 12 + length
    return chunks


def _png_ihdr(data: bytes) -> tuple[int, int, int, int]:
    width, height = struct.unpack(">II", data[16:24])
    bit_depth = data[24]
    color_type = data[25]
    return (width, height, bit_depth, color_type)


def _png_raw(data: bytes) -> bytes:
    """Decompress the IDAT payload (filter-0 RGBA scanlines)."""
    off = 8
    idat = b""
    while off < len(data):
        length = struct.unpack(">I", data[off : off + 4])[0]
        if data[off + 4 : off + 8] == b"IDAT":
            idat += data[off + 8 : off + 8 + length]
        off += 12 + length
    return zlib.decompress(idat)


def _geometry_signature(root: ET.Element) -> dict[str, object]:
    """Extract every geometry-defining attribute for parity comparison.

    Title/desc text content is excluded (it legitimately differs between
    dark and light variants — "dark theme" vs "light theme"). The light-mode
    ``#121214`` five-bar chip rect (x=-8, y=-6, w=168, h=17, rx=4) is also
    excluded: STYLE.md explicitly permits it as the single structural
    difference between dark and light variants ("Only fills, strokes, and
    the light-mode #121214 five-bar chip differ").
    """
    sig: dict[str, object] = {
        "viewBox": root.get("viewBox"),
        "width": root.get("width"),
        "height": root.get("height"),
    }
    elements: list[tuple[str, dict[str, str]]] = []
    for el in root.iter():
        tag = el.tag.replace(SVG_NS, "")
        if tag in ("title", "desc"):
            continue  # text differs between themes by design
        attrs = {
            k: v
            for k, v in el.attrib.items()
            if k
            in (
                "x",
                "y",
                "x1",
                "y1",
                "x2",
                "y2",
                "cx",
                "cy",
                "r",
                "rx",
                "ry",
                "width",
                "height",
                "points",
                "d",
                "transform",
                "font-size",
                "text-anchor",
                "stroke-width",
                "letter-spacing",
                "font-weight",
            )
        }
        # Skip the light-mode #121214 chip behind the five-bar stripe.
        if (
            tag == "rect"
            and attrs.get("x") == "-8"
            and attrs.get("y") == "-6"
            and attrs.get("width") == "168"
            and attrs.get("height") == "17"
            and attrs.get("rx") == "4"
        ):
            continue
        text = (el.text or "").strip()
        elements.append((tag, {**attrs, "_text": text}))
    sig["elements"] = elements
    return sig


def _load_manifest() -> dict[str, object]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _guide_frontmatter(text: str) -> dict[str, object]:
    """Minimal stdlib parse of the guide YAML frontmatter (flat keys + one list)."""
    lines = text.splitlines()
    assert lines and lines[0].rstrip() == "---", "guide must open with '---'"
    closing = next((idx for idx in range(1, len(lines)) if lines[idx].rstrip() == "---"), -1)
    assert closing > 0, "guide frontmatter missing closing '---'"
    data: dict[str, object] = {}
    current_list: str | None = None
    for line in lines[1:closing]:
        if not line.strip():
            continue
        if line.startswith("  - ") and current_list is not None:
            items = data.setdefault(current_list, [])
            assert isinstance(items, list)
            items.append(line.strip()[2:].strip())
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value:
            data[key] = value
            current_list = None
        else:
            data[key] = []
            current_list = key
    return data


# ---------------------------------------------------------------------------
# SVG file existence
# ---------------------------------------------------------------------------


def test_svg_files_exist() -> None:
    """All four dual-theme SVG files exist under site/visuals/visceral/."""
    for name in SVG_FILES:
        path = VISUALS_DIR / name
        assert path.is_file(), f"missing visual: {path}"


def test_png_files_exist() -> None:
    """Both plugin icon PNGs exist under packages/visceral/assets/."""
    for name in PNG_FILES:
        path = ASSETS_DIR / name
        assert path.is_file(), f"missing icon: {path}"


# ---------------------------------------------------------------------------
# Dual-theme geometry parity
# ---------------------------------------------------------------------------


def test_cover_dual_theme_parity() -> None:
    """cover-dark.svg and cover-light.svg share identical geometry."""
    dark = _geometry_signature(_parse_svg(VISUALS_DIR / "cover-dark.svg"))
    light = _geometry_signature(_parse_svg(VISUALS_DIR / "cover-light.svg"))
    assert dark == light, "cover dark/light geometry differs"


def test_how_it_works_dual_theme_parity() -> None:
    """how-it-works-dark.svg and how-it-works-light.svg share identical geometry."""
    dark = _geometry_signature(_parse_svg(VISUALS_DIR / "how-it-works-dark.svg"))
    light = _geometry_signature(_parse_svg(VISUALS_DIR / "how-it-works-light.svg"))
    assert dark == light, "how-it-works dark/light geometry differs"


def test_cover_dimensions() -> None:
    """Cover SVGs are 1280x720."""
    for name in ("cover-dark.svg", "cover-light.svg"):
        root = _parse_svg(VISUALS_DIR / name)
        assert root.get("viewBox") == "0 0 1280 720"
        assert root.get("width") == "1280"
        assert root.get("height") == "720"


def test_how_it_works_dimensions() -> None:
    """How-it-works SVGs are 1120x340."""
    for name in ("how-it-works-dark.svg", "how-it-works-light.svg"):
        root = _parse_svg(VISUALS_DIR / name)
        assert root.get("viewBox") == "0 0 1120 340"
        assert root.get("width") == "1120"
        assert root.get("height") == "340"


# ---------------------------------------------------------------------------
# Accessibility attributes
# ---------------------------------------------------------------------------


def test_svg_accessibility_attributes() -> None:
    """Every SVG has role=img, aria-labelledby, non-empty title and desc."""
    for name in SVG_FILES:
        path = VISUALS_DIR / name
        root = _parse_svg(path)
        assert root.get("role") == "img", f"{name}: missing role=img"
        labelledby = root.get("aria-labelledby")
        assert labelledby, f"{name}: missing aria-labelledby"
        ids = labelledby.split()
        assert len(ids) >= 2, f"{name}: aria-labelledby must reference title+desc"
        title = root.find(f"{SVG_NS}title")
        desc = root.find(f"{SVG_NS}desc")
        assert title is not None and (title.text or "").strip(), f"{name}: empty <title>"
        assert desc is not None and (desc.text or "").strip(), f"{name}: empty <desc>"
        assert title.get("id") in ids, f"{name}: title id not in aria-labelledby"
        assert desc.get("id") in ids, f"{name}: desc id not in aria-labelledby"


def test_svg_forced_colors_block() -> None:
    """Every SVG includes a @media (forced-colors: active) block."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        assert "@media (forced-colors: active)" in text, f"{name}: missing forced-colors block"


# ---------------------------------------------------------------------------
# Forbidden constructs
# ---------------------------------------------------------------------------


def test_svg_no_forbidden_constructs() -> None:
    """No <script>, inline on*= handlers, or external URLs in any SVG."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        lower = text.lower()
        assert "<script" not in lower, f"{name}: contains <script>"
        assert not re.search(r"\son[a-z]+\s*=", lower), f"{name}: contains inline on*= handler"
        # External URLs: http:// or https:// references (xmlns is the only allowed http).
        urls = re.findall(r'https?://[^\s"\'<>]+', text)
        for url in urls:
            assert url == "http://www.w3.org/2000/svg", f"{name}: external URL {url}"


def test_svg_no_forbidden_design_patterns() -> None:
    """No gradients, glow filters, or step-counter numbers in any SVG."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        lower = text.lower()
        assert "lineargradient" not in lower, f"{name}: contains gradient"
        assert "radialgradient" not in lower, f"{name}: contains gradient"
        assert "<filter" not in lower, f"{name}: contains filter (glow)"
        assert "feGaussianBlur".lower() not in lower, f"{name}: contains blur"
        # Step counters like >01< or >02< in text elements.
        assert not re.search(r">\s*0[1-9]\s*<", text), f"{name}: contains step counter"


def test_svg_xml_escaped_ampersands() -> None:
    """Raw & characters are XML-escaped as &amp; in text content."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        body = re.sub(r"<\?xml[^>]*\?>", "", text)
        raw_amp = re.findall(r"&(?!amp;|lt;|gt;|quot;|apos;|#)", body)
        assert not raw_amp, f"{name}: raw & character found (must be &amp;)"


# ---------------------------------------------------------------------------
# Option 3 tokens
# ---------------------------------------------------------------------------


def test_dark_svg_uses_dark_tokens() -> None:
    """Dark SVGs use the Dark Nocturne token palette."""
    for name in ("cover-dark.svg", "how-it-works-dark.svg"):
        text = _read(VISUALS_DIR / name).upper()
        assert DARK_TOKENS["canvas"].upper() in text, f"{name}: missing canvas token"
        assert DARK_TOKENS["plate"].upper() in text, f"{name}: missing plate token"
        assert DARK_TOKENS["ink"].upper() in text, f"{name}: missing ink token"
        assert DARK_TOKENS["accent"].upper() in text, f"{name}: missing accent token"


def test_light_svg_uses_light_tokens() -> None:
    """Light SVGs use the Light Editorial Daylight token palette."""
    for name in ("cover-light.svg", "how-it-works-light.svg"):
        text = _read(VISUALS_DIR / name).upper()
        assert LIGHT_TOKENS["canvas"].upper() in text, f"{name}: missing canvas token"
        assert LIGHT_TOKENS["plate"].upper() in text, f"{name}: missing plate token"
        assert LIGHT_TOKENS["ink"].upper() in text, f"{name}: missing ink token"
        assert LIGHT_TOKENS["accent"].upper() in text, f"{name}: missing accent token"


def test_five_bar_stripe_present() -> None:
    """Cover SVGs include the five-bar stripe in official order.

    The how-it-works diagram pair follows the reference pattern (vitools,
    yt-md, crucible) and omits the stripe — it appears on covers and banners
    only.
    """
    for name in ("cover-dark.svg", "cover-light.svg"):
        text = _read(VISUALS_DIR / name).upper()
        for bar in STRIPE_BARS:
            assert bar.upper() in text, f"{name}: missing stripe bar {bar}"


def test_light_svg_has_dark_chip_behind_stripe() -> None:
    """The light cover seats the five-bar stripe on a #121214 rounded chip."""
    text = _read(VISUALS_DIR / "cover-light.svg").upper()
    assert LIGHT_CHIP.upper() in text, "cover-light.svg: missing #121214 chip behind stripe"


# ---------------------------------------------------------------------------
# Content sanity
# ---------------------------------------------------------------------------


def test_cover_names_the_tool() -> None:
    """Cover SVGs render the tool name as their title text."""
    for name in ("cover-dark.svg", "cover-light.svg"):
        root = _parse_svg(VISUALS_DIR / name)
        texts = [(el.text or "").strip() for el in root.iter(f"{SVG_NS}text")]
        assert "Visceral" in texts, f"{name}: missing 'Visceral' title text"


def test_pipeline_uses_real_stage_names() -> None:
    """How-it-works SVGs use the real visceral stage names."""
    for name in ("how-it-works-dark.svg", "how-it-works-light.svg"):
        root = _parse_svg(VISUALS_DIR / name)
        texts = [(el.text or "").strip() for el in root.iter(f"{SVG_NS}text")]
        joined = " ".join(texts)
        for stage in ("Recon", "Plan", "Claim", "Run", "Verify", "Learn"):
            assert stage in joined, f"{name}: missing stage name {stage!r}"


# ---------------------------------------------------------------------------
# Privacy scan
# ---------------------------------------------------------------------------


def test_no_forbidden_strings_in_visuals() -> None:
    """No home paths, emails, or machine names in any visual file."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        for pattern in FORBIDDEN_PATTERNS:
            match = pattern.search(text)
            assert match is None, f"{name}: forbidden string {match.group(0)!r}"


# ---------------------------------------------------------------------------
# PNG icon conformance (Option 3 Nocturne plate, docs/adding-tool-visuals.md 4)
# ---------------------------------------------------------------------------


def test_png_chunk_purity() -> None:
    """Icon PNGs carry only IHDR, IDAT, IEND — zero metadata chunks."""
    for name in PNG_FILES:
        chunks = _png_chunks((ASSETS_DIR / name).read_bytes())
        extra = set(chunks) - {"IHDR", "IDAT", "IEND"}
        assert not extra, f"{name}: unexpected chunks {extra}"


def test_logo_png_dimensions_and_mode() -> None:
    """logo.png is a 512x512 8-bit RGBA (color type 6) PNG."""
    data = (ASSETS_DIR / "logo.png").read_bytes()
    width, height, bit_depth, color_type = _png_ihdr(data)
    assert (width, height) == (512, 512), f"logo.png is {width}x{height}"
    assert bit_depth == 8, f"logo.png bit depth {bit_depth}"
    assert color_type == 6, f"logo.png color type {color_type} (expected 6=RGBA)"


def test_logo_antigravity_png_dimensions_and_mode() -> None:
    """logo-antigravity.png is a 512x512 8-bit RGBA PNG."""
    data = (ASSETS_DIR / "logo-antigravity.png").read_bytes()
    width, height, bit_depth, color_type = _png_ihdr(data)
    assert (width, height) == (512, 512), f"logo-antigravity.png is {width}x{height}"
    assert bit_depth == 8
    assert color_type == 6


def test_logo_png_size_under_100kb() -> None:
    """logo.png is under 100 KB."""
    size = (ASSETS_DIR / "logo.png").stat().st_size
    assert size < 100 * 1024, f"logo.png is {size} bytes (>= 100 KB)"


def test_logo_antigravity_png_size_under_100kb() -> None:
    """logo-antigravity.png is under 100 KB."""
    size = (ASSETS_DIR / "logo-antigravity.png").stat().st_size
    assert size < 100 * 1024, f"logo-antigravity.png is {size} bytes (>= 100 KB)"


def test_logo_png_opaque() -> None:
    """logo.png is fully opaque (no transparent pixels)."""
    raw = _png_raw((ASSETS_DIR / "logo.png").read_bytes())
    stride = 1 + 512 * 4
    for y in range(512):
        row = raw[y * stride : (y + 1) * stride]
        for x in range(512):
            alpha = row[1 + x * 4 + 3]
            assert alpha == 255, f"logo.png pixel ({x},{y}) has alpha={alpha} (not opaque)"


def test_logo_antigravity_has_transparent_margin() -> None:
    """logo-antigravity.png has a ~10% transparent margin on all four sides."""
    raw = _png_raw((ASSETS_DIR / "logo-antigravity.png").read_bytes())
    stride = 1 + 512 * 4

    def alpha_at(x: int, y: int) -> int:
        row = raw[y * stride : (y + 1) * stride]
        return row[1 + x * 4 + 3]

    # ~10% margin = ~51px. Check corners are transparent.
    for x, y in ((0, 0), (511, 0), (0, 511), (511, 511), (25, 25), (486, 486)):
        assert alpha_at(x, y) == 0, f"corner ({x},{y}) not transparent"
    # Center must be opaque.
    assert alpha_at(256, 256) == 255, "center not opaque"


# ---------------------------------------------------------------------------
# Manifest entries
# ---------------------------------------------------------------------------


def test_manifest_is_valid_json() -> None:
    """site/visuals/manifest.json parses as valid JSON."""
    manifest = _load_manifest()
    assert "visuals" in manifest
    assert isinstance(manifest["visuals"], list)


def test_manifest_has_visceral_entries() -> None:
    """Every file under site/visuals/visceral/ has a manifest entry."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    for name in SVG_FILES:
        rel = f"visceral/{name}"
        assert rel in entries, f"manifest missing entry for {rel}"


def test_manifest_entry_key_set() -> None:
    """Visceral manifest entries use the exact documented key set."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "visceral":
            assert set(entry.keys()) == MANIFEST_KEYS, (
                f"entry {entry.get('path')}: keys {set(entry.keys())} != {MANIFEST_KEYS}"
            )


def test_manifest_entry_hashes_and_sizes() -> None:
    """Manifest SHA-256 and size_bytes match the actual files."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    for name in SVG_FILES:
        rel = f"visceral/{name}"
        path = VISUALS_DIR / name
        entry = entries[rel]
        assert entry["sha256"] == _sha256(path), f"{rel}: sha256 mismatch"
        assert entry["size_bytes"] == path.stat().st_size, f"{rel}: size_bytes mismatch"


def test_manifest_entry_dimensions() -> None:
    """Manifest width/height match the SVG dimensions."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    expected = {
        "visceral/cover-dark.svg": (1280, 720),
        "visceral/cover-light.svg": (1280, 720),
        "visceral/how-it-works-dark.svg": (1120, 340),
        "visceral/how-it-works-light.svg": (1120, 340),
    }
    for rel, (w, h) in expected.items():
        entry = entries[rel]
        assert entry["width"] == w, f"{rel}: width {entry['width']} != {w}"
        assert entry["height"] == h, f"{rel}: height {entry['height']} != {h}"


def test_manifest_entry_themes_and_types() -> None:
    """Manifest entries have correct theme, type, tool, and how_made."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    expected = {
        "visceral/cover-dark.svg": ("dark", "cover"),
        "visceral/cover-light.svg": ("light", "cover"),
        "visceral/how-it-works-dark.svg": ("dark", "diagram"),
        "visceral/how-it-works-light.svg": ("light", "diagram"),
    }
    for rel, (theme, vtype) in expected.items():
        entry = entries[rel]
        assert entry["theme"] == theme, f"{rel}: theme {entry['theme']} != {theme}"
        assert entry["type"] == vtype, f"{rel}: type {entry['type']} != {vtype}"
        assert entry["tool"] == "visceral", f"{rel}: tool {entry['tool']}"
        assert entry["how_made"] == "hand-written-svg", f"{rel}: how_made {entry['how_made']}"


def test_manifest_entry_alt_non_empty() -> None:
    """Every visceral manifest entry has non-empty alt text."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "visceral":
            assert entry["alt"].strip(), f"{entry['path']}: empty alt"


def test_manifest_entry_date() -> None:
    """Visceral manifest entries are dated 2026-12-28."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "visceral":
            assert entry["date"] == "2026-12-28", f"{entry['path']}: date {entry['date']}"


def test_manifest_total_entry_count() -> None:
    """The manifest holds 24 entries after the visceral addition (20 + 4)."""
    manifest = _load_manifest()
    assert len(manifest["visuals"]) == 24, f"manifest has {len(manifest['visuals'])} entries"


def test_existing_manifest_entries_intact() -> None:
    """Pre-existing (vitools, yt-md, crucible) manifest entries are unchanged."""
    manifest = _load_manifest()
    paths = {e["path"] for e in manifest["visuals"]}
    for expected_path in (
        "vitools/banner-dark.svg",
        "vitools/cover-dark.svg",
        "yt-md/cover-dark.svg",
        "yt-md/how-it-works-light.svg",
        "crucible/cover-dark.svg",
        "crucible/how-it-works-light.svg",
    ):
        assert expected_path in paths, f"existing entry {expected_path} missing"


# ---------------------------------------------------------------------------
# Site guide
# ---------------------------------------------------------------------------


def test_guide_exists() -> None:
    """site/guides/visceral.md exists (the export opt-out is removed)."""
    assert GUIDE_PATH.is_file(), f"missing guide: {GUIDE_PATH}"


def test_guide_frontmatter() -> None:
    """Guide frontmatter has the required keys and the four visual paths."""
    text = _read(GUIDE_PATH)
    data = _guide_frontmatter(text)
    for key in ("title", "summary", "status", "reading_time", "visuals"):
        assert key in data, f"frontmatter missing {key!r}"
    for key in ("title", "summary", "status", "reading_time"):
        value = data[key]
        assert isinstance(value, str) and value.strip(), f"frontmatter {key!r} empty"
    assert "\n" not in str(data["summary"]), "summary must be single-line"
    visuals = data["visuals"]
    assert isinstance(visuals, list), "visuals must be a list"
    assert visuals == GUIDE_VISUALS, f"visuals {visuals} != {GUIDE_VISUALS}"


def test_guide_copy_bar() -> None:
    """Guide contains zero em-dashes and zero banned marketing cliches."""
    text = _read(GUIDE_PATH)
    assert EM_DASH not in text, "guide contains an em-dash (U+2014)"
    cliche = BANNED_CLICHE_RE.search(text)
    assert cliche is None, f"guide contains banned cliche {cliche.group(0)!r}"


def test_guide_privacy_scan() -> None:
    """Guide contains no home paths, emails, or machine names."""
    text = _read(GUIDE_PATH)
    for pattern in FORBIDDEN_PATTERNS:
        match = pattern.search(text)
        assert match is None, f"guide: forbidden string {match.group(0)!r}"


def test_guide_references_existing_visuals() -> None:
    """Every guide visual path exists on disk and in the manifest."""
    manifest = _load_manifest()
    entries = {e["path"] for e in manifest["visuals"]}
    text = _read(GUIDE_PATH)
    data = _guide_frontmatter(text)
    visuals = data["visuals"]
    assert isinstance(visuals, list)
    for rel in visuals:
        assert (REPO_ROOT / "site" / "visuals" / rel).is_file(), f"missing visual {rel}"
        assert rel in entries, f"visual {rel} missing from manifest"


# ---------------------------------------------------------------------------
# Export config
# ---------------------------------------------------------------------------


def test_export_toml_parses() -> None:
    """site/export.toml parses as valid TOML."""
    with EXPORT_TOML_PATH.open("rb") as handle:
        config = tomllib.load(handle)
    assert "files" in config


def test_export_toml_has_no_visceral_opt_out() -> None:
    """The [tools.visceral] site=false opt-out block is removed."""
    with EXPORT_TOML_PATH.open("rb") as handle:
        config = tomllib.load(handle)
    tools = config.get("tools", {})
    assert "visceral" not in tools, "site/export.toml still opts visceral out of the export"
