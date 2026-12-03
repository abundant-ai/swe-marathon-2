#!/usr/bin/env python3
"""Run the CUA rubric judge (rubric v2: per-check verdicts) on reports with known answers.

calibrate_judge.py CUA_DIR CASES.json OUT.json [--repeats N]
CUA_DIR holds cua_verifier.py, cua_config.json, rubric.json and judge_prompt.md. Needs
OPENSCAD_CUA_API_KEY. A case is {"name", "report", "expected"}: expected maps a criterion id to
a list of booleans (one per check) or to a single boolean for all its checks; criteria not named
are not scored. Records model, prompt/rubric/schema hashes, per-check agreement, the confusion
of expected and judged values and run-to-run variation.

make_cases.py builds CASES.json from real reports (an oracle's and broken builds') plus derived
adversarial ones (no evidence, an injected instruction, a submission that does not start, a real
report with chosen checks contradicted)."""
import argparse
import collections
import hashlib
import json
import os
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("cua_dir"); ap.add_argument("cases"); ap.add_argument("out")
ap.add_argument("--repeats", type=int, default=2)
a = ap.parse_args()
sys.path.insert(0, a.cua_dir)
import cua_verifier as cv  # noqa: E402

cfg = json.load(open(os.path.join(a.cua_dir, "cua_config.json")))
criteria = cv.load_rubric(cv.HERE / cfg["rubric_path"])
by_id = {c.id: c for c in criteria}
template = (cv.HERE / cfg["judge_prompt_path"]).read_text()
cases = json.load(open(a.cases))
results, agree, total = [], 0, 0
confusion = collections.Counter()
for case in cases:
    exp = {k: (v if isinstance(v, list) else [v] * len(by_id[k].checks)) for k, v in case["expected"].items()}
    runs = []
    for r in range(a.repeats):
        t0 = time.time()
        v, _ = cv.judge(cfg["judge_model"], cv.render_judge_prompt(template, criteria, case["report"]), criteria)
        got = {k: [c.holds for c in v[k].checks] for k in exp}
        runs.append({k: [[c.holds, c.reason] for c in v[k].checks] for k in exp})
        wrong = []
        for k in exp:
            for n, (e, g) in enumerate(zip(exp[k], got[k]), 1):
                confusion[(e, g)] += 1
                agree += e == g
                total += 1
                if e != g:
                    wrong.append(f"{k}.{n}:{'T' if e else 'F'}->{'T' if g else 'F'}")
        print(case["name"], r, f"{time.time() - t0:.0f}s", "disagreements:", wrong, flush=True)
    stable = {k: all(len({run[k][n][0] for run in runs}) == 1 for n in range(len(exp[k]))) for k in exp}
    results.append({"name": case["name"], "expected": exp, "runs": runs, "stable": stable})
summary = {"judge_model": cfg["judge_model"],
           "judge_prompt_sha256": hashlib.sha256(template.encode()).hexdigest(),
           "rubric_sha256": hashlib.sha256((cv.HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
           "schema_sha256": hashlib.sha256(json.dumps(cv.Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
           "agreement": agree / total if total else 0, "decisions": total,
           "confusion": {f"{'T' if e else 'F'}->{'T' if g else 'F'}": n for (e, g), n in sorted(confusion.items())},
           "unstable_criteria": sum(1 for r in results for ok in r["stable"].values() if not ok),
           "cases": results}
json.dump(summary, open(a.out, "w"), indent=1)
print(json.dumps({k: v for k, v in summary.items() if k != "cases"}, indent=1))
