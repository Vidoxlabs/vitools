"""Resumable batch transcription: ``yt-md batch <source>`` (round-3 M2).

Processes a manifest of YouTube videos robustly against per-IP blocks:

- **Manifest formats** (chosen by file extension): plain text (one YouTube URL
  or 11-character video ID per line; blank lines and lines starting with ``#``
  are ignored), JSON (``.json``: an array of row objects, or an object with a
  ``videos``/``entries``/``rows``/``items``/``references`` array), and CSV
  (``.csv``: a header row with a ``url`` or ``video_id`` column). JSON/CSV rows
  carry optional ``ref_id``, ``title``, ``url``/``video_id``, ``date_added``
  fields; unknown extra fields/columns are ignored. A malformed row raises
  ``YT_BATCH_MANIFEST_INVALID`` (exit 2) naming the row — never a traceback.
- **State file + resume**: ``.yt-md-batch-state.json`` inside the output
  directory records per-video status (``pending`` / ``done`` + note filename /
  ``ip_blocked`` / ``failed`` + error code), keyed by video ID. It is written
  atomically (temp file + ``os.replace``) after each video. Re-running the same
  command skips ``done`` videos whose note file still exists and resumes the
  rest; ``--force-refresh`` re-processes everything.
- **Stop on IP block**: a ``YT_IP_BLOCKED`` failure records ``ip_blocked``,
  stops the batch immediately (later videos stay ``pending``), prints the exact
  resume command plus a per-IP/temporary reminder, and exits 5. Other domain
  errors record ``failed`` and processing continues. Unexpected (non-domain)
  exceptions propagate to the CLI's exit-1 internal-error boundary; the state
  file has already been persisted after each finished video.
- **Fresh sticky session per video**: M1's ``Transcriber.transcribe()`` mints
  one fresh proxy session per call (after the cache check), so the batch reuses
  ONE Transcriber and ONE ``ProxySessionResolver`` across all videos; skipped
  and cache-hit videos mint nothing. Tests seed the session-id source through
  the injected ``transcriber_factory``.
- **Per-video delay**: ``--delay-seconds N`` (float >= 0, default 1.0) is slept
  before each PROCESSED video except the first processed one; skipped videos
  neither sleep nor trigger a sleep.
- **Output**: progress lines and the final summary go to stderr (stdout stays
  clean). Exit codes: 0 all done/skipped, 5 stopped on IP block, 2
  usage/manifest/state errors, otherwise the first failed video's error code;
  1 via the existing internal-error boundary.

CLI-only in M2: no MCP tool exposes batch mode yet (recorded in
docs/decisions.md). Module level is stdlib-only plus the light yt_md modules
(correction 16); the pipeline is imported lazily inside ``run_batch``.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from yt_md.errors import YtMdError
from yt_md.models import (
    DEFAULT_BATCH_DELAY_SECONDS,
    DEFAULT_LANGUAGES,
    DEFAULT_OUTPUT_DIR,
)
from yt_md.urls import parse_video_id

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Mapping
    from typing import TextIO

    from yt_md.pipeline import TranscribeOptions, TranscribeResult

#: State file name inside the batch output directory.
BATCH_STATE_FILENAME = ".yt-md-batch-state.json"

_STATE_VERSION = 1
_STATUSES: tuple[str, ...] = ("pending", "done", "ip_blocked", "failed")
#: Top-level JSON keys accepted as the row array of an object-form manifest.
_JSON_ARRAY_KEYS: tuple[str, ...] = ("videos", "entries", "rows", "items", "references")


class BatchTranscriber(Protocol):
    """The seam run_batch drives; ``Transcriber`` satisfies it structurally."""

    def transcribe(self, options: TranscribeOptions) -> TranscribeResult:
        """Transcribe one video or raise YtMdError."""
        ...


@dataclass(frozen=True)
class BatchEntry:
    """One validated manifest row."""

    video_id: str
    url_or_id: str
    ref_id: str | None = None
    title: str | None = None
    date_added: str | None = None
    #: Human label for errors/progress, e.g. ``line 3`` or ``row 2 (ref_id RRT-001)``.
    row: str = ""


@dataclass(frozen=True)
class BatchOptions:
    """Options shared by every video of one batch run."""

    output_dir: str = DEFAULT_OUTPUT_DIR
    languages: list[str] = field(default_factory=lambda: list(DEFAULT_LANGUAGES))
    max_tier: Literal["captions", "asr"] = "asr"
    allow_translation: bool = False
    whisper_model: str | None = None
    force_refresh: bool = False
    allow_external_output: bool = False
    delay_seconds: float = DEFAULT_BATCH_DELAY_SECONDS
    #: Round-4 M1: passed through to every per-video TranscribeOptions.
    allow_low_quality: bool = False


@dataclass(frozen=True)
class BatchSummary:
    """Final counts plus the process exit code."""

    transcribed: int
    skipped: int
    failed: int
    blocked: int
    remaining: int
    exit_code: int


# --- Manifest parsing ------------------------------------------------------------


def _row_error(label: str, message: str) -> YtMdError:
    return YtMdError.batch_manifest_invalid(f"manifest {label}: {message}")


def _optional_text(row: Mapping[str, object], key: str, label: str) -> str | None:
    """An optional row field: scalars coerced to stripped text, else None."""
    value = row.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _row_error(label, f"field {key!r} must be a string, got {type(value).__name__}")
    text = str(value).strip()
    return text or None


def _entry_from_row(row: Mapping[str, object], base_label: str) -> BatchEntry:
    """Build one entry from a JSON object / CSV row; unknown keys are ignored."""
    ref_id = _optional_text(row, "ref_id", base_label)
    label = f"{base_label} (ref_id {ref_id})" if ref_id else base_label
    url = _optional_text(row, "url", label)
    video_id_text = _optional_text(row, "video_id", label)
    url_or_id = url or video_id_text
    if url_or_id is None:
        raise _row_error(label, "row has neither a 'url' nor a 'video_id' field")
    try:
        video_id = parse_video_id(url_or_id)
    except YtMdError as exc:
        raise _row_error(label, exc.message) from exc
    return BatchEntry(
        video_id=video_id,
        url_or_id=url_or_id,
        ref_id=ref_id,
        title=_optional_text(row, "title", label),
        date_added=_optional_text(row, "date_added", label),
        row=label,
    )


def _load_text_manifest(text: str) -> list[BatchEntry]:
    entries: list[BatchEntry] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        label = f"line {lineno}"
        try:
            video_id = parse_video_id(stripped)
        except YtMdError as exc:
            raise _row_error(label, exc.message) from exc
        entries.append(BatchEntry(video_id=video_id, url_or_id=stripped, row=label))
    return entries


def _load_json_manifest(text: str, path: Path) -> list[BatchEntry]:
    try:
        payload: object = json.loads(text)
    except json.JSONDecodeError as exc:
        raise YtMdError.batch_manifest_invalid(
            f"manifest file {path} is not valid JSON ({exc.msg} at line {exc.lineno})"
        ) from exc
    rows: object = payload
    if isinstance(payload, dict):
        rows = None
        for key in _JSON_ARRAY_KEYS:
            candidate = payload.get(key)
            if isinstance(candidate, list):
                rows = candidate
                break
        if rows is None:
            raise YtMdError.batch_manifest_invalid(
                f"manifest file {path} must be a JSON array of row objects, or an object "
                f"with one of the keys {list(_JSON_ARRAY_KEYS)} holding that array"
            )
    if not isinstance(rows, list):
        raise YtMdError.batch_manifest_invalid(
            f"manifest file {path} must be a JSON array of row objects"
        )
    entries: list[BatchEntry] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise _row_error(f"row {index}", f"expected a JSON object, got {type(row).__name__}")
        entries.append(_entry_from_row(row, f"row {index}"))
    return entries


def _load_csv_manifest(text: str, path: Path) -> list[BatchEntry]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise YtMdError.batch_manifest_invalid(f"manifest file {path} has no CSV header row")
    header = [name.strip() for name in reader.fieldnames if name is not None]
    if "url" not in header and "video_id" not in header:
        raise YtMdError.batch_manifest_invalid(
            f"manifest file {path} needs a 'url' or 'video_id' column (header: {header})"
        )
    entries: list[BatchEntry] = []
    for raw_row in reader:
        # DictReader maps missing fields to None and surplus fields to the None
        # key; both are ignored here. Fully empty rows are skipped gracefully.
        row: dict[str, object] = {}
        for key, value in raw_row.items():
            if key is None:
                continue
            row[key.strip()] = value
        if all(value is None or not str(value).strip() for value in row.values()):
            continue
        entries.append(_entry_from_row(row, f"row {reader.line_num}"))
    return entries


def load_manifest(path: Path) -> list[BatchEntry]:
    """Parse a batch manifest; raises YT_BATCH_MANIFEST_INVALID (exit 2) on error.

    The format is chosen by extension: ``.json`` and ``.csv`` select those
    parsers; every other extension is treated as plain text.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise YtMdError.batch_manifest_invalid(
            f"cannot read manifest file {path} ({exc.strerror or type(exc).__name__})"
        ) from exc
    suffix = path.suffix.lower()
    if suffix == ".json":
        return _load_json_manifest(text, path)
    if suffix == ".csv":
        return _load_csv_manifest(text, path)
    return _load_text_manifest(text)


# --- State file --------------------------------------------------------------------


class BatchState:
    """Per-video batch status persisted as JSON with atomic writes.

    The payload is ``{"version": 1, "videos": {<video_id>: {...}}}``; each
    video record carries ``status`` plus optional ``ref_id``/``title``/
    ``date_added``/``note``/``error``/``updated_at``. Unknown extra keys are
    preserved on load and ignored by the reader (forward compatibility).
    """

    def __init__(self, path: Path, videos: dict[str, dict[str, object]]) -> None:
        self._path = path
        self._videos = videos

    @classmethod
    def load(cls, path: Path) -> BatchState:
        """Load the state file; a missing file means an empty state.

        An unreadable or malformed file raises YT_BATCH_MANIFEST_INVALID
        (exit 2) naming the file — the batch never silently starts fresh over
        a corrupt state file.
        """
        if not path.exists():
            return cls(path, {})
        try:
            payload: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise YtMdError.batch_manifest_invalid(
                f"batch state file {path} is unreadable ({type(exc).__name__}); "
                "delete it to start the batch fresh"
            ) from exc
        version = payload.get("version") if isinstance(payload, dict) else None
        videos_raw = payload.get("videos") if isinstance(payload, dict) else None
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version != _STATE_VERSION
            or not isinstance(videos_raw, dict)
        ):
            raise YtMdError.batch_manifest_invalid(
                f"batch state file {path} has an unsupported shape; "
                "delete it to start the batch fresh"
            )
        videos: dict[str, dict[str, object]] = {}
        for key, value in videos_raw.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                raise YtMdError.batch_manifest_invalid(
                    f"batch state file {path} has a malformed video entry; "
                    "delete it to start the batch fresh"
                )
            if value.get("status") not in _STATUSES:
                raise YtMdError.batch_manifest_invalid(
                    f"batch state file {path} has an unknown status "
                    f"{value.get('status')!r} for {key}; delete it to start the batch fresh"
                )
            videos[key] = dict(value)
        return cls(path, videos)

    def status_of(self, video_id: str) -> str | None:
        """The recorded status for a video, or None when untracked."""
        record = self._videos.get(video_id)
        if record is None:
            return None
        status = record.get("status")
        return status if isinstance(status, str) else None

    def note_of(self, video_id: str) -> str | None:
        """The recorded note filename for a done video, or None."""
        record = self._videos.get(video_id)
        if record is None:
            return None
        note = record.get("note")
        return note if isinstance(note, str) else None

    def mark(
        self,
        entry: BatchEntry,
        status: str,
        *,
        note: str | None = None,
        error: str | None = None,
    ) -> None:
        """Record a new status for one video (in memory; call save())."""
        record: dict[str, object] = {
            "status": status,
            "ref_id": entry.ref_id,
            "title": entry.title,
            "date_added": entry.date_added,
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if note is not None:
            record["note"] = note
        if error is not None:
            record["error"] = error
        self._videos[entry.video_id] = record

    def save(self) -> None:
        """Atomically persist the state: temp file in the same dir + os.replace."""
        payload = {"version": _STATE_VERSION, "videos": self._videos}
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=f"{self._path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, self._path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise


# --- Output helpers ------------------------------------------------------------------


def _one_line(text: str, limit: int = 160) -> str:
    """Collapse whitespace and truncate untrusted text for one progress line."""
    cleaned = " ".join(text.split())
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def _entry_label(entry: BatchEntry) -> str:
    parts: list[str] = []
    if entry.ref_id:
        parts.append(entry.ref_id)
    if entry.title:
        parts.append(f'"{_one_line(entry.title, 80)}"')
    parts.append(entry.video_id)
    return " ".join(parts)


def _resume_command(argv: list[str] | None, source: str) -> str:
    """The exact command line that resumes the batch (shell-quoted)."""
    args = argv if argv else ["batch", source]
    return "yt-md " + " ".join(shlex.quote(arg) for arg in args)


def _transcribe_options(entry: BatchEntry, options: BatchOptions) -> TranscribeOptions:
    from yt_md.pipeline import TranscribeOptions

    return TranscribeOptions(
        url_or_id=entry.url_or_id,
        output_dir=options.output_dir,
        languages=list(options.languages),
        max_tier=options.max_tier,
        allow_translation=options.allow_translation,
        whisper_model=options.whisper_model,
        force_refresh=options.force_refresh,
        allow_external_output=options.allow_external_output,
        allow_low_quality=options.allow_low_quality,
    )


# --- The batch runner ----------------------------------------------------------------


def run_batch(
    source: str,
    options: BatchOptions,
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    transcriber_factory: Callable[[], BatchTranscriber] | None = None,
    sleep: Callable[[float], None] | None = None,
    argv: list[str] | None = None,
    err: TextIO | None = None,
) -> BatchSummary:
    """Process every manifest entry and return the summary with the exit code.

    Raises ``YtMdError`` (exit 2) for manifest/state usage errors before any
    video is processed. Unexpected non-domain exceptions from a video propagate
    (the CLI maps them to exit 1); the state file is already persisted after
    each finished video, so re-running resumes safely.
    """
    from yt_md.pipeline import Transcriber, resolve_output_dir, resolve_workspace

    err_stream = err if err is not None else sys.stderr
    resolved_env = dict(env) if env is not None else dict(os.environ)
    resolved_cwd = cwd if cwd is not None else Path.cwd()
    sleep_fn = sleep if sleep is not None else time.sleep

    source_path = Path(source)
    entries = load_manifest(source_path)
    if not entries:
        raise YtMdError.batch_manifest_invalid(
            f"manifest file {source_path} contains no videos (only comments or blank lines)"
        )

    # Duplicate video IDs are processed once (first occurrence wins).
    seen: set[str] = set()
    unique: list[BatchEntry] = []
    for entry in entries:
        if entry.video_id in seen:
            print(
                f"batch: ignoring duplicate entry for {entry.video_id} ({entry.row})",
                file=err_stream,
            )
            continue
        seen.add(entry.video_id)
        unique.append(entry)

    workspace = resolve_workspace(resolved_env, resolved_cwd)
    output_dir = resolve_output_dir(workspace, options.output_dir, options.allow_external_output)
    output_dir.mkdir(parents=True, exist_ok=True)
    state = BatchState.load(output_dir / BATCH_STATE_FILENAME)

    # Reconcile manifest against state: done videos with their note file still
    # present are skipped; everything else is (re)attempted and marked pending
    # up front, so an interrupted run leaves an accurate state file.
    total = len(unique)
    plans: list[tuple[BatchEntry, bool]] = []
    state_changed = False
    for entry in unique:
        will_attempt = True
        if not options.force_refresh and state.status_of(entry.video_id) == "done":
            note = state.note_of(entry.video_id)
            if note is not None and (output_dir / note).is_file():
                will_attempt = False
            else:
                print(
                    f"batch: state listed {entry.video_id} as done but note {note!r} "
                    "is missing; re-processing",
                    file=err_stream,
                )
        if will_attempt:
            state.mark(entry, "pending")
            state_changed = True
        plans.append((entry, will_attempt))
    if state_changed:
        state.save()

    def _default_factory() -> BatchTranscriber:
        # One Transcriber (and therefore one ProxySessionResolver) is shared by
        # the whole batch; M1 mints a fresh sticky session per transcribe()
        # call, so each processed video gets a fresh session id.
        return Transcriber(env=resolved_env, cwd=resolved_cwd)

    factory = transcriber_factory if transcriber_factory is not None else _default_factory
    transcriber: BatchTranscriber | None = None
    transcribed = 0
    skipped = 0
    failed = 0
    blocked = 0
    first_failure_exit: int | None = None
    attempted = 0
    stopped_at: int | None = None

    for index, (entry, will_attempt) in enumerate(plans, start=1):
        label = _entry_label(entry)
        if not will_attempt:
            skipped += 1
            print(f"batch [{index}/{total}] {label}: skipped (already done)", file=err_stream)
            continue
        if attempted > 0 and options.delay_seconds > 0:
            sleep_fn(options.delay_seconds)
        attempted += 1
        if transcriber is None:
            transcriber = factory()
        try:
            result = transcriber.transcribe(_transcribe_options(entry, options))
        except YtMdError as exc:
            if exc.code == "YT_IP_BLOCKED":
                # Stop immediately: the block is per-IP, and continuing would
                # only add load that can extend it. Later videos stay pending.
                state.mark(entry, "ip_blocked", error=exc.code)
                state.save()
                blocked += 1
                stopped_at = index
                print(
                    f"batch [{index}/{total}] {label}: ip_blocked [{exc.code}] — stopping batch",
                    file=err_stream,
                )
                remaining = total - index
                print(
                    f"batch stopped on IP block at [{index}/{total}] {label}; "
                    f"{remaining} video(s) not processed.",
                    file=err_stream,
                )
                print(
                    "the block is per-IP and usually temporary — wait before resuming; "
                    "do not retry immediately.",
                    file=err_stream,
                )
                print("resume later with the same command:", file=err_stream)
                print(f"  {_resume_command(argv, source)}", file=err_stream)
                break
            state.mark(entry, "failed", error=exc.code)
            state.save()
            failed += 1
            if first_failure_exit is None:
                first_failure_exit = exc.exit_code
            print(
                f"batch [{index}/{total}] {label}: failed [{exc.code}] {_one_line(exc.message)}",
                file=err_stream,
            )
            continue
        note_name = Path(result.output_path).name
        state.mark(entry, "done", note=note_name)
        state.save()
        if result.cache_hit:
            skipped += 1
            print(f"batch [{index}/{total}] {label}: skipped (cache hit)", file=err_stream)
        else:
            transcribed += 1
            print(f"batch [{index}/{total}] {label}: done -> {note_name}", file=err_stream)

    remaining = total - stopped_at if stopped_at is not None else 0
    if blocked:
        exit_code = 5
    elif first_failure_exit is not None:
        exit_code = first_failure_exit
    else:
        exit_code = 0
    print(
        f"batch summary: transcribed={transcribed} skipped={skipped} failed={failed} "
        f"blocked={blocked} remaining={remaining}",
        file=err_stream,
    )
    return BatchSummary(
        transcribed=transcribed,
        skipped=skipped,
        failed=failed,
        blocked=blocked,
        remaining=remaining,
        exit_code=exit_code,
    )
