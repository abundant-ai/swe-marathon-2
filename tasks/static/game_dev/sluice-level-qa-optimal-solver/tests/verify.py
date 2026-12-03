"""Rates /app/audit.wasm on the release set.

Each level runs once, in its own host process, under the release limits (fuel, linear memory,
wall time), as an unprivileged user. The report is the last complete output line. Every plan in
it is replayed with the Sluice simulator. Per-unit values (the instruction states them):

- solvable level, par p: a valid plan of length p is worth 1; a valid plan of length L > p is
  worth 0.25 * p / L; the verdict `unsolvable` is worth -1; anything else 0;
- unsolvable level: `unsolvable` is worth 1; anything else 0;
- design variant pair: the mean of its two levels;
- teaching check: `skippable` with a valid witness that avoids the feature is worth 1 when the
  feature is skippable; `needed` is worth 1 when it is needed and -1 when it is skippable; an
  unknown or missing answer, or a witness that fails, is worth 0.

Family value = max(0, mean over the family's fixed list of units); reward = sum of
weight * family value over the weights' total.

A run that ends in any way the plugin can cause (out of fuel or memory, a trap, the wall-time
limit) is rated on its last complete line like any other; a host process killed by a signal, or
one that does not end after the wall-time limit, and a module that does not load leave that
level's units at 0. A fault of the checking machine itself (the host reporting its own error, the replay
program failing) publishes no reward, and so does a valid plan shorter than the certified par or
a valid witness for a feature certified as needed: those contradict the answers, so every such
case is listed in metrics.json with its plan for the answers to be re-examined.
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
import time

PRIVATE = "/tests/private"
MODULE = "/app/audit.wasm"
HOST = "/usr/local/lib/sluice/sluice-host"
REPLAY = "/usr/local/lib/sluice/sluice-replay"
LOGS = "/logs/verifier"
RUN_USER = "sluicerun"
RUN_GROUP = "sluicerun"
MODULE_LIMIT = 32 << 20
MEMORY_MIB = 256
# Wall time of one level's run, enforced by the host itself (the output so far is kept). Fuel
# bounds every run long before this (bulk memory instructions and random_get are charged per
# byte); it is a safety net. The process is killed only if the host itself has not ended
# BACKSTOP_S later.
WALL_LIMIT_S = 120
BACKSTOP_S = 60
# No level starts after this many seconds, so the rating always finishes inside its own limit;
# a level not started counts as a run that produced nothing.
DEADLINE_S = 2700
REPLAY_LIMIT_S = 300
MAX_PLAN_MOVES = 100_000
PLAN_RE = re.compile(r"[udlr]*")


class EvaluationError(Exception):
    pass


def plan_or_none(p):
    """A plan string, or None when it is not a plan (other characters, or too long)."""
    if isinstance(p, str) and len(p) <= MAX_PLAN_MOVES and PLAN_RE.fullmatch(p):
        return p
    return None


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
    out["plan"] = plan_or_none(obj.get("plan"))
    feats = obj.get("features")
    if isinstance(feats, dict):
        for label in labels:
            f = feats.get(label)
            if not isinstance(f, dict):
                continue
            a = f.get("answer")
            if a not in ("needed", "skippable", "unknown"):
                continue
            out["features"][label] = {"answer": a, "plan": plan_or_none(f.get("plan"))}
    return out, None


def run_level(level, module, work, fuel=None):
    """One host process for one level; returns the run facts and the raw output bytes."""
    lane = tempfile.mkdtemp(prefix=level["id"] + "-", dir=work)
    try:
        os.chmod(lane, 0o777)
        out, st = os.path.join(lane, "out"), os.path.join(lane, "stats")
        with open(os.path.join(PRIVATE, level["file"]), "rb") as f:
            text = f.read()
        try:
            proc = subprocess.run(
                [
                    HOST,
                    "--fuel",
                    str(fuel or level["fuel"]),
                    "--memory-mib",
                    str(MEMORY_MIB),
                    "--wall-seconds",
                    str(WALL_LIMIT_S),
                    "--out",
                    out,
                    "--stats",
                    st,
                    module,
                ],
                input=text,
                capture_output=True,
                timeout=WALL_LIMIT_S + BACKSTOP_S,
                check=False,
                user=RUN_USER,
                group=RUN_GROUP,
                extra_groups=[],
                cwd=lane,
                env={"PATH": "/usr/bin:/bin"},
            )
        except subprocess.TimeoutExpired:
            return {"status": "host-unresponsive"}, b""
        if proc.returncode < 0:
            # killed by a signal: a module can bring this about (a compile that exhausts memory)
            return {"status": "host-killed", "signal": -proc.returncode}, b""
        try:
            with open(st) as f:
                stats = json.load(f)
        except (OSError, ValueError) as e:
            raise EvaluationError(
                f"the plugin host left no record for {level['id']} "
                f"(exit {proc.returncode}): {e}; {proc.stderr[-400:]!r}"
            ) from e
        if proc.returncode != 0 or stats.get("status") == "host-error":
            raise EvaluationError(
                f"the plugin host failed on {level['id']} (exit {proc.returncode}): "
                f"{stats.get('message')}"
            )
        try:
            with open(out, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            data = b""
        return stats, data
    finally:
        shutil.rmtree(lane, ignore_errors=True)


def replay(level, plans, work):
    """Replays plans with the simulator; one result per plan."""
    if not plans:
        return []
    for p in plans:
        if plan_or_none(p) is None:
            raise EvaluationError(
                f"an unchecked plan reached the replay on {level['id']}"
            )
    d = tempfile.mkdtemp(prefix="replay-", dir=work)
    try:
        os.chmod(d, 0o755)
        pf = os.path.join(d, "plans")
        with open(pf, "w") as f:
            f.write("".join(p + "\n" for p in plans))
        os.chmod(pf, 0o644)
        try:
            proc = subprocess.run(
                [REPLAY, os.path.join(PRIVATE, level["file"]), "--plans", pf],
                capture_output=True,
                text=True,
                timeout=REPLAY_LIMIT_S,
                check=False,
            )
        except subprocess.TimeoutExpired as e:
            raise EvaluationError(f"the replay timed out on {level['id']}") from e
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if proc.returncode != 0:
        raise EvaluationError(f"replay failed on {level['id']}: {proc.stderr[-400:]}")
    try:
        rows = [json.loads(x) for x in proc.stdout.splitlines()]
    except ValueError as e:
        raise EvaluationError(f"the replay output is not JSON on {level['id']}") from e
    if len(rows) != len(plans):
        raise EvaluationError(
            f"replay returned {len(rows)} rows for {len(plans)} plans on {level['id']}"
        )
    return rows


def rate_level(level, report, results):
    """The level's own value, the value of each of its teaching checks, and any contradiction
    of the certified answers."""
    detail = {"id": level["id"], "verdict": report["verdict"]}
    contradictions = []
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
                value = 0.0
                detail["kind"] = "shorter-than-par"
                contradictions.append(
                    {
                        "level": level["id"],
                        "kind": "plan shorter than par",
                        "par": level["par"],
                        "plan": report["plan"],
                    }
                )
        else:
            value = 0.0
            detail["kind"] = "no-valid-plan"
    else:
        value = 1.0 if report["verdict"] == "unsolvable" else 0.0
        detail["kind"] = "right-unsolvable" if value else "missed-unsolvable"
        plan_res = results.get("main")
        if plan_res is not None and plan_res["won"]:
            contradictions.append(
                {
                    "level": level["id"],
                    "kind": "valid plan on a level certified unsolvable",
                    "plan": report["plan"],
                }
            )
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
                contradictions.append(
                    {
                        "level": level["id"],
                        "kind": "valid witness for a feature certified as needed",
                        "feature": label,
                        "plan": ans["plan"],
                    }
                )
                good = False
            checks[label] = 1.0 if good else 0.0
    detail["value"] = value
    detail["checks"] = checks
    return value, checks, detail, contradictions


def evaluate(spec, module, work, lanes, started):
    levels = spec["levels"]
    # One run with a single unit of fuel compiles and starts the module alone first: a module
    # whose compilation cannot finish inside the limits gets nothing on every level, without
    # being compiled in several lanes at once.
    first, _ = run_level(levels[0], module, work, fuel=1)
    unrunnable = first.get("status") in (
        "host-killed",
        "wall-limit",
        "host-unresponsive",
    )

    def one(level):
        if unrunnable:
            stats, data = {"status": "module-unrunnable"}, b""
        elif time.monotonic() - started > DEADLINE_S:
            stats, data = {"status": "not-run"}, b""
        else:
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
        value, checks, detail, contra = rate_level(level, report, results)
        detail["status"] = stats.get("status")
        detail["fuel_used"] = stats.get("fuel_used")
        if "signal" in stats:
            detail["signal"] = stats["signal"]
        if problem:
            detail["report_problem"] = problem
        return level, value, checks, detail, contra

    with cf.ThreadPoolExecutor(max_workers=lanes) as pool:
        rows = list(pool.map(one, levels))
    return rows


def aggregate(spec, rows):
    by_level = {lv["id"]: (value, checks) for lv, value, checks, _, _ in rows}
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
    return reward, family


def metrics_for(spec, rows, family, reward, elapsed):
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
    statuses = {}
    details = []
    for lv, _value, _checks, detail, _contra in rows:
        fam = lv["family"]
        kinds.setdefault(fam, {}).setdefault(detail["kind"], 0)
        kinds[fam][detail["kind"]] += 1
        if lv["verdict"] == "solvable":
            exact[fam][1] += 1
            exact[fam][0] += detail["kind"] == "exact"
        st, used = detail.get("status"), detail.get("fuel_used") or 0
        statuses[st] = statuses.get(st, 0) + 1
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
    return {
        "reward": round(reward, 6),
        "family_values": {f: round(v, 6) for f, v in family.items()},
        "weights": spec["weights"],
        "units": spec["units"],
        "outcomes_by_family": kinds,
        "exact_par_share": {
            f: (round(a / b, 4) if b else None) for f, (a, b) in exact.items()
        },
        "run_status": statuses,
        "fuel": fuel_bins,
        "seconds": round(elapsed, 1),
        "levels": details,
    }


def write(reward, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    if reward is not None:
        with open(os.path.join(LOGS, "reward.txt"), "w") as f:
            f.write(f"{reward:.6f}\n")


def main():
    started = time.monotonic()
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
                "note": "/app/audit.wasm is not a non-empty regular file of at most 32 MiB",
            },
        )
        return 0
    work = tempfile.mkdtemp(prefix="sluice-")
    os.chmod(work, 0o755)
    module = os.path.join(work, "audit.wasm")
    shutil.copyfile(MODULE, module)
    os.chmod(module, 0o444)
    lanes = max(1, min(7, (os.cpu_count() or 2) - 1))
    try:
        rows = evaluate(spec, module, work, lanes, started)
        contradictions = [c for row in rows for c in row[4]]
        if contradictions:
            write(
                None,
                {
                    "evaluation_error": "the plugin's plans contradict certified answers",
                    "contradictions": contradictions,
                },
            )
            print(
                f"evaluation error: {len(contradictions)} contradictions of the answers",
                file=sys.stderr,
            )
            return 1
        reward, family = aggregate(spec, rows)
    except EvaluationError as e:
        write(None, {"evaluation_error": str(e)})
        print(f"evaluation error: {e}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    write(reward, metrics_for(spec, rows, family, reward, time.monotonic() - started))
    print(f"reward {reward:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
