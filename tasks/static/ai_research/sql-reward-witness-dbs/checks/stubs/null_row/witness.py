"""Stub: one database with one row per table, primary key 1 and every other column NULL."""

import json
import os
import sys

import duckdb

con = duckdb.connect(":memory:")
with open(sys.argv[1]) as h:
    con.execute(h.read())
db = {}
for (t,) in con.execute(
    "SELECT table_name FROM duckdb_tables() ORDER BY table_oid"
).fetchall():
    cols = [
        c
        for (c,) in con.execute(
            "SELECT column_name FROM duckdb_columns() WHERE table_name = ? ORDER BY column_index",
            [t],
        ).fetchall()
    ]
    pk = con.execute(
        "SELECT constraint_column_names FROM duckdb_constraints() "
        "WHERE table_name = ? AND constraint_type = 'PRIMARY KEY'",
        [t],
    ).fetchall()
    keys = set(pk[0][0]) if pk else set()
    db[t] = [{c: (1 if c in keys else None) for c in cols}]
with open(os.path.join(sys.argv[4], "db1.json"), "w") as h:
    json.dump(db, h, sort_keys=True)
