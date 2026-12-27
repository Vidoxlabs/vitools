"""Tier 2 media handling via yt-dlp (RFC Section 4.2, Stages 1 and 3).

- Non-downloading metadata via ``YoutubeDL({skip_download, quiet,
  no_warnings})`` + ``sanitize_info()``.
- JS runtime probing across (deno, node, qjs, bun) with explicit
  ``js_runtimes`` configuration for yt-dlp-ejs.
- Ephemeral 16 kHz mono WAV extraction inside a
  ``tempfile.TemporaryDirectory(prefix="yt_md_")`` that is guaranteed to be
  unlinked on context exit, even when ASR crashes.
- Proxy routing (round-3 M1): both stages pass yt-dlp's ``proxy`` option from
  the shared per-video sticky session resolver, so Stage 1 (which runs before
  captions on every cache miss) and Stage 3 never leak the direct exit IP and
  share the exact session Stage 2 captions use.

yt-dlp is imported lazily inside the methods that need it (correction 16).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, Protocol

from yt_md.errors import YtMdError
from yt_md.models import Chapter, VideoMetadata, normalize_upload_date
from yt_md.proxy import ProxySessionResolver
from yt_md.urls import canonical_url

#: (binary name on PATH, yt-dlp js_runtimes key) pairs, in probe order.
JS_RUNTIME_BINARIES: tuple[tuple[str, str], ...] = (
    ("deno", "deno"),
    ("node", "node"),
    ("qjs", "quickjs"),
    ("bun", "bun"),
)

FFMPEG_TIMEOUT_SECONDS = 300
#: Overall deadline (seconds) for one audio download, enforced by a progress
#: hook that raises once the deadline passes (review finding A2).
DOWNLOAD_TIMEOUT_SECONDS = 600
#: Per-socket-operation timeout (seconds) for yt-dlp networking; bounds stuck
#: connection setup that progress hooks never fire during.
DOWNLOAD_SOCKET_TIMEOUT_SECONDS = 30
#: Bounded yt-dlp retry count (an unset ``retries`` param means UNLIMITED
#: retries in yt-dlp's RetryManager).
DOWNLOAD_MAX_RETRIES = 3


class _DownloadDeadlineExceeded(Exception):
    """Raised inside a yt-dlp progress hook when the overall deadline passes."""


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


#: yt-dlp error-text markers that mean YouTube blocked the exit IP (bot wall /
#: rate limit). Checked BEFORE the unavailability words: a blocked request is
#: an IP block (YT_IP_BLOCKED, exit 5), not a missing video. Round-3 M1.
IP_BLOCK_MARKERS: tuple[str, ...] = (
    "429",
    "too many requests",
    "sign in to confirm",
    "not a bot",
)


def _map_download_error(exc: Exception, js_runtimes_found: bool) -> YtMdError:
    """Map a yt-dlp failure to the taxonomy (message text stays generic)."""
    text = str(exc).lower()
    if any(marker in text for marker in IP_BLOCK_MARKERS):
        # Blockers first (same priority rule as the caption error mapping): the
        # root cause is the per-IP block, and the remediation is completely
        # different from "the video is unavailable". Raw yt-dlp text is never
        # embedded (it can contain request URLs); only the class name is kept.
        return YtMdError.ip_blocked(
            f"yt-dlp reports YouTube blocked the request ({type(exc).__name__})"
        )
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

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        proxy_resolver: ProxySessionResolver | None = None,
    ) -> None:
        self._env: Mapping[str, str] = env if env is not None else os.environ
        # Shared with the caption provider so all stages of one video use the
        # same sticky session id (round-3 M1).
        self._proxy: ProxySessionResolver = (
            proxy_resolver if proxy_resolver is not None else ProxySessionResolver(self._env)
        )

    def _proxy_options(self) -> dict[str, object]:
        """The yt-dlp ``proxy`` option for the current sticky session (empty if none)."""
        url = self._proxy.proxy_url()
        return {"proxy": url} if url is not None else {}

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
            # Same hang class as the download (A2): bound each socket operation
            # and the retry count. No overall deadline here — progress hooks do
            # not fire during metadata-only extraction (recorded in
            # docs/decisions.md).
            "socket_timeout": DOWNLOAD_SOCKET_TIMEOUT_SECONDS,
            "retries": DOWNLOAD_MAX_RETRIES,
        }
        # Round-3 M1: Stage 1 runs before captions on every cache miss, so it
        # must route through the same sticky proxy session as the other stages
        # instead of leaking the direct exit IP.
        options.update(self._proxy_options())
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
            upload_date=normalize_upload_date(sanitized.get("upload_date")),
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
        deadline = time.monotonic() + DOWNLOAD_TIMEOUT_SECONDS

        def _enforce_deadline(status: dict[str, Any]) -> None:
            # Review finding A2, choice (b): a yt-dlp progress hook that raises
            # when the overall deadline passes, instead of running the download
            # in a killable child process. Verified against yt-dlp 2026.12.12
            # (loopback HTTP server, 2026-12-27): a hook exception propagates
            # out of YoutubeDL.download() uncaught, so the transfer IS
            # interrupted in-process. Accepted limitation (recorded in
            # docs/decisions.md): hooks only fire during transfer, so the
            # deadline is enforced at progress-event granularity — a stuck
            # connection setup or a stuck non-transfer operation (JS challenge
            # solving, postprocessing) is bounded per operation by
            # socket_timeout, not by this deadline. Only "downloading" statuses
            # are enforced so a transfer that completes is never discarded.
            if status.get("status") == "downloading" and time.monotonic() > deadline:
                raise _DownloadDeadlineExceeded(
                    f"audio download exceeded the {DOWNLOAD_TIMEOUT_SECONDS}s deadline"
                )

        options: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": "bestaudio/best",
            "outtmpl": str(work_dir / "source.%(ext)s"),
            "js_runtimes": runtimes,
            "socket_timeout": DOWNLOAD_SOCKET_TIMEOUT_SECONDS,
            "retries": DOWNLOAD_MAX_RETRIES,
            "progress_hooks": [_enforce_deadline],
        }
        # Round-3 M1: Stage 3 shares the exact sticky session Stage 1 and
        # Stage 2 used for this video (one session per video across stages).
        options.update(self._proxy_options())
        try:
            with YoutubeDL(options) as ydl:
                ydl.download([canonical_url(video_id)])
        except _DownloadDeadlineExceeded as exc:
            # Tier 2 exists only to feed ASR; a download that cannot finish in
            # time means the ASR fallback cannot proceed (same mapping as the
            # ffmpeg normalization failure; recorded in docs/decisions.md).
            raise YtMdError.asr_failed(
                f"audio download did not finish within {DOWNLOAD_TIMEOUT_SECONDS} seconds"
            ) from exc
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
        # stdin is detached (DEVNULL): an MCP server's stdin carries the
        # protocol and must never be inherited by a child (review finding A3).
        try:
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
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            # Tier 2 exists only to feed ASR; a normalization that cannot
            # finish in time means the ASR fallback cannot proceed (taxonomy
            # mapping recorded in docs/decisions.md).
            raise YtMdError.asr_failed(
                f"ffmpeg did not normalize the audio within {FFMPEG_TIMEOUT_SECONDS} seconds"
            ) from exc
        if proc.returncode != 0 or not wav_path.exists():
            # Tier 2 exists only to feed ASR; a normalization failure means the
            # ASR fallback cannot proceed (taxonomy mapping recorded in
            # docs/decisions.md).
            raise YtMdError.asr_failed(
                "ffmpeg failed to normalize the extracted audio to 16 kHz mono WAV"
            )
        return wav_path
