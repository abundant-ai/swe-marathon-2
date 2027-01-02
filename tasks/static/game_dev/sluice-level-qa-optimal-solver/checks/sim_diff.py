"""Diffs pysim.py (written from RULES.md alone) against the shipped simulator, move by move.

Random dense levels (ice, both water depths, plates and gates of several colours, more crates
than targets) and the given level files are walked at random; every position along every walk,
the first blocked move, the win and the touched features must agree.

Usage: sim_diff.py POSDUMP N_RANDOM_LEVELS WALKS_PER_LEVEL WALK_LEN [LEVEL_FILE ...]
"""

import json
import os
import random
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pysim

TILE_P = [
    ("#", 12),
    (".", 34),
    (":", 16),
    ("~", 7),
    ("=", 5),
    ("x", 6),
    ("a", 3),
    ("b", 2),
    ("A", 5),
    ("B", 4),
]


def random_level(rng, k):
    w, h = rng.randint(5, 10), rng.randint(4, 9)
    rows = [["#"] * w for _ in range(h)]
    pool = [t for t, n in TILE_P for _ in range(n)]
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            rows[y][x] = rng.choice(pool)
    cells = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1)]
    if not any(rows[y][x] == "x" for x, y in cells):
        x, y = rng.choice(cells)
        rows[y][x] = "x"
    stand = [(x, y) for x, y in cells if rows[y][x] not in "#~="]
    if len(stand) < 3:
        return None
    rng.shuffle(stand)
    player = stand[0]
    crates = stand[1 : 1 + rng.randint(1, min(8, len(stand) - 1))]
    lines = [
        "sluice 1",
        f"name rnd-{k}",
        f"size {w} {h}",
        "board",
        *["".join(r) for r in rows],
        f"player {player[0]} {player[1]}",
    ]
    lines += [f"crate {x} {y}" for x, y in crates]
    plates = [(x, y) for x, y in cells if rows[y][x] in "ab"]
    if plates:
        x, y = rng.choice(plates)
        lines.append(f"feature p-one plate {x} {y}")
    for c in "ab":
        if any(c.upper() in "".join(r) for r in rows):
            lines.append(f"feature g-{c} gate {c}")
    water = [(x, y) for x, y in cells if rows[y][x] in "~="]
    if water:
        pick = rng.sample(water, min(len(water), rng.randint(1, 3)))
        lines.append("feature w-some water " + " ".join(f"{x} {y}" for x, y in pick))
    lines.append("end")
    return "\n".join(lines) + "\n"


def walk(rng, lv, n):
    pos = lv.start()
    out = []
    for _ in range(n):
        legal = [m for m in "udlr" if pysim.step(lv, pos, m)[0] is not None]
        if not legal or rng.random() < 0.04:
            out.append(rng.choice("udlr"))
            if not legal:
                break
            continue
        m = rng.choice(legal)
        out.append(m)
        pos = pysim.step(lv, pos, m)[0]
    return "".join(out)


def coverage(lv, plan, cov):
    """Counts the mechanics a walk exercised, so a diff of 0 can be read against them."""
    pos = lv.start()
    for m in plan:
        pressed = pysim.pressed_colours(lv, pos)
        nxt, sank = pysim.step(lv, pos, m)
        if nxt is None:
            cov["blocked"] += 1
            break
        moved = set(pos.crates) - set(nxt.crates)
        if moved:
            cov["pushes"] += 1
            src = moved.pop()
            dst = set(nxt.crates) - set(pos.crates)
            if sank:
                cov["sinks"] += 1
                cov["deep_to_shallow"] += pos.water[sank[0]] == 2
            if dst:
                d = dst.pop()
                if abs(d[0] - src[0]) + abs(d[1] - src[1]) > 1:
                    cov["slides"] += 1
            if lv.tile(src) in "abcd":
                cov["push_off_plate"] += 1
        if lv.tile(nxt.player) in "ABCD":
            cov["player_in_gate"] += 1
        if any(lv.tile(c) in "ABCD" for c in nxt.crates - pos.crates):
            cov["crate_into_gate"] += 1
        if pressed:
            cov["moves_with_plate_pressed"] += 1
        pos = nxt


def py_record(lv, plan):
    seen, blocked, feats = pysim.replay(lv, plan)
    water = sorted(lv.water0, key=lambda c: (c[1], c[0]))
    positions = [
        [
            list(p.player),
            [list(c) for c in sorted(p.crates, key=lambda c: (c[1], c[0]))],
            [p.water[c] for c in water],
        ]
        for p in seen
    ]
    won = blocked is None and pysim.won(lv, seen[-1])
    order = list(lv.features)
    return {
        "positions": positions,
        "blocked": blocked,
        "won": won,
        "touched": [t for t in order if t in feats] if blocked is None else None,
    }


def main():
    posdump, n_rand, walks, wlen = (
        sys.argv[1],
        int(sys.argv[2]),
        int(sys.argv[3]),
        int(sys.argv[4]),
    )
    files = sys.argv[5:]
    rng = random.Random(20261204)
    texts = []
    k = 0
    while len(texts) < n_rand:
        k += 1
        t = random_level(rng, k)
        if t:
            texts.append(t)
    for f in files:
        with open(f) as fh:
            texts.append(fh.read())
    moves = plans = bad = 0
    cov = dict.fromkeys(
        [
            "pushes",
            "slides",
            "sinks",
            "deep_to_shallow",
            "push_off_plate",
            "player_in_gate",
            "crate_into_gate",
            "moves_with_plate_pressed",
            "blocked",
        ],
        0,
    )
    with tempfile.TemporaryDirectory() as d:
        for i, text in enumerate(texts):
            lv = pysim.Level(text)
            ps = [walk(rng, lv, wlen) for _ in range(walks)]
            for p in ps:
                coverage(lv, p, cov)
            lp, pp = os.path.join(d, "l.lvl"), os.path.join(d, "p.txt")
            with open(lp, "w") as f:
                f.write(text)
            with open(pp, "w") as f:
                f.write("".join(p + "\n" for p in ps))
            out = subprocess.run(
                [posdump, lp, pp], capture_output=True, text=True, check=True
            )
            for plan, line in zip(ps, out.stdout.splitlines()):
                rust = json.loads(line)
                py = py_record(lv, plan)
                plans += 1
                moves += len(py["positions"]) - 1
                same = (
                    rust["positions"] == py["positions"]
                    and rust["blocked"] == py["blocked"]
                    and rust["won"] == py["won"]
                    and (py["touched"] is None or rust["touched"] == py["touched"])
                )
                if not same:
                    bad += 1
                    if bad <= 5:
                        first = next(
                            (
                                j
                                for j, (a, b) in enumerate(
                                    zip(rust["positions"], py["positions"])
                                )
                                if a != b
                            ),
                            None,
                        )
                        print(
                            f"DIFF level {i} ({pysim.parse_name(text)}) plan {plan!r} first differing position {first}"
                        )
                        print(
                            " rust",
                            json.dumps(
                                {k: rust[k] for k in ("blocked", "won", "touched")}
                            ),
                        )
                        print(
                            " py  ",
                            json.dumps(
                                {k: py[k] for k in ("blocked", "won", "touched")}
                            ),
                        )
                        if first is not None:
                            print(
                                " rust pos",
                                rust["positions"][first],
                                "py pos",
                                py["positions"][first],
                            )
                            print(text)
    print(
        json.dumps(
            {
                "levels": len(texts),
                "plans": plans,
                "moves": moves,
                "differences": bad,
                "coverage": cov,
            }
        )
    )
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
