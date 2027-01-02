"""A second Sluice simulator, written from RULES.md and FORMATS.md alone (not from sluice-sim).

It exists to diff against the shipped simulator move by move: a rules slip that the simulator,
the certifier, the reference and the replay all share would otherwise be invisible.
"""

import re

DIRS = {"u": (0, -1), "d": (0, 1), "l": (-1, 0), "r": (1, 0)}


class Level:
    def __init__(self, text):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if lines[0] != "sluice 1":
            raise ValueError("not a level")
        i = 1
        self.name = lines[i].split()[1]
        i += 1
        _, w, h = lines[i].split()
        self.w, self.h = int(w), int(h)
        i += 1
        if lines[i] != "board":
            raise ValueError("no board line")
        i += 1
        self.tiles = [list(lines[i + y]) for y in range(self.h)]
        i += self.h
        self.player = None
        self.crates = []
        self.features = {}
        while i < len(lines) and lines[i] != "end":
            parts = lines[i].split()
            if parts[0] == "player":
                self.player = (int(parts[1]), int(parts[2]))
            elif parts[0] == "crate":
                self.crates.append((int(parts[1]), int(parts[2])))
            elif parts[0] == "feature":
                label, kind = parts[1], parts[2]
                if kind == "gate":
                    self.features[label] = ("gate", parts[3])
                else:
                    nums = list(map(int, parts[3:]))
                    cells = [(nums[k], nums[k + 1]) for k in range(0, len(nums), 2)]
                    self.features[label] = (kind, cells)
            i += 1
        self.water0 = {}
        for y in range(self.h):
            for x in range(self.w):
                t = self.tiles[y][x]
                if t == "~":
                    self.water0[(x, y)] = 1
                elif t == "=":
                    self.water0[(x, y)] = 2

    def tile(self, c):
        x, y = c
        if not (0 <= x < self.w and 0 <= y < self.h):
            return "#"
        return self.tiles[y][x]

    def start(self):
        return Position(self.player, frozenset(self.crates), dict(self.water0))


class Position:
    def __init__(self, player, crates, water):
        self.player = player
        self.crates = crates
        self.water = water

    def key(self):
        return (
            self.player,
            tuple(sorted(self.crates)),
            tuple(sorted(self.water.items())),
        )


def pressed_colours(lv, pos):
    out = set()
    for c in [pos.player, *pos.crates]:
        t = lv.tile(c)
        if t in "abcd":
            out.add(t)
    return out


def gate_open(lv, pos, cell, pressed):
    """Gate state before the move (RULES section 4)."""
    t = lv.tile(cell)
    if t.lower() in pressed:
        return True
    return cell == pos.player or cell in pos.crates


def has_water(lv, pos, cell):
    return pos.water.get(cell, 0) > 0


def crate_may_enter(lv, pos, cell, pressed):
    t = lv.tile(cell)
    if t == "#":
        return False
    if t in "ABCD" and not gate_open(lv, pos, cell, pressed):
        return False
    return cell not in pos.crates


def step(lv, pos, move):
    """The position after one move, or None if the move is blocked; also the water cells in
    which a crate sank on this move."""
    dx, dy = DIRS[move]
    pressed = pressed_colours(lv, pos)
    px, py = pos.player
    front = (px + dx, py + dy)
    if front not in pos.crates:
        t = lv.tile(front)
        if t == "#":
            return None, []
        if t in "~=" and has_water(lv, pos, front):
            return None, []
        if t in "ABCD" and not gate_open(lv, pos, front, pressed):
            return None, []
        return Position(front, pos.crates, pos.water), []
    # a push: every check uses the position before the move
    nxt = (front[0] + dx, front[1] + dy)
    if not crate_may_enter(lv, pos, nxt, pressed):
        return None, []
    crates = set(pos.crates)
    crates.discard(front)
    water = dict(pos.water)
    sank = []
    cur = nxt
    while True:
        if lv.tile(cur) in "~=" and water.get(cur, 0) > 0:
            water[cur] -= 1
            sank.append(cur)
            cur = None
            break
        if lv.tile(cur) != ":":
            break
        ahead = (cur[0] + dx, cur[1] + dy)
        if not crate_may_enter(lv, pos, ahead, pressed) or ahead in crates:
            break
        cur = ahead
    if cur is not None:
        crates.add(cur)
    return Position(front, frozenset(crates), water), sank


def won(lv, pos):
    for y in range(lv.h):
        for x in range(lv.w):
            if lv.tiles[y][x] == "x" and (x, y) not in pos.crates:
                return False
    return True


def touched(lv, pos, sank):
    out = set()
    for label, (kind, arg) in lv.features.items():
        if kind == "plate":
            c = arg[0]
            if pos.player == c or c in pos.crates:
                out.add(label)
        elif kind == "gate":
            g = arg.upper()
            for c in [pos.player, *pos.crates]:
                if lv.tile(c) == g:
                    out.add(label)
        elif kind == "water" and any(s in arg for s in sank):
            out.add(label)
    return out


def replay(lv, plan):
    """Every position along the plan (start first), or the index of the first blocked move."""
    pos = lv.start()
    seen = [pos]
    feats = touched(lv, pos, [])
    for k, m in enumerate(plan):
        nxt, sank = step(lv, pos, m)
        if nxt is None:
            return seen, k, feats
        pos = nxt
        seen.append(pos)
        feats |= touched(lv, pos, sank)
    return seen, None, feats


def parse_name(text):
    m = re.search(r"^name (\S+)", text, re.MULTILINE)
    return m.group(1) if m else None
