"""Keyframe extraction seams (round-4 M1, step 8 — optional module).

Provides injectable Protocol seams so tests run fully offline:

- :class:`FrameSource` — yields ``(timestamp_seconds, frame)`` pairs where a
  frame is 9x8 grayscale rawvideo bytes (72 bytes), the shape ffmpeg emits
  for ``scale=9:8 -pix_fmt gray``.
- :class:`KeyframeExtractor` — scene-change detection over a FrameSource.
- :class:`OcrEngine` — OCR text for a source at a timestamp.

The default extractor (:class:`DhashKeyframeExtractor`) computes a pure-Python
64-bit difference hash (dhash) per frame — bit set iff the left pixel is
brighter than its right neighbor, row-major, first comparison most
significant — and starts a new keyframe when the normalized Hamming distance
to the last keyframe's hash is strictly greater than ``scene_threshold``.

:func:`redact_secrets` scrubs known secret patterns (``sk-*``, ``ghp_*``,
``github_pat_*``, ``AKIA*``, ``AIZA*``, ``Bearer <token>``, PEM blocks) from
OCR text, replacing them with ``[REDACTED_SECRET]``.

:func:`require_ffmpeg` raises ``YT_MISSING_FFMPEG`` (exit 6) when ffmpeg is
not on PATH; the pipeline calls it fail-fast when ``extract_keyframes`` is
set. Module level is stdlib-only (correction 16 lazy-import compatible).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from yt_md.errors import YtMdError

#: dhash frame geometry: 9x8 grayscale pixels = 72 bytes, 64 horizontal
#: comparisons (8 rows x 8 adjacent pairs).
DHASH_WIDTH = 9
DHASH_HEIGHT = 8
DHASH_FRAME_BYTES = DHASH_WIDTH * DHASH_HEIGHT
DHASH_BITS = (DHASH_WIDTH - 1) * DHASH_HEIGHT

DEFAULT_SCENE_THRESHOLD = 0.30
DEFAULT_MAX_KEYFRAMES = 40
DEFAULT_FPS = 1.0
DEFAULT_TIMEOUT_SECONDS = 120.0

REDACTED_SECRET = "[REDACTED_SECRET]"


@dataclass(frozen=True)
class Keyframe:
    """One extracted keyframe."""

    timestamp_seconds: float
    dhash: int
    ocr_text: str = ""


class FrameSource(Protocol):
    """Seam yielding (timestamp_seconds, 9x8 grayscale frame bytes) pairs."""

    def frames(self, source: str) -> Iterator[tuple[float, bytes]]:
        """Yield frames for the media source."""
        ...


class KeyframeExtractor(Protocol):
    """Seam extracting scene-change keyframes from a media source."""

    def extract(self, source: str, *, scene_threshold: float, max_keyframes: int) -> list[Keyframe]:
        """Return up to max_keyframes keyframes for the source."""
        ...


class OcrEngine(Protocol):
    """Seam recognizing text in the frame at a timestamp."""

    def ocr(self, source: str, timestamp_seconds: float) -> str:
        """Return the raw (UNTRUSTED) OCR text for the frame."""
        ...


def dhash64(frame: bytes) -> int:
    """64-bit difference hash over one 9x8 grayscale frame.

    Bit set iff the left pixel is brighter than its right neighbor; rows are
    scanned top-to-bottom, comparisons left-to-right, and the first
    comparison is the most significant bit.
    """
    if len(frame) != DHASH_FRAME_BYTES:
        raise ValueError(
            f"dhash64 expects {DHASH_FRAME_BYTES} bytes (9x8 grayscale), got {len(frame)}"
        )
    hash_value = 0
    for row in range(DHASH_HEIGHT):
        base = row * DHASH_WIDTH
        for col in range(DHASH_WIDTH - 1):
            hash_value = (hash_value << 1) | (1 if frame[base + col] > frame[base + col + 1] else 0)
    return hash_value


def hamming_distance(first: int, second: int) -> int:
    """Number of differing bits between two 64-bit hashes."""
    return (first ^ second).bit_count()


class DhashKeyframeExtractor:
    """KeyframeExtractor over a FrameSource seam (pure-Python dhash)."""

    def __init__(self, frame_source: FrameSource) -> None:
        self._frame_source = frame_source

    def extract(
        self,
        source: str,
        *,
        scene_threshold: float = DEFAULT_SCENE_THRESHOLD,
        max_keyframes: int = DEFAULT_MAX_KEYFRAMES,
    ) -> list[Keyframe]:
        keyframes: list[Keyframe] = []
        previous_hash: int | None = None
        for timestamp, frame in self._frame_source.frames(source):
            current_hash = dhash64(frame)
            if previous_hash is None or (
                hamming_distance(previous_hash, current_hash) / DHASH_BITS > scene_threshold
            ):
                keyframes.append(Keyframe(timestamp_seconds=timestamp, dhash=current_hash))
                previous_hash = current_hash
                if len(keyframes) >= max_keyframes:
                    break
        return keyframes


def require_ffmpeg() -> str:
    """Return the ffmpeg path, or raise YT_MISSING_FFMPEG (exit 6)."""
    path = shutil.which("ffmpeg")
    if path is None:
        raise YtMdError.missing_ffmpeg(
            "ffmpeg is required for keyframe extraction (--keyframes) but was not found on PATH"
        )
    return path


class FfmpegFrameSource:
    """FrameSource seam decoding 9x8 grayscale rawvideo frames via ffmpeg.

    Runs ffmpeg as an argument-list subprocess with a timeout (never
    ``shell=True``) and chunks stdout into 72-byte frames; frame ``i`` gets
    timestamp ``i / fps``.
    """

    def __init__(
        self,
        *,
        fps: float = DEFAULT_FPS,
        ffmpeg_path: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._fps = fps
        self._ffmpeg = ffmpeg_path if ffmpeg_path is not None else require_ffmpeg()
        self._timeout_seconds = timeout_seconds

    def frames(self, source: str) -> Iterator[tuple[float, bytes]]:
        command = [
            self._ffmpeg,
            "-v",
            "error",
            "-i",
            source,
            "-vf",
            f"fps={self._fps},scale={DHASH_WIDTH}:{DHASH_HEIGHT}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=self._timeout_seconds,
            check=False,
        )
        if completed.returncode != 0:
            raise YtMdError.video_unavailable(
                f"ffmpeg could not decode {source!r} for keyframe extraction "
                f"(exit {completed.returncode})"
            )
        payload = completed.stdout
        for index in range(len(payload) // DHASH_FRAME_BYTES):
            start = index * DHASH_FRAME_BYTES
            yield index / self._fps, payload[start : start + DHASH_FRAME_BYTES]


# --- Secret redaction for OCR text ---------------------------------------------

_PEM_BLOCK_RE = re.compile(r"-----BEGIN [A-Z0-9 ]+-----.*?-----END [A-Z0-9 ]+-----", re.DOTALL)
_PEM_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]+-----")
_BEARER_RE = re.compile(r"\bBearer\s+\S+")
_SECRET_TOKEN_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]+"),
    re.compile(r"\bghp_[A-Za-z0-9]+"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]+"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIZA[0-9A-Za-z_-]+"),
)


def redact_secrets(text: str) -> str:
    """Replace known secret patterns with ``[REDACTED_SECRET]``.

    OCR text is untrusted and may contain credentials visible in a frame;
    every pattern here maps to ``[REDACTED_SECRET]`` (the Bearer scheme word
    is kept, its token is not). PEM blocks are matched first (multi-line),
    then a lone PEM header, then Bearer tokens, then the token patterns.
    """
    redacted = _PEM_BLOCK_RE.sub(REDACTED_SECRET, text)
    redacted = _PEM_HEADER_RE.sub(REDACTED_SECRET, redacted)
    redacted = _BEARER_RE.sub(f"Bearer {REDACTED_SECRET}", redacted)
    for pattern in _SECRET_TOKEN_RES:
        redacted = pattern.sub(REDACTED_SECRET, redacted)
    return redacted


def extract_keyframes(
    extractor: KeyframeExtractor,
    source: str,
    *,
    scene_threshold: float = DEFAULT_SCENE_THRESHOLD,
    max_keyframes: int = DEFAULT_MAX_KEYFRAMES,
    ocr_engine: OcrEngine | None = None,
    ocr_keyframes: bool = False,
) -> list[Keyframe]:
    """Extract keyframes via the seam, optionally OCR-ing each one.

    OCR text always passes through :func:`redact_secrets` before it is
    stored on the keyframe.
    """
    keyframes = extractor.extract(
        source, scene_threshold=scene_threshold, max_keyframes=max_keyframes
    )
    if not ocr_keyframes or ocr_engine is None:
        return keyframes
    return [
        Keyframe(
            timestamp_seconds=keyframe.timestamp_seconds,
            dhash=keyframe.dhash,
            ocr_text=redact_secrets(ocr_engine.ocr(source, keyframe.timestamp_seconds)),
        )
        for keyframe in keyframes
    ]
