"""Small local runs of the case builder and the grader, for development on a machine without the grading image.

usage: PY local_dev.py build KEYFILE OUTDIR --families F01,F16 --refs 3
       PY local_dev.py score OUTDIR PROGRAM_DIR

PY is a Python 3.12 with duckdb 1.5.6. The case builder runs in one process here, on a few families and references.
The grading image runs each program as its own unprivileged user, pinned to one core, with limits read from /proc;
none of that exists here, so scoring replaces runner.run with a version that runs the program as the current user
under `ulimit -t` and measures it with getrusage. Everything else (generators, pools, judging, aggregation) is the
shipped code.
"""

import concurrent.futures
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "grader"))

import casegen
import rules
import runner
import score


def local_run(prog_dir, user, ddl, query, current_text, core=None):
    run_dir = tempfile.mkdtemp(prefix="wl-")
    try:
        ind, out, home, tmp, work = (
            os.path.join(run_dir, n) for n in ("in", "out", "home", "tmp", "work")
        )
        for d in (ind, out, home, tmp, work):
            os.mkdir(d)
        paths = {}
        for name, text in (
            ("schema.sql", ddl),
            ("query.sql", query),
            ("current.json", current_text),
        ):
            paths[name] = os.path.join(ind, name)
            with open(paths[name], "w") as h:
                h.write(text)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": home,
            "TMPDIR": tmp,
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        cmd = [
            "/bin/sh",
            "-c",
            'ulimit -t 6; exec "$@"',
            "sh",
            sys.executable,
            os.path.join(prog_dir, "witness.py"),
            paths["schema.sql"],
            paths["query.sql"],
            paths["current.json"],
            out,
        ]
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        p = subprocess.run(
            cmd, env=env, cwd=work, capture_output=True, timeout=30, check=False
        )
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
        info = {
            "status": "ok",
            "cpu": round(cpu, 3),
            "wall": round(time.monotonic() - t0, 3),
            "peak_rss": 0,
            "returncode": p.returncode,
        }
        if cpu > runner.CPU_SECONDS:
            return dict(info, ok=False, why="CPU time over 5 s", objs=None, digest=None)
        if p.returncode != 0:
            return dict(
                info,
                ok=False,
                why="exit status %s: %s" % (p.returncode, p.stderr.decode()[-300:]),
                objs=None,
                digest=None,
            )
        ok, why, objs = rules.read_outputs(out)
        return dict(
            info,
            ok=ok,
            why=why,
            objs=objs,
            digest=rules.folder_digest(out) if ok else None,
        )
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def _init_local():
    runner.run = local_run
    score._SLOT["user"] = "local"
    score._SLOT["core"] = None


def build(key_path, outdir, families, refs):
    casegen.FAMILIES = families
    casegen.REFS_PER_FAMILY = refs
    key = casegen.read_key(key_path)
    os.makedirs(outdir, exist_ok=True)
    sets = casegen.make_sets(key)
    qs = casegen.gen_refs(key, sets, 1)
    print("references", len(qs), flush=True)
    by_sid = {
        s["sid"]: {"ddl": s["ddl"], "fixture": s["fixture"], "domain": s["domain"]}
        for s in sets
    }
    jobs = [{"key": key.hex(), "q": q, "schema": by_sid[q["sid"]]} for q in qs]
    results = []
    for j in jobs:
        t0 = time.process_time()
        r = casegen.pool_one(j)
        r["stats"]["build_cpu"] = round(time.process_time() - t0, 2)
        results.append(r)
        print(r["qid"], len(r["pool"]), r["dropped"], r["stats"], flush=True)
    chosen = [
        x for x in results if not x["dropped"] and len(x["pool"]) >= casegen.MIN_NE
    ]
    total_w = sum(casegen.WEIGHTS[f] for f in families)
    cases = {
        "canary": casegen.canary_of(key),
        "orders": [list(o) if isinstance(o, tuple) else o for o in casegen.ORDERS],
        "weights": {f: casegen.WEIGHTS[f] / total_w for f in families},
        "questions": [
            {
                k: x[k]
                for k in (
                    "qid",
                    "family",
                    "sid",
                    "template",
                    "query",
                    "salt",
                    "pool",
                    "eq",
                )
            }
            for x in chosen
        ],
    }
    with open(os.path.join(outdir, "cases.json"), "w") as h:
        json.dump(cases, h, indent=1, sort_keys=True)
    with open(os.path.join(outdir, "schemas.json"), "w") as h:
        json.dump(by_sid, h, indent=1, sort_keys=True)
    with open(os.path.join(outdir, "results.json"), "w") as h:
        json.dump(results, h, indent=1, sort_keys=True)
    answers = {
        casegen.answer_key(by_sid[x["sid"]]["ddl"], x["query"]): x["gold"]
        for x in chosen
    }
    with open(os.path.join(outdir, "answers.json"), "w") as h:
        json.dump(answers, h, sort_keys=True)
    print("selected", len(chosen))


def score_local(cases_dir, prog):
    cases, schemas, orders = score.load_cases(cases_dir)
    ok, why = runner.static_check(prog, canary=cases["canary"])
    if not ok:
        print({"reward": 0.0, "static_check": why})
        return
    _init_local()
    twice = score.twice_sample(cases)
    rows = []
    jobs = [
        {
            "q": q,
            "schema": schemas[q["sid"]],
            "program": prog,
            "twice": q["qid"] in twice,
            "orders": orders,
        }
        for q in cases["questions"]
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        for r in ex.map(score.score_one, jobs):
            rows.append(r)
            print(
                r["qid"],
                r["v"],
                round(r["k"], 3),
                r["p"],
                r["reason"],
                r["cpu"],
                flush=True,
            )
    print(json.dumps(score.aggregate(rows, cases["weights"]), indent=1))


if __name__ == "__main__":
    a = sys.argv
    if len(a) >= 4 and a[1] == "build":
        fams = (
            a[a.index("--families") + 1].split(",")
            if "--families" in a
            else casegen.FAMILIES
        )
        n = int(a[a.index("--refs") + 1]) if "--refs" in a else 2
        build(a[2], a[3], fams, n)
    elif len(a) == 4 and a[1] == "score":
        score_local(a[2], os.path.abspath(a[3]))
    else:
        sys.exit(__doc__)
