"""Pure-stdlib PNG helpers (no imaging dependency).

The RGBA encoder was moved here from ``scaffold.py`` in round-2 M3 so the
generator can emit plugin icons without importing :mod:`vitools_core.scaffold`
(which already imports :mod:`vitools_core.generator` — a module-level import
the other way would be circular). Recorded in docs/decisions.md.

Everything here is deterministic: same inputs -> same bytes, no timestamps.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Callable

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
"""The 8-byte PNG signature every PNG file starts with."""

MAX_ICON_BYTES = 2 * 1024 * 1024
"""Client icon size limit: under 2 MB (Claude Code plugin directory rule)."""

MIN_ICON_SIDE = 512
MAX_ICON_SIDE = 2048
"""Client icon dimension limits: 512-2048 px on each side, square."""

DEFAULT_BRAND_RGB: tuple[int, int, int] = (0x1A, 0x73, 0xE8)
"""Fallback brand color for generated placeholder icons (#1A73E8)."""


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def encode_png_rgba(
    width: int,
    height: int,
    pixel: Callable[[int, int], tuple[int, int, int, int]],
) -> bytes:
    """Encode an RGBA PNG (8-bit, color type 6, filter 0) using only stdlib."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0 (None) per scanline
        for x in range(width):
            raw.extend(pixel(x, y))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_MAGIC
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Return ``(width, height)`` parsed from the IHDR chunk, or None if not a PNG.

    Only the signature and the IHDR header are read; the pixel data is not
    decoded. Returns None when the magic bytes are wrong or the header is
    truncated.
    """
    if len(data) < 33 or not data.startswith(PNG_MAGIC):
        return None
    if data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return (width, height)


def parse_brand_color(value: str | None) -> tuple[int, int, int]:
    """Parse a ``#RRGGBB`` brand color; fall back to :data:`DEFAULT_BRAND_RGB`.

    Manifest schemas pattern-check ``brand_color``, so an invalid value here
    means the manifest bypassed validation; the fallback keeps generation
    total and deterministic instead of crashing on a display field.
    """
    if value is None:
        return DEFAULT_BRAND_RGB
    text = value.strip()
    if len(text) == 7 and text.startswith("#"):
        try:
            return (int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))
        except ValueError:
            pass
    return DEFAULT_BRAND_RGB


def brand_tile_pixel(
    size: int, rgb: tuple[int, int, int]
) -> Callable[[int, int], tuple[int, int, int, int]]:
    """The brand tile design: brand-color field with a centered white square."""
    inset = size // 4

    def pixel(x: int, y: int) -> tuple[int, int, int, int]:
        if inset <= x < size - inset and inset <= y < size - inset:
            return (255, 255, 255, 255)
        return (*rgb, 255)

    return pixel


def brand_tile_png_bytes(size: int, rgb: tuple[int, int, int]) -> bytes:
    """A square opaque brand-tile PNG (the placeholder icon design)."""
    return encode_png_rgba(size, size, brand_tile_pixel(size, rgb))
