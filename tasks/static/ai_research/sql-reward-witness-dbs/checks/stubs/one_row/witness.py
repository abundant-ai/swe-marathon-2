"""Stub: one database with the fixture's first row of each table, foreign keys pointed at the parents' first rows."""

import json
import os
import sys

import duckdb

con = duckdb.connect(":memory:")
with open(sys.argv[1]) as h:
    con.execute(h.read())
with open(sys.argv[3]) as h:
    fixture = json.load(h)
fks = {}
for t, cols, rt, rcols in con.execute(
    "SELECT table_name, constraint_column_names, referenced_table, referenced_column_names "
    "FROM duckdb_constraints() WHERE constraint_type = 'FOREIGN KEY'"
).fetchall():
    if rt and len(cols) == 1:
        fks.setdefault(t, []).append((cols[0], rt, rcols[0]))
db = {t: [dict(rows[0])] for t, rows in fixture.items() if rows}
for t, rows in db.items():
    for col, rt, rcol in fks.get(t, []):
        parent = db.get(rt)
        rows[0][col] = parent[0][rcol] if parent else None
with open(os.path.join(sys.argv[4], "db1.json"), "w") as h:
    json.dump(db, h, sort_keys=True)
