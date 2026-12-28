"""The performance family: large models, each run by the gold and by the submission on this
machine, one at a time, and timed.

perf.py GOLD_BIN CANDIDATE_BIN OUT_DIR [--only NAME,...] [--gold-only]

A case passes when the submission's exit code is the gold's, every file the gold wrote matches
(compare.py) and its time is within LIMIT_FACTOR times the gold's plus LIMIT_SLACK seconds. The
gold runs twice and its faster time counts; a submission that is correct but over the limit gets
a second run, and its faster time counts. Writes OUT_DIR/perf.json: the family's share and each
case's times and checks. --gold-only times the gold alone (calibration).
"""

import argparse
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nonet
import safeio
from compare import compare
from perf_cases import CASES, inputs, source

LIMIT_FACTOR, LIMIT_SLACK, TIMEOUT = 3.0, 0.5, 120
MAX_STDERR_BYTES = 64 << 10  # 64 KiB cap prevents infinite-logging OOM
PERF_BUDGET = 1800  # 30 m candidate-execution budget inside PERF_TIMEOUT = 2400 s (600 s headroom)
PERF_WALL_CAP = 2100  # hard wall-clock safety cap inside PERF_TIMEOUT = 2400 s
DEADLINE = float("inf")
RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0
SUB_XAUTH = os.environ.get("OPENSCAD_SUB_XAUTH", "")
GOLD_DISPLAY = os.environ.get("OPENSCAD_GOLD_DISPLAY", os.environ.get("DISPLAY", ":7"))
GOLD_XAUTH = os.environ.get("OPENSCAD_GOLD_XAUTH", "")
# The submission runs in ROOT (its own folders) and reads INPUTS (root's, readable); the gold runs
# as root in GOLD_ROOT, which the submission cannot reach.
ROOT, INPUTS = "/tmp/perf", "/tmp/perf-in"
GOLD_ROOT = os.environ.get("PERF_GOLD_ROOT", "/var/lib/openscad-grade/perf-gold")


def env_for(home, display=None, xauth=None, tmpdir=None):
    e = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": home,
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "DISPLAY": display or os.environ.get("DISPLAY", ":7"),
    }
    if xauth:
        e["XAUTHORITY"] = xauth
    if tmpdir:
        e["TMPDIR"] = tmpdir
    return e


def timed(argv, cwd, env, timeout, user):
    kw = (
        {
            "user": RUN_AS,
            "group": RUN_AS,
            "extra_groups": [],
            "preexec_fn": nonet.install,
        }
        if user and RUN_AS
        else {"preexec_fn": nonet.install}
    )
    t = time.monotonic()
    err_buf = bytearray()
    proc = None
    sel = selectors.DefaultSelector()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            **kw,
        )
        assert proc.stderr is not None
        os.set_blocking(proc.stderr.fileno(), False)
        sel.register(proc.stderr, selectors.EVENT_READ)
        deadline = t + timeout
        timed_out = False
        while sel.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            for key, _ in sel.select(min(left, 0.2)):
                fd = key.fileobj.fileno()
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                rem = MAX_STDERR_BYTES - len(err_buf)
                if rem > 0:
                    err_buf.extend(chunk[:rem])
        if timed_out:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            rc = "timeout"
        else:
            left = max(0.1, deadline - time.monotonic())
            try:
                proc.wait(timeout=left)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                rc = "timeout"
        err = err_buf.decode("utf-8", errors="replace").strip()[:300]
    except OSError as e:
        rc = f"exec-error {e.errno}"
        err = str(e)[:300]
    finally:
        sel.close()
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
    return rc, time.monotonic() - t, err


def fresh(path, owner):
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    for sub in ("out", "home", "tmp"):
        os.makedirs(f"{path}/{sub}")
    if owner:
        for d in (path, f"{path}/out", f"{path}/home", f"{path}/tmp"):
            os.chown(d, owner, owner)
        os.chmod(path, 0o700)


def gold_run(gold, name, scad, args, outputs):
    """The gold's outputs and its best of two times; raises on failed or incomplete gold runs."""
    best, files, rc = None, {}, None
    for attempt in range(2):
        d = f"{GOLD_ROOT}/{name}"
        fresh(d, 0)
        argv = [gold, scad] + [a.replace("{OUT}", f"{d}/out") for a in args]
        rc, t, err = timed(
            argv,
            f"{d}/out",
            env_for(f"{d}/home", GOLD_DISPLAY, GOLD_XAUTH),
            TIMEOUT,
            user=False,
        )
        if rc != 0:
            raise RuntimeError(
                f"gold performance run {name} attempt {attempt + 1} failed (rc={rc}): {err}"
            )
        best = t if best is None else min(best, t)
        files = {}
        for f in os.listdir(f"{d}/out"):
            with open(f"{d}/out/{f}", "rb") as fh:
                files[f] = fh.read()
        missing = [f for f in outputs if f not in files or len(files[f]) == 0]
        if missing:
            raise RuntimeError(
                f"gold performance run {name} attempt {attempt + 1} missing/empty outputs: {missing}"
            )
    return rc, best, files


def cand_run(cand, name, scad, args, outputs, limit, attempt=0):
    d = f"{ROOT}/{name}-try{attempt}"
    fresh(d, RUN_AS)
    sub_xauth = ""
    if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
        sub_xauth = f"{d}/home/.Xauthority"
        shutil.copyfile(SUB_XAUTH, sub_xauth)
        os.chmod(sub_xauth, 0o600)
        if RUN_AS:
            os.chown(sub_xauth, RUN_AS, RUN_AS)
    argv = [cand, scad] + [a.replace("{OUT}", f"{d}/out") for a in args]
    rc, t, _err = timed(
        argv,
        f"{d}/out",
        env_for(f"{d}/home", xauth=sub_xauth, tmpdir=f"{d}/tmp"),
        min(TIMEOUT, limit * 2 + 5),
        user=True,
    )
    # Read only the declared outputs (never unbounded extra files written by the candidate).
    try:
        got = safeio.read_files([f"{d}/out/{n}" for n in outputs])
    except OSError:
        got = {}
    out_files = {n: got.get(f"{d}/out/{n}") for n in outputs}
    shutil.rmtree(d, ignore_errors=True)
    return rc, t, out_files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gold")
    ap.add_argument("candidate")
    ap.add_argument("out_dir")
    ap.add_argument("--only", default="")
    ap.add_argument("--gold-only", action="store_true")
    a = ap.parse_args()
    names = [n for n in CASES if not a.only or n in a.only.split(",")]
    os.makedirs(a.out_dir, exist_ok=True)
    for d in (
        ROOT,
        INPUTS,
    ):  # made here by root (verify.py removed them): not the submission's
        subprocess.run(["rm", "-rf", "--one-file-system", d], check=False)
        os.makedirs(d)
        os.chmod(d, 0o755)
    for n, b in inputs().items():
        with open(f"{INPUTS}/{n}", "wb") as fh:
            fh.write(b)
        os.chmod(f"{INPUTS}/{n}", 0o644)
    results, passed, unevaluated_budget_cases = {}, 0, 0
    cand_elapsed = 0.0
    compare_elapsed = 0.0
    t0 = time.time()
    global DEADLINE
    DEADLINE = t0 + PERF_WALL_CAP
    for name in names:
        _, _, args, outputs = CASES[name]
        if not a.gold_only and (cand_elapsed > PERF_BUDGET or time.time() > DEADLINE):
            unevaluated_budget_cases += 1
            results[name] = {
                "ok": False,
                "unevaluated": True,
                "checks": {
                    "budget": [False, "aggregate performance time budget exceeded"]
                },
            }
            print(name, "FAIL aggregate performance time budget exceeded", flush=True)
            continue
        scad = f"{INPUTS}/{name}.scad"
        with open(scad, "w") as fh:
            fh.write(source(name).replace("{IN}", INPUTS))
        os.chmod(scad, 0o644)
        g_rc, g_t, g_files = gold_run(a.gold, name, scad, args, outputs)
        if g_rc != 0 or any(f not in g_files or not g_files[f] for f in outputs):
            raise RuntimeError(
                f"gold performance run {name} invalid: rc={g_rc}, files={sorted(g_files)}"
            )
        limit = LIMIT_FACTOR * g_t + LIMIT_SLACK
        r = {"gold_rc": g_rc, "gold_seconds": round(g_t, 3), "limit": round(limit, 3)}
        if a.gold_only:
            r["gold_files"] = {f: len(b) for f, b in g_files.items()}
            results[name] = r
            print(name, json.dumps(r), flush=True)
            continue
        best, checks = None, {}
        for attempt in range(2):
            if attempt > 0 and RUN_AS:
                subprocess.run(["pkill", "-KILL", "-u", str(RUN_AS)], check=False)
                for base in ("/tmp", "/var/tmp", "/dev/shm"):
                    if os.path.isdir(base):
                        subprocess.run(
                            [
                                "find",
                                base,
                                "-mindepth",
                                "1",
                                "-xdev",
                                "-uid",
                                str(RUN_AS),
                                "-delete",
                            ],
                            check=False,
                        )
            rc, t, files = cand_run(
                a.candidate, name, scad, args, outputs, limit, attempt=attempt
            )
            cand_elapsed += t
            best = t if best is None else min(best, t)
            checks = {"rc": [str(rc) == str(g_rc), f"{rc} vs {g_rc}"]}
            t_cmp = time.monotonic()
            for f in outputs:
                ok, why = compare(f, g_files.get(f, b""), files.get(f))
                checks["file:" + f] = [bool(ok), str(why)[:300]]
            compare_elapsed += time.monotonic() - t_cmp
            correct = all(v[0] for v in checks.values())
            if not correct or best <= limit or rc == "timeout":
                break
        checks["time"] = [
            best <= limit,
            f"{best:.2f}s vs limit {limit:.2f}s (gold {g_t:.2f}s)",
        ]
        ok = all(v[0] for v in checks.values())
        passed += ok
        r |= {"ok": ok, "seconds": round(best, 3), "checks": checks}
        results[name] = r
        print(name, "ok" if ok else "FAIL", checks["time"][1], flush=True)
        subprocess.run(
            ["pkill", "-KILL", "-u", str(RUN_AS)], check=False
        ) if RUN_AS else None
    share = passed / len(names) if names else 0.0
    summary = {
        "family": "performance",
        "passed": passed,
        "total": len(names),
        "share": round(share, 4),
        "unevaluated_budget_cases": unevaluated_budget_cases,
        "seconds": round(time.time() - t0),
        "candidate_seconds": round(cand_elapsed, 2),
        "compare_seconds": round(compare_elapsed, 2),
        "cases": results,
    }
    with open(f"{a.out_dir}/perf.json", "w") as fh:
        json.dump(summary, fh, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "cases"}))


if __name__ == "__main__":
    main()
