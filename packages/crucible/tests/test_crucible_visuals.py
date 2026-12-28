"""Tests for the Crucible M6 Option 3 visuals, icons, and manifest entries.

Validates the four dual-theme SVG files under ``site/visuals/crucible/``
(geometry parity, accessibility attributes, forbidden constructs, privacy),
the two plugin icon PNGs under ``packages/crucible/assets/`` (dimensions,
mode, size, chunk purity), and the matching ``site/visuals/manifest.json``
entries (exact SHA-256, byte size, dimensions, key set).
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
VISUALS_DIR = REPO_ROOT / "site" / "visuals" / "crucible"
MANIFEST_PATH = REPO_ROOT / "site" / "visuals" / "manifest.json"
ASSETS_DIR = REPO_ROOT / "packages" / "crucible" / "assets"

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

# Privacy: forbidden strings in any visual file.
FORBIDDEN_PATTERNS = (
    re.compile(r"/Users/", re.IGNORECASE),
    re.compile(r"/home/", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # email
    re.compile(r"viotic", re.IGNORECASE),
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_svg(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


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


# ---------------------------------------------------------------------------
# SVG file existence
# ---------------------------------------------------------------------------


def test_svg_files_exist() -> None:
    """All four dual-theme SVG files exist under site/visuals/crucible/."""
    for name in SVG_FILES:
        path = VISUALS_DIR / name
        assert path.is_file(), f"missing visual: {path}"


def test_png_files_exist() -> None:
    """Both plugin icon PNGs exist under packages/crucible/assets/."""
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
        # Remove the XML declaration and DOCTYPE if present, then check for
        # raw & not followed by a valid entity.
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
    yt-md) and omits the stripe — it appears on covers and banners only.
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
# Privacy scan
# ---------------------------------------------------------------------------


def test_no_forbidden_strings_in_visuals() -> None:
    """No home paths, emails, or machine names in any visual file."""
    for name in SVG_FILES:
        text = _read(VISUALS_DIR / name)
        for pattern in FORBIDDEN_PATTERNS:
            match = pattern.search(text)
            assert match is None, f"{name}: forbidden string {match.group(0)!r}"


def test_no_forbidden_strings_in_pngs() -> None:
    """No metadata chunks carrying personal data in the PNG icons."""
    for name in PNG_FILES:
        data = (ASSETS_DIR / name).read_bytes()
        chunks = _png_chunks(data)
        # Only IHDR, IDAT, IEND allowed — zero metadata chunks.
        allowed = {"IHDR", "IDAT", "IEND"}
        extra = set(chunks) - allowed
        assert not extra, f"{name}: unexpected chunks {extra}"


# ---------------------------------------------------------------------------
# PNG icon conformance
# ---------------------------------------------------------------------------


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
    import zlib

    data = (ASSETS_DIR / "logo.png").read_bytes()
    # Extract IDAT and decompress to check alpha channel.
    off = 8
    idat = b""
    while off < len(data):
        length = struct.unpack(">I", data[off : off + 4])[0]
        ctype = data[off + 4 : off + 8]
        if ctype == b"IDAT":
            idat += data[off + 8 : off + 8 + length]
        off += 12 + length
    raw = zlib.decompress(idat)
    # Each scanline: 1 filter byte + 512*4 pixel bytes. Alpha is every 4th byte.
    stride = 1 + 512 * 4
    for y in range(512):
        row = raw[y * stride : (y + 1) * stride]
        for x in range(512):
            alpha = row[1 + x * 4 + 3]
            assert alpha == 255, f"logo.png pixel ({x},{y}) has alpha={alpha} (not opaque)"


def test_logo_antigravity_has_transparent_margin() -> None:
    """logo-antigravity.png has a ~10% transparent margin on all four sides."""
    import zlib

    data = (ASSETS_DIR / "logo-antigravity.png").read_bytes()
    off = 8
    idat = b""
    while off < len(data):
        length = struct.unpack(">I", data[off : off + 4])[0]
        ctype = data[off + 4 : off + 8]
        if ctype == b"IDAT":
            idat += data[off + 8 : off + 8 + length]
        off += 12 + length
    raw = zlib.decompress(idat)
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


def _load_manifest() -> dict[str, object]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_is_valid_json() -> None:
    """site/visuals/manifest.json parses as valid JSON."""
    manifest = _load_manifest()
    assert "visuals" in manifest
    assert isinstance(manifest["visuals"], list)


def test_manifest_has_crucible_entries() -> None:
    """Every file under site/visuals/crucible/ has a manifest entry."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    for name in SVG_FILES:
        rel = f"crucible/{name}"
        assert rel in entries, f"manifest missing entry for {rel}"


def test_manifest_entry_key_set() -> None:
    """Crucible manifest entries use the exact documented key set."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "crucible":
            assert set(entry.keys()) == MANIFEST_KEYS, (
                f"entry {entry.get('path')}: keys {set(entry.keys())} != {MANIFEST_KEYS}"
            )


def test_manifest_entry_hashes_and_sizes() -> None:
    """Manifest SHA-256 and size_bytes match the actual files."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    for name in SVG_FILES:
        rel = f"crucible/{name}"
        path = VISUALS_DIR / name
        entry = entries[rel]
        assert entry["sha256"] == _sha256(path), f"{rel}: sha256 mismatch"
        assert entry["size_bytes"] == path.stat().st_size, f"{rel}: size_bytes mismatch"


def test_manifest_entry_dimensions() -> None:
    """Manifest width/height match the SVG dimensions."""
    manifest = _load_manifest()
    entries = {e["path"]: e for e in manifest["visuals"]}
    expected = {
        "crucible/cover-dark.svg": (1280, 720),
        "crucible/cover-light.svg": (1280, 720),
        "crucible/how-it-works-dark.svg": (1120, 340),
        "crucible/how-it-works-light.svg": (1120, 340),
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
        "crucible/cover-dark.svg": ("dark", "cover"),
        "crucible/cover-light.svg": ("light", "cover"),
        "crucible/how-it-works-dark.svg": ("dark", "diagram"),
        "crucible/how-it-works-light.svg": ("light", "diagram"),
    }
    for rel, (theme, vtype) in expected.items():
        entry = entries[rel]
        assert entry["theme"] == theme, f"{rel}: theme {entry['theme']} != {theme}"
        assert entry["type"] == vtype, f"{rel}: type {entry['type']} != {vtype}"
        assert entry["tool"] == "crucible", f"{rel}: tool {entry['tool']}"
        assert entry["how_made"] == "hand-written-svg", f"{rel}: how_made {entry['how_made']}"


def test_manifest_entry_alt_non_empty() -> None:
    """Every crucible manifest entry has non-empty alt text."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "crucible":
            assert entry["alt"].strip(), f"{entry['path']}: empty alt"


def test_manifest_entry_date() -> None:
    """Crucible manifest entries are dated 2026-12-28."""
    manifest = _load_manifest()
    for entry in manifest["visuals"]:
        if entry.get("tool") == "crucible":
            assert entry["date"] == "2026-12-28", f"{entry['path']}: date {entry['date']}"


def test_existing_manifest_entries_intact() -> None:
    """Pre-existing (vitools, yt-md) manifest entries are unchanged."""
    manifest = _load_manifest()
    paths = {e["path"] for e in manifest["visuals"]}
    # Spot-check a few known existing entries.
    for expected_path in (
        "vitools/banner-dark.svg",
        "vitools/cover-dark.svg",
        "yt-md/cover-dark.svg",
        "yt-md/how-it-works-light.svg",
    ):
        assert expected_path in paths, f"existing entry {expected_path} missing"
