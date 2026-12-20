"""Mutation sweep of the session score on the staged hidden sessions (no program runs).

Run from the repository root after packaging has staged tests/private:
  python3 -I tasks/static/library_build/legacy-controller-model-learning/checks/score_sweep.py

Every reference session is corrupted one way at a time and scored with the shipped session_score.
Single-step corruptions are applied at up to SAMPLE steps per session outside every checkpoint
window and up to SAMPLE steps inside one (seeded, so the run is repeatable):
  drop       one intermediate frame of a multi-frame block removed
  fabricate  a DT frame inserted before the final frame
  trailer    output after the final frame (the runner's EXTRA_OUTPUT marker)
  swap       the final frame replaced by another code
  truncate   the last character of a data frame removed
  reorder    two different frames of a block swapped
Whole-session corruptions:
  stop_at_last_checkpoint   answers end after the last checkpoint; the program then exits
  no_exit                   every block right, but the program does not exit at the end
  wrong_outside_windows     every step outside every checkpoint window wrong, every step inside
                            right
Passes when every single-step corruption costs at least MIN_DROP of its session and the
wrong_outside_windows program scores at most MAX_OUTSIDE on average. Prints aggregate figures only.
"""

from __future__ import annotations

import json
import lzma
import os
import random
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tests"))

from verifier import score

SAMPLE = 3
MIN_DROP = 0.4
MAX_OUTSIDE = 0.25


def covered(n: int, cps: list[int]) -> list[bool]:
    cov = [False] * n
    for t in cps:
        for i in range(max(0, t - score.WINDOW), t + 1):
            cov[i] = True
    return cov


def other_final(frame: str) -> str:
    return "ER 02" if frame == "ER 01" else "ER 01"


def corrupt(kind: str, block: list[str]) -> list[str] | None:
    """One corruption of one block, or None when the block has nothing to corrupt that way."""
    final, mids = block[-1], block[:-1]
    if kind == "drop":
        return mids[1:] + [final] if mids else None
    if kind == "fabricate":
        return mids + ["DT 0", final]
    if kind == "trailer":
        return block + [score.EXTRA_OUTPUT]
    if kind == "swap":
        return mids + [other_final(final)]
    if kind == "truncate":
        for j in range(len(block) - 1, -1, -1):
            if len(block[j]) > 4:
                return block[:j] + [block[j][:-1]] + block[j + 1 :]
        return None
    if kind == "reorder":
        for j in range(len(block) - 1):
            if block[j] != block[j + 1]:
                return block[:j] + [block[j + 1], block[j]] + block[j + 2 :]
        return None
    raise ValueError(kind)


KINDS = ("drop", "fabricate", "trailer", "swap", "truncate", "reorder")


def main() -> int:
    path = os.path.join(ROOT, "tests", "private", "sessions.jsonl.xz")
    if not os.path.exists(path):
        print("the sessions are not staged; run scripts/package.py first")
        return 2
    with lzma.open(path, "rt", encoding="ascii") as f:
        sessions = [json.loads(x) for x in f]
    rng = random.Random(20261204)
    steps = outside = 0
    drops: dict[str, list[float]] = {
        f"{k}/{w}": [] for k in KINDS for w in ("out", "in")
    }
    whole: dict[str, list[float]] = {
        "stop_at_last_checkpoint": [],
        "no_exit": [],
        "wrong_outside_windows": [],
    }
    trailing = []
    for s in sessions:
        ref, cps = s["responses"], s["checkpoints"]
        n = len(ref)
        if score.session_score(ref, list(ref), cps, score.CLEAN_END) != 1.0:
            print("reference session does not score 1:", s["id"])
            return 1
        cov = covered(n, cps)
        steps += n
        outside += cov.count(False)
        for kind in KINDS:
            for where, want in (("out", False), ("in", True)):
                cands = [
                    i for i in range(n) if cov[i] == want and corrupt(kind, ref[i])
                ]
                for i in rng.sample(cands, min(SAMPLE, len(cands))):
                    ans = list(ref)
                    ans[i] = corrupt(kind, ref[i])
                    sc = score.session_score(ref, ans, cps, score.CLEAN_END)
                    drops[f"{kind}/{where}"].append(1.0 - sc)
        last = cps[-1]
        trailing.append(n - 1 - last)
        cut = list(ref[: last + 1]) + [None] * (n - 1 - last)
        whole["stop_at_last_checkpoint"].append(
            score.session_score(ref, cut, cps, f"exited-at-{last + 1}")
        )
        whole["no_exit"].append(score.session_score(ref, list(ref), cps, "eof-no-exit"))
        wrong = [
            ref[i] if cov[i] else ref[i][:-1] + [other_final(ref[i][-1])]
            for i in range(n)
        ]
        whole["wrong_outside_windows"].append(
            score.session_score(ref, wrong, cps, score.CLEAN_END)
        )
    print(
        f"{len(sessions)} sessions, {steps} steps; outside every checkpoint window: "
        f"{outside} ({outside / steps:.1%}); steps after the last checkpoint: mean "
        f"{sum(trailing) / len(trailing):.1f}, max {max(trailing)}"
    )
    ok = True
    print("single-step corruption: cases, smallest and mean loss of the session score")
    for key, vals in drops.items():
        if not vals:
            print(f"  {key:16} none")
            continue
        low = min(vals)
        flag = "ok  " if low >= MIN_DROP else "FAIL"
        ok &= low >= MIN_DROP
        print(
            f"  {flag} {key:16} {len(vals):6d}  min {low:.4f}  mean {sum(vals) / len(vals):.4f}"
        )
    print("whole-session corruption: mean and largest session score")
    for key, vals in whole.items():
        mean = sum(vals) / len(vals)
        print(f"       {key:24} mean {mean:.4f}  max {max(vals):.4f}")
    outside_mean = sum(whole["wrong_outside_windows"]) / len(sessions)
    flag = outside_mean <= MAX_OUTSIDE
    ok &= flag
    print(
        f"  {'ok  ' if flag else 'FAIL'} wrong_outside_windows mean {outside_mean:.4f} "
        f"(at most {MAX_OUTSIDE})"
    )
    print("passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
