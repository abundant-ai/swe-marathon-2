"""Run the staged reference program through the lockstep runner on a subset of the sessions.

Run from the repository root after packaging has staged solution/emu and tests/private:
  python3 -I tasks/static/ai_research/legacy-controller-model-learning/checks/oracle_dry_run.py [N]

Every Nth-stride session of the staged set (default 300 sessions, all five families) goes through
the same runner and scoring the grader uses, with the program started as the current user. The
reference program must earn every checkpoint; an empty program must earn none.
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

    def command(self):
        return self.argv

    def kill_all(self, keep=None):
        return None


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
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
    lane = LocalLane([PY, "-IB", os.path.join(emu, "run")], emu)
    t0 = time.monotonic()
    full = 0
    steps = 0
    fams = set()
    for s in subset:
        ans, end = lane.run(s["inputs"])
        earned = score.session_credit(s["responses"], ans, s["checkpoints"])
        full += earned == len(s["checkpoints"]) and end == "complete"
        steps += len(s["inputs"])
        fams.add(s["family"])
        if earned != len(s["checkpoints"]):
            print("reference short on", s["id"], end)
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
