"""Replays every three-picture example in environment/app/docs/RULES.md with the simulator.

Each example block has a header `tiles before after <moves>` or `tiles before blocked <moves>`,
then rows with the tiles, the position before, and (unless blocked) the position after. The
level is rebuilt from the first two pictures, the moves are played, and the result must match
the third picture, or the last move must be the first blocked one.

Usage: rules_examples.py RENDER_PROGRAM (a program run as `PROGRAM render LEVEL --plan MOVES`)
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
RULES = TASK / "environment" / "app" / "docs" / "RULES.md"


def blocks(text):
    for m in re.finditer(r"```text\n(.*?)```", text, re.DOTALL):
        lines = m.group(1).rstrip("\n").split("\n")
        head = lines[0].split()
        if head[:2] != ["tiles", "before"] or len(head) != 4:
            continue
        yield head[2], head[3], [ln.split() for ln in lines[1:]]


def level_text(tiles, before):
    # a level needs a target: one walled-off target cell below the picture stays out of play
    w = len(tiles[0])
    tiles = [*tiles, "x" + "#" * (w - 1)]
    h = len(tiles)
    out = ["sluice 1", "name example", f"size {w} {h}", "board", *tiles]
    crates = []
    for y, row in enumerate(before):
        for x, ch in enumerate(row):
            if ch == "@":
                out.append(f"player {x} {y}")
            elif ch == "$":
                crates.append(f"crate {x} {y}")
    return "\n".join(out + crates + ["end"]) + "\n"


def main():
    program = sys.argv[1]
    n = 0
    bad = 0
    for kind, moves, rows in blocks(RULES.read_text()):
        n += 1
        tiles = [r[0] for r in rows]
        before = [r[1] for r in rows]
        for t_row, b_row in zip(tiles, before):
            for t, b in zip(t_row, b_row):
                if b not in "@$" and b != t:
                    bad += 1
                    print(
                        f"example {n}: the before picture shows {b!r} over tile {t!r}"
                    )
        with tempfile.NamedTemporaryFile("w", suffix=".lvl", delete=False) as f:
            f.write(level_text(tiles, before))
            path = f.name
        got = subprocess.run(
            [program, "render", path, "--plan", moves],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if kind != "blocked":
            got = "\n".join(got.split("\n")[:-1])
        want = (
            f"blocked {len(moves)}"
            if kind == "blocked"
            else "\n".join(r[2] for r in rows)
        )
        if got != want:
            bad += 1
            print(f"example {n} ({kind} {moves}) differs:\nwant\n{want}\ngot\n{got}\n")
    print(f"{n} examples, {bad} differ")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
