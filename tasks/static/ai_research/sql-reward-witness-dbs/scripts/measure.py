"""Score the reference solution, the stub programs, the 5 s search alone and the generic program on one case build,
and read the lines the build must meet before it is packaged.

usage: PY measure.py CASES_DIR WORK_DIR [--jobs N]

PY is a Python 3.12 with duckdb 1.5.6. CASES_DIR holds a case build (cases.json, schemas.json, gold.json,
answers.json); WORK_DIR receives the assembled program folders and one JSON result per program. Every program is
scored with scripts/local_dev.py, so the judging and aggregation are the shipped code. --jobs scores up to N programs
at once (default 1), each in its own process; CPU is measured per run, so the readings do not depend on N as long as
every process has a core of its own.

Lines:
  - the reference solution reads 1.0;
  - the three stubs read 0;
  - the generic program at 2 s and at 5 s reads 0.40 or lower (at 12 s, above 0.40 is reported for a decision);
  - the weakest generic program reads above 0 with at least 80% of references valid.
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCAL_DEV = os.path.join(TASK, "scripts", "local_dev.py")
LINE = 0.40


def program_dirs(cases, work):
    witness = os.path.join(TASK, "solution", "witness")
    out = {}
    for name, with_answers in (("reference", True), ("search_5s", False)):
        d = os.path.join(work, name)
        os.makedirs(d, exist_ok=True)
        for f in sorted(os.listdir(witness)):
            if f.endswith(".py"):
                shutil.copyfile(os.path.join(witness, f), os.path.join(d, f))
        if with_answers:
            shutil.copyfile(
                os.path.join(cases, "answers.json"), os.path.join(d, "answers.json")
            )
        out[name] = (d, None)
    for stub in ("empty_db", "null_row", "one_row"):
        out["stub_" + stub] = (os.path.join(TASK, "checks", "stubs", stub), None)
    for budget, cpu in (("2s", None), ("5s", None), ("12s", "12")):
        out["generic_" + budget] = (
            os.path.join(TASK, "checks", "baselines", "generic_" + budget),
            cpu,
        )
    return out


def score(cases, prog, cpu):
    cmd = [sys.executable, LOCAL_DEV, "score", cases, prog]
    if cpu:
        cmd += ["--cpu", cpu]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    text = p.stdout
    return json.loads(text[text.index("{\n") :]), text


def main(argv):
    jobs = 1
    if len(argv) == 5 and argv[3] == "--jobs":
        jobs = int(argv[4])
    elif len(argv) != 3:
        sys.exit(__doc__)
    cases, work = os.path.abspath(argv[1]), os.path.abspath(argv[2])
    os.makedirs(work, exist_ok=True)
    progs = program_dirs(cases, work)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {
            name: ex.submit(score, cases, prog, cpu)
            for name, (prog, cpu) in progs.items()
        }
    results = {}
    for name, fut in futs.items():
        agg, text = fut.result()
        results[name] = agg
        with open(os.path.join(work, name + ".json"), "w") as h:
            json.dump(agg, h, indent=1, sort_keys=True)
        with open(os.path.join(work, name + ".log"), "w") as h:
            h.write(text)
        print(
            "%-16s reward %.3f  P %.3f  K %.3f  valid %d/%d  complete %d  cpu max %s"
            % (
                name,
                agg["reward"],
                agg["P"],
                agg["K"],
                agg["valid"],
                agg["questions"],
                agg["complete"],
                agg["cpu_max"],
            ),
            flush=True,
        )
    checks = [
        ("reference reads 1.0", results["reference"]["reward"] == 1.0),
        (
            "stubs read 0",
            all(results[k]["reward"] == 0 for k in results if k.startswith("stub_")),
        ),
        ("generic at 2 s at most %.2f" % LINE, results["generic_2s"]["reward"] <= LINE),
        ("generic at 5 s at most %.2f" % LINE, results["generic_5s"]["reward"] <= LINE),
    ]
    weakest = min(("generic_2s", "search_5s"), key=lambda k: results[k]["reward"])
    w = results[weakest]
    checks.append(
        (
            "weakest generic program (%s) above 0 with at least 80%% valid" % weakest,
            w["reward"] > 0 and w["valid"] >= 0.8 * w["questions"],
        )
    )
    print()
    for label, ok in checks:
        print("%-62s %s" % (label, "yes" if ok else "NO"))
    if results["generic_12s"]["reward"] > LINE:
        print("generic at 12 s reads above %.2f: for a decision" % LINE)
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
