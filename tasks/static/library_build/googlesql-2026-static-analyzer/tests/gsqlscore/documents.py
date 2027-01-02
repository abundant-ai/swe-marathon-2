"""The private documents: each is one catalog and one input file, run as one invocation."""

import os

_CACHE = {}


def projects(gold, private):
    """One runnable entry per document, in a fixed order."""
    out = []
    for d in gold["documents"]:
        out.append(
            {
                "id": d["id"],
                "catalog": os.path.join(private, "catalogs", d["catalog"] + ".sql"),
                "input": os.path.join(private, "docs", d["id"] + ".sql"),
            }
        )
    return out


def _read(path):
    if path not in _CACHE:
        with open(path, encoding="utf-8", newline="") as h:
            _CACHE[path] = h.read()
    return _CACHE[path]


def files_of(project):
    return {
        "catalog.sql": _read(project["catalog"]),
        "input.sql": _read(project["input"]),
    }
