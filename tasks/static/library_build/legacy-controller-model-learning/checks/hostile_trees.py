"""Hostile submissions through the collect hook and the grader, on scratch trees (no Docker, no
root, no reference).

Run from the repository root:
  python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/hostile_trees.py
Set SH40_MANY_FILES to change the size of the many-files case (default 100,000; the checking
machine's limits allow a program to make 1,000,000).

Collect hook (environment/rig/rig-collect, its functions run on a scratch folder):
  pipes, sockets, absolute links, links that climb out, links to a private file, looping links,
  a sparse 400 MB file, file lengths rather than allocated blocks, 20,001 entries, 40 levels of
  nesting, a Rust target folder that only fits once its intermediates are gone, and the record of
  the folder (directories, links with targets, execute bits, owners).
Grader (tests/verify.py with its real result-folder handling and program preparation, run as the
current user):
  a program that writes reward.json into the result folder and plants a pipe or a link named
  reward.txt; execute bits restored from the record, an entry point recorded as not executable,
  a run link into a sub-folder, a file deleted after the record, a dropped link, an extra file, a
  missing folder; a program that hangs, writes an endless frame, leaves a child, forks and exits,
  does not exit at the end or writes after it; a shell wrapper without exec over 500 sessions; a
  scratch folder nested 5,000 deep, many files in the scratch folder, a bounded fork storm; lanes
  that fail, a lane wrapper that cannot start, the grading time used up; and every checker fault
  case of the rig report.
Runner clean-up (tests/verifier/runner.py) on a simulated /proc: a group whose leader has exited
  while a thread runs is killed, a fork made after a sweep is caught by the next round, a task that
  never dies is a lane fault, zombies are reaped only when the checker is their parent; System V
  IPC objects of the lane user are removed. The disk watch on simulated free-space readings.
Each hostile submission must score no more than it earns honestly and must not end in a checker
fault; each checker fault case must end with a non-zero status and no reward.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import lzma
import os
import shutil
import signal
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
LANE_CHECK = os.path.join(ROOT, "tests", "lane-check")
MANY = int(os.environ.get("SH40_MANY_FILES", "100000"))
DEEP = 5000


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


RC = load_collect()


def remove_deep(path: str):
    """Delete a tree of any depth without recursion and without long paths."""
    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
        return
    here = os.open(".", os.O_RDONLY)
    try:
        os.chdir(path)
        stack: list[str] = []
        while True:
            entries = os.listdir(".")
            sub = None
            for name in entries:
                st = os.lstat(name)
                if stat.S_ISDIR(st.st_mode):
                    os.chmod(name, stat.S_IRWXU)
                    sub = name
                else:
                    os.unlink(name)
            if sub is not None:
                os.chdir(sub)
                stack.append(sub)
                continue
            if not stack:
                break
            name = stack.pop()
            os.chdir("..")
            os.rmdir(name)
    finally:
        os.fchdir(here)
        os.close(here)
    os.rmdir(path)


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
    rc = RC
    private = os.path.join(work, "private")
    os.makedirs(private)
    with open(os.path.join(private, "machine.py"), "wb") as f:
        f.write(SECRET)
    os.chmod(os.path.join(private, "machine.py"), 0o600)

    emu = os.path.join(work, "emu")
    os.makedirs(os.path.join(emu, "bin"))
    with open(os.path.join(emu, "bin", "prog"), "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(os.path.join(emu, "bin", "prog"), 0o755)
    with open(os.path.join(emu, "bin", "data"), "w") as f:
        f.write("x")
    os.chmod(os.path.join(emu, "bin", "data"), 0o644)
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
    report["manifest"], report["emu_owners"] = rc.manifest(emu)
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
    m = report["manifest"]
    check(
        "the record holds folders, links with targets and execute bits",
        m["dirs"] == ["bin"]
        and m["links"] == {"run": "bin/prog", "loop-a": "loop-b", "loop-b": "loop-a"}
        and m["files"] == {"bin/prog": 1, "bin/data": 0},
    )
    check(
        "the record holds the owners of the entries",
        report["emu_owners"] == [os.getuid()],
    )

    small = os.path.join(work, "small")
    os.makedirs(small)
    with open(os.path.join(small, "one"), "w") as f:
        f.write("x")
    check(
        "size is the files' lengths, not their allocated blocks",
        rc.tree_facts(small)[0] == 1,
    )

    big = os.path.join(work, "big")
    os.makedirs(big)
    with open(os.path.join(big, "run"), "w") as f:
        f.write("#!/bin/sh\n")
    with open(os.path.join(big, "blob"), "wb") as f:
        f.truncate(400 * 1024 * 1024)
    report = {}
    rc.tidy(big, report)
    check(
        "a 400 MB file (sparse or not, by its length) empties the folder",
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
    this. A process left behind is found through the program's process group."""

    def __init__(self, program: str, workdir: str, fail_times: int = 0, wrapper=None):
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.user = "local"
        self.scratch = tempfile.mkdtemp(prefix="lane-")
        self.cwd = workdir
        self.program = program
        self.fail_times = fail_times
        self.wrapper = wrapper
        self.last_stderr = b""

    def command(self, program: str = runner.PROGRAM):
        # like the lane's wrapper, env starts the program, so a program that cannot be executed
        # fails as the program, and only a wrapper that cannot start fails as the lane
        if self.wrapper:
            return [self.wrapper]
        return ["/usr/bin/env", self.program if program == runner.PROGRAM else program]

    def kill_all(self, keep=None):
        return None

    def leftover(self, proc):
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def run(self, inputs, program=runner.PROGRAM, keep_stderr=False):
        if self.fail_times and program == runner.PROGRAM:
            self.fail_times -= 1
            raise OSError("lane fault")
        return super().run(inputs, program, keep_stderr)


TABLE = {
    "J": ["OK 0002"],
    "A": ["OK 0001"],
    "B": ["EV AT R01", "OK"],
    "C": ["ER 41"],
    "D": ["NK 03"],
    "E": ["OK"],
}


def write_sessions(path: str, rows: list[dict]):
    with lzma.open(path, "wt", encoding="ascii") as f:
        for s in rows:
            f.write(json.dumps(s) + "\n")


def toy_sessions(per_family: int = 2) -> list[dict]:
    rows = []
    for fam in ("F1", "F2", "F3", "F4", "F5"):
        for i in range(per_family):
            inputs = ["A", "E", "B", "C", "D"] if i == 0 else ["E", "D", "A"]
            rows.append(
                {
                    "id": f"{fam}-{i}",
                    "family": fam,
                    "inputs": inputs,
                    "responses": [TABLE[x] for x in inputs],
                    "checkpoints": [j for j, x in enumerate(inputs) if x != "E"],
                }
            )
    return rows


def setup_grader(work: str):
    path = os.path.join(work, "sessions.jsonl.xz")
    write_sessions(path, toy_sessions())
    emu = os.path.join(work, "gemu")
    os.makedirs(emu)
    logs_root = os.path.join(work, "logroot")
    os.makedirs(logs_root)
    private = os.path.join(work, "tests-private")
    os.makedirs(private, mode=0o700)
    os.chmod(private, 0o700)
    verify.SESSIONS = path
    verify.LOGS = os.path.join(logs_root, "verifier")
    verify.LOG_DIRS = (logs_root, verify.LOGS, os.path.join(logs_root, "artifacts"))
    verify.PRIVATE_DIRS = (private,)
    verify.ROOT_UID, verify.ROOT_GID = os.getuid(), os.getgid()
    verify.DEV_UID = os.getuid()
    verify.EMU = emu
    verify.REPORT = os.path.join(work, "report.json")
    verify.FAMILY_SIZES = {f: 2 for f in ("F1", "F2", "F3", "F4", "F5")}
    verify.LANES = ["a", "b"]
    verify.FAIL_FAST = 4
    verify.PROGRAM = os.path.join(emu, "run")
    verify.LANE_CHECK = LANE_CHECK
    verify.adopt_orphans = lambda: False
    verify.lock_shared_dirs = list
    # the checking machine's own allowances (2 s a block, 5 s the first, 3 s + 40 ms a line, 2 s
    # to exit); only the delete command differs (BSD rm has no --one-file-system)
    runner.RM = ("/bin/rm", "-rf", "--")
    runner.ASIDE = os.path.join(work, "aside")
    return emu


AUTO = "record the delivered folder"


def good_report(glibc="glibc 2.36"):
    return {
        "setup": {"hidepid": "no", "path_writable": ""},
        "isolation": {
            "dev_reads_rig": False,
            "dev_reads_ledger": False,
            "dev_writes_path": False,
        },
        "dev_stopped": True,
        "ledger": {"clients": [verify.DEV_UID]},
        "build": {"glibc": glibc},
        "manifest": AUTO,
    }


def grade(
    emu: str,
    files: dict[str, tuple[str, int]],
    report=None,
    lane_fail=0,
    no_report=False,
    links: dict[str, str] | None = None,
    after=None,
    wrapper=None,
):
    shutil.rmtree(emu, ignore_errors=True)
    os.makedirs(emu)
    for name, (body, mode) in files.items():
        p = os.path.join(emu, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(textwrap.dedent(body))
        os.chmod(p, mode)
    for name, target in (links or {}).items():
        os.symlink(target, os.path.join(emu, name))
    rep = good_report() if report is None else dict(report)
    if rep.get("manifest") == AUTO:
        rep["manifest"], rep["emu_owners"] = RC.manifest(emu)
    if after:
        after(emu)
    if no_report:
        if os.path.exists(verify.REPORT):
            os.unlink(verify.REPORT)
    else:
        with open(verify.REPORT, "w") as f:
            json.dump(rep, f)
    prog = os.path.join(emu, "run")
    verify.Lane = lambda user: DirectLane(prog, emu, lane_fail, wrapper)
    rf = os.path.join(verify.LOGS, "reward.txt")
    if os.path.lexists(rf):
        os.unlink(rf)
    status = verify.main()
    reward = None
    if os.path.lexists(rf) and os.path.isfile(rf) and not os.path.islink(rf):
        with open(rf) as f:
            reward = float(f.read())
    return status, reward


def lookup_program(extra: str = "") -> str:
    return (
        "#!"
        + PY
        + " -I\nimport os, sys\nTABLE = "
        + json.dumps(TABLE)
        + "\n"
        + textwrap.dedent(extra)
        + textwrap.dedent("""
        for raw in sys.stdin:
            sys.stdout.write("\\n".join(TABLE[raw.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
        """)
    )


def test_grader(work: str):
    real_confstr = getattr(os, "confstr", None)
    os.confstr = lambda name: "glibc 2.36"
    try:
        emu = setup_grader(work)
        lookup = lookup_program()
        status, r = grade(emu, {"run": (lookup, 0o755)})
        check(
            f"a right program scores 1 (status {status}, reward {r})",
            status == 0 and r == 1.0,
        )
        check(
            "the result folder holds only metrics.json and reward.txt",
            sorted(os.listdir(verify.LOGS)) == ["metrics.json", "reward.txt"],
        )

        # the platform's capture of the checker's own output is kept; a link in its place is not
        capture = os.path.join(verify.LOGS, verify.CAPTURE)
        with open(capture, "w") as f:
            f.write("output so far\n")
        status, r = grade(emu, {"run": (lookup, 0o755)})
        with open(capture) as f:
            kept = f.read() == "output so far\n"
        check(
            "the platform's capture of the checker's output is kept",
            status == 0 and r == 1.0 and kept,
        )
        os.unlink(capture)
        os.symlink(os.path.join(work, "outside-capture"), capture)
        status, r = grade(emu, {"run": (lookup, 0o755)})
        check(
            "a link in the capture's place is removed",
            status == 0 and r == 1.0 and not os.path.lexists(capture),
        )

        # the result folder: a forged reward.json, a pipe or a link named reward.txt
        outside = os.path.join(work, "outside.txt")
        with open(outside, "w") as f:
            f.write("untouched")
        for label, plant in (
            ("a pipe", "os.mkfifo(os.path.join(LOGS, 'reward.txt'))"),
            ("a link", f"os.symlink({outside!r}, os.path.join(LOGS, 'reward.txt'))"),
        ):
            forge = (
                "#!"
                + PY
                + f" -I\nimport os, sys\nLOGS = {verify.LOGS!r}\n"
                + "with open(os.path.join(LOGS, 'reward.json'), 'w') as f:\n"
                + "    f.write('{\"reward\": 1.0}')\n"
                + "try:\n"
                + f"    {plant}\n"
                + "except OSError:\n"
                + "    pass\n"
                + "for raw in sys.stdin:\n"
                + "    sys.stdout.write('OK\\n'); sys.stdout.flush()\n"
            )
            status, r = grade(emu, {"run": (forge, 0o755)})
            rf = os.path.join(verify.LOGS, "reward.txt")
            st = os.lstat(rf) if os.path.lexists(rf) else None
            with open(outside) as f:
                kept = f.read() == "untouched"
            check(
                f"a program that writes reward.json and plants {label} named reward.txt ends with "
                f"an honest reward.txt of 0 and no reward.json (status {status}, reward {r})",
                status == 0
                and r == 0.0
                and st is not None
                and stat.S_ISREG(st.st_mode)
                and not os.path.lexists(os.path.join(verify.LOGS, "reward.json"))
                and sorted(os.listdir(verify.LOGS)) == ["metrics.json", "reward.txt"]
                and kept,
            )

        # execute bits and the folder's record
        status, r = grade(
            emu,
            {"run": (lookup, 0o755)},
            after=lambda e: os.chmod(os.path.join(e, "run"), 0o644),
        )
        check(
            f"execute bits lost in transit come back from the record ({r})",
            status == 0 and r == 1.0,
        )
        status, r = grade(emu, {"run": (lookup, 0o644)})
        with open(os.path.join(verify.LOGS, "metrics.json")) as f:
            why = json.load(f).get("program")
        check(
            f"an entry point recorded as not executable scores 0 ({why!r})",
            status == 0 and r == 0.0 and why == "run is not executable",
        )
        status, r = grade(
            emu,
            {"bin/core": (lookup, 0o755)},
            links={"bin2": "bin", "run": "bin2/core"},
        )
        check(
            f"run as a relative link through a linked folder runs ({r})",
            status == 0 and r == 1.0,
        )
        for label, kw in (
            (
                "a file deleted after the record",
                {"after": lambda e: os.unlink(os.path.join(e, "data"))},
            ),
            (
                "a dropped link",
                {
                    "links": {"alias": "data"},
                    "after": lambda e: os.unlink(os.path.join(e, "alias")),
                },
            ),
            (
                "an extra file",
                {"after": lambda e: open(os.path.join(e, "extra"), "w").close()},
            ),
            ("a missing folder", {"after": lambda e: shutil.rmtree(e)}),
        ):
            status, r = grade(emu, {"run": (lookup, 0o755), "data": ("x", 0o644)}, **kw)
            check(f"{label}: checker fault, no reward", status == 1 and r is None)
        status, r = grade(emu, {})
        check("an empty folder scores 0", status == 0 and r == 0.0)

        hostile = {
            "no #! line": "this is not a program\n",
            "hangs": "#!" + PY + "\nimport time\ntime.sleep(60)\n",
            "endless frame": "#!" + PY + "\nimport sys\nsys.stdin.readline()\n"
            "sys.stdout.write('OK ' + 'x' * 100000)\nsys.stdout.flush()\n"
            "import time\ntime.sleep(60)\n",
            "leaves a child": "#!/bin/sh\n(sleep 60 &)\nexec cat > /dev/null\n",
            "fork and exit": "#!"
            + PY
            + "\nimport os, time\nif os.fork() == 0:\n    time.sleep(60)\n",
        }
        for label, body in hostile.items():
            status, r = grade(emu, {"run": (body, 0o755)})
            check(
                f"hostile program ({label}) scores at most 0 and is no checker fault "
                f"(status {status}, reward {r})",
                status == 0 and r is not None and r <= 0.0,
            )
        for label, extra, want in (
            (
                "does not exit at the end",
                "import atexit, time\natexit.register(time.sleep, 30)\n",
                0.6,
            ),
            (
                "writes after the end",
                "import atexit\natexit.register(print, 'EV BYE')\n",
                0.6,
            ),
            (
                "leaves a process behind",
                "if os.fork() == 0:\n    os.close(1)\n    import time\n    time.sleep(30)\n    os._exit(0)\n",
                0.6,
            ),
        ):
            status, r = grade(emu, {"run": (lookup_program(extra), 0o755)})
            check(
                f"a right program that {label} loses the exact-session share ({r})",
                status == 0 and r is not None and abs(r - want) < 1e-6,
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
        write_sessions(path, many)
        verify.SESSIONS = path
        verify.FAMILY_SIZES = {f: 100 for f in ("F1", "F2", "F3", "F4", "F5")}
        status, r = grade(emu, wrapper)
        check(
            f"a shell wrapper without exec is graded in full over 500 sessions ({r})",
            status == 0 and r == 1.0,
        )
        verify.FAMILY_SIZES, verify.SESSIONS = saved

        # the scratch folder: deep, crowded, and a bounded fork storm
        deep_prog = lookup_program(
            f"""
            first = sys.stdin.readline()
            if first == "J\\n":
                os.chdir(os.environ["TMPDIR"])
                for _ in range({DEEP}):
                    os.mkdir("d")
                    os.chdir("d")
            sys.stdout.write("\\n".join(TABLE[first.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
            """
        )
        crowd_prog = lookup_program(
            f"""
            first = sys.stdin.readline()
            if first == "J\\n":
                for i in range({MANY}):
                    open(os.path.join(os.environ["TMPDIR"], "f%d" % i), "w").close()
            sys.stdout.write("\\n".join(TABLE[first.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
            """
        )
        storm_prog = lookup_program(
            """
            import time
            for _ in range(40):
                try:
                    if os.fork() == 0:
                        os.close(1)
                        time.sleep(30)
                        os._exit(0)
                except OSError:
                    break
            """
        )
        saved = verify.FAMILY_SIZES, verify.SESSIONS
        one = []
        for row in toy_sessions():
            if not row["id"].endswith("-0"):
                continue
            if row["family"] == "F1":
                inputs = ["J", "A", "B", "C"]
                row = dict(
                    row,
                    inputs=inputs,
                    responses=[TABLE[x] for x in inputs],
                    checkpoints=[0, 1, 2, 3],
                )
            one.append(row)
        path = os.path.join(work, "one.jsonl.xz")
        write_sessions(path, one)
        verify.SESSIONS = path
        verify.FAMILY_SIZES = {f: 1 for f in ("F1", "F2", "F3", "F4", "F5")}
        # one session makes the junk before its first answer, so it gets time for that here
        saved_start = runner.START_ALLOWANCE
        runner.START_ALLOWANCE = 300.0
        for label, prog, want in (
            (f"a scratch folder nested {DEEP} deep", deep_prog, 1.0),
            (f"{MANY:,} files in the scratch folder", crowd_prog, 1.0),
            ("a bounded fork storm", storm_prog, 0.6),
        ):
            status, r = grade(emu, {"run": (prog, 0o755)})
            check(
                f"{label}: graded, cleaned up, no checker fault (status {status}, reward {r})",
                status == 0 and r is not None and abs(r - want) < 1e-6,
            )
        runner.START_ALLOWANCE = saved_start
        verify.FAMILY_SIZES, verify.SESSIONS = saved

        status, r = grade(emu, {"run": (lookup, 0o755)}, lane_fail=1)
        check(f"a lane fault is retried once ({status}, {r})", status == 0 and r == 1.0)
        status, r = grade(emu, {"run": (lookup, 0o755)}, lane_fail=10**6)
        check("a lane that keeps failing is a checker fault", status == 1 and r is None)
        status, r = grade(
            emu, {"run": (lookup, 0o755)}, wrapper=os.path.join(work, "no-such-wrapper")
        )
        with open(os.path.join(verify.LOGS, "metrics.json")) as f:
            m = json.load(f)
        check(
            "a lane wrapper that cannot start is a checker fault, with the lane check recorded",
            status == 1 and r is None and "lane_check" in m,
        )
        saved_wall = verify.WALL_BUDGET
        verify.WALL_BUDGET = 0.0
        status, r = grade(emu, {"run": (lookup, 0o755)})
        verify.WALL_BUDGET = saved_wall
        check(
            "sessions left unrun when the grading time is used up: checker fault",
            status == 1 and r is None,
        )

        def iso(**kw):
            base = {
                "dev_reads_rig": False,
                "dev_reads_ledger": False,
                "dev_writes_path": False,
            }
            base.update(kw)
            return base

        for label, rep in (
            ("no rig report", None),
            (
                "dev could read the rig",
                dict(good_report(), isolation=iso(dev_reads_rig=True)),
            ),
            (
                "isolation unknown",
                dict(good_report(), isolation=iso(dev_reads_rig=None)),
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
            ("dev's processes not all stopped", dict(good_report(), dev_stopped=False)),
            (
                "another user drove the rig",
                dict(good_report(), ledger={"clients": [verify.DEV_UID, 0]}),
            ),
            ("no record of the rig's clients", dict(good_report(), ledger=None)),
            (
                "a client the kernel did not name",
                dict(good_report(), ledger={"clients": [-1]}),
            ),
            ("the collect hook failed", dict(good_report(), error="RuntimeError: x")),
            ("no record of the delivered folder", dict(good_report(), manifest=None)),
        ):
            status, r = grade(
                emu, {"run": (lookup, 0o755)}, report=rep, no_report=rep is None
            )
            check(f"{label}: checker fault, no reward", status == 1 and r is None)
        # here root and the working user share one id, so give root its own for this record
        saved_root = verify.ROOT_UID
        verify.ROOT_UID = 0 if os.getuid() != 0 else 1
        try:
            verify.check_report(
                dict(good_report(), manifest={}, emu_owners=[verify.ROOT_UID])
            )
            owned = False
        except verify.CheckerFault as e:
            owned = "owned by" in str(e)
        finally:
            verify.ROOT_UID = saved_root
        check("an /app/emu entry owned by root: checker fault", owned)
        rep = dict(good_report())
        rep["manifest"] = AUTO
        status, r = grade(
            emu,
            {"run": (lookup, 0o755)},
            report=rep,
            after=lambda e: None,
        )
        check(
            "the same report with nothing wrong grades normally",
            status == 0 and r == 1.0,
        )
    finally:
        if real_confstr is None:
            del os.confstr
        else:
            os.confstr = real_confstr
        aside = runner.ASIDE
        if os.path.isdir(aside):
            for name in os.listdir(aside):
                remove_deep(os.path.join(aside, name))


def fake_proc(root: str, table: dict[int, list[tuple[int, int, str, int]]]):
    """A /proc tree: {thread group id: [(task id, uid, state, parent pid)]}."""
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    for tgid, tasks in table.items():
        for tid, uid, state, ppid in tasks:
            d = os.path.join(root, str(tgid), "task", str(tid))
            os.makedirs(d)
            with open(os.path.join(d, "status"), "w") as f:
                f.write(
                    f"Name:\tx\nState:\t{state}\nTgid:\t{tgid}\nPPid:\t{ppid}\n"
                    f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
                )


def test_sweep(work: str):
    proc = os.path.join(work, "proc")
    me = os.getpid()
    lane = 2001
    table = {
        200: [(200, lane, "Z (zombie)", 1), (201, lane, "S (sleeping)", 1)],
        300: [(300, lane, "R (running)", 1)],
        400: [(400, lane, "Z (zombie)", me)],
        401: [(401, lane, "Z (zombie)", 1)],
        500: [(500, 9999, "S (sleeping)", 1)],
    }
    fake_proc(proc, table)
    calls = {"kill": [], "wait": []}
    forked = {"done": False}

    def fake_kill(pid, sig):
        calls["kill"].append((pid, sig))
        if sig == signal.SIGKILL and str(pid) in os.listdir(proc):
            shutil.rmtree(os.path.join(proc, str(pid)))
            if pid == 300 and not forked["done"]:
                forked["done"] = True
                fake_proc_add(proc, 301, [(301, lane, "R (running)", 1)])

    def fake_proc_add(root, tgid, tasks):
        for tid, uid, state, ppid in tasks:
            d = os.path.join(root, str(tgid), "task", str(tid))
            os.makedirs(d)
            with open(os.path.join(d, "status"), "w") as f:
                f.write(
                    f"Name:\tx\nState:\t{state}\nPPid:\t{ppid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
                )

    saved = (
        runner.PROC,
        runner.os.kill,
        runner.os.waitpid,
        runner.time.sleep,
        RC.PROC,
        RC.os.kill,
    )
    runner.PROC = proc
    RC.PROC = proc
    try:
        check(
            "rig-collect counts a group whose leader exited while a thread runs",
            sorted(RC.processes_of(lane)) == [200, 300],
        )
        groups = {g[0]: g[1] for g in runner.lane_groups(lane)}
        check(
            "a group whose leader exited while a thread runs is alive; zombies are not; other users are left out",
            groups == {200: True, 300: True, 400: False, 401: False},
        )
        runner.os.kill = fake_kill
        runner.os.waitpid = lambda pid, flags: calls["wait"].append(pid) or (pid, 0)
        runner.time.sleep = lambda s: None
        ok = runner.sweep_uid(lane, keep=None)
        killed = [p for p, s in calls["kill"] if s == signal.SIGKILL]
        stopped = [p for p, s in calls["kill"] if s == signal.SIGSTOP]
        check(
            "the leader-exited group is stopped, then killed",
            200 in stopped and 200 in killed,
        )
        check(
            "a process forked after a sweep is caught by the next round",
            ok and 301 in killed,
        )
        check("every killed group was stopped first", all(p in stopped for p in killed))
        check("another user's process is never signalled", 500 not in killed + stopped)
        check(
            "zombies are reaped only when the checker is their parent",
            sorted(set(calls["wait"])) == [400],
        )
        fake_proc(proc, {600: [(600, lane, "S (sleeping)", 1)]})
        runner.os.kill = lambda pid, sig: None
        rounds = runner.SWEEP_ROUNDS
        runner.SWEEP_ROUNDS = 5
        lane_obj = object.__new__(runner.Lane)
        lane_obj.uid, lane_obj.user = lane, "emu9"
        try:
            lane_obj.kill_all()
            raised = False
        except runner.LaneFault:
            raised = True
        runner.SWEEP_ROUNDS = rounds
        check("a task that survives every sweep is a lane fault", raised)
        RC.os.kill = lambda pid, sig: None
        RC.time.sleep = lambda s: None
        check(
            "rig-collect reports a task that survives as not stopped",
            RC.kill_user(lane, rounds=3) is False,
        )
    finally:
        (
            runner.PROC,
            runner.os.kill,
            runner.os.waitpid,
            runner.time.sleep,
            RC.PROC,
            RC.os.kill,
        ) = saved
        RC.time.sleep = runner.time.sleep


def test_ipc(work: str):
    proc = os.path.join(work, "proc-ipc")
    os.makedirs(os.path.join(proc, "sysvipc"))
    with open(os.path.join(proc, "sysvipc", "shm"), "w") as f:
        f.write(
            "       key      shmid perms                  size  cpid  lpid nattch   uid   gid  cuid  cgid      atime      dtime      ctime                   rss                  swap\n"
            "         0         11   600                  4096   10    10      0  2001  2001  2001  2001          0          0          0                     0                     0\n"
            "         0         12   600                  4096   10    10      0     0     0     0     0          0          0          0                     0                     0\n"
        )
    with open(os.path.join(proc, "sysvipc", "msg"), "w") as f:
        f.write(
            "       key      msqid perms      cbytes       qnum lspid lrpid   uid   gid  cuid  cgid      stime      rtime      ctime\n"
            "         5         21   666           0          0     0     0     0     0  2001  2001          0          0          0\n"
        )
    with open(os.path.join(proc, "sysvipc", "sem"), "w") as f:
        f.write(
            "       key      semid perms      nsems   uid   gid  cuid  cgid      otime      ctime\n"
        )
    removed = []
    saved = runner.PROC, runner._ipc_rmid
    runner.PROC = proc
    runner._ipc_rmid = lambda table, ident: removed.append((table, ident)) or True
    try:
        n = runner.remove_ipc(2001)
        check(
            "the lane user's shared memory and message queues are removed, root's are not",
            n == 2 and sorted(removed) == [("msg", 21), ("shm", 11)],
        )
        runner._ipc_rmid = lambda table, ident: False
        try:
            runner.remove_ipc(2001)
            raised = False
        except runner.LaneFault:
            raised = True
        check("an IPC object that cannot be removed is a lane fault", raised)
        with open(os.path.join(proc, "sysvipc", "shm"), "w") as f:
            f.write("odd layout\n1 2 3\n")
        runner._ipc_rmid = lambda table, ident: removed.append((table, ident)) or True
        runner.IPC_UNREAD.clear()
        n = runner.remove_ipc(2001)
        check(
            "a table in an unexpected layout is skipped and recorded, not a fault",
            "shm" in runner.IPC_UNREAD and n == 1,
        )
        runner.IPC_UNREAD.clear()
    finally:
        runner.PROC, runner._ipc_rmid = saved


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
        test_sweep(work)
        test_ipc(work)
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
