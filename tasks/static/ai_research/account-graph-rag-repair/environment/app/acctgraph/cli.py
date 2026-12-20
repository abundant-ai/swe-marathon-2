"""acctgraph: the account graph service.

acctgraph ingest EXPORT_DIR --index INDEX
acctgraph update CHANGES_DIR --index INDEX
acctgraph ask --index INDEX --requests REQUESTS.jsonl --out ANSWERS.jsonl
acctgraph export --index INDEX --out GRAPH_DIR
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import ask, export, index, update


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    p = argparse.ArgumentParser(
        prog="acctgraph",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("ingest", help="build the index from a nightly export")
    s.add_argument("export")
    s.add_argument("--index", required=True)
    s = sub.add_parser("update", help="apply a night's change feed to the index")
    s.add_argument("changes")
    s.add_argument("--index", required=True)
    s = sub.add_parser("ask", help="answer console requests")
    s.add_argument("--index", required=True)
    s.add_argument("--requests", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("export", help="write the graph for the graph explorer")
    s.add_argument("--index", required=True)
    s.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if a.command == "ingest":
        index.ingest(a.export, a.index)
    elif a.command == "update":
        update.update(a.changes, a.index)
    elif a.command == "ask":
        ask.ask(a.index, a.requests, a.out)
    else:
        export.export(a.index, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
