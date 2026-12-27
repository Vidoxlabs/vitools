"""YouTube URL and video-ID parsing (RFC Section 4.2, Stage 0).

Accepted forms: ``youtube.com/watch?v=``, ``youtu.be/``,
``youtube.com/shorts/``, ``youtube.com/live/`` URLs, and bare 11-character
video IDs. Non-YouTube domains, playlist-only URLs, and leading-hyphen
strings (flag injection) are rejected with ``YT_INVALID_URL``.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from yt_md.errors import YtMdError

VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"
_ID_RE = re.compile(VIDEO_ID_PATTERN)

_YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com")
_SHORT_HOST = "youtu.be"


def _valid_id(candidate: str) -> bool:
    return bool(_ID_RE.match(candidate)) and not candidate.startswith("-")


def _require_id(candidate: str, original: str) -> str:
    if not _valid_id(candidate):
        raise YtMdError.invalid_url(
            f"could not extract a valid 11-character video ID from {original!r}"
        )
    return candidate


def parse_video_id(url_or_id: str) -> str:
    """Return the 11-character video ID or raise ``YT_INVALID_URL``."""
    text = url_or_id.strip()
    if not text:
        raise YtMdError.invalid_url("empty URL or video ID")
    if text.startswith("-"):
        raise YtMdError.invalid_url(
            f"{text!r} starts with a hyphen; leading-hyphen strings are rejected "
            "to prevent flag injection"
        )
    if _ID_RE.match(text):
        return text
    if "://" not in text:
        raise YtMdError.invalid_url(
            f"{text!r} is neither a bare 11-character video ID nor an http(s) URL"
        )

    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise YtMdError.invalid_url(f"unsupported URL scheme {parts.scheme!r}; expected http(s)")
    host = (parts.hostname or "").lower()
    path = parts.path or ""

    if host == _SHORT_HOST:
        candidate = path.lstrip("/").split("/")[0]
        return _require_id(candidate, url_or_id)

    if host in _YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        if path == "/watch":
            query = parse_qs(parts.query)
            values = query.get("v", [])
            if not values:
                raise YtMdError.invalid_url(
                    "watch URL has no v= parameter (playlist-only URLs are rejected)"
                )
            return _require_id(values[0], url_or_id)
        for prefix in ("/shorts/", "/live/"):
            if path.startswith(prefix):
                candidate = path[len(prefix) :].split("/")[0]
                return _require_id(candidate, url_or_id)
        raise YtMdError.invalid_url(
            f"unsupported YouTube path {path!r}; expected /watch, /shorts/, or /live/ "
            "(playlist-only URLs are rejected)"
        )

    raise YtMdError.invalid_url(f"non-YouTube host {host!r}")


def canonical_url(video_id: str) -> str:
    """The canonical watch URL for a validated video ID."""
    if not _valid_id(video_id):
        raise YtMdError.invalid_url(f"invalid video ID {video_id!r}")
    return f"https://www.youtube.com/watch?v={video_id}"
