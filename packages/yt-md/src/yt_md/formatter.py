"""Markdown note formatting with an explicit untrusted-content boundary.

Writes ``<output_dir>/<video_id>-<slug>.md`` with deterministic YAML
frontmatter that conforms to ``schemas/yt-md-note.schema.json`` (the test suite
validates emitted notes against that schema; the runtime constructs each field
to match its pattern — e.g. ``upload_date`` is normalized to the schema's date
pattern — rather than running a JSON-Schema validator), an explicit
UNTRUSTED_EXTERNAL_TRANSCRIPT BEGIN/END marker pair (correction 25: one HTML
comment is not a boundary), a linked TOC with timestamps, and ~45-second
utterance paragraphs grouped under creator chapters (or synthetic 5-minute
windows when absent).

Security rules implemented here:
- ``<!--``, ``-->``, and the marker text itself are neutralized inside
  transcript text so a hostile transcript cannot forge an early END marker.
- Titles, channel names, and chapter names are untrusted too: newlines and
  Markdown control characters are stripped from every heading.
- ``source_url`` and the ``inline_preview`` are untrusted as well: comment
  markers are neutralized and the URL is kept on one line before use.
- Frontmatter is emitted with ``yaml.safe_dump`` (a SAFE dumper), and every
  frontmatter string value is forced onto a single line (whitespace collapsed)
  so the emitted YAML always re-parses byte-identically (round-trip safety).
- ``sha256`` hashes everything after the closing frontmatter ``---``
  (UTF-8, LF); ``estimated_tokens = ceil(word_count * 1.3)`` (correction 26).
- Writes go to a temporary file in the target folder, then rename
  (correction 24).
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from yt_md.models import Chapter, ExtractionTier, Segment, normalize_upload_date

FRONTMATTER_SCHEMA_VERSION = "1.0"
CONTENT_TRUST = "untrusted_external"
MARKER_TEXT = "UNTRUSTED_EXTERNAL_TRANSCRIPT"
BEGIN_MARKER = f"<!-- {MARKER_TEXT} BEGIN -->"
END_MARKER = f"<!-- {MARKER_TEXT} END -->"

#: Utterance paragraphs target ~45 seconds; synthetic windows are 5 minutes.
PARAGRAPH_TARGET_SECONDS = 45.0
SYNTHETIC_WINDOW_SECONDS = 300.0
MAX_INLINE_PREVIEW_CHARS = 2000
MAX_SLUG_CHARS = 60

_HEADING_CONTROL_CHARS = frozenset("#<>[]*_`|")
_CHAPTER_HEADING_RE = re.compile(r"^## (\d{2}:\d{2}:\d{2}) — (.+)$")


@dataclass(frozen=True)
class ChapterHeading:
    """A chapter heading with its accurate 1-based line number in the note."""

    title: str
    start_seconds: float
    start_hms: str
    heading_line: int


@dataclass(frozen=True)
class NoteWriteResult:
    """The outcome of writing one note file."""

    output_path: Path
    title: str
    channel: str
    sha256: str
    word_count: int
    estimated_tokens: int
    chapters: list[ChapterHeading]
    inline_preview: str


def hms(seconds: float) -> str:
    """Format seconds as HH:MM:SS (schema pattern ``^[0-9]{2}:[0-9]{2}:[0-9]{2}$``)."""
    total = max(0, round(seconds))
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def hms_to_seconds(text: str) -> float:
    """Parse an HH:MM:SS timestamp back into seconds."""
    hours, minutes, seconds = (int(part) for part in text.split(":"))
    return float(hours * 3600 + minutes * 60 + seconds)


def slugify(text: str) -> str:
    """A filename-safe slug for the note file name."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:MAX_SLUG_CHARS].strip("-")
    return slug or "note"


def github_anchor(text: str) -> str:
    """GitHub-style heading anchor: lowercase, drop punctuation, spaces to hyphens."""
    kept = "".join(ch for ch in text.lower() if ch.isalnum() or ch in " -_")
    return kept.replace(" ", "-")


def sanitize_heading(text: str) -> str:
    """Strip newlines and Markdown control characters from untrusted heading text."""
    spaced = "".join(" " if ch in "\r\n\t" else ch for ch in text)
    stripped = "".join(ch for ch in spaced if ch not in _HEADING_CONTROL_CHARS)
    collapsed = " ".join(stripped.split())
    return collapsed or "Untitled"


def neutralize(text: str) -> str:
    """Neutralize HTML comment openers/closers and the marker text itself."""
    return (
        text.replace(MARKER_TEXT, "UNTRUSTED EXTERNAL TRANSCRIPT")
        .replace("<!--", "&lt;!--")
        .replace("-->", "--&gt;")
    )


def clean_heading(text: str) -> str:
    """Full treatment for untrusted heading-ish strings (titles, channels, chapters)."""
    return neutralize(sanitize_heading(text))


def _single_line(text: str) -> str:
    """Collapse all whitespace so a value stays on one line (YAML round-trip)."""
    return " ".join(text.split())


def clean_field(text: str) -> str:
    """Single-line, marker-neutral treatment for untrusted non-heading fields.

    Collapses whitespace (kills embedded newlines so YAML frontmatter round-trips
    and the value cannot inject body lines) and neutralizes HTML comment
    openers/closers and the marker text. Unlike :func:`clean_heading`, it keeps
    Markdown punctuation that is legitimate inside URLs (``_``, ``#``, ...).
    """
    return neutralize(_single_line(text))


def split_note(text: str) -> tuple[dict[str, Any], str]:
    """Split a note into (frontmatter mapping, body text after the closing ---)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("note does not open with a frontmatter '---' line")
    close = -1
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            close = index
            break
    if close < 0:
        raise ValueError("frontmatter is not closed by a '---' line")
    data = yaml.safe_load("".join(lines[1:close]))
    if not isinstance(data, dict):
        raise ValueError("frontmatter is not a mapping")
    return data, "".join(lines[close + 1 :])


def body_sha256(body: str) -> str:
    """The correction-26 hash: everything after the closing frontmatter ---."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def parse_chapter_headings(text: str) -> list[ChapterHeading]:
    """Chapter headings with accurate 1-based line numbers (used on cache hits)."""
    headings: list[ChapterHeading] = []
    for index, line in enumerate(text.splitlines()):
        match = _CHAPTER_HEADING_RE.match(line)
        if match is not None:
            headings.append(
                ChapterHeading(
                    title=match.group(2),
                    start_seconds=hms_to_seconds(match.group(1)),
                    start_hms=match.group(1),
                    heading_line=index + 1,
                )
            )
    return headings


def _assign_chapters(
    segments: list[Segment], creator_chapters: list[Chapter]
) -> list[tuple[Chapter, list[Segment]]]:
    """Group segments under creator chapters, or synthetic 5-minute windows."""
    if creator_chapters:
        chapters = sorted(creator_chapters, key=lambda chapter: chapter.start_seconds)
        groups: list[list[Segment]] = [[] for _ in chapters]
        for segment in segments:
            index = 0
            for position, chapter in enumerate(chapters):
                if segment.start >= chapter.start_seconds:
                    index = position
                else:
                    break
            groups[index].append(segment)
        return list(zip(chapters, groups, strict=True))
    windows: dict[int, list[Segment]] = {}
    for segment in segments:
        windows.setdefault(int(segment.start // SYNTHETIC_WINDOW_SECONDS), []).append(segment)
    return [
        (
            Chapter(
                title=f"Part {index + 1}",
                start_seconds=float(index * SYNTHETIC_WINDOW_SECONDS),
            ),
            windows[index],
        )
        for index in sorted(windows)
    ]


def _paragraphs(segments: list[Segment]) -> list[tuple[float, str]]:
    """Group segments into ~45-second utterance paragraphs."""
    paragraphs: list[tuple[float, str]] = []
    current: list[Segment] = []
    for segment in segments:
        if current and segment.end - current[0].start > PARAGRAPH_TARGET_SECONDS:
            paragraphs.append(_flush_paragraph(current))
            current = []
        current.append(segment)
    if current:
        paragraphs.append(_flush_paragraph(current))
    return paragraphs


def _flush_paragraph(group: list[Segment]) -> tuple[float, str]:
    # Collapse all whitespace (kills embedded newlines and heading injection),
    # then neutralize comment openers/closers and the marker text.
    raw = " ".join(segment.text for segment in group)
    collapsed = " ".join(raw.split())
    return group[0].start, neutralize(collapsed)


def _build_body(
    *,
    title: str,
    channel: str,
    source_url: str,
    duration_seconds: int,
    tier: ExtractionTier,
    language: str,
    chapters: list[tuple[Chapter, list[Segment]]],
) -> tuple[list[str], list[int]]:
    """Build body lines and the body-line index of each chapter heading."""
    lines: list[str] = ["", BEGIN_MARKER, "", f"# {title}", ""]
    lines.append(f"* **Source**: {source_url}")
    lines.append(
        f"* **Channel**: {channel} | **Duration**: {hms(duration_seconds)} "
        f"| **Tier**: {tier} ({language})"
    )
    lines += ["", "## Chapters", ""]
    for position, (chapter, _) in enumerate(chapters, start=1):
        heading_text = f"{hms(chapter.start_seconds)} — {chapter.title}"
        lines.append(f"{position}. [{heading_text}](#{github_anchor(heading_text)})")
    lines.append("")
    heading_indices: list[int] = []
    for chapter, chapter_segments in chapters:
        heading_text = f"{hms(chapter.start_seconds)} — {chapter.title}"
        heading_indices.append(len(lines))
        lines.append(f"## {heading_text}")
        lines.append("")
        for start, text in _paragraphs(chapter_segments):
            lines.append(f"[{hms(start)}] {text}")
            lines.append("")
    lines.append(END_MARKER)
    return lines, heading_indices


def write_note(
    output_dir: Path,
    *,
    video_id: str,
    source_url: str,
    title: str,
    channel: str,
    upload_date: str,
    duration_seconds: int,
    tier: ExtractionTier,
    asr_model: str | None,
    language: str,
    source_language: str,
    is_translated: bool,
    segments: list[Segment],
    creator_chapters: list[Chapter],
    extracted_at_utc: str,
    quality_status: str | None = None,
    quality_warnings: list[str] | None = None,
) -> NoteWriteResult:
    """Write one note file atomically and return its index data.

    ``quality_status`` / ``quality_warnings`` (round-4 M1) are OPT-IN: when
    None (the default) no quality keys are emitted, so notes written before
    the fields existed keep their exact frontmatter shape. When provided,
    they are emitted as optional frontmatter properties declared in
    schemas/yt-md-note.schema.json.
    """
    if quality_status is not None and quality_status not in ("pass", "warning", "fail"):
        raise ValueError(f"quality_status must be one of pass/warning/fail, got {quality_status!r}")
    safe_title = clean_heading(title)
    safe_channel = clean_heading(channel)
    safe_source_url = clean_field(source_url)
    chapters = [
        (Chapter(title=clean_heading(chapter.title), start_seconds=chapter.start_seconds), group)
        for chapter, group in _assign_chapters(segments, creator_chapters)
    ]

    body_lines, heading_indices = _build_body(
        title=safe_title,
        channel=safe_channel,
        source_url=safe_source_url,
        duration_seconds=duration_seconds,
        tier=tier,
        language=language,
        chapters=chapters,
    )
    body_text = "\n".join(body_lines) + "\n"
    sha256 = body_sha256(body_text)
    word_count = sum(len(segment.text.split()) for segment in segments)

    frontmatter: dict[str, Any] = {
        "schema_version": FRONTMATTER_SCHEMA_VERSION,
        "video_id": video_id,
        "source_url": safe_source_url,
        "title": safe_title,
        "channel": safe_channel,
        "upload_date": normalize_upload_date(upload_date),
        "duration_seconds": duration_seconds,
        "duration_hms": hms(duration_seconds),
        "extraction_tier": tier,
        "asr_model": asr_model,
        "language": language,
        "source_language": source_language,
        "is_translated": is_translated,
        "chapter_count": len(chapters),
        "word_count": word_count,
        "estimated_tokens": math.ceil(word_count * 1.3),
        "extracted_at_utc": extracted_at_utc,
        "content_trust": CONTENT_TRUST,
        "sha256": sha256,
    }
    if quality_status is not None:
        frontmatter["quality_status"] = quality_status
    if quality_warnings is not None:
        # Single-line each message so the YAML round-trip stays line-based.
        frontmatter["quality_warnings"] = [
            _single_line(str(warning)) for warning in quality_warnings
        ]
    # Round-trip safety: force EVERY frontmatter string onto a single line
    # (whitespace collapsed) so yaml.safe_dump always emits a single-line scalar
    # that split_note re-parses byte-identically. A value with an embedded
    # newline would otherwise be emitted as a multi-line quoted scalar that the
    # line-based frontmatter split can mis-parse.
    frontmatter = {
        key: (_single_line(value) if isinstance(value, str) else value)
        for key, value in frontmatter.items()
    }
    # SAFE dumper (correction 25); fixed key order, no line wrapping.
    yaml_text = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True, width=2**20)
    yaml_lines = yaml_text.splitlines()
    frontmatter_line_count = 2 + len(yaml_lines)  # opening ---, fields, closing ---
    full_lines = ["---", *yaml_lines, "---", *body_lines]
    file_text = "\n".join(full_lines) + "\n"

    chapter_headings = [
        ChapterHeading(
            title=chapter.title,
            start_seconds=chapter.start_seconds,
            start_hms=hms(chapter.start_seconds),
            heading_line=frontmatter_line_count + body_index + 1,
        )
        for (chapter, _), body_index in zip(chapters, heading_indices, strict=True)
    ]

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{video_id}-{slugify(safe_title)}.md"
    # Correction 24: write to a temporary file in the target folder, then rename.
    fd, tmp_name = tempfile.mkstemp(dir=output_dir, prefix=".yt-md-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(file_text.encode("utf-8"))
        os.replace(tmp_name, output_path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    # The preview is untrusted transcript text returned over MCP/CLI; neutralize
    # comment markers (the same treatment body text gets) so it cannot forge
    # boundary markers, then bound it. Neutralizing first keeps the result within
    # the character budget even when escaping lengthens the text.
    preview_source = neutralize(" ".join(segment.text for segment in segments))
    return NoteWriteResult(
        output_path=output_path,
        title=safe_title,
        channel=safe_channel,
        sha256=sha256,
        word_count=word_count,
        estimated_tokens=math.ceil(word_count * 1.3),
        chapters=chapter_headings,
        inline_preview=preview_source[:MAX_INLINE_PREVIEW_CHARS],
    )
