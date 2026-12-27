"""Tier 1 captions via youtube-transcript-api v1.x (RFC Section 4.2, Stage 2).

The library is imported lazily inside the methods that need it (correction
16) so ``initialize``/``tools/list``/``--version``/``doctor`` stay fast and
work even when the dependency is absent. Browser cookies are never used.

Exception mapping (blocked-IP handling BEFORE the general error):
``RequestBlocked``/``IpBlocked`` -> YT_IP_BLOCKED, ``VideoUnavailable`` and
friends -> YT_VIDEO_UNAVAILABLE, ``TranscriptsDisabled``/``NoTranscriptFound``
-> YT_CAPTIONS_UNAVAILABLE. Raw library exception text is never embedded in
error messages for blocker errors (it can contain request URLs); only the
exception class name is recorded.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, NoReturn, Protocol

from yt_md.errors import YtMdError
from yt_md.models import (
    DEFAULT_LANGUAGES,
    CaptionLanguages,
    CaptionResult,
    ExtractionTier,
    Segment,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Mapping

    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api._transcripts import Transcript, TranscriptList
    from youtube_transcript_api.proxies import ProxyConfig

#: Tiers resolve in order: manual -> generated -> (optional) translated.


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

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env: Mapping[str, str] = env if env is not None else os.environ

    def _build_api(self) -> YouTubeTranscriptApi:
        # Lazy import (correction 16): kept inside the function that needs it.
        from youtube_transcript_api import YouTubeTranscriptApi
        from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig

        proxy_config: ProxyConfig | None = None
        webshare_user = self._env.get("YT_MD_WEBSHARE_USER", "")
        webshare_pass = self._env.get("YT_MD_WEBSHARE_PASS", "")
        generic_url = self._env.get("YT_MD_PROXY_URL", "")
        if webshare_user and webshare_pass:
            proxy_config = WebshareProxyConfig(
                proxy_username=webshare_user,
                proxy_password=webshare_pass,
                retries_when_blocked=10,
            )
        elif generic_url:
            proxy_config = GenericProxyConfig(http_url=generic_url, https_url=generic_url)
        # Browser cookies are deliberately never configured.
        return YouTubeTranscriptApi(proxy_config=proxy_config)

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
        from youtube_transcript_api._errors import CouldNotRetrieveTranscript

        api = self._build_api()
        try:
            return api.list(video_id)
        except CouldNotRetrieveTranscript as exc:
            self._raise_mapped(exc)
        except Exception as exc:  # network-level failures (no library type)
            raise YtMdError.captions_unavailable(
                f"caption list request failed ({type(exc).__name__})"
            ) from exc

    def fetch_captions(
        self, video_id: str, languages: list[str], allow_translation: bool
    ) -> CaptionResult:
        """Resolve manual -> generated -> (optional) translated, then fetch."""
        from youtube_transcript_api._errors import (
            CouldNotRetrieveTranscript,
            NoTranscriptFound,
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
        transcript_list = self._list(video_id)
        manual: list[str] = []
        generated: list[str] = []
        for track in transcript_list:
            if track.is_generated:
                generated.append(track.language_code)
            else:
                manual.append(track.language_code)
        return CaptionLanguages(manual=manual, generated=generated)
