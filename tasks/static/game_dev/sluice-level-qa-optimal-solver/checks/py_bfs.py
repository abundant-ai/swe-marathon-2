"""Re-derives the release set's answers with breadth-first search over single moves on pysim.py
(the simulator written from RULES.md alone), for every level whose reachable positions fit
under a cap, and compares them with gold.json: verdict, par, and each feature's answer (a
feature is skippable when a won position is reachable without ever touching it).

Nothing here shares code with the simulator crate, the certifier or the reference.

Usage: py_bfs.py PRIVATE_DIR [CAP]   (PRIVATE_DIR holds gold.json and levels/)
"""

import json
import os
import sys
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pysim


def bfs(lv, cap, avoid=None):
    """('solvable', par) / ('unsolvable', None) / ('cap', None). With `avoid` (a feature label),
    positions that touch the feature are never entered."""
    start = lv.start()
    if avoid and avoid in pysim.touched(lv, start, []):
        return ("unsolvable", None)
    if pysim.won(lv, start):
        return ("solvable", 0)
    seen = {start.key()}
    q = deque([(start, 0)])
    while q:
        pos, d = q.popleft()
        for m in "udlr":
            nxt, sank = pysim.step(lv, pos, m)
            if nxt is None:
                continue
            k = nxt.key()
            if k in seen:
                continue
            if avoid and avoid in pysim.touched(lv, nxt, sank):
                continue
            if pysim.won(lv, nxt):
                return ("solvable", d + 1)
            seen.add(k)
            if len(seen) > cap:
                return ("cap", None)
            q.append((nxt, d + 1))
    return ("unsolvable", None)


def main():
    private = sys.argv[1]
    cap = int(sys.argv[2]) if len(sys.argv) > 2 else 300_000
    with open(os.path.join(private, "gold.json")) as f:
        gold = json.load(f)
    checked = agree = feats_checked = feats_agree = 0
    for lv in gold["levels"]:
        with open(os.path.join(private, lv["file"])) as f:
            text = f.read()
        level = pysim.Level(text)
        verdict, par = bfs(level, cap)
        if verdict == "cap":
            continue
        checked += 1
        same = verdict == lv["verdict"] and par == lv["par"]
        agree += same
        if not same:
            print(
                f"DISAGREE {lv['id']}: gold {lv['verdict']} {lv['par']}, bfs {verdict} {par}"
            )
        for label, ans in lv["features"].items():
            v, _ = bfs(level, cap, avoid=label)
            if v == "cap":
                continue
            feats_checked += 1
            mine = "skippable" if v == "solvable" else "needed"
            feats_agree += mine == ans
            if mine != ans:
                print(f"DISAGREE {lv['id']} feature {label}: gold {ans}, bfs {mine}")
        print(f"{lv['id']} {lv['family']} {verdict} {par}", flush=True)
    print(
        json.dumps(
            {
                "levels": len(gold["levels"]),
                "levels_checked": checked,
                "levels_agree": agree,
                "features_checked": feats_checked,
                "features_agree": feats_agree,
                "cap": cap,
            }
        )
    )
    sys.exit(0 if agree == checked and feats_agree == feats_checked else 1)


if __name__ == "__main__":
    main()
