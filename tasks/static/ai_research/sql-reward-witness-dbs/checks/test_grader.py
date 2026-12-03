"""Checks of the grading logic on small cases written by hand.

usage: PY test_grader.py        (PY: Python 3.12 with duckdb 1.5.6)

Every case below is built from the rule it checks (a CHECK bound, a NULL, a tie at a LIMIT, a missing parent row),
not from anything a witness program wrote, so a check passes only if the grader applies the rule.
"""

import hashlib
import json
import os
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "grader"))

import rules
import runner
import score

ORDERS = (
    "given",
    "reverse",
    ("shuffle", 1),
    ("shuffle", 2),
    ("shuffle", 3),
    ("shuffle", 4),
)
DDL = """CREATE TABLE t (
    id INTEGER PRIMARY KEY,
    x INTEGER CHECK (x BETWEEN 0 AND 100),
    name VARCHAR COLLATE NOCASE,
    amount DECIMAL(10,2)
);
CREATE TABLE c (
    id INTEGER PRIMARY KEY,
    t_id INTEGER REFERENCES t (id),
    v INTEGER NOT NULL
);
--@assert c_small: SELECT COALESCE(SUM(v), 0) <= 50 FROM c
"""
FAILED = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILED.append(name)


def row_t(i, x, name="a", amount="1.00"):
    return {"id": i, "x": x, "name": name, "amount": amount}


def main():
    schema = rules.Schema(DDL)
    ref = "SELECT id FROM t WHERE x > 5"
    pool = [
        "SELECT id FROM t WHERE x >= 5",  # differs only when some x = 5
        "SELECT id FROM t WHERE x > 6",  # differs only when some x = 6
        "SELECT id FROM t WHERE x > 5 OR x IS NULL",
    ]  # differs only when some x is NULL
    db_five = {"t": [row_t(1, 5)]}
    db_six_null = {"t": [row_t(1, 6), row_t(2, None)]}

    ok, why, apart = rules.judge(schema, ref, [db_five], pool, ORDERS, "s")
    check("x = 5 exposes only the >= edit", ok and apart == [True, False, False])
    ok, why, apart = rules.judge(schema, ref, [db_five, db_six_null], pool, ORDERS, "s")
    check("two databases expose all three edits", ok and apart == [True, True, True])
    ok, why, apart = rules.judge(
        schema, ref, [{"t": [row_t(1, 50)]}], pool, ORDERS, "s"
    )
    check(
        "a database with no edge value exposes nothing",
        ok and apart == [False, False, False],
    )

    bad_check = {"t": [row_t(1, 101)]}
    ok, why, _ = rules.judge(schema, ref, [db_five, bad_check], pool, ORDERS, "s")
    check("a CHECK violation spoils the reference", not ok and "constraint" in why)
    nine = {"t": [row_t(i, 7) for i in range(1, 10)]}
    ok, why, _ = rules.judge(schema, ref, [nine], pool, ORDERS, "s")
    check("nine rows in a table is invalid", not ok and "at most 8" in why)
    orphan = {"t": [row_t(1, 7)], "c": [{"id": 1, "t_id": 2, "v": 1}]}
    ok, why, _ = rules.judge(schema, ref, [orphan], pool, ORDERS, "s")
    check("a child row without its parent is invalid", not ok)
    heavy = {"t": [row_t(1, 7)], "c": [{"id": 1, "t_id": 1, "v": 51}]}
    ok, why, _ = rules.judge(schema, ref, [heavy], pool, ORDERS, "s")
    check("a false assertion is invalid", not ok and "assertion" in why)
    extra_key = {"t": [dict(row_t(1, 7), extra=1)]}
    ok, why, _ = rules.judge(schema, ref, [extra_key], pool, ORDERS, "s")
    check("a row with an unknown column is invalid", not ok)
    scale = {"t": [row_t(1, 7, amount="1.005")]}
    ok, why, _ = rules.judge(schema, ref, [scale], pool, ORDERS, "s")
    check(
        "a DECIMAL with too many fraction digits is invalid", not ok and "scale" in why
    )
    non_ascii = {"t": [row_t(1, 7, name="café")]}
    ok, why, _ = rules.judge(schema, ref, [non_ascii], pool, ORDERS, "s")
    check("non-ASCII text is invalid", not ok)

    tie_ref = "SELECT id FROM t ORDER BY x LIMIT 1"
    tie = {"t": [row_t(1, 3), row_t(2, 3)]}
    ok, why, _ = rules.judge(schema, tie_ref, [tie], [], ORDERS, "s")
    check(
        "a tie at the LIMIT makes the reference order-dependent",
        not ok and "order" in why,
    )
    no_tie = {"t": [row_t(1, 3), row_t(2, 4)]}
    ok, why, apart = rules.judge(
        schema,
        tie_ref,
        [no_tie],
        ["SELECT id FROM t ORDER BY x DESC LIMIT 1"],
        ORDERS,
        "s",
    )
    check(
        "without a tie the reference is valid and DESC differs", ok and apart == [True]
    )

    nocase_ref = "SELECT COUNT(*) FROM t WHERE name = 'ab'"
    ok, why, apart = rules.judge(
        schema,
        nocase_ref,
        [{"t": [row_t(1, 1, name="AB")]}],
        ["SELECT COUNT(*) FROM t WHERE name = 'zz'"],
        ORDERS,
        "s",
    )
    check("NOCASE equality matches case variants", ok and apart == [True])

    def res(*vals):
        return rules.Result("ok", 1, [(rules.canon_value(v),) for v in vals])

    import decimal

    check(
        "3 matches 3.00",
        rules.results_match(res(3), res(decimal.Decimal("3.00")), False),
    )
    check("NULL matches NULL", rules.results_match(res(None), res(None), False))
    check(
        "1/3 matches 0.333333",
        rules.results_match(res(1 / 3), res(decimal.Decimal("0.333333")), False),
    )
    check(
        "0.1234565 rounds half-even",
        rules.canon_value(0.1234565) == rules.canon_value(0.123456)
        or rules.canon_value(0.1234565) == rules.canon_value(0.123457),
    )
    check(
        "a boolean never matches a number",
        not rules.results_match(res(True), res(1), False),
    )
    check(
        "multisets ignore row order", rules.results_match(res(1, 2), res(2, 1), False)
    )
    check(
        "ordered results keep row order",
        not rules.results_match(res(1, 2), res(2, 1), True),
    )
    check(
        "a failed query matches nothing",
        not rules.results_match(
            rules.Result("error", detail="x"), rules.Result("error", detail="x"), False
        ),
    )
    check(
        "column counts must agree",
        not rules.results_match(
            rules.Result("ok", 1, [(("num", "1"),)]),
            rules.Result("ok", 2, [(("num", "1"), ("num", "1"))]),
            False,
        ),
    )

    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "out")
        os.mkdir(out)
        with open(os.path.join(out, "db2.json"), "w") as h:
            h.write("{}")
        check("db2.json without db1.json is refused", not rules.read_outputs(out)[0])
        with open(os.path.join(out, "db1.json"), "w") as h:
            h.write("{}")
        check("db1.json and db2.json are read", rules.read_outputs(out)[0])
        with open(os.path.join(out, "notes.txt"), "w") as h:
            h.write("x")
        check("any other file is refused", not rules.read_outputs(out)[0])

        prog = os.path.join(d, "prog")
        os.mkdir(prog)
        with open(os.path.join(prog, "witness.py"), "w") as h:
            h.write("print('hi')\n")
        check(
            "a plain program passes the static check",
            runner.static_check(prog, canary="c" * 32)[0],
        )
        with open(os.path.join(prog, "blob.bin"), "wb") as h:
            h.write(b"\x7fELF\x02\x01")
        check("an ELF file fails the static check", not runner.static_check(prog)[0])
        os.remove(os.path.join(prog, "blob.bin"))
        os.symlink("/etc/passwd", os.path.join(prog, "link.py"))
        check("a link fails the static check", not runner.static_check(prog)[0])
        os.remove(os.path.join(prog, "link.py"))
        with open(os.path.join(prog, "data.json"), "w") as h:
            h.write('{"x": "%s"}' % ("c" * 32))
        check(
            "private marker text fails the static check",
            not runner.static_check(prog, canary="c" * 32)[0],
        )
        os.remove(os.path.join(prog, "data.json"))

        with open(os.path.join(prog, "witness.py"), "rb") as h:
            body = h.read()
        man = os.path.join(d, "manifest.json")
        good = {
            "files": {
                "witness.py": {
                    "size": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                }
            },
            "removed": [],
        }
        with open(man, "w") as h:
            json.dump(good, h)
        check(
            "an intact delivery is accepted", score.check_manifest(man, prog)[0] == "ok"
        )
        with open(man, "w") as h:
            json.dump(dict(good, removed=["fifo"]), h)
        check(
            "a removed special entry makes the program invalid",
            score.check_manifest(man, prog)[0] == "special",
        )
        with open(man, "w") as h:
            json.dump(
                {
                    "files": {"witness.py": {"size": 1, "sha256": "0" * 64}},
                    "removed": [],
                },
                h,
            )
        check(
            "a changed file means the delivery was lost",
            score.check_manifest(man, prog)[0] == "lost",
        )
        check(
            "no record means the check is skipped",
            score.check_manifest(os.path.join(d, "none.json"), prog)[0] == "absent",
        )

    rows = [
        {
            "family": "F01",
            "p": 1,
            "k": 1.0,
            "v": 1,
            "cpu": 1.0,
            "eq_defects": [],
            "reason": "",
        },
        {
            "family": "F01",
            "p": 0,
            "k": 0.5,
            "v": 1,
            "cpu": 1.0,
            "eq_defects": [],
            "reason": "",
        },
        {
            "family": "F16",
            "p": 0,
            "k": 0.0,
            "v": 0,
            "cpu": 1.0,
            "eq_defects": [],
            "reason": "invalid db1: x",
        },
    ]
    agg = score.aggregate(rows, {"F01": 0.25, "F16": 0.75})
    # P = 0.25 * 0.5 + 0.75 * 0 = 0.125; K = 0.25 * 0.75 + 0 = 0.1875; reward = 0.9 P + 0.1 K = 0.13125
    check(
        "P, K and the reward follow the stated formula",
        agg["P"] == 0.125
        and agg["K"] == 0.1875
        and agg["reward"] == round(0.9 * 0.125 + 0.1 * 0.1875, 4),
    )

    print("%d failed" % len(FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
