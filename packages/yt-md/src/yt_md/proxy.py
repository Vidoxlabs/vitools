"""Per-video sticky proxy sessions shared across all three pipeline stages.

YouTube blocks caption and metadata requests per exit IP. When a Webshare
proxy is configured (``YT_MD_WEBSHARE_USER``/``YT_MD_WEBSHARE_PASS``), every
video gets ONE sticky session id that all three stages (yt-dlp metadata,
youtube-transcript-api captions, yt-dlp audio) share, so the whole video exits
through one IP; the next video mints a fresh session. The stock
``WebshareProxyConfig`` cannot do this: it hardcodes the ``-rotate`` username
suffix and ``Connection: close``, rotating the exit IP mid-video (see
yt_md.webshare.StickyWebshareProxyConfig for the fix).

This module is STDLIB-ONLY at module level (correction 16): the
youtube-transcript-api import inside ``build_transcript_proxy_config`` is
lazy, so importing yt_md.proxy never requires the heavy dependency.

No credential ever appears in a log or report: endpoints are shown redacted
via :func:`redact_proxy_url` (password never, username masked to 2 chars).
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:  # pragma: no cover - typing only
    from youtube_transcript_api.proxies import ProxyConfig

#: Proxy modes, reported by ``yt-md doctor``.
ProxyMode = Literal["webshare_sticky", "generic", "none"]

#: Webshare proxy gateway (the stock WebshareProxyConfig defaults).
WEBSHARE_DOMAIN = "p.webshare.io"
WEBSHARE_PORT = 80

#: Suffix the stock WebshareProxyConfig hardcodes into the proxy username; it
#: forces per-request IP rotation and must be stripped before stickying.
ROTATE_SUFFIX = "-rotate"

#: Total attempts per video operation when a request is IP-blocked in
#: webshare_sticky mode (1 initial + 2 retries, each on a FRESH session).
#: Replaces the stock retries_when_blocked=10, which retried the SAME blocked
#: session up to ten times.
MAX_BLOCKED_ATTEMPTS = 3


def _default_session_id_factory() -> str:
    """Mint a random sticky session id (16 hex chars; not a credential)."""
    return secrets.token_hex(8)


def strip_rotate_suffix(username: str) -> str:
    """Remove one trailing ``-rotate`` so a sticky suffix can be appended."""
    if username.endswith(ROTATE_SUFFIX):
        return username[: -len(ROTATE_SUFFIX)]
    return username


def redact_proxy_url(url: str) -> str:
    """Redact a proxy URL for display: scheme/host/port kept, credentials masked.

    The password is NEVER shown and the username is masked to its first two
    characters (``http://te***@p.webshare.io:80/``). A URL without a parseable
    host is never echoed back raw — it could embed credentials in unexpected
    positions.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "<unparseable-proxy-url>"
    if not host:
        return "<unparseable-proxy-url>"
    scheme = f"{parts.scheme}://" if parts.scheme else ""
    port_text = f":{port}" if port is not None else ""
    if parts.username:
        return f"{scheme}{parts.username[:2]}***@{host}{port_text}/"
    return f"{scheme}{host}{port_text}/"


class ProxySessionResolver:
    """Resolves the proxy configuration and mints per-video sticky sessions.

    One resolver is shared by the caption provider and the media extractor so
    all three stages of one video use the SAME session id. ``session_id_factory``
    is injectable so tests can seed deterministic session ids.
    """

    def __init__(
        self,
        env: Mapping[str, str],
        session_id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._mint: Callable[[], str] = (
            session_id_factory if session_id_factory is not None else _default_session_id_factory
        )
        self._session_id: str | None = None
        webshare_user = env.get("YT_MD_WEBSHARE_USER", "")
        webshare_pass = env.get("YT_MD_WEBSHARE_PASS", "")
        generic_url = env.get("YT_MD_PROXY_URL", "")
        self._webshare_user = ""
        self._webshare_pass = ""
        self._generic_url = ""
        if webshare_user and webshare_pass:
            self._mode: ProxyMode = "webshare_sticky"
            # Strip any trailing -rotate BEFORE stickying: the stock config
            # re-appends it, which is exactly the rotation trap being fixed.
            self._webshare_user = strip_rotate_suffix(webshare_user)
            self._webshare_pass = webshare_pass
        elif generic_url:
            self._mode = "generic"
            self._generic_url = generic_url
        else:
            self._mode = "none"

    @property
    def mode(self) -> ProxyMode:
        """The active proxy mode: webshare_sticky, generic, or none."""
        return self._mode

    @property
    def session_id(self) -> str | None:
        """The current sticky session id (None outside webshare_sticky mode)."""
        return self._session_id

    def new_session(self) -> str | None:
        """Mint a FRESH sticky session id; a no-op outside webshare_sticky mode.

        Called once per video by the pipeline and again on every bounded
        blocked-retry, so a blocked session is never reused.
        """
        if self._mode != "webshare_sticky":
            return None
        self._session_id = self._mint()
        return self._session_id

    def _current_session(self) -> str:
        """The current session id, lazily minting one on first use."""
        if self._session_id is None:
            self.new_session()
        # webshare_sticky mode always mints; the assert narrows the type.
        assert self._session_id is not None
        return self._session_id

    def proxy_url(self) -> str | None:
        """The proxy URL for yt-dlp's ``proxy`` option (None when unproxied).

        webshare_sticky embeds the current session id (lazily minted); the
        generic YT_MD_PROXY_URL path is passed through unchanged.
        """
        if self._mode == "none":
            return None
        if self._mode == "generic":
            return self._generic_url
        session = self._current_session()
        return (
            f"http://{self._webshare_user}-{session}:{self._webshare_pass}"
            f"@{WEBSHARE_DOMAIN}:{WEBSHARE_PORT}/"
        )

    def redacted_endpoint(self) -> str | None:
        """The current proxy endpoint, redacted for display (None when none)."""
        url = self.proxy_url()
        return redact_proxy_url(url) if url is not None else None

    def build_transcript_proxy_config(self) -> ProxyConfig | None:
        """Build the youtube-transcript-api proxy config for the current session.

        Lazy import (correction 16): youtube-transcript-api is imported only
        inside this method, so importing yt_md.proxy stays dependency-free.
        """
        if self._mode == "none":
            return None
        if self._mode == "generic":
            from youtube_transcript_api.proxies import GenericProxyConfig

            return GenericProxyConfig(http_url=self._generic_url, https_url=self._generic_url)
        from yt_md.webshare import StickyWebshareProxyConfig

        return StickyWebshareProxyConfig(
            proxy_username=self._webshare_user,
            proxy_password=self._webshare_pass,
            session_id=self._current_session(),
        )
