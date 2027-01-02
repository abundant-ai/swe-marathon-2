"""acctgraph: the account graph service.

acctgraph ingest EXPORT_DIR --index INDEX
acctgraph update CHANGES_DIR --index INDEX
acctgraph ask --index INDEX --requests REQUESTS.jsonl --out ANSWERS.jsonl
acctgraph export --index INDEX --out GRAPH_DIR
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import export
from .answers import Answerer
from .model import Model
from .store import Store


def ingest(a):
    Store.from_export(a.export).save(a.index)


def update(a):
    store = Store.load(a.index)
    path = os.path.join(a.changes, "changes.jsonl")
    with open(path, encoding="utf-8") as f:
        changes = [json.loads(line) for line in f if line.strip()]
    for change in sorted(changes, key=lambda c: c.get("seq", 0)):
        store.apply(change)
    store.save(a.index)


def ask(a):
    answerer = Answerer(Model(Store.load(a.index)))
    out_dir = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(out_dir, exist_ok=True)
    tmp = a.out + ".part"
    with (
        open(a.requests, encoding="utf-8") as f,
        open(tmp, "w", encoding="utf-8") as out,
    ):
        for line in f:
            if line.strip():
                out.write(json.dumps(answerer.answer(json.loads(line))) + "\n")
    os.replace(tmp, a.out)


def export_graph(a):
    export.write(Model(Store.load(a.index)), a.out)


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="acctgraph",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("ingest")
    s.add_argument("export")
    s.add_argument("--index", required=True)
    s.set_defaults(fn=ingest)
    s = sub.add_parser("update")
    s.add_argument("changes")
    s.add_argument("--index", required=True)
    s.set_defaults(fn=update)
    s = sub.add_parser("ask")
    s.add_argument("--index", required=True)
    s.add_argument("--requests", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=ask)
    s = sub.add_parser("export")
    s.add_argument("--index", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=export_graph)
    a = p.parse_args(argv)
    a.fn(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
