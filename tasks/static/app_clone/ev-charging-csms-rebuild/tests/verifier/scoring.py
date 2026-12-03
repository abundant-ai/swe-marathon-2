"""Families, weights and units, and the judgement of one played program against its expected forms.

R = sum over families f of WEIGHTS[f] * passed_units(f) / UNITS(f) / 100, where UNITS(f) is fixed by the
expected forms and does not change when a program fails, aborts or never starts.

Units:
- A0: every answer to a station call, with time fields masked, matched to its call by the station's message id;
- A1, A2, H2, H3: a whole program (every checkpoint exact);
- T1: each CDR of the program's final CDR list (a whole session), plus one for the money reported along the way
  (running costs, CDR lists, CostUpdated calls and totalCost answers, canon.money_trace);
- T2, N1: each marked step (a tariff request and its answer, a near-miss message and its answer, a check);
- F1, F2: a whole case, which passes only when all three of its schedules pass on their invariants.
"""

import json

import canon

WEIGHTS = {
    "A0": 4,
    "A1": 4,
    "A2": 4,
    "H2": 4,
    "H3": 4,
    "T1": 36,
    "T2": 14,
    "N1": 14,
    "F1": 8,
    "F2": 8,
}
WHOLE = ("A1", "A2", "H2", "H3")
MARKED = ("T2", "N1")


def mask_answers(rows):
    out = []
    for st, mid, action, a in rows:
        a = list(a)
        if action == "BootNotification" and len(a) == 3:
            a[2] = "*"
        elif (
            action == "Heartbeat"
            and len(a) == 1
            and a[0] != "none"
            and not (a and a[0] == "E")
        ):
            a[0] = "*"
        out.append([st, mid, action, a])
    return out


def expected_forms(family, run):
    """The forms a correct service produces, recorded from one played program."""
    steps = run["steps"]
    if family in ("F1", "F2"):
        c = {"final": canon.canon_final(steps, f2=family == "F2")}
        if family == "F2":
            c["race"] = canon.race_counts(steps)
        return c
    cs, a0 = canon.canon_steps(steps)
    if family == "A0":
        return {"a0": mask_answers(a0)}
    if family in MARKED:
        marks = [i for i, rec in enumerate(steps) if rec.get("step", {}).get("unit")]
        return {"marks": marks, "units": [cs[i] for i in marks]}
    if family == "T1":
        last = max(
            i
            for i, rec in enumerate(steps)
            if rec.get("op") == "api" and rec["step"].get("path") == "/api/cdrs"
        )
        return {
            "trace": canon.money_trace(steps, skip=last),
            "cdrs": canon.last_cdrs(steps),
        }
    return {"steps": cs}


def unit_count(family, truth):
    if family == "A0":
        return len(truth["a0"])
    if family in MARKED:
        return len(truth["units"])
    if family == "T1":
        return len(truth["cdrs"]) + 1
    return 1


def cdr_units(got, want):
    """Each expected CDR passes when the list holds it exactly as many times as expected."""
    keys = [json.dumps(x, sort_keys=True) for x in want]
    have = {}
    for x in got:
        k = json.dumps(x, sort_keys=True)
        have[k] = have.get(k, 0) + 1
    passed = 0
    for k in set(keys):
        n_want, n_have = keys.count(k), have.get(k, 0)
        if n_have == n_want:
            passed += n_want
        elif n_have < n_want:
            passed += n_have
    return passed


def judge(family, run, truth):
    """Returns (passed units, notes) for one schedule of one case."""
    if not run or not run.get("ready"):
        return 0, "service not ready within 15 s"
    steps = run["steps"]
    if family == "A0":
        got = {}
        for row in mask_answers(canon.canon_steps(steps, mask=True)[1]):
            got.setdefault((row[0], row[1]), row)
        want = truth["a0"]
        hit = sum(1 for x in want if got.get((x[0], x[1])) == x)
        return hit, "" if hit == len(want) else f"A0 {hit}/{len(want)}"
    if family in WHOLE:
        got = canon.canon_steps(steps)[0]
        d = canon.first_diff(got, truth["steps"])
        return (1, "") if d is None and not run["aborted"] else (0, d or "aborted")
    if family in MARKED:
        cs = canon.canon_steps(steps)[0]
        hit, notes = 0, []
        for i, want in zip(truth["marks"], truth["units"]):
            got = cs[i] if i < len(cs) else None
            if got == want:
                hit += 1
            elif len(notes) < 3:
                notes.append(f"step {i}: {canon.first_diff(got, want)}")
        return hit, "; ".join(notes)
    if family == "T1":
        last = [
            i
            for i, rec in enumerate(steps)
            if rec.get("op") == "api" and rec["step"].get("path") == "/api/cdrs"
        ]
        trace = canon.money_trace(steps, skip=last[-1] if last else None)
        d = canon.first_diff(trace, truth["trace"])
        n = cdr_units(canon.last_cdrs(steps), truth["cdrs"])
        trace_ok = d is None and not run["aborted"]
        return n + (1 if trace_ok else 0), "" if trace_ok else (d or "aborted")
    final = canon.canon_final(steps, f2=family == "F2")
    probs = []
    d = canon.first_diff(final, truth["final"])
    if d:
        probs.append("final: " + d)
    probs += ["obligation: " + p for p in canon.obligations(steps, run["lost"])]
    if family == "F2":
        if canon.race_counts(steps) != truth.get("race", {}):
            probs.append(
                "race counts {!r} != {!r}".format(
                    canon.race_counts(steps), truth.get("race")
                )
            )
        if run["violations"]:
            probs.append(
                "more than one call outstanding: {}".format(
                    json.dumps(run["violations"][:2])
                )
            )
        probs += ["order: " + p for p in canon.command_order(steps)]
    if run["aborted"]:
        probs.append("aborted at the wall cap")
    return (0 if probs else 1), "; ".join(probs)[:1500]


def reward(results, truth_units):
    """results[family] = passed units; truth_units[family] = fixed unit counts."""
    shares = {
        f: (results.get(f, 0) / truth_units[f]) if truth_units.get(f) else 0.0
        for f in WEIGHTS
    }
    r = sum(WEIGHTS[f] * shares[f] for f in WEIGHTS) / 100.0
    return r, shares
