"""Check /app/rebuild/flow against the results Flow 0.343.0's release build gave on the checked pairs.

1. The delivered folder is compared with the record made where it was produced
   (/var/lib/rebuild-pack/out/manifest.json): every listed file must have arrived with its size and
   digest, and its mode is restored from the record. A folder that does not match its record was
   not delivered whole, so no result is written. A folder the record refuses (over 500 MB or
   100,000 entries, or not a folder) scores 0.
2. Each project of each pair is written to a new folder and checked with
   `/app/rebuild/flow full-check --json ROOT` by an unprivileged user that owns nothing else, with a
   new home and temporary folder. A run is stopped after 10 seconds (plus 2 of grace) or once
   that user's processes hold over 2 GB of memory together. Every process of that user is ended
   after each project.
3. A project matches when its signature (flowcheck.signature) equals the recorded one. A pair
   counts when both of its projects match. Each area scores (pairs that count / its pairs), and
   the reward is the sum of the areas' points times their scores, over 100.

Writes /logs/verifier/metrics.json and then /logs/verifier/reward.txt.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck import project, rules
from flowcheck.signature import describe, signature

REBUILD = "/app/rebuild"
PROGRAM = os.path.join(REBUILD, "flow")
MANIFEST = "/var/lib/rebuild-pack/out/manifest.json"
GOLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "private", "gold.json")
LOGS = "/logs/verifier"
RUN_ROOT = "/var/tmp/flowcheck"
RUNNERS = ["fc-run1", "fc-run2", "fc-run3"]
LIMIT_SECONDS = 10.0
GRACE_SECONDS = 2.0
MEMORY_BYTES = 2 << 30
MEMORY_POLL_SECONDS = 0.1
OUTPUT_BYTES = 16 << 20
FILE_BYTES = 512 << 20
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
SHOWN_MISMATCHES = 60


class NotDelivered(Exception):
    """The folder that arrived is not the folder that was recorded where it was produced."""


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
    if not os.path.isfile(PROGRAM):
        return True, "there is no /app/rebuild/flow"
    return True, ""


def user_processes(uid):
    """[(pid, resident bytes)] of every process whose real uid is uid."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            owner, rss = None, 0
            with open(f"/proc/{name}/status", encoding="utf-8") as h:
                for line in h:
                    if line.startswith("Uid:"):
                        owner = int(line.split()[1])
                    elif line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) * 1024
            if owner == uid:
                out.append((int(name), rss))
        except (OSError, ValueError, IndexError):
            continue
    return out


def end_user(uid):
    """End every process of uid; return how many were found."""
    seen = 0
    for _ in range(50):
        pids = [pid for pid, _ in user_processes(uid)]
        if not pids:
            return seen
        seen += len(pids)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)
    raise RuntimeError(f"processes of uid {uid} could not be ended")


def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_BYTES, FILE_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def start_project(user, files):
    pw = pwd.getpwnam(user)
    top = tempfile.mkdtemp(prefix="p-", dir=RUN_ROOT)
    os.chmod(top, 0o755)
    root = os.path.join(top, "project")
    home = os.path.join(top, "home")
    project.write(root, files, owner=(pw.pw_uid, pw.pw_gid))
    os.mkdir(home)
    os.chown(home, pw.pw_uid, pw.pw_gid)
    env = {
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": home,
        "USER": user,
        "LANG": "C.UTF-8",
    }
    run = {
        "user": user,
        "uid": pw.pw_uid,
        "top": top,
        "proc": None,
        "exit": None,
        "stopped": None,
        "t0": time.monotonic(),
        "polled": 0.0,
    }
    with (
        open(os.path.join(top, "stdout"), "wb") as out,
        open(os.path.join(top, "stderr"), "wb") as err,
    ):
        try:
            run["proc"] = subprocess.Popen(
                [PROGRAM, "full-check", "--json", root],
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                user=pw.pw_uid,
                group=pw.pw_gid,
                extra_groups=[],
                start_new_session=True,
                close_fds=True,
            )
        except OSError as e:
            run["stopped"] = f"cannot run: {e.strerror}"
    return run


def poll_project(run):
    """True once the run has ended (by itself or by its time limit)."""
    proc = run["proc"]
    if proc is None:
        return True
    code = proc.poll()
    if code is not None:
        run["exit"] = code
        return True
    now = time.monotonic()
    if now - run["t0"] > LIMIT_SECONDS + GRACE_SECONDS:
        run["stopped"] = f"over {LIMIT_SECONDS:g} s"
    elif now - run["polled"] >= MEMORY_POLL_SECONDS:
        run["polled"] = now
        if sum(rss for _, rss in user_processes(run["uid"])) > MEMORY_BYTES:
            run["stopped"] = "over 2 GB of memory"
    if run["stopped"]:
        end_user(run["uid"])
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()
        return True
    return False


def finish_project(run):
    try:
        run["seconds"] = round(time.monotonic() - run["t0"], 3)
        end_user(run["uid"])
        with open(os.path.join(run["top"], "stdout"), "rb") as h:
            stdout = h.read(OUTPUT_BYTES).decode("utf-8", "replace")
        sig = signature(stdout, run["exit"]) if run["stopped"] is None else None
        return {
            "exit": run["exit"],
            "stopped": run["stopped"],
            "seconds": run["seconds"],
            "sig": sig,
        }
    finally:
        shutil.rmtree(run["top"], ignore_errors=True)


def summary(sig):
    if sig is None:
        return None
    return {
        "passed": sig["passed"],
        "exit": sig["exit"],
        "errors": [describe(e) for e in sig["errors"]],
    }


def grade(gold):
    """Run every project, at most one per runner user at a time, from this one thread."""
    pending = [
        (p["id"], twin, p[twin]["files"])
        for p in gold["pairs"]
        for twin in ("clean", "broken")
    ]
    pending.reverse()
    free = list(RUNNERS)
    running = []
    results = {}
    while pending or running:
        while free and pending:
            pid, twin, files = pending.pop()
            running.append(((pid, twin), start_project(free.pop(), files)))
        still = []
        for job, run in running:
            if poll_project(run):
                results[job] = finish_project(run)
                free.append(run["user"])
            else:
                still.append((job, run))
        running = still
        time.sleep(0.01)
    return results


def main():
    os.makedirs(LOGS, exist_ok=True)
    t0 = time.monotonic()
    with open(GOLD, encoding="utf-8") as h:
        gold = json.load(h)
    metrics = {"areas": {}, "note": ""}
    usable, note = check_tree()
    metrics["note"] = note
    results = {}
    if usable and os.path.isfile(PROGRAM):
        limits()
        os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
        os.chmod(RUN_ROOT, 0o711)
        results = grade(gold)
    reward = 0.0
    mismatches = []
    counts = {"projects": 0, "projects_matched": 0, "stopped": 0, "not_json": 0}
    passed = {f: 0 for f in rules.FAMILIES}
    for p in gold["pairs"]:
        ok = True
        for twin in ("clean", "broken"):
            counts["projects"] += 1
            got = results.get((p["id"], twin))
            want = p[twin]["sig"]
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
    metrics["seconds"] = round(time.monotonic() - t0, 1)
    metrics["mismatches_shown"] = mismatches
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as h:
        json.dump(metrics, h, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="utf-8") as h:
        h.write(f"{reward}\n")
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
