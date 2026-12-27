"""Tier 2 media handling via yt-dlp (RFC Section 4.2, Stages 1 and 3).

- Non-downloading metadata via ``YoutubeDL({skip_download, quiet,
  no_warnings})`` + ``sanitize_info()``.
- JS runtime probing across (deno, node, qjs, bun) with explicit
  ``js_runtimes`` configuration for yt-dlp-ejs.
- Ephemeral 16 kHz mono WAV extraction inside a
  ``tempfile.TemporaryDirectory(prefix="yt_md_")`` that is guaranteed to be
  unlinked on context exit, even when ASR crashes.

yt-dlp is imported lazily inside the methods that need it (correction 16).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Protocol

from yt_md.errors import YtMdError
from yt_md.models import Chapter, VideoMetadata
from yt_md.urls import canonical_url

#: (binary name on PATH, yt-dlp js_runtimes key) pairs, in probe order.
JS_RUNTIME_BINARIES: tuple[tuple[str, str], ...] = (
    ("deno", "deno"),
    ("node", "node"),
    ("qjs", "quickjs"),
    ("bun", "bun"),
)

FFMPEG_TIMEOUT_SECONDS = 300
DOWNLOAD_TIMEOUT_SECONDS = 600

#: Placeholder upload date when metadata cannot determine one (schema-valid).
UNKNOWN_UPLOAD_DATE = "1970-01-01"


class MediaExtractor(Protocol):
    """Seam for metadata + ephemeral audio extraction (fakeable in tests)."""

    def fetch_metadata(self, video_id: str) -> VideoMetadata:
        """Return non-downloading metadata or raise YtMdError."""
        ...

    def audio_session(self, video_id: str) -> AbstractContextManager[Path]:
        """Yield the path of an ephemeral 16 kHz mono WAV for the video.

        The WAV lives inside a temporary directory that is removed when the
        context exits, even if the caller crashes inside the context.
        """
        ...


def probe_js_runtimes() -> dict[str, str]:
    """Map yt-dlp runtime key -> executable path for every runtime on PATH."""
    found: dict[str, str] = {}
    for binary, key in JS_RUNTIME_BINARIES:
        path = shutil.which(binary)
        if path is not None:
            found[key] = path
    return found


def _js_runtimes_param() -> dict[str, dict[str, str]]:
    """The yt-dlp ``js_runtimes`` parameter for the runtimes actually present."""
    return {key: {"path": path} for key, path in probe_js_runtimes().items()}


def _normalize_upload_date(raw: object) -> str:
    text = str(raw or "").strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return text
    return UNKNOWN_UPLOAD_DATE


def _map_download_error(exc: Exception, js_runtimes_found: bool) -> YtMdError:
    """Map a yt-dlp failure to the taxonomy (message text stays generic)."""
    text = str(exc).lower()
    if any(
        word in text for word in ("private", "deleted", "unavailable", "members-only", "geo", "age")
    ):
        return YtMdError.video_unavailable(
            f"yt-dlp reports the video is unavailable ({type(exc).__name__})"
        )
    if not js_runtimes_found:
        return YtMdError.missing_js_runtime(
            "yt-dlp could not solve the YouTube challenge and none of "
            "deno, node, qjs, or bun is available on PATH"
        )
    return YtMdError.video_unavailable(
        f"yt-dlp could not extract this video ({type(exc).__name__})"
    )


class YtDlpMediaExtractor:
    """MediaExtractor backed by yt-dlp (lazy import, correction 16)."""

    def fetch_metadata(self, video_id: str) -> VideoMetadata:
        """Query metadata without downloading; raise YtMdError on failure."""
        from yt_dlp import YoutubeDL  # type: ignore[import-untyped]
        from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

        options: dict[str, object] = {
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "js_runtimes": _js_runtimes_param(),
        }
        try:
            with YoutubeDL(options) as ydl:
                info = ydl.extract_info(canonical_url(video_id), download=False)
                sanitized = ydl.sanitize_info(info)
        except DownloadError as exc:
            raise _map_download_error(exc, bool(probe_js_runtimes())) from exc
        except Exception as exc:
            raise YtMdError.video_unavailable(
                f"metadata extraction failed ({type(exc).__name__})"
            ) from exc
        if not isinstance(sanitized, dict):
            raise YtMdError.video_unavailable("yt-dlp returned no metadata")

        raw_chapters = sanitized.get("chapters") or []
        chapters = [
            Chapter(
                title=str(c.get("title") or "Chapter"),
                start_seconds=float(c.get("start_time") or 0.0),
            )
            for c in raw_chapters
            if isinstance(c, dict)
        ]
        duration_raw = sanitized.get("duration")
        return VideoMetadata(
            video_id=video_id,
            title=str(sanitized.get("title") or f"YouTube Video {video_id}"),
            channel=str(sanitized.get("channel") or sanitized.get("uploader") or "Unknown channel"),
            upload_date=_normalize_upload_date(sanitized.get("upload_date")),
            duration_seconds=int(duration_raw) if isinstance(duration_raw, int | float) else 0,
            chapters=chapters,
            webpage_url=str(sanitized.get("webpage_url") or canonical_url(video_id)),
        )

    @contextmanager
    def audio_session(self, video_id: str) -> Iterator[Path]:
        """Yield an ephemeral 16 kHz mono WAV; the temp dir is always removed."""
        with tempfile.TemporaryDirectory(prefix="yt_md_") as tmp:
            yield self._extract_audio(video_id, Path(tmp))

    def _extract_audio(self, video_id: str, work_dir: Path) -> Path:
        """Download bestaudio/best and normalize it to 16 kHz mono WAV."""
        if shutil.which("ffmpeg") is None:
            raise YtMdError.missing_ffmpeg(
                "ffmpeg was not found on PATH; Tier 2 audio extraction requires it"
            )
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError

        runtimes = _js_runtimes_param()
        options: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": "bestaudio/best",
            "outtmpl": str(work_dir / "source.%(ext)s"),
            "js_runtimes": runtimes,
        }
        try:
            with YoutubeDL(options) as ydl:
                ydl.download([canonical_url(video_id)])
        except DownloadError as exc:
            raise _map_download_error(exc, bool(runtimes)) from exc
        except Exception as exc:
            raise YtMdError.video_unavailable(
                f"audio download failed ({type(exc).__name__})"
            ) from exc

        sources = sorted(p for p in work_dir.iterdir() if p.name.startswith("source."))
        if not sources:
            raise YtMdError.video_unavailable("yt-dlp finished but produced no audio file")
        wav_path = work_dir / "audio.wav"
        # Argument list, never shell=True, always a timeout (repo rule 8).
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(sources[0]),
                "-vn",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(wav_path),
            ],
            capture_output=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
        if proc.returncode != 0 or not wav_path.exists():
            # Tier 2 exists only to feed ASR; a normalization failure means the
            # ASR fallback cannot proceed (taxonomy mapping recorded in
            # docs/decisions.md).
            raise YtMdError.asr_failed(
                "ffmpeg failed to normalize the extracted audio to 16 kHz mono WAV"
            )
        return wav_path
