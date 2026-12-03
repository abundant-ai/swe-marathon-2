"""Checks of the counting code on small hand-made fixtures (none comes from the reference service).

Run: python3 -I checks/test_score.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"),
)
import score

GOLD = [
    # set 1: an answerable key, a twin pair, money, a list, a count, a boolean
    {
        "id": "a",
        "set": 1,
        "kind": "customer",
        "value": "CRM-100001",
        "abstain": False,
        "evidence": [["NH-10001", "CRM-100001"]],
        "twin": None,
    },
    {
        "id": "b",
        "set": 1,
        "kind": "tier",
        "value": "Gold",
        "abstain": False,
        "evidence": [["MSA-2024-0001"], ["AMD-100001"]],
        "twin": "c",
    },
    {
        "id": "c",
        "set": 1,
        "kind": "tier",
        "value": None,
        "abstain": True,
        "evidence": None,
        "twin": "b",
    },
    {
        "id": "d",
        "set": 1,
        "kind": "monthly_fees",
        "value": "1250.50",
        "abstain": False,
        "evidence": [["MSA-2024-0001"]],
        "twin": None,
    },
    {
        "id": "e",
        "set": 1,
        "kind": "contracts",
        "value": ["MSA-2024-0001", "MSA-2024-0002"],
        "abstain": False,
        "evidence": [["MSA-2024-0001"], ["MSA-2024-0002"]],
        "twin": None,
    },
    {
        "id": "f",
        "set": 1,
        "kind": "ticket_count",
        "value": 3,
        "abstain": False,
        "evidence": None,
        "twin": None,
    },
    {
        "id": "g",
        "set": 1,
        "kind": "same_customer",
        "value": False,
        "abstain": False,
        "evidence": None,
        "twin": None,
    },
    # set 2: an unanswerable request with no twin (a repeat whose record was deleted)
    {
        "id": "h",
        "set": 2,
        "kind": "tier",
        "value": None,
        "abstain": True,
        "evidence": None,
        "twin": None,
    },
    {
        "id": "i",
        "set": 2,
        "kind": "owner",
        "value": "T101",
        "abstain": False,
        "evidence": [["MEMO-1001"]],
        "twin": None,
    },
]

PERFECT = {
    "a": {"id": "a", "value": "CRM-100001", "evidence": ["NH-10001"], "abstain": False},
    "b": {
        "id": "b",
        "value": "Gold",
        "evidence": ["AMD-100001", "MSA-2024-0001"],
        "abstain": False,
    },
    "c": {"id": "c", "value": None, "evidence": [], "abstain": True},
    "d": {
        "id": "d",
        "value": "1250.50",
        "evidence": ["MSA-2024-0001"],
        "abstain": False,
    },
    "e": {
        "id": "e",
        "value": ["MSA-2024-0001", "MSA-2024-0002"],
        "evidence": ["MSA-2024-0001", "MSA-2024-0002"],
        "abstain": False,
    },
    "f": {"id": "f", "value": 3, "evidence": [], "abstain": False},
    "g": {"id": "g", "value": False, "evidence": [], "abstain": False},
    "h": {"id": "h", "value": None, "evidence": [], "abstain": True},
    "i": {"id": "i", "value": "T101", "evidence": ["MEMO-1001"], "abstain": False},
}


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        check.failed = True


check.failed = False


def main():
    m = score.answer_metrics(GOLD, PERFECT)
    check(
        "all right: acc 1 and priced 1 in both sets",
        m["acc_1"] == 1 and m["priced_1"] == 1 and m["acc_2"] == 1,
    )
    check("evidence all right: E = 1", score.evidence_metric(GOLD, PERFECT) == 1.0)

    blank = {
        k: {"id": k, "value": None, "evidence": [], "abstain": True} for k in PERFECT
    }
    m = score.answer_metrics(GOLD, blank)
    check(
        "blanket abstention earns nothing and costs nothing",
        m["acc_1"] == 0
        and m["priced_1"] == 0
        and m["acc_2"] == 0
        and m["priced_2"] == 0,
    )
    check(
        "an abstention where there is no answer counts neither way",
        m["counts_2"] == {"answerable": 1, "right": 0, "wrong": 0, "requests": 2},
    )
    check(
        "missing answers count as abstentions",
        score.answer_metrics(GOLD, {})["counts_1"]
        == {"answerable": 6, "right": 0, "wrong": 0, "requests": 7},
    )

    wrong = dict(PERFECT)
    wrong["b"] = {"id": "b", "value": "Silver", "evidence": [], "abstain": False}
    wrong["c"] = {"id": "c", "value": "Gold", "evidence": [], "abstain": False}
    m = score.answer_metrics(GOLD, wrong)
    check(
        "a wrong tier and an answered unanswerable are two wrongs",
        m["counts_1"] == {"answerable": 6, "right": 5, "wrong": 2, "requests": 7},
    )
    check(
        "acc = c / N and priced = (c - w) / N over the answerable requests",
        abs(m["acc_1"] - 5 / 6) < 1e-12 and abs(m["priced_1"] - 3 / 6) < 1e-12,
    )

    alt = dict(PERFECT)
    alt["d"] = {
        "id": "d",
        "value": 1250.5,
        "evidence": ["MSA-2024-0001"],
        "abstain": False,
    }
    alt["e"] = {
        "id": "e",
        "value": ["MSA-2024-0002", "MSA-2024-0001"],
        "evidence": ["MSA-2024-0001"],
        "abstain": False,
    }
    alt["f"] = {"id": "f", "value": True, "evidence": [], "abstain": False}
    alt["g"] = {"id": "g", "value": 0, "evidence": [], "abstain": False}
    m = score.answer_metrics(GOLD, alt)
    check(
        "money as a number is right; a list in another order is right",
        m["counts_1"]["right"] == 4,
    )
    check("True is not 3 and 0 is not False", m["counts_1"]["wrong"] == 2)
    dup = dict(PERFECT)
    dup["e"] = {
        "id": "e",
        "value": ["MSA-2024-0001", "MSA-2024-0001", "MSA-2024-0002"],
        "evidence": [],
        "abstain": False,
    }
    check(
        "a list with a duplicate is wrong",
        score.answer_metrics(GOLD, dup)["counts_1"]["wrong"] == 1,
    )

    ev = dict(PERFECT)
    ev["a"] = {
        "id": "a",
        "value": "CRM-100001",
        "evidence": ["CRM-100001", "CT-999999"],
        "abstain": False,
    }
    ev["b"] = {
        "id": "b",
        "value": "Gold",
        "evidence": ["MSA-2024-0001"],
        "abstain": False,
    }
    ev["e"] = {
        "id": "e",
        "value": ["MSA-2024-0001", "MSA-2024-0002"],
        "evidence": ["X"] * 6,
        "abstain": False,
    }
    got = score.evidence_metric(GOLD, ev)
    want = (2 * 1 * 0.5 / 1.5 + 2 * 0.5 * 1 / 1.5 + 1 + 0 + 1) / 5
    check(
        f"evidence F1 per answer, six citations score 0 ({got:.4f} vs {want:.4f})",
        abs(got - want) < 1e-12,
    )
    wrong_value = dict(PERFECT)
    wrong_value["a"] = {
        "id": "a",
        "value": "CRM-100002",
        "evidence": ["NH-10001"],
        "abstain": False,
    }
    check(
        "evidence of a wrong answer counts 0",
        abs(score.evidence_metric(GOLD, wrong_value) - 0.8) < 1e-12,
    )

    gold_c = [
        {"key": "A", "records": ["r1", "r2", "r3"]},
        {"key": "B", "records": ["r4"]},
    ]
    check(
        "B-cubed: the same clusters is 1",
        score.bcubed(
            gold_c,
            [
                {"key": "x", "records": ["r3", "r2", "r1"]},
                {"key": "y", "records": ["r4"]},
            ],
        )
        == 1.0,
    )
    split = score.bcubed(
        gold_c,
        [
            {"key": "x", "records": ["r1"]},
            {"key": "y", "records": ["r2", "r3"]},
            {"key": "z", "records": ["r4"]},
        ],
    )
    p, r = 1.0, (1 / 3 + 2 / 3 + 2 / 3 + 1) / 4
    check(f"B-cubed of a split ({split:.4f})", abs(split - 2 * p * r / (p + r)) < 1e-12)
    lumped = score.bcubed(
        gold_c, [{"key": "x", "records": ["r1", "r2", "r3", "r4", "zz"]}]
    )
    p, r = (3 / 4 * 3 + 1 / 4) / 4, 1.0
    check(
        f"B-cubed of a lump, unknown ids ignored ({lumped:.4f})",
        abs(lumped - 2 * p * r / (p + r)) < 1e-12,
    )
    check(
        "B-cubed of nothing exported: every record alone",
        abs(score.bcubed(gold_c, []) - 2 * 1 * 0.5 / 1.5) < 1e-12,
    )

    ge = [
        {
            "type": "owns",
            "from": "T1",
            "to": "S1",
            "from_date": "2023-01-01",
            "to_date": None,
        },
        {
            "type": "raised",
            "from": "DL-1",
            "to": "A",
            "from_date": None,
            "to_date": None,
        },
    ]
    check("edge F1 exact", score.edge_f1(ge, list(reversed(ge))) == 1.0)
    half = score.edge_f1(ge, [ge[0], {**ge[1], "to": "B"}])
    check("edge F1 one of two", abs(half - 0.5) < 1e-12)
    check(
        "edge F1: a period end of '' is not null",
        score.edge_f1(ge, [{**ge[0], "to_date": ""}, ge[1]]) == 0.5,
    )

    checks = [
        {"family": "gone", "id": "MSA-1", "source": "contracts", "night": 1},
        {"family": "gone", "id": "CT-1", "source": "contacts", "night": 2},
        {"family": "merge", "winner": "r2", "loser": "r9", "night": 1, "key": "A"},
        {"family": "moved", "edge": "holds", "id": "MSA-2", "key": "A"},
        {"family": "moved", "edge": "raised", "id": "DL-1", "key": None},
    ]
    cust = [{"key": "A", "records": ["r1", "r2"]}]
    edges = [
        {
            "type": "holds",
            "from": "A",
            "to": "MSA-2",
            "from_date": "2024-01-01",
            "to_date": "2024-12-31",
        }
    ]
    gold_s = [{"id": "q", "set": 3}]
    s, fam = score.survival(
        checks, cust, edges, gold_s, {"q": {"evidence": ["CT-1"]}}, edges
    )
    check(
        f"survival: a cited deleted contact fails, the rest pass ({fam})",
        fam == {"gone": 0.5, "merge": 1.0, "moved": 1.0} and abs(s - 2.5 / 3) < 1e-12,
    )
    s, fam = score.survival(
        checks, cust + [{"key": "r9", "records": ["r9"]}], [], gold_s, {}, edges
    )
    check(
        f"survival: a listed loser fails; gone counts for nothing without the expected edges ({fam})",
        fam["merge"] == 0.0 and fam["moved"] == 0.5 and fam["gone"] == 0.0,
    )
    raised = edges + [
        {
            "type": "raised",
            "from": "DL-1",
            "to": "A",
            "from_date": None,
            "to_date": None,
        }
    ]
    s, fam = score.survival(checks, cust, raised, gold_s, {}, edges)
    check(
        f"survival: a ticket expected to belong to nobody fails when exported for a customer ({fam})",
        fam["moved"] == 0.5,
    )

    anchors = {k: 0.4 for k in score.WEIGHTS}
    raw = {k: 1.0 for k in score.WEIGHTS}
    r, _ = score.reward(raw, anchors)
    check("expected results give 1", abs(r - 1.0) < 1e-12)
    r, _ = score.reward({k: 0.4 for k in score.WEIGHTS}, anchors)
    check("the unchanged service's results give 0", r == 0.0)
    r, _ = score.reward({k: 0.41 for k in score.WEIGHTS}, anchors)
    check("within the deadband above the anchor gives 0", r == 0.0)
    r, _ = score.reward({k: 0.995 for k in score.WEIGHTS}, anchors)
    check(f"anything short of the expected result is under 1 ({r:.6f})", r < 1.0)
    anchors2 = dict(anchors, G_er=0.97)
    r, parts = score.reward(dict(raw, G_er=0.0), anchors2)
    check(
        "a metric with a span under 0.05 is left out and its weight spread",
        parts["G_er"].get("left_out") and abs(r - 1.0) < 1e-12,
    )
    half_raw = {k: 0.4 + 0.5 * 0.59 + 0.01 for k in score.WEIGHTS}
    r, _ = score.reward(half_raw, anchors)
    check(
        f"halfway between anchor and expected gives 0.5 ({r:.6f})", abs(r - 0.5) < 1e-9
    )

    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.jsonl")
        with open(p, "w") as f:
            f.write(
                '{"id": "a", "value": "x"}\nnot json\n[1, 2]\n{"id": "a", "value": "second"}\n{"id": 5}\n'
            )
        got = score.answers_by_id([p])
        check(
            "first answer per id wins; junk lines skipped",
            got == {"a": {"id": "a", "value": "x"}},
        )
        check(
            "only the expected request ids are kept",
            score.answers_by_id([p], wanted={"b"}) == {},
        )
        q = os.path.join(d, "hostile.jsonl")
        with open(q, "w") as f:
            f.write('{"id": "x", "pad": "' + "y" * (score.MAX_LINE_BYTES + 10) + '"}\n')
            f.write('{"id": "deep", "v": ' + "[" * 20000 + "]" * 20000 + "}\n")
            f.write('{"id": "z", "value": 1}\n')
        got = score.answers_by_id([q])
        check(
            f"an over-long line and a too-deep line are skipped, the next line kept ({sorted(got)})",
            sorted(got) == ["z"],
        )
        big = os.path.join(d, "big.jsonl")
        with open(big, "w") as f:
            line = '{"id": "n%d", "value": "' + "v" * 1000 + '"}\n'
            f.writelines(line % i for i in range(30000))
        got = score.read_jsonl(big, max_bytes=1 << 20)
        check(
            f"reading stops at the byte bound ({len(got)} lines)", 900 < len(got) < 1100
        )
        got = score.read_jsonl(big, most=7)
        check("reading stops at the line bound", len(got) == 7)
        check(
            "a missing file reads as no answers",
            score.answers_by_id([os.path.join(d, "none")]) == {},
        )
        empty = os.path.join(d, "graph")
        os.makedirs(empty)
        check(
            "a missing export reads as empty",
            score.read_export(empty, {"customers": [], "edges": []}) == ([], []),
        )
    print(json.dumps({"failed": check.failed}))
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
