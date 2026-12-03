"""Record the expected results with Flow 0.343.0's release build, while the checking image is built.

usage: python3 -I record.py REFERENCE POOL EXAMPLE_CODES OUT [JOBS]
       python3 -I record.py --shard I/N REFERENCE POOL OUT [JOBS]
       python3 -I record.py --choose REFERENCE POOL EXAMPLE_CODES OUT RUNS_DIR

The first form records the whole pool and chooses. The image build splits the same work: N
build stages that run side by side each record one share of the pool's pairs (--shard writes
OUT/runs-I-of-N.json), and --choose reads every share from RUNS_DIR, refuses a missing share or
a run that is missing or recorded twice, and chooses exactly as the first form does.

REFERENCE is the launcher (`flow`) with the release build beside it in `flow-0.343.0/`, the same
launcher the reference implementation installs. POOL is the private pool of candidate pairs
(pool.jsonl). EXAMPLE_CODES is the examples-codes.json that record_examples.py --codes wrote: the
error codes the working machine's examples show.

Every project of the pool is checked twice, the second time from a differently named folder,
with its memory measured as flowcheck.usage measures it while checking. A project whose two
results differ, that takes over 5 seconds or that uses over 1.5 GB is not used. A pair is
eligible when its clean project passes with no error and exit status 0 and its counterpart has
exactly one error and exit status 2; for the larger kind, the counterpart has exactly the errors
of its parts. A pair whose counterpart shows an error code no example shows (or a syntax error,
if no example shows one) is not used either. The checked pairs are then chosen by
flowcheck.rules.choose and choose_multi, which depend only on the pool and these results.

The build stops when most of the first runs give no full-check JSON, when the recording passes
its deadline, when an area has fewer than 20 pairs, or when a feature the brief names has none.

Writes OUT/gold.json (the chosen pairs, their projects and expected signatures), OUT/lib/ (the
library files the build unpacks, which it carries inside itself) and OUT/report.json.
"""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck import project, rules, usage
from flowcheck.signature import signature
from record_examples import capture_lib, jobs_for, run_all

MAX_SECONDS = 5.0
MAX_MEMORY = 1536 << 20
RUN_LIMIT = 30.0
DEADLINE = 4200.0
POLL_SECONDS = 0.05
FLOOR = 20


def run_reference(reference, files, variant, scratch):
    """One run, with its wall time and the peak memory of its processes."""
    top = tempfile.mkdtemp(prefix=f"r{variant}-", dir=scratch)
    try:
        if variant == 1:
            root = os.path.join(top, "root")
        else:
            tag = hashlib.sha256(top.encode()).hexdigest()[:6]
            root = os.path.join(top, "w" + tag, "project-" + tag)
        project.write(root, files)
        env = {"PATH": "/usr/bin:/bin", "HOME": top, "TMPDIR": top, "LANG": "C.UTF-8"}
        if variant != 1:
            env.update({"LANG": "C", "TERM": "xterm-256color", "FLOW_MAX_WORKERS": "4"})
        out_path = os.path.join(top, "stdout")
        peak, method = 0, None
        t0 = time.monotonic()
        with open(out_path, "wb") as out:
            proc = subprocess.Popen(
                [reference, "full-check", "--json", root],
                cwd=top,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            code = None
            while True:
                code = proc.poll()
                if code is not None:
                    break
                if time.monotonic() - t0 > RUN_LIMIT:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait()
                    code = None
                    break
                used, method = usage.memory(usage.processes(session=proc.pid))
                peak = max(peak, used)
                time.sleep(POLL_SECONDS)
        seconds = round(time.monotonic() - t0, 3)
        with open(out_path, "rb") as h:
            stdout = h.read().decode("utf-8", "replace")
        return {
            "stdout": stdout,
            "exit": code,
            "seconds": seconds,
            "peak": peak,
            "method": method,
        }
    finally:
        shutil.rmtree(top, ignore_errors=True)


def load_pool(pool_path):
    pool = []
    with open(pool_path, encoding="utf-8") as h:
        for line in h:
            if line.strip():
                pool.append(json.loads(line))
    return pool


def pool_tasks(pool, shard=None):
    """Every project of the pool, twice. With shard (i, n), only the pairs at positions i, i + n,
    i + 2n, ... of the pool."""
    return [
        (p["id"], twin, variant)
        for k, p in enumerate(pool)
        if shard is None or k % shard[1] == shard[0]
        for twin in ("clean", "broken")
        for variant in (1, 2)
    ]


def record_runs(reference, pool, tasks, jobs, scratch):
    by_id = {p["id"]: p for p in pool}

    def one(task):
        pid, twin, variant = task
        return run_reference(reference, by_id[pid][twin], variant, scratch)

    return run_all(one, tasks, jobs, DEADLINE, "pool")


def parse_shard(text):
    try:
        i, n = (int(x) for x in text.split("/"))
    except ValueError:
        sys.exit(f"--shard takes I/N, not {text!r}")
    if not 0 <= i < n:
        sys.exit(f"--shard {text}: I must be from 0 to N - 1")
    return i, n


def load_shards(runs_dir, pool):
    """The runs the shards recorded. Refuses a missing shard, a run recorded twice and any run
    that is not one of the pool's."""
    results, shards, count = {}, [], None
    for name in sorted(os.listdir(runs_dir)):
        if not (name.startswith("runs-") and name.endswith(".json")):
            continue
        with open(os.path.join(runs_dir, name), encoding="utf-8") as h:
            doc = json.load(h)
        i, n = doc["shard"]
        if count is None:
            count = n
        if n != count or doc["pool_pairs"] != len(pool):
            sys.exit(f"{name} was recorded for another split or another pool")
        shards.append(
            {
                "shard": i,
                "jobs": doc["jobs"],
                "seconds": doc["seconds"],
                "runs": len(doc["runs"]),
            }
        )
        for pid, twin, variant, got in doc["runs"]:
            key = (pid, twin, variant)
            if key in results:
                sys.exit(f"{name}: run {key!r} was recorded twice")
            results[key] = got
    if count is None or sorted(s["shard"] for s in shards) != list(range(count)):
        sys.exit(f"the shards in {runs_dir} are not all there: {shards!r}")
    if set(results) != set(pool_tasks(pool)):
        sys.exit("the shards' runs are not exactly the pool's runs")
    return results, shards


def main():
    args = sys.argv[1:]
    if args[:1] == ["--shard"]:
        shard = parse_shard(args[1])
        reference, pool_path, out = args[2:5]
        jobs = jobs_for(int(args[5]) if len(args) > 5 else 3)
        os.makedirs(out, exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="record-")
        pool = load_pool(pool_path)
        tasks = pool_tasks(pool, shard)
        t0 = time.monotonic()
        results = record_runs(reference, pool, tasks, jobs, scratch)
        doc = {
            "shard": list(shard),
            "jobs": jobs,
            "seconds": round(time.monotonic() - t0),
            "pool_pairs": len(pool),
            "runs": [[*task, results[task]] for task in tasks],
        }
        name = f"runs-{shard[0]}-of-{shard[1]}.json"
        with open(os.path.join(out, name), "w", encoding="utf-8") as h:
            json.dump(doc, h, sort_keys=True)
        print(
            f"pool shard {shard[0]} of {shard[1]}: {len(tasks)} runs in {doc['seconds']} s "
            f"with {jobs} at a time",
            flush=True,
        )
        shutil.rmtree(scratch, ignore_errors=True)
        return
    if args[:1] == ["--choose"]:
        reference, pool_path, codes_path, out, runs_dir = args[1:6]
        os.makedirs(out, exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="record-")
        pool = load_pool(pool_path)
        results, shards = load_shards(runs_dir, pool)
        timing = {
            "jobs": sum(s["jobs"] for s in shards),
            "seconds": max(s["seconds"] for s in shards),
            "shards": shards,
        }
        choose_and_write(reference, pool, results, codes_path, out, scratch, timing)
        return
    reference, pool_path, codes_path, out = args[0:4]
    jobs = jobs_for(int(args[4]) if len(args) > 4 else 3)
    os.makedirs(out, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="record-")
    pool = load_pool(pool_path)
    t0 = time.monotonic()
    results = record_runs(reference, pool, pool_tasks(pool), jobs, scratch)
    timing = {"jobs": jobs, "seconds": round(time.monotonic() - t0)}
    choose_and_write(reference, pool, results, codes_path, out, scratch, timing)


def choose_and_write(reference, pool, results, codes_path, out, scratch, timing):
    """Check the recorded runs, choose the checked pairs and write gold.json, lib/ and
    report.json."""
    build = os.path.join(
        os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
    )
    lib = capture_lib(build, os.path.join(out, "lib"), scratch)
    with open(codes_path, encoding="utf-8") as h:
        example_codes = json.load(h)
    shown = set(example_codes["codes"])
    by_id = {p["id"]: p for p in pool}

    drops = {}
    singles, multis = [], []
    sigs = {}
    agree = disagree = 0
    unshown = {}
    peak = max(r["peak"] for r in results.values())
    slowest = max(r["seconds"] for r in results.values())
    methods = sorted({r["method"] for r in results.values() if r["method"]})
    for p in pool:
        rec = {}
        bad = None
        parts = p.get("parts")
        for twin in ("clean", "broken"):
            a, b = results[(p["id"], twin, 1)], results[(p["id"], twin, 2)]
            sa = signature(a["stdout"], a["exit"]) if a["exit"] is not None else None
            sb = signature(b["stdout"], b["exit"]) if b["exit"] is not None else None
            if sa is None or sb is None:
                bad = "no full-check JSON"
            elif sa != sb:
                bad = "two runs differ"
            elif max(a["seconds"], b["seconds"]) > MAX_SECONDS:
                bad = f"slower than {MAX_SECONDS:g} s"
            elif max(a["peak"], b["peak"]) > MAX_MEMORY:
                bad = "over 1.5 GB of memory"
            if bad:
                break
            rec[twin] = sa
        if not bad and not rules.eligible(rec["clean"], rec["broken"], parts):
            bad = (
                "not a clean project and a counterpart with exactly its parts' errors"
                if parts
                else "not a clean project and a one-error counterpart"
            )
        fam = None
        if not bad:
            missing = rules.broken_codes(rec["broken"]) - shown
            if missing:
                bad = "an error code no example shows"
                for c in missing:
                    unshown[c] = unshown.get(c, 0) + 1
        if not bad:
            if parts:
                fam = p["area"]
                code = "multi:" + ",".join(sorted(parts))
            else:
                code = rules.broken_code(rec["broken"])
                fam = rules.pair_family(p["source"], p["topic"], code)
                if fam is None:
                    bad = "no area"
                elif code == p.get("intended_code"):
                    agree += 1
                else:
                    disagree += 1
        if bad:
            drops[bad] = drops.get(bad, 0) + 1
            continue
        sigs[p["id"]] = rec
        cand = {
            "id": p["id"],
            "family": fam,
            "code": code,
            "source": p["source"],
            "template": p["template"],
            "base": p["base"],
            "prio": p["prio"],
            "features": rules.features(p["clean"]) | rules.features(p["broken"]),
            "sigkey": rules.sigkey(rec["broken"]),
        }
        (multis if parts else singles).append(cand)

    chosen = rules.choose(singles, rules.FINAL_LIMITS)
    larger = rules.choose_multi(multis, rules.FINAL_LIMITS["multi"])
    per_family = {f: len(chosen[f]) + len(larger[f]) for f in rules.FAMILIES}
    feats = {}
    for f in rules.FAMILIES:
        for c in chosen[f]:
            for x in c["features"]:
                feats[x] = feats.get(x, 0) + 1
    report = {
        "runs": len(results),
        **timing,
        "library": lib,
        "examples": {
            "sha256": example_codes.get("examples_sha256"),
            "count": example_codes.get("examples"),
            "codes_shown": len(shown),
        },
        "pool_pairs": len(pool),
        "eligible_pairs": len(singles) + len(multis),
        "dropped": drops,
        "codes_not_shown_by_examples": dict(sorted(unshown.items())),
        "pairs_with_intended_code": agree,
        "pairs_with_another_code": disagree,
        "pairs_per_area": per_family,
        "larger_pairs_per_area": {f: len(larger[f]) for f in rules.FAMILIES},
        "features": dict(sorted(feats.items())),
        "reference_peak_memory_bytes": peak,
        "reference_slowest_seconds": slowest,
        "memory_method": methods,
    }
    print(json.dumps(report, indent=1, sort_keys=True), flush=True)
    short = [f for f in rules.FAMILIES if per_family[f] < FLOOR]
    missing = [x for x in rules.STATED_FEATURES if not feats.get(x)]
    if short or missing:
        sys.exit(
            f"cannot fill the checked set: areas under {FLOOR} pairs {short!r}; "
            f"features with no pair {missing!r}"
        )
    gold = {"points": rules.POINTS, "pairs_per_area": per_family, "pairs": []}
    for f in rules.FAMILIES:
        for c in sorted(chosen[f] + larger[f], key=lambda c: c["id"]):
            p = by_id[c["id"]]
            gold["pairs"].append(
                {
                    "id": c["id"],
                    "area": f,
                    "code": c["code"],
                    "base": c["base"],
                    "clean": {"files": p["clean"], "sig": sigs[c["id"]]["clean"]},
                    "broken": {"files": p["broken"], "sig": sigs[c["id"]]["broken"]},
                }
            )
    with open(os.path.join(out, "gold.json"), "w", encoding="utf-8") as h:
        json.dump(gold, h, sort_keys=True)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as h:
        json.dump(report, h, indent=1, sort_keys=True)
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
