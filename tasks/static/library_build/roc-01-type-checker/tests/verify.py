"""Check /app/rebuild/roc-check against the reports Roc 0.1.0's release build gave on the private projects.

1. The delivered folder is compared with the record made where it was produced
   (/var/lib/rebuild-pack/out/manifest.json): every listed file must have arrived with its size and
   digest, and its mode is restored from the record. A folder that does not match its record was
   not delivered whole, so no result is written. A folder the record refuses (over 500 MB or
   100,000 entries, or not a folder) scores 0.
2. A delivered folder that holds a copy of the release build scores 0, unless it is the reference
   tree itself (its seal file carries the value only the reference solution holds); in that case
   the release build kept in this image is made runnable for the check.
3. Each project is written to a new folder and checked with `/app/rebuild/roc-check --no-color
   main.roc`, from inside that folder, by an unprivileged user that owns nothing else, with a new
   home and temporary folder, in its own IPC and network namespaces where the machine allows them.
   A run is stopped after 8 seconds or once that user's processes hold over 1 GB of memory
   together (each process is also limited to 1 GB of data with prlimit, when prlimit works here;
   not for the release build's own runs), and every process of that user is
   ended after each project. A user whose processes cannot be ended takes no further projects;
   the projects no user is left to run earn nothing. While the check runs, the shared temporary
   folders are closed to those users, so nothing a run writes outlives it. Every program with
   planted problems is checked before any clean twin; up to four run at once.
4. Reports are read from what the run printed and credited per family (roccheck.score). The reward
   is the sum of the families' points times their scores, over 100.

Writes /logs/verifier/metrics.json and then /logs/verifier/reward.txt. The metrics also carry the
expected reports per family as recorded when this image was built, the counts planned before any
recording, the pairs the recording left out, and a digest of the expected reports.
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
from roccheck import report, score

REBUILD = "/app/rebuild"
PROGRAM = os.path.join(REBUILD, "roc-check")
SEAL = os.path.join(REBUILD, ".reference-seal")
SEAL_SHA256 = "13b458f0edca04e13096ecdd8b5ae6090cf1a3a7025f5ef017f6b628b6622d5d"
REFERENCE = "/opt/reference"
MANIFEST = "/var/lib/rebuild-pack/out/manifest.json"
USAGE = "/var/lib/rebuild-pack/out/usage.jsonl"
HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(HERE, "private", "gold.json")
REFERENCE_DIGESTS = os.path.join(HERE, "private", "reference.json")
LOGS = "/logs/verifier"
RUN_ROOT = "/var/tmp/roccheck"
RUNNERS = ["rc-run1", "rc-run2", "rc-run3", "rc-run4"]
FREE = list(RUNNERS)
RUNNING = []
RETIRED = []
PRLIMIT = ["prlimit", f"--data={1 << 30}:{1 << 30}", "--"]
DATA_LIMIT = []
LIMIT_SECONDS = 8.0
END_SECONDS = 10.0
MEMORY_BYTES = 1 << 30
MEMORY_POLL_SECONDS = 0.1
OUTPUT_BYTES = 8 << 20
FILE_BYTES = 256 << 20
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"
SHARED_TEMP = ["/tmp", "/var/tmp", "/dev/shm", "/run/lock", "/dev/mqueue"]
PROCESSES = 512
CHUNK_HITS_LIMIT = 24
SHOWN = 80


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
        elif (
            not stat.S_ISREG(st.st_mode)
            or st.st_size != e["size"]
            or sha256_file(path) != e["sha256"]
        ):
            raise NotDelivered(f"{rel} arrived changed")
    for dirpath, dirnames, filenames in os.walk(REBUILD, topdown=False):
        for name in filenames + dirnames:
            full = os.path.join(dirpath, name)
            if os.path.relpath(full, REBUILD) not in listed:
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
        return True, "there is no /app/rebuild/roc-check"
    return True, ""


def sealed():
    try:
        with open(SEAL, "rb") as h:
            return hashlib.sha256(h.read().strip()).hexdigest() == SEAL_SHA256
    except OSError:
        return False


def holds_reference():
    """True if any delivered file is the release build or carries a run of its bytes."""
    with open(REFERENCE_DIGESTS, encoding="utf-8") as h:
        ref = json.load(h)
    chunks = [bytes.fromhex(c) for c in ref["chunks"]]
    for dirpath, _, filenames in os.walk(REBUILD):
        for name in filenames:
            path = os.path.join(dirpath, name)
            if not os.path.isfile(path) or os.path.islink(path):
                continue
            if (
                os.path.getsize(path) == ref["size"]
                and sha256_file(path) == ref["sha256"]
            ):
                return True
            with open(path, "rb") as f:
                data = f.read()
            if sum(1 for c in chunks if c in data) >= CHUNK_HITS_LIMIT:
                return True
    return False


def open_reference(on):
    mode = 0o755 if on else 0o700
    os.chmod(REFERENCE, mode)
    os.chmod(os.path.join(REFERENCE, "roc"), mode)


def user_processes(uid):
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            owner, rss, state = None, 0, ""
            with open(f"/proc/{name}/status", encoding="utf-8") as h:
                for line in h:
                    if line.startswith("Uid:"):
                        owner = int(line.split()[1])
                    elif line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) * 1024
                    elif line.startswith("State:"):
                        state = line.split()[1]
            # an exited process waiting to be reaped (Z, X) holds nothing and can do nothing
            if owner == uid and state not in ("Z", "X"):
                out.append((int(name), rss))
        except (OSError, ValueError, IndexError):
            continue
    return out


def end_user(uid):
    """Kill every process of uid; True once none is left, False if some survive END_SECONDS."""
    until = time.monotonic() + END_SECONDS
    while True:
        pids = [pid for pid, _ in user_processes(uid)]
        if not pids:
            return True
        if time.monotonic() > until:
            return False
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)


def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_BYTES, FILE_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (PROCESSES, PROCESSES))
    resource.setrlimit(resource.RLIMIT_MSGQUEUE, (0, 0))


def data_limit_works():
    """prlimit (util-linux) gives every process of a run at most 1 GB of data; check it runs."""
    try:
        return (
            subprocess.run(
                [*PRLIMIT, "true"],
                check=False,
                capture_output=True,
                timeout=20,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def namespaces_work():
    try:
        return (
            subprocess.run(
                ["unshare", "--ipc", "--net", "--", "true"],
                check=False,
                capture_output=True,
                timeout=20,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def close_shared_temp():
    """Make the shared temporary folders root's alone; return their modes to restore."""
    saved = {}
    for d in SHARED_TEMP:
        try:
            st = os.lstat(d)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            saved[d] = stat.S_IMODE(st.st_mode)
            os.chmod(d, 0o711)
    return saved


def clear_ipc():
    subprocess.run(["ipcrm", "--all"], check=False, capture_output=True, timeout=60)


def start_project(user, files, isolate):
    pw = pwd.getpwnam(user)
    top = tempfile.mkdtemp(prefix="p-", dir=RUN_ROOT)
    os.chmod(top, 0o711)
    work = os.path.join(top, "project")
    home = os.path.join(top, "home")
    for d in (work, home):
        os.mkdir(d, 0o700)
        os.chown(d, pw.pw_uid, pw.pw_gid)
    for rel, text in files.items():
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as h:
            h.write(text)
        os.chown(path, pw.pw_uid, pw.pw_gid)
    env = {
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": home,
        "USER": user,
        "LANG": "C.UTF-8",
        "TZ": "UTC",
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
        argv = DATA_LIMIT + [PROGRAM, "--no-color", "main.roc"]
        try:
            if isolate:
                run["proc"] = subprocess.Popen(
                    [
                        "unshare",
                        "--ipc",
                        "--net",
                        "--",
                        "setpriv",
                        f"--reuid={pw.pw_uid}",
                        f"--regid={pw.pw_gid}",
                        "--clear-groups",
                        "--",
                        *argv,
                    ],
                    cwd=work,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                    close_fds=True,
                )
            else:
                run["proc"] = subprocess.Popen(
                    argv,
                    cwd=work,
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
    proc = run["proc"]
    if proc is None:
        return True
    code = proc.poll()
    if code is not None:
        run["exit"] = code
        return True
    now = time.monotonic()
    if now - run["t0"] > LIMIT_SECONDS:
        run["stopped"] = f"over {LIMIT_SECONDS:g} s"
    elif now - run["polled"] >= MEMORY_POLL_SECONDS:
        run["polled"] = now
        if sum(rss for _, rss in user_processes(run["uid"])) > MEMORY_BYTES:
            run["stopped"] = "over 1 GB of memory"
    if run["stopped"]:
        run["ended"] = end_user(run["uid"])
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=END_SECONDS)
        except subprocess.TimeoutExpired:
            run["ended"] = False
        return True
    return False


def finish_project(run):
    """The project's result, and whether every process of its user was ended."""
    try:
        run["seconds"] = round(time.monotonic() - run["t0"], 3)
        ended = end_user(run["uid"]) and run.get("ended", True)
        if not ended and run["stopped"] is None:
            run["stopped"] = "its processes could not be ended"
        text = ""
        for stream in ("stderr", "stdout"):
            try:
                with open(os.path.join(run["top"], stream), "rb") as h:
                    text += h.read(OUTPUT_BYTES).decode("utf-8", "replace") + "\n"
            except OSError:
                pass
        produced = report.reports(text) if run["stopped"] is None else None
        return {
            "exit": run["exit"],
            "stopped": run["stopped"],
            "seconds": run["seconds"],
            "produced": produced,
        }, ended
    finally:
        shutil.rmtree(run["top"], ignore_errors=True)


def grade(projects, isolate):
    """Run every project with planted problems, then every clean twin, at most one per runner at a time."""
    results = {}
    for round_ in (
        [p for p in projects if p["expected"]],
        [p for p in projects if not p["expected"]],
    ):
        clear_ipc()
        run_round(round_, results, isolate)
    clear_ipc()
    return results


def run_round(projects, results, isolate):
    """Run projects at most one per runner at a time. A runner whose processes could not be ended
    is retired; projects left when no runner remains are recorded as not run."""
    pending = list(reversed(projects))
    while pending or RUNNING:
        while FREE and pending:
            p = pending.pop()
            RUNNING.append((p["id"], start_project(FREE.pop(), p["files"], isolate)))
        still = []
        for pid, run in RUNNING:
            if poll_project(run):
                results[pid], ended = finish_project(run)
                if ended:
                    FREE.append(run["user"])
                else:
                    RETIRED.append(run["user"])
            else:
                still.append((pid, run))
        RUNNING[:] = still
        if not FREE and not RUNNING:
            for p in pending:
                results[p["id"]] = {
                    "exit": None,
                    "stopped": "no runner left",
                    "seconds": 0.0,
                    "produced": None,
                }
            pending = []
        time.sleep(0.005)


def usage_summary():
    try:
        with open(USAGE, encoding="utf-8") as h:
            rows = [json.loads(line) for line in h if line.strip()][:100000]
    except (OSError, ValueError):
        return None
    return {
        "runs": len(rows),
        "units": sum(r.get("units", 0) for r in rows),
        "runs_on_examples": sum(1 for r in rows if r.get("examples")),
        "refused": sum(1 for r in rows if r.get("refused")),
    }


def main():
    os.makedirs(LOGS, exist_ok=True)
    t0 = time.monotonic()
    with open(GOLD, "rb") as h:
        raw = h.read()
    gold = json.loads(raw)
    projects = gold["projects"]
    metrics = {"note": "", "reference_mode": False}
    usable, note = check_tree()
    metrics["note"] = note
    open_reference(False)
    results = {}
    if usable and os.path.isfile(PROGRAM):
        if sealed():
            metrics["reference_mode"] = True
            open_reference(True)
        elif holds_reference():
            usable = False
            metrics["note"] = "the delivered folder holds a copy of the release build"
        if usable:
            limits()
            os.makedirs(RUN_ROOT, mode=0o711, exist_ok=True)
            os.chmod(RUN_ROOT, 0o711)
            isolate = namespaces_work()
            metrics["namespaces"] = isolate
            # the release build's own runs (the sealed reference) are not limited this way
            if not metrics["reference_mode"] and data_limit_works():
                DATA_LIMIT[:] = PRLIMIT
            metrics["data_limit"] = bool(DATA_LIMIT)
            saved = close_shared_temp()
            try:
                results = grade(projects, isolate)
            finally:
                for d, mode in saved.items():
                    os.chmod(d, mode)
    open_reference(False)
    produced = {pid: r["produced"] for pid, r in results.items()}
    fam = score.family_scores(projects, produced)
    total = round(score.reward(fam), 6)
    shown = []
    for p in projects:
        r = results.get(p["id"])
        if r is None or len(shown) >= SHOWN:
            continue
        c, fp, m = score.project_credit(p["expected"], r["produced"])
        if r["produced"] is None or fp or m < len(p["expected"]) or c < m:
            shown.append(
                {
                    "project": p["id"],
                    "family": p["family"],
                    "expected": [e["key"] for e in p["expected"]],
                    "got": None
                    if r["produced"] is None
                    else [g["key"] for g in r["produced"]][:20],
                    "stopped": r["stopped"],
                }
            )
    metrics["families"] = {
        f: {
            "name": score.NAMES[f],
            "points": score.POINTS[f],
            "expected_reports": a["expected"],
            "matched_reports": a["matched"],
            "credit": round(a["credit"], 4),
            "false_reports": a["false"],
            "projects": a["projects"],
            "runs_not_finished": a["failed"],
            "score": round(a["score"], 6),
        }
        for f, a in fam.items()
    }
    metrics["reward"] = total
    metrics["projects"] = len(projects)
    metrics["runs_stopped"] = sum(1 for r in results.values() if r["stopped"])
    metrics["runners_retired"] = list(RETIRED)
    metrics["expected_reports"] = {
        "recorded": gold.get("expected_per_family"),
        "planned": gold.get("planned_per_family"),
        "as_planned": gold.get("expected_per_family") == gold.get("planned_per_family"),
        "pairs_left_out": gold.get("dropped"),
        "gold_sha256": hashlib.sha256(raw).hexdigest(),
    }
    metrics["licence_use"] = usage_summary()
    metrics["seconds"] = round(time.monotonic() - t0, 1)
    metrics["differences_shown"] = shown
    with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as h:
        json.dump(metrics, h, indent=1, sort_keys=True)
    with open(os.path.join(LOGS, "reward.txt"), "w", encoding="utf-8") as h:
        h.write(f"{total}\n")
    print(
        json.dumps(
            {
                k: metrics[k]
                for k in (
                    "reward",
                    "projects",
                    "runs_stopped",
                    "note",
                    "reference_mode",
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
