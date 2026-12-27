"""Tier 1 caption tests: resolution order, blocked-IP priority, proxy config.

Fully offline: the provider's ``_list`` seam is faked with duck-typed
track objects; the real youtube-transcript-api exception classes are used
so the except-order behavior under test is the real one.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from youtube_transcript_api._errors import (
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)
from yt_md.captions import YouTubeCaptionProvider
from yt_md.errors import YtMdError
from yt_md.proxy import MAX_BLOCKED_ATTEMPTS, ProxySessionResolver
from ytmd_testkit import VIDEO_ID, load_fixture


class FakeFetchedTranscript:
    def __init__(self, raw: list[dict[str, Any]], language_code: str) -> None:
        self._raw = raw
        self.language_code = language_code

    def to_raw_data(self) -> list[dict[str, Any]]:
        return self._raw


class FakeTrack:
    """Duck-typed stand-in for youtube_transcript_api._transcripts.Transcript."""

    def __init__(
        self,
        language_code: str,
        raw: list[dict[str, Any]],
        *,
        is_generated: bool = False,
        is_translatable: bool = False,
        translations: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.language_code = language_code
        self.is_generated = is_generated
        self.is_translatable = is_translatable
        self._raw = raw
        self._translations = translations or {}

    def fetch(self) -> FakeFetchedTranscript:
        return FakeFetchedTranscript(self._raw, self.language_code)

    def translate(self, language_code: str) -> FakeTrack:
        return FakeTrack(
            language_code,
            self._translations[language_code],
            is_generated=self.is_generated,
        )


class FakeTranscriptList:
    """Duck-typed stand-in for TranscriptList."""

    def __init__(self, manual: dict[str, FakeTrack], generated: dict[str, FakeTrack]) -> None:
        self._manual = manual
        self._generated = generated

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter([*self._manual.values(), *self._generated.values()])

    def __str__(self) -> str:
        return (
            f"FakeTranscriptList(manual={sorted(self._manual)}, "
            f"generated={sorted(self._generated)})"
        )

    def find_manually_created_transcript(self, language_codes: list[str]) -> FakeTrack:
        for code in language_codes:
            if code in self._manual:
                return self._manual[code]
        raise NoTranscriptFound(VIDEO_ID, language_codes, self)  # type: ignore[arg-type]

    def find_generated_transcript(self, language_codes: list[str]) -> FakeTrack:
        for code in language_codes:
            if code in self._generated:
                return self._generated[code]
        raise NoTranscriptFound(VIDEO_ID, language_codes, self)  # type: ignore[arg-type]


class FakeApi:
    """Duck-typed stand-in for YouTubeTranscriptApi (list seam only)."""

    def __init__(self, transcript_list: Any = None, error: Exception | None = None) -> None:
        self._fake_list = transcript_list
        self._error = error

    def list(self, video_id: str) -> Any:
        if self._error is not None:
            raise self._error
        return self._fake_list


class FakeListProvider(YouTubeCaptionProvider):
    """Provider whose api seam returns a fake; the real exception mapping runs."""

    def __init__(self, transcript_list: Any = None, error: Exception | None = None) -> None:
        super().__init__(env={})
        self._fake_api = FakeApi(transcript_list, error)

    def _build_api(self) -> Any:
        return self._fake_api


def _fixture_tracks() -> tuple[FakeTranscriptList, dict[str, Any]]:
    data = load_fixture("captions.json")
    tracks = data["tracks"]
    manual = {code: FakeTrack(code, raw) for code, raw in tracks["manual"].items()}
    generated = {
        code: FakeTrack(
            code, raw, is_generated=True, is_translatable=True, translations=data["translations"]
        )
        for code, raw in tracks["generated"].items()
    }
    return FakeTranscriptList(manual, generated), data


def test_manual_track_wins_over_generated() -> None:
    transcript_list, _ = _fixture_tracks()
    provider = FakeListProvider(transcript_list)
    result = provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert result.tier == "captions_manual"
    assert result.language == "en"
    assert result.is_translated is False
    assert result.segments[0].text == "welcome to the example tutorial"
    assert result.segments[0].start == 0.0
    assert result.segments[0].end == 4.0


def test_generated_track_used_when_no_manual_match() -> None:
    transcript_list, _ = _fixture_tracks()
    provider = FakeListProvider(transcript_list)
    # "de" exists only as a generated track.
    result = provider.fetch_captions(VIDEO_ID, ["de"], allow_translation=False)
    assert result.tier == "captions_generated"
    assert result.language == "de"


def test_translation_used_only_when_allowed() -> None:
    transcript_list, _ = _fixture_tracks()
    provider = FakeListProvider(transcript_list)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["es"], allow_translation=False)
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"

    result = provider.fetch_captions(VIDEO_ID, ["es"], allow_translation=True)
    assert result.tier == "captions_translated"
    assert result.language == "es"
    assert result.is_translated is True
    # The source language is the original track's language, not the target.
    assert result.source_language in ("en", "de")
    assert result.segments[0].text == "linea de ejemplo traducida"


def test_no_track_at_all_raises_captions_unavailable() -> None:
    provider = FakeListProvider(FakeTranscriptList({}, {}))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=True)
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"
    assert excinfo.value.exit_code == 4


def test_transcripts_disabled_maps_to_captions_unavailable() -> None:
    provider = FakeListProvider(error=TranscriptsDisabled(VIDEO_ID))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"


@pytest.mark.parametrize("error_cls", [IpBlocked, RequestBlocked])
def test_blocked_ip_caught_before_general_error(error_cls: type[Exception]) -> None:
    """IpBlocked/RequestBlocked must NOT be misdiagnosed as missing captions."""
    provider = FakeListProvider(error=error_cls(VIDEO_ID))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5


def test_ip_blocked_during_fetch_not_misdiagnosed() -> None:
    """A block raised by track.fetch() is still YT_IP_BLOCKED."""

    class BlockingTrack(FakeTrack):
        def fetch(self) -> FakeFetchedTranscript:
            raise IpBlocked(VIDEO_ID)

    transcript_list = FakeTranscriptList({"en": BlockingTrack("en", [])}, {})
    provider = FakeListProvider(transcript_list)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"


def test_video_unavailable_maps_to_exit_3() -> None:
    provider = FakeListProvider(error=VideoUnavailable(VIDEO_ID))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_VIDEO_UNAVAILABLE"
    assert excinfo.value.exit_code == 3


def test_blocked_message_never_contains_raw_library_text() -> None:
    provider = FakeListProvider(error=IpBlocked(VIDEO_ID))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    # The raw library text contains request URLs; it must not be embedded.
    assert "youtube.com/watch" not in excinfo.value.message


def test_list_languages_splits_manual_and_generated() -> None:
    transcript_list, _ = _fixture_tracks()
    provider = FakeListProvider(transcript_list)
    languages = provider.list_languages(VIDEO_ID)
    assert languages.manual == ["en"]
    assert sorted(languages.generated) == ["de", "en"]


def test_proxy_config_from_env_webshare() -> None:
    from youtube_transcript_api.proxies import WebshareProxyConfig

    provider = YouTubeCaptionProvider(
        env={"YT_MD_WEBSHARE_USER": "user", "YT_MD_WEBSHARE_PASS": "pass"}
    )
    api = provider._build_api()
    assert isinstance(api._fetcher._proxy_config, WebshareProxyConfig)


def test_proxy_config_from_env_generic() -> None:
    from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig

    provider = YouTubeCaptionProvider(env={"YT_MD_PROXY_URL": "http://proxy.example.com:8080"})
    api = provider._build_api()
    config = api._fetcher._proxy_config
    assert isinstance(config, GenericProxyConfig)
    assert not isinstance(config, WebshareProxyConfig)


def test_no_proxy_config_by_default() -> None:
    provider = YouTubeCaptionProvider(env={})
    api = provider._build_api()
    assert api._fetcher._proxy_config is None


def test_webshare_takes_precedence_over_generic() -> None:
    from youtube_transcript_api.proxies import WebshareProxyConfig

    provider = YouTubeCaptionProvider(
        env={
            "YT_MD_WEBSHARE_USER": "user",
            "YT_MD_WEBSHARE_PASS": "pass",
            "YT_MD_PROXY_URL": "http://proxy.example.com:8080",
        }
    )
    api = provider._build_api()
    assert isinstance(api._fetcher._proxy_config, WebshareProxyConfig)


def test_malformed_caption_data_maps_to_captions_unavailable() -> None:
    """Malformed network data must not escape as an internal error (Task 2c).

    Regression: the segment parsing sat outside every guard, so a raw entry
    missing "start" raised KeyError out of fetch_captions (CLI exit 1 /
    non-ToolError over MCP) instead of a typed domain error.
    """
    track = FakeTrack("en", [{"duration": 1.0, "text": "hello"}])  # no "start" key
    provider = FakeListProvider(FakeTranscriptList({"en": track}, {}))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], False)
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"


def test_non_numeric_caption_fields_map_to_captions_unavailable() -> None:
    """Non-numeric start/duration must map to a typed error, not ValueError."""
    track = FakeTrack("en", [{"start": "not-a-number", "duration": 1.0, "text": "hi"}])
    provider = FakeListProvider(FakeTranscriptList({"en": track}, {}))
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], False)
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"


# --- Round-3 M1: bounded blocked-retries with FRESH sticky sessions -----------


def _seeded_sessions(*ids: str) -> Callable[[], str]:
    iterator = iter(ids)

    def _next() -> str:
        return next(iterator)

    return _next


class RetryRecordingProvider(YouTubeCaptionProvider):
    """Provider whose _build_api records the resolver session and scripts failures.

    ``behaviors`` is consumed one entry per built api: an Exception class/instance
    makes FakeApi.list raise it, anything else is returned as the transcript list.
    """

    def __init__(self, resolver: ProxySessionResolver, behaviors: list[Any]) -> None:
        super().__init__(env={}, proxy_resolver=resolver)
        self._behaviors = list(behaviors)
        self.build_sessions: list[str | None] = []

    def _build_api(self) -> Any:
        self.build_sessions.append(self._proxy.session_id)
        behavior = self._behaviors.pop(0) if self._behaviors else None
        if isinstance(behavior, Exception):
            return FakeApi(error=behavior)
        return FakeApi(transcript_list=behavior)


def _webshare_resolver(*session_ids: str) -> ProxySessionResolver:
    return ProxySessionResolver(
        {"YT_MD_WEBSHARE_USER": "test-user", "YT_MD_WEBSHARE_PASS": "test-pass"},
        session_id_factory=_seeded_sessions(*session_ids),
    )


def test_blocked_retries_mint_fresh_sessions_until_success() -> None:
    """A blocked session is never retried: each attempt uses a NEW session id."""
    transcript_list, _ = _fixture_tracks()
    resolver = _webshare_resolver("s1", "s2", "s3")
    provider = RetryRecordingProvider(
        resolver, [IpBlocked(VIDEO_ID), IpBlocked(VIDEO_ID), transcript_list]
    )
    result = provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert result.tier == "captions_manual"
    # Three attempts, three DISTINCT seeded sessions (never the same one twice).
    assert provider.build_sessions == ["s1", "s2", "s3"]


def test_blocked_retries_are_bounded() -> None:
    """Always-blocked: exactly MAX_BLOCKED_ATTEMPTS attempts, then YT_IP_BLOCKED."""
    resolver = _webshare_resolver("s1", "s2", "s3", "s4", "s5")
    provider = RetryRecordingProvider(resolver, [IpBlocked(VIDEO_ID)] * 10)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5
    assert len(provider.build_sessions) == MAX_BLOCKED_ATTEMPTS
    assert len(set(provider.build_sessions)) == MAX_BLOCKED_ATTEMPTS  # all fresh


def test_request_blocked_during_track_fetch_also_retries_with_fresh_session() -> None:
    """A block raised by track.fetch() (the signed baseUrl request) retries too."""

    class BlockingTrack(FakeTrack):
        def fetch(self) -> FakeFetchedTranscript:
            raise RequestBlocked(VIDEO_ID)

    transcript_list, _ = _fixture_tracks()
    blocking_list = FakeTranscriptList({"en": BlockingTrack("en", [])}, {})
    resolver = _webshare_resolver("s1", "s2")
    provider = RetryRecordingProvider(resolver, [blocking_list, transcript_list])
    result = provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert result.tier == "captions_manual"
    assert provider.build_sessions == ["s1", "s2"]


def test_no_retry_without_a_proxy() -> None:
    """Mode none: one attempt only — retrying a blocked direct IP adds load."""
    resolver = ProxySessionResolver({}, session_id_factory=_seeded_sessions("s1"))
    provider = RetryRecordingProvider(resolver, [IpBlocked(VIDEO_ID)] * 10)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert len(provider.build_sessions) == 1


def test_generic_proxy_mode_does_not_mint_fresh_sessions() -> None:
    """The YT_MD_PROXY_URL path is unchanged: no session concept, no retry loop."""
    resolver = ProxySessionResolver(
        {"YT_MD_PROXY_URL": "http://proxy.example.com:8080"},
        session_id_factory=_seeded_sessions("s1", "s2", "s3"),
    )
    provider = RetryRecordingProvider(resolver, [IpBlocked(VIDEO_ID)] * 10)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert len(provider.build_sessions) == 1
    assert resolver.session_id is None


def test_po_token_required_is_not_retried() -> None:
    """Only RequestBlocked/IpBlocked retry; PoTokenRequired maps straight to exit 5."""
    from youtube_transcript_api._errors import PoTokenRequired

    resolver = _webshare_resolver("s1", "s2", "s3")
    provider = RetryRecordingProvider(resolver, [PoTokenRequired(VIDEO_ID)] * 10)
    with pytest.raises(YtMdError) as excinfo:
        provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert len(provider.build_sessions) == 1


def test_list_languages_also_retries_with_fresh_sessions() -> None:
    transcript_list, _ = _fixture_tracks()
    resolver = _webshare_resolver("s1", "s2")
    provider = RetryRecordingProvider(resolver, [IpBlocked(VIDEO_ID), transcript_list])
    languages = provider.list_languages(VIDEO_ID)
    assert languages.manual == ["en"]
    assert provider.build_sessions == ["s1", "s2"]


def test_retry_after_pipeline_minted_session_keeps_first_session() -> None:
    """When the pipeline already minted this video's session, attempt 1 uses it."""
    transcript_list, _ = _fixture_tracks()
    resolver = _webshare_resolver("s1", "s2")
    resolver.new_session()  # the pipeline mints one session per video up front
    provider = RetryRecordingProvider(resolver, [IpBlocked(VIDEO_ID), transcript_list])
    result = provider.fetch_captions(VIDEO_ID, ["en"], allow_translation=False)
    assert result.tier == "captions_manual"
    # Attempt 1 kept the pipeline-minted s1; only the retry minted a fresh s2.
    assert provider.build_sessions == ["s1", "s2"]
