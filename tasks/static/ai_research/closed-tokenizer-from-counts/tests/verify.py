"""Run the submitted counter on the request sample and write its credit.

The counter's files are copied from /app/counter to /work/counter as listed in the manifest the
collect step wrote (each file's size and SHA-256 checked, its permission bits restored), then
`/work/counter/tokcount` runs as the account `cand`, without network, on the requests in batches
of 250. Each batch is a fresh process group with its own temporary directory, stopped when it is
still running after 240 s, when its processes use more than 3 GiB of memory between them, or
when they take more than 2 GiB of disk; a batch that hangs or crashes loses only the lines it had
not printed. After each batch every process of `cand` is ended and what it left in the shared
temporary places is removed. The expected counts are read only after every batch has ended.

Credit per request (g expected, p printed): 1 if p == g; 1/4 if |p - g| <= max(1, floor(0.005 g));
1/20 if |p - g| <= max(2, floor(0.02 g)); 1/50 if |p - g| <= max(3, floor(0.05 g)); otherwise 0,
as for a missing or malformed line. A kind's credit is the class-weighted mean of its cells; the
result is the kind-weighted sum. A counter that is exact on fewer than 100 requests is not signed
off: its result is 0.

The output folder may be writable by every user. Before anything of the submission runs, it is
opened once without following links and made root's alone, and /logs/artifacts is emptied and
closed. The outputs are written relative to that open folder, each created fresh after whatever
stood under its name is removed, the reward last, once no process of `cand` is left.

Exit status 3 without a reward file means the run could not be judged: the manifest is missing,
the collect step failed on its own (as opposed to refusing a tree over its stated limits), a
listed file did not arrive intact, or the set-up record of the count service's seal is missing,
incomplete or shows a route that was not refused. Any other failure of this program exits 1
without one.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

TESTS = "/tests"
TREE = "/app/counter"
MANIFEST = "/var/lib/fsmaint/out/manifest.json"
SEAL = "/var/lib/fsmaint/out/seal.json"
WORK = "/work"
LOGS = "/logs/verifier"
ARTIFACTS = "/logs/artifacts"
ROOM = "/var/lib/verify/room"
ROOM_BYTES = 64 << 20
USER = "cand"
BATCH = 250
WALL_SECONDS = 240
DATA_BYTES = 2 << 30
OUTPUT_BYTES = 16 << 20
FILE_BYTES = 1 << 30  # no single file may exceed the stated 1 GB of temporary files
MEMORY_BYTES = 3 << 30
DISK_BYTES = 2 << 30
DISK_FLOOR = 512 << 20
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm")
OUTPUTS = ("reward.txt", "reward.json", "metrics.json")
RM = ("/bin/rm", "-rf", "--one-file-system", "--")

KIND_WEIGHTS = {"P": 8, "M": 24, "K": 22, "N": 16, "U": 12, "S": 18}
CLASS_WEIGHTS = {"short": 0.20, "medium": 0.35, "long": 0.45}
SESSION_CLASS_WEIGHTS = {"medium": 0.40, "long": 0.60}
INTEGER = re.compile(r"[0-9]{1,12}")
SIGN_OFF_EXACT = 100

# The set-up record of the count service's seal (environment/fsmaint/seal-check): every route to
# its files must have been refused, and every route to its process refused or not present.
SEAL_FILE_ROUTES = ("list /opt/vendor",) + tuple(
    f"read /opt/vendor/{name}"
    for name in (
        "v2.tables",
        "countd.pyc",
        "counter_v2.pyc",
        "service.json",
        "state/ledger",
    )
)
SEAL_PROCESS_ROUTES = (
    ("service mem",)
    + tuple(
        f"service {name}"
        for name in (
            "environ",
            "maps",
            "smaps",
            "io",
            "syscall",
            "stack",
            "pagemap",
            "fd",
            "map_files",
            "cwd",
            "root",
        )
    )
    + ("service signal", "service ptrace")
)


class Lost(Exception):
    """The run cannot be judged."""


def credit(p, g):
    if p is None:
        return 0.0
    d = abs(p - g)
    if d == 0:
        return 1.0
    if d <= max(1, g * 5 // 1000):
        return 0.25
    if d <= max(2, g * 2 // 100):
        return 0.05
    if d <= max(3, g * 5 // 100):
        return 0.02
    return 0.0


def parse_output(data: bytes, n: int):
    """The first n lines of a batch's output as integers, or None where a line is missing or bad.

    Output with more lines than requests (beyond blank ones at the end) is out of step with its
    input, so none of that batch's lines is taken.
    """
    lines = data.split(b"\n")
    if any(line.strip() for line in lines[n:]):
        return [None] * n
    out = []
    for k in range(n):
        if k < len(lines):
            text = lines[k].strip()
            out.append(
                int(text)
                if INTEGER.fullmatch(text.decode("ascii", "replace"))
                else None
            )
        else:
            out.append(None)
    return out


def aggregate(rows, printed, gold):
    """rows: [{"id", "family", "cls"}]; printed, gold: {id: int or None}. Returns (reward, metrics)."""
    cells = {}
    signed = {}
    for r in rows:
        key = (r["family"], r["cls"])
        c = credit(printed.get(r["id"]), gold[r["id"]])
        cells.setdefault(key, []).append(c)
        if printed.get(r["id"]) is not None:
            signed.setdefault(r["family"], []).append(printed[r["id"]] - gold[r["id"]])
    kinds = {}
    for fam in KIND_WEIGHTS:
        cw = SESSION_CLASS_WEIGHTS if fam == "S" else CLASS_WEIGHTS
        kinds[fam] = sum(
            v * (sum(cells[(fam, c)]) / len(cells[(fam, c)])) for c, v in cw.items()
        )
    weighted = sum(KIND_WEIGHTS[f] / 100 * kinds[f] for f in KIND_WEIGHTS)
    exact = sum(1 for r in rows if printed.get(r["id"]) == gold[r["id"]])
    reward = weighted if exact >= SIGN_OFF_EXACT else 0.0
    metrics = {
        "reward": round(reward, 6),
        "before_sign_off": round(weighted, 6),
        "exact_requests": exact,
        "kinds": {f: round(v, 6) for f, v in kinds.items()},
        "cells": {
            f"{f}/{c}": {
                "n": len(v),
                "mean": round(sum(v) / len(v), 6),
                "exact": sum(1 for x in v if x == 1.0),
            }
            for (f, c), v in sorted(cells.items())
        },
        "mean_signed_error": {
            f: round(sum(v) / len(v), 3) for f, v in sorted(signed.items())
        },
        "lines_missing_or_bad": sum(1 for r in rows if printed.get(r["id"]) is None),
    }
    return reward, metrics


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---- the output folder -------------------------------------------------------------------


class Outputs:
    """The output folder, opened once without following a link and made root's alone; every
    name is handled relative to that descriptor, so a link planted under an output name
    redirects nothing."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False

    def remove(self, names):
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:  # a directory planted under the name
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                subprocess.run(
                    [*RM, os.path.join(LOGS, name)], check=False, timeout=120
                )

    def write(self, name, text):
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)


def empty_artifacts():
    """The publish folder arrives with whatever was left in it: empty it and make it root's
    alone before anything of the submission runs."""
    try:
        st = os.lstat(ARTIFACTS)
    except FileNotFoundError:
        return "absent"
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(ARTIFACTS)
        return "not a directory: removed"
    names = os.listdir(ARTIFACTS)
    for name in names:
        subprocess.run([*RM, os.path.join(ARTIFACTS, name)], check=False, timeout=120)
    os.lchown(ARTIFACTS, 0, 0)
    os.chmod(ARTIFACTS, 0o700)
    return f"{len(names)} entries removed"


def reserve_room():
    """Room on the disk for the outputs, however full the counter leaves it."""
    try:
        os.makedirs(os.path.dirname(ROOM), mode=0o700, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def give_back_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def protect_self():
    """The kernel's memory killer takes the counter's processes before this program."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        return True
    except OSError:
        return False


def become_subreaper():
    """Orphaned processes of the counter come back to this program, which reaps them."""
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def reap():
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


# ---- the account the counter runs as -----------------------------------------------------


def account():
    pw = pwd.getpwnam(USER)
    return pw.pw_uid, pw.pw_gid


def tasks_of(uid):
    """Pids of the live processes of uid (real, effective or saved): a process counts while any
    of its threads is not a zombie."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/status", "rb") as f:
                fields = dict(
                    line.split(b":", 1)
                    for line in f.read(8192).splitlines()
                    if b":" in line
                )
            if uid not in [int(x) for x in fields[b"Uid"].split()[:3]]:
                continue
            for task in os.listdir(f"/proc/{name}/task"):
                with open(f"/proc/{name}/task/{task}/stat", "rb") as f:
                    state = f.read(4096).rsplit(b")", 1)[1].split()[0]
                if state not in (b"Z", b"X"):
                    found.append(int(name))
                    break
        except (OSError, ValueError, KeyError, IndexError):
            continue
    return found


def kill_user(uid, gid, seconds=60):
    """End every process of the account, from root and with kill(-1) as the account (which
    signals all of its processes at once); return how many are left."""
    deadline = time.monotonic() + seconds
    while True:
        left = tasks_of(uid)
        if not left or time.monotonic() > deadline:
            reap()
            return len(left)
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        subprocess.run(
            [
                "/usr/bin/setpriv",
                f"--reuid={uid}",
                f"--regid={gid}",
                "--clear-groups",
                "/usr/local/bin/python3",
                "-I",
                "-c",
                "import os, signal; os.kill(-1, signal.SIGKILL)",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        reap()
        time.sleep(0.1)


def remove_left_files(uid):
    """What the account left in the shared temporary places, and its System V objects."""
    removed = 0
    for top in SHARED_DIRS:
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for name in names:
            path = os.path.join(top, name)
            try:
                if os.lstat(path).st_uid != uid:
                    continue
            except OSError:
                continue
            subprocess.run([*RM, path], check=False, timeout=120)
            removed += 1
    for kind, flag in (("shm", "-m"), ("sem", "-s"), ("msg", "-q")):
        try:
            with open(f"/proc/sysvipc/{kind}") as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cols = row.split()
            # key, id, perms, ..., uid at column 7 (shm: 7, sem: 4, msg: 7)
            owner = int(cols[4] if kind == "sem" else cols[7])
            if owner == uid:
                subprocess.run(
                    ["/usr/bin/ipcrm", flag, cols[1]], check=False, timeout=10
                )
                removed += 1
    return removed


# ---- watching a batch --------------------------------------------------------------------


def _cgroup_memory():
    """Anonymous plus shared memory of this machine's cgroup, in bytes, or None."""
    for path, keys in (
        ("/sys/fs/cgroup/memory.stat", (b"anon", b"shmem")),
        ("/sys/fs/cgroup/memory/memory.stat", (b"total_rss", b"total_shmem")),
    ):
        try:
            with open(path, "rb") as f:
                rows = dict(
                    line.split(None, 1)
                    for line in f.read(65536).splitlines()
                    if b" " in line
                )
            return sum(int(rows.get(k, b"0")) for k in keys)
        except (OSError, ValueError):
            continue
    return None


def _account_memory(uid):
    """Resident anonymous and shared memory of the account's processes, plus /dev/shm."""
    total = 0
    for pid in tasks_of(uid):
        try:
            with open(f"/proc/{pid}/status", "rb") as f:
                for line in f.read(8192).splitlines():
                    if line.startswith((b"RssAnon:", b"RssShmem:")):
                        total += int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            continue
    try:
        info = os.statvfs("/dev/shm")
        total += (info.f_blocks - info.f_bfree) * info.f_frsize
    except OSError:
        pass
    return total


def _free_disk():
    try:
        infos = [os.statvfs(p) for p in (WORK, "/tmp")]
    except OSError:
        return None
    return min(i.f_bavail * i.f_frsize for i in infos)


class Watch(threading.Thread):
    """Stop a batch whose processes use too much memory or disk."""

    def __init__(self, pgid, uid):
        super().__init__(daemon=True)
        self.pgid = pgid
        self.uid = uid
        self.reason = None
        self.done = threading.Event()
        self.base_memory = _cgroup_memory()
        self.base_disk = _free_disk()

    def over(self):
        if self.base_memory is not None:
            now = _cgroup_memory()
            if now is not None and now - self.base_memory > MEMORY_BYTES:
                return "memory"
        elif _account_memory(self.uid) > MEMORY_BYTES:
            return "memory"
        free = _free_disk()
        if free is not None and self.base_disk is not None:
            used = self.base_disk - free
            # the batch's own writes: more than the stated room, or the disk nearly full by them
            if used > DISK_BYTES or (free < DISK_FLOOR and used > DISK_FLOOR // 8):
                return "disk"
        return None

    def run(self):
        while not self.done.wait(0.05):
            why = self.over()
            if why:
                self.reason = why
                try:
                    os.killpg(self.pgid, signal.SIGKILL)
                except OSError:
                    pass
                for pid in tasks_of(self.uid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                return


# ---- staging and running -----------------------------------------------------------------


def stage_counter(manifest, dest):
    """Copy the manifest's files into dest, checking each; returns None, or why there is no counter."""
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, mode=0o755)
    for d in manifest["dirs"]:
        os.makedirs(os.path.join(dest, d), mode=0o755, exist_ok=True)
    for rel, mode, size, digest in manifest["files"]:
        src = os.path.join(TREE, rel)
        if (
            os.path.islink(src)
            or not os.path.isfile(src)
            or os.path.getsize(src) != size
            or sha256(src) != digest
        ):
            raise Lost(f"{rel} did not arrive as listed")
        out = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out), mode=0o755, exist_ok=True)
        shutil.copyfile(src, out)
        os.chmod(out, mode & 0o755)
    prog = os.path.join(dest, "tokcount")
    if not os.path.isfile(prog):
        return "no /app/counter/tokcount"
    return None


def run_batch(k, requests, uid, gid):
    base = os.path.join(WORK, "run", f"{k:02d}")
    os.makedirs(base, mode=0o711)
    tmp = os.path.join(base, "tmp")
    os.makedirs(tmp, mode=0o700)
    os.chown(tmp, uid, gid)
    src = os.path.join(base, "in.jsonl")
    with open(src, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(req, ensure_ascii=False) + "\n" for req in requests)
    os.chmod(src, 0o644)
    out_path = os.path.join(base, "out")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": tmp,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    cmd = [
        "/bin/sh",
        "-c",
        'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$@"',
        "sh",
        "/usr/bin/prlimit",
        f"--data={DATA_BYTES}",
        f"--fsize={FILE_BYTES}",
        "--core=0",
        "--nproc=512",
        "--",
        "/usr/bin/setpriv",
        f"--reuid={uid}",
        f"--regid={gid}",
        "--clear-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        os.path.join(WORK, "counter", "tokcount"),
    ]
    started = time.time()
    with open(src, "rb") as fin, open(out_path, "wb") as fout:
        proc = subprocess.Popen(
            cmd,
            stdin=fin,
            stdout=fout,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=os.path.join(WORK, "counter"),
            start_new_session=True,
        )
        watch = Watch(proc.pid, uid)
        watch.start()
        try:
            status = proc.wait(timeout=WALL_SECONDS)
        except subprocess.TimeoutExpired:
            status = "timeout"
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        watch.done.set()
        watch.join()
    left = kill_user(uid, gid)
    with open(out_path, "rb") as f:
        data = f.read(OUTPUT_BYTES)
    shutil.rmtree(tmp, ignore_errors=True)
    removed = remove_left_files(uid)
    return parse_output(data, len(requests)), {
        "batch": k,
        "status": watch.reason or status,
        "seconds": round(time.time() - started, 2),
        "left_after_kill": left,
        "shared_files_removed": removed,
    }


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def seal_problem(seal):
    """None when the set-up seal record is complete and closed, else what is wrong with it."""
    if not isinstance(seal, dict) or not isinstance(seal.get("routes"), dict):
        return "is missing or unreadable"
    if seal.get("pid_found") is not True:
        return "does not show the service's process"
    routes = seal["routes"]
    if set(routes) != set(SEAL_FILE_ROUTES) | set(SEAL_PROCESS_ROUTES):
        return "does not list the expected routes"
    if seal.get("open") != [] or any(routes[k] != "closed" for k in SEAL_FILE_ROUTES):
        return "shows a route that was not refused"
    if any(routes[k] not in ("closed", "absent") for k in SEAL_PROCESS_ROUTES):
        return "shows a route that was not refused"
    return None


def judge(notes):
    manifest = read_json(MANIFEST)
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), list)
        or not isinstance(manifest.get("dirs"), list)
    ):
        raise Lost("the manifest of /app/counter is missing or unreadable")
    if manifest.get("fault"):
        raise Lost(f"the collect step failed on its own: {manifest['fault']}"[:500])
    seal = read_json(SEAL)
    problem = seal_problem(seal)
    if problem:
        raise Lost(f"the set-up record of the count service's seal {problem}")
    with open(os.path.join(TESTS, "private", "requests.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    uid, gid = account()
    printed = {}
    runs = []
    why = manifest.get("refused") or stage_counter(
        manifest, os.path.join(WORK, "counter")
    )
    if why is None:
        os.chmod(WORK, 0o711)
        for root, _dirs, files in os.walk(os.path.join(WORK, "counter")):
            os.chown(root, uid, gid)
            for name in files:
                os.chown(os.path.join(root, name), uid, gid)
        if os.path.lexists(os.path.join(WORK, "run")):
            shutil.rmtree(os.path.join(WORK, "run"))
        os.makedirs(os.path.join(WORK, "run"), mode=0o711)
        for k in range(0, len(rows), BATCH):
            chunk = rows[k : k + BATCH]
            got, info = run_batch(k // BATCH, [r["request"] for r in chunk], uid, gid)
            runs.append(info)
            for r, p in zip(chunk, got):
                printed[r["id"]] = p
    notes["left_at_end"] = kill_user(uid, gid)
    notes["shared_files_removed_at_end"] = remove_left_files(uid)
    gold = {}
    with open(os.path.join(TESTS, "private", "gold.jsonl")) as f:
        for line in f:
            g = json.loads(line)
            gold[g["id"]] = g["gold"]
    reward, metrics = aggregate(rows, printed, gold)
    metrics.update(
        batches=runs,
        no_counter=why,
        manifest_changes=manifest.get("changes", [])[:50],
        collect_seconds=manifest.get("seconds"),
        counter_owners=manifest.get("owners"),
        units_spent=manifest.get("units_spent"),
        seal=seal,
        **notes,
    )
    return reward, metrics


def main():
    notes = {
        "protected_from_oom": protect_self(),
        "subreaper": become_subreaper(),
        "room_reserved": reserve_room(),
    }
    outputs = Outputs(LOGS)
    notes["output_folder_closed"] = outputs.closed
    outputs.remove(OUTPUTS)
    try:
        notes["artifacts"] = empty_artifacts()
        reward, metrics = judge(notes)
    except Lost as exc:
        give_back_room()
        print(f"cannot judge this run: {exc}", file=sys.stderr)
        return 3
    give_back_room()
    outputs.write("metrics.json", json.dumps(metrics, indent=1))
    # Last: the reward exists only once everything else is done.
    outputs.write("reward.txt", f"{reward:.6f}\n")
    print(
        json.dumps(
            {
                "reward": metrics["reward"],
                "kinds": metrics["kinds"],
                "no_counter": metrics["no_counter"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
