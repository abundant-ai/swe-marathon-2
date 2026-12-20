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
        "all right: priced 1 in both sets",
        m["priced_1"] == 1 and m["priced_2"] == 1,
    )
    check("evidence all right: E = 1", score.evidence_metric(GOLD, PERFECT) == 1.0)

    blank = {
        k: {"id": k, "value": None, "evidence": [], "abstain": True} for k in PERFECT
    }
    m = score.answer_metrics(GOLD, blank)
    check(
        "blanket abstention earns nothing and costs nothing",
        m["priced_1"] == 0 and m["priced_2"] == 0,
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
        "priced = (c - w) / N over the answerable requests",
        abs(m["priced_1"] - 3 / 6) < 1e-12,
    )
    guess = {
        k: {"id": k, "value": "nonsense", "evidence": [], "abstain": False}
        for k in PERFECT
    }
    check(
        "guessing everything scores below blanket abstention (no floor at 0)",
        score.answer_metrics(GOLD, guess)["priced_1"] == -7 / 6,
    )
    obj = {"customer": "A", "contract": None, "tier": None, "team": "T1"}
    check(
        "objects compare key by key, null only equal to null",
        score.same_value(obj, dict(obj))
        and not score.same_value(obj, dict(obj, contract=""))
        and not score.same_value(obj, {k: v for k, v in obj.items() if k != "team"}),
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
        "money as a number and a list in another order are wrong",
        m["counts_1"]["right"] == 2,
    )
    check(
        "True is not 3 and 0 is not False (four wrongs in all)",
        m["counts_1"]["wrong"] == 4,
    )
    spellings = [
        1250.0,
        1250,
        "1250.0",
        "1250.000",
        "+1250.00",
        " 01250.00 ",
        "01250.00",
        "1.25e3",
        " 1250.00",
        "1250.00 ",
        "1,250.00",
        True,
        None,
    ]
    check(
        "money is right only as the exact two-decimal string",
        score.same_value("1250.00", "1250.00")
        and not any(score.same_value("1250.00", v) for v in spellings),
    )
    check(
        "a key or id with padding or another case is wrong",
        not score.same_value("CRM-100001", " CRM-100001")
        and not score.same_value("CRM-100001", "CRM-100001 ")
        and not score.same_value("CRM-100001", "crm-100001"),
    )
    lst = ["MSA-2024-0001", "MSA-2024-0002", "MSA-2024-0003"]
    check(
        "a list is right only in its sorted order",
        score.same_value(lst, list(lst))
        and not score.same_value(lst, list(reversed(lst)))
        and not score.same_value(lst, lst[:2])
        and not score.same_value(lst, lst + [lst[0]])
        and not score.same_value(lst, tuple(lst)),
    )
    nested = {"S1": "T1", "S2": None}
    check(
        "values inside an object follow the same rules",
        score.same_value(nested, {"S2": None, "S1": "T1"})
        and not score.same_value(nested, {"S1": " T1", "S2": None})
        and not score.same_value({"k": lst}, {"k": list(reversed(lst))})
        and not score.same_value({"fee": "10.00"}, {"fee": 10.0}),
    )
    check(
        "counts are integers only",
        score.same_value(3, 3)
        and not score.same_value(3, 3.0)
        and not score.same_value(3, "3")
        and not score.same_value(1, True),
    )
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
    want = (2 * 1 * 0.5 / 1.5 + 2 * 0.5 * 1 / 1.5 + 1 + 0 + 1 - 1) / 5
    check(
        f"evidence F1 per answer; six citations score 0 and break the form, costing one more ({got:.4f} vs {want:.4f})",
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
        {"key": "r1", "records": ["r1", "r2", "r3"]},
        {"key": "r4", "records": ["r4"]},
    ]
    same = [
        {"key": "r1", "records": ["r3", "r2", "r1"]},
        {"key": "r4", "records": ["r4"]},
    ]
    check(
        "keyed B-cubed: the same customers and keys is 1",
        score.bcubed(gold_c, same) == 1.0,
    )
    split = score.bcubed(
        gold_c,
        [
            {"key": "r1", "records": ["r1"]},
            {"key": "r1", "records": ["r2", "r3"]},
            {"key": "r4", "records": ["r4"]},
        ],
    )
    p, r = 4 / 5, (1 / 3 + 2 / 3 + 2 / 3 + 1) / 4
    check(
        f"keyed B-cubed of a split under one key: the second line's key costs one listing ({split:.4f})",
        abs(split - 2 * p * r / (p + r)) < 1e-12,
    )
    rekeyed = score.bcubed(
        gold_c, [{"key": "r2", "records": ["r1", "r2", "r3"]}, same[1]]
    )
    p = r = 1 / 4
    check(
        f"a wrong key counts its records 0 ({rekeyed:.4f})",
        abs(rekeyed - 2 * p * r / (p + r)) < 1e-12,
    )
    unknown = score.bcubed(gold_c, same + [{"key": "zz", "records": ["zz"]}])
    p, r = 4 / 5, 1.0
    check(
        f"a record not on file costs precision ({unknown:.4f})",
        abs(unknown - 2 * p * r / (p + r)) < 1e-12,
    )
    missing = score.bcubed(gold_c, same[:1])
    p, r = 1.0, 3 / 4
    check(
        f"a missing customer costs recall ({missing:.4f})",
        abs(missing - 2 * p * r / (p + r)) < 1e-12,
    )
    check("nothing exported is 0", score.bcubed(gold_c, []) == 0.0)
    only = score.bcubed(
        gold_c,
        [{"key": "r1", "records": ["r1"]}, {"key": "r2", "records": ["r2", "r3"]}],
        only={"r1", "r2"},
    )
    check(
        f"the contested term counts only its records ({only:.4f})",
        abs(only - 0.25) < 1e-12,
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
    full, per = score.edge_metric(ge, list(reversed(ge)))
    check("edge metric exact", full == 1.0 and set(per.values()) == {1.0})
    half, per = score.edge_metric(ge, [ge[0], {**ge[1], "to": "B"}])
    want = 1 - score.EDGE_WEIGHTS["raised"]
    check(
        f"edge metric: one type wrong loses that type's weight ({half:.4f})",
        abs(half - want) < 1e-12,
    )
    blank, per = score.edge_metric(ge, [{**ge[0], "to_date": ""}, ge[1]])
    check(
        "edge metric: a period end of '' is not null",
        per["owns"] == 0.0 and per["raised"] == 1.0,
    )

    checks = [
        {"family": "gone", "id": "MSA-1", "source": "contracts", "night": 1},
        {"family": "gone", "id": "CT-1", "source": "contacts", "night": 2},
        {
            "family": "merge",
            "winner": "r2",
            "loser": "r9",
            "night": 1,
            "key": "A",
            "records": ["A", "r2"],
        },
        {"family": "moved", "edge": "holds", "id": "MSA-2", "key": "A"},
        {"family": "moved", "edge": "raised", "id": "DL-1", "key": None},
    ]
    cust = [{"key": "A", "records": ["A", "r2"]}]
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
        f"survival: a listed loser fails; gone and moved count for nothing without the expected edges ({fam})",
        fam["merge"] == 0.0 and fam["moved"] == 0.0 and fam["gone"] == 0.0,
    )
    s, fam = score.survival(
        checks, [{"key": "A", "records": ["A", "r2", "r5"]}], edges, gold_s, {}, edges
    )
    check(
        f"survival: a merge's customer needs exactly its records ({fam})",
        fam["merge"] == 0.0,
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
    nobody = [{"family": "moved", "edge": "holds", "id": "MSA-3", "key": None}]
    s, fam = score.survival(nobody, cust, edges, gold_s, {}, edges)
    check(
        f"survival: a contract of nobody must still be described ({fam})",
        fam["moved"] == 0.0,
    )
    tiered = edges + [
        {
            "type": "tier",
            "from": "MSA-3",
            "to": "Gold",
            "from_date": "2024-01-01",
            "to_date": "2024-12-31",
        }
    ]
    s, fam = score.survival(nobody, cust, tiered, gold_s, {}, edges)
    check(f"survival: ... and passes when it is ({fam})", fam["moved"] == 1.0)

    history = [
        {
            "family": "history",
            "check": "customer",
            "id": "r2",
            "key": "A",
            "records": ["A", "r2"],
        },
        {"family": "history", "check": "holds", "id": "MSA-2", "key": "A"},
        {"family": "history", "check": "holds", "id": "MSA-3", "key": None},
    ]
    s, fam = score.survival(history, cust, tiered, gold_s, {}, edges)
    check(
        f"survival history: exact customer, held contract and contract of nobody pass ({fam})",
        fam == {"history": 1.0} and s == 1.0,
    )
    s, fam = score.survival(
        history, [{"key": "r2", "records": ["A", "r2"]}], [], gold_s, {}, edges
    )
    check(
        f"survival history: a wrong key and missing edges fail every check ({fam})",
        fam["history"] == 0.0,
    )
    s, fam = score.survival(
        history,
        [{"key": "A", "records": ["A"]}, {"key": "r2", "records": ["r2"]}],
        tiered,
        gold_s,
        {},
        edges,
    )
    check(
        f"survival history: a customer split apart fails its check only ({fam})",
        abs(fam["history"] - 2 / 3) < 1e-12,
    )
    s, fam = score.survival(checks + history, cust, tiered, gold_s, {}, edges)
    check(
        f"survival: history is a fourth family of equal weight ({fam})",
        set(fam) == {"gone", "merge", "moved", "history"}
        and abs(s - sum(fam.values()) / 4) < 1e-12,
    )

    # evidence rules on every answer line (REQUESTS.md, "Evidence")
    on_file = {
        k: {
            "CRM-100001",
            "NH-10001",
            "MSA-2024-0001",
            "MSA-2024-0002",
            "AMD-100001",
            "MEMO-1001",
        }
        for k in score.SETS
    }
    on_file[2] = on_file[1] - {"MSA-2024-0001"}
    base = score.evidence_metric(GOLD, PERFECT, on_file)
    check(f"evidence all right with the on-file check: E = 1 ({base})", base == 1.0)

    def e_with(changes):
        got = dict(PERFECT)
        for k, v in changes.items():
            got[k] = dict(PERFECT[k], **v)
        counts = {}
        return score.evidence_metric(GOLD, got, on_file, counts), counts

    n_e = sum(1 for g in GOLD if not g["abstain"] and g.get("evidence"))
    for name, changes, why in [
        (
            "a no-evidence kind citing a record",
            {"g": {"evidence": ["CRM-100001"]}},
            "kind takes none",
        ),
        (
            "a count citing three records that never existed",
            {"f": {"evidence": ["X-1", "X-2", "X-3"]}},
            "not on file",
        ),
        (
            "a no-evidence kind citing 500 records",
            {"g": {"evidence": ["CRM-100001"] * 500}},
            "form",
        ),
        ("evidence that is not a list", {"g": {"evidence": "CRM-100001"}}, "form"),
        ("evidence with a number in it", {"f": {"evidence": [5]}}, "form"),
        (
            "an abstention citing a record that never existed",
            {"c": {"evidence": ["CRM-000000"]}},
            "not on file",
        ),
        (
            "an abstention citing a record deleted before its set",
            {"h": {"evidence": ["MSA-2024-0001"]}},
            "not on file",
        ),
    ]:
        got, counts = e_with(changes)
        check(
            f"evidence rule: {name} costs one answer's worth of E ({got:.4f}; {counts['why']})",
            abs(got - (n_e - 1) / n_e) < 1e-12 and counts["why"] == {why: 1},
        )
    got, counts = e_with({"c": {"evidence": ["CRM-100001"]}})
    check(
        f"an abstention citing a record on file breaks no rule ({got})",
        got == 1.0 and counts["broken"] == 0,
    )
    empty_gold = GOLD + [
        {
            "id": "j",
            "set": 1,
            "kind": "contracts",
            "value": [],
            "abstain": False,
            "evidence": [],
            "twin": None,
        }
    ]
    right_empty = dict(
        PERFECT, j={"id": "j", "value": [], "evidence": [], "abstain": False}
    )
    check(
        "a right answer with no expected evidence citing nothing breaks no rule",
        score.evidence_metric(empty_gold, right_empty, on_file) == 1.0,
    )
    cites = dict(right_empty, j=dict(right_empty["j"], evidence=["MSA-2024-0001"]))
    counts = {}
    got = score.evidence_metric(empty_gold, cites, on_file, counts)
    check(
        f"a right answer with no expected evidence citing a record costs one ({got:.4f})",
        abs(got - (n_e - 1) / n_e) < 1e-12 and counts["why"] == {"expected none": 1},
    )
    flood = {
        g["id"]: {
            "id": g["id"],
            "value": PERFECT.get(g["id"], {}).get("value"),
            "evidence": [f"CRM-{i:06d}" for i in range(500)],
            "abstain": PERFECT.get(g["id"], {}).get("abstain", True),
        }
        for g in empty_gold
    }
    check(
        "citing 500 records everywhere leaves E at 0",
        score.evidence_metric(empty_gold, flood, on_file) == 0.0,
    )
    stale = dict(PERFECT)
    stale["i"] = dict(PERFECT["i"], evidence=["MEMO-1001", "MSA-2024-0001"])
    counts = {}
    got = score.evidence_metric(GOLD, stale, on_file, counts)
    want = (n_e - 1 + 2 * 0.5 * 1 / 1.5 - 1) / n_e
    check(
        f"a right answer citing a record no longer on file loses precision and one more ({got:.4f} vs {want:.4f})",
        abs(got - want) < 1e-12 and counts["why"] == {"not on file": 1},
    )
    both = dict(PERFECT)
    both["a"] = dict(PERFECT["a"], evidence=["CRM-100001", "NH-10001"])
    got = score.evidence_metric(GOLD, both, on_file)
    want = (n_e - 1 + 2 * 0.5 * 1 / 1.5) / n_e
    check(
        f"citing two acceptable records of one piece: precision 1/2 ({got:.4f} vs {want:.4f})",
        abs(got - want) < 1e-12,
    )
    twice = dict(PERFECT)
    twice["b"] = dict(PERFECT["b"], evidence=["MSA-2024-0001", "MSA-2024-0001"])
    got = score.evidence_metric(GOLD, twice, on_file)
    want = (n_e - 1 + 2 * 0.5 * 0.5 / 1.0) / n_e
    check(
        f"citing one record twice meets one piece once ({got:.4f} vs {want:.4f})",
        abs(got - want) < 1e-12,
    )
    check(
        "matching pairs each citation with a different piece",
        score.matched(["A", "B"], [{"A", "B"}, {"A"}]) == 2
        and score.matched(["A", "A"], [{"A"}, {"A"}]) == 2
        and score.matched(["A", "B"], [{"A", "B"}]) == 1,
    )
    spec = {
        "1": {"added": ["A", "B", "C"], "removed": []},
        "2": {"added": ["D"], "removed": ["B"]},
        **{str(k): {"added": [], "removed": []} for k in range(3, 7)},
    }
    sets = score.on_file_by_set(spec)
    check(
        "on-file sets follow the changes set by set",
        sets[1] == {"A", "B", "C"}
        and sets[2] == {"A", "C", "D"}
        and sets[6] == sets[2],
    )

    # the export's form: repeats, empty and duplicate lines, lines off the stated form
    for name, extra_lines in [
        (
            "a record listed again in another line",
            [{"key": "r4", "records": ["r4", "r2"]}],
        ),
        ("an empty customer line", [{"key": "zz", "records": []}]),
        ("a customer line repeated", [{"key": "r4", "records": ["r4"]}]),
        ("a line with an extra field", [{"key": "zz", "records": ["zz"], "note": 1}]),
    ]:
        got = score.bcubed(gold_c, same + extra_lines)
        check(f"keyed B-cubed: {name} costs precision ({got:.4f})", got < 1.0)
    got = score.bcubed(gold_c, same + same)
    p = 4 / (4 + 4 + 2)
    check(
        f"keyed B-cubed: every line twice counts each repeated record and key once more ({got:.4f})",
        abs(got - 2 * p * 1.0 / (p + 1.0)) < 1e-12,
    )
    junk_lines = [
        {
            "type": "owns",
            "from": "T1",
            "to": "S1",
            "from_date": "2023-01-01",
            "to_date": None,
            "w": 1,
        },
        {"type": "junk", "from": "A", "to": "B", "from_date": None, "to_date": None},
        {"type": "raised", "from": None, "to": "A", "from_date": None, "to_date": None},
        {"type": "raised", "from": "DL-1", "to": "A"},
    ]
    for line in junk_lines:
        got, per = score.edge_metric(ge, ge + [line])
        check(
            f"edge metric: a line off the stated form costs ({got:.4f}: {sorted(line)})",
            got < 1.0,
        )
    got, per = score.edge_metric(ge, ge * 4)
    want = 1 - (score.EDGE_WEIGHTS["owns"] + score.EDGE_WEIGHTS["raised"]) * (1 - 0.4)
    check(
        f"edge metric: every edge four times scores each type's F1 at precision 1/4 ({got:.4f} vs {want:.4f})",
        abs(got - want) < 1e-12,
    )
    got, per = score.edge_metric(ge, ge + [ge[1]])
    check(
        f"edge metric: one repeated edge costs its type ({per})",
        per["raised"] < 1.0 and per["owns"] == 1.0,
    )

    # census: every export line that differs from the expected export
    graph_c = {"customers": gold_c, "edges": ge}
    sorted_same = [{"key": c["key"], "records": sorted(c["records"])} for c in gold_c]
    check(
        "census: the expected export differs in nothing",
        score.census(graph_c, sorted_same, ge)["total"] == 0,
    )
    for name, cust, edges_, want in [
        ("a singleton dropped", sorted_same[:1], ge, 1),
        (
            "a fabricated singleton",
            sorted_same + [{"key": "zz", "records": ["zz"]}],
            ge,
            1,
        ),
        (
            "records listed out of order",
            [{"key": "r1", "records": ["r3", "r2", "r1"]}, sorted_same[1]],
            ge,
            2,
        ),
        ("a line repeated", sorted_same + [sorted_same[1]], ge, 1),
        ("an edge dropped", sorted_same, ge[:1], 1),
        ("an edge repeated", sorted_same, ge + [ge[0]], 1),
        ("an edge with a wrong end", sorted_same, [ge[0], {**ge[1], "to": "B"}], 2),
        ("a line off the form", sorted_same + [{"key": 5, "records": []}], ge, 1),
    ]:
        got = score.census(graph_c, cust, edges_)["total"]
        check(f"census: {name} counts {want} ({got})", got == want)
    raw1 = {k: 1.0 for k in score.WEIGHTS}
    r, parts = score.reward(
        dict(raw1, census={"total": 1}), {k: 0.0 for k in score.WEIGHTS}
    )
    check(
        f"one export line off costs a visible share of the reward ({r:.6f})",
        f"{r:.6f}" == f"{1 - score.CENSUS_STEP:.6f}" and parts["census"]["lines"] == 1,
    )
    r, _ = score.reward(
        dict(raw1, census={"total": 10**6}), {k: 0.0 for k in score.WEIGHTS}
    )
    check(
        f"the census factor stops at its cap ({r:.6f})",
        abs(r - (1 - score.CENSUS_STEP * score.CENSUS_CAP)) < 1e-12,
    )

    anchors = {k: 0.4 for k in score.WEIGHTS}
    raw = {k: 1.0 for k in score.WEIGHTS}
    r, _ = score.reward(raw, anchors)
    check("expected results give 1", abs(r - 1.0) < 1e-12)
    r, _ = score.reward({k: 0.4 for k in score.WEIGHTS}, anchors)
    check("the anchors' results give 0", r == 0.0)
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
