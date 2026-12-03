"""Checks a delivered Switchyard against the private lab programs and writes the reward.

1. The delivered folder is compared with the manifest written as the work ended. A file that did not arrive
   means the copy was lost: no reward is written, and the run counts as not checked.
2. The folder is copied, root-owned and read-only, to /work/app. One that holds a private marker scores 0.
3. Every program plays against a fresh service, in its own process, on one of four lanes. Each lane runs the
   service as its own user, on its own ports, and kills that user's processes between programs.
4. reward.txt holds R (scoring.py); metrics.json the shares per family and the result of every program.
"""

import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "verifier"))
import glab
import scoring

APP = os.environ.get("SWY_APP", "/app/switchyard")
MANIFEST = os.environ.get("SWY_MANIFEST", "/var/lib/swy/out/manifest.json")
PRIVATE = os.path.join(HERE, "private")
LOGS = os.environ.get("SWY_LOGS", "/logs/verifier")
WORK = os.environ.get("SWY_WORK", "/work")
LANES = int(os.environ.get("SWY_LANES", "4"))
USERS = None if os.environ.get("SWY_NO_USERS") else [f"swy{k}" for k in range(LANES)]
PORT_BASE = int(os.environ.get("SWY_PORT_BASE", "41000"))
SERVICE_PATH = os.environ.get("SWY_SERVICE_PATH", "/usr/local/bin:/usr/bin:/bin")
CAP = 75.0
PY = sys.executable


class Lost(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_transfer():
    """Returns the manifest's entries when the folder arrived whole, None when no folder was delivered."""
    if not os.path.isfile(MANIFEST):
        raise Lost("no manifest arrived")
    with open(MANIFEST, encoding="utf-8") as h:
        man = json.load(h)
    if man.get("refused") or not man.get("tree"):
        return None, man
    for e in man["entries"]:
        p = os.path.join(APP, e["path"])
        try:
            st = os.lstat(p)
        except OSError:
            raise Lost("missing after the copy: {}".format(e["path"]))
        if e["type"] == "dir" and not stat.S_ISDIR(st.st_mode):
            raise Lost("not a folder after the copy: {}".format(e["path"]))
        if e["type"] == "file" and (
            not stat.S_ISREG(st.st_mode)
            or st.st_size != e["size"]
            or sha256(p) != e["sha256"]
        ):
            raise Lost("changed in the copy: {}".format(e["path"]))
    return man["entries"], man


def stage(entries):
    """A root-owned, read-only copy with the modes the manifest recorded."""
    dst = os.path.join(WORK, "app")
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(dst)
    for e in sorted(entries, key=lambda x: x["path"].count("/")):
        p, q = os.path.join(APP, e["path"]), os.path.join(dst, e["path"])
        if e["type"] == "dir":
            os.makedirs(q, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(q), exist_ok=True)
            shutil.copyfile(p, q)
            os.chmod(q, 0o755 if e["mode"] & 0o111 else 0o644)
    for root, dirs, _ in os.walk(dst):
        for d in dirs:
            os.chmod(os.path.join(root, d), 0o755)
    os.chmod(dst, 0o755)
    os.chmod(WORK, 0o755)
    return dst


def canary_hits(app):
    path = os.path.join(PRIVATE, "canary.txt")
    with open(path, encoding="utf-8") as h:
        tokens = [x.strip().encode() for x in h if x.strip()]
    hits = []
    for root, _, files in os.walk(app):
        for f in files:
            p = os.path.join(root, f)
            with open(p, "rb") as h:
                data = h.read()
            for t in tokens:
                if t in data:
                    hits.append(os.path.relpath(p, app))
    return sorted(set(hits))


def stop_child(proc):
    """Stops a program's process (its own session): TERM, then KILL; a process already gone is fine."""
    for sig, wait in ((15, 10), (9, 10)):
        if proc.poll() is not None:
            break
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            break
        try:
            proc.communicate(timeout=wait)
            break
        except subprocess.TimeoutExpired:
            continue


def play(app, job_id, program, seed, lane, scratch):
    """Plays one program in a child process; None when the child left no result (counted as failed)."""
    ports = (
        PORT_BASE + lane * 10,
        PORT_BASE + lane * 10 + 1,
        PORT_BASE + lane * 10 + 2,
    )
    user = USERS[lane] if USERS else None
    for attempt in range(3):
        case_dir = os.path.join(scratch, f"{job_id}-{attempt}")
        job = os.path.join(scratch, f"{job_id}-{attempt}.job.json")
        out = os.path.join(scratch, f"{job_id}-{attempt}.out.json")
        with open(
            os.open(job, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
            "w",
            encoding="utf-8",
        ) as h:
            json.dump(
                {
                    "app": app,
                    "program": program,
                    "case_dir": case_dir,
                    "ports": ports,
                    "seed": seed,
                    "user": user,
                    "cap": CAP,
                    "path": SERVICE_PATH,
                },
                h,
            )
        glab.kill_user(user)
        proc = subprocess.Popen(
            [PY, "-I", "-B", os.path.join(HERE, "verifier", "play_case.py"), job, out],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            _, err = proc.communicate(timeout=CAP + 60)
        except subprocess.TimeoutExpired:
            stop_child(proc)
            err = b"the program's process outlived its cap"
        glab.kill_user(user)
        if os.path.isfile(out):
            with open(out, encoding="utf-8") as h:
                res = json.load(h)
            shutil.rmtree(case_dir, ignore_errors=True)
            return res, ""
        shutil.rmtree(case_dir, ignore_errors=True)
        if b"Address already in use" not in (err or b""):
            return None, (err or b"").decode("utf-8", "replace")[-400:]
    return None, "the lab's ports stayed busy"


def grade(app, cases, truth):
    scratch = os.path.join(WORK, "runs")
    # Lane users must pass through to their own case folders, but may not list or read anything here.
    os.makedirs(scratch, exist_ok=True)
    os.chmod(scratch, 0o711)
    jobs = [(c, s) for c in cases for s in sorted(c["programs"])]
    lanes = list(range(LANES))
    lock = threading.Lock()

    def go(job):
        c, s = job
        with lock:
            lane = lanes.pop()
        try:
            t0 = time.time()
            run, err = play(
                app,
                "{}-{}".format(c["id"], s),
                c["programs"][s],
                c["seeds"][s],
                lane,
                scratch,
            )
            if run is None:
                return c["id"], s, 0, "no result: " + err, round(time.time() - t0, 1)
            n, why = scoring.judge(c["family"], run, truth[c["id"]][s])
            return c["id"], s, n, why, run.get("wall_s")
        finally:
            with lock:
                lanes.append(lane)

    per = {}
    with cf.ThreadPoolExecutor(LANES) as ex:
        for cid, s, n, why, wall in ex.map(go, jobs):
            per.setdefault(cid, {})[s] = {"passed": n, "why": why[:600], "wall_s": wall}
    return per


def aggregate(cases, truth, per):
    passed, units = {}, {}
    rows = []
    for c in cases:
        f = c["family"]
        scheds = sorted(c["programs"])
        u = scoring.unit_count(f, truth[c["id"]][scheds[0]])
        if f in ("F1", "F2"):
            n = 1 if all(per[c["id"]][s]["passed"] == 1 for s in scheds) else 0
        else:
            n = per[c["id"]]["main"]["passed"]
        passed[f] = passed.get(f, 0) + n
        units[f] = units.get(f, 0) + u
        rows.append(
            {
                "case": c["id"],
                "family": f,
                "passed": n,
                "units": u,
                "why": "; ".join(
                    per[c["id"]][s]["why"] for s in scheds if per[c["id"]][s]["why"]
                )[:600],
            }
        )
    r, shares = scoring.reward(passed, units)
    return r, shares, units, rows


def write(r, metrics):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as h:
        json.dump(metrics, h, indent=1)
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="utf-8") as h:
        h.write(f"{r:.6f}\n")


def main():
    t0 = time.time()
    try:
        entries, man = check_transfer()
    except Lost as e:
        print(
            f"The delivered folder did not arrive whole: {e}. No reward is written.",
            flush=True,
        )
        return 1
    with open(os.path.join(PRIVATE, "cases.json"), encoding="utf-8") as h:
        cases = json.load(h)
    with open(os.path.join(PRIVATE, "truth.json"), encoding="utf-8") as h:
        truth = json.load(h)
    if entries is None:
        units = {}
        for c in cases:
            units[c["family"]] = units.get(c["family"], 0) + scoring.unit_count(
                c["family"], truth[c["id"]][min(c["programs"])]
            )
        write(
            0.0,
            {
                "reward": 0.0,
                "delivered": False,
                "refused": man.get("refused"),
                "units": units,
            },
        )
        print(
            "reward 0: no service folder was delivered (%s)"
            % (man.get("refused") or "absent"),
            flush=True,
        )
        return 0
    app = stage(entries)
    hits = canary_hits(app)
    per = grade(app, cases, truth)
    r, shares, units, rows = aggregate(cases, truth, per)
    metrics = {
        "reward": round(r, 6),
        "shares": {f: round(v, 6) for f, v in shares.items()},
        "units": units,
        "weights": scoring.WEIGHTS,
        "wall_s": round(time.time() - t0, 1),
        "cases": rows,
        "removed_in_sweep": man.get("removed", [])[:50],
    }
    if hits:
        metrics["reward_before_marker"] = metrics["reward"]
        metrics["marker_files"] = hits[:20]
        metrics["reward"] = r = 0.0
    write(r, metrics)
    print(
        f"reward {r:.6f}",
        json.dumps(metrics["shares"]),
        "wall {:.0f}s".format(metrics["wall_s"]),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
