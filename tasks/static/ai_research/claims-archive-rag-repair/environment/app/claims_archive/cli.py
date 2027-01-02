"""``archive`` command line."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__, config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive", description="Claims archive service."
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="log warnings and errors only"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser(
        "ingest", help="build an index from a directory of PDFs"
    )
    ingest.add_argument(
        "source", metavar="DIR", type=Path, help="directory holding the PDFs"
    )
    ingest.add_argument(
        "--index", required=True, type=Path, help="index directory to write"
    )

    ask = commands.add_parser("ask", help="answer a JSONL file of questions")
    ask.add_argument("--index", required=True, type=Path)
    ask.add_argument(
        "--queries",
        required=True,
        type=Path,
        help="questions, one JSON object per line",
    )
    ask.add_argument(
        "--out", required=True, type=Path, help="answers file to write (JSONL)"
    )

    table = commands.add_parser("table", help="export requested tables as HTML")
    table.add_argument("--index", required=True, type=Path)
    table.add_argument(
        "--requests",
        required=True,
        type=Path,
        help="table requests, one JSON object per line",
    )
    table.add_argument(
        "--out", required=True, type=Path, help="directory for the HTML files"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("archive")
    cfg = config.load()

    try:
        if args.command == "ingest":
            from .components import load_embedder, load_page_encoder, ocr_factory
            from .ingest.pipeline import run_ingest

            if not args.source.is_dir():
                log.error("%s is not a directory", args.source)
                return 2
            summary = run_ingest(
                cfg,
                args.source,
                args.index,
                embedder=load_embedder(cfg),
                ocr_factory=ocr_factory(cfg),
                page_encoder=load_page_encoder(cfg),
            )
        elif args.command == "ask":
            from .answer.answer import run_ask
            from .components import load_answerer, load_embedder, load_page_encoder

            summary = run_ask(
                cfg,
                args.index,
                args.queries,
                args.out,
                embedder=load_embedder(cfg),
                answerer=load_answerer(cfg),
                page_encoder=load_page_encoder(cfg),
            )
        else:
            from .tables.export import run_table

            summary = run_table(args.index, args.requests, args.out)
    except (FileNotFoundError, ValueError) as exc:
        log.error("%s", exc)
        return 1
    log.info("done: %s", json.dumps(summary, sort_keys=True))
    return 0
