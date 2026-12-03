"""Local dry run of the grader on hand-written fixtures (no Docker, no root, no reference).

Run from the repository root: python3 -I tasks/static/ai_research/legacy-controller-model-learning/checks/dry_run.py

Every fixture is written from the condition it checks, not from the reference controller's output:
frame grammar, window credit, fixed denominators, the lockstep runner's stops (slow, exit,
malformed, unflushed, extra frames) and the grader end to end with toy programs. Process
clean-up by user id is replaced by a no-op here: on a workstation it would reach every process of
the person running the check.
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


def check(name: str, cond: bool):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


class LocalLane(runner.Lane):
    """Runs a toy program directly as the current user; no privilege drop, no kill by uid."""

    def __init__(self, program: str, workdir: str, user: str = ""):
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.user = "local"
        self.scratch = tempfile.mkdtemp(prefix="lane-")
        self.cwd = workdir
        self.program = program

    def command(self):
        return [PY, "-I", self.program]

    def kill_all(self, keep=None):
        return None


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
        "lockstep answers every line",
        ans == [["OK A"], ["EV E", "NK 01"], ["OK B"]] and end == "complete",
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
    check(
        "extra frames count against the next step",
        ans == [["OK A"], ["OK A"], ["OK B"]],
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
    with lzma.open(path, "wt", encoding="ascii") as f:
        for s in sessions:
            f.write(json.dumps(s) + "\n")
    emu = os.path.join(work, "emu")
    os.makedirs(emu)
    verify.SESSIONS = path
    verify.LOGS = os.path.join(work, "logs")
    verify.EMU = emu
    verify.REPORT = os.path.join(work, "no-report.json")
    verify.FAMILY_SIZES = {f: 2 for f in ("F1", "F2", "F3", "F4", "F5")}
    verify.LANES = ["a", "b"]
    verify.FAIL_FAST = 4
    # the working machine's report, the orphan adoption and the folder locking are covered by
    # checks/hostile_trees.py; here they are out of the way
    verify.check_report = lambda report: {}
    verify.adopt_orphans = lambda: False
    verify.lock_shared_dirs = list

    def run_with(body: str | None) -> float:
        prog = os.path.join(emu, "run")
        if os.path.exists(prog):
            os.unlink(prog)
        if body is not None:
            toy(emu, "run", body)
        verify.prepare_program = lambda: (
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
    verify.SESSIONS = os.path.join(work, "missing.xz")
    check(
        "a missing session file is an evaluation error (non-zero, no reward)",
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
