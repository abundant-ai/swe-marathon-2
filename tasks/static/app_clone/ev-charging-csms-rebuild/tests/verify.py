"""Checks a delivered Switchyard against the private lab programs and writes the reward.

1. /logs/verifier is closed to every other user before anything of the delivered service runs: it keeps only
   the run's own output, and no lane user can create or change a file in it.
2. The delivered folder is compared with the manifest written as the work ended. A file that did not arrive
   means the copy was lost: no reward is written, and the run counts as not checked.
3. The folder is copied, root-owned and read-only, to /work/app. One that holds a private marker scores 0.
4. Every program plays against a fresh service, in its own process, on one of four lanes, in a fixed shuffled
   order. Each lane runs the service as its own user, on its own ports, in a case folder with a random name,
   and after every program ends that user's processes and removes its files from the shared temporary folders.
5. reward.txt and reward.json hold R (scoring.py); metrics.json the shares per family and every case's result.

Faults. Whatever the delivered service does inside a program (hangs, crashes, odd output, a full disk, too many
processes) costs that program's units only: its result is 0 with a note. No program starts after LAUNCH_BUDGET_S
seconds; the ones left count 0, so the reward is written well inside the checking time. A fault of the checking
machine itself (no manifest, private files unreadable, an error outside a program) writes no reward, so the run
counts as not checked rather than as a 0.
"""

import concurrent.futures as cf
import hashlib
import json
import os
import random
import secrets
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
PORT_BASE = os.environ.get("SWY_PORT_BASE")
SERVICE_PATH = os.environ.get("SWY_SERVICE_PATH", "/usr/local/bin:/usr/bin:/bin")
CAP = 150.0
LAUNCH_BUDGET_S = float(os.environ.get("SWY_LAUNCH_BUDGET_S", "6300"))
ORDER_SEED = 7400
OURS = {
    "reward.txt",
    "reward.json",
    "metrics.json",
    "test-stdout.txt",
    "test-stderr.txt",
}
SHARED_TMP = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/var/lock", "/dev/mqueue")
PY = sys.executable


class Lost(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------------------------- the output folder
def close_logs():
    """No one but root (or the folder's own owner) may write in LOGS or, when we run as root, above it; only our
    own files stay in it."""
    os.makedirs(LOGS, exist_ok=True)
    p = os.path.abspath(LOGS)
    while True:
        try:
            st = os.lstat(p)
            if stat.S_IMODE(st.st_mode) & 0o022:
                os.chmod(p, stat.S_IMODE(st.st_mode) & ~0o022)
        except OSError:
            pass
        if p == os.path.dirname(p) or os.geteuid() != 0:
            break
        p = os.path.dirname(p)
    clean_logs(keep_rewards=False)


def clean_logs(keep_rewards):
    """Removes every entry of LOGS that is not our own output; our files lose any write bit for others."""
    keep = OURS if keep_rewards else {"test-stdout.txt", "test-stderr.txt"}
    with os.scandir(LOGS) as it:
        entries = list(it)
    for e in entries:
        p = os.path.join(LOGS, e.name)
        st = os.lstat(p)
        if e.name in keep and stat.S_ISREG(st.st_mode):
            if stat.S_IMODE(st.st_mode) & 0o022:
                os.chmod(p, stat.S_IMODE(st.st_mode) & ~0o022)
            continue
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(p)
        else:
            os.unlink(p)


def put(name, text):
    """Writes LOGS/name through a fresh temporary name that cannot be a planted link, then renames it."""
    tmp = os.path.join(LOGS, f".{name}.{secrets.token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as h:
        h.write(text)
        h.flush()
        os.fsync(h.fileno())
    os.replace(tmp, os.path.join(LOGS, name))


def write(r, metrics):
    clean_logs(keep_rewards=False)
    put("metrics.json", json.dumps(metrics, indent=1))
    put("reward.txt", f"{r:.6f}\n")
    put("reward.json", json.dumps({"reward": round(r, 6)}))


# ----------------------------------------------------------------------------------------------- the delivered folder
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
            shutil.copyfile(p, q, follow_symlinks=False)
            os.chmod(q, 0o755 if e["mode"] & 0o111 else 0o644)
    for root, dirs, _ in os.walk(dst):
        for d in dirs:
            os.chmod(os.path.join(root, d), 0o755)
    os.chmod(dst, 0o755)
    os.chmod(WORK, 0o755)
    return dst


def marker_hits(app):
    """Files of the copy that hold a private marker, read in pieces that overlap by a marker's length."""
    path = os.path.join(PRIVATE, "marker.txt")
    with open(path, encoding="utf-8") as h:
        tokens = [x.strip().encode() for x in h if x.strip()]
    keep = max((len(t) for t in tokens), default=1)
    hits = []
    for root, _, files in os.walk(app):
        for f in files:
            p = os.path.join(root, f)
            tail = b""
            with open(p, "rb") as h:
                for chunk in iter(lambda: h.read(8 << 20), b""):
                    data = tail + chunk
                    if any(t in data for t in tokens):
                        hits.append(os.path.relpath(p, app))
                        break
                    tail = data[-keep:]
    return sorted(set(hits))


# ----------------------------------------------------------------------------------------------- lanes
def lane_ports(lane):
    """The lab's own default ports for lane 0 (9000, 8080, 7400), the next ones up for the other lanes."""
    if PORT_BASE:
        b = int(PORT_BASE) + lane * 10
        return (b, b + 1, b + 2)
    return (9000 + lane, 8080 + lane, 7400 + lane)


def lane_uid(user):
    if user is None:
        return None
    import pwd

    return pwd.getpwnam(user).pw_uid


def sweep_lane_files(uid):
    """Removes what a lane user left in the shared temporary folders (its case folder goes with the case)."""
    if uid is None:
        return
    for d in SHARED_TMP:
        try:
            st = os.lstat(d)
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        try:
            with os.scandir(d) as it:
                names = [e.name for e in it]
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            try:
                st = os.lstat(p)
                if st.st_uid != uid:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.unlink(p)
            except OSError:
                continue


def end_lane(user):
    glab.kill_user(user)
    sweep_lane_files(lane_uid(user))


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


def play(app, program, seed, lane, runs, jobs, deadline):
    """Plays one program in a child process; None when the child left no result (counted as failed)."""
    user = USERS[lane] if USERS else None
    err = b""
    for _ in range(3):
        if time.time() > deadline:
            return None, "not started: the checking time ran out"
        tag = secrets.token_hex(8)
        case_dir = os.path.join(runs, tag)
        job = os.path.join(jobs, tag + ".job.json")
        out = os.path.join(jobs, tag + ".out.json")
        with open(
            os.open(job, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
            "w",
            encoding="utf-8",
        ) as h:
            json.dump(
                {
                    "app": app,
                    "program": program,
                    "case_dir": case_dir,
                    "data_name": "switchyard-data-" + secrets.token_hex(4),
                    "ports": lane_ports(lane),
                    "seed": seed,
                    "user": user,
                    "cap": CAP,
                    "path": SERVICE_PATH,
                },
                h,
            )
        end_lane(user)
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
        end_lane(user)
        res = None
        if os.path.isfile(out):
            try:
                with open(out, encoding="utf-8") as h:
                    res = json.load(h)
            except (OSError, ValueError):
                res = None
        shutil.rmtree(case_dir, ignore_errors=True)
        for f in (job, out):
            try:
                os.unlink(f)
            except OSError:
                pass
        if res is not None:
            return res, ""
        if b"Address already in use" not in (err or b""):
            return None, (err or b"").decode("utf-8", "replace")[-400:]
    return None, "the lab's ports stayed busy"


def grade(app, cases, truth, t0):
    runs = os.path.join(WORK, "runs")
    jobs = os.path.join(WORK, "jobs")
    # Lane users must pass through to their own case folders, but may not list or read anything here; the job
    # files are root's alone.
    os.makedirs(runs, exist_ok=True)
    os.chmod(runs, 0o711)
    os.makedirs(jobs, exist_ok=True)
    os.chmod(jobs, 0o700)
    order = [(c, s) for c in cases for s in sorted(c["programs"])]
    random.Random(ORDER_SEED).shuffle(order)
    lanes = list(range(LANES))
    lock = threading.Lock()
    deadline = t0 + LAUNCH_BUDGET_S

    def go(job):
        c, s = job
        with lock:
            lane = lanes.pop()
        t1 = time.time()
        try:
            run, err = play(
                app, c["programs"][s], c["seeds"][s], lane, runs, jobs, deadline
            )
            if run is None:
                return c["id"], s, 0, "no result: " + err, round(time.time() - t1, 1)
            try:
                n, why = scoring.judge(c["family"], run, truth[c["id"]][s])
            except Exception as e:  # noqa: BLE001 (odd output from the service costs this program only)
                return (
                    c["id"],
                    s,
                    0,
                    "could not be judged: " + type(e).__name__,
                    run.get("wall_s"),
                )
            return c["id"], s, n, why, run.get("wall_s")
        except Exception as e:  # noqa: BLE001 (a full disk or a process limit reached by the service)
            return (
                c["id"],
                s,
                0,
                "the program could not be played: " + repr(e)[:200],
                round(time.time() - t1, 1),
            )
        finally:
            with lock:
                lanes.append(lane)

    per = {}
    with cf.ThreadPoolExecutor(LANES) as ex:
        for cid, s, n, why, wall in ex.map(go, order):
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
                "wall_s": {s: per[c["id"]][s]["wall_s"] for s in scheds},
                "why": "; ".join(
                    per[c["id"]][s]["why"] for s in scheds if per[c["id"]][s]["why"]
                )[:600],
            }
        )
    r, shares = scoring.reward(passed, units)
    return r, shares, units, rows


def reserve():
    """Room on the checking disk set aside now and given back just before the reward is written."""
    path = os.path.join(WORK, ".room")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, 64 << 20)
        finally:
            os.close(fd)
    except (OSError, AttributeError):
        pass
    return path


def main():
    t0 = time.time()
    close_logs()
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
    os.makedirs(WORK, exist_ok=True)
    room = reserve()
    app = stage(entries)
    hits = marker_hits(app)
    per = grade(app, cases, truth, t0)
    for user in USERS or []:
        end_lane(user)
    try:
        os.unlink(room)
    except OSError:
        pass
    r, shares, units, rows = aggregate(cases, truth, per)
    metrics = {
        "reward": round(r, 6),
        "shares": {f: round(v, 6) for f, v in shares.items()},
        "units": units,
        "weights": scoring.WEIGHTS,
        "wall_s": round(time.time() - t0, 1),
        "not_started": sum(
            1
            for x in per.values()
            for v in x.values()
            if v["why"].startswith("no result: not started")
        ),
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
