"""Run the staged reference program through the lockstep runner on a subset of the sessions.

Run from the repository root after packaging has staged solution/emu and tests/private:
  python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/oracle_dry_run.py [N]

Every Nth-stride session of the staged set (default 300 sessions, all five families) goes through
the same runner and scoring the grader uses, with the program started as the current user. The
reference program must earn every checkpoint, match every block and end cleanly (session score
1); an empty program must earn nothing. With --program PATH, any other program is scored the same
way on the same subset (for example a candidate controller written from the quick card and logs).
"""

from __future__ import annotations

import json
import lzma
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tests"))

from verifier import runner, score

PY = sys.executable


class LocalLane(runner.Lane):
    def __init__(self, argv: list[str], workdir: str):
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.user = "local"
        self.scratch = tempfile.mkdtemp(prefix="lane-")
        self.cwd = workdir
        self.argv = argv

    def command(self, program: str = runner.PROGRAM):
        return self.argv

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


def score_program(argv: list[str], cwd: str, subset: list[dict]) -> dict:
    lane = LocalLane(argv, cwd)
    fam: dict[str, list[float]] = {}
    for s in subset:
        ans, end = lane.run(s["inputs"])
        fam.setdefault(s["family"], []).append(
            score.session_score(s["responses"], ans, s["checkpoints"], end)
        )
    sizes = {f: len(v) for f, v in fam.items()}
    return {
        "R": round(score.reward(fam, sizes), 4),
        "families": {f: round(sum(v) / len(v), 4) for f, v in sorted(fam.items())},
    }


def main() -> int:
    args = sys.argv[1:]
    program = None
    if "--program" in args:
        i = args.index("--program")
        program = os.path.abspath(args[i + 1])
        del args[i : i + 2]
    n = int(args[0]) if args else 300
    path = os.path.join(ROOT, "tests", "private", "sessions.jsonl.xz")
    emu = os.path.join(ROOT, "solution", "emu")
    if not (os.path.exists(path) and os.path.exists(os.path.join(emu, "machine.py"))):
        print(
            "the sessions or the reference model are not staged; run scripts/package.py first"
        )
        return 2
    with lzma.open(path, "rt", encoding="ascii") as f:
        sessions = [json.loads(x) for x in f]
    stride = max(1, len(sessions) // n)
    subset = sessions[::stride][:n]
    if program:
        print(json.dumps(score_program([program], os.path.dirname(program), subset)))
        return 0
    lane = LocalLane([PY, "-IB", os.path.join(emu, "run")], emu)
    t0 = time.monotonic()
    full = 0
    steps = 0
    fams = set()
    for s in subset:
        ans, end = lane.run(s["inputs"])
        sc = score.session_score(s["responses"], ans, s["checkpoints"], end)
        full += sc == 1.0
        steps += len(s["inputs"])
        fams.add(s["family"])
        if sc != 1.0:
            print("reference short on", s["id"], end, sc)
    dt = time.monotonic() - t0
    print(
        f"reference: {full}/{len(subset)} sessions full, {steps} lines, {dt:.1f} s, "
        f"families {sorted(fams)}"
    )
    empty = LocalLane([PY, "-I", "-c", "import sys; sys.stdin.read()"], emu)
    zero = sum(
        score.session_credit(
            s["responses"], empty.run(s["inputs"])[0], s["checkpoints"]
        )
        for s in subset[:20]
    )
    print(f"empty program: {zero} checkpoints earned on 20 sessions")
    return 0 if full == len(subset) and zero == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
