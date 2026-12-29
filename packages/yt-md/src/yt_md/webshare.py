"""Sticky Webshare proxy config for youtube-transcript-api (round-3 M1, Task 1).

The rotation trap in the stock ``WebshareProxyConfig`` (verified against the
installed library source, youtube-transcript-api 1.2.x ``proxies.py``):

- its ``url`` property hardcodes the ``-rotate`` username suffix
  (``suffix = "-rotate"`` ... ``f"http://{username}{location_codes}{suffix}:..."``),
  so the proxy gateway rotates the exit IP;
- ``prevent_keeping_connections_alive`` returns ``True``, and the API client
  turns that into a ``Connection: close`` header, so every request is a new
  TCP connection (a new rotation chance);
- one video costs ~3 sequential requests (watch HTML, innertube player,
  signed caption ``baseUrl``), and the signed caption URL is bound to the IP
  that requested it — rotating mid-video breaks the fetch.

``StickyWebshareProxyConfig`` fixes all three: it strips any trailing
``-rotate`` from the base username, appends a per-video sticky session suffix
``-{session_id}`` (Webshare's documented sticky-session format
``{username}-{session_id}``), keeps connections alive
(``prevent_keeping_connections_alive = False``) so all of one video's requests
share one exit IP, and sets ``retries_when_blocked = 0`` so the library never
retries on the same blocked session — yt-md retries with a FRESHLY minted
session instead (bounded, see yt_md.captions).

It subclasses ``WebshareProxyConfig`` so the library's Webshare-specific
blocked-cause message (an ``isinstance`` check in ``_errors.py``) still applies.

This module imports youtube-transcript-api at module level ON PURPOSE; it is
only ever imported lazily (inside yt_md.proxy.build_transcript_proxy_config),
never from a module that correction 16 keeps dependency-free.
"""

from __future__ import annotations

from youtube_transcript_api.proxies import WebshareProxyConfig

from yt_md.proxy import strip_rotate_suffix

#: Characters that would corrupt the proxy URL userinfo if embedded in a
#: session id (the id is interpolated into the username).
_FORBIDDEN_SESSION_CHARS = frozenset("@:/?# \t\r\n")


class StickyWebshareProxyConfig(WebshareProxyConfig):
    """WebshareProxyConfig with a per-video STICKY session instead of -rotate."""

    def __init__(
        self,
        proxy_username: str,
        proxy_password: str,
        session_id: str,
        *,
        domain_name: str = WebshareProxyConfig.DEFAULT_DOMAIN_NAME,
        proxy_port: int = WebshareProxyConfig.DEFAULT_PORT,
    ) -> None:
        if not session_id:
            raise ValueError("session_id must be a non-empty string")
        if any(char in _FORBIDDEN_SESSION_CHARS for char in session_id):
            raise ValueError("session_id must not contain URL userinfo delimiters")
        super().__init__(
            proxy_username=strip_rotate_suffix(proxy_username),
            proxy_password=proxy_password,
            retries_when_blocked=0,
            domain_name=domain_name,
            proxy_port=proxy_port,
        )
        self._session_id = session_id

    @property
    def session_id(self) -> str:
        """The sticky session id embedded in the proxy username."""
        return self._session_id

    @property
    def url(self) -> str:
        # Same shape as the stock WebshareProxyConfig.url, but the sticky
        # session suffix replaces the hardcoded "-rotate". Location codes are
        # omitted: this config never sets filter_ip_locations.
        return (
            f"http://{self.proxy_username}-{self._session_id}:{self.proxy_password}"
            f"@{self.domain_name}:{self.proxy_port}/"
        )

    @property
    def prevent_keeping_connections_alive(self) -> bool:
        # Keep-alive: every request of one video reuses one TCP session, so
        # the proxy gateway keeps the same exit IP for the whole video.
        return False

    @property
    def retries_when_blocked(self) -> int:
        # The library must NOT retry on the same (blocked) session; yt-md's
        # caption provider retries with a freshly minted session instead.
        return 0
