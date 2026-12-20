"""Rates /app/audit.wasm on the release set.

Each level runs once, in its own host process, under the release limits (fuel, linear memory,
tables, wall time), as an unprivileged user. The report is the last complete output line. Every
plan in it is replayed with the Sluice simulator. Per-unit values:

- solvable level, par p: the verdict `unsolvable` is worth -1; otherwise a valid plan of length
  p is worth 1, a valid plan of length L > p is worth partial * p / L, and no valid plan 0;
- unsolvable level: `unsolvable` is worth the unsolvable value; anything else 0;
- design variant pair: the value of its weaker level (or the mean of its two levels when the
  answers file says so);
- teaching check: `skippable` with a valid witness that avoids the feature is worth 1 when the
  feature is skippable; `needed` is worth 1 when it is needed and -1 when it is skippable; an
  unknown or missing answer, or a witness that fails, is worth 0.

`partial` (0.25 unless set), the unsolvable value (1 unless set) and the pair rule come from the
answers file with the family weights. Family value = max(0, mean over the family's fixed list of
units); reward = sum of weight * family value over the weights' total.

What the plugin can bring about is rated: a run that ends out of fuel or memory, in a trap, at
the output or wall-time limit, or killed by a signal, is rated on its last complete line (no
line, no answer). A module that cannot be compiled and started within the start limits (one
unit of fuel, START_LIMIT_S seconds, START_RSS_LIMIT of host memory, alone) gets nothing on
every level.

What the plugin cannot bring about publishes no reward, only metrics.json with the reason, so
the rating can be repeated: the checking machine failing to run a known-good module, the host
reporting its own error, the replay program failing, a delivered module that differs from the
collect-time receipt, any level left unstarted when the rating time is up, and any other fault
of this program. So does a valid plan shorter than the certified par, a valid plan on a level
certified unsolvable, or a valid witness for a feature certified as needed: those contradict
the answers, and every such case is listed with its plan for the answers to be re-examined.
"""

import concurrent.futures as cf
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any

PRIVATE = "/tests/private"
MODULE = "/app/audit.wasm"
RECEIPT = "/var/lib/sluice/receipt.json"
HOST = "/usr/local/lib/sluice/sluice-host"
REPLAY = "/usr/local/lib/sluice/sluice-replay"
SMOKE = "/usr/local/lib/sluice/smoke.wasm"
SMOKE_LINE = b'{"verdict":"unknown"}'
WORK_ROOT = "/srv/sluice-rating"
LOGS = "/logs/verifier"
RUN_USER = "sluicerun"
RUN_AS = {"user": RUN_USER, "group": RUN_USER, "extra_groups": []}
MODULE_LIMIT = 32 << 20
READ_LIMIT = 8 << 20
MEMORY_MIB = 64
# Wall time of one level's run, enforced by the host itself (the output so far is kept); the
# host process is killed only if it has not ended BACKSTOP_S later.
WALL_LIMIT_S = 120
BACKSTOP_S = 60
REPLAY_LIMIT_S = 30
# Rating time. The verifier's timeout_sec is 6,000 s. With LANES lanes, running every one of N
# levels to the wall limit takes ceil(N / 3) * 120 s (5,280 s for N up to 132), plus the smoke
# and start runs (at most 2 * (120 + 60) s, in practice under a second), so on a machine with
# LANES + 1 CPUs no level is ever left unstarted; if one is, the machine was too slow and no
# reward is published. No level starts after DEADLINE_S; one started then ends by
# 5,500 + 120 + 60 + 30 = 5,710 s.
DEADLINE_S = 5500
LANES = 3
# The module's own start, with one unit of fuel and alone, must end within START_LIMIT_S seconds
# and START_RSS_LIMIT bytes of host memory; otherwise it gets nothing on every level. Every run
# then needs at most that much for its compile plus its linear memory, tables and stack, so
# LANES runs fit in the verifier's 8 GiB.
START_LIMIT_S = 20
START_RSS_LIMIT = 1536 << 20
MAX_PLAN_MOVES = 100_000
MAX_INT_DIGITS = 40
PLAN_RE = re.compile(r"[udlr]*")


class EvaluationError(Exception):
    pass


def loads(text):
    """JSON with NaN and infinities refused and integers longer than MAX_INT_DIGITS read as 0,
    so a huge number anywhere on a line cannot void the rest of it."""
    return json.loads(
        text,
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)),
        parse_int=lambda s: int(s) if len(s) <= MAX_INT_DIGITS else 0,
    )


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
        obj = loads(line.decode("utf-8"))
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


def read_regular(path, limit=READ_LIMIT):
    """The bytes of a regular file (never through a link), None if it does not exist."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise EvaluationError(f"cannot open {path}: {e}") from e
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise EvaluationError(f"{path} is not a regular file")
        chunks, size = [], 0
        while size <= limit:
            b = os.read(fd, min(1 << 20, limit + 1 - size))
            if not b:
                break
            chunks.append(b)
            size += len(b)
        if size > limit:
            raise EvaluationError(f"{path} is larger than {limit} bytes")
        return b"".join(chunks)
    finally:
        os.close(fd)


_IDS = []


def run_ids():
    if not _IDS:
        import pwd

        pw = pwd.getpwnam(RUN_USER)
        _IDS.extend((pw.pw_uid, pw.pw_gid))
    return tuple(_IDS)


def spawn(args, stdin_path, cwd, timeout):
    """Runs one host process as the run user; returns (exit status, wall seconds, peak RSS in
    KiB, timed out). The level reaches it on a descriptor opened here."""
    with open(stdin_path, "rb") as fin:
        proc = subprocess.Popen(
            args,
            stdin=fin,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            env={"PATH": "/usr/bin:/bin"},
            **RUN_AS,
        )
    t0 = time.monotonic()
    timed_out = False
    while True:
        pid, status, ru = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            break
        if time.monotonic() - t0 > timeout:
            timed_out = True
            proc.kill()
            pid, status, ru = os.wait4(proc.pid, 0)
            break
        time.sleep(0.02)
    proc.returncode = os.waitstatus_to_exitcode(status)
    rss = ru.ru_maxrss if sys.platform.startswith("linux") else ru.ru_maxrss // 1024
    return proc.returncode, time.monotonic() - t0, rss, timed_out


def run_level(level, module, work, fuel=None):
    """One host process for one level; returns the run facts and the raw output bytes."""
    lane = tempfile.mkdtemp(prefix=level["id"] + "-", dir=work)
    try:
        if os.geteuid() == 0:
            os.chown(lane, *run_ids())
        os.chmod(lane, 0o700)
        out, st = os.path.join(lane, "out"), os.path.join(lane, "stats")
        code, secs, rss, timed_out = spawn(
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
            os.path.join(PRIVATE, level["file"]),
            lane,
            WALL_LIMIT_S + BACKSTOP_S,
        )
        facts = {"host_exit": code, "wall_s": round(secs, 3), "peak_rss_kib": rss}
        if timed_out:
            return dict(facts, status="host-unresponsive"), b""
        if code < 0:
            # killed by a signal: a module can bring this about (a compile that exhausts memory)
            return dict(facts, status="host-killed", signal=-code), b""
        raw = read_regular(st)
        if raw is None:
            raise EvaluationError(
                f"the plugin host left no record for {level['id']} (exit {code})"
            )
        try:
            stats = loads(raw.decode("utf-8", "replace"))
        except (ValueError, RecursionError) as e:
            raise EvaluationError(
                f"the plugin host's record for {level['id']} is not JSON: {raw[:200]!r}"
            ) from e
        if not isinstance(stats, dict):
            raise EvaluationError(
                f"the plugin host's record for {level['id']} is not an object"
            )
        if code != 0 or stats.get("status") == "host-error":
            raise EvaluationError(
                f"the plugin host failed on {level['id']} (exit {code}): {stats.get('message')}"
            )
        data = read_regular(out) or b""
        return dict(stats, **facts), data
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
        os.chmod(d, 0o700)
        pf = os.path.join(d, "plans")
        with open(pf, "w") as f:
            f.write("".join(p + "\n" for p in plans))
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


def rate_level(level, report, results, rules):
    """The level's own value, the value of each of its teaching checks, and any contradiction
    of the certified answers."""
    detail = {"id": level["id"], "verdict": report["verdict"]}
    contradictions = []
    plan_res = results.get("main")
    won = plan_res is not None and plan_res["won"]
    if level["verdict"] == "solvable":
        # a valid plan shorter than par contradicts the answers whatever the verdict says
        if won and plan_res["length"] < level["par"]:
            contradictions.append(
                {
                    "level": level["id"],
                    "kind": "plan shorter than par",
                    "par": level["par"],
                    "plan": report["plan"],
                }
            )
        if report["verdict"] == "unsolvable":
            value = -1.0
            detail["kind"] = "wrong-unsolvable"
        elif won:
            length = plan_res["length"]
            detail["length"] = length
            if length == level["par"]:
                value = 1.0
                detail["kind"] = "exact"
            elif length > level["par"]:
                value = rules["partial"] * level["par"] / length
                detail["kind"] = "longer"
            else:
                value = 0.0
                detail["kind"] = "shorter-than-par"
        else:
            value = 0.0
            detail["kind"] = "no-valid-plan"
    else:
        right = report["verdict"] == "unsolvable"
        value = rules["unsolvable"] if right else 0.0
        detail["kind"] = "right-unsolvable" if right else "missed-unsolvable"
        if won:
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


def machine_cpus():
    """CPUs this container may use: its cgroup quota when one is set, else its affinity."""
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            quota, period = f.read().split()
        if quota != "max":
            return max(1, int(quota) // int(period))
    except (OSError, ValueError):
        pass
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def start_runs(level, module, work):
    """The smoke run of a known-good module (any failure is the checking machine's), then the
    module's own start with one unit of fuel, alone. Returns the start facts, whether the module
    started within the start limits, and the lanes."""
    smoke = os.path.join(work, "smoke.wasm")
    shutil.copyfile(SMOKE, smoke)
    os.chmod(smoke, 0o444)
    stats, data = run_level(level, smoke, work)
    if (
        stats.get("status") != "exited"
        or stats.get("exit_code") != 0
        or last_complete_line(data) != SMOKE_LINE
    ):
        shown = {k: stats.get(k) for k in ("status", "exit_code", "message", "signal")}
        raise EvaluationError(
            f"the checking machine could not run a known-good module: {shown}"
        )
    first, _ = run_level(level, module, work, fuel=1)
    start = {
        k: first[k]
        for k in (
            "status",
            "wall_s",
            "peak_rss_kib",
            "elapsed_wall_ms",
            "message",
            "signal",
        )
        if k in first
    }
    runnable = (
        first.get("status") not in ("host-killed", "wall-limit", "host-unresponsive")
        and (first.get("wall_s") or 0.0) <= START_LIMIT_S
        and (first.get("peak_rss_kib") or 0) << 10 <= START_RSS_LIMIT
    )
    lanes = max(1, min(LANES, machine_cpus() - 1))
    return start, runnable, lanes


def evaluate(spec, module, work, started):
    levels = spec["levels"]
    rules = {
        "partial": spec.get("partial", 0.25),
        "unsolvable": spec.get("unsolvable_value", 1.0),
    }
    start, runnable, lanes = start_runs(levels[0], module, work)

    def one(level):
        if not runnable:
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
        value, checks, detail, contra = rate_level(level, report, results, rules)
        for k in (
            "status",
            "exit_code",
            "host_exit",
            "fuel_used",
            "memory_bytes",
            "elapsed_wall_ms",
            "wall_s",
            "peak_rss_kib",
            "signal",
        ):
            if k in stats:
                detail[k] = stats[k]
        detail["out_sha256"] = hashlib.sha256(data).hexdigest()
        if problem:
            detail["report_problem"] = problem
        return level, value, checks, detail, contra

    with cf.ThreadPoolExecutor(max_workers=lanes) as pool:
        rows = list(pool.map(one, levels))
    not_run = sum(1 for row in rows if row[3].get("status") == "not-run")
    if not_run:
        raise EvaluationError(
            f"{not_run} levels were not started before {DEADLINE_S} s with {lanes} lanes: "
            "the checking machine was too slow"
        )
    return rows, {"start": start, "runnable": runnable, "lanes": lanes}


def family_units(spec: dict, by_level: dict, weaker: bool) -> dict[str, list]:
    """Collect the fixed scoring units in release order. A pair contributes one value.

    The caller supplies each board's result and teaching-check map. The same grouping
    serves exact pass counts and signed partial-credit values. A bad denominator is
    an evaluation error.
    """
    units = {f: [] for f in spec["weights"]}
    for lv in spec["levels"]:
        if lv["family"] in ("T1", "T2", "T3", "T4"):
            units[lv["family"]].append(by_level[lv["id"]][0])
        for label in sorted(lv["features"]):
            units["K"].append(by_level[lv["id"]][1][label])
    for pair in spec["pairs"]:
        a, b = pair["members"]
        va, vb = by_level[a][0], by_level[b][0]
        units["V"].append(min(va, vb) if weaker else (va + vb) / 2.0)
    for fam, n in spec["units"].items():
        if n == 0 or len(units[fam]) != n:
            raise EvaluationError(
                f"family {fam} has {len(units[fam])} units, expected {n}"
            )
    return units


def aggregate(spec: dict, rows: list) -> tuple[float, dict[str, float]]:
    """Return the release-weighted reward and floored family values for evaluated rows."""
    by_level = {lv["id"]: (value, checks) for lv, value, checks, _, _ in rows}
    units = family_units(spec, by_level, spec.get("pair_value", "weaker") == "weaker")
    family = {f: max(0.0, sum(v) / len(v)) for f, v in units.items()}
    total_w = sum(spec["weights"].values())
    reward = sum(spec["weights"][f] * family[f] for f in family) / total_w
    return reward, family


def raw_score(spec: dict, rows: list | None, status: str) -> dict[str, Any]:
    """Count exact answers before weights, penalties, partial credit or family floors.

    Args:
        spec: The frozen release, including family sizes, pairs and question labels.
        rows: Complete evaluated rows, or None for a confirmed submission failure
            before any board ran. Infrastructure failures never call this function.
        status: The evaluation outcome to record alongside attempts and denominators.

    Returns:
        Aggregate counts, signed family sums and the final formula's parameters.
        Each pair passes only when both members are exact, including in mean-pair releases.
    """
    pair_rule = spec.get("pair_value", "weaker")
    if rows is None:
        values = {
            lv["id"]: (0, dict.fromkeys(lv["features"], 0)) for lv in spec["levels"]
        }
        exact = values
        attempted = 0
    else:
        values = {lv["id"]: (value, checks) for lv, value, checks, _, _ in rows}
        exact = {
            lv["id"]: (
                detail["kind"] in ("exact", "right-unsolvable"),
                {key: result == 1 for key, result in checks.items()},
            )
            for lv, _, checks, detail, _ in rows
        }
        attempted = sum(
            detail["status"] != "module-unrunnable" for _, _, _, detail, _ in rows
        )
    raw_units = family_units(spec, exact, weaker=True)
    signed_units = family_units(spec, values, weaker=pair_rule == "weaker")
    components = {
        name: {
            "passed": sum(raw_units[name]),
            "total": len(raw_units[name]),
            "signed_value_sum": sum(signed_units[name]),
        }
        for name in spec["weights"]
    }
    passed = sum(c["passed"] for c in components.values())
    total = sum(c["total"] for c in components.values())
    return {
        "score_raw": passed / total,
        "passed": passed,
        "total": total,
        "components": components,
        "boards": {
            "passed": sum(won for won, _ in exact.values()),
            "attempted": attempted,
            "total": len(spec["levels"]),
        },
        "status": status,
        "reward_formula": {
            "name": "weighted-floored-family-mean",
            "version": 1,
            "weights": spec["weights"],
            "pair_value": pair_rule,
            "partial": spec.get("partial", 0.25),
            "unsolvable_value": spec.get("unsolvable_value", 1.0),
        },
    }


def metrics_for(spec, rows, family, reward, elapsed, run_info, transfer):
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
        "reward": reward,
        "family_values": family,
        "weights": spec["weights"],
        "units": spec["units"],
        "outcomes_by_family": kinds,
        "exact_par_share": {
            f: (round(a / b, 4) if b else None) for f, (a, b) in exact.items()
        },
        "run_status": statuses,
        "fuel": fuel_bins,
        "seconds": round(elapsed, 1),
        "run": run_info,
        "transfer": transfer,
        "levels": details,
    }


def clear_scores(directory: int) -> None:
    """Remove published score files in the already opened trusted output directory."""
    failure = None
    for name in ("score_raw.json", "reward.txt", "reward.json"):
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
        except OSError as error:
            failure = error
    if failure is not None:
        raise failure


def publish(directory: int, name: str, text: str) -> None:
    """Replace one result with complete UTF-8 text under the bound output directory."""
    tmp = ".sluice-" + secrets.token_hex(16)
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(tmp, dir_fd=directory)
        except FileNotFoundError:
            pass


def check_transfer() -> tuple[dict, bytes | None]:
    """Verify the collect receipt and return the exact module bytes it authenticated.

    A matched negative receipt returns None. Missing or inconsistent evidence raises an
    evaluation error. Returning the bytes avoids grading a different, later read of MODULE.
    """
    raw = read_regular(RECEIPT, 1 << 20)
    if raw is None:
        raise EvaluationError(
            "the collect receipt is missing; artifact transfer is unverified"
        )
    try:
        receipt = loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise EvaluationError(f"the collect receipt is not JSON: {raw[:200]!r}") from e
    if not isinstance(receipt, dict) or not isinstance(receipt.get("delivered"), bool):
        raise EvaluationError("the collect receipt has no delivered field")
    remaining = receipt.get("user_processes_left")
    if type(remaining) is not int or remaining != 0:
        raise EvaluationError("the collect receipt does not confirm process quiescence")
    data = read_regular(MODULE, MODULE_LIMIT)
    if receipt["delivered"]:
        if data is None:
            raise EvaluationError(
                "the receipt lists a delivered module, but none arrived"
            )
        digest = hashlib.sha256(data).hexdigest()
        if (
            type(receipt.get("bytes")) is not int
            or not data
            or len(data) != receipt["bytes"]
            or digest != receipt.get("sha256")
        ):
            raise EvaluationError(
                "the module that arrived differs from the one delivered"
            )
    elif data is not None:
        raise EvaluationError(
            "a module arrived, but the receipt lists none as delivered"
        )
    shown = {
        k: receipt.get(k) for k in ("moved_aside", "user_processes_left", "kill_rounds")
    }
    return dict(shown, receipt="matched", delivered=receipt["delivered"]), data


def rate(started: float) -> tuple[float | None, dict, dict | None]:
    """Return reward, metrics and raw counts for one run, or only diagnostics on a contradiction."""
    with open(os.path.join(PRIVATE, "gold.json")) as f:
        spec = json.load(f)
    transfer, data = check_transfer()
    if data is None:
        metrics = {
            "reward": 0.0,
            "note": "no /app/audit.wasm was delivered",
            "transfer": transfer,
        }
        return 0.0, metrics, raw_score(spec, None, "no-module-delivered")
    if not os.path.isdir(WORK_ROOT):
        raise EvaluationError(f"the work root {WORK_ROOT} is missing")
    work = tempfile.mkdtemp(prefix="run-", dir=WORK_ROOT)
    try:
        os.chmod(work, 0o755)
        module = os.path.join(work, "audit.wasm")
        with open(module, "wb") as f:
            f.write(data)
        del data
        os.chmod(module, 0o444)
        rows, run_info = evaluate(spec, module, work, started)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    contradictions = [c for row in rows for c in row[4]]
    if contradictions:
        return (
            None,
            {
                "evaluation_error": "the plugin's plans contradict certified answers",
                "contradictions": contradictions,
                "run": run_info,
            },
            None,
        )
    reward, family = aggregate(spec, rows)
    elapsed = time.monotonic() - started
    metrics = metrics_for(spec, rows, family, reward, elapsed, run_info, transfer)
    status = "evaluated" if run_info["runnable"] else "module-unrunnable"
    return reward, metrics, raw_score(spec, rows, status)


def open_logs() -> int:
    """Open the output directory relative to its no-follow parent. Return an owned descriptor."""
    parent_name, name = os.path.split(LOGS)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(parent_name, flags)
    directory = None
    try:
        parent_stat = os.fstat(parent)
        if parent_stat.st_uid not in (0, os.geteuid()) or (
            parent_stat.st_mode & 0o022 and not parent_stat.st_mode & stat.S_ISVTX
        ):
            raise EvaluationError(
                "the output directory's parent permits untrusted renames"
            )
        try:
            os.mkdir(name, mode=0o755, dir_fd=parent)
        except FileExistsError:
            pass
        directory = os.open(name, flags, dir_fd=parent)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.geteuid():
                raise EvaluationError("the verifier must own the output directory")
            if info.st_mode & 0o022:
                clear_scores(directory)
                raise EvaluationError("the output directory is writable by other users")
        except BaseException:
            os.close(directory)
            directory = None
            raise
    finally:
        try:
            os.close(parent)
        except BaseException:
            if directory is not None:
                try:
                    clear_scores(directory)
                finally:
                    os.close(directory)
            raise
    return directory


def main() -> int:
    """Publish metrics and the two scores after a complete evaluation. The reward appears last.

    All removals and replacements use the same directory descriptor, including rollback on
    a catchable interruption. Invalid evaluations retain only their diagnostics.
    """
    directory = open_logs()
    identity = os.fstat(directory)
    try:
        clear_scores(directory)
        success = False
        try:
            reward, metrics, raw = rate(time.monotonic())
            publish(
                directory,
                "metrics.json",
                json.dumps(metrics, indent=1, sort_keys=True) + "\n",
            )
            if reward is None:
                print(
                    f"evaluation error: {metrics['evaluation_error']}", file=sys.stderr
                )
                return 1
            if raw is None:
                raise EvaluationError(
                    "the raw score is missing from a completed evaluation"
                )
            publish(
                directory,
                "score_raw.json",
                json.dumps(raw, indent=1, sort_keys=True) + "\n",
            )
            publish(directory, "reward.txt", repr(float(reward)) + "\n")
            if not os.path.samestat(identity, os.stat(LOGS, follow_symlinks=False)):
                raise EvaluationError("the output directory changed during scoring")
            print(f"reward {reward!r}", flush=True)
            success = True
            return 0
        except Exception as e:  # noqa: BLE001 - Record any evaluator fault and invalidate both scores.
            error = f"{type(e).__name__}: {e}"
            clear_scores(directory)
            publish(
                directory,
                "metrics.json",
                json.dumps({"evaluation_error": error}) + "\n",
            )
            print(f"evaluation error: {error}", file=sys.stderr)
            return 1
        finally:
            if not success:
                clear_scores(directory)
    finally:
        try:
            os.close(directory)
        except BaseException:
            # close may already have consumed the descriptor. Only roll back through
            # a freshly verified handle to the same directory, never a replacement.
            rollback = open_logs()
            try:
                if os.path.samestat(identity, os.fstat(rollback)):
                    clear_scores(rollback)
            finally:
                os.close(rollback)
            raise


if __name__ == "__main__":
    sys.exit(main())
