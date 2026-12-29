"""Tier 1 captions via youtube-transcript-api v1.x (RFC Section 4.2, Stage 2).

The library is imported lazily inside the methods that need it (correction
16) so ``initialize``/``tools/list``/``--version``/``doctor`` stay fast and
work even when the dependency is absent. Browser cookies are never used.

Proxy handling (round-3 M1): the provider shares a per-video sticky proxy
session with the other stages via ``yt_md.proxy.ProxySessionResolver``. In
webshare_sticky mode an IP block is retried with a FRESHLY minted session
(bounded, MAX_BLOCKED_ATTEMPTS total attempts) — never on the same blocked
session, and never when no sticky session exists (direct IP / generic proxy:
one attempt, retrying only adds load).

Exception mapping (blocked-IP handling BEFORE the general error):
``RequestBlocked``/``IpBlocked`` -> YT_IP_BLOCKED, ``VideoUnavailable`` and
friends -> YT_VIDEO_UNAVAILABLE, ``TranscriptsDisabled``/``NoTranscriptFound``
-> YT_CAPTIONS_UNAVAILABLE. Raw library exception text is never embedded in
error messages for blocker errors (it can contain request URLs); only the
exception class name is recorded.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, NoReturn, Protocol, TypeVar

from yt_md.errors import YtMdError
from yt_md.models import (
    DEFAULT_LANGUAGES,
    CaptionLanguages,
    CaptionResult,
    ExtractionTier,
    Segment,
)
from yt_md.proxy import MAX_BLOCKED_ATTEMPTS, ProxySessionResolver

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Mapping

    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api._transcripts import Transcript, TranscriptList

#: Tiers resolve in order: manual -> generated -> (optional) translated.

T = TypeVar("T")


class CaptionProvider(Protocol):
    """Seam for Tier 1 caption retrieval (fakeable in offline tests)."""

    def fetch_captions(
        self, video_id: str, languages: list[str], allow_translation: bool
    ) -> CaptionResult:
        """Resolve and fetch the best caption track or raise YtMdError."""
        ...

    def list_languages(self, video_id: str) -> CaptionLanguages:
        """List available manual and generated caption language codes."""
        ...


def _blocked_message(exc: Exception) -> str:
    """A safe message for blocker errors: class name only, never raw text."""
    return f"YouTube blocked the caption request ({type(exc).__name__})"


class YouTubeCaptionProvider:
    """CaptionProvider backed by the youtube-transcript-api v1.x instance API."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        proxy_resolver: ProxySessionResolver | None = None,
    ) -> None:
        self._env: Mapping[str, str] = env if env is not None else os.environ
        # Shared with the media extractor so all stages of one video use the
        # same sticky session id (round-3 M1).
        self._proxy: ProxySessionResolver = (
            proxy_resolver if proxy_resolver is not None else ProxySessionResolver(self._env)
        )

    def _build_api(self) -> YouTubeTranscriptApi:
        # Lazy import (correction 16): kept inside the function that needs it.
        from youtube_transcript_api import YouTubeTranscriptApi

        # The resolver builds the config for the CURRENT sticky session
        # (sticky Webshare / generic / none); its library import is lazy too.
        # Browser cookies are deliberately never configured.
        return YouTubeTranscriptApi(proxy_config=self._proxy.build_transcript_proxy_config())

    @staticmethod
    def _raise_mapped(exc: Exception) -> NoReturn:
        """Map a library exception to a YtMdError (blockers first)."""
        from youtube_transcript_api._errors import (
            AgeRestricted,
            CouldNotRetrieveTranscript,
            IpBlocked,
            NoTranscriptFound,
            PoTokenRequired,
            RequestBlocked,
            TranscriptsDisabled,
            VideoUnavailable,
            VideoUnplayable,
        )

        if isinstance(exc, (RequestBlocked, IpBlocked, PoTokenRequired)):
            raise YtMdError.ip_blocked(_blocked_message(exc)) from exc
        if isinstance(exc, (VideoUnavailable, VideoUnplayable, AgeRestricted)):
            raise YtMdError.video_unavailable(
                f"the video is unavailable ({type(exc).__name__})"
            ) from exc
        if isinstance(exc, (TranscriptsDisabled, NoTranscriptFound)):
            # These messages list available languages; they carry no credentials.
            raise YtMdError.captions_unavailable(
                f"no usable caption track ({type(exc).__name__}: {exc})"
            ) from exc
        if isinstance(exc, CouldNotRetrieveTranscript):
            raise YtMdError.captions_unavailable(
                f"caption retrieval failed ({type(exc).__name__})"
            ) from exc
        raise YtMdError.captions_unavailable(
            f"unexpected caption error ({type(exc).__name__})"
        ) from exc

    def _list(self, video_id: str) -> TranscriptList:
        from youtube_transcript_api._errors import CouldNotRetrieveTranscript, RequestBlocked

        api = self._build_api()
        try:
            return api.list(video_id)
        except RequestBlocked:
            # Raw on purpose: the fresh-session retry loop decides whether to
            # retry (webshare_sticky) or map to YT_IP_BLOCKED.
            raise
        except CouldNotRetrieveTranscript as exc:
            self._raise_mapped(exc)
        except Exception as exc:  # network-level failures (no library type)
            raise YtMdError.captions_unavailable(
                f"caption list request failed ({type(exc).__name__})"
            ) from exc

    def _run_with_fresh_session_retries(self, operation: Callable[[], T]) -> T:
        """Run one per-video operation, retrying IP blocks on FRESH sessions.

        Bounded: at most MAX_BLOCKED_ATTEMPTS total attempts, and only in
        webshare_sticky mode — a blocked direct IP or a fixed generic proxy
        gains nothing from an immediate retry (it only adds load, which can
        extend the block). A blocked session is never retried: every retry
        mints a new session id first. Attempt 1 mints only when no session
        exists yet (the pipeline mints one per video up front; standalone
        use lazy-mints here).
        """
        from youtube_transcript_api._errors import RequestBlocked

        attempts = MAX_BLOCKED_ATTEMPTS if self._proxy.mode == "webshare_sticky" else 1
        last_blocked: RequestBlocked | None = None
        for attempt in range(attempts):
            if attempt > 0 or self._proxy.session_id is None:
                self._proxy.new_session()
            try:
                return operation()
            except RequestBlocked as exc:  # IpBlocked subclasses RequestBlocked
                last_blocked = exc
        # The loop only exhausts after catching a block every attempt.
        assert last_blocked is not None
        raise YtMdError.ip_blocked(_blocked_message(last_blocked)) from last_blocked

    def fetch_captions(
        self, video_id: str, languages: list[str], allow_translation: bool
    ) -> CaptionResult:
        """Resolve and fetch the best track; IP blocks retry on fresh sessions."""
        return self._run_with_fresh_session_retries(
            lambda: self._fetch_captions_once(video_id, languages, allow_translation)
        )

    def _fetch_captions_once(
        self, video_id: str, languages: list[str], allow_translation: bool
    ) -> CaptionResult:
        """One attempt: resolve manual -> generated -> (optional) translated, fetch."""
        from youtube_transcript_api._errors import (
            CouldNotRetrieveTranscript,
            NoTranscriptFound,
            RequestBlocked,
        )

        langs = list(languages) if languages else list(DEFAULT_LANGUAGES)
        transcript_list = self._list(video_id)

        track: Transcript | None = None
        tier: ExtractionTier = "captions_manual"
        try:
            track = transcript_list.find_manually_created_transcript(langs)
            tier = "captions_manual"
        except NoTranscriptFound:
            track = None
        if track is None:
            try:
                track = transcript_list.find_generated_transcript(langs)
                tier = "captions_generated"
            except NoTranscriptFound:
                track = None
        source_language = ""
        if track is None and allow_translation:
            for candidate in transcript_list:
                if candidate.is_translatable:
                    source_language = candidate.language_code
                    track = candidate.translate(langs[0])
                    tier = "captions_translated"
                    break
        if track is None:
            raise YtMdError.captions_unavailable(
                f"no caption track matched languages {langs}"
                + (" (translation allowed)" if allow_translation else "")
            )
        if not source_language:
            source_language = track.language_code

        try:
            fetched = track.fetch()
        except RequestBlocked:
            # Raw on purpose: the fresh-session retry loop decides (the signed
            # caption baseUrl request can be blocked too, not just the list).
            raise
        except CouldNotRetrieveTranscript as exc:
            self._raise_mapped(exc)
        except Exception as exc:
            raise YtMdError.captions_unavailable(
                f"caption fetch failed ({type(exc).__name__})"
            ) from exc

        try:
            # Network-influenced raw data: no parse failure here may escape as
            # an internal error (round-2 Task 2, pattern c).
            segments = [
                Segment(
                    start=float(raw["start"]),
                    end=float(raw["start"]) + float(raw["duration"]),
                    text=str(raw["text"]),
                )
                for raw in fetched.to_raw_data()
            ]
            language = str(fetched.language_code)
        except Exception as exc:
            raise YtMdError.captions_unavailable(
                f"caption data was malformed ({type(exc).__name__})"
            ) from exc
        return CaptionResult(
            segments=segments,
            language=language,
            source_language=source_language,
            is_translated=tier == "captions_translated",
            tier=tier,
        )

    def list_languages(self, video_id: str) -> CaptionLanguages:
        """List manual and generated caption language codes for a video."""
        return self._run_with_fresh_session_retries(lambda: self._list_languages_once(video_id))

    def _list_languages_once(self, video_id: str) -> CaptionLanguages:
        """One attempt at listing the available caption language codes."""
        transcript_list = self._list(video_id)
        manual: list[str] = []
        generated: list[str] = []
        for track in transcript_list:
            if track.is_generated:
                generated.append(track.language_code)
            else:
                manual.append(track.language_code)
        return CaptionLanguages(manual=manual, generated=generated)
