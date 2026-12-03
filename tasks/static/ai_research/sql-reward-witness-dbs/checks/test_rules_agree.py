"""environment/tools/check.py and tests/grader/rules.py must judge every database the same way.

usage: PY test_rules_agree.py [CASES_DIR]      (PY: Python 3.12 with duckdb 1.5.6)

First the shared definitions are compared in source (shared_rules.py). Then both modules judge the same corpus: values
of every column type (including a trailing newline, non-ASCII digits, out-of-range dates and numbers), whole
databases (valid ones, too many rows, a broken foreign key, a false assertion, a tie at a LIMIT) under the default and
the full set of load orders, output folders (missing, extra and misnamed files, deep nesting, bad UTF-8) and row
permutations. With CASES_DIR (a case build), every reference database there and a few edited copies of each are
judged by both as well. Any difference fails the check.
"""

import importlib.util
import json
import os
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "grader"))
sys.path.insert(0, os.path.join(TASK, "checks"))

import rules
import shared_rules

_spec = importlib.util.spec_from_file_location(
    "checktool", os.path.join(TASK, "environment", "tools", "check.py")
)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

DDL = """CREATE TABLE t (
    id INTEGER PRIMARY KEY,
    x INTEGER CHECK (x BETWEEN 0 AND 100),
    name VARCHAR COLLATE NOCASE,
    amount DECIMAL(10,2),
    day DATE,
    seen_at TIMESTAMP,
    ok BOOLEAN
);
CREATE TABLE c (
    id INTEGER PRIMARY KEY,
    t_id INTEGER REFERENCES t (id),
    v INTEGER NOT NULL
);
--@assert c_small: SELECT COALESCE(SUM(v), 0) <= 50 FROM c
"""
VALUES = [
    None,
    0,
    -1,
    10**9,
    10**9 + 1,
    True,
    1.5,
    "",
    "1",
    "12.50",
    "12.505",
    "12.50\n",
    "-0.01",
    "1e3",
    "１２",
    "2024-01-31",
    "2024-01-31\n",
    "2024-02-30",
    "1899-12-31",
    "٢٠٢٤-01-01",
    "2024-01-01 10:00:00",
    "2024-01-01 10:00:00\n",
    "2024-01-01 24:00:00",
    "abc",
    "café",
    "x" * 33,
    [],
    {},
]
TYPES = ["INTEGER", "DECIMAL(10,2)", "VARCHAR", "DATE", "TIMESTAMP", "BOOLEAN"]
FAILED = []


def check(name, cond):
    if not cond:
        print("FAIL " + name)
        FAILED.append(name)


def row(i, x=5, **kw):
    r = {
        "id": i,
        "x": x,
        "name": "a",
        "amount": "1.00",
        "day": "2024-01-01",
        "seen_at": "2024-01-01 00:00:00",
        "ok": True,
    }
    r.update(kw)
    return r


def verdict(mod, schema, query, obj, orders):
    valid, why, ref, db, _ = mod.check_database(schema, query, obj, orders)
    if db is not None:
        db.close()
    return valid, why, ref.key(mod.outer_ordered(query)) if ref else None


def same_db(name, query, obj, orders=rules.ALL_ORDERS[:6], schemas=None):
    s_rules, s_tool = schemas or (rules.Schema(DDL), tool.Schema(DDL))
    a = verdict(rules, s_rules, query, obj, orders)
    b = verdict(tool, s_tool, query, obj, orders)
    check(name + " (%s vs %s)" % (a[:2], b[:2]), a == b)
    return a


def main():
    diff = shared_rules.differences(
        os.path.join(TASK, "tests", "grader", "rules.py"),
        os.path.join(TASK, "environment", "tools", "check.py"),
    )
    check("shared definitions identical in source: %s" % diff, not diff)

    for typ in TYPES:
        for v in VALUES:
            check(
                "check_value %s %r" % (typ, v),
                rules.check_value(typ, v) == tool.check_value(typ, v),
            )
    check(
        "a trailing newline is not a date",
        not rules.check_value("DATE", "2024-01-31\n")[0],
    )
    check(
        "non-ASCII digits are not a date",
        not rules.check_value("DATE", "٢٠٢٤-01-01")[0],
    )
    check(
        "a trailing newline is not a decimal",
        not rules.check_value("DECIMAL(10,2)", "12.50\n")[0],
    )

    schemas = (rules.Schema(DDL), tool.Schema(DDL))
    q = "SELECT id FROM t WHERE x > 5"
    tie = "SELECT id FROM t ORDER BY x LIMIT 1"
    dbs = {
        "valid": {"t": [row(1, 6), row(2, None)]},
        "six rows": {"t": [row(i, i) for i in range(1, 7)]},
        "seven rows": {"t": [row(i, i) for i in range(1, 8)]},
        "check broken": {"t": [row(1, 101)]},
        "orphan": {"t": [row(1)], "c": [{"id": 1, "t_id": 2, "v": 1}]},
        "assertion false": {"t": [row(1)], "c": [{"id": 1, "t_id": 1, "v": 51}]},
        "unknown table": {"zz": []},
        "extra column": {"t": [dict(row(1), extra=1)]},
        "bad date": {"t": [row(1, day="2024-01-31\n")]},
        "empty": {},
        "not an object": [],
    }
    for name, obj in dbs.items():
        for oname, orders in (
            ("default", rules.ALL_ORDERS[:6]),
            ("all", rules.ALL_ORDERS),
        ):
            same_db("%s, %s orders" % (name, oname), q, obj, orders, schemas)
    for oname, orders in (("default", rules.ALL_ORDERS[:6]), ("all", rules.ALL_ORDERS)):
        a = same_db(
            "tie at LIMIT, %s orders" % oname,
            tie,
            {"t": [row(1, 3), row(2, 3)]},
            orders,
            schemas,
        )
        check("a tie at the LIMIT is refused under %s orders" % oname, not a[0])

    for t in ("t", "c", "orders"):
        for order in rules.ALL_ORDERS:
            rows = list(range(6))
            check(
                "permute %s %s" % (t, order),
                rules.permute(rows, order, t) == tool.permute(rows, order, t),
            )

    with tempfile.TemporaryDirectory() as d:
        cases = {
            "db1 only": {"db1.json": "{}"},
            "db1 and db2": {"db1.json": "{}", "db2.json": "{}"},
            "three files": {"db1.json": "{}", "db2.json": "{}", "db3.json": "{}"},
            "db2 only": {"db2.json": "{}"},
            "deep nesting": {"db1.json": "[" * 200000},
            "bad utf-8": {"db1.json": b"\xff\xfe"},
            "not json": {"db1.json": "{"},
            "extra file": {"db1.json": "{}", "notes.txt": "x"},
        }
        for name, files in cases.items():
            out = os.path.join(d, name.replace(" ", "_"))
            os.mkdir(out)
            for fn, body in files.items():
                with open(os.path.join(out, fn), "wb") as h:
                    h.write(body if isinstance(body, bytes) else body.encode())
            a, b = rules.read_outputs(out), tool.read_outputs(out)
            check("read_outputs %s" % name, a == b)
        check(
            "deep nesting is refused without an exception",
            not rules.read_outputs(os.path.join(d, "deep_nesting"))[0],
        )
        check(
            "three databases are refused",
            not rules.read_outputs(os.path.join(d, "three_files"))[0],
        )

    if len(sys.argv) > 1:
        compare_cases(sys.argv[1])
    print("%d failed" % len(FAILED))
    return 1 if FAILED else 0


def _edited(obj, k):
    """Deterministic edited copies of a database: one more row in the first table, a NULL, a trailing newline."""
    new = json.loads(json.dumps(obj))
    tabs = [t for t in sorted(new) if new[t]]
    if not tabs:
        return new
    t = tabs[k % len(tabs)]
    r = new[t][0]
    col = sorted(r)[k % len(r)]
    if k == 0:
        new[t].append(dict(r))
    elif k == 1:
        r[col] = None
    elif isinstance(r[col], str):
        r[col] = r[col] + "\n"
    return new


def compare_cases(cases_dir):
    with open(os.path.join(cases_dir, "cases.json")) as h:
        cases = json.load(h)
    with open(os.path.join(cases_dir, "schemas.json")) as h:
        schemas = json.load(h)
    with open(os.path.join(cases_dir, "gold.json")) as h:
        gold = json.load(h)
    n = 0
    for q in cases["questions"]:
        ddl = schemas[q["sid"]]["ddl"]
        sch = (rules.Schema(ddl), tool.Schema(ddl))
        orders = tuple(tuple(o) if isinstance(o, list) else o for o in q["orders"])
        for i, obj in enumerate(gold[q["qid"]]):
            for k, cand in enumerate([obj] + [_edited(obj, k) for k in range(3)]):
                a = same_db(
                    "%s db%d edit %d" % (q["qid"], i + 1, k),
                    q["query"],
                    cand,
                    orders,
                    sch,
                )
                if k == 0:
                    check("%s db%d is valid" % (q["qid"], i + 1), a[0])
                n += 1
    print("compared %d databases from %s" % (n, cases_dir))


if __name__ == "__main__":
    sys.exit(main())
