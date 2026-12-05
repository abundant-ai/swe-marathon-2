#!/usr/bin/env python3
"""Run the CUA rubric judge on golden reports and compare with the expected verdicts.

calibrate_judge.py CUA_DIR CASES.json OUT.json [--repeats N]
CUA_DIR holds cua_verifier.py, cua_config.json, rubric.json and judge_prompt.md. Needs
GMSH_CUA_API_KEY. Records model, prompt/rubric/schema hashes, expected and observed verdicts,
disagreements and run-to-run variation. The cases' params fill the rubric's {P:name} placeholders."""
import argparse, collections, hashlib, json, os, sys, time
ap = argparse.ArgumentParser()
ap.add_argument("cua_dir"); ap.add_argument("cases"); ap.add_argument("out")
ap.add_argument("--repeats", type=int, default=2)
a = ap.parse_args()
sys.path.insert(0, a.cua_dir)
import cua_verifier as cv  # noqa: E402
cfg = json.load(open(os.path.join(a.cua_dir, "cua_config.json")))
template = (cv.HERE / cfg["judge_prompt_path"]).read_text()
try:
    import logfire
    logfire.configure(service_name="swem2-gmsh-rebuild", send_to_logfire="if-token-present", console=False)
    logfire.instrument_pydantic_ai()
    span = lambda n: logfire.span(cv.TRACE, case=n)
except Exception:
    from contextlib import nullcontext
    span = lambda n: nullcontext()
data = json.load(open(a.cases))
# cases.json: {"params": <a trial's params.json>, "cases": [...]} (or a bare list for a rubric without placeholders)
params, cases = (data.get("params", {}), data["cases"]) if isinstance(data, dict) else ({}, data)
criteria = cv.load_rubric(cv.HERE / cfg["rubric_path"], params)
results, agree, total = [], 0, 0
confusion = collections.Counter()
for case in cases:
    runs = []
    for r in range(a.repeats):
        t0 = time.time()
        with span(case["name"]):
            v, _ = cv.judge(cfg["judge_model"], cv.render_judge_prompt(template, criteria, case["report"], cv.rubric_rules(cv.HERE / cfg["rubric_path"])), criteria)
        runs.append({k: {"verdict": x.verdict, "reason": x.reason} for k, x in v.items()})
        for k, exp in case["expected"].items():
            got = v[k].verdict
            confusion[(exp, got)] += 1
            agree += got == exp; total += 1
        print(case["name"], r, f"{time.time()-t0:.0f}s",
              {k: f"{case['expected'][k]}->{v[k].verdict}" for k in case["expected"] if v[k].verdict != case["expected"][k]}, flush=True)
    stable = {k: len({run[k]["verdict"] for run in runs}) == 1 for k in case["expected"]}
    results.append({"name": case["name"], "expected": case["expected"], "runs": runs, "stable": stable})
summary = {"judge_model": cfg["judge_model"],
           "judge_prompt_sha256": hashlib.sha256(template.encode()).hexdigest(),
           "rubric_sha256": hashlib.sha256((cv.HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
           "schema_sha256": hashlib.sha256(json.dumps(cv.Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
           "agreement": agree / total if total else 0, "decisions": total,
           "confusion": {f"{e}->{g}": n for (e, g), n in sorted(confusion.items())},
           "unstable": sum(1 for r in results for ok in r["stable"].values() if not ok),
           "cases": results}
json.dump(summary, open(a.out, "w"), indent=1)
print(json.dumps({k: v for k, v in summary.items() if k != "cases"}, indent=1))
