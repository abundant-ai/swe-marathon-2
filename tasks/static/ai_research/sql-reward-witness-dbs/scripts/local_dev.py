"""Small local runs of the case builder and the grader, for development on a machine without the checking image.

usage: PY local_dev.py build KEYFILE OUTDIR [--families F01,F16] [--refs 3] [--workers 1] [--set NAME=VALUE ...]
       PY local_dev.py score OUTDIR PROGRAM_DIR [--cpu SECONDS]
       PY local_dev.py same OUTDIR_A OUTDIR_B

PY is a Python 3.12 with duckdb 1.5.6; the script restarts itself with PYTHONHASHSEED=0 when needed. `build` runs
the shipped case builder (tests/grader/casegen.py) on a few families and references; --set overrides one of the
builder's work counts (casegen.TUNABLE) for a quick run of every step, and the build records what it used.
`same` says whether two builds wrote identical case files.
The checking image runs each program as its own unprivileged user, pinned to one core, with limits read from /proc;
none of that exists here, so `score` replaces runner.run with a version that runs the program as the current user
under `ulimit -t` and measures it with getrusage. Everything else (judging, aggregation) is the shipped code.
--cpu raises the CPU limit for a program that is meant to run longer than the brief allows (checks/baselines/
generic_12s); the default is the brief's 5 s.
"""

import concurrent.futures
import hashlib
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

CASE_FILES = ("cases.json", "schemas.json", "gold.json", "answers.json")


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
            'ulimit -t %d; exec "$@"' % (int(runner.CPU_SECONDS) + 1),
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
            cmd, env=env, cwd=work, capture_output=True, timeout=60, check=False
        )
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
        info = {
            "status": "ok",
            "cpu": round(cpu, 3),
            "wall": round(time.monotonic() - t0, 3),
            "peak_rss": 0,
            "returncode": p.returncode,
            "left": 0,
        }
        if cpu > runner.CPU_SECONDS:
            return dict(
                info,
                ok=False,
                why="CPU time over %g s" % runner.CPU_SECONDS,
                objs=None,
                digest=None,
            )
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


def build(key_path, outdir, families, refs, workers):
    key = casegen.read_key(key_path)
    chosen = casegen.build(key, outdir, families=families, n_refs=refs, workers=workers)
    print("selected", len(chosen))


def score_local(cases_dir, prog):
    cases, schemas = score.load_cases(cases_dir)
    ok, why = runner.static_check(prog, canary=cases["canary"])
    if not ok:
        print(json.dumps({"reward": 0.0, "static_check": why}))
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


def _sha(path):
    with open(path, "rb") as h:
        return hashlib.sha256(h.read()).hexdigest()


def same(a, b):
    diff = []
    for name in CASE_FILES:
        ha, hb = (_sha(os.path.join(d, name)) for d in (a, b))
        print(name, ha[:12], hb[:12], "same" if ha == hb else "DIFFERENT")
        if ha != hb:
            diff.append(name)
    return 1 if diff else 0


def _opt(a, name, default):
    return a[a.index(name) + 1] if name in a else default


if __name__ == "__main__":
    a = sys.argv
    if sys.flags.hash_randomization:
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable, "-s", "-B", *a])
    if len(a) >= 4 and a[1] == "build":
        for i, x in enumerate(a):
            if x == "--set":
                name, _, value = a[i + 1].partition("=")
                if name not in casegen.TUNABLE:
                    sys.exit("not a work count of the builder: %s" % name)
                setattr(casegen, name, type(getattr(casegen, name))(value))
        fams = _opt(a, "--families", None)
        build(
            a[2],
            a[3],
            fams.split(",") if fams else None,
            int(_opt(a, "--refs", 2)),
            int(_opt(a, "--workers", 1)),
        )
    elif len(a) in (4, 6) and a[1] == "score":
        if len(a) == 6:
            if a[4] != "--cpu":
                sys.exit(__doc__)
            runner.CPU_SECONDS = float(a[5])
        score_local(a[2], os.path.abspath(a[3]))
    elif len(a) == 4 and a[1] == "same":
        sys.exit(same(a[2], a[3]))
    else:
        sys.exit(__doc__)
