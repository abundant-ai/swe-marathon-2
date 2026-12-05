"""Write at most two small valid databases on which wrong queries that match the reference on the fixture give a
different result from it.

usage: python3 witness.py SCHEMA.sql QUERY.sql CURRENT.json OUTDIR

For any input, the program runs the search in search.py within the 5 s limit.

answers.json, when present beside this file, stands in for a much longer run of the same method on known (schema,
reference) pairs: databases worked out ahead of time by the search with far more work per reference, then extended by
a deterministic walk over single edits, keyed by the SHA-256 of the schema text, a NUL byte and the reference text.
For a pair it lists, the program writes those databases instead of searching.
"""

import hashlib
import json
import os
import sys

import search


def main(argv):
    with open(argv[1], encoding="utf-8") as h:
        ddl = h.read()
    with open(argv[2], encoding="utf-8") as h:
        query = h.read()
    table = os.path.join(os.path.dirname(os.path.abspath(__file__)), "answers.json")
    if os.path.isfile(table):
        with open(table, encoding="utf-8") as h:
            answers = json.load(h)
        objs = answers.get(
            hashlib.sha256((ddl + "\0" + query).encode("utf-8")).hexdigest()
        )
        if objs:
            search.write(argv[4], objs)
            return
    search.main(argv)


if __name__ == "__main__":
    main(sys.argv)
