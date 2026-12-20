"""Records the cases with the installed PROJ programs and keeps the checks that are fair tests.

    python3 record.py CASES.jsonl DATASET [--workers N] [--tests DIR]

--tests is the folder holding the verifier package (steps/01-rebuild-proj/tests).
--cdn serves a folder as the grid CDN (verifier/cdn.py) while recording and replaying.

1. record: each case runs once in a new folder with its standard input; the input files and the
   files written go into DATASET/files/<sha256[:2]>/<sha256>.gz (gzip) and the run into
   DATASET/records/<id>.json.gz.
2. select: each record is replayed twice more with PROJ (in other folders, after the whole first
   pass) and once with a program that does nothing. A check is kept if both replays pass it and
   the do-nothing program fails it. A record is dropped if PROJ crashed or timed out, or if no
   check is kept.
3. DATASET/tests.jsonl lists the kept records with their kept checks; DATASET/summary.json counts.

Runs as the user the tests are recorded as, with the verifier's own Run and check code.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
       "USER": "dev", "LOGNAME": "dev"}
TIMEOUT = 300
R = None   # verifier module, imported in setup()


def setup(tests):
    global R
    sys.path.insert(0, tests)
    from verifier import recorded as R_
    R = R_


def put_bytes(store, data):
    """Stores content gzip-compressed under its sha256; returns the sha256."""
    h = hashlib.sha256(data).hexdigest()
    dst = os.path.join(store, h[:2], h + ".gz")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dst))
        with os.fdopen(fd, "wb") as f:
            f.write(gzip.compress(data, compresslevel=9, mtime=0))
        os.replace(tmp, dst)
    return h


def record_path(dataset, rid):
    return os.path.join(dataset, "records", rid + ".json.gz")


def write_record(dataset, r):
    with gzip.open(record_path(dataset, r["id"]), "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(r, f)


def read_record(dataset, rid):
    with gzip.open(record_path(dataset, rid), "rt", encoding="utf-8") as f:
        return json.load(f)


def record_case(case, dataset, work, bindir):
    store = os.path.join(dataset, "files")
    blob = lambda h: os.path.join(store, h[:2], h + ".gz")
    inp = {rel: put_bytes(store, text.encode()) for rel, text in case["files"].items()}
    rec = R.Record(case["id"], case["family"], case["argv"], case["stdin"], "", "", inp, {}, [], 0, "", "", 0.0,
                   env=case.get("env") or {}, blob=blob)
    run = R.Run(rec, R.Limits(env=ENV, timeout=TIMEOUT), work_root=work, bindir=bindir)
    try:
        out = {}
        for rel in run.written():
            with open(os.path.join(run.root, rel), "rb") as f:
                out[rel] = put_bytes(store, f.read())
        r = {"id": case["id"], "family": case["family"], "kind": case["kind"], "hidden": case["hidden"],
             "argv": case["argv"], "stdin": case["stdin"], "root": run.root, "home": run.home, "input": inp,
             "output": out, "removed": run.removed(), "exit": run.rc if run.rc is not None else -1,
             "timed_out": run.timed_out, "stdout": run.out.decode("utf-8", "replace"),
             "stderr": run.err.decode("utf-8", "replace"), "seconds": round(run.seconds, 3),
             "env": case.get("env") or {}}
    finally:
        run.close()
    write_record(dataset, r)
    return case["id"]


def replay(rid, dataset, work, bindir, program):
    rec = R.Record.load(record_path(dataset, rid), os.path.join(dataset, "files"))
    run = R.Run(rec, R.Limits(env=ENV, timeout=TIMEOUT), work_root=work, bindir=bindir, program=program)
    try:
        return rid, R.check(run)
    finally:
        run.close()


def crashed(r) -> bool:
    return r["exit"] in (134, 136, 139) or "terminate called" in r["stderr"]


def prune(dataset):
    """Removes the records not in tests.jsonl and the stored files no kept record uses."""
    kept = {json.loads(l)["record"] for l in open(os.path.join(dataset, "tests.jsonl"))}
    used = set()
    for f in os.listdir(os.path.join(dataset, "records")):
        rel = f"records/{f}"
        if rel not in kept:
            os.remove(os.path.join(dataset, rel))
            continue
        r = read_record(dataset, f[:-len(".json.gz")])
        used |= set(r["input"].values()) | set(r["output"].values())
    for d in os.listdir(os.path.join(dataset, "files")):
        for h in os.listdir(os.path.join(dataset, "files", d)):
            if h[:-3] not in used:
                os.remove(os.path.join(dataset, "files", d, h))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("dataset")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--tests", default=os.path.join(here, "..", "..", "steps", "01-rebuild-proj", "tests"))
    ap.add_argument("--dummy", default=os.path.join(here, "dummy.sh"))
    ap.add_argument("--bindir", default="/usr/local/bin")
    ap.add_argument("--cdn", help="folder to serve as the grid CDN while recording (step 5 cases)")
    a = ap.parse_args()
    if a.cdn:
        setup(os.path.abspath(a.tests))
        from verifier.cdn import Server
        with Server(a.cdn):
            return run(a)
    return run(a)


def run(a):
    a.tests = os.path.abspath(a.tests)
    setup(a.tests)
    cases = [json.loads(l) for l in open(a.cases)]
    for d in ("records", "files"):
        os.makedirs(os.path.join(a.dataset, d), exist_ok=True)
    work = tempfile.mkdtemp(prefix="rec-")
    ids = [c["id"] for c in cases]
    n = len(ids)
    with ProcessPoolExecutor(a.workers, initializer=setup, initargs=(a.tests,)) as pool:
        list(pool.map(record_case, cases, [a.dataset] * n, [work] * n, [a.bindir] * n, chunksize=8))
        print("recorded", n, flush=True)
        passes = {}
        for name, program in (("gold1", None), ("gold2", None), ("dummy", a.dummy)):
            passes[name] = dict(pool.map(replay, ids, [a.dataset] * n, [work] * n, [a.bindir] * n,
                                         [program] * n, chunksize=8))
            print("replayed", name, flush=True)
    by_id = {c["id"]: c for c in cases}
    counts = collections.Counter()
    fam_checks = collections.Counter()
    with open(os.path.join(a.dataset, "tests.jsonl"), "w") as f:
        for rid in ids:
            c = by_id[rid]
            r = read_record(a.dataset, rid)
            if r["timed_out"]:
                counts["dropped: timed out"] += 1; continue
            if crashed(r):
                counts["dropped: PROJ crashed"] += 1; continue
            g1, g2, dm = passes["gold1"][rid], passes["gold2"][rid], passes["dummy"][rid]
            unstable = [k for k in g1 if g1[k] is not None or g2[k] is not None]
            kept = [k for k in g1 if k not in unstable and dm[k] is not None]
            if unstable:
                counts["records with unstable checks"] += 1
            if not kept:
                counts["dropped: no check kept"] += 1; continue
            counts["kept"] += 1
            fam_checks[c["family"]] += len(kept)
            row = {"record": f"records/{rid}.json.gz", "family": c["family"], "kind": c["kind"],
                   "hidden": c["hidden"], "checks": kept, "unstable": unstable, "seconds": r["seconds"]}
            if c.get("step"):
                row["step"] = c["step"]
            f.write(json.dumps(row) + "\n")
    prune(a.dataset)
    summary = {"cases": n, **counts, "checks_by_family": dict(fam_checks)}
    json.dump(summary, open(os.path.join(a.dataset, "summary.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
