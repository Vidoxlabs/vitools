"""Research Reference Table (RRT) generator: ``yt-md index <source>`` (round-3 M4).

Builds the owner's Research Reference Table OFFLINE from local data only — no
network, no YouTube probes:

- **Inputs**: a source manifest in the SAME formats ``yt-md batch`` accepts
  (plain text one-URL-per-line, JSON, CSV with optional ``ref_id``/``title``/
  ``url``/``video_id``/``date_added``) — parsed by the SHARED
  ``batch.load_manifest`` (one implementation, one error behavior) — plus
  ``--output-dir`` (the notes directory, default ``./notes/transcripts``).
  Manifest rows are joined with ``output_dir/*.md`` notes by the note
  frontmatter's ``video_id`` (read with ``formatter.split_note``, the same
  reader the pipeline cache uses).
- **Rows**: every manifest row appears IN MANIFEST ORDER (duplicates kept —
  the manifest is the source of truth), including pending rows with no note on
  disk. Ref ID: the manifest ``ref_id`` when present, otherwise the row's
  1-based manifest position formatted ``RRT-001``, ``RRT-002``, … (stable for a
  given manifest). Status precedence: note on disk → ``Transcript Ready``; else
  the M2 batch state file (``.yt-md-batch-state.json``) records ``ip_blocked``
  → ``IP Blocked``; else → ``Pending``. Date Added: manifest ``date_added``,
  else the note's ``extracted_at_utc`` date, else its ``upload_date``, else
  empty. Title: manifest ``title``, else the note frontmatter ``title``, else
  the video ID.
- **Transcript File Link**: a LOCAL RELATIVE POSIX path from the generated
  output file's directory to the note (so the folder stays portable when
  moved/zipped); empty for pending rows. On stdout the link base is the
  current working directory.
- **Output**: HTML (static, no JS/external assets, all untrusted text
  HTML-escaped, hrefs always the canonical https watch URL — never a
  frontmatter/manifest URL), Markdown (``[title](url)`` links), or CSV (plain
  values, proper quoting; title and URL are separate columns because CSV has
  no hyperlinks). Selected by ``--format`` or inferred from the output file
  extension; written to ``--output`` (atomically, temp file + ``os.replace``)
  or to stdout when omitted (default format HTML). Output is deterministic
  (no timestamp) so the RRT diffs cleanly in version control.
- **Orphan notes** (``.md`` files whose frontmatter ``video_id`` is not in the
  manifest) are listed to stderr as a warning and EXCLUDED from the table.
  Notes with unreadable frontmatter or no valid ``video_id`` are also warned
  about and skipped (they cannot be joined).
- **Errors**: malformed manifest rows and unreadable/corrupt batch state files
  raise the shared ``YT_BATCH_MANIFEST_INVALID`` (exit 2) naming the row/file;
  output-path problems (traversal, outside the workspace, unwritable target,
  unknown format) raise ``YT_OUTPUT_PATH_UNSAFE`` (exit 2) with an index-specific
  remediation. Never a traceback.

CLI-only in M4: no MCP tool exposes the index (recorded in docs/decisions.md).
Module level is stdlib-only plus the light yt_md modules (correction 16);
``yt_md.pipeline`` (workspace/output-dir resolution) and ``yt_md.formatter``
(``split_note``) are imported lazily inside functions, exactly like
``yt_md.batch`` imports the pipeline lazily.

Round-3 M5: the row-computation half of this module is exposed as
:func:`collect_rrt_rows` so the ``yt-md sheets sync`` command computes the
SAME RRT rows (same manifest parser, same note join, same status precedence)
before uploading them — one join implementation, two frontends.
"""

from __future__ import annotations

import contextlib
import csv
import html
import io
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from yt_md import batch
from yt_md.errors import YtMdError
from yt_md.models import DEFAULT_OUTPUT_DIR, UPLOAD_DATE_PATTERN
from yt_md.urls import canonical_url, parse_video_id

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Mapping
    from typing import Any, TextIO

OutputFormat = Literal["html", "markdown", "csv"]
OUTPUT_FORMATS: tuple[str, ...] = ("html", "markdown", "csv")

#: The RRT Status column values (public: shared with the M5 sheets sync).
STATUS_READY = "Transcript Ready"
STATUS_PENDING = "Pending"
STATUS_IP_BLOCKED = "IP Blocked"

#: RRT column headers for HTML/Markdown (the five sheet columns).
RRT_HEADERS: tuple[str, ...] = (
    "Ref ID",
    "YouTube Video Link",
    "Transcript File Link",
    "Status",
    "Date Added",
)
#: CSV carries title and URL as separate plain columns (CSV has no hyperlinks).
CSV_HEADERS: tuple[str, ...] = (
    "Ref ID",
    "Title",
    "Video URL",
    "Transcript File Link",
    "Status",
    "Date Added",
)

_EXTENSION_FORMATS: dict[str, OutputFormat] = {
    ".html": "html",
    ".htm": "html",
    ".md": "markdown",
    ".markdown": "markdown",
    ".csv": "csv",
}
_DATE_RE = re.compile(UPLOAD_DATE_PATTERN)

_FORMAT_REMEDIATION = (
    "Pass --format html, --format markdown, or --format csv, or use a "
    ".html/.md/.csv output filename."
)
_WRITE_REMEDIATION = (
    "Choose a writable output path inside the workspace (or pass "
    "--allow-external-output for a path outside it), then re-run the same command."
)


@dataclass(frozen=True)
class IndexOptions:
    """Options for one ``yt-md index`` run."""

    output_dir: str = DEFAULT_OUTPUT_DIR
    #: RRT output file path (resolved like --output-dir); None writes to stdout.
    output: str | None = None
    #: "html" | "markdown" | "csv"; None infers from the output extension.
    output_format: str | None = None
    allow_external_output: bool = False


@dataclass(frozen=True)
class IndexRow:
    """One RRT row (one manifest entry, in manifest order)."""

    ref_id: str
    title: str
    url: str  # canonical https watch URL (never an untrusted href)
    transcript_link: str  # POSIX relative path to the note, or "" when pending
    status: str  # "Transcript Ready" | "Pending" | "IP Blocked"
    date_added: str


@dataclass(frozen=True)
class IndexSummary:
    """The built table plus where it was written."""

    rows: list[IndexRow]
    orphans: list[str]  # note file names excluded (not in the manifest)
    output_format: str
    output_path: Path | None  # None when the table went to stdout
    exit_code: int = 0


@dataclass(frozen=True)
class RrtJoin:
    """The computed RRT join, shared by ``yt-md index`` and ``yt-md sheets sync``.

    Round-3 M5: ``note_paths`` maps each joinable note's frontmatter
    ``video_id`` to its path on disk so the sheets sync can upload exactly
    the notes the join marked ``Transcript Ready``.
    """

    entries: list[batch.BatchEntry]
    rows: list[IndexRow]
    note_paths: dict[str, Path]
    orphans: list[str]
    output_dir: Path
    source_name: str


@dataclass(frozen=True)
class _NoteInfo:
    """The joinable fields read from one note's frontmatter."""

    path: Path
    title: str | None
    date: str


# --- Helpers ------------------------------------------------------------------------


def _esc(text: str) -> str:
    """HTML-escape untrusted text (quotes too, for attribute safety)."""
    return html.escape(text, quote=True)


def _output_usage_error(message: str, remediation: str) -> YtMdError:
    """An exit-2 usage error about the index output target."""
    return YtMdError.of("YT_OUTPUT_PATH_UNSAFE", message, remediation)


def _resolve_format(options: IndexOptions) -> OutputFormat:
    """--format wins; else infer from the output extension; stdout defaults to HTML."""
    raw = (options.output_format or "").strip().lower()
    if raw:
        if raw not in OUTPUT_FORMATS:
            raise _output_usage_error(
                f"unknown index output format {options.output_format!r}; "
                f"expected one of {list(OUTPUT_FORMATS)}",
                _FORMAT_REMEDIATION,
            )
        return cast(OutputFormat, raw)
    if options.output is None:
        return "html"
    suffix = Path(options.output).suffix.lower()
    inferred = _EXTENSION_FORMATS.get(suffix)
    if inferred is None:
        raise _output_usage_error(
            f"cannot infer the index output format from {Path(options.output).name!r} "
            f"(extension {suffix!r}); pass --format explicitly",
            _FORMAT_REMEDIATION,
        )
    return inferred


def _resolve_output_path(workspace: Path, output: str, allow_external: bool) -> Path:
    """Resolve the RRT file path with the same containment rules as --output-dir.

    The PARENT directory goes through ``pipeline.resolve_output_dir`` (traversal,
    blocked-folder, symlink, and workspace-containment checks); the file name is
    appended after. Lazily imports the pipeline (correction 16).
    """
    from yt_md.pipeline import resolve_output_dir

    raw = Path(output).expanduser()
    name = raw.name
    if not name:
        raise _output_usage_error(
            f"index output path {output!r} does not name a file", _WRITE_REMEDIATION
        )
    parent = resolve_output_dir(workspace, str(raw.parent), allow_external)
    return parent / name


def _note_date(frontmatter: Mapping[str, Any]) -> str:
    """The note's date: extracted_at_utc's date part, else upload_date, else ""."""
    extracted = frontmatter.get("extracted_at_utc")
    if isinstance(extracted, str):
        candidate = extracted.strip()[:10]
        if _DATE_RE.fullmatch(candidate):
            return candidate
    upload = frontmatter.get("upload_date")
    if isinstance(upload, str) and _DATE_RE.fullmatch(upload.strip()):
        return upload.strip()
    return ""


def _scan_notes(output_dir: Path, err: TextIO) -> dict[str, _NoteInfo]:
    """Map frontmatter video_id -> note info for every joinable ``*.md`` note.

    Notes with unreadable frontmatter, no valid ``video_id``, or a duplicate
    video_id are warned about on stderr and skipped (first in sorted filename
    order wins). Lazily imports ``formatter.split_note`` (correction 16).
    """
    from yt_md.formatter import split_note

    notes: dict[str, _NoteInfo] = {}
    if not output_dir.is_dir():
        return notes
    for path in sorted(output_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            print(
                f"index: warning: cannot read note {path.name} "
                f"({exc.strerror or type(exc).__name__}); skipping",
                file=err,
            )
            continue
        try:
            frontmatter, _body = split_note(text)
        except ValueError as exc:
            print(
                f"index: warning: note {path.name} has unreadable frontmatter ({exc}); skipping",
                file=err,
            )
            continue
        raw_id = frontmatter.get("video_id")
        video_id: str | None = None
        if isinstance(raw_id, str):
            try:
                video_id = parse_video_id(raw_id)
            except YtMdError:
                video_id = None
        if video_id is None:
            print(
                f"index: warning: note {path.name} has no valid video_id in its "
                "frontmatter; skipping",
                file=err,
            )
            continue
        if video_id in notes:
            print(
                f"index: warning: duplicate note for {video_id}: keeping "
                f"{notes[video_id].path.name}, ignoring {path.name}",
                file=err,
            )
            continue
        raw_title = frontmatter.get("title")
        title = raw_title.strip() if isinstance(raw_title, str) else ""
        notes[video_id] = _NoteInfo(
            path=path,
            title=title or None,
            date=_note_date(frontmatter),
        )
    return notes


def _relative_link(note_path: Path, base: Path) -> str:
    """POSIX-style relative path from ``base`` to the note (portable when zipped)."""
    try:
        relative = os.path.relpath(note_path, base)
    except ValueError:
        # Different drives on Windows: fall back to the absolute POSIX path.
        return note_path.as_posix()
    return Path(relative).as_posix()


def _build_rows(
    entries: list[batch.BatchEntry],
    notes: dict[str, _NoteInfo],
    state: batch.BatchState,
    link_base: Path,
) -> list[IndexRow]:
    """One row per manifest entry, in manifest order (duplicates kept)."""
    rows: list[IndexRow] = []
    for position, entry in enumerate(entries, start=1):
        note = notes.get(entry.video_id)
        if note is not None:
            status = STATUS_READY
        elif state.status_of(entry.video_id) == "ip_blocked":
            status = STATUS_IP_BLOCKED
        else:
            status = STATUS_PENDING
        title = entry.title or (note.title if note is not None else None) or entry.video_id
        date_added = entry.date_added or (note.date if note is not None else "")
        rows.append(
            IndexRow(
                ref_id=entry.ref_id or f"RRT-{position:03d}",
                title=title,
                url=canonical_url(entry.video_id),
                transcript_link=(_relative_link(note.path, link_base) if note is not None else ""),
                status=status,
                date_added=date_added,
            )
        )
    return rows


def _subtitle(source_name: str, rows: list[IndexRow]) -> str:
    ready = sum(1 for row in rows if row.status == STATUS_READY)
    pending = sum(1 for row in rows if row.status == STATUS_PENDING)
    blocked = sum(1 for row in rows if row.status == STATUS_IP_BLOCKED)
    return (
        f"Generated offline by yt-md index from {source_name} — {len(rows)} references "
        f"({ready} transcript ready, {pending} pending, {blocked} IP blocked)."
    )


# --- Renderers ------------------------------------------------------------------------


def _render_html(source_name: str, rows: list[IndexRow]) -> str:
    """Fully static HTML: no JS, no external assets, everything untrusted escaped."""
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Research Reference Table (RRT)</title>",
        "</head>",
        "<body>",
        "<h1>Research Reference Table (RRT)</h1>",
        f"<p>{_esc(_subtitle(source_name, rows))}</p>",
        "<table>",
        "<thead>",
        "<tr>" + "".join(f"<th>{_esc(header)}</th>" for header in RRT_HEADERS) + "</tr>",
        "</thead>",
        "<tbody>",
    ]
    for row in rows:
        transcript_cell = (
            f'<td><a href="{_esc(row.transcript_link)}">{_esc(row.transcript_link)}</a></td>'
            if row.transcript_link
            else "<td></td>"
        )
        cells = [
            f"<td>{_esc(row.ref_id)}</td>",
            f'<td><a href="{_esc(row.url)}">{_esc(row.title)}</a></td>',
            transcript_cell,
            f"<td>{_esc(row.status)}</td>",
            f"<td>{_esc(row.date_added)}</td>",
        ]
        lines.append("<tr>" + "".join(cells) + "</tr>")
    lines += ["</tbody>", "</table>", "</body>", "</html>"]
    return "\n".join(lines) + "\n"


def _md_text(text: str) -> str:
    """One-line Markdown-table-safe text (pipes escaped, whitespace collapsed)."""
    return " ".join(text.split()).replace("|", "\\|")


def _md_link(text: str, href: str) -> str:
    """A Markdown inline link; angle-bracket the href when it needs it."""
    label = _md_text(text).replace("[", "\\[").replace("]", "\\]")
    if any(char in href for char in " ()<>"):
        return f"[{label}](<{href}>)"
    return f"[{label}]({href})"


def _render_markdown(source_name: str, rows: list[IndexRow]) -> str:
    lines = [
        "# Research Reference Table (RRT)",
        "",
        _md_text(_subtitle(source_name, rows)),
        "",
        "| " + " | ".join(RRT_HEADERS) + " |",
        "| " + " | ".join("---" for _ in RRT_HEADERS) + " |",
    ]
    for row in rows:
        transcript_cell = (
            _md_link(row.transcript_link, row.transcript_link) if row.transcript_link else ""
        )
        cells = [
            _md_text(row.ref_id),
            _md_link(row.title, row.url),
            transcript_cell,
            _md_text(row.status),
            _md_text(row.date_added),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _render_csv(rows: list[IndexRow]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for row in rows:
        writer.writerow(
            [row.ref_id, row.title, row.url, row.transcript_link, row.status, row.date_added]
        )
    return buffer.getvalue()


def _write_text_atomic(path: Path, text: str) -> None:
    """Correction-24 write: temp file in the target folder + os.replace.

    Any OSError (unwritable target, missing parent, target is a directory)
    becomes a clean exit-2 domain error — never a traceback.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(text.encode("utf-8"))
            os.replace(tmp_name, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
    except OSError as exc:
        raise _output_usage_error(
            f"cannot write index output to {path} ({exc.strerror or type(exc).__name__})",
            _WRITE_REMEDIATION,
        ) from exc


# --- The index runner -------------------------------------------------------------------


def collect_rrt_rows(
    source: str,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    *,
    allow_external_output: bool = False,
    link_base: Path | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    err: TextIO | None = None,
) -> RrtJoin:
    """Compute the RRT rows from the manifest + notes on disk (no rendering).

    The join shared by :func:`run_index` and the round-3 M5 sheets sync, so
    both compute the SAME table from the same inputs: manifest parsing via
    ``batch.load_manifest``, the note join via ``_scan_notes``/``_build_rows``,
    the batch-state status precedence, and the orphan warnings. Raises the
    same ``YtMdError`` usage errors as ``run_index`` (manifest, state,
    output-dir). ``link_base`` is the base for the rows' relative transcript
    links (defaults to the resolved cwd). Fully offline: no network I/O.
    """
    from yt_md.pipeline import resolve_output_dir, resolve_workspace

    err_stream = err if err is not None else sys.stderr
    resolved_env = dict(env) if env is not None else dict(os.environ)
    resolved_cwd = cwd if cwd is not None else Path.cwd()

    source_path = Path(source)
    entries = batch.load_manifest(source_path)
    if not entries:
        raise YtMdError.batch_manifest_invalid(
            f"manifest file {source_path} contains no videos (only comments or blank lines)"
        )
    workspace = resolve_workspace(resolved_env, resolved_cwd)
    resolved_output_dir = resolve_output_dir(workspace, output_dir, allow_external_output)

    notes = _scan_notes(resolved_output_dir, err_stream)
    state = batch.BatchState.load(resolved_output_dir / batch.BATCH_STATE_FILENAME)

    base = link_base if link_base is not None else resolved_cwd.resolve()
    rows = _build_rows(entries, notes, state, base)

    manifest_ids = {entry.video_id for entry in entries}
    orphans = sorted(
        info.path.name for video_id, info in notes.items() if video_id not in manifest_ids
    )
    for video_id, info in sorted(notes.items()):
        if video_id not in manifest_ids:
            print(
                f"index: warning: orphan note {info.path.name} (video_id {video_id}) "
                "is not in the manifest; excluded from the table",
                file=err_stream,
            )
    return RrtJoin(
        entries=entries,
        rows=rows,
        note_paths={video_id: info.path for video_id, info in notes.items()},
        orphans=orphans,
        output_dir=resolved_output_dir,
        source_name=source_path.name,
    )


def run_index(
    source: str,
    options: IndexOptions,
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> IndexSummary:
    """Build the RRT from the manifest + notes on disk and write it out.

    Raises ``YtMdError`` (exit 2) for manifest/state/output usage errors before
    anything is written. Fully offline: no network I/O of any kind. The rows
    come from :func:`collect_rrt_rows` (shared with the M5 sheets sync).
    """
    from yt_md.pipeline import resolve_workspace

    err_stream = err if err is not None else sys.stderr
    out_stream = out if out is not None else sys.stdout
    resolved_env = dict(env) if env is not None else dict(os.environ)
    resolved_cwd = cwd if cwd is not None else Path.cwd()

    output_format = _resolve_format(options)
    workspace = resolve_workspace(resolved_env, resolved_cwd)
    output_path: Path | None = None
    link_base = resolved_cwd.resolve()
    if options.output is not None:
        output_path = _resolve_output_path(workspace, options.output, options.allow_external_output)
        link_base = output_path.parent

    join = collect_rrt_rows(
        source,
        options.output_dir,
        allow_external_output=options.allow_external_output,
        link_base=link_base,
        env=resolved_env,
        cwd=resolved_cwd,
        err=err_stream,
    )
    rows = join.rows
    orphans = join.orphans
    source_name = join.source_name

    if output_format == "html":
        text = _render_html(source_name, rows)
    elif output_format == "markdown":
        text = _render_markdown(source_name, rows)
    else:
        text = _render_csv(rows)

    if output_path is not None:
        _write_text_atomic(output_path, text)
        destination = output_path.name
    else:
        out_stream.write(text)
        destination = "stdout"
    ready = sum(1 for row in rows if row.status == STATUS_READY)
    pending = sum(1 for row in rows if row.status == STATUS_PENDING)
    blocked = sum(1 for row in rows if row.status == STATUS_IP_BLOCKED)
    print(
        f"index summary: rows={len(rows)} ready={ready} pending={pending} "
        f"blocked={blocked} orphans={len(orphans)} -> {destination}",
        file=err_stream,
    )
    return IndexSummary(
        rows=rows,
        orphans=orphans,
        output_format=output_format,
        output_path=output_path,
        exit_code=0,
    )
