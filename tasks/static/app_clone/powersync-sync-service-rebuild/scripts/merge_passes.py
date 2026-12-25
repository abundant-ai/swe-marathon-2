"""Merge recording passes into the expected results the check bakes in.

usage: python3 -I scripts/merge_passes.py --cases tests/private/cases.json --out tests/private \
           --report REPORT.json [--recall-out RECALL_GOLD.json] PASS.json.gz [PASS.json.gz ...]

Each PASS is the pass.json.gz one recording pass wrote (verify.py, recording mode, run on the
reference solution's tree). A unit is kept only when every pass gave it, and gave it the same
canonical text. Allowed filters, each counted in the report: validation documents whose answer a
fixed placeholder would already earn credit on (an empty answer; a fatal diagnostic at offset 0
spanning the first ten characters, or of text that does not parse); identities whose connection
PowerSync refused (bucket assignment); clients and windows that hold nothing at all; sessions
whose SQL Postgres refused. The merge stops, writing nothing, when a family loses more than 3% of
its units to disagreement between passes or to failed runs, more than 10% to refusals, when the
client SDK and the raw client disagree on a session's final state, or when the derived time limits
do not fit the check's own time.

Writes OUT/gold.json and OUT/limits.json. Time limits: each area's window is four times the
slowest pass's time for that area (at least 300 s, rounded up to 100 s); the scale targets are
three times the slowest pass's figures (rounded up to 30 s and 0.5 s), with the memory limit at
2 GiB. The report lists every drop, the distinct diagnostic message shapes per document class,
and the figures behind each limit.
"""

import argparse
import gzip
import json
import math
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
)

from harness import gold

UNSTABLE_MAX = 0.03
REFUSED_MAX = 0.10
WATCHDOG_BUDGET = 6600
MEMORY_LIMIT = 2 << 30


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def same(values):
    texts = {gold.text(v) for v in values}
    return len(texts) == 1


def ok_answer(a):
    return (
        isinstance(a, dict) and "error" not in a and isinstance(a.get("errors"), list)
    )


class Tally:
    def __init__(self):
        self.data = {}

    def add(self, fam, reason, item):
        self.data.setdefault(fam, {}).setdefault(reason, []).append(item)

    def count(self, fam, reasons):
        return sum(len(self.data.get(fam, {}).get(r, [])) for r in reasons)


def merge_p1(cases, passes, tally, fam="p1", known_shapes=()):
    docs = cases.get(fam) or []
    klass = {d["id"]: d.get("klass") for d in docs}
    parse_shapes = set(known_shapes)
    for d in docs:
        if d.get("klass") != "parse":
            continue
        for p in passes:
            a = (p.get(fam) or {}).get(d["id"])
            if ok_answer(a):
                for e in a["errors"]:
                    if e[0] == "fatal":
                        parse_shapes.add(gold.message_shape(e[3]))
    out = {}
    shapes = {}
    for d in docs:
        answers = [(p.get(fam) or {}).get(d["id"]) for p in passes]
        if not all(ok_answer(a) for a in answers):
            refused = any(isinstance(a, dict) and a.get("refused") for a in answers)
            tally.add(fam, "refused" if refused else "failed", d["id"])
            continue
        if not same(answers):
            tally.add(fam, "unstable", d["id"])
            continue
        a = answers[0]
        free = gold.free_flags(a["errors"], parse_shapes)
        for e, f in zip(a["errors"], free):
            key = "{}:{}".format(klass[d["id"]], "free" if f else "full")
            shapes.setdefault(key, {})
            sh = gold.message_shape(e[3])
            shapes[key][sh] = shapes[key].get(sh, 0) + 1
        fam_out = {"errors": a["errors"], "tables": a["tables"], "free": free}
        if fam == "p1":
            if not a["errors"] and not a["tables"]:
                tally.add(fam, "placeholder", d["id"])
                continue
            if any(
                e[0] == "fatal" and e[1] == 0 and (f or e[2] == 10)
                for e, f in zip(a["errors"], free)
            ):
                tally.add(fam, "placeholder", d["id"])
                continue
        out[d["id"]] = fam_out
    return out, shapes, sorted(parse_shapes)


def merge_sessions(fam, cases, passes, tally):
    out = {}
    for c in cases[fam]:
        recs = [(p.get(fam) or {}).get(c["id"]) for p in passes]
        if not all(isinstance(r, dict) and "units" in r for r in recs):
            refused = any(
                isinstance(r, dict) and r.get("refused") == "sql" for r in recs
            )
            tally.add(fam, "refused" if refused else "failed", c["id"])
            continue
        units = {}
        for u in sorted(recs[0]["units"]):
            texts = [r["units"].get(u) for r in recs]
            if any(t is None for t in texts) or len(set(texts)) != 1:
                tally.add(fam, "unstable", f"{c['id']}/{u}")
                continue
            t = texts[0]
            if gold.has_unmatched(t):
                tally.add(fam, "unstable", f"{c['id']}/{u}")
                continue
            if fam == "p1c" and gold.p1c_is_empty(t):
                tally.add(fam, "placeholder", f"{c['id']}/{u}")
                continue
            if fam == "p3" and gold.p3_is_empty(t):
                tally.add(fam, "placeholder", f"{c['id']}/{u}")
                continue
            units[u] = t
        for r in recs:
            for name in r.get("connect_failed") or []:
                tally.add(fam, "connect refused", f"{c['id']}/{name}")
        extra = set()
        for r in recs:
            extra |= set(r["units"]) - set(recs[0]["units"])
        for u in sorted(extra):
            tally.add(fam, "unstable", f"{c['id']}/{u}")
        if units:
            entry = {"units": units}
            if "profile" in recs[0]:
                entry["profile"] = recs[0]["profile"]
            out[c["id"]] = entry
    return out


def merge_p2(cases, passes, tally, problems):
    out = {}
    for c in cases["p2"]:
        recs = [(p.get("p2") or {}).get(c["id"]) for p in passes]
        if not all(isinstance(r, dict) and "truth" in r for r in recs):
            refused = any(
                isinstance(r, dict) and r.get("refused") == "sql" for r in recs
            )
            tally.add("p2", "refused" if refused else "failed", c["id"])
            continue
        truth = {}
        for conn in sorted(recs[0]["truth"]):
            states = [r["truth"].get(conn) for r in recs]
            if not same(states):
                tally.add("p2", "unstable", f"{c['id']}/{conn}")
                continue
            t = states[0]
            if not t or t[max(t, key=int)] == gold.EMPTY_STATE:
                tally.add("p2", "placeholder", f"{c['id']}/{conn}")
                continue
            for r in recs:
                check = (r.get("sdk") or {}).get(conn) or {}
                if check.get("error"):
                    problems.setdefault("sdk_errors", []).append(
                        {"unit": f"{c['id']}/{conn}", "error": check["error"]}
                    )
                elif not check.get("agrees"):
                    problems.setdefault("sdk_disagreements", []).append(
                        {"unit": f"{c['id']}/{conn}", **check}
                    )
            truth[conn] = t
        if truth:
            out[c["id"]] = {"truth": truth}
    return out


def round_up(x, step):
    return math.ceil(x / step) * step


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--recall-out")
    ap.add_argument(
        "--allow-sdk-errors",
        action="store_true",
        help="keep going when the SDK cross-check could not run (disagreements still stop)",
    )
    ap.add_argument("passes", nargs="+")
    a = ap.parse_args()
    with open(a.cases, encoding="utf-8") as f:
        cases = json.load(f)
    passes = [load(p) for p in a.passes]
    tally = Tally()
    problems = {}

    expected = {}
    expected["p1"], shapes, parse_shapes = merge_p1(cases, passes, tally)
    for fam in ("p1c", "p3", "p4"):
        expected[fam] = merge_sessions(fam, cases, passes, tally)
    expected["p2"] = merge_p2(cases, passes, tally, problems)

    p5s = [p.get("p5") or {} for p in passes]
    users = [p5.get("users") or {} for p5 in p5s]
    if not users[0] or not same(users) or len(users[0]) != len(cases["p5"]["users"]):
        problems["p5"] = (
            "the passes do not agree on every user's share, or some are missing"
        )
    expected["p5"] = {"users": users[0]}

    timing = {}
    for fam in ("p1", "p1c", "p2", "p3", "p4"):
        worst = max(float((p.get("timing") or {}).get(fam) or 0) for p in passes)
        timing[fam] = worst
    family_seconds = {fam: max(300, round_up(4 * t, 100)) for fam, t in timing.items()}
    initial = [p5.get("initial_s") for p5 in p5s]
    lag = [p5.get("lag_p95_s") for p5 in p5s]
    rss = [p5.get("rss_max") or 0 for p5 in p5s]
    if any(x is None for x in initial + lag):
        problems["p5_figures"] = {"initial_s": initial, "lag_p95_s": lag}
        limits_p5 = None
    else:
        limits_p5 = {
            "initial_s": float(round_up(3 * max(initial), 30)),
            "lag_p95_s": float(round_up(3 * max(lag), 0.5)),
            "settle_s": float(max(60, round_up(12 * max(lag), 10))),
            "rss_bytes": MEMORY_LIMIT,
        }
        if max(rss) > 0.75 * MEMORY_LIMIT:
            problems["p5_memory"] = f"the reference itself peaked at {max(rss)} bytes"
    budget = sum(family_seconds.values()) + (limits_p5 or {}).get("initial_s", 0) + 300
    if budget > WATCHDOG_BUDGET:
        problems["time"] = f"the windows add up to {budget} s, over {WATCHDOG_BUDGET} s"

    report = {
        "passes": len(passes),
        "kept": {
            "p1": len(expected["p1"]),
            "p1b_diagnostics": sum(gold_den(g) for g in expected["p1"].values()),
            "p1c": sum(len(e["units"]) for e in expected["p1c"].values()),
            "p2": sum(len(e["truth"]) for e in expected["p2"].values()),
            "p3": sum(len(e["units"]) for e in expected["p3"].values()),
            "p4": sum(len(e["units"]) for e in expected["p4"].values()),
            "p5_users": len(expected["p5"]["users"]),
        },
        "dropped": {
            fam: {r: len(v) for r, v in reasons.items()}
            for fam, reasons in tally.data.items()
        },
        "dropped_units": tally.data,
        "message_shapes": shapes,
        "parse_shapes": parse_shapes,
        "timing": timing,
        "family_seconds": family_seconds,
        "p5_figures": {"initial_s": initial, "lag_p95_s": lag, "rss_max": rss},
        "limits_p5": limits_p5,
        "problems": problems,
    }
    # Whole documents and sessions, then the units of the sessions that ran.
    for fam in ("p1", "p1c", "p2", "p3", "p4"):
        whole = len(cases[fam])
        lost = tally.count(fam, ("failed",)) + (
            tally.count(fam, ("unstable",)) if fam == "p1" else 0
        )
        refused = tally.count(fam, ("refused",))
        if lost / whole > UNSTABLE_MAX:
            problems.setdefault("lost", {})[fam] = f"{lost} of {whole} runs"
        if refused / whole > REFUSED_MAX:
            problems.setdefault("refused", {})[fam] = f"{refused} of {whole} runs"
        if fam != "p1":
            kept = report["kept"][fam]
            unstable = tally.count(fam, ("unstable",))
            if kept + unstable and unstable / (kept + unstable) > UNSTABLE_MAX:
                problems.setdefault("unstable", {})[fam] = (
                    f"{unstable} of {kept + unstable} units"
                )
            if fam == "p1c":
                gone = tally.count(fam, ("connect refused",)) / len(passes)
                if gone / (6 * whole) > REFUSED_MAX:
                    problems.setdefault("refused", {})[fam + " identities"] = (
                        f"{gone:.0f}"
                    )
    with open(a.report, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    if a.recall_out:
        recall, _, _ = merge_p1(
            cases, passes, Tally(), fam="r1", known_shapes=parse_shapes
        )
        with open(a.recall_out, "w", encoding="utf-8") as f:
            json.dump(recall, f, ensure_ascii=False, indent=1)
    blocking = {
        k: v for k, v in problems.items() if k != "sdk_errors" or not a.allow_sdk_errors
    }
    print(
        json.dumps(
            {"kept": report["kept"], "dropped": report["dropped"], "problems": problems}
        )
    )
    if blocking:
        print("not merged: see the report", file=sys.stderr)
        return 1
    with open(os.path.join(a.out, "gold.json"), "w", encoding="utf-8") as f:
        json.dump(
            expected, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
    with open(os.path.join(a.out, "limits.json"), "w", encoding="utf-8") as f:
        json.dump(
            {"family_seconds": family_seconds, "p5": limits_p5},
            f,
            indent=1,
            sort_keys=True,
        )
        f.write("\n")
    return 0


def gold_den(g):
    return sum(1 for f in g["free"] if not f)


if __name__ == "__main__":
    sys.exit(main())
