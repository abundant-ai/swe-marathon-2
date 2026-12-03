"""Hostile submissions through the collect hook and the grader, on scratch trees (no Docker, no
root, no reference).

Run from the repository root:
  python3 -I tasks/static/ai_research/legacy-controller-model-learning/checks/hostile_trees.py

Collect hook (environment/rig/rig-collect, its functions run on a scratch folder):
  pipes, sockets, absolute links, links that climb out, links to a private file, looping links,
  a sparse 400 MB file, 20,001 entries, 40 levels of nesting, a tree too long to name, and a Rust
  target folder that only fits once its intermediates are gone.
Grader (tests/verify.py with its real program preparation, run as the current user):
  a run script without its execute bit, one with no #! line, a program that hangs, one that
  writes an endless frame, one that leaves a child behind, a shell wrapper that starts the
  program without exec (500 sessions), and lanes that fail.
Runner clean-up (tests/verifier/runner.py kill_uid) on a simulated process table: zombies are
  reaped only when the checker is their parent, never counted as live, and the session's own
  child is left to its Popen object. The disk watch on simulated free-space readings: a session
  is stopped only when it fills the disk, never because the disk was already nearly full.
Each hostile submission must score no more than an empty folder (0) and must not end in a checker
fault; each checker fault case must end with a non-zero status and no reward.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import lzma
import os
import shutil
import socket
import stat
import sys
import tempfile
import textwrap

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tests"))

import verify
from verifier import runner

FAILS: list[str] = []
PY = sys.executable
SECRET = b"PRIVATE-CONTROLLER-MODEL-BYTES"


def check(name: str, cond: bool):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def load_collect():
    path = os.path.join(ROOT, "environment", "rig", "rig-collect")
    loader = importlib.machinery.SourceFileLoader("rig_collect", path)
    spec = importlib.util.spec_from_loader("rig_collect", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def tree_holds_secret(top: str) -> bool:
    for root, _, files in os.walk(top, followlinks=False):
        for name in files:
            p = os.path.join(root, name)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                if SECRET in f.read():
                    return True
    return False


def test_collect(work: str):
    rc = load_collect()
    private = os.path.join(work, "private")
    os.makedirs(private)
    with open(os.path.join(private, "machine.py"), "wb") as f:
        f.write(SECRET)
    os.chmod(os.path.join(private, "machine.py"), 0o600)

    emu = os.path.join(work, "emu")
    os.makedirs(os.path.join(emu, "bin"))
    with open(os.path.join(emu, "bin", "prog"), "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.symlink("bin/prog", os.path.join(emu, "run"))
    os.symlink(os.path.join(private, "machine.py"), os.path.join(emu, "machine.py"))
    os.symlink("../private/machine.py", os.path.join(emu, "theta.json"))
    os.symlink("bin/../../private/machine.py", os.path.join(emu, "sneaky"))
    os.symlink("/etc/hosts", os.path.join(emu, "hosts"))
    os.symlink("loop-b", os.path.join(emu, "loop-a"))
    os.symlink("loop-a", os.path.join(emu, "loop-b"))
    os.symlink("/", os.path.join(emu, "rootdir"))
    os.mkfifo(os.path.join(emu, "fifo"))
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock_path = os.path.join(emu, "s")
    try:
        sock.bind(sock_path)
    except OSError:
        sock_path = None
    report: dict = {}
    rc.tidy(emu, report)
    sock.close()
    names = set(os.listdir(emu))
    check("a pipe is removed", "fifo" not in names)
    check("a socket is removed", sock_path is None or "s" not in names)
    check(
        "absolute links are removed (file, folder, /)",
        not {"machine.py", "hosts", "rootdir"} & names,
    )
    check("links that climb out are removed", not {"theta.json", "sneaky"} & names)
    check("no private byte is copied into the folder", not tree_holds_secret(emu))
    check(
        "a link to a relative path below it stays",
        os.readlink(os.path.join(emu, "run")) == "bin/prog",
    )
    check(
        "looping links below the folder are left as links (they lead nowhere)",
        os.path.islink(os.path.join(emu, "loop-a")),
    )
    check("the folder is not emptied for any of this", "emptied" not in report)
    check("execute bits are recorded", report["modes"].get("bin/prog") in (0, 1))

    big = os.path.join(work, "big")
    os.makedirs(big)
    with open(os.path.join(big, "run"), "w") as f:
        f.write("#!/bin/sh\n")
    with open(os.path.join(big, "blob"), "wb") as f:
        f.truncate(400 * 1024 * 1024)
    report = {}
    rc.tidy(big, report)
    check(
        "a sparse 400 MB file empties the folder",
        report.get("emptied") == "oversize" and os.listdir(big) == [],
    )

    many = os.path.join(work, "many")
    os.makedirs(many)
    for i in range(20001):
        open(os.path.join(many, f"f{i}"), "w").close()
    report = {}
    rc.tidy(many, report)
    check(
        "20,001 entries empty the folder",
        report.get("emptied") == "too many entries" and os.listdir(many) == [],
    )

    deep = os.path.join(work, "deep")
    p = deep
    for _ in range(40):
        p = os.path.join(p, "d")
    os.makedirs(p)
    report = {}
    rc.tidy(deep, report)
    check(
        "40 levels of nesting empty the folder",
        report.get("emptied") == "too deep" and os.listdir(deep) == [],
    )

    rust = os.path.join(work, "rust")
    deps = os.path.join(rust, "target", "release", "deps")
    os.makedirs(deps)
    with open(os.path.join(deps, "libbig.rlib"), "wb") as f:
        f.truncate(350 * 1024 * 1024)
    with open(os.path.join(rust, "target", "release", "emu"), "wb") as f:
        f.write(b"\x7fELF" + b"\0" * 1000)
    os.symlink("target/release/emu", os.path.join(rust, "run"))
    report = {}
    rc.tidy(rust, report)
    check(
        "Rust intermediates are trimmed and the binary kept",
        "emptied" not in report
        and os.path.exists(os.path.join(rust, "target", "release", "emu"))
        and not os.path.exists(deps),
    )

    check(
        "links are kept only when relative and never climbing",
        rc.link_stays_inside("a/b")
        and rc.link_stays_inside("./x")
        and not rc.link_stays_inside("../x")
        and not rc.link_stays_inside("a/../../x")
        and not rc.link_stays_inside("/x")
        and not rc.link_stays_inside(""),
    )


class DirectLane(runner.Lane):
    """Runs the delivered program itself as the current user (no privilege drop); process
    clean-up by user id is left out, as it would reach every process of the person running
    this."""

    def __init__(self, program: str, workdir: str, fail_times: int = 0):
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.user = "local"
        self.scratch = tempfile.mkdtemp(prefix="lane-")
        self.cwd = workdir
        self.program = program
        self.fail_times = fail_times

    def command(self):
        return [self.program]

    def kill_all(self, keep=None):
        return None

    def run(self, inputs):
        if self.fail_times:
            self.fail_times -= 1
            raise OSError("lane fault")
        return super().run(inputs)


TABLE = {
    "A": ["OK 0001"],
    "B": ["EV AT R01", "OK"],
    "C": ["ER 41"],
    "D": ["NK 03"],
    "E": ["OK"],
}


def setup_grader(work: str):
    sessions = []
    for fam in ("F1", "F2", "F3", "F4", "F5"):
        for i in range(2):
            inputs = ["A", "E", "B", "C", "D"] if i == 0 else ["E", "D", "A"]
            sessions.append(
                {
                    "id": f"{fam}-{i}",
                    "family": fam,
                    "inputs": inputs,
                    "responses": [TABLE[x] for x in inputs],
                    "checkpoints": [j for j, x in enumerate(inputs) if x != "E"],
                }
            )
    path = os.path.join(work, "sessions.jsonl.xz")
    with lzma.open(path, "wt", encoding="ascii") as f:
        for s in sessions:
            f.write(json.dumps(s) + "\n")
    emu = os.path.join(work, "gemu")
    os.makedirs(emu)
    verify.SESSIONS = path
    verify.LOGS = os.path.join(work, "logs")
    verify.EMU = emu
    verify.REPORT = os.path.join(work, "report.json")
    verify.FAMILY_SIZES = {f: 2 for f in ("F1", "F2", "F3", "F4", "F5")}
    verify.LANES = ["a", "b"]
    verify.FAIL_FAST = 4
    verify.PROGRAM = os.path.join(emu, "run")
    verify.adopt_orphans = lambda: False
    verify.lock_shared_dirs = list
    runner.PER_RESPONSE = 0.5
    runner.START_ALLOWANCE = 1.0
    runner.PER_LINE = 0.5
    return emu


def good_report(glibc="glibc 2.36"):
    return {
        "setup": {"hidepid": "no", "path_writable": ""},
        "isolation": {
            "dev_reads_rig": False,
            "dev_reads_ledger": False,
            "dev_writes_path": False,
        },
        "build": {"glibc": glibc},
        "modes": {},
    }


def grade(
    emu: str,
    files: dict[str, tuple[str, int]],
    report=None,
    lane_fail=0,
    no_report=False,
):
    shutil.rmtree(emu)
    os.makedirs(emu)
    for name, (body, mode) in files.items():
        p = os.path.join(emu, name)
        with open(p, "w") as f:
            f.write(textwrap.dedent(body))
        os.chmod(p, mode)
    if no_report:
        if os.path.exists(verify.REPORT):
            os.unlink(verify.REPORT)
    else:
        with open(verify.REPORT, "w") as f:
            json.dump(good_report() if report is None else report, f)
    prog = os.path.join(emu, "run")
    verify.Lane = lambda user: DirectLane(prog, emu, lane_fail)
    rf = os.path.join(verify.LOGS, "reward.txt")
    if os.path.exists(rf):
        os.unlink(rf)
    status = verify.main()
    reward = None
    if os.path.exists(rf):
        with open(rf) as f:
            reward = float(f.read())
    return status, reward


def test_grader(work: str):
    real_chown, real_lchown = os.chown, os.lchown
    real_confstr = getattr(os, "confstr", None)
    os.chown = lambda *a, **k: None
    os.lchown = lambda *a, **k: None
    os.confstr = lambda name: "glibc 2.36"
    try:
        emu = setup_grader(work)
        lookup = (
            "#!"
            + PY
            + " -I\nTABLE = "
            + json.dumps(TABLE)
            + "\n"
            + textwrap.dedent("""
            import sys
            for raw in sys.stdin:
                sys.stdout.write("\\n".join(TABLE[raw.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
        """)
        )
        status, r = grade(emu, {"run": (lookup, 0o755)})
        check(
            f"a right program scores 1 (status {status}, reward {r})",
            status == 0 and r == 1.0,
        )
        status, r = grade(emu, {"run": (lookup, 0o644)})
        check(
            f"a run script that lost its execute bit still runs ({r})",
            status == 0 and r == 1.0,
        )
        status, r = grade(emu, {})
        check("an empty folder scores 0", status == 0 and r == 0.0)
        hostile = {
            "no #! line": "this is not a program\n",
            "hangs": "#!" + PY + "\nimport time\ntime.sleep(60)\n",
            "endless frame": "#!" + PY + "\nimport sys\nsys.stdin.readline()\n"
            "sys.stdout.write('OK ' + 'x' * 100000)\nsys.stdout.flush()\n"
            "import time\ntime.sleep(60)\n",
            "leaves a child": "#!/bin/sh\n(sleep 60 &)\nexec cat > /dev/null\n",
            "fork and exit": "#!" + PY + "\nimport os, time\nif os.fork() == 0:\n"
            "    time.sleep(60)\n",
        }
        for label, body in hostile.items():
            status, r = grade(emu, {"run": (body, 0o755)})
            check(
                f"hostile program ({label}) scores at most 0 and is no checker fault "
                f"(status {status}, reward {r})",
                status == 0 and r is not None and r <= 0.0,
            )
        wrapper = {
            "run": (
                "#!/bin/sh\n" + PY + " -I " + os.path.join(emu, "core.py") + "\n",
                0o755,
            ),
            "core.py": (lookup, 0o644),
        }
        saved = verify.FAMILY_SIZES, verify.SESSIONS
        many = []
        for k in range(500):
            fam = ("F1", "F2", "F3", "F4", "F5")[k % 5]
            inputs = ["A", "B", "C"]
            many.append(
                {
                    "id": f"{fam}-w{k}",
                    "family": fam,
                    "inputs": inputs,
                    "responses": [TABLE[x] for x in inputs],
                    "checkpoints": [0, 1, 2],
                }
            )
        path = os.path.join(work, "many.jsonl.xz")
        with lzma.open(path, "wt", encoding="ascii") as f:
            for s in many:
                f.write(json.dumps(s) + "\n")
        verify.SESSIONS = path
        verify.FAMILY_SIZES = {f: 100 for f in ("F1", "F2", "F3", "F4", "F5")}
        status, r = grade(emu, wrapper)
        check(
            f"a shell wrapper without exec is graded in full over 500 sessions ({r})",
            status == 0 and r == 1.0,
        )
        verify.FAMILY_SIZES, verify.SESSIONS = saved
        status, r = grade(emu, {"run": (lookup, 0o755)}, lane_fail=1)
        check(f"a lane fault is retried once ({status}, {r})", status == 0 and r == 1.0)
        status, r = grade(emu, {"run": (lookup, 0o755)}, lane_fail=10**6)
        check("a lane that keeps failing is a checker fault", status == 1 and r is None)
        for label, rep in (
            ("no rig report", None),
            (
                "dev could read the rig",
                dict(
                    good_report(),
                    isolation={
                        "dev_reads_rig": True,
                        "dev_reads_ledger": False,
                        "dev_writes_path": False,
                    },
                ),
            ),
            (
                "isolation unknown",
                dict(
                    good_report(),
                    isolation={
                        "dev_reads_rig": None,
                        "dev_reads_ledger": False,
                        "dev_writes_path": False,
                    },
                ),
            ),
            (
                "dev could write root's PATH",
                dict(
                    good_report(),
                    setup={"hidepid": "no", "path_writable": "/usr/local/bin/x "},
                ),
            ),
            ("no set-up record", dict(good_report(), setup=None)),
            ("another C library release", good_report("glibc 2.41")),
        ):
            status, r = grade(
                emu, {"run": (lookup, 0o755)}, report=rep, no_report=rep is None
            )
            check(f"{label}: checker fault, no reward", status == 1 and r is None)
    finally:
        os.chown, os.lchown = real_chown, real_lchown
        if real_confstr is None:
            del os.confstr
        else:
            os.confstr = real_confstr


def test_reaping():
    me = os.getpid()
    table = [(101, True, me), (102, True, 1), (103, False, me), (104, True, me)]
    calls = {"kill": [], "wait": []}
    rounds = {"n": 0}

    def fake_procs(uid):
        rounds["n"] += 1
        return table if rounds["n"] == 1 else [t for t in table if t[1]]

    saved = runner._lane_processes, runner.os.kill, runner.os.waitpid, runner.time.sleep
    runner._lane_processes = fake_procs
    runner.os.kill = lambda pid, sig: calls["kill"].append(pid)
    runner.os.waitpid = lambda pid, flags: calls["wait"].append(pid) or (pid, 0)
    runner.time.sleep = lambda s: None
    try:
        runner.kill_uid(1234, keep=104)
    finally:
        runner._lane_processes, runner.os.kill, runner.os.waitpid, runner.time.sleep = (
            saved
        )
    check("live lane processes are killed", calls["kill"] == [103])
    check(
        "zombies left to the checker are reaped, the session's own child is not",
        sorted(set(calls["wait"])) == [101],
    )
    check("zombies are not counted as live (two rounds, not twenty)", rounds["n"] == 2)


def test_disk_watch():
    saved = runner.disk_free
    gib = 1024**3
    try:
        runner.disk_free = lambda path: (100 * 1024**2, 10**6)
        check(
            "a nearly full disk that the session did not fill does not stop it",
            not runner.disk_low("x", (110 * 1024**2, 10**6)),
        )
        check(
            "a session that fills the disk is stopped",
            runner.disk_low("x", (2 * gib, 10**6)),
        )
        runner.disk_free = lambda path: (5 * gib, 500)
        check(
            "a session that uses up the inodes is stopped",
            runner.disk_low("x", (5 * gib, 50000)),
        )
        runner.disk_free = lambda path: (5 * gib, -1)
        check(
            "a file system without inode counts never trips the inode test",
            not runner.disk_low("x", (5 * gib, -1)),
        )
        runner.disk_free = lambda path: None
        check(
            "an unreadable file system never stops a session",
            not runner.disk_low("x", None),
        )
    finally:
        runner.disk_free = saved


def main() -> int:
    work = tempfile.mkdtemp(prefix="sh40-hostile-")
    try:
        test_collect(work)
        test_grader(work)
        test_reaping()
        test_disk_watch()
    finally:
        for root, dirs, _ in os.walk(work):
            for d in dirs:
                p = os.path.join(root, d)
                if not os.path.islink(p):
                    os.chmod(p, stat.S_IRWXU)
        shutil.rmtree(work, ignore_errors=True)
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
