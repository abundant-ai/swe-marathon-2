"""Record the expected results with Flow 0.343.0's release build, while the checking image is built.

usage: python3 -I record.py REFERENCE POOL EXAMPLE_CODES OUT [JOBS]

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


def main():
    reference, pool_path, codes_path, out = sys.argv[1:5]
    jobs = jobs_for(int(sys.argv[5]) if len(sys.argv) > 5 else 3)
    os.makedirs(out, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="record-")
    build = os.path.join(
        os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
    )
    lib = capture_lib(build, os.path.join(out, "lib"), scratch)
    with open(codes_path, encoding="utf-8") as h:
        example_codes = json.load(h)
    shown = set(example_codes["codes"])

    pool = []
    with open(pool_path, encoding="utf-8") as h:
        for line in h:
            if line.strip():
                pool.append(json.loads(line))
    tasks = [
        (p["id"], twin, variant)
        for p in pool
        for twin in ("clean", "broken")
        for variant in (1, 2)
    ]
    by_id = {p["id"]: p for p in pool}
    t0 = time.monotonic()

    def one(task):
        pid, twin, variant = task
        return run_reference(reference, by_id[pid][twin], variant, scratch)

    results = run_all(one, tasks, jobs, DEADLINE, "pool")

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
        "runs": len(tasks),
        "jobs": jobs,
        "seconds": round(time.monotonic() - t0),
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
