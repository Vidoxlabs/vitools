"""The ``yt-md`` command-line interface.

Subcommands: ``transcribe``, ``metadata``, ``doctor``; plus ``--version``.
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
import sys
from typing import TYPE_CHECKING

from yt_md import __version__
from yt_md.errors import EXIT_CODE_INTERNAL, YtMdError
from yt_md.models import DEFAULT_LANGUAGES, DEFAULT_OUTPUT_DIR

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pydantic import BaseModel

    from yt_md.pipeline import MetadataResult, TranscribeResult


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
