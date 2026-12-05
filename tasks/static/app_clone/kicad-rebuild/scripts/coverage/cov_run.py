"""Runs harvest cases against a coverage-instrumented kicad-cli, so the .gcda counters in its
build tree add up to the line coverage of the case set. Inputs are staged exactly as record.py
stages them. With --keep, only the case ids listed there (one per line: the records a dataset
kept) are run. With --check N, N random cases are also run with the installed kicad-cli and
their exit codes and stdout compared, to confirm the instrumented build behaves the same.

    python3 cov_run.py CASES.jsonl PROGRAM --tests TESTS_DIR [--keep IDS] [--check 300]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import random
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from pathlib import Path

import record

TIMEOUT = 1800


def run_case(case, program, work):
    R = record.R
    store = tempfile.mkdtemp(dir=work)
    try:
        inp = record.stage(case, store, work)
        blob = lambda h: os.path.join(store, h[:2], h + ".gz")
        rec = R.Record(
            case["id"],
            case["family"],
            case["argv"],
            "",
            "",
            inp,
            {},
            [],
            0,
            "",
            "",
            0.0,
            blob=blob,
        )
        run = R.Run(
            rec,
            R.Limits(env=record.ENV, timeout=TIMEOUT),
            work_root=work,
            program=program,
        )
        try:
            norm = record.N.normalise(
                run.out.decode("utf-8", "replace"), run.root, run.home
            )
            return case["id"], run.rc, run.timed_out, norm
        finally:
            run.close()
    finally:
        import shutil

        shutil.rmtree(store, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("program")
    ap.add_argument("--tests", required=True)
    ap.add_argument("--keep")
    ap.add_argument("--check", type=int, default=0)
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--out", default="/out/cov_run.json")
    a = ap.parse_args()
    record.setup(os.path.abspath(a.tests))
    cases = [json.loads(l) for l in Path(a.cases).read_text().splitlines()]
    if a.keep:
        keep = {l.strip() for l in Path(a.keep).read_text().splitlines() if l.strip()}
        cases = [c for c in cases if c["id"] in keep]
    print("cases", len(cases), flush=True)
    work = tempfile.mkdtemp(prefix="cov-")
    init = (os.path.abspath(a.tests),)
    with ProcessPoolExecutor(
        a.workers, initializer=record.setup, initargs=init
    ) as pool:
        res = list(
            pool.map(
                run_case,
                cases,
                [a.program] * len(cases),
                [work] * len(cases),
                chunksize=2,
            )
        )
        by_fam = collections.Counter()
        timeouts = [r[0] for r in res if r[2]]
        for c in cases:
            by_fam[c["family"]] += 1
        summary = {"cases": len(cases), "timed_out": timeouts, "by_family": by_fam}
        if a.check:
            sample = random.Random(0).sample(cases, min(a.check, len(cases)))
            gold = list(
                pool.map(
                    run_case, sample, ["kicad-cli"] * len(sample), [work] * len(sample)
                )
            )
            mine = {r[0]: r for r in res}
            diff = [g for g in gold if (g[1], g[3]) != (mine[g[0]][1], mine[g[0]][3])]
            summary["check"] = {
                "sampled": len(sample),
                "differ": [g[0] for g in diff],
                "detail": [
                    {
                        "id": g[0],
                        "installed": [g[1], g[3][-2000:]],
                        "instrumented": [mine[g[0]][1], mine[g[0]][3][-2000:]],
                    }
                    for g in diff[:20]
                ],
            }
    Path(a.out).write_text(json.dumps(summary, indent=1))
    print(
        json.dumps(
            {k: (v if k != "timed_out" else len(v)) for k, v in summary.items()}
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
