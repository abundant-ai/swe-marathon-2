"""Rates /app/audit.wasm on the release set.

Each level runs once, in its own host process, under the release limits (fuel, 1 GiB of linear
memory), as an unprivileged user. The report is the last complete output line. Every plan in it
is replayed with the Sluice simulator. Per-unit values (the instruction states them):

- solvable level, par p: a valid plan of length p is worth 1; a valid plan of length L > p is
  worth 0.25 * p / L; the verdict `unsolvable` is worth -1; anything else 0;
- unsolvable level: `unsolvable` is worth 1; anything else 0;
- design variant pair: the mean of its two levels;
- teaching check: `skippable` with a valid witness that avoids the feature is worth 1 when the
  feature is skippable; `needed` is worth 1 when it is needed and -1 when it is skippable; an
  unknown or missing answer, or a witness that fails, is worth 0.

Family value = max(0, mean over the family's fixed list of units); reward = sum of
weight * family value over the weights' total.
"""

import concurrent.futures as cf
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

PRIVATE = "/tests/private"
MODULE = "/app/audit.wasm"
HOST = "/usr/local/lib/sluice/sluice-host"
REPLAY = "/usr/local/lib/sluice/sluice-replay"
LOGS = "/logs/verifier"
RUN_USER = "sluicerun"
RUN_GROUP = "sluicerun"
MODULE_LIMIT = 32 << 20
WALL_LIMIT_S = 600
PLAN_RE = re.compile(r"^[udlr]*$")


class EvaluationError(Exception):
    pass


def last_complete_line(data):
    end = data.rfind(b"\n")
    if end < 0:
        return None
    start = data.rfind(b"\n", 0, end) + 1
    return data[start:end]


def parse_report(line, labels):
    """The report's verdict, plan and feature answers; a malformed part reads as unknown."""
    out = {"verdict": "unknown", "plan": None, "features": {}}
    if line is None:
        return out, "no complete line"
    try:
        obj = json.loads(
            line.decode("utf-8"),
            parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)),
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        return out, "the last line is not JSON"
    if not isinstance(obj, dict):
        return out, "the last line is not a JSON object"
    v = obj.get("verdict")
    if v in ("solvable", "unsolvable", "unknown"):
        out["verdict"] = v
    p = obj.get("plan")
    if isinstance(p, str) and PLAN_RE.match(p):
        out["plan"] = p
    feats = obj.get("features")
    if isinstance(feats, dict):
        for label in labels:
            f = feats.get(label)
            if not isinstance(f, dict):
                continue
            a = f.get("answer")
            if a not in ("needed", "skippable", "unknown"):
                continue
            w = f.get("plan")
            out["features"][label] = {
                "answer": a,
                "plan": w if isinstance(w, str) and PLAN_RE.match(w) else None,
            }
    return out, None


def run_level(level, module, work):
    """One host process for one level; returns the run facts and the raw output bytes."""
    lane = tempfile.mkdtemp(prefix=level["id"] + "-", dir=work)
    os.chmod(lane, 0o777)
    out, st = os.path.join(lane, "out"), os.path.join(lane, "stats")
    with open(os.path.join(PRIVATE, level["file"]), "rb") as f:
        text = f.read()
    try:
        proc = subprocess.run(
            [
                HOST,
                "--fuel",
                str(level["fuel"]),
                "--memory-mib",
                "1024",
                "--out",
                out,
                "--stats",
                st,
                module,
            ],
            input=text,
            capture_output=True,
            timeout=WALL_LIMIT_S,
            check=False,
            user=RUN_USER,
            group=RUN_GROUP,
            cwd=lane,
            env={"PATH": "/usr/bin:/bin"},
        )
    except subprocess.TimeoutExpired:
        return {"status": "wall-limit"}, b""
    if proc.returncode != 0:
        raise EvaluationError(
            f"the plugin host failed on {level['id']}: {proc.stderr[-400:]!r}"
        )
    try:
        with open(st) as f:
            stats = json.load(f)
        with open(out, "rb") as f:
            data = f.read()
    except (OSError, ValueError) as e:
        raise EvaluationError(
            f"the plugin host left no record for {level['id']}: {e}"
        ) from e
    if stats.get("status") == "host-error":
        raise EvaluationError(
            f"the plugin host failed on {level['id']}: {stats.get('message')}"
        )
    shutil.rmtree(lane, ignore_errors=True)
    return stats, data


def replay(level, plans, work):
    """Replays plans with the simulator; one result per plan."""
    if not plans:
        return []
    d = tempfile.mkdtemp(prefix="replay-", dir=work)
    os.chmod(d, 0o755)
    pf = os.path.join(d, "plans")
    with open(pf, "w") as f:
        f.write("\n".join(plans) + "\n")
    os.chmod(pf, 0o644)
    proc = subprocess.run(
        [REPLAY, os.path.join(PRIVATE, level["file"]), "--plans", pf],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    shutil.rmtree(d, ignore_errors=True)
    if proc.returncode != 0:
        raise EvaluationError(f"replay failed on {level['id']}: {proc.stderr[-400:]}")
    rows = [json.loads(x) for x in proc.stdout.splitlines()]
    if len(rows) != len(plans):
        raise EvaluationError(
            f"replay returned {len(rows)} rows for {len(plans)} plans on {level['id']}"
        )
    return rows


def rate_level(level, report, results):
    """The level's own value and the value of each of its teaching checks."""
    detail = {"id": level["id"], "verdict": report["verdict"]}
    if level["verdict"] == "solvable":
        plan_res = results.get("main")
        if report["verdict"] == "unsolvable":
            value = -1.0
            detail["kind"] = "wrong-unsolvable"
        elif plan_res is not None and plan_res["won"]:
            length = plan_res["length"]
            detail["length"] = length
            if length == level["par"]:
                value = 1.0
                detail["kind"] = "exact"
            elif length > level["par"]:
                value = 0.25 * level["par"] / length
                detail["kind"] = "longer"
            else:
                raise EvaluationError(f"a valid plan shorter than par on {level['id']}")
        else:
            value = 0.0
            detail["kind"] = "no-valid-plan"
    else:
        value = 1.0 if report["verdict"] == "unsolvable" else 0.0
        detail["kind"] = "right-unsolvable" if value else "missed-unsolvable"
    checks = {}
    for label, truth in level["features"].items():
        ans = report["features"].get(label)
        if ans is None or ans["answer"] == "unknown":
            checks[label] = 0.0
        elif ans["answer"] == "needed":
            checks[label] = 1.0 if truth == "needed" else -1.0
        else:
            r = results.get("w:" + label)
            good = r is not None and r["won"] and label not in r["touched"]
            if good and truth == "needed":
                raise EvaluationError(
                    f"a valid witness for a needed feature on {level['id']}: {label}"
                )
            checks[label] = 1.0 if good else 0.0
    detail["value"] = value
    detail["checks"] = checks
    return value, checks, detail


def evaluate(spec, module, work, lanes):
    levels = spec["levels"]

    def one(level):
        stats, data = run_level(level, module, work)
        report, problem = parse_report(
            last_complete_line(data), list(level["features"])
        )
        plans, keys = [], []
        if report["plan"] is not None:
            plans.append(report["plan"])
            keys.append("main")
        for label, f in report["features"].items():
            if f["answer"] == "skippable" and f["plan"] is not None:
                plans.append(f["plan"])
                keys.append("w:" + label)
        results = dict(zip(keys, replay(level, plans, work)))
        value, checks, detail = rate_level(level, report, results)
        detail["status"] = stats.get("status")
        detail["fuel_used"] = stats.get("fuel_used")
        if problem:
            detail["report_problem"] = problem
        return level, value, checks, detail

    with cf.ThreadPoolExecutor(max_workers=lanes) as pool:
        rows = list(pool.map(one, levels))
    return rows


def aggregate(spec, rows):
    by_level = {lv["id"]: (value, checks, detail) for lv, value, checks, detail in rows}
    units = {f: [] for f in spec["weights"]}
    for lv in spec["levels"]:
        if lv["family"] in ("T1", "T2", "T3", "T4"):
            units[lv["family"]].append(by_level[lv["id"]][0])
        for label in sorted(lv["features"]):
            units["K"].append(by_level[lv["id"]][1][label])
    for pair in spec["pairs"]:
        a, b = pair["members"]
        units["V"].append((by_level[a][0] + by_level[b][0]) / 2.0)
    for fam, n in spec["units"].items():
        if n == 0 or len(units[fam]) != n:
            raise EvaluationError(
                f"family {fam} has {len(units[fam])} units, expected {n}"
            )
    family = {f: max(0.0, sum(v) / len(v)) for f, v in units.items()}
    total_w = sum(spec["weights"].values())
    reward = sum(spec["weights"][f] * family[f] for f in family) / total_w
    return reward, family, by_level


def metrics_for(spec, rows, family, reward, note=None):
    kinds = {}
    exact = {f: [0, 0] for f in ("T1", "T2", "T3", "T4", "V")}
    fuel_bins = {
        "<1%": 0,
        "1-10%": 0,
        "10-50%": 0,
        "50-100%": 0,
        "out-of-fuel": 0,
        "other": 0,
    }
    details = []
    for lv, value, checks, detail in rows:
        fam = lv["family"]
        kinds.setdefault(fam, {}).setdefault(detail["kind"], 0)
        kinds[fam][detail["kind"]] += 1
        if lv["verdict"] == "solvable":
            exact[fam][1] += 1
            exact[fam][0] += detail["kind"] == "exact"
        st, used = detail.get("status"), detail.get("fuel_used") or 0
        if st == "out-of-fuel":
            fuel_bins["out-of-fuel"] += 1
        elif st == "exited":
            share = used / lv["fuel"]
            key = (
                "<1%"
                if share < 0.01
                else "1-10%"
                if share < 0.1
                else "10-50%"
                if share < 0.5
                else "50-100%"
            )
            fuel_bins[key] += 1
        else:
            fuel_bins["other"] += 1
        details.append(detail)
    m = {
        "reward": round(reward, 6),
        "family_values": {f: round(v, 6) for f, v in family.items()},
        "weights": spec["weights"],
        "units": spec["units"],
        "outcomes_by_family": kinds,
        "exact_par_share": {
            f: (round(a / b, 4) if b else None) for f, (a, b) in exact.items()
        },
        "fuel": fuel_bins,
        "levels": details[:400],
    }
    if note:
        m["note"] = note
    return m


def write(reward, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    if reward is not None:
        with open(os.path.join(LOGS, "reward.txt"), "w") as f:
            f.write(f"{reward:.6f}\n")


def main():
    with open(os.path.join(PRIVATE, "gold.json")) as f:
        spec = json.load(f)
    try:
        st = os.lstat(MODULE)
    except FileNotFoundError:
        write(0.0, {"reward": 0.0, "note": "no /app/audit.wasm was delivered"})
        return 0
    if not stat.S_ISREG(st.st_mode) or st.st_size > MODULE_LIMIT or st.st_size == 0:
        write(
            0.0,
            {
                "reward": 0.0,
                "note": "/app/audit.wasm is not a regular file of at most 32 MiB",
            },
        )
        return 0
    work = tempfile.mkdtemp(prefix="sluice-")
    os.chmod(work, 0o755)
    module = os.path.join(work, "audit.wasm")
    shutil.copyfile(MODULE, module)
    os.chmod(module, 0o444)
    lanes = max(1, min(8, (os.cpu_count() or 2) - 1))
    try:
        rows = evaluate(spec, module, work, lanes)
        reward, family, _ = aggregate(spec, rows)
    except EvaluationError as e:
        write(None, {"evaluation_error": str(e)})
        print(f"evaluation error: {e}", file=sys.stderr)
        return 1
    write(reward, metrics_for(spec, rows, family, reward))
    print(f"reward {reward:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
