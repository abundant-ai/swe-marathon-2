"""Record the expected results of every private case by running the reference service.

Every case is run twice on fresh databases; a case whose two runs differ anywhere is run a third
time, and every distinct answer the reference gave is kept as an accepted one. A case the
reference could not complete is left out (a session whose config the reference refuses included), and so is a validate case that one of two fixed
placeholder answers (no diagnostics and no tables; one fatal diagnostic over the first ten
characters) would already get credit for. The build stops when a family keeps under half of its cases.

usage: record.py CASES OUT_GOLD OUT_META
"""

import json
import os
import queue
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import canon, families, gold, lanes

LAUNCH = ["/opt/psref/fieldline-ref"]
ENV = {"FIELDLINE_REF_ROOT": "/opt/psref/rootfs"}
WORK = "/var/lib/flrecord"
MIN_KEEP = 0.5


def run_task(lane, cases, task):
    family, key, _rep = task
    if family == "p1":
        schema_sql, docs = cases["_groups"][key]
        return families.validate_group(
            lane, schema_sql, [(d["id"], d["doc"]) for d in docs], cases["deploy"][key]
        )
    case = cases["_by_id"][key]
    if family == "p2":
        return families.session(lane, case, mode="every")
    return families.session(lane, case, mode="plain", capture=family in ("p1c", "p4"))


def run_all(lane_objs, cases, tasks):
    q = queue.Queue()
    for t in tasks:
        q.put(t)
    results = {}
    lock = threading.Lock()

    def worker(lane):
        while True:
            try:
                t = q.get_nowait()
            except queue.Empty:
                return
            t0 = time.monotonic()
            try:
                res = run_task(lane, cases, t)
            except Exception as e:  # noqa: BLE001 - recorded as a failed run of this case
                res = {"error": f"{type(e).__name__}: {e}"}
            with lock:
                results[t] = res
                done = len(results)
            print(
                f"recorded {t[0]} {t[1]} run {t[2]} in {time.monotonic() - t0:.1f}s ({done}/{len(tasks)})",
                flush=True,
            )

    threads = [threading.Thread(target=worker, args=(lane,)) for lane in lane_objs]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return results


def session_failed(rec):
    return (
        not isinstance(rec, dict) or rec.get("error") is not None or "conns" not in rec
    )


def units_for(family, case, rec, prof0):
    if family == "p2":
        return None
    prof = canon.profile(rec)
    if prof0 is None:
        lab = canon.labels(prof, prof)[0]
    else:
        lab = canon.labels(prof0, prof)[1]
    return gold.session_units(family, case, rec, lab)


def main(cases_path, gold_path, meta_path):
    t_start = time.monotonic()
    with open(cases_path, encoding="utf-8") as f:
        cases = json.load(f)
    groups = {}
    for d in cases["p1"]:
        groups.setdefault(d["schema"], []).append(d)
    cases["_groups"] = {
        sid: (cases["schemas"][sid], docs) for sid, docs in groups.items()
    }
    cases["_by_id"] = {}
    for fam in ("p1c", "p2", "p3", "p4"):
        for c in cases[fam]:
            cases["_by_id"][c["id"]] = c

    n = max(1, min(int(os.environ.get("FL_RECORD_LANES", "4")), os.cpu_count() or 1))
    lane_objs = [
        lanes.Lane(i, WORK, LAUNCH, user=f"psref{i}", extra_env=ENV) for i in range(n)
    ]
    for lane in lane_objs:
        lane.setup()
    try:
        tasks = []
        for rep in (0, 1):
            tasks += [("p1", sid, rep) for sid in sorted(groups)]
            for fam in ("p1c", "p2", "p3", "p4"):
                tasks += [(fam, c["id"], rep) for c in cases[fam]]
        results = run_all(lane_objs, cases, tasks)

        # Which cases disagree between the two runs?
        again = []
        for sid in sorted(groups):
            a, b = results[("p1", sid, 0)], results[("p1", sid, 1)]
            if gold.text(a) != gold.text(b):
                again.append(("p1", sid, 2))
        for fam in ("p1c", "p3", "p4"):
            for c in cases[fam]:
                a, b = results[(fam, c["id"], 0)], results[(fam, c["id"], 1)]
                if session_failed(a) or session_failed(b):
                    again.append((fam, c["id"], 2))
                    continue
                prof0 = canon.profile(a)
                if gold.text(units_for(fam, c, a, None)) != gold.text(
                    units_for(fam, c, b, prof0)
                ):
                    again.append((fam, c["id"], 2))
        for c in cases["p2"]:
            a, b = results[("p2", c["id"], 0)], results[("p2", c["id"], 1)]
            if (
                session_failed(a)
                or session_failed(b)
                or gold.text(families.p2_truth(a)) != gold.text(families.p2_truth(b))
            ):
                again.append(("p2", c["id"], 2))
        if again:
            results.update(run_all(lane_objs, cases, again))
    finally:
        for lane in lane_objs:
            lane.teardown()

    out = {"p1": {}, "p1c": {}, "p2": {}, "p3": {}, "p4": {}}
    meta = {"dropped": {}, "unstable_units": {}, "lanes": n}

    def reps(fam, key):
        return [results[(fam, key, r)] for r in (0, 1, 2) if (fam, key, r) in results]

    # P1: validate responses.
    for sid, docs in sorted(groups.items()):
        runs = reps("p1", sid)
        for d in docs:
            answers = [r.get(d["id"]) for r in runs]
            if any(not isinstance(x, dict) or "error" in x for x in answers):
                meta["dropped"].setdefault("p1", []).append(d["id"])
                continue
            variants = []
            for x in answers:
                if gold.text(x) not in [gold.text(v) for v in variants]:
                    variants.append(x)
            if len(variants) > 1:
                meta["unstable_units"].setdefault("p1", []).append(d["id"])
            first = variants[0]
            fatal = [e for e in first["errors"] if e[0] == "fatal"]
            if not first["errors"] and not first["tables"]:
                meta["dropped"].setdefault("p1-placeholder", []).append(d["id"])
                continue
            parse = gold.parse_class(d.get("klass"), first)
            if any(e[1] == 0 and (parse or e[2] == 10) for e in fatal):
                meta["dropped"].setdefault("p1-placeholder", []).append(d["id"])
                continue
            out["p1"][d["id"]] = {"variants": variants, "parse": parse}

    # P1c, P3, P4: unit texts, the first run's labels, and accepted alternatives.
    for fam in ("p1c", "p3", "p4"):
        for c in cases[fam]:
            runs = [r for r in reps(fam, c["id"]) if not session_failed(r)]
            if len(runs) < 2:
                meta["dropped"].setdefault(fam, []).append(c["id"])
                continue
            prof0 = canon.profile(runs[0])
            base = units_for(fam, c, runs[0], None)
            if not base:
                meta["dropped"].setdefault(fam, []).append(c["id"])
                continue
            units = {u: [t] for u, t in base.items()}
            for r in runs[1:]:
                other = units_for(fam, c, r, prof0)
                for u, kept in units.items():
                    t = other.get(u)
                    if t is not None and t not in kept and not gold.has_unmatched(t):
                        kept.append(t)
            for u, v in units.items():
                if len(v) > 1:
                    meta["unstable_units"].setdefault(fam, []).append(
                        "{}/{}".format(c["id"], u)
                    )
            entry = {"units": units}
            if fam in ("p1c", "p3"):
                entry["profile"] = gold.dump_profile(prof0)
            out[fam][c["id"]] = entry

    # P2: the state each client holds after every change, from runs with a barrier after each one.
    for c in cases["p2"]:
        runs = [r for r in reps("p2", c["id"]) if not session_failed(r)]
        if len(runs) < 2:
            meta["dropped"].setdefault("p2", []).append(c["id"])
            continue
        truth = {}
        for r in runs:
            for conn, by_pos in families.p2_truth(r).items():
                d = truth.setdefault(conn, {})
                for pos, keys in by_pos.items():
                    lst = d.setdefault(str(pos), [])
                    for k in keys:
                        if k not in lst:
                            lst.append(k)
        out["p2"][c["id"]] = {"truth": truth}

    counts = {fam: len(c) for fam, c in out.items()}
    meta["counts"] = counts
    meta["seconds"] = round(time.monotonic() - t_start, 1)
    with open(gold_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    print(
        json.dumps(
            {
                "counts": counts,
                "dropped": {k: len(v) for k, v in meta["dropped"].items()},
                "unstable": {k: len(v) for k, v in meta["unstable_units"].items()},
                "seconds": meta["seconds"],
            }
        ),
        flush=True,
    )
    for fam in ("p1", "p1c", "p2", "p3", "p4"):
        total = len(cases[fam])
        if counts[fam] == 0 or counts[fam] < MIN_KEEP * total:
            print(
                f"too few {fam} cases kept: {counts[fam]} of {total}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
