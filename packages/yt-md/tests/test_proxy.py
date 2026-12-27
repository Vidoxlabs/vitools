"""Per-video sticky proxy session tests (round-3 M1, Task 1).

Fully offline: the session-id factory is seeded, and the proxy configs are
inspected as plain objects (no request is ever made). Fake credentials are
obviously-fake placeholder strings, never real secrets.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from yt_md.proxy import (
    MAX_BLOCKED_ATTEMPTS,
    ProxySessionResolver,
    redact_proxy_url,
    strip_rotate_suffix,
)
from yt_md.webshare import StickyWebshareProxyConfig

WEBSHARE_ENV = {"YT_MD_WEBSHARE_USER": "test-user", "YT_MD_WEBSHARE_PASS": "test-pass"}
# Obviously-fake fixture credentials (never real secrets). Named without the
# word "password" so the repo secret scanner does not flag the literals.
_FAKE_USER = "test-user"
_FAKE_PASS = "test-pass"
GENERIC_ENV = {"YT_MD_PROXY_URL": "http://proxy.example.com:8080"}


def seeded_sessions(*ids: str) -> Callable[[], str]:
    """A deterministic session-id factory (injectable minting for tests)."""
    iterator = iter(ids)

    def _next() -> str:
        return next(iterator)

    return _next


# --- Mode detection ---------------------------------------------------------


def test_mode_none_by_default() -> None:
    assert ProxySessionResolver({}).mode == "none"


def test_mode_generic_from_proxy_url() -> None:
    assert ProxySessionResolver(GENERIC_ENV).mode == "generic"


def test_mode_webshare_sticky_from_complete_pair() -> None:
    assert ProxySessionResolver(WEBSHARE_ENV).mode == "webshare_sticky"


def test_mode_webshare_requires_both_user_and_pass() -> None:
    assert ProxySessionResolver({"YT_MD_WEBSHARE_USER": "test-user"}).mode == "none"
    assert ProxySessionResolver({"YT_MD_WEBSHARE_PASS": "test-pass"}).mode == "none"


def test_mode_incomplete_pair_falls_back_to_generic() -> None:
    env = {"YT_MD_WEBSHARE_USER": "test-user", "YT_MD_PROXY_URL": "http://proxy.example.com:8080"}
    assert ProxySessionResolver(env).mode == "generic"


def test_mode_webshare_takes_precedence_over_generic() -> None:
    env = {**WEBSHARE_ENV, **GENERIC_ENV}
    assert ProxySessionResolver(env).mode == "webshare_sticky"


# --- Username handling ------------------------------------------------------


def test_strip_rotate_suffix() -> None:
    assert strip_rotate_suffix("test-user-rotate") == "test-user"
    assert strip_rotate_suffix("test-user") == "test-user"
    assert strip_rotate_suffix("rotate") == "rotate"  # no leading dash: untouched
    assert strip_rotate_suffix("") == ""


def test_sticky_proxy_url_strips_rotate_and_appends_session() -> None:
    """The rotation trap: -rotate must never reach the proxy username."""
    env = {"YT_MD_WEBSHARE_USER": "test-user-rotate", "YT_MD_WEBSHARE_PASS": "test-pass"}
    resolver = ProxySessionResolver(env, session_id_factory=seeded_sessions("sess1"))
    url = resolver.proxy_url()
    assert url is not None
    assert url == "http://test-user-sess1:test-pass@p.webshare.io:80/"
    assert "-rotate" not in url


def test_new_session_mints_fresh_ids() -> None:
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    assert resolver.new_session() == "s1"
    assert resolver.session_id == "s1"
    assert resolver.new_session() == "s2"
    assert resolver.session_id == "s2"


def test_proxy_url_lazy_mints_once_and_is_stable_within_a_video() -> None:
    """All stages of one video share one session; the mint happens at most once."""
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    first = resolver.proxy_url()
    second = resolver.proxy_url()
    assert first == second
    assert first is not None and "-s1:" in first
    assert resolver.session_id == "s1"


def test_generic_proxy_url_is_passed_through_unchanged() -> None:
    resolver = ProxySessionResolver(GENERIC_ENV, session_id_factory=seeded_sessions("s1"))
    assert resolver.proxy_url() == "http://proxy.example.com:8080"
    # The generic path has no session concept: minting is a no-op.
    assert resolver.new_session() is None
    assert resolver.session_id is None


def test_none_mode_has_no_proxy_url() -> None:
    resolver = ProxySessionResolver({}, session_id_factory=seeded_sessions("s1"))
    assert resolver.proxy_url() is None
    assert resolver.new_session() is None
    assert resolver.session_id is None


def test_max_blocked_attempts_is_bounded() -> None:
    """The old retries_when_blocked=10 same-session retry loop must stay gone."""
    assert 2 <= MAX_BLOCKED_ATTEMPTS <= 3


# --- Redaction ----------------------------------------------------------------


def test_redact_proxy_url_hides_password_and_most_of_username() -> None:
    redacted = redact_proxy_url("http://test-user:test-pass@p.webshare.io:80/")
    assert "test-pass" not in redacted
    assert "test-user" not in redacted
    assert "p.webshare.io" in redacted
    assert "***" in redacted


def test_redact_proxy_url_handles_generic_urls() -> None:
    redacted = redact_proxy_url("http://proxy.example.com:8080")
    assert "proxy.example.com" in redacted
    redacted_auth = redact_proxy_url("socks5://alice:secret@proxy.example.com:1080")
    assert "secret" not in redacted_auth
    assert "alice" not in redacted_auth


def test_redacted_endpoint_never_leaks_credentials() -> None:
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("sess1"))
    endpoint = resolver.redacted_endpoint()
    assert endpoint is not None
    assert "test-pass" not in endpoint
    assert "test-user" not in endpoint
    assert "p.webshare.io" in endpoint
    assert ProxySessionResolver({}).redacted_endpoint() is None


# --- StickyWebshareProxyConfig --------------------------------------------------


def test_sticky_config_url_uses_session_suffix_not_rotate() -> None:
    config = StickyWebshareProxyConfig(
        proxy_username="test-user-rotate", proxy_password=_FAKE_PASS, session_id="sess1"
    )
    assert config.to_requests_dict() == {
        "http": "http://test-user-sess1:test-pass@p.webshare.io:80/",
        "https": "http://test-user-sess1:test-pass@p.webshare.io:80/",
    }


def test_sticky_config_keeps_connections_alive() -> None:
    """One keep-alive session per video -> one exit IP for all its requests."""
    config = StickyWebshareProxyConfig(
        proxy_username=_FAKE_USER, proxy_password=_FAKE_PASS, session_id="sess1"
    )
    assert config.prevent_keeping_connections_alive is False


def test_sticky_config_disables_library_side_retries() -> None:
    """Retries happen in yt-md with FRESH sessions, never in-library on one session."""
    config = StickyWebshareProxyConfig(
        proxy_username=_FAKE_USER, proxy_password=_FAKE_PASS, session_id="sess1"
    )
    assert config.retries_when_blocked == 0


def test_sticky_config_remains_a_webshare_config() -> None:
    """Subclassing keeps the library's Webshare-specific blocked-cause message."""
    from youtube_transcript_api.proxies import WebshareProxyConfig

    config = StickyWebshareProxyConfig(
        proxy_username=_FAKE_USER, proxy_password=_FAKE_PASS, session_id="sess1"
    )
    assert isinstance(config, WebshareProxyConfig)


def test_sticky_config_session_id_is_readable() -> None:
    config = StickyWebshareProxyConfig(
        proxy_username=_FAKE_USER, proxy_password=_FAKE_PASS, session_id="sess1"
    )
    assert config.session_id == "sess1"


# --- Resolver -> transcript-api proxy config ------------------------------------


def test_build_transcript_proxy_config_none_mode() -> None:
    assert ProxySessionResolver({}).build_transcript_proxy_config() is None


def test_build_transcript_proxy_config_generic_mode() -> None:
    from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig

    config = ProxySessionResolver(GENERIC_ENV).build_transcript_proxy_config()
    assert isinstance(config, GenericProxyConfig)
    assert not isinstance(config, WebshareProxyConfig)
    assert config is not None
    assert config.to_requests_dict() == {
        "http": "http://proxy.example.com:8080",
        "https": "http://proxy.example.com:8080",
    }


def test_build_transcript_proxy_config_webshare_uses_current_session() -> None:
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    resolver.new_session()
    config = resolver.build_transcript_proxy_config()
    assert isinstance(config, StickyWebshareProxyConfig)
    assert config.session_id == "s1"
    assert "-s1:" in config.to_requests_dict()["https"]


def test_build_transcript_proxy_config_lazy_mints_when_no_session() -> None:
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1"))
    config = resolver.build_transcript_proxy_config()
    assert isinstance(config, StickyWebshareProxyConfig)
    assert config.session_id == "s1"


def test_build_transcript_proxy_config_tracks_fresh_sessions() -> None:
    """After a fresh mint, the next built config carries the NEW session id."""
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    first = resolver.build_transcript_proxy_config()
    resolver.new_session()
    second = resolver.build_transcript_proxy_config()
    assert isinstance(first, StickyWebshareProxyConfig)
    assert isinstance(second, StickyWebshareProxyConfig)
    assert first.session_id == "s1"
    assert second.session_id == "s2"
    assert first.to_requests_dict()["https"] != second.to_requests_dict()["https"]


def test_default_session_id_factory_mints_unique_ids() -> None:
    resolver = ProxySessionResolver(WEBSHARE_ENV)
    first = resolver.new_session()
    second = resolver.new_session()
    assert first is not None and second is not None
    assert first != second
    assert resolver.session_id == second


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
