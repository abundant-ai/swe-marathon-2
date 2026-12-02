#!/usr/bin/env python3
"""Run the production CUA judge (per criterion, with the session's action log and the shots) on
recorded CUA runs and compare with labelled verdicts.

calibrate_judge.py CUA_DIR CASES.json RUNS_DIR OUT.json [--repeats N]

CUA_DIR holds cua_verifier.py, cua_config.json, rubric.json and judge_prompt.md. Each case names a
recorded run under RUNS_DIR (a stage's ux folder: params.json, cua_judge_report.json and
batch*/{final_answer.txt,trajectory.json,shots/}) and the verdict expected for each criterion,
labelled by reading the run's shots. Cases can also doctor a run to test the evidence rules:
  "drop_shots": [criterion, ...]           the judge gets no shots for these criteria
  "swap_shots": {criterion: "run/batchK"}  the shots of another run's session instead (the report
                                           still says what the original run saw)
Needs CALCULIX_CUA_API_KEY. Records model, prompt/rubric/schema hashes, expected and observed
verdicts, disagreements and run-to-run variation."""
import argparse, collections, hashlib, json, os, shutil, sys, tempfile, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("cua_dir"); ap.add_argument("cases"); ap.add_argument("runs"); ap.add_argument("out")
ap.add_argument("--repeats", type=int, default=2)
a = ap.parse_args()
sys.path.insert(0, a.cua_dir)
import cua_verifier as cv  # noqa: E402

cfg = json.load(open(os.path.join(a.cua_dir, "cua_config.json")))
template = (cv.HERE / cfg["judge_prompt_path"]).read_text()
rules = cv.rubric_rules(cv.HERE / cfg["rubric_path"])
runs = Path(a.runs)
tmp = Path(tempfile.mkdtemp())


def items_for(case: dict) -> list[dict]:
    src = runs / case["run"]
    params = json.loads((src / "params.json").read_text()) if (src / "params.json").is_file() else {}
    criteria = cv.load_rubric(cv.HERE / cfg["rubric_path"], params)
    rep = json.loads((src / "cua_judge_report.json").read_text()) if (src / "cua_judge_report.json").is_file() else {}
    batches = rep.get("config", {}).get("batches") or cfg["batches"]
    present = {c for b in batches for c in b}
    criteria = [c for c in criteria if c.id in present]
    items, _ = cv.items_from_run(src, criteria, batches)
    for it in items:
        cid = it["criterion"].id
        if cid in case.get("drop_shots", []):
            it["shot_dir"] = None
        if cid in case.get("swap_shots", {}):
            # the other run's shots, renamed to this criterion (they are judged by name prefix)
            other = runs / case["swap_shots"][cid] / "shots"
            d = tmp / case["name"] / cid
            d.mkdir(parents=True, exist_ok=True)
            for p in sorted(other.glob(f"{cid}-*.png")):
                shutil.copy2(p, d / p.name)
            it["shot_dir"] = d
    return [it for it in items if it["criterion"].id in case["expected"]]


try:
    import logfire
    logfire.configure(service_name="swem2-calculix-rebuild", send_to_logfire="if-token-present", console=False)
    logfire.instrument_pydantic_ai()
    span = lambda n: logfire.span(cv.TRACE, case=n)
except Exception:
    from contextlib import nullcontext
    span = lambda n: nullcontext()

cases = json.load(open(a.cases))
results, agree, total = [], 0, 0
cause_total = [0, 0]   # decisions, agreements on the cause of a non-PASS
confusion = collections.Counter()
for case in cases:
    items = items_for(case)
    got_runs = []
    for r in range(a.repeats):
        t0 = time.time()
        with span(case["name"]):
            v, _ = cv.judge_all(cfg["judge_model"], template, rules, items)
        got_runs.append({k: {"verdict": x.verdict, "cause": x.cause, "reason": x.reason} for k, x in v.items()})
        for k, exp in case.get("cause", {}).items():
            cause_total[0] += 1; cause_total[1] += v[k].cause == exp
            if v[k].cause != exp:
                print(f"  cause {k}: expected {exp}, got {v[k].cause}", flush=True)
        for k, exp in case["expected"].items():
            ok = v[k].verdict in (exp if isinstance(exp, list) else [exp])
            confusion[(str(exp), v[k].verdict)] += 1
            agree += ok; total += 1
        print(case["name"], r, f"{time.time() - t0:.0f}s",
              {k: f"{case['expected'][k]}->{v[k].verdict}" for k in case["expected"]
               if v[k].verdict not in (case["expected"][k] if isinstance(case["expected"][k], list) else [case["expected"][k]])},
              flush=True)
    stable = {k: len({run[k]["verdict"] for run in got_runs}) == 1 for k in case["expected"]}
    results.append({"name": case["name"], "run": case["run"], "expected": case["expected"], "runs": got_runs, "stable": stable})
summary = {"judge_model": cfg["judge_model"],
           "judge_prompt_sha256": hashlib.sha256(template.encode()).hexdigest(),
           "rubric_sha256": hashlib.sha256((cv.HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
           "schema_sha256": hashlib.sha256(json.dumps(cv.Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
           "agreement": agree / total if total else 0, "decisions": total,
           "cause_agreement": f"{cause_total[1]}/{cause_total[0]}",
           "confusion": {f"{e}->{g}": n for (e, g), n in sorted(confusion.items())},
           "unstable": sum(1 for r in results for ok in r["stable"].values() if not ok),
           "cases": results}
json.dump(summary, open(a.out, "w"), indent=1)
print(json.dumps({k: v for k, v in summary.items() if k != "cases"}, indent=1))
