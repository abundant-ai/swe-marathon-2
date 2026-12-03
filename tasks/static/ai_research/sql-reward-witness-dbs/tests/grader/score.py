"""Grade a witness program on every graded reference and write the reward.

usage: python3 score.py CASES_DIR PROGRAM_DIR LOG_DIR MANIFEST

Per reference q:
  - the program runs under the limits in runner.py; it must exit 0 and write 1-3 files db1.json .. db3.json of valid
    JSON, else v_q = 0;
  - every database must be valid for the reference under the six load orders, else v_q = 0;
  - a seeded 10% of the references are run a second time in new folders, and different bytes make v_q = 0;
  - pool member c is exposed when, on some database, its result differs from the reference's under every load order;
  - k_q = (members exposed) / (pool size) when v_q = 1, else 0; p_q = 1 when v_q = 1 and k_q = 1, else 0.
P = sum over families f of w_f * mean p_q and K = sum over f of w_f * mean k_q, with the fixed family weights w_f.
reward = 0.9 P + 0.1 K, to 4 decimals.

MANIFEST is the record the collection step wrote of the program folder at the end of the work: the size and SHA-256
of every regular file, and any entry that was not a regular file or folder. A file listed there that did not arrive
intact means the folder was not delivered; no reward is written then. An entry that was not a regular file or folder
makes the program invalid (reward 0).
"""

import concurrent.futures
import hashlib
import json
import multiprocessing
import os
import random
import re
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import rules
import runner

INSTALLED = "/var/lib/witness-prog"
DET_SHARE = 0.10
P_SHARE = 0.9
_SLOT = {}


def load_cases(cases_dir):
    with open(os.path.join(cases_dir, "cases.json"), encoding="utf-8") as h:
        cases = json.load(h)
    with open(os.path.join(cases_dir, "schemas.json"), encoding="utf-8") as h:
        schemas = json.load(h)
    orders = tuple(tuple(o) if isinstance(o, list) else o for o in cases["orders"])
    return cases, schemas, orders


def twice_sample(cases):
    qids = sorted(q["qid"] for q in cases["questions"])
    random.Random(
        hashlib.sha256(("twice|" + cases["canary"]).encode()).hexdigest()
    ).shuffle(qids)
    return set(qids[: max(1, round(len(qids) * DET_SHARE))])


def _init(slots, cores):
    i = slots.get()
    _SLOT["user"] = "witness%d" % i
    _SLOT["core"] = cores[i % len(cores)] if cores else None


def score_one(job):
    q, sch, prog, twice, orders = (
        job["q"],
        job["schema"],
        job["program"],
        job["twice"],
        job["orders"],
    )
    schema = rules.Schema(sch["ddl"])
    cur = json.dumps(sch["fixture"], indent=1) + "\n"
    r = runner.run(prog, _SLOT["user"], sch["ddl"], q["query"], cur, core=_SLOT["core"])
    out = {
        "qid": q["qid"],
        "family": q["family"],
        "cpu": r["cpu"],
        "wall": r["wall"],
        "v": 0,
        "k": 0.0,
        "p": 0,
        "reason": "",
        "n_db": len(r["objs"] or []),
        "eq_defects": [],
    }
    if not r["ok"]:
        out["reason"] = "run: " + str(r["why"])[:160]
        return out
    if twice:
        r2 = runner.run(
            prog, _SLOT["user"], sch["ddl"], q["query"], cur, core=_SLOT["core"]
        )
        out["twice"] = True
        if r2["digest"] != r["digest"]:
            out["reason"] = "the second run wrote different bytes"
            return out
    pool = [m["sql"] for m in q["pool"]]
    valid, why, apart = rules.judge(
        schema, q["query"], r["objs"], pool, orders, q["salt"]
    )
    if not valid:
        out["reason"] = "invalid " + why[:200]
        return out
    eqs = q.get("eq", [])
    if eqs:
        _, _, eq_apart = rules.judge(
            schema, q["query"], r["objs"], [e["sql"] for e in eqs], orders, q["salt"]
        )
        out["eq_defects"] = [e["name"] for e, a in zip(eqs, eq_apart) if a]
    out["v"] = 1
    out["k"] = sum(apart) / len(pool)
    out["p"] = 1 if all(apart) else 0
    return out


def aggregate(rows, weights):
    fam = {}
    for f in sorted(weights):
        rs = [r for r in rows if r["family"] == f]
        if rs:
            fam[f] = {
                "n": len(rs),
                "p": sum(r["p"] for r in rs) / len(rs),
                "k": sum(r["k"] for r in rs) / len(rs),
                "valid": sum(r["v"] for r in rs) / len(rs),
            }
    wsum = sum(weights[f] for f in fam)
    P = sum(weights[f] * fam[f]["p"] for f in fam) / wsum if wsum else 0.0
    K = sum(weights[f] * fam[f]["k"] for f in fam) / wsum if wsum else 0.0
    reasons = {}
    for r in rows:
        if r["v"] == 0:
            key = re.sub(r"db\d: ", "", r["reason"])[:90]
            reasons[key] = reasons.get(key, 0) + 1
    cpus = sorted(r["cpu"] for r in rows)
    return {
        "reward": round(P_SHARE * P + (1 - P_SHARE) * K, 4),
        "P": round(P, 4),
        "K": round(K, 4),
        "families": {
            f: {k: round(v, 4) if isinstance(v, float) else v for k, v in x.items()}
            for f, x in fam.items()
        },
        "questions": len(rows),
        "valid": sum(r["v"] for r in rows),
        "complete": sum(r["p"] for r in rows),
        "invalid_reasons": dict(sorted(reasons.items(), key=lambda x: -x[1])[:20]),
        "cpu_median": round(statistics.median(cpus), 3) if cpus else None,
        "cpu_max": round(cpus[-1], 3) if cpus else None,
        "eq_defects": sum(len(r["eq_defects"]) for r in rows),
    }


def check_manifest(manifest_path, prog):
    """Returns (status, detail): "absent", "ok", "special" (a non-regular entry was removed) or "lost"."""
    if not os.path.isfile(manifest_path):
        return "absent", ""
    with open(manifest_path, encoding="utf-8") as h:
        man = json.load(h)
    if man.get("removed"):
        return "special", "not a regular file or folder: %s" % ", ".join(
            sorted(man["removed"])[:5]
        )
    for rel, meta in sorted(man.get("files", {}).items()):
        p = os.path.join(prog, rel)
        if os.path.islink(p) or not os.path.isfile(p):
            return "lost", "%s did not arrive" % rel
        with open(p, "rb") as h:
            data = h.read()
        if (
            len(data) != meta["size"]
            or hashlib.sha256(data).hexdigest() != meta["sha256"]
        ):
            return "lost", "%s arrived changed" % rel
    return "ok", ""


def write(log_dir, reward, metrics):
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "metrics.json"), "w") as h:
        json.dump(metrics, h, indent=1, sort_keys=True)
    if reward is not None:
        with open(os.path.join(log_dir, "reward.txt"), "w") as h:
            h.write("%.4f\n" % reward)


def main(argv):
    if len(argv) != 5:
        sys.exit(__doc__)
    cases_dir, prog, log_dir, manifest = argv[1:5]
    t0 = time.time()
    cases, schemas, orders = load_cases(cases_dir)
    status, detail = check_manifest(manifest, prog)
    if status == "lost":
        write(log_dir, None, {"delivery": status, "detail": detail})
        print("the program folder was not delivered intact: " + detail, file=sys.stderr)
        return 2
    base = {"delivery": status, "questions": len(cases["questions"])}
    if status == "special":
        write(log_dir, 0.0, dict(base, reward=0.0, static_check=detail))
        return 0
    ok, why = runner.static_check(prog, canary=cases["canary"])
    if not ok:
        write(log_dir, 0.0, dict(base, reward=0.0, static_check=why))
        return 0
    runner.install_program(prog, INSTALLED)
    twice = twice_sample(cases)
    cores = sorted(os.sched_getaffinity(0))
    workers = max(1, min(6, len(cores)))
    ctx = multiprocessing.get_context("spawn")
    slots = ctx.Queue()
    for i in range(workers):
        slots.put(i)
    jobs = [
        {
            "q": q,
            "schema": schemas[q["sid"]],
            "program": INSTALLED,
            "twice": q["qid"] in twice,
            "orders": orders,
        }
        for q in cases["questions"]
    ]
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers, mp_context=ctx, initializer=_init, initargs=(slots, cores)
    ) as ex:
        rows = list(ex.map(score_one, jobs, chunksize=1))
    agg = aggregate(rows, cases["weights"])
    metrics = dict(
        base,
        static_check="ok",
        seconds=round(time.time() - t0, 1),
        **agg,
        rows=sorted(rows, key=lambda r: r["qid"]),
    )
    write(log_dir, agg["reward"], metrics)
    print(json.dumps({k: v for k, v in metrics.items() if k != "rows"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
