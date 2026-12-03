"""Record the expected results with Flow 0.343.0's release build, while the checking image is built.

usage: python3 -I record.py REFERENCE POOL OUT [JOBS]

REFERENCE is the launcher (`flow`) with the release build beside it in `flow-0.343.0/`, the same
launcher the reference implementation installs. POOL is the private pool of candidate pairs
(pool.jsonl). Every project of the pool is checked twice, the second time from a differently
named folder; a project whose two results differ, or that takes over 5 seconds, is not used.
A pair is eligible when its clean project passes with no error and exit status 0 and its
counterpart has exactly one error and exit status 2. The checked pairs are then chosen by
flowcheck.rules.choose, which depends only on the pool and these results.

Writes OUT/gold.json (the chosen pairs, their projects and expected signatures), OUT/lib/ (the
library files the build unpacks, which it carries inside itself) and OUT/report.json.
"""

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck import project, rules
from flowcheck.signature import signature

MAX_SECONDS = 5.0
RUN_LIMIT = 60.0
FLOOR = 20


def run_reference(reference, files, variant, scratch):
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
        t0 = time.monotonic()
        try:
            p = subprocess.run(
                [reference, "full-check", "--json", root],
                check=False,
                cwd=top,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=RUN_LIMIT,
            )
            out, code = p.stdout.decode("utf-8", "replace"), p.returncode
        except subprocess.TimeoutExpired:
            out, code = "", None
        return {"stdout": out, "exit": code, "seconds": round(time.monotonic() - t0, 3)}
    finally:
        shutil.rmtree(top, ignore_errors=True)


def capture_lib(build, out_lib, scratch):
    """The library files the release build unpacks into its temporary folder on every run."""
    top = tempfile.mkdtemp(prefix="lib-", dir=scratch)
    root = os.path.join(top, "root")
    project.write(
        root, {".flowconfig": "[options]\n", "a.js": "// @flow\nconst x: number = 1;\n"}
    )
    tdir = os.path.join(top, "t")
    os.mkdir(tdir)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": top,
        "TMPDIR": top,
        "FLOW_TEMP_DIR": tdir,
        "LANG": "C.UTF-8",
    }
    p = subprocess.run(
        [build, "full-check", "--json", "--strip-root", "--max-workers", "1", root],
        check=False,
        cwd=top,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=RUN_LIMIT,
    )
    if p.returncode != 0:
        sys.exit(
            "the release build failed on a one-line project (exit {}): {}".format(
                p.returncode, p.stderr.decode("utf-8", "replace")[:2000]
            )
        )
    found = [d for d in os.listdir(tdir) if d.startswith("flowlib_")]
    if len(found) != 1:
        sys.exit(f"expected one unpacked library folder, found {found!r}")
    shutil.copytree(os.path.join(tdir, found[0]), out_lib)
    n = sum(len(fs) for _, _, fs in os.walk(out_lib))
    if n < 50:
        sys.exit(f"the unpacked library folder holds only {n} files")
    shutil.rmtree(top, ignore_errors=True)
    return n


def main():
    reference, pool_path, out = sys.argv[1:4]
    jobs = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    os.makedirs(out, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="record-")
    build = os.path.join(
        os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
    )
    lib_files = capture_lib(build, os.path.join(out, "lib"), scratch)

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
    results = {}
    t0 = time.monotonic()

    def one(task):
        pid, twin, variant = task
        return task, run_reference(reference, by_id[pid][twin], variant, scratch)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        for n, (task, got) in enumerate(ex.map(one, tasks), 1):
            results[task] = got
            if n % 200 == 0:
                print(
                    f"recorded {n} of {len(tasks)} runs ({time.monotonic() - t0:.0f} s)",
                    flush=True,
                )

    drops = {}
    cands = []
    sigs = {}
    agree = disagree = 0
    for p in pool:
        rec = {}
        bad = None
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
            if bad:
                break
            rec[twin] = sa
        if not bad and not rules.eligible(rec["clean"], rec["broken"]):
            bad = "not a clean project and a one-error counterpart"
        fam = None
        if not bad:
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
        cands.append(
            {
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
        )

    chosen = rules.choose(cands, rules.FINAL_LIMITS)
    per_family = {f: len(chosen[f]) for f in rules.FAMILIES}
    feats = {}
    for f in rules.FAMILIES:
        for c in chosen[f]:
            for x in c["features"]:
                feats[x] = feats.get(x, 0) + 1
    report = {
        "runs": len(tasks),
        "seconds": round(time.monotonic() - t0),
        "library_files": lib_files,
        "pool_pairs": len(pool),
        "eligible_pairs": len(cands),
        "dropped": drops,
        "pairs_with_intended_code": agree,
        "pairs_with_another_code": disagree,
        "pairs_per_area": per_family,
        "features": dict(sorted(feats.items())),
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
        for c in sorted(chosen[f], key=lambda c: c["id"]):
            p = by_id[c["id"]]
            gold["pairs"].append(
                {
                    "id": c["id"],
                    "area": f,
                    "code": c["code"],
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
