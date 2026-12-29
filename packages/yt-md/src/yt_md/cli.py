"""The ``yt-md`` command-line interface.

Subcommands: ``transcribe``, ``metadata``, ``doctor``, ``batch``, ``index``,
``sheets sync``; plus ``--version``.
Exit codes per errors.py (0 success, 1 internal error, 2-7 taxonomy).
All logging/diagnostics go to stderr; stdout carries only command output
(``--json`` payloads or the human-readable summary).

Module level imports are stdlib-only (plus yt_md.errors/yt_md.models, which
are stdlib-only too) so ``yt-md --version`` and ``yt-md --help`` work even
in a bare ``--no-deps`` install; pydantic and the pipeline are imported
lazily inside ``main`` after argument parsing (correction 16).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from typing import TYPE_CHECKING

from yt_md import __version__
from yt_md.errors import EXIT_CODE_INTERNAL, YtMdError
from yt_md.models import DEFAULT_BATCH_DELAY_SECONDS, DEFAULT_LANGUAGES, DEFAULT_OUTPUT_DIR

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pydantic import BaseModel

    from yt_md.pipeline import MetadataResult, TranscribeResult


def _nonnegative_float(text: str) -> float:
    """argparse type for ``--delay-seconds``: a finite float >= 0."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid float value: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"must be a finite number >= 0, got {text!r}")
    return value


def _clamped_float(text: str, minimum: float, maximum: float) -> float:
    """argparse type: a finite float clamped into [minimum, maximum]."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid float value: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a finite number, got {text!r}")
    return min(max(value, minimum), maximum)


def _clamped_int(text: str, minimum: int, maximum: int) -> int:
    """argparse type: an int clamped into [minimum, maximum]."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid int value: {text!r}") from None
    return min(max(value, minimum), maximum)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt-md",
        description=(
            "Tiered YouTube-to-Markdown transcription (captions first, local Whisper fallback)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    transcribe = subparsers.add_parser("transcribe", help="transcribe a video into a Markdown note")
    transcribe.add_argument("url_or_id", help="YouTube URL or 11-character video ID")
    transcribe.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    transcribe.add_argument(
        "--languages", nargs="+", default=list(DEFAULT_LANGUAGES), metavar="LANG"
    )
    transcribe.add_argument("--max-tier", choices=["captions", "asr"], default="asr")
    transcribe.add_argument("--allow-translation", action="store_true")
    transcribe.add_argument("--whisper-model", default=None)
    transcribe.add_argument("--force-refresh", action="store_true")
    transcribe.add_argument("--allow-external-output", action="store_true")
    transcribe.add_argument(
        "--allow-low-quality",
        action="store_true",
        help=(
            "write the note even when the transcript quality gate fails "
            "(the quality status is recorded in the frontmatter and sidecar)"
        ),
    )
    transcribe.add_argument(
        "--emit-timeline",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "write a <note-stem>.timeline.json sidecar next to the note "
            "(default: enabled; use --no-emit-timeline to disable)"
        ),
    )
    transcribe.add_argument(
        "--keyframes",
        action="store_true",
        help="extract scene-change keyframes (requires ffmpeg on PATH)",
    )
    transcribe.add_argument(
        "--scene-threshold",
        type=lambda text: _clamped_float(text, 0.05, 0.95),
        default=0.30,
        metavar="N",
        help="keyframe scene-change threshold, clamped to 0.05..0.95 (default 0.30)",
    )
    transcribe.add_argument(
        "--max-keyframes",
        type=lambda text: _clamped_int(text, 1, 100),
        default=40,
        metavar="N",
        help="maximum keyframes to extract, clamped to 1..100 (default 40)",
    )
    transcribe.add_argument(
        "--ocr",
        action="store_true",
        help="OCR keyframe images and redact secrets from the recognized text",
    )
    transcribe.add_argument("--json", action="store_true", help="emit the result as JSON")

    metadata = subparsers.add_parser("metadata", help="show video metadata and caption languages")
    metadata.add_argument("url_or_id", help="YouTube URL or 11-character video ID")
    metadata.add_argument("--json", action="store_true", help="emit the result as JSON")

    doctor = subparsers.add_parser("doctor", help="report environment readiness")
    doctor.add_argument("--json", action="store_true", help="emit the report as JSON")
    doctor.add_argument(
        "--probe-proxy",
        action="store_true",
        help=(
            "actively test proxy connectivity against a neutral non-YouTube endpoint "
            "(performs network I/O; CLI only — never exposed over MCP)"
        ),
    )

    batch = subparsers.add_parser(
        "batch",
        help=(
            "transcribe a manifest of videos (text/JSON/CSV), resumable across "
            "IP blocks; stops on the first IP block and prints the resume command"
        ),
    )
    batch.add_argument(
        "source",
        help=(
            "manifest file: plain text (one URL or video ID per line, '#' comments "
            "ignored), JSON (.json), or CSV (.csv) with optional ref_id/title/"
            "url/video_id/date_added columns"
        ),
    )
    batch.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    batch.add_argument("--languages", nargs="+", default=list(DEFAULT_LANGUAGES), metavar="LANG")
    batch.add_argument("--max-tier", choices=["captions", "asr"], default="asr")
    batch.add_argument("--allow-translation", action="store_true")
    batch.add_argument("--whisper-model", default=None)
    batch.add_argument("--force-refresh", action="store_true")
    batch.add_argument("--allow-external-output", action="store_true")
    batch.add_argument(
        "--allow-low-quality",
        action="store_true",
        help=(
            "write notes even when the transcript quality gate fails "
            "(the quality status is recorded in the frontmatter and sidecar)"
        ),
    )
    batch.add_argument(
        "--delay-seconds",
        type=_nonnegative_float,
        default=DEFAULT_BATCH_DELAY_SECONDS,
        metavar="N",
        help=(
            "pause between processed videos (float >= 0, default "
            f"{DEFAULT_BATCH_DELAY_SECONDS}); slept before each processed video "
            "except the first"
        ),
    )

    index = subparsers.add_parser(
        "index",
        help=(
            "generate a Research Reference Table (RRT) from a manifest plus the "
            "notes on disk (fully offline; HTML/Markdown/CSV)"
        ),
    )
    index.add_argument(
        "source",
        help=(
            "manifest file in the same formats as yt-md batch: plain text (one "
            "URL or video ID per line), JSON (.json), or CSV (.csv) with "
            "optional ref_id/title/url/video_id/date_added fields"
        ),
    )
    index.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="notes directory whose *.md notes are joined with the manifest rows",
    )
    index.add_argument(
        "--output",
        default=None,
        help=(
            "RRT output file path (resolved like --output-dir; transcript links "
            "are relative to its directory); omit to write the table to stdout"
        ),
    )
    index.add_argument(
        "--format",
        choices=["html", "markdown", "csv"],
        default=None,
        dest="output_format",
        help=(
            "output format; inferred from the --output extension when omitted "
            "(stdout defaults to html)"
        ),
    )
    index.add_argument("--allow-external-output", action="store_true")

    # Round-3 M5: the [sheets] extra's env-var names are imported lazily here
    # (function level, correction 16) so the module level stays stdlib-only.
    from yt_md.sheets import ENV_CREDENTIALS, ENV_DRIVE_FOLDER_ID, ENV_SPREADSHEET_ID

    sheets = subparsers.add_parser(
        "sheets",
        help=(
            "sync the Research Reference Table to Google Sheets/Drive "
            "(requires the optional [sheets] extra)"
        ),
    )
    sheets_subparsers = sheets.add_subparsers(dest="sheets_command")
    sync = sheets_subparsers.add_parser(
        "sync",
        help=(
            "compute the RRT rows (the yt-md index join), upload Transcript "
            "Ready notes to the Drive folder, and write the rows to the "
            "spreadsheet (idempotent on re-run: updates by Ref ID)"
        ),
    )
    sync.add_argument(
        "--manifest",
        required=True,
        help=(
            "manifest file in the same formats as yt-md batch/index: plain "
            "text, JSON (.json), or CSV (.csv) with optional "
            "ref_id/title/url/video_id/date_added fields"
        ),
    )
    sync.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="notes directory whose *.md notes are joined with the manifest rows",
    )
    sync.add_argument(
        "--spreadsheet-id",
        default=None,
        help=f"target spreadsheet ID (or set {ENV_SPREADSHEET_ID}); the argument wins",
    )
    sync.add_argument(
        "--drive-folder-id",
        default=None,
        help=f"target Drive folder ID (or set {ENV_DRIVE_FOLDER_ID}); the argument wins",
    )
    sync.add_argument(
        "--credentials",
        default=None,
        help=(f"service-account JSON key file path (or set {ENV_CREDENTIALS}); the argument wins"),
    )
    sync.add_argument("--allow-external-output", action="store_true")
    return parser


def _emit_json(payload: BaseModel) -> None:
    print(json.dumps(payload.model_dump(), indent=2, ensure_ascii=False))


def _emit_transcribe(result: TranscribeResult, as_json: bool) -> None:
    if as_json:
        _emit_json(result)
        return
    print(f"video_id: {result.video_id}")
    print(f"title: {result.title}")
    print(f"channel: {result.channel}")
    print(f"output_path: {result.output_path}")
    print(f"cache_hit: {result.cache_hit}")
    print(f"extraction_tier: {result.extraction_tier}")
    print(f"language: {result.language}")
    print(f"word_count: {result.word_count} (estimated_tokens: {result.estimated_tokens})")
    print(f"sha256: {result.sha256}")
    for chapter in result.chapters:
        print(
            f"chapter {chapter.index}: line {chapter.heading_line} "
            f"[{chapter.start_hms}] {chapter.title}"
        )
    for warning in result.warnings:
        print(f"warning: {warning}", file=sys.stderr)


def _emit_metadata(result: MetadataResult, as_json: bool) -> None:
    if as_json:
        _emit_json(result)
        return
    print(f"video_id: {result.video_id}")
    print(f"title: {result.title}")
    print(f"channel: {result.channel}")
    print(f"duration_seconds: {result.duration_seconds}")
    print(f"manual_caption_languages: {', '.join(result.manual_caption_languages) or '(none)'}")
    print(
        f"generated_caption_languages: {', '.join(result.generated_caption_languages) or '(none)'}"
    )
    print(f"chapter_count: {result.chapter_count}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    # Lazy imports (correction 16): pydantic and the pipeline load only after
    # parsing, so --version/--help stay fast and dependency-light.
    from yt_md.doctor import report_summary, run_doctor
    from yt_md.pipeline import TranscribeOptions, Transcriber

    try:
        if args.command == "transcribe":
            options = TranscribeOptions(
                url_or_id=args.url_or_id,
                output_dir=args.output_dir,
                languages=list(args.languages),
                max_tier=args.max_tier,
                allow_translation=args.allow_translation,
                whisper_model=args.whisper_model,
                force_refresh=args.force_refresh,
                allow_external_output=args.allow_external_output,
                allow_low_quality=args.allow_low_quality,
                emit_timeline=args.emit_timeline,
                extract_keyframes=args.keyframes,
                scene_threshold=args.scene_threshold,
                max_keyframes=args.max_keyframes,
                ocr_keyframes=args.ocr,
            )
            _emit_transcribe(Transcriber().transcribe(options), args.json)
            return 0
        if args.command == "metadata":
            _emit_metadata(Transcriber().metadata(args.url_or_id), args.json)
            return 0
        if args.command == "doctor":
            # probe_proxy defaults to False: the default doctor run is offline.
            report = run_doctor(probe_proxy=args.probe_proxy)
            # Doctor reports; it does not fail on missing optional dependencies.
            if args.json:
                _emit_json(report)
            else:
                print(report_summary(report))
            return 0
        if args.command == "batch":
            from yt_md.batch import BatchOptions, run_batch

            batch_options = BatchOptions(
                output_dir=args.output_dir,
                languages=list(args.languages),
                max_tier=args.max_tier,
                allow_translation=args.allow_translation,
                whisper_model=args.whisper_model,
                force_refresh=args.force_refresh,
                allow_external_output=args.allow_external_output,
                delay_seconds=args.delay_seconds,
                allow_low_quality=args.allow_low_quality,
            )
            effective_argv = list(argv) if argv is not None else sys.argv[1:]
            summary = run_batch(args.source, batch_options, argv=effective_argv)
            return summary.exit_code
        if args.command == "index":
            from yt_md.index import IndexOptions, run_index

            index_summary = run_index(
                args.source,
                IndexOptions(
                    output_dir=args.output_dir,
                    output=args.output,
                    output_format=args.output_format,
                    allow_external_output=args.allow_external_output,
                ),
            )
            return index_summary.exit_code
        if args.command == "sheets":
            from yt_md.sheets import SheetsSyncOptions, run_sheets_sync

            if getattr(args, "sheets_command", None) != "sync":
                parser.print_help(sys.stderr)
                return 2
            sync_summary = run_sheets_sync(
                args.manifest,
                SheetsSyncOptions(
                    output_dir=args.output_dir,
                    spreadsheet_id=args.spreadsheet_id,
                    drive_folder_id=args.drive_folder_id,
                    credentials_path=args.credentials,
                    allow_external_output=args.allow_external_output,
                ),
            )
            return sync_summary.exit_code
        parser.print_help(sys.stderr)
        return 2
    except YtMdError as exc:
        print(f"error [{exc.code}] {exc.message}", file=sys.stderr)
        print(f"remediation: {exc.remediation}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # top-level internal error boundary
        print(f"internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return EXIT_CODE_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
