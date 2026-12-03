"""Check /app/rebuild/flow against the results Flow 0.343.0's release build gave on the checked pairs.

1. The delivered folder is compared with the record made where it was produced
   (/var/lib/rebuild-pack/out/manifest.json): every listed file must have arrived with its size and
   digest, and its mode and modification time are restored from the record. A folder that does
   not match its record was not delivered whole, so no result is written. A folder the record
   refuses (over 500 MB or 100,000 entries, or not a folder) scores 0.
2. Each project of each pair is written to a new folder and checked with
   `/app/rebuild/flow full-check --json ROOT` by one of three unprivileged users that own nothing
   else, with a new home and temporary folder that only that user can read. Up to three projects
   run at once. A run is stopped after 10 seconds (plus 2 of grace), once that user's processes
   hold over 2 GB of memory together (flowcheck.usage), or when the disk is nearly full. After
   each project every process of that user is ended and every file it left in the shared
   temporary folders is removed.
3. The projects run in rounds: first every clean project, then the counterparts, where two
   counterparts written from the same clean project are in different rounds. Between rounds every
   process of the three users is ended, every file they left anywhere they can write is removed,
   and the System V IPC objects are removed, so nothing one project saw reaches a later round.
4. A project matches when its signature (flowcheck.signature) equals the recorded one. A pair
   counts when both of its projects match. A project that could not be run, was stopped, or was
   not reached before the checking time ran out does not match. Each area scores (pairs that
   count / its pairs), and the reward is the sum of the areas' points times their scores, over
   100.

Writes /logs/verifier/metrics.json and then /logs/verifier/reward.txt. A fault of this checking
program itself writes metrics.json with the fault and no reward.
"""

import hashlib
import json
import os
import pwd
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck import project, rules, usage
from flowcheck.signature import describe, signature

REBUILD = "/app/rebuild"
PROGRAM = os.path.join(REBUILD, "flow")
MANIFEST = "/var/lib/rebuild-pack/out/manifest.json"
GOLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "private", "gold.json")
LOGS = "/logs/verifier"
RUN_ROOT = "/var/tmp/flowcheck"
RUNNERS = ["fc-run1", "fc-run2", "fc-run3"]
SHARED_DIRS = ["/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue", "/logs"]
IPCRM = "/usr/bin/ipcrm"
LIMIT_SECONDS = 10.0
GRACE_SECONDS = 2.0
MEMORY_BYTES = 2 << 30
POLL_SECONDS = 0.05
OUTPUT_BYTES = 16 << 20
PROCESSES = 512
DISK_FLOOR = 2 << 30
DEADLINE_SECONDS = 5300.0
END_SECONDS = 30.0
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
SHOWN_MISMATCHES = 60


class NotDelivered(Exception):
    """The folder that arrived is not the folder that was recorded where it was produced."""


class UserStuck(Exception):
    """Processes of a runner user outlived every attempt to end them."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_tree():
    """(usable, note). Raises NotDelivered when the folder did not arrive as recorded."""
    try:
        with open(MANIFEST, encoding="utf-8") as h:
            man = json.load(h)
    except (OSError, ValueError) as e:
        raise NotDelivered(f"no readable record of the delivered folder: {e}")
    if man.get("refused"):
        return False, "the folder was not copied: {}".format(man["refused"])
    if not os.path.isdir(REBUILD) or os.path.islink(REBUILD):
        if man.get("entries"):
            raise NotDelivered(f"{REBUILD} did not arrive")
        return False, "nothing was delivered"
    listed = set()
    for e in man.get("entries", []):
        rel = e["path"]
        listed.add(rel)
        path = os.path.join(REBUILD, rel)
        try:
            st = os.lstat(path)
        except OSError:
            raise NotDelivered(f"{rel} did not arrive")
        if e["type"] == "dir":
            if not stat.S_ISDIR(st.st_mode):
                raise NotDelivered(f"{rel} arrived as something other than a folder")
        elif e["type"] == "link":
            if not stat.S_ISLNK(st.st_mode) or os.readlink(path) != e["target"]:
                raise NotDelivered(f"{rel} arrived as something other than its link")
        else:
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size != e["size"]
                or sha256_file(path) != e["sha256"]
            ):
                raise NotDelivered(f"{rel} arrived changed")
    for dirpath, dirnames, filenames in os.walk(REBUILD, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, REBUILD)
            if rel not in listed:
                if os.path.isdir(full) and not os.path.islink(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.unlink(full)
    os.chown(REBUILD, 0, 0)
    os.chmod(REBUILD, 0o755)
    for e in man.get("entries", []):
        path = os.path.join(REBUILD, e["path"])
        os.lchown(path, 0, 0)
        if e["type"] == "dir":
            os.chmod(path, 0o755)
        elif e["type"] == "file":
            os.chmod(path, 0o755 if e.get("mode", 0) & 0o111 else 0o644)
            if "mtime_ns" in e:
                os.utime(path, ns=(e["mtime_ns"], e["mtime_ns"]))
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/rebuild/flow"
    return True, ""


def live_processes(uid):
    """Process ids of uid that have not yet ended (zombies hold nothing and are left alone)."""
    out = []
    for pid in usage.processes(uid=uid):
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as h:
                state = h.read().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        if state not in ("Z", "X"):
            out.append(pid)
    return out


def kill_as(uid, gid):
    """Signal every process of uid with SIGKILL from a process that has become uid: kill(-1)
    reaches each of them at once, which a process that keeps forking cannot outrun."""
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            for _ in range(20):
                try:
                    os.kill(-1, signal.SIGKILL)
                except OSError:
                    break
        finally:
            os._exit(0)
    os.waitpid(pid, 0)


def end_user(user):
    """End every process of the runner user; raises UserStuck if some outlive END_SECONDS."""
    pw = pwd.getpwnam(user)
    deadline = time.monotonic() + END_SECONDS
    while True:
        if not live_processes(pw.pw_uid):
            return
        if time.monotonic() > deadline:
            raise UserStuck(f"processes of {user} could not be ended")
        kill_as(pw.pw_uid, pw.pw_gid)
        time.sleep(0.02)


def sweep_files(uids):
    """Remove every file and folder owned by one of uids in the folders every user can write,
    and return how many were removed. The checking folders are left to their own clean-up."""
    removed = 0
    for base in SHARED_DIRS:
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base, topdown=True):
            if os.path.realpath(dirpath) == os.path.realpath(RUN_ROOT):
                dirnames[:] = []
                continue
            keep = []
            for name in dirnames + filenames:
                path = os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if st.st_uid in uids:
                    if stat.S_ISDIR(st.st_mode):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        try:
                            os.unlink(path)
                        except OSError:
                            continue
                    removed += 1
                elif name in dirnames and not os.path.islink(path):
                    keep.append(name)
            dirnames[:] = keep
    return removed


def sweep_ipc():
    """Remove every System V message queue, semaphore set and shared memory segment. The
    checking program uses none, so every one left was made by a checked program."""
    if not os.path.exists(IPCRM):
        return "ipcrm missing"
    p = subprocess.run(
        [IPCRM, "--all"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env={"PATH": "/usr/bin:/bin", "LANG": "C"},
        check=False,
        timeout=60,
    )
    return "ok" if p.returncode == 0 else f"exit {p.returncode}"


def child_limits():
    """In the checked program's process, after it has become the runner user. A limit the
    machine does not support is skipped rather than keeping the program from running. There is
    no limit on the size of one file: it would also limit the size a program may give a shared
    memory file, as Flow does when it starts; the disk check in grade() bounds what is written."""
    for limit, value in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_NPROC, PROCESSES),
        (resource.RLIMIT_MSGQUEUE, 0),
    ):
        try:
            resource.setrlimit(limit, (value, value))
        except (OSError, ValueError):
            continue
    try:
        with open("/proc/self/oom_score_adj", "w") as h:
            h.write("1000")
    except OSError:
        pass


def start_project(user, files):
    pw = pwd.getpwnam(user)
    top = tempfile.mkdtemp(prefix="p-", dir=RUN_ROOT)
    os.chmod(top, 0o711)
    root = os.path.join(top, "project")
    home = os.path.join(top, "home")
    project.write(root, files, owner=(pw.pw_uid, pw.pw_gid))
    os.mkdir(home, 0o700)
    os.chown(home, pw.pw_uid, pw.pw_gid)
    env = {
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": home,
        "USER": user,
        "LANG": "C.UTF-8",
    }
    out = open(os.path.join(top, "stdout"), "w+b")  # noqa: SIM115 - closed in finish_project
    run = {
        "user": user,
        "uid": pw.pw_uid,
        "top": top,
        "out": out,
        "proc": None,
        "exit": None,
        "stopped": None,
        "t0": time.monotonic(),
        "peak": 0,
        "method": None,
    }
    try:
        run["proc"] = subprocess.Popen(
            [PROGRAM, "full-check", "--json", root],
            cwd=home,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            user=pw.pw_uid,
            group=pw.pw_gid,
            extra_groups=[],
            start_new_session=True,
            close_fds=True,
            preexec_fn=child_limits,  # noqa: PLW1509 - the check is single-threaded
        )
    except (OSError, subprocess.SubprocessError) as e:
        run["stopped"] = f"cannot run: {e}"
    return run


def stop(run, why):
    if run["stopped"] is None:
        run["stopped"] = why
    try:
        os.killpg(run["proc"].pid, signal.SIGKILL)
    except (OSError, AttributeError):
        pass


def poll_project(run):
    """True once the run has ended (by itself or by one of its limits)."""
    proc = run["proc"]
    if proc is None:
        return True
    code = proc.poll()
    if code is not None:
        run["exit"] = code
        return True
    if run["stopped"] is None:
        if time.monotonic() - run["t0"] > LIMIT_SECONDS + GRACE_SECONDS:
            stop(run, f"over {LIMIT_SECONDS:g} s")
        else:
            used, run["method"] = usage.memory(usage.processes(uid=run["uid"]))
            run["peak"] = max(run["peak"], used)
            if used > MEMORY_BYTES:
                stop(run, "over 2 GB of memory")
    if run["stopped"] is not None:
        end_user(run["user"])
        proc.wait()
        return True
    return False


def finish_project(run):
    """The result of an ended run; ends the user's processes and removes what it left."""
    try:
        run["seconds"] = round(time.monotonic() - run["t0"], 3)
        if run["proc"] is not None and run["proc"].poll() is None:
            stop(run, "still running")
            run["proc"].wait()
        end_user(run["user"])
        sweep_files({run["uid"]})
        run["out"].seek(0)
        stdout = run["out"].read(OUTPUT_BYTES).decode("utf-8", "replace")
        sig = signature(stdout, run["exit"]) if run["stopped"] is None else None
        return {
            "exit": run["exit"],
            "stopped": run["stopped"],
            "seconds": run["seconds"],
            "peak": run["peak"],
            "method": run["method"],
            "sig": sig,
        }
    finally:
        run["out"].close()
        shutil.rmtree(run["top"], ignore_errors=True)


def failed(why, seconds=0.0):
    return {
        "exit": None,
        "stopped": why,
        "seconds": seconds,
        "peak": 0,
        "method": None,
        "sig": None,
    }


def rounds(gold):
    """Every clean project first, then the counterparts; the k-th pair written from one clean
    project has its counterpart in round k, so no round holds two counterparts of one clean
    project."""
    out = [[]]
    seen = {}
    for p in sorted(gold["pairs"], key=lambda p: p["id"]):
        out[0].append(((p["id"], "clean"), p["clean"]["files"]))
    for p in sorted(gold["pairs"], key=lambda p: p["id"]):
        base = p.get("base") or p["id"]
        k = seen.get(base, 0) + 1
        seen[base] = k
        while len(out) <= k:
            out.append([])
        out[k].append(((p["id"], "broken"), p["broken"]["files"]))
    return out


DISK_PATHS = ("/", "/tmp", "/var/tmp", RUN_ROOT)


def disk_floors():
    """For each folder the runs write to, the free space under which runs are stopped: a
    quarter of what is free before the first run, and never more than DISK_FLOOR."""
    floors = {}
    for path in DISK_PATHS:
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        floors[path] = min(DISK_FLOOR, st.f_bavail * st.f_frsize // 4)
    return floors


def disk_low(floors):
    for path, floor in floors.items():
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        if st.f_bavail * st.f_frsize < floor:
            return True
    return False


def grade(gold, t0, log):
    """Run every project, at most one per runner user at a time, from this one thread."""
    results = {}
    free = list(RUNNERS)
    floors = disk_floors()
    for number, pending in enumerate(rounds(gold)):
        pending = list(reversed(pending))
        running = []
        while pending or running:
            out_of_time = time.monotonic() - t0 > DEADLINE_SECONDS
            while free and pending and not out_of_time:
                job, files = pending.pop()
                user = free.pop()
                try:
                    running.append((job, start_project(user, files)))
                except Exception as e:  # noqa: BLE001 - a project that cannot be set up does not match
                    results[job] = failed(f"cannot be set up: {e}")
                    free.append(user)
            low = disk_low(floors)
            still = []
            for job, run in running:
                try:
                    if low:
                        stop(run, "the disk was nearly full")
                    if out_of_time:
                        stop(run, "the checking time ran out")
                    if poll_project(run):
                        results[job] = finish_project(run)
                        free.append(run["user"])
                    else:
                        still.append((job, run))
                except UserStuck as e:
                    results[job] = failed(str(e))
                    log["runners_retired"].append(run["user"])
                    run["out"].close()
                except Exception as e:  # noqa: BLE001 - one project's fault loses that project only
                    results[job] = failed(f"checking fault: {e}")
                    log["project_faults"] += 1
                    try:
                        end_user(run["user"])
                        free.append(run["user"])
                    except UserStuck:
                        log["runners_retired"].append(run["user"])
            running = still
            if out_of_time and not running:
                for job, _ in pending:
                    results[job] = failed("not reached: the checking time ran out")
                log["not_reached"] += len(pending)
                pending = []
            if not free and not running and pending:
                for job, _ in pending:
                    results[job] = failed("not reached: no runner user is left")
                log["not_reached"] += len(pending)
                pending = []
            time.sleep(POLL_SECONDS)
        between_rounds(free, log, number)
    return results


def between_rounds(free, log, number):
    """End every runner process and remove every trace the runners left, before the next round."""
    uids = set()
    for user in RUNNERS:
        uids.add(pwd.getpwnam(user).pw_uid)
        if user in free:
            try:
                end_user(user)
            except UserStuck:
                free.remove(user)
                log["runners_retired"].append(user)
    try:
        log["files_removed"] += sweep_files(uids)
        log["ipc"] = sweep_ipc()
    except Exception as e:  # noqa: BLE001 - recorded in the metrics; the next round still runs
        log["sweep_faults"].append(f"round {number}: {e}")


def summary(sig):
    if sig is None:
        return None
    return {
        "passed": sig["passed"],
        "exit": sig["exit"],
        "errors": [describe(e) for e in sig["errors"]],
    }


def write_logs(metrics, reward):
    """metrics.json, then reward.txt (when there is a reward), each replaced in one step."""
    os.makedirs(LOGS, exist_ok=True)
    items = [("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))]
    if reward is not None:
        items.append(("reward.txt", f"{reward}\n"))
    for name, text in items:
        fd, tmp = tempfile.mkstemp(prefix="." + name, dir=LOGS)
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(LOGS, name))


def score(gold, results):
    metrics = {"areas": {}}
    reward = 0.0
    mismatches = []
    counts = {"projects": 0, "projects_matched": 0, "stopped": 0, "not_json": 0}
    passed = {f: 0 for f in rules.FAMILIES}
    runs = []
    for p in gold["pairs"]:
        ok = True
        for twin in ("clean", "broken"):
            counts["projects"] += 1
            got = results.get((p["id"], twin))
            want = p[twin]["sig"]
            if got is not None:
                runs.append(
                    {
                        "pair": p["id"],
                        "project": twin,
                        "exit": got["exit"],
                        "stopped": got["stopped"],
                        "seconds": got["seconds"],
                        "peak_mb": round(got["peak"] / (1 << 20), 1),
                    }
                )
            match = got is not None and got["sig"] == want
            if match:
                counts["projects_matched"] += 1
                continue
            ok = False
            if got is not None and got["stopped"]:
                counts["stopped"] += 1
            elif got is not None and got["sig"] is None:
                counts["not_json"] += 1
            if got is not None and len(mismatches) < SHOWN_MISMATCHES:
                mismatches.append(
                    {
                        "pair": p["id"],
                        "area": p["area"],
                        "project": twin,
                        "expected": summary(want),
                        "got": summary(got["sig"]),
                        "stopped": got["stopped"],
                    }
                )
        if ok:
            passed[p["area"]] += 1
    for f in rules.FAMILIES:
        n = gold["pairs_per_area"][f]
        share = passed[f] / n if n else 0.0
        reward += rules.POINTS[f] * share
        metrics["areas"][f] = {
            "name": rules.AREA_NAMES[f],
            "points": rules.POINTS[f],
            "pairs": n,
            "pairs_counted": passed[f],
            "share": round(share, 6),
        }
    reward = round(reward / 100.0, 6)
    metrics.update(counts)
    metrics["pairs"] = len(gold["pairs"])
    metrics["pairs_counted"] = sum(passed.values())
    metrics["reward"] = reward
    metrics["mismatches_shown"] = mismatches
    metrics["runs"] = runs
    metrics["seconds_max"] = max((r["seconds"] for r in runs), default=0)
    metrics["peak_mb_max"] = max((r["peak_mb"] for r in runs), default=0)
    metrics["memory_method"] = sorted(
        {g["method"] for g in results.values() if g.get("method")}
    )
    return metrics, reward


def main():
    t0 = time.monotonic()
    log = {
        "runners_retired": [],
        "project_faults": 0,
        "not_reached": 0,
        "files_removed": 0,
        "ipc": None,
        "sweep_faults": [],
    }
    try:
        os.makedirs(LOGS, exist_ok=True)
        os.chown(LOGS, 0, 0)
        os.chmod(LOGS, 0o755)
    except OSError:
        pass
    with open(GOLD, encoding="utf-8") as h:
        gold = json.load(h)
    usable, note = check_tree()
    results = {}
    if usable and os.path.isfile(PROGRAM):
        os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
        os.chmod(RUN_ROOT, 0o711)
        results = grade(gold, t0, log)
    metrics, reward = score(gold, results)
    metrics["note"] = note
    metrics["checking"] = log
    metrics["seconds"] = round(time.monotonic() - t0, 1)
    write_logs(metrics, reward)
    print(
        json.dumps(
            {
                k: metrics[k]
                for k in (
                    "reward",
                    "pairs",
                    "pairs_counted",
                    "projects",
                    "projects_matched",
                    "stopped",
                    "not_json",
                    "note",
                    "seconds",
                    "seconds_max",
                    "peak_mb_max",
                )
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except NotDelivered as e:
        print(f"not graded: {e}", file=sys.stderr)
        sys.exit(3)
    except Exception:  # noqa: BLE001 - a fault of this program is never the submission's
        fault = traceback.format_exc()
        print(f"checking fault, no reward: {fault}", file=sys.stderr)
        try:
            write_logs({"fault": fault}, None)
        except OSError as e:
            print(f"metrics.json could not be written: {e}", file=sys.stderr)
        sys.exit(4)
