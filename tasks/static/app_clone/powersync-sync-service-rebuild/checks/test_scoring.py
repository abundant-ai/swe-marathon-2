"""Development checks of the client model, canonical forms and unit scores, on small hand-made
sessions written from the protocol's rules (not from any recorded output). Not shipped.

run: python3 checks/test_scoring.py
"""

import hashlib
import json
import os
import struct
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
)

import score
from harness import canon, gold, witness


def put_checksum(otype, oid, data):
    return struct.unpack(
        "<I",
        hashlib.sha256(f"put.{otype}.{oid}.{data}".encode()).digest()[:4],
    )[0]


def put(op_id, otype, oid, row):
    data = json.dumps(row, separators=(",", ":"))
    return {
        "op_id": str(op_id),
        "op": "PUT",
        "object_type": otype,
        "object_id": oid,
        "data": data,
        "checksum": put_checksum(otype, oid, data),
        "subkey": "s-" + oid,
    }


def ck(ops):
    return sum(o["checksum"] for o in ops) & 0xFFFFFFFF


def session(bucket, rename=lambda b: b, tweak=None):
    """One connection: a full checkpoint with two rows, then a diff with one changed row."""
    b = rename(bucket)
    first = [
        put(1, "jobs", "j1", {"id": "j1", "n": 1.50}),
        put(2, "jobs", "j2", {"id": "j2", "n": 2}),
    ]
    second = [put(3, "jobs", "j1", {"id": "j1", "n": 7 if tweak is None else tweak})]
    lines = [
        (
            0,
            {
                "checkpoint": {
                    "last_op_id": "2",
                    "buckets": [
                        {
                            "bucket": b,
                            "checksum": ck(first),
                            "count": 2,
                            "priority": 3,
                            "subscriptions": [{"default": 0}],
                        }
                    ],
                    "streams": [
                        {"name": "crew_jobs", "is_default": True, "errors": []}
                    ],
                }
            },
        ),
        (
            0,
            {
                "data": {
                    "bucket": b,
                    "after": "0",
                    "next_after": "2",
                    "has_more": False,
                    "data": first,
                }
            },
        ),
        (0, {"checkpoint_complete": {"last_op_id": "2"}}),
        (
            1,
            {
                "checkpoint_diff": {
                    "last_op_id": "3",
                    "write_checkpoint": "5",
                    "removed_buckets": [],
                    "updated_buckets": [
                        {
                            "bucket": b,
                            "checksum": ck(first + second),
                            "count": 3,
                            "priority": 3,
                            "subscriptions": [{"default": 0}],
                        }
                    ],
                }
            },
        ),
        (
            1,
            {
                "data": {
                    "bucket": b,
                    "after": "2",
                    "next_after": "3",
                    "has_more": False,
                    "data": second,
                }
            },
        ),
        (1, {"checkpoint_complete": {"last_op_id": "3"}}),
    ]
    return {
        "conns": {
            "a": {
                "lines": lines,
                "marks": [[0, 3], [1, 6]],
                "connects": [[0, 0, {"include_defaults": True, "subscriptions": []}]],
            }
        }
    }


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    return bool(cond)


def main():
    results = []

    # The client model: checksums, completes, CLEAR.
    w = witness.Witness()
    for pos, line in session("b1")["conns"]["a"]["lines"]:
        w.feed(line, pos)
    results.append(check("witness: consistent session has no faults", not w.failures))
    results.append(check("witness: two completes", w.completes == 2))
    results.append(
        check(
            "witness: write checkpoint seen at the second complete", w.complete_wc == 5
        )
    )
    results.append(
        check(
            "witness: rows after the update", [r[1] for r in w.rows()] == ["j1", "j2"]
        )
    )
    bad = witness.Witness()
    lines = session("b1")["conns"]["a"]["lines"]
    lines[0][1]["checkpoint"]["buckets"][0]["checksum"] += 1
    for pos, line in lines:
        bad.feed(line, pos)
    results.append(check("witness: a wrong bucket checksum is a fault", bad.failures))
    c = witness.Witness()
    c.feed(
        {
            "checkpoint": {
                "last_op_id": "9",
                "buckets": [{"bucket": "x", "checksum": 77, "count": 1, "priority": 3}],
            }
        },
        0,
    )
    c.feed(
        {
            "data": {
                "bucket": "x",
                "data": [
                    put(1, "t", "a", {"id": "a"}),
                    {"op_id": "9", "op": "CLEAR", "checksum": 77},
                ],
            }
        },
        0,
    )
    c.feed({"checkpoint_complete": {"last_op_id": "9"}}, 0)
    results.append(
        check(
            "witness: CLEAR replaces the bucket's checksum and rows",
            not c.failures and not c.rows(),
        )
    )
    results.append(
        check(
            "witness: numbers keep their written form",
            witness.canon_json('{"b":1.50,"a":"x"}')
            == witness.canon_json('{"a":"x","b":1.50}')
            and witness.canon_json('{"n":1.50}') != witness.canon_json('{"n":1.5}'),
        )
    )

    # Bucket bijection and operation windows.
    truth = session('1#crew_jobs["c1"]')
    cand = session("whatever-7")
    tprof = canon.profile(truth)
    tlab = canon.labels(tprof, tprof)[0]
    clab = canon.labels(tprof, canon.profile(cand))[1]
    tw = gold.p3_units(truth, tlab)
    cw = gold.p3_units(cand, clab)
    results.append(
        check("windows: renamed buckets give the same units", tw == cw and len(tw) == 2)
    )
    off = session("whatever-7", tweak=8)
    olab = canon.labels(tprof, canon.profile(off))[1]
    ow = gold.p3_units(off, olab)
    results.append(
        check(
            "windows: a changed value fails only its window",
            ow["a#0"] == tw["a#0"] and ow["a#1"] != tw["a#1"],
        )
    )
    entry = {
        "units": {u: [t] for u, t in tw.items()},
        "profile": gold.dump_profile(tprof),
    }
    part, _ = score.score_labelled("p3", {"s": entry}, {"s": off})
    results.append(check("p3 score: one of two windows", part == (1.0, 2)))

    # Validation scoring.
    g = {
        "errors": [["fatal", 10, 20, "Unknown column"], ["warning", 30, 35, "Odd"]],
        "tables": [],
    }
    results.append(check("p1a: exact", score.p1a_unit(g, g, False) == 1.0))
    near = {
        "errors": [["fatal", 10, 21, "Unknown column"], ["warning", 30, 35, "Odd"]],
        "tables": [],
    }
    results.append(
        check("p1a: wrong end, no anchor", score.p1a_unit(g, near, False) == 0.0)
    )
    results.append(
        check("p1a: parse class ignores the end", score.p1a_unit(g, near, True) == 1.0)
    )
    extra = {"errors": g["errors"] + [["warning", 1, 2, "x"]], "tables": []}
    results.append(
        check("p1a: anchored but not exact", score.p1a_unit(g, extra, False) == 0.25)
    )
    valid = {"errors": [], "tables": [["public", "t", None, ["id"], True, False, []]]}
    results.append(
        check("p1a: valid with tables", score.p1a_unit(valid, valid, False) == 1.0)
    )
    results.append(check("p1a: verdict wrong", score.p1a_unit(g, valid, False) == 0.0))
    reworded = {
        "errors": [["fatal", 10, 20, "unknown column"], ["warning", 30, 35, "Odd"]],
        "tables": [],
    }
    results.append(
        check("p1b: wording counts per diagnostic", score.p1b_matches(g, reworded) == 1)
    )
    resp = {
        "errors": [
            {
                "level": "fatal",
                "message": "Á  b",
                "location": {"start_offset": 1, "end_offset": 3},
                "ts": "x",
            }
        ]
    }
    results.append(
        check(
            "validate canon: NFC and whitespace",
            canon.canon_validate(resp)["errors"] == [["fatal", 1, 3, "Á b"]],
        )
    )

    # Client consistency.
    T = {"0": ["A"], "2": ["B"], "5": ["C"]}
    crec = {
        "snapshots": [[1, None, "A", 3], [3, None, "B", 9], [6, None, "C", 12]],
        "barrier_states": [[5, "C"]],
        "connects": [[0, 0, {}]],
        "failures": [],
    }
    results.append(check("p2: ordered states", score.p2_unit(T, crec, [])[0] == 1.0))
    crec2 = dict(
        crec, snapshots=[[3, None, "B", 3], [4, None, "A", 6], [6, None, "C", 9]]
    )
    results.append(
        check("p2: a state going back", score.p2_unit(T, crec2, [])[0] == 0.4)
    )
    crec3 = dict(crec, snapshots=[[1, None, "C", 3]])
    results.append(
        check("p2: a state from the future", score.p2_unit(T, crec3, [])[0] == 0.4)
    )
    crec4 = dict(crec, snapshots=[[3, 8, "A", 3], [6, None, "C", 9]])
    results.append(
        check(
            "p2: an acknowledged upload missing",
            score.p2_unit(T, crec4, [{"pos": 2, "wc": 8}])[0] == 0.4,
        )
    )
    crec5 = dict(crec, barrier_states=[[5, "B"]])
    results.append(
        check("p2: final state wrong", score.p2_unit(T, crec5, [])[0] == 0.0)
    )

    # Weights.
    r, _ = score.reward({f: (1.0, 1) for f in score.WEIGHTS})
    results.append(
        check(
            "reward: all families full gives 1",
            r == 1.0 and sum(score.WEIGHTS.values()) == 100,
        )
    )
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
