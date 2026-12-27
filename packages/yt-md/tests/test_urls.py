"""URL parsing tests (RFC Section 4.2 Stage 0; build-prompt Part 7)."""

from __future__ import annotations

import pytest
from yt_md.errors import YtMdError
from yt_md.urls import canonical_url, parse_video_id

VIDEO_ID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url_or_id",
    [
        VIDEO_ID,
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
        f"https://youtube.com/watch?v={VIDEO_ID}",
        f"https://m.youtube.com/watch?v={VIDEO_ID}",
        f"https://www.youtube.com/watch?v={VIDEO_ID}&list=PLexample123",
        f"https://www.youtube.com/watch?v={VIDEO_ID}&t=42s",
        f"https://youtu.be/{VIDEO_ID}",
        f"https://youtu.be/{VIDEO_ID}?t=30",
        f"https://www.youtube.com/shorts/{VIDEO_ID}",
        f"https://www.youtube.com/live/{VIDEO_ID}",
        f"http://www.youtube.com/watch?v={VIDEO_ID}",
        f"  https://www.youtube.com/watch?v={VIDEO_ID}  ",
    ],
)
def test_accepted_forms(url_or_id: str) -> None:
    assert parse_video_id(url_or_id) == VIDEO_ID


@pytest.mark.parametrize(
    "url_or_id",
    [
        "",
        "   ",
        "short",
        "dQw4w9WgXc",  # 10 chars
        "dQw4w9WgXcQQ",  # 12 chars
        "dQw4w9WgXc!",  # invalid character
        "https://www.example.com/watch?v=dQw4w9WgXcQ",  # non-YouTube domain
        "https://vimeo.com/dQw4w9WgXcQ",
        "https://www.youtube.com/playlist?list=PLexample123",  # playlist-only
        "https://www.youtube.com/watch",  # watch without v=
        "https://www.youtube.com/feed/subscriptions",
        "https://youtu.be/",  # no id
        "https://youtu.be/short",
        "https://www.youtube.com/shorts/",  # no id
        "not-a-url-at-all",
        "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ",  # scheme without :// host parse
    ],
)
def test_rejected_forms(url_or_id: str) -> None:
    with pytest.raises(YtMdError) as excinfo:
        parse_video_id(url_or_id)
    assert excinfo.value.code == "YT_INVALID_URL"
    assert excinfo.value.exit_code == 2


@pytest.mark.parametrize(
    "url_or_id",
    [
        "-dQw4w9WgXcQ",  # leading hyphen: flag injection
        "--help",  # classic flag injection
        "-abcdefghijK",  # 11 chars, valid charset, but leading hyphen
        "--version=x",
    ],
)
def test_leading_hyphen_rejected_as_flag_injection(url_or_id: str) -> None:
    with pytest.raises(YtMdError) as excinfo:
        parse_video_id(url_or_id)
    assert excinfo.value.code == "YT_INVALID_URL"
    assert "hyphen" in excinfo.value.message


def test_url_form_with_leading_hyphen_id_rejected() -> None:
    with pytest.raises(YtMdError) as excinfo:
        parse_video_id("https://youtu.be/-dQw4w9WgXc")
    assert excinfo.value.code == "YT_INVALID_URL"


def test_canonical_url_roundtrip() -> None:
    assert canonical_url(VIDEO_ID) == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    with pytest.raises(YtMdError):
        canonical_url("-dQw4w9WgXc")
