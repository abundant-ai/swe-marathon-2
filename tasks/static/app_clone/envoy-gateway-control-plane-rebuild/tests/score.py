"""Scoring a run against the reference record.

Units of a world:
* every reference status entry whose conditions are all in the published tables (a resource's own
  conditions, a listener, a route parent, a policy ancestor);
* every resource of a status-bearing kind the reference leaves without status ("silent"): it matches
  when no entry of that resource is published;
* every request outcome.
An entry published for a resource that has reference entries, but with no counterpart among them,
cancels one matched entry of that resource.

World score: 0 unless the revision was reported on /v1/sync in time and at least one liveness request
matched. Otherwise 0.9 x focus + 0.1 x rest.
* Focus: each near-miss variation of the world counts as one unit. A variation earns 0.5 when every
  status unit of the resources it touches matches and 0.5 when every request aimed at it matches (or
  1 when it has only one of the two kinds); focus is the mean over the variations.
* Rest: 0.5 x (status units matched / status units) + 0.5 x (requests matched / requests), or the
  share of whichever kind it has, over the units outside every variation, leaving out the
  liveness requests and the entries of Backends, GatewayClasses and Gateways that no variation
  touches.
In the B family every unit is a focus unit and is counted on its own. A scale world also needs the
revision reported within its limit and the control plane's memory at or under 2 GiB.

A sequence step passes when the revision was reported within the step window, no steady-load request
failed and no proxy rejected an update during it, every check matched within the window, and the
statuses of the resources the step touched match.
"""

import re
import sys

sys.path.insert(0, "/opt/lab")

from portlab import catalogue, outcome, statuses

FOCUS_WEIGHT = 0.9
MEMORY_LIMIT = 2 << 30
REST_LEFT_OUT_KINDS = ("Backend", "GatewayClass", "Gateway")


def _kind(resource):
    return resource.split("/", 1)[0]


def status_units(gold_entries, silent, got_entries, resources=None):
    """Return a list of (resource, matched) units. `resources` restricts units to those resources."""
    got = got_entries or {}
    per_res = {}
    for key, ent in gold_entries.items():
        if not catalogue.entry_in_tables(ent):
            continue
        res = statuses.resource_of(key)
        if resources is not None and res not in resources:
            continue
        per_res.setdefault(res, []).append(catalogue.entries_match(ent, got.get(key)))
    extras = {}
    for key in got:
        res = statuses.resource_of(key)
        if res in per_res and key not in gold_entries:
            extras[res] = extras.get(res, 0) + 1
    units = []
    for res, flags in per_res.items():
        cancel = extras.get(res, 0)
        for f in flags:
            if f and cancel:
                cancel -= 1
                f = False
            units.append((res, f))
    published = {statuses.resource_of(k) for k in got}
    for res in silent:
        if resources is not None and res not in resources:
            continue
        units.append((res, res not in published))
    return units


def _check_id(rid):
    """A check resent within a step window carries a `.tryN` suffix; it pairs with its own id."""
    return re.sub(r"\.try\d+$", "", rid or "")


def request_units(gold_outcomes, got_outcomes):
    by_id = {_check_id(o.get("id")): o for o in got_outcomes or []}
    units = []
    for g in gold_outcomes:
        o = by_id.get(g.get("id"))
        units.append((g.get("id"), o is not None and outcome.differences(g, o) == []))
    return units


def _share(units):
    return None if not units else sum(1 for _, f in units if f) / len(units)


def _part(st, rq):
    a, b = _share(st), _share(rq)
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return 0.5 * a + 0.5 * b


def _request_base(rid):
    base = rid
    for _ in range(3):
        head, dot, tail = base.rpartition(".")
        if dot and (tail.isdigit() or tail.startswith("try")):
            base = head
        else:
            break
    return base


def _group_score(group, st_all, rq_all):
    """One variation: all of its status units, and all of its requests, as two gates."""
    res = set(group.get("resources", []))
    req = set(group.get("requests", []))
    gates = []
    st = [f for r, f in st_all if r in res]
    if st:
        gates.append(1.0 if all(st) else 0.0)
    rq = [f for rid, f in rq_all if _request_base(rid) in req]
    if rq:
        gates.append(1.0 if all(rq) else 0.0)
    return sum(gates) / len(gates) if gates else None


def world_score(gold, res):
    """gold: one reference world record. res: the play result. Returns (score, detail)."""
    detail = {
        "synced": bool(res.get("synced")),
        "live": False,
        "focus": None,
        "rest": None,
    }
    if not res.get("synced"):
        return 0.0, detail
    if gold.get("kind") == "scale":
        detail["sync_s"] = res.get("sync_s")
        detail["peak_rss"] = res.get("peak_rss")
        if res.get("over_memory") or (res.get("peak_rss") or 0) > MEMORY_LIMIT:
            return 0.0, detail
        if res.get("sync_s") is None or res["sync_s"] > float(
            gold.get("sync_limit_s", 120)
        ):
            return 0.0, detail
    got_entries = res.get("statuses") or {}
    st_all = status_units(gold["statuses"], gold["silent"], got_entries)
    rq_all = request_units(gold["outcomes"], res.get("outcomes"))
    live = set(gold.get("liveness", []))
    detail["live"] = any(f for rid, f in rq_all if _request_base(rid) in live)
    if not detail["live"]:
        return 0.0, detail
    if gold.get("all_focus"):
        s = _part(st_all, rq_all) or 0.0
        detail["focus"] = s
        detail["units"] = [len(st_all), len(rq_all)]
        return s, detail
    focus_res = set(gold.get("focus_resources", []))
    focus_req = set(gold.get("focus_requests", []))
    groups = gold.get("focus_groups")
    if groups:
        scores = [
            s
            for s in (_group_score(g, st_all, rq_all) for g in groups)
            if s is not None
        ]
        f = sum(scores) / len(scores) if scores else None
        n_focus = [len(scores)]
    else:
        st_f = [u for u in st_all if u[0] in focus_res]
        rq_f = [u for u in rq_all if _request_base(u[0]) in focus_req]
        f = _part(st_f, rq_f)
        n_focus = [len(st_f), len(rq_f)]
    st_r = [
        u
        for u in st_all
        if u[0] not in focus_res and _kind(u[0]) not in REST_LEFT_OUT_KINDS
    ]
    rq_r = [
        u
        for u in rq_all
        if _request_base(u[0]) not in focus_req and _request_base(u[0]) not in live
    ]
    r = _part(st_r, rq_r)
    detail["focus"], detail["rest"] = f, r
    detail["units"] = n_focus + [len(st_r), len(rq_r)]
    if f is None:
        return (r or 0.0), detail
    if r is None:
        return f, detail
    return FOCUS_WEIGHT * f + (1 - FOCUS_WEIGHT) * r, detail


def step_passes(gold_step, got_step):
    if got_step is None or not got_step.get("synced"):
        return False
    if got_step.get("load_failures", 1) or got_step.get("rejected", 1):
        return False
    if not all(
        u[1] for u in request_units(gold_step["checks"], got_step.get("checks"))
    ):
        return False
    touched = set(gold_step.get("touched", []))
    units = status_units(
        gold_step["statuses"],
        gold_step.get("silent", []),
        got_step.get("statuses") or {},
        resources=touched,
    )
    return all(f for _, f in units)


def sequence_steps(gold, res):
    """Returns (passed, graded) over the steps the reference passed in every replay."""
    passed = graded = 0
    got_steps = res.get("steps") or []
    for i, gs in enumerate(gold.get("steps", [])):
        if not gs.get("graded"):
            continue
        graded += 1
        if res.get("synced") and i < len(got_steps) and step_passes(gs, got_steps[i]):
            passed += 1
    return passed, graded


def reward(gold_doc, results):
    """gold_doc: the reference record. results: {world id: play result}. Returns (reward, report)."""
    fams = gold_doc["families"]
    report = {"families": {}, "worlds": {}}
    total = 0.0
    for fam, spec in sorted(fams.items()):
        worlds = [w for w in gold_doc["worlds"] if w["family"] == fam]
        if spec.get("kind") == "steps":
            passed = graded = 0
            for w in worlds:
                p, g = sequence_steps(w, results.get(w["id"], {}))
                passed += p
                graded += g
                report["worlds"][w["id"]] = {"steps_passed": p, "steps_graded": g}
            fam_score = passed / graded if graded else 0.0
        else:
            scores = []
            for w in worlds:
                s, d = world_score(w, results.get(w["id"], {}))
                scores.append(s)
                report["worlds"][w["id"]] = dict(d, score=round(s, 6))
            fam_score = sum(scores) / int(spec["n"]) if int(spec["n"]) else 0.0
        report["families"][fam] = {
            "weight": spec["weight"],
            "score": round(fam_score, 6),
        }
        total += float(spec["weight"]) * fam_score
    return total / 100.0, report
