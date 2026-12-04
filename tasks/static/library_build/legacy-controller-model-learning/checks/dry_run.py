"""Local dry run of the grader on hand-written fixtures (no Docker, no root, no reference).

Run from the repository root: python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/dry_run.py

Every fixture is written from the condition it checks, not from the reference controller's output:
frame grammar, window credit, the session score (0.6 x checkpoint share x step share + 0.4 exact), fixed denominators, the lockstep runner's
stops (slow, exit, malformed, unflushed, extra frames), how a program ends once its input closes
(clean, extra output, no exit, a process left behind), a lane wrapper that cannot start, and the
grader end to end with toy programs. Process clean-up by user id is replaced by a no-op here: on a
workstation it would reach every process of the person running the check.
"""

from __future__ import annotations

import json
import lzma
import os
import shutil
import sys
import tempfile
import textwrap

TESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
sys.path.insert(0, os.path.abspath(TESTS))

import verify
from verifier import runner, score

PY = sys.executable
FAILS: list[str] = []
LANE_CHECK = os.path.join(os.path.abspath(TESTS), "lane-check")


def check(name: str, cond: bool):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


class LocalLane(runner.Lane):
    """Runs a toy program directly as the current user; no privilege drop, no kill by uid. A
    process left behind is found through the program's process group."""

    def __init__(
        self, program: str, workdir: str, user: str = "", wrapper: str | None = None
    ):
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.user = "local"
        self.scratch = tempfile.mkdtemp(prefix="lane-")
        self.cwd = workdir
        self.program = program
        self.wrapper = wrapper
        self.last_stderr = b""

    def command(self, program: str = runner.PROGRAM):
        if self.wrapper:
            return [self.wrapper]
        return [PY, "-I", self.program] if program == runner.PROGRAM else [program]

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


def toy(workdir: str, name: str, body: str) -> str:
    path = os.path.join(workdir, name)
    with open(path, "w") as f:
        f.write(textwrap.dedent(body))
    return path


def test_score():
    for frame, want in (
        ("OK", True),
        ("OK 0001", True),
        ("ER 41", True),
        ("NK 03", True),
        ("BZ", True),
        ("ER 4", False),
        ("NK 1x", False),
        ("OKAY", False),
        ("EV AT R01", False),
        ("BZ ", False),
        ("", False),
        ("ER 041", False),
    ):
        check(f"is_final({frame!r}) == {want}", score.is_final(frame) == want)
    check("DT is intermediate", score.is_intermediate("DT 41"))
    check("final OK is not intermediate", not score.is_intermediate("OK"))
    ref = [["OK"], ["OK 0001"], ["EV AT R01", "OK"], ["ER 41"], ["NK 03"], ["OK"]]
    cps = [1, 3, 4]
    check(
        "all match earns every checkpoint",
        score.session_credit(ref, list(ref), cps) == 3,
    )
    wrong0 = [["NK 01"]] + ref[1:]
    check(
        "a miss at step 0 voids windows reaching it (cp 1 and 3), not cp 4",
        score.session_credit(ref, wrong0, cps) == 1,
    )
    none4 = ref[:4] + [None, ["OK"]]
    check(
        "an unanswered checkpoint earns nothing",
        score.session_credit(ref, none4, cps) == 2,
    )
    reorder = [["OK"], ["OK 0001"], ["OK", "EV AT R01"], ["ER 41"], ["NK 03"], ["OK"]]
    check(
        "frame order matters (cp 3 and 4 see step 2; cp 1 does not)",
        score.session_credit(ref, reorder, cps) == 1,
    )
    short = ref[:2]
    check(
        "steps never answered never match", score.session_credit(ref, short, cps) == 1
    )
    check(
        "an exact session that ends cleanly scores 1",
        score.session_score(ref, list(ref), cps, "eof-clean") == 1.0,
    )
    check(
        "an exact session that does not exit loses the exact-session share (0.6)",
        abs(score.session_score(ref, list(ref), cps, "eof-no-exit") - 0.6) < 1e-12,
    )
    off_window = [["NK 99"]] + ref[1:]
    check(
        "a wrong block outside every window still costs: 0.6 x 1 x 5/6",
        abs(score.session_score(ref, off_window, [4], "eof-clean") - 0.6 * 5 / 6)
        < 1e-12,
    )
    check(
        "the last block wrong (outside every window) with a clean end: 0.6 x 1 x 5/6",
        abs(
            score.session_score(ref, ref[:5] + [["BZ"]], cps, "eof-clean") - 0.6 * 5 / 6
        )
        < 1e-12,
    )
    padded = list(ref)
    padded[0] = ref[0] + [score.EXTRA_OUTPUT]
    check(
        "output past a final frame makes that step a mismatch",
        abs(score.session_score(ref, padded, [4], "eof-clean") - 0.6 * 5 / 6) < 1e-12,
    )
    check(
        "unanswered trailing steps count: 0.6 x 1/3 x 2/6 with no clean end",
        abs(score.session_score(ref, short, cps, "closed-at-2") - 0.6 * 1 / 3 * 2 / 6)
        < 1e-12,
    )
    every = [r[:-1] + ["ER 01" if r[-1] != "ER 01" else "ER 02"] for r in ref]
    for t in cps:
        for i in range(max(0, t - score.WINDOW), t + 1):
            every[i] = ref[i]
    check(
        "right inside every window, wrong elsewhere: well below 0.6",
        score.session_score(ref, every, cps, "eof-clean") < 0.6,
    )
    sizes = {"F1": 2, "F2": 2, "F3": 2, "F4": 2, "F5": 2}
    full = {f: [1.0, 1.0] for f in sizes}
    check("full marks give 1", abs(score.reward(full, sizes) - 1.0) < 1e-12)
    half = dict(full, F2=[1.0])
    check(
        "a session never run counts 0 against the fixed count",
        abs(score.reward(half, sizes) - (1 - score.WEIGHTS["F2"] / 100 * 0.5)) < 1e-12,
    )
    check("weights sum to 100", sum(score.WEIGHTS.values()) == 100)


def test_runner(work: str):
    runner.PER_RESPONSE = 0.5
    runner.START_ALLOWANCE = 0.5
    runner.PER_LINE = 0.5
    runner.EOF_GRACE = 0.5
    runner.RM = ("/bin/rm", "-rf", "--")
    runner.ASIDE = os.path.join(work, "aside")
    good = toy(
        work,
        "good.py",
        """
        import sys
        for raw in sys.stdin:
            line = raw.rstrip("\\n")
            out = ["EV E", "NK 01"] if line == "X" else ["OK " + line]
            sys.stdout.write("\\n".join(out) + "\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(good, work).run(["A", "X", "B"])
    check(
        f"lockstep answers every line and the program ends cleanly ({end})",
        ans == [["OK A"], ["EV E", "NK 01"], ["OK B"]] and end == "eof-clean",
    )
    hang = toy(
        work,
        "hang.py",
        """
        import sys, time
        sys.stdin.readline(); sys.stdout.write("OK\\n"); sys.stdout.flush()
        sys.stdin.readline(); time.sleep(30)
    """,
    )
    ans, end = LocalLane(hang, work).run(["A", "B", "C"])
    check(
        "a slow answer ends the session",
        ans == [["OK"], None, None] and end == "slow-at-1",
    )
    quit_ = toy(
        work,
        "quit.py",
        """
        import sys
        for _ in range(2):
            sys.stdin.readline(); sys.stdout.write("OK\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(quit_, work).run(["A", "B", "C", "D"])
    check(
        "an exit ends the session",
        ans[:2] == [["OK"], ["OK"]]
        and ans[2] is None
        and end.startswith(("exited-at-2", "closed-at-2", "closed-at-3")),
    )
    bad = toy(
        work,
        "bad.py",
        """
        import sys
        sys.stdin.readline(); sys.stdout.write("HELLO\\n"); sys.stdout.flush()
        sys.stdin.readline()
    """,
    )
    ans, end = LocalLane(bad, work).run(["A", "B"])
    check(
        "a malformed frame ends the session",
        ans == [None, None] and end == "malformed-at-0",
    )
    noflush = toy(
        work,
        "noflush.py",
        """
        import sys, time
        for raw in sys.stdin:
            sys.stdout.write("OK\\n")
        time.sleep(30)
    """,
    )
    ans, end = LocalLane(noflush, work).run(["A", "B"])
    check("an unflushed answer is not an answer", ans[0] is None and end == "slow-at-0")
    double = toy(
        work,
        "double.py",
        """
        import sys
        for raw in sys.stdin:
            line = raw.rstrip("\\n")
            sys.stdout.write("OK " + line + "\\nOK " + line + "\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(double, work).run(["A", "B", "C"])
    x = score.EXTRA_OUTPUT
    check(
        f"a frame past a final frame is the emitting step's mismatch, every step ({end})",
        ans == [["OK A", x], ["OK B", x], ["OK C", x]] and end == "eof-extra-output",
    )
    trailer = toy(
        work,
        "trailer.py",
        """
        import sys
        for raw in sys.stdin:
            line = raw.rstrip("\\n")
            sys.stdout.write("OK " + line + "\\n"); sys.stdout.flush()
            if line == "B":
                sys.stdout.write("EV AT PK\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(trailer, work).run(["A", "B", "C"])
    check(
        f"a fabricated event written after the final frame, in its own write ({end})",
        ans == [["OK A"], ["OK B", x], ["OK C"]] and end == "eof-clean",
    )
    late = toy(
        work,
        "late.py",
        """
        import sys
        for raw in sys.stdin:
            sys.stdout.write("OK\\n"); sys.stdout.flush()
        sys.stdout.write("EV BYE\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(late, work).run(["A", "B"])
    check(
        f"output after the input ends is extra output ({end})",
        end == "eof-extra-output",
    )
    stay = toy(
        work,
        "stay.py",
        """
        import sys, time
        for raw in sys.stdin:
            sys.stdout.write("OK\\n"); sys.stdout.flush()
        time.sleep(30)
    """,
    )
    ans, end = LocalLane(stay, work).run(["A", "B"])
    check(
        f"a program that does not exit at the end ({end})",
        ans == [["OK"], ["OK"]] and end == "eof-no-exit",
    )
    child = toy(
        work,
        "child.py",
        """
        import os, sys, time
        if os.fork() == 0:
            os.close(1)
            time.sleep(30)
            os._exit(0)
        for raw in sys.stdin:
            sys.stdout.write("OK\\n"); sys.stdout.flush()
    """,
    )
    ans, end = LocalLane(child, work).run(["A", "B"])
    check(f"a process left behind is recorded ({end})", end == "eof-left-process")
    try:
        LocalLane(good, work, wrapper=os.path.join(work, "no-such-wrapper")).run(["A"])
        raised = False
    except runner.LaneFault:
        raised = True
    check("a lane wrapper that cannot start raises a lane fault, not a 0", raised)
    no_scratch = LocalLane(good, work)
    no_scratch._fresh_scratch = lambda: False
    try:
        no_scratch.run(["A"])
        raised = False
    except runner.LaneFault:
        raised = True
    check("a scratch folder that cannot be made raises a lane fault, not a 0", raised)
    ans, end = LocalLane(good, work).run(["ID?", "STAT?"], program=LANE_CHECK)
    check(
        f"the lane check program answers OK per line and exits ({end})",
        ans == [["OK"], ["OK"]] and end == "eof-clean",
    )


def test_verify(work: str):
    sessions = []
    table = {
        "A": ["OK 0001"],
        "B": ["EV AT R01", "OK"],
        "C": ["ER 41"],
        "D": ["NK 03"],
        "E": ["OK"],
        "F": ["DT 41", "OK 00"],
    }
    for fam in ("F1", "F2", "F3", "F4", "F5"):
        for i in range(2):
            inputs = (
                ["A", "E", "B", "C", "E", "D", "F"] if i == 0 else ["E", "F", "A", "D"]
            )
            sessions.append(
                {
                    "id": f"{fam}-{i}",
                    "family": fam,
                    "inputs": inputs,
                    "responses": [table[x] for x in inputs],
                    "checkpoints": [j for j, x in enumerate(inputs) if x != "E"],
                }
            )
    path = os.path.join(work, "sessions.jsonl.xz")

    def write_sessions(rows, where=path):
        with lzma.open(where, "wt", encoding="ascii") as f:
            for s in rows:
                f.write(json.dumps(s) + "\n")

    write_sessions(sessions)
    emu = os.path.join(work, "emu")
    os.makedirs(emu)
    logs_root = os.path.join(work, "logroot")
    os.makedirs(logs_root)
    verify.SESSIONS = path
    verify.LOGS = os.path.join(logs_root, "verifier")
    verify.LOG_DIRS = (logs_root, verify.LOGS, os.path.join(logs_root, "artifacts"))
    verify.PRIVATE_DIRS = ()
    verify.ROOT_UID, verify.ROOT_GID = os.getuid(), os.getgid()
    verify.EMU = emu
    verify.REPORT = os.path.join(work, "no-report.json")
    verify.FAMILY_SIZES = {f: 2 for f in ("F1", "F2", "F3", "F4", "F5")}
    verify.LANES = ["a", "b"]
    verify.FAIL_FAST = 4
    verify.LANE_CHECK = LANE_CHECK
    # the working machine's report, the delivered folder's record, the orphan adoption and the
    # folder locking are covered by checks/hostile_trees.py; here they are out of the way
    verify.check_report = lambda report: {}
    verify.adopt_orphans = lambda: False
    verify.lock_shared_dirs = list

    def run_with(body: str | None) -> float:
        prog = os.path.join(emu, "run")
        if os.path.exists(prog):
            os.unlink(prog)
        if body is not None:
            toy(emu, "run", body)
        verify.prepare_program = lambda report: (
            None if os.path.exists(prog) else "no /app/emu/run"
        )
        verify.Lane = lambda user: LocalLane(prog, emu)
        if verify.main() != 0:
            return -1.0
        with open(os.path.join(verify.LOGS, "reward.txt")) as f:
            return float(f.read())

    lookup = (
        "TABLE = "
        + json.dumps(table)
        + "\n"
        + textwrap.dedent("""
        import sys
        for raw in sys.stdin:
            sys.stdout.write("\\n".join(TABLE[raw.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
    """)
    )
    check("a program that answers every line right scores 1", run_with(lookup) == 1.0)
    check(
        "the result folder holds only metrics.json and reward.txt",
        sorted(os.listdir(verify.LOGS)) == ["metrics.json", "reward.txt"],
    )
    check("no program scores 0", run_with(None) == 0.0)
    always_ok = """
        import sys
        for raw in sys.stdin:
            sys.stdout.write("OK\\n"); sys.stdout.flush()
    """
    check("always OK scores 0", run_with(always_ok) == 0.0)
    echo = """
        import sys
        for raw in sys.stdin:
            sys.stdout.write("OK " + raw.rstrip("\\n") + "\\n"); sys.stdout.flush()
    """
    check("echo scores 0", run_with(echo) == 0.0)
    partial = (
        "TABLE = "
        + json.dumps(dict(table, D=["NK 02"]))
        + "\n"
        + textwrap.dedent("""
        import sys
        for raw in sys.stdin:
            sys.stdout.write("\\n".join(TABLE[raw.rstrip("\\n")]) + "\\n"); sys.stdout.flush()
    """)
    )
    r = run_with(partial)
    check(f"one wrong rule gives partial credit ({r:.4f})", 0.0 < r < 1.0)
    dead = """
        import sys
        sys.exit(0)
    """
    r = run_with(dead)
    with open(os.path.join(verify.LOGS, "metrics.json")) as f:
        m = json.load(f)
    check(
        "a program that answers nothing scores 0 and stops early",
        r == 0.0 and m["stopped_early"]["fail_fast"],
    )
    for label, mutate in (
        (
            "a duplicate session id",
            lambda rows: rows.__setitem__(1, dict(rows[1], id=rows[0]["id"])),
        ),
        (
            "a checkpoint out of range",
            lambda rows: rows.__setitem__(0, dict(rows[0], checkpoints=[0, 99])),
        ),
        (
            "checkpoints out of order",
            lambda rows: rows.__setitem__(0, dict(rows[0], checkpoints=[3, 2])),
        ),
        (
            "a checkpoint on a bare OK",
            lambda rows: rows.__setitem__(0, dict(rows[0], checkpoints=[1])),
        ),
        (
            "a checkpoint that is not an integer",
            lambda rows: rows.__setitem__(0, dict(rows[0], checkpoints=[True])),
        ),
        (
            "a block with two final frames",
            lambda rows: rows.__setitem__(
                0,
                dict(rows[0], responses=[["OK", "OK 0001"]] + rows[0]["responses"][1:]),
            ),
        ),
        (
            "a block with no final frame",
            lambda rows: rows.__setitem__(
                0, dict(rows[0], responses=[["EV AT R01"]] + rows[0]["responses"][1:])
            ),
        ),
    ):
        rows = [dict(s) for s in sessions]
        mutate(rows)
        bad_path = os.path.join(work, "bad.jsonl.xz")
        write_sessions(rows, bad_path)
        verify.SESSIONS = bad_path
        status = verify.main()
        check(
            f"{label} in the session file is a checker fault (non-zero, no reward)",
            status == 1 and not os.path.exists(os.path.join(verify.LOGS, "reward.txt")),
        )
    verify.SESSIONS = os.path.join(work, "missing.xz")
    check(
        "a missing session file is a checker fault (non-zero, no reward)",
        verify.main() == 1,
    )


def main() -> int:
    work = tempfile.mkdtemp(prefix="sh40-dry-")
    try:
        test_score()
        test_runner(work)
        test_verify(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
